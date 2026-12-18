#!/usr/bin/env python3
"""End-to-end verification of OpenCode image sanitization, per-attachment
undelivered marks (persisted and streamed over SSE without overloading failure
marks), text-only model gating, stuck-chat rescue, and cross-provider
bad_attachment thumbnail marking.
"""

from __future__ import annotations

import asyncio
import base64
import importlib.machinery
import importlib.util
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-opencode-images-"))

os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
os.environ["LOAM_ATTENTION_DIR"] = str(TMP / "state" / "attention")
os.environ["LOAM_SCHEDULE_STATE"] = str(TMP / "state" / "schedule")
os.environ["LOAM_WAITERS_DIR"] = str(TMP / "state" / "waiters")
os.environ["LOAM_AUTH_REFUSALS_FILE"] = str(TMP / "state" / "provider-auth-refusals.json")

for who in ("ada", "iris"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who, "vault": str(TMP / "vault")}),
        encoding="utf-8",
    )
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "98_ATTACHMENTS" / "loam-ui" / "2026-12-17").mkdir(parents=True)
(TMP / "logs").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
import loam_failures as failures  # noqa: E402
import loam_opencode as opencode  # noqa: E402
import loam_provider_session as ps  # noqa: E402
import loam_threads as threads  # noqa: E402

cfg.memory = lambda: {"available": None, "cgroup_room": None, "reserve": cfg.MEMORY_RESERVE_MB}
cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"
cfg.STATE_DIR = TMP / "state" / "broker"
cfg.SESSION_DIR = cfg.STATE_DIR / "sessions"
cfg.STATE_DIR.mkdir(parents=True, exist_ok=True)


def load_bin(name: str, filename: str):
    loader = importlib.machinery.SourceFileLoader(name, str(AGENTS / "bin" / filename))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


broker_mod = load_bin("session_broker_img", "session-broker")
engine_mod = broker_mod.loam_thread_engine
engine_mod._stored_provider_usage = lambda _engine: None

results: list[bool] = []


def check(label: str, got, want) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:74} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


def make_image_with_ffmpeg(path: Path, *, color: str = "blue", size: str = "64x64") -> Path:
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", f"color={color}:size={size}", "-frames:v", "1", "-threads", "1",
         str(path)],
        check=True,
    )
    return path


def make_animated_gif(path: Path) -> Path:
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", "testsrc=duration=0.3:size=64x48:rate=10", "-threads", "1",
         str(path)],
        check=True,
    )
    return path


def att_dict(path: Path, mime: str | None = None) -> dict:
    return {
        "path": str(path),
        "name": path.name,
        "size": path.stat().st_size,
        "type": mime or cfg.attachment_type(path.name) or "application/octet-stream",
    }


def test_inline_image_sanitization() -> None:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required for image sanitization tests")

    att_dir = TMP / "inline-cases"
    att_dir.mkdir(parents=True, exist_ok=True)

    # 1. Tall JPEG missing EOI marker -> repaired, bounded <= 2000px, original untouched.
    tall_jpg = make_image_with_ffmpeg(att_dir / "tall.jpg", color="blue", size="400x2500")
    no_eoi = tall_jpg.read_bytes()[:-2]
    tall_jpg.write_bytes(no_eoi)
    repaired = opencode.inline_image(att_dict(tall_jpg, "image/jpeg"))
    raw_out = base64.b64decode(repaired["uri"].split(",", 1)[1]) if repaired else b""
    check("truncated JPEG (missing EOI) repaired to valid JPEG, original unchanged",
          (bool(repaired), repaired["uri"].startswith("data:image/jpeg;base64,") if repaired else False,
           raw_out.startswith(b"\xff\xd8"), raw_out.endswith(b"\xff\xd9"),
           tall_jpg.read_bytes() == no_eoi),
          (True, True, True, True, True))

    # Verify height was bounded <= 2000px.
    out_probe = att_dir / "repaired_out.jpg"
    out_probe.write_bytes(raw_out)
    dims = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", str(out_probe)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    w, h = (int(v) for v in dims.split(","))
    check("repaired tall JPEG is bounded to <= 2000px edge", (w <= 2000, h == 2000), (True, True))

    # 2. Truncated mid-scan JPEG -> still repaired, original unchanged.
    mid_jpg = make_image_with_ffmpeg(att_dir / "mid.jpg", color="green", size="320x240")
    mid_orig = mid_jpg.read_bytes()
    mid_cut = mid_orig[: max(1, int(len(mid_orig) * 0.6))]
    mid_jpg.write_bytes(mid_cut)
    repaired_mid = opencode.inline_image(att_dict(mid_jpg, "image/jpeg"))
    raw_mid = base64.b64decode(repaired_mid["uri"].split(",", 1)[1]) if repaired_mid else b""
    check("mid-truncated JPEG repaired cleanly, original unchanged",
          (raw_mid.startswith(b"\xff\xd8"), raw_mid.endswith(b"\xff\xd9"),
           mid_jpg.read_bytes() == mid_cut),
          (True, True, True))

    # 3. Valid PNG -> fresh PNG, original untouched; truncated PNG -> None.
    png = make_image_with_ffmpeg(att_dir / "sample.png", color="red", size="64x64")
    png_orig = png.read_bytes()
    clean_png = opencode.inline_image(att_dict(png, "image/png"))
    check("valid PNG becomes fresh PNG with original name, disk bytes unchanged",
          (bool(clean_png), clean_png["uri"].startswith("data:image/png;base64,") if clean_png else False,
           clean_png["name"] if clean_png else None, png.read_bytes() == png_orig),
          (True, True, "sample.png", True))

    trunc_png = att_dir / "truncated.png"
    trunc_png_bytes = png_orig[: max(16, len(png_orig) // 2)]
    trunc_png.write_bytes(trunc_png_bytes)
    check("truncated PNG returns None and leaves original bytes unchanged",
          (opencode.inline_image(att_dict(trunc_png, "image/png")),
           trunc_png.read_bytes() == trunc_png_bytes),
          (None, True))

    # 4. 300-byte stubs for JPEG, PNG, GIF, WebP -> all rejected (None), untouched.
    for stub_name, mime, header in [
        ("stub.jpg", "image/jpeg", b"\xff\xd8\xff\xe0"),
        ("stub.png", "image/png", b"\x89PNG\r\n\x1a\n"),
        ("stub.gif", "image/gif", b"GIF89a"),
        ("stub.webp", "image/webp", b"RIFF\x20\x01\x00\x00WEBP"),
    ]:
        stub = att_dir / stub_name
        stub_bytes = header + b"\x00" * (300 - len(header))
        stub.write_bytes(stub_bytes)
        check(f"300-byte {stub_name} stub omitted and untouched",
              (opencode.inline_image(att_dict(stub, mime)), stub.read_bytes() == stub_bytes),
              (None, True))

    # 5. Valid GIF (static + animated) & valid WebP go through the exact same re-encode door.
    gif = make_animated_gif(att_dir / "wave.gif")
    gif_orig = gif.read_bytes()
    clean_gif = opencode.inline_image(att_dict(gif, "image/gif"))
    raw_gif = base64.b64decode(clean_gif["uri"].split(",", 1)[1]) if clean_gif else b""
    check("animated GIF re-encoded cleanly through ffmpeg, disk bytes unchanged",
          (bool(clean_gif), clean_gif["uri"].startswith("data:image/png;base64,") if clean_gif else False,
           raw_gif.startswith(b"\x89PNG\r\n\x1a\n"), clean_gif["name"] if clean_gif else None,
           gif.read_bytes() == gif_orig),
          (True, True, True, "wave.gif", True))

    webp = make_image_with_ffmpeg(att_dir / "photo.webp", color="yellow", size="96x72")
    webp_orig = webp.read_bytes()
    clean_webp = opencode.inline_image(att_dict(webp, "image/webp"))
    raw_webp = base64.b64decode(clean_webp["uri"].split(",", 1)[1]) if clean_webp else b""
    check("valid WebP re-encoded cleanly through ffmpeg, disk bytes unchanged",
          (bool(clean_webp), clean_webp["uri"].startswith("data:image/png;base64,") if clean_webp else False,
           raw_webp.startswith(b"\x89PNG\r\n\x1a\n"), clean_webp["name"] if clean_webp else None,
           webp.read_bytes() == webp_orig),
          (True, True, True, "photo.webp", True))

    trunc_webp = att_dir / "truncated.webp"
    trunc_webp_bytes = webp_orig[: max(16, len(webp_orig) // 2)]
    trunc_webp.write_bytes(trunc_webp_bytes)
    check("truncated WebP returns None (never sent raw)",
          (opencode.inline_image(att_dict(trunc_webp, "image/webp")),
           trunc_webp.read_bytes() == trunc_webp_bytes),
          (None, True))

    # 6. Corrupt AVIF stub never falls back to raw passthrough (and reports damaged).
    unknown = att_dir / "mystery.avif"
    unknown.write_bytes(b"\x00\x00\x00\x18ftypavif" + b"\x00" * 64)
    check("corrupt AVIF stub is never sent raw and reports damaged",
          opencode.prepare_inline_image({"path": str(unknown), "name": "mystery.avif", "type": "image/avif"}),
          (None, "damaged"))

    # 7. Misnamed PNG saved with .jpg extension still decodes cleanly via magic sniffing.
    misnamed = att_dir / "actually-png.jpg"
    misnamed.write_bytes(png_orig)
    clean_mis = opencode.inline_image(att_dict(misnamed, "image/jpeg"))
    check("PNG bytes named .jpg sniffed and re-encoded cleanly",
          bool(clean_mis and clean_mis["uri"].startswith("data:image/png;base64,")),
          True)

    # 8. Healthy animated WebP (lossy, lossless+alpha, and sub-rect ANMF) reaches model as first-frame PNG.
    anim_webp = att_dir / "anim.webp"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", "testsrc=duration=0.3:size=80x60:rate=10",
         "-c:v", "libwebp_anim", "-loop", "0", "-threads", "1", str(anim_webp)],
        check=True,
    )
    anim_webp_orig = anim_webp.read_bytes()
    clean_anim_webp, err_anim_webp = opencode.prepare_inline_image(att_dict(anim_webp, "image/webp"))
    raw_anim_webp = base64.b64decode(clean_anim_webp["uri"].split(",", 1)[1]) if clean_anim_webp else b""
    check("healthy animated WebP (lossy) decodes to first-frame PNG, disk bytes unchanged",
          (bool(clean_anim_webp), err_anim_webp,
           clean_anim_webp["uri"].startswith("data:image/png;base64,") if clean_anim_webp else False,
           raw_anim_webp.startswith(b"\x89PNG\r\n\x1a\n"), anim_webp.read_bytes() == anim_webp_orig),
          (True, None, True, True, True))

    anim_webp_alpha = att_dir / "anim-alpha.webp"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", "testsrc2=duration=0.3:size=64x48:rate=10,format=yuva420p",
         "-c:v", "libwebp_anim", "-lossless", "1", "-loop", "0", "-threads", "1", str(anim_webp_alpha)],
        check=True,
    )
    clean_awa, err_awa = opencode.prepare_inline_image(att_dict(anim_webp_alpha, "image/webp"))
    check("healthy animated WebP (lossless+alpha) decodes to first-frame PNG",
          (bool(clean_awa), err_awa), (True, None))

    # Sub-rect animated WebP (40x30 frame at x=20,y=14 on 80x60 canvas) -> padded to 80x60 canvas.
    sub_frame = make_image_with_ffmpeg(att_dir / "sub.webp", color="red", size="40x30")
    sub_raw = sub_frame.read_bytes()
    sub_chunk = sub_raw[12:]
    vp8x_anim = bytes([0x12, 0, 0, 0]) + (80 - 1).to_bytes(3, "little") + (60 - 1).to_bytes(3, "little")
    anmf_hdr = (
        (20 // 2).to_bytes(3, "little") + (14 // 2).to_bytes(3, "little")
        + (40 - 1).to_bytes(3, "little") + (30 - 1).to_bytes(3, "little")
        + (100).to_bytes(3, "little") + bytes([0x02])
    )
    anmf_payload = anmf_hdr + sub_chunk
    anim_body = (
        b"WEBP"
        + b"VP8X" + struct.pack("<I", len(vp8x_anim)) + vp8x_anim
        + b"ANIM" + struct.pack("<I", 6) + b"\x00\x00\x00\x00\x00\x00"
        + b"ANMF" + struct.pack("<I", len(anmf_payload)) + anmf_payload
        + (b"\x00" if len(anmf_payload) & 1 else b"")
    )
    sub_anim_webp = att_dir / "sub-anim.webp"
    sub_anim_webp.write_bytes(b"RIFF" + struct.pack("<I", len(anim_body)) + anim_body)
    clean_sub_aw, err_sub_aw = opencode.prepare_inline_image(att_dict(sub_anim_webp, "image/webp"))
    sub_dims = None
    if clean_sub_aw:
        sub_out = att_dir / "sub_anim_out.png"
        sub_out.write_bytes(base64.b64decode(clean_sub_aw["uri"].split(",", 1)[1]))
        sub_dims = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0", str(sub_out)],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    check("sub-rect animated WebP decodes cleanly onto full canvas",
          (bool(clean_sub_aw), err_sub_aw, sub_dims), (True, None, "80,60"))

    # Truncated animated WebP -> damaged, disk untouched.
    trunc_aw = att_dir / "trunc-anim.webp"
    trunc_aw_bytes = anim_webp_orig[: max(32, len(anim_webp_orig) // 3)]
    trunc_aw.write_bytes(trunc_aw_bytes)
    check("truncated animated WebP reports damaged and stays untouched",
          (opencode.prepare_inline_image(att_dict(trunc_aw, "image/webp")),
           trunc_aw.read_bytes() == trunc_aw_bytes),
          ((None, "damaged"), True))

    # 9. Healthy AVIF (still + animated, with and without declared MIME) -> PNG, disk untouched.
    still_avif = att_dir / "still.avif"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", "color=blue:size=64x48", "-frames:v", "1",
         "-c:v", "libaom-av1", "-still-picture", "1", "-threads", "1", str(still_avif)],
        check=True,
    )
    still_avif_orig = still_avif.read_bytes()
    clean_avif, err_avif = opencode.prepare_inline_image(
        {"path": str(still_avif), "name": "still.avif", "type": "image/avif"})
    clean_avif_nodecl, err_avif_nodecl = opencode.prepare_inline_image(
        {"path": str(still_avif), "name": "still.avif", "type": None})
    check("healthy still AVIF decodes cleanly with or without declared type, untouched",
          (bool(clean_avif), err_avif, bool(clean_avif_nodecl), err_avif_nodecl,
           still_avif.read_bytes() == still_avif_orig),
          (True, None, True, None, True))

    anim_avif = att_dir / "anim.avif"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", "testsrc=duration=0.3:size=64x48:rate=10",
         "-c:v", "libaom-av1", "-f", "avif", "-threads", "1", str(anim_avif)],
        check=True,
    )
    clean_aavif, err_aavif = opencode.prepare_inline_image(
        {"path": str(anim_avif), "name": "anim.avif", "type": "image/avif"})
    check("healthy animated AVIF decodes cleanly to first-frame PNG",
          (bool(clean_aavif), err_aavif), (True, None))

    # 10. Healthy BMP, TIFF (RGB + 16-bit), CMYK JPEG, progressive JPEG, 16-bit PNG, palette PNG.
    bmp = make_image_with_ffmpeg(att_dir / "sample.bmp", color="purple", size="64x48")
    tiff = make_image_with_ffmpeg(att_dir / "sample.tiff", color="orange", size="64x48")
    check("healthy BMP and TIFF decode cleanly to PNG",
          (bool(opencode.prepare_inline_image({"path": str(bmp), "name": "sample.bmp", "type": "image/bmp"})[0]),
           bool(opencode.prepare_inline_image({"path": str(tiff), "name": "sample.tiff", "type": "image/tiff"})[0])),
          (True, True))

    bad_bmp = att_dir / "bad.bmp"
    bad_bmp.write_bytes(b"BM" + struct.pack("<III", 300, 0, 54) + struct.pack("<I", 40) + b"\x00" * 282)
    bad_tiff = att_dir / "bad.tiff"
    bad_tiff.write_bytes(b"II*\x00" + b"\x00" * 296)
    check("corrupt BMP and TIFF stubs report damaged",
          (opencode.prepare_inline_image({"path": str(bad_bmp), "name": "bad.bmp", "type": "image/bmp"}),
           opencode.prepare_inline_image({"path": str(bad_tiff), "name": "bad.tiff", "type": "image/tiff"})),
          ((None, "damaged"), (None, "damaged")))

    cmyk_jpg = att_dir / "cmyk.jpg"
    cmyk_jpg.write_bytes(base64.b64decode(
        "/9j/7gAOQWRvYmUAZAAAAAAA/9sAQwAGBAUGBQQGBgUGBwcGCAoQCgoJCQoUDg8MEBcUGBgXFBYWGh0lHxobIxwWFiAsICMmJykqKRkf"
        "LTAtKDAlKCko/8AAFAgAEAAQBEMRAE0RAFkRAEsRAP/EAB8AAAEFAQEBAQEBAAAAAAAAAAABAgMEBQYHCAkKC//EALUQAAIBAwMCBAMF"
        "BQQEAAABfQECAwAEEQUSITFBBhNRYQcicRQygZGhCCNCscEVUtHwJDNicoIJChYXGBkaJSYnKCkqNDU2Nzg5OkNERUZHSElKU1RVVldY"
        "WVpjZGVmZ2hpanN0dXZ3eHl6g4SFhoeIiYqSk5SVlpeYmZqio6Slpqeoqaqys7S1tre4ubrCw8TFxsfIycrS09TV1tfY2drh4uPk5ebn"
        "6Onq8fLz9PX29/j5+v/aAA4EQwBNAFkASwAAPwD5Ur6pr6pr6poooooooooooor/2Q=="
    ))
    prog_jpg = att_dir / "progressive.jpg"
    prog_jpg.write_bytes(base64.b64decode(
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBQYFBAYGBQYHBwYIChAKCgkJChQODwwQFxQYGBcUFhYaHSUfGhsjHBYWICwgIyYnKSop"
        "GR8tMC0oMCUoKSj/2wBDAQcHBwoIChMKChMoGhYaKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgo"
        "KCj/wgARCAAQABADASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAT/xAAVAQEBAAAAAAAAAAAAAAAAAAAFBv/aAAwDAQACEAMQ"
        "AAABhFIH/8QAFBABAAAAAAAAAAAAAAAAAAAAIP/aAAgBAQABBQIf/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAwEBPwF//8QAFBEB"
        "AAAAAAAAAAAAAAAAAAAAAP/aAAgBAgEBPwF//8QAFBABAAAAAAAAAAAAAAAAAAAAIP/aAAgBAQAGPwIf/8QAFBABAAAAAAAAAAAAAAAA"
        "AAAAIP/aAAgBAQABPyEf/9oADAMBAAIAAwAAABAH/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAwEBPxB//8QAFBEBAAAAAAAAAAAA"
        "AAAAAAAAAP/aAAgBAgEBPxB//8QAFBABAAAAAAAAAAAAAAAAAAAAIP/aAAgBAQABPxAf/9k="
    ))
    check("CMYK JPEG and progressive JPEG decode cleanly to valid JPEG",
          (bool(opencode.prepare_inline_image(att_dict(cmyk_jpg, "image/jpeg"))[0]),
           bool(opencode.prepare_inline_image(att_dict(prog_jpg, "image/jpeg"))[0])),
          (True, True))

    png16 = att_dir / "bit16.png"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", "color=red:size=64x48", "-frames:v", "1", "-pix_fmt", "rgb48be", str(png16)],
        check=True,
    )
    clean_p16, err_p16 = opencode.prepare_inline_image(att_dict(png16, "image/png"))
    p16_pix = None
    if clean_p16:
        p16_out = att_dir / "bit16_out.png"
        p16_out.write_bytes(base64.b64decode(clean_p16["uri"].split(",", 1)[1]))
        p16_pix = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=pix_fmt", "-of", "csv=p=0", str(p16_out)],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    pal_png = att_dir / "palette.png"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:duration=0.1",
         "-vf", "split[a][b];[a]palettegen[p];[b][p]paletteuse", "-frames:v", "1", str(pal_png)],
        check=True,
    )
    clean_pal, err_pal = opencode.prepare_inline_image(att_dict(pal_png, "image/png"))
    check("16-bit PNG (normalized to 8-bit rgb24) and palette PNG decode cleanly",
          (bool(clean_p16), err_p16, p16_pix, bool(clean_pal), err_pal),
          (True, None, "rgb24", True, None))

    # 11. Healthy formats Loam has no decoder for (HEIC, SVG, JXL, ICO, unknown image/*) -> unsupported, NEVER damaged.
    heic = att_dir / "iphone.heic"
    heic.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64)
    heic_as_jpg = att_dir / "iphone-renamed.jpg"
    heic_as_jpg.write_bytes(heic.read_bytes())
    svg = att_dir / "diagram.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="64" height="48"><rect width="64" height="48" fill="blue"/></svg>',
                   encoding="utf-8")
    svg_as_png = att_dir / "diagram-renamed.png"
    svg_as_png.write_bytes(svg.read_bytes())
    jxl = att_dir / "photo.jxl"
    jxl.write_bytes(b"\x00\x00\x00\x0cJXL \r\n\x87\n" + b"\x00" * 32)
    ico = att_dir / "favicon.ico"
    ico.write_bytes(b"\x00\x00\x01\x00\x01\x00" + b"\x00" * 32)
    raw_cam = att_dir / "camera.dng"
    raw_cam.write_bytes(b"RAWDATA" + b"\x00" * 32)
    check("HEIC, HEIC-named-.jpg, SVG, SVG-named-.png, JXL, ICO, unknown image/* report unsupported (never damaged)",
          [
              opencode.prepare_inline_image({"path": str(heic), "name": "iphone.heic", "type": "image/heic"}),
              opencode.prepare_inline_image({"path": str(heic_as_jpg), "name": "iphone-renamed.jpg", "type": "image/jpeg"}),
              opencode.prepare_inline_image({"path": str(svg), "name": "diagram.svg", "type": "image/svg+xml"}),
              opencode.prepare_inline_image({"path": str(svg_as_png), "name": "diagram-renamed.png", "type": "image/png"}),
              opencode.prepare_inline_image({"path": str(jxl), "name": "photo.jxl", "type": "image/jxl"}),
              opencode.prepare_inline_image({"path": str(ico), "name": "favicon.ico", "type": "image/x-icon"}),
              opencode.prepare_inline_image({"path": str(raw_cam), "name": "camera.dng", "type": "image/x-adobe-dng"}),
          ],
          [(None, "unsupported")] * 7)
    check("chat upload allowlist does not accept .heic/.svg/.bmp/.tiff",
          [cfg.attachment_type(n) for n in ("a.heic", "a.heif", "a.svg", "a.bmp", "a.tiff")],
          [None, None, None, None, None])

    # 12. Very large valid photo tripping -max_pixels, 3.75 MiB cap, or 10s timeout -> honest reason, never damaged.
    huge_81mp = make_image_with_ffmpeg(att_dir / "pano-81mp.png", color="green", size="9000x9000")
    check("valid 81MP PNG tripping -max_pixels reports too_large (never damaged)",
          opencode.prepare_inline_image(att_dict(huge_81mp, "image/png")),
          (None, "too_large"))

    # Animated WebP with canvas > 64MP also reports too_large.
    vp8x_huge = bytes([0x02, 0, 0, 0]) + (9000 - 1).to_bytes(3, "little") + (9000 - 1).to_bytes(3, "little")
    huge_aw_body = b"WEBP" + b"VP8X" + struct.pack("<I", len(vp8x_huge)) + vp8x_huge
    huge_aw = att_dir / "huge-anim.webp"
    huge_aw.write_bytes(b"RIFF" + struct.pack("<I", len(huge_aw_body)) + huge_aw_body)
    check("animated WebP with canvas > 64MP reports too_large (never damaged)",
          opencode.prepare_inline_image(att_dict(huge_aw, "image/webp")),
          (None, "too_large"))

    orig_cap = opencode._IMAGE_RAW_LIMIT
    try:
        opencode._IMAGE_RAW_LIMIT = 10
        check("valid photo exceeding encoded byte cap reports too_large (never damaged)",
              opencode.prepare_inline_image(att_dict(png, "image/png")),
              (None, "too_large"))
    finally:
        opencode._IMAGE_RAW_LIMIT = orig_cap

    orig_run = opencode.subprocess.run
    try:
        def fake_timeout(*_a, **_kw):
            raise subprocess.TimeoutExpired(cmd=["ffmpeg"], timeout=10)
        opencode.subprocess.run = fake_timeout
        check("image conversion hitting 10s timeout reports timed_out (never damaged)",
              opencode.prepare_inline_image(att_dict(png, "image/png")),
              (None, "timed_out"))
    finally:
        opencode.subprocess.run = orig_run


async def test_opencode_session_payload_and_steer() -> None:
    att_dir = TMP / "session-cases"
    att_dir.mkdir(parents=True, exist_ok=True)
    good = make_image_with_ffmpeg(att_dir / "shore.jpg", color="blue", size="80x60")
    bad = att_dir / "bird.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 292)

    class StubOpenCodeSession(ps.OpenCodeSession):
        def __init__(self, model: str, model_rows: list[dict]):
            super().__init__("ada", model=model)
            self.state = "running"
            self.proc = type("FakeProc", (), {"returncode": None, "pid": 1234})()
            self.thread_id = "oc-thread-1"
            self._port = 9999
            self._model_rows = model_rows
            self.sent_requests: list[tuple[str, str, dict | None]] = []
            self.emitted: list[dict] = []

        def save(self) -> None:
            return None

        async def emit(self, event: dict) -> dict:
            self.seq += 1
            event["seq"] = self.seq
            self.emitted.append(dict(event))
            return event

        async def _request(self, method: str, path: str, body: dict | None = None,
                           timeout: float | None = None):
            self.sent_requests.append((method, path, body))
            if method == "GET" and path == "/api/model":
                return self._model_rows
            return {"id": "inbox-1"}

        async def _http(self, method: str, path: str, body: dict | None = None,
                        timeout: float | None = None):
            if path == "/api/session/active":
                return 200, {"data": {self.thread_id: True}}
            return 200, {}

    # A. Vision model + 1 good JPEG + 1 bad PNG -> sends good only, tells agent, emits structured omission.
    vision_rows = [{"providerID": "fireworks-ai", "id": "accounts/fireworks/models/vlm",
                    "capabilities": {"input": ["text", "image"]}}]
    sess = StubOpenCodeSession("fireworks-ai/accounts/fireworks/models/vlm", vision_rows)
    await sess.send_message("Check these two", [att_dict(good, "image/jpeg"), att_dict(bad, "image/png")],
                            dispatch_id="disp-1")
    prompt_post = [b for m, p, b in sess.sent_requests if m == "POST" and p.endswith("/prompt")][0]
    omitted_evs = [e for e in sess.emitted if e.get("type") == "broker.attachment_omitted"]
    check("vision OpenCode sends only good image inline",
          [f["name"] for f in prompt_post.get("files") or []], ["shore.jpg"])
    check("vision OpenCode tells agent about omitted image only",
          ("bird.png" in prompt_post["text"], "shore.jpg" in prompt_post["text"].split("OpenCode continued without")[-1]),
          (True, False))
    check("vision OpenCode emits structured broker.attachment_omitted",
          (len(omitted_evs), omitted_evs[0]["attachments"], omitted_evs[0].get("dispatch_id")),
          (1, [{"path": str(bad), "name": "bird.png", "reason": "damaged"}], "disp-1"))

    # B. Text-only model + valid JPEG -> sends NO files, tells agent text-only, emits reason='text_only'.
    text_rows = [{"providerID": "fireworks-ai", "id": "accounts/fireworks/models/text-only",
                  "capabilities": {"input": ["text"]}}]
    sess_txt = StubOpenCodeSession("fireworks-ai/accounts/fireworks/models/text-only", text_rows)
    await sess_txt.send_message("Describe this", [att_dict(good, "image/jpeg")], dispatch_id="disp-2")
    prompt_txt = [b for m, p, b in sess_txt.sent_requests if m == "POST" and p.endswith("/prompt")][0]
    omitted_txt = [e for e in sess_txt.emitted if e.get("type") == "broker.attachment_omitted"]
    check("text-only OpenCode omits valid image from files[]", "files" in prompt_txt, False)
    check("text-only OpenCode tells agent model accepts text only",
          "this model accepts text only" in prompt_txt["text"] and "shore.jpg" in prompt_txt["text"],
          True)
    check("text-only OpenCode emits reason='text_only'",
          (len(omitted_txt), omitted_txt[0]["attachments"]),
          (1, [{"path": str(good), "name": "shore.jpg", "reason": "text_only"}]))

    # C. Steer with damaged image also emits broker.attachment_omitted with steer dispatch_id.
    sess._turn_active = True
    steer_seq = await sess.steer("Also look at this", [att_dict(bad, "image/png")], dispatch_id="steer-1")
    steer_omitted = [e for e in sess.emitted
                     if e.get("type") == "broker.attachment_omitted" and e.get("dispatch_id") == "steer-1"]
    check("steered message with damaged image emits structured omission",
          (steer_seq is not None, len(steer_omitted),
           steer_omitted[0]["attachments"][0]["reason"] if steer_omitted else None),
          (True, 1, "damaged"))

    # D. Healthy unsupported image (HEIC) + damaged PNG + good JPEG in one message:
    #    sends good JPEG, emits per-file honest reasons, tells agent two separate honest sentences.
    heic = att_dir / "sunset.heic"
    heic.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64)
    sess_mix = StubOpenCodeSession("fireworks-ai/accounts/fireworks/models/vlm", vision_rows)
    await sess_mix.send_message(
        "Three photos",
        [att_dict(good, "image/jpeg"), att_dict(bad, "image/png"),
         {"path": str(heic), "name": "sunset.heic", "size": heic.stat().st_size, "type": "image/heic"}],
        dispatch_id="disp-mix",
    )
    prompt_mix = [b for m, p, b in sess_mix.sent_requests if m == "POST" and p.endswith("/prompt")][0]
    omitted_mix = [e for e in sess_mix.emitted if e.get("type") == "broker.attachment_omitted"]
    check("mixed message sends good image and emits distinct damaged + unsupported reasons",
          ([f["name"] for f in prompt_mix.get("files") or []],
           [(a["name"], a["reason"]) for a in omitted_mix[0]["attachments"]]),
          (["shore.jpg"], [("bird.png", "damaged"), ("sunset.heic", "unsupported")]))
    check("mixed message tells agent separate honest sentences (HEIC never called damaged)",
          ("the attachments could not be read): bird.png." in prompt_mix["text"],
           "this kind of image can't be sent yet): sunset.heic." in prompt_mix["text"],
           "bird.png, sunset.heic" in prompt_mix["text"]),
          (True, True, False))

    # E. Too-large valid photo (81MP) and timed-out conversion emit their own honest reasons.
    huge = make_image_with_ffmpeg(att_dir / "pano.png", color="green", size="9000x9000")
    sess_big = StubOpenCodeSession("fireworks-ai/accounts/fireworks/models/vlm", vision_rows)
    await sess_big.send_message("Big photo", [att_dict(huge, "image/png")], dispatch_id="disp-big")
    prompt_big = [b for m, p, b in sess_big.sent_requests if m == "POST" and p.endswith("/prompt")][0]
    omitted_big = [e for e in sess_big.emitted if e.get("type") == "broker.attachment_omitted"]
    check("81MP valid photo emits reason='too_large' and honest agent notice",
          (omitted_big[0]["attachments"][0]["reason"],
           "the image is too large to send): pano.png." in prompt_big["text"]),
          ("too_large", True))

    orig_prep = opencode.prepare_inline_image
    try:
        opencode.prepare_inline_image = lambda _img: (None, "timed_out")
        sess_to = StubOpenCodeSession("fireworks-ai/accounts/fireworks/models/vlm", vision_rows)
        await sess_to.send_message("Slow photo", [att_dict(good, "image/jpeg")], dispatch_id="disp-to")
        prompt_to = [b for m, p, b in sess_to.sent_requests if m == "POST" and p.endswith("/prompt")][0]
        omitted_to = [e for e in sess_to.emitted if e.get("type") == "broker.attachment_omitted"]
        check("timed-out conversion emits reason='timed_out' and honest agent notice",
              (omitted_to[0]["attachments"][0]["reason"],
               "converting the image timed out): shore.jpg." in prompt_to["text"]),
              ("timed_out", True))
    finally:
        opencode.prepare_inline_image = orig_prep


class FakeSession:
    n = 0

    def __init__(self, agent: str, provider: str, script: list[dict], *,
                 step_delay: float = 0.002):
        FakeSession.n += 1
        self.agent = agent
        self.provider = provider
        self.id = f"img-sess-{FakeSession.n}"
        self.model = None
        self.subs: set[asyncio.Queue] = set()
        self.script = list(script)
        self.step_delay = step_delay
        self.prompts: list[tuple[str, list[dict]]] = []
        self.background_tasks: list[dict] = []
        self.state = "running"
        self.seq = 0
        self.stopped = False

    def watch(self, q: asyncio.Queue) -> None:
        self.subs.add(q)

    def unwatch(self, q: asyncio.Queue) -> None:
        self.subs.discard(q)

    def replay(self, since: int = 0) -> list[dict]:
        return []

    def working_behind(self) -> bool:
        return False

    def busy(self) -> bool:
        return False

    def is_live(self) -> bool:
        return self.state == "running"

    def save(self) -> None:
        return None

    async def stop(self, reason: str | None = None) -> None:
        self.stopped = True
        self.state = "exited"

    async def send_message(self, text: str, attachments: list[dict] | None = None) -> int:
        self.prompts.append((text, list(attachments or [])))
        self.seq += 1
        events = list(self.script)

        async def pump() -> None:
            for ev in events:
                await asyncio.sleep(self.step_delay)
                self.seq += 1
                item = {**ev, "seq": self.seq}
                for q in list(self.subs):
                    q.put_nowait(item)

        asyncio.create_task(pump())
        return self.seq


class FakeBroker:
    def __init__(self) -> None:
        self.sessions: dict[str, FakeSession] = {}
        self.scripts: list[list[dict]] = []
        self.agent_scripts: dict[str, list[list[dict]]] = {}
        self.starts: list[dict] = []
        self.stopping = False
        self.remote = False
        self._active_sessions: dict[str, FakeSession] = {}

    def queue_script(self, events: list[dict], *, agent: str | None = None) -> None:
        if agent:
            self.agent_scripts.setdefault(agent, []).append(events)
        else:
            self.scripts.append(events)

    async def start_session(self, agent: str, session_id: str | None = None, *,
                            resume: bool = False, provider: str | None = None,
                            model: str | None = None, effort: str | None = None,
                            loam_thread_id: str | None = None):
        if self.agent_scripts.get(agent):
            script = self.agent_scripts[agent].pop(0)
        elif self.scripts:
            script = self.scripts.pop(0)
        else:
            script = [
                {"type": "assistant", "parent_tool_use_id": None,
                 "message": {"role": "assistant", "content": [{"type": "text", "text": "OK."}]}},
                {"type": "result", "parent_tool_use_id": None, "subtype": "success",
                 "is_error": False, "num_turns": 1},
            ]
        if resume and session_id and session_id in self._active_sessions:
            sess = self._active_sessions[session_id]
            sess.script = list(script)
            sess.state = "running"
        else:
            sess = FakeSession(agent, provider or "opencode", script)
            self._active_sessions[sess.id] = sess
        self.sessions[sess.id] = sess
        self.starts.append({
            "agent": agent, "session_id": session_id, "resume": resume,
            "provider": provider, "model": model, "new_id": sess.id,
        })
        return sess


async def wait_idle(eng, tid: str, persona: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        worker = eng.workers.get((tid, persona))
        if (tid, persona) not in eng.turns and (worker is None or worker.done()):
            await asyncio.sleep(0.02)
            if (tid, persona) not in eng.turns:
                return
        await asyncio.sleep(0.01)
    raise AssertionError(f"Timed out waiting for {(tid, persona)} to settle")


async def test_thread_engine_and_rescue() -> None:
    att_dir = cfg.ATTACHMENT_ROOT / "loam-ui" / "2026-12-17"
    good_jpg = make_image_with_ffmpeg(att_dir / "shore.jpg", color="blue", size="80x60")
    bad_png = att_dir / "bird.png"
    bad_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 292)
    other_jpg = make_image_with_ffmpeg(att_dir / "ridge.jpg", color="green", size="80x60")

    broker = FakeBroker()
    eng = engine_mod.ThreadEngine(broker)
    orig_defaults = threads.persona_defaults
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "opencode",
        "model": "fireworks-ai/accounts/fireworks/models/vlm" if (override or "opencode") == "opencode" else "claude-sonnet-4-6",
        "effort": None,
    }
    try:
        def make_thread(title: str, engine: str = "opencode") -> str:
            t = threads.create("ada", title)
            threads.update(t["id"], engines={"ada": engine})
            return t["id"]

        # 1. Two images sent, one omitted pre-send on OpenCode -> normal reply,
        #    ZERO failure mark, only bad image marked, live SSE emitted, survives reload,
        #    vault Markdown record untouched.
        tid = make_thread("Two photos", "opencode")
        sse_q = eng.listen(tid)
        broker.queue_script([
            {"type": "broker.attachment_omitted",
             "attachments": [{"path": str(bad_png), "name": "bird.png", "reason": "damaged"}],
             "text": "OpenCode continued without these images (the attachments could not be read): bird.png."},
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Only shore.jpg came through."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        m1 = eng.post_person(tid, "Look at these two",
                             attachments=[att_dict(good_jpg, "image/jpeg"), att_dict(bad_png, "image/png")])
        await wait_idle(eng, tid, "ada")
        eng.unlisten(tid, sse_q)

        sse_events = []
        while not sse_q.empty():
            sse_events.append(sse_q.get_nowait())
        att_evs = [e for e in sse_events if e.get("type") == "attachment.undelivered"]
        check("omitted image does NOT create a failure mark on a working reply",
              eng.marks_for(tid), [])
        check("live attachment.undelivered SSE emitted for bad image only",
              (len(att_evs), att_evs[0]["message_id"], att_evs[0]["path"],
               att_evs[0]["persona"], att_evs[0]["reason"]),
              (1, m1["id"], str(bad_png), "ada", "damaged"))

        # Check reload persistence via HTTP GET /v1/threads/<id> (and vault Markdown clean).
        class FakeWriter:
            def __init__(self) -> None:
                self.chunks: list[bytes] = []

            def write(self, data: bytes) -> None:
                self.chunks.append(data)

            async def drain(self) -> None:
                return None

            def json(self):
                raw = b"".join(self.chunks).decode()
                return int(raw.split()[1]), json.loads(raw.split("\r\n\r\n", 1)[1])

        srv = broker_mod.Server(broker)
        srv.threads = eng
        w = FakeWriter()
        await srv.threads_route("GET", [tid], {}, {}, w)
        http_status, http_body = w.json()
        owner_msg = next(m for m in http_body["messages"] if m["id"] == m1["id"])
        _, _, rec_path = threads.read(tid)
        check("GET /v1/threads/<id> returns undelivered on bad image only (survives reload)",
              (http_status, "undelivered" in owner_msg["attachments"][0],
               [(u["persona"], u["reason"]) for u in owner_msg["attachments"][1].get("undelivered", [])]),
              (200, False, [("ada", "damaged")]))
        check("vault Markdown record stays untouched by undelivered state",
              "undelivered" in rec_path.read_text(encoding="utf-8"), False)

        # 1b. Unsupported image format flows through ThreadEngine with reason='unsupported'
        #     (SSE + GET /v1/threads/<id> persistence, zero failure mark, never called damaged).
        tid_unsup = make_thread("Unsupported photo", "opencode")
        sse_u = eng.listen(tid_unsup)
        broker.queue_script([
            {"type": "broker.attachment_omitted",
             "attachments": [{"path": str(other_jpg), "name": "ridge.jpg", "reason": "unsupported"}],
             "text": "OpenCode continued without these images (this kind of image can't be sent yet): ridge.jpg."},
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "I can't read that format yet."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        m_u = eng.post_person(tid_unsup, "Check this photo", attachments=[att_dict(other_jpg, "image/jpeg")])
        await wait_idle(eng, tid_unsup, "ada")
        eng.unlisten(tid_unsup, sse_u)
        u_evs = []
        while not sse_u.empty():
            ev = sse_u.get_nowait()
            if ev.get("type") == "attachment.undelivered":
                u_evs.append(ev)
        w_u = FakeWriter()
        await srv.threads_route("GET", [tid_unsup], {}, {}, w_u)
        _, body_u = w_u.json()
        msg_u = next(m for m in body_u["messages"] if m["id"] == m_u["id"])
        check("unsupported image emits live SSE and persists reason='unsupported' without failure mark",
              (eng.marks_for(tid_unsup), len(u_evs), u_evs[0]["reason"] if u_evs else None,
               [(u["persona"], u["reason"]) for u in msg_u["attachments"][0].get("undelivered", [])]),
              ([], 1, "unsupported", [("ada", "unsupported")]))

        # 2. Omitted image does NOT hide 'ended without a reply' if the turn posts nothing.
        tid_empty = make_thread("Empty after omission", "opencode")
        broker.queue_script([
            {"type": "broker.attachment_omitted",
             "attachments": [{"path": str(bad_png), "name": "bird.png", "reason": "damaged"}],
             "text": "OpenCode continued without these images (the attachments could not be read): bird.png."},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        m_emp = eng.post_person(tid_empty, "Empty reply test",
                                attachments=[att_dict(bad_png, "image/png")])
        await wait_idle(eng, tid_empty, "ada")
        marks_emp = eng.marks_for(tid_empty)
        check("omitted image does not hide empty-reply failure mark",
              (len(marks_emp), marks_emp[0].get("kind"), marks_emp[0].get("retryable"),
               len(threads.undelivered_for(tid_empty).get(m_emp["id"], {}))),
              (1, "empty", True, 1))

        # 3. Multi-agent chat: @ada (OpenCode) misses image, @iris (Claude) gets it -> only Ada named.
        tid_multi = make_thread("Multi agent", "opencode")
        threads.update(tid_multi, add=["iris"], engines={"ada": "opencode", "iris": "claude-code"})
        broker.queue_script([
            {"type": "broker.attachment_omitted",
             "attachments": [{"path": str(bad_png), "name": "bird.png", "reason": "text_only"}],
             "text": "OpenCode continued without these images (this model accepts text only): bird.png."},
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "I can't see images."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ], agent="ada")
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "I see it fine."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ], agent="iris")
        m_multi = eng.post_person(tid_multi, "@ada @iris look",
                                  attachments=[att_dict(bad_png, "image/png")])
        await wait_idle(eng, tid_multi, "ada")
        await wait_idle(eng, tid_multi, "iris")
        multi_undel = threads.undelivered_for(tid_multi)[m_multi["id"]][str(bad_png)]
        check("multi-agent thread names only the agent that missed the image",
              [(u["persona"], u["reason"]) for u in multi_undel],
              [("ada", "text_only")])

        # 4. Stuck-chat rescue A: OpenCode provider refuses an image that got through
        #    (bad_attachment) -> image marked, session poisoned, NEXT turn starts fresh
        #    with handoff summary + recent window and succeeds without replaying image!
        tid_stuck = make_thread("Stuck rescue A", "opencode")
        # Seed a prior handoff summary so we verify the fresh session carries it.
        saved_handoffs = threads.load_state("handoffs.json")
        saved_handoffs.setdefault(tid_stuck, {})["ada"] = {
            "text": "Earlier we planned Saturday's trail walk.",
            "through": "m0",
            "at": threads.now_iso(),
            "session_id": "older-sess",
            "source_due": 0,
            "workspace_digest": __import__("hashlib").sha256(b"").hexdigest(),
        }
        threads.save_state("handoffs.json", saved_handoffs)

        starts_before = len(broker.starts)
        broker.queue_script([
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "HTTP 400 Bad Request: Failed to decode image"},
        ])
        m_bad = eng.post_person(tid_stuck, "What is on this trail?",
                                attachments=[att_dict(other_jpg, "image/jpeg")])
        await wait_idle(eng, tid_stuck, "ada")
        kept_after_fail = threads.session_for(tid_stuck, "ada")
        s1_id = kept_after_fail["session_id"]
        marks_stuck = eng.marks_for(tid_stuck)
        undel_stuck = threads.undelivered_for(tid_stuck).get(m_bad["id"], {}).get(str(other_jpg), [])
        check("OpenCode bad_attachment marks thumbnail, keeps non-retryable mark, poisons session",
              (marks_stuck[0]["kind"], marks_stuck[0].get("retryable"),
               [(u["persona"], u["reason"]) for u in undel_stuck],
               kept_after_fail.get("poisoned")),
              ("bad_attachment", None, [("ada", "damaged")], "bad_attachment"))

        # Next turn: plain follow-up must start a fresh session with summary + text window!
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Back online on a fresh session!"}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_stuck, "Never mind the photo, which trail is best?")
        await wait_idle(eng, tid_stuck, "ada")
        new_starts = broker.starts[starts_before:]
        s2_id = new_starts[-1]["new_id"]
        s2_sess = broker._active_sessions[s2_id]
        kept_after_ok = threads.session_for(tid_stuck, "ada")
        check("next turn after OpenCode bad_attachment starts fresh session, closes old, carries summary, clears poisoned",
              (new_starts[-1]["resume"], s2_id != s1_id, broker._active_sessions[s1_id].stopped,
               "Earlier we planned Saturday's trail walk." in s2_sess.prompts[0][0],
               s2_sess.prompts[0][1] == [],
               kept_after_ok.get("session_id") == s2_id,
               kept_after_ok.get("poisoned")),
              (False, True, True, True, True, True, None))

        # 5. Stuck-chat rescue B: pre-existing stuck OpenCode session (poisoned before deploy,
        #    no poisoned flag in sessions.json and no mark in marks.json) fails on a plain
        #    text follow-up with bad_attachment -> immediately rescues via _RetryFresh!
        tid_pre = make_thread("Already stuck chat", "opencode")
        old_sess = FakeSession("ada", "opencode", [])
        broker._active_sessions[old_sess.id] = old_sess
        broker.sessions[old_sess.id] = old_sess
        threads.remember_session(tid_pre, "ada", old_sess.id, "opencode", "m0")

        starts_pre = len(broker.starts)
        # Attempt 1 on resumed old_sess fails replaying earlier bad image; Attempt 2 on fresh session succeeds.
        broker.queue_script([
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "HTTP 400: cannot identify image file"},
        ])
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Unstuck right away!"}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_pre, "Can you hear me now?")
        await wait_idle(eng, tid_pre, "ada")
        pre_starts = broker.starts[starts_pre:]
        _, pre_msgs, _ = threads.read(tid_pre)
        check("pre-existing stuck OpenCode session auto-rescues on first text follow-up via fresh session",
              (len(pre_starts), pre_starts[0]["resume"], pre_starts[1]["resume"],
               pre_starts[1]["new_id"] != old_sess.id, eng.marks_for(tid_pre),
               [m["text"] for m in pre_msgs if m["author"] == "ada"]),
              (2, True, False, True, [], ["Unstuck right away!"]))

        # 6. Other three providers (Claude Code, Codex, Antigravity): bad_attachment marks thumbnail too!
        for prov in ("claude-code", "codex", "antigravity"):
            tid_p = make_thread(f"Bad image on {prov}", prov)
            broker.queue_script([
                {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
                 "is_error": True, "result": "400 invalid_image: could not process image"},
            ])
            mp = eng.post_person(tid_p, "See this", attachments=[att_dict(other_jpg, "image/jpeg")])
            await wait_idle(eng, tid_p, "ada")
            undel_p = threads.undelivered_for(tid_p).get(mp["id"], {}).get(str(other_jpg), [])
            marks_p = eng.marks_for(tid_p)
            check(f"{prov}: bad_attachment marks thumbnail and keeps failure mark",
                  (marks_p[0]["kind"], [(u["persona"], u["reason"]) for u in undel_p]),
                  ("bad_attachment", [("ada", "damaged")]))

        # 7. Retry after switching to a working model clears the undelivered mark cleanly.
        tid_clr = make_thread("Clear on retry", "opencode")
        broker.queue_script([
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "400: this model does not support image input"},
        ])
        m_clr = eng.post_person(tid_clr, "Look", attachments=[att_dict(good_jpg, "image/jpeg")])
        await wait_idle(eng, tid_clr, "ada")
        check("provider text-only refusal marks reason='text_only'",
              [(u["persona"], u["reason"]) for u in threads.undelivered_for(tid_clr)[m_clr["id"]][str(good_jpg)]],
              [("ada", "text_only")])
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Now I see it."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        eng.retry_turn(tid_clr, "ada", m_clr["id"])
        await wait_idle(eng, tid_clr, "ada")
        check("successful retry clears prior undelivered mark for that persona",
              threads.undelivered_for(tid_clr), {})

        # 8. Deleting a thread prunes undelivered.json.
        threads.delete(tid)
        check("threads.delete prunes undelivered.json",
              threads.undelivered_for(tid), {})

        # 8b. HTTP GET /v1/threads/<id> returns decorated undelivered attachment across reload,
        #     and pre-existing Part 1 bad_attachment mark forces a fresh OpenCode session.
        tid_p1 = make_thread("Part 1 stuck chat", "opencode")
        old_p1 = FakeSession("ada", "opencode", [])
        broker._active_sessions[old_p1.id] = old_p1
        broker.sessions[old_p1.id] = old_p1
        threads.remember_session(tid_p1, "ada", old_p1.id, "opencode", "m0")
        eng.mark(tid_p1, "ada", "Ada's turn failed: OpenCode couldn't read the attachment",
                 kind="bad_attachment", provider="opencode")
        starts_p1 = len(broker.starts)
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Fresh from Part 1 mark."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_p1, "Try again without image")
        await wait_idle(eng, tid_p1, "ada")
        p1_starts = broker.starts[starts_p1:]
        check("Part 1 bad_attachment mark forces fresh OpenCode session on next turn",
              (len(p1_starts), p1_starts[0]["resume"], p1_starts[0]["new_id"] != old_p1.id),
              (1, False, True))

        # 9. Classifier recognizes Fireworks/PIL/text-only image refusal messages.
        for sample, want_text_only in [
            ("HTTP 400: Failed to decode image", False),
            ("cannot identify image file <_io.BytesIO>", False),
            ("OSError: image file is truncated (42 bytes not processed)", False),
            ("This model does not support image input", True),
            ("image_url is not supported by this model", True),
        ]:
            f = failures.classify("opencode", raw_error=sample, retryable=True)
            check(f"classifier maps {sample[:40]!r} to bad_attachment",
                  (f.kind, f.retryable, failures.is_text_only_image_error(sample)),
                  ("bad_attachment", False, want_text_only))
    finally:
        threads.persona_defaults = orig_defaults


def main() -> int:
    try:
        test_inline_image_sanitization()
        asyncio.run(test_opencode_session_payload_and_steer())
        asyncio.run(test_thread_engine_and_rescue())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
