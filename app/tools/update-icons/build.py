#!/usr/bin/env python3
"""Render and encode Loam's bundled 3D update icons using headless Blender + libwebp.

Outputs:
  Default sprout -> app/public/assets/update-icon/sprout-{arrival,loop,still}.webp
  Latte cup      -> app/public/themes/latte/update-icon-{arrival,loop,still}.webp

Requirements:
  - blender (>= 4.0) with numpy available to its Python
  - python3 with Pillow and numpy (scipy optional; speeds up alpha edge padding)
  - ffmpeg (with `nlmeans` filter for edge-preserving spatial RGB denoising)
  - cwebp, webpmux (from the `webp` package)

Usage:
  python3 app/tools/update-icons/build.py [--which all|sprout|latte] \
    [--work /tmp/loam-update-icons] [--threads 3] [--size 180] [--samples 144] \
    [--still-quality 90] [--alpha-quality 98] [--beauty-dir /path/to/beauty]
"""
import argparse
import glob
import os
import subprocess
import tempfile

import numpy as np
from PIL import Image

try:
    from scipy.ndimage import distance_transform_edt as _edt
except ImportError:
    _edt = None

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
SPROUT_DEST = os.path.join(REPO_ROOT, "app", "public", "assets", "update-icon")
LATTE_DEST = os.path.join(REPO_ROOT, "app", "public", "themes", "latte")

FRAME_MS = 50  # 20 fps -> sprout: 80 arrival (4.0 s), 120 loop (6.0 s); latte: 80 arrival (4.0 s), 120 loop (6.0 s)


def run(cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def _pad_transparent_rgb(rgba, alpha_thresh=10, fallback_iters=14):
    """Fill RGB of transparent pixels from their nearest visible neighbour so
    spatial denoising never pulls black (0, 0, 0) halos across silhouette edges."""
    rgb = rgba[:, :, :3].copy()
    opaque = rgba[:, :, 3] > alpha_thresh
    if not opaque.any() or opaque.all():
        return rgb
    if _edt is not None:
        _, inds = _edt(~opaque, return_indices=True)
        rgb[~opaque] = rgb[inds[0][~opaque], inds[1][~opaque]]
        return rgb
    filled = opaque.copy()
    for _ in range(fallback_iters):
        if filled.all():
            break
        acc = np.zeros_like(rgb, dtype=np.uint16)
        cnt = np.zeros(filled.shape, dtype=np.uint8)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            sr = slice(max(0, -dy), rgb.shape[0] - max(0, dy))
            sc = slice(max(0, -dx), rgb.shape[1] - max(0, dx))
            dr = slice(max(0, dy), rgb.shape[0] - max(0, -dy))
            dc = slice(max(0, dx), rgb.shape[1] - max(0, -dx))
            m = filled[sr, sc]
            acc[dr, dc] += rgb[sr, sc] * m[..., None]
            cnt[dr, dc] += m
        upd = (~filled) & (cnt > 0)
        if not upd.any():
            break
        rgb[upd] = (acc[upd] // cnt[upd, None]).astype(np.uint8)
        filled[upd] = True
    return rgb


def denoise_single(src_png, dst_png, strength, patch, research):
    """Alpha-safe per-frame spatial non-local-means RGB denoise. Leaves the exact
    Cycles straight-alpha channel untouched and keeps arrival(last) == loop(0)."""
    os.makedirs(os.path.dirname(dst_png), exist_ok=True)
    rgba = np.array(Image.open(src_png).convert("RGBA"))
    padded = _pad_transparent_rgb(rgba)
    with tempfile.TemporaryDirectory(prefix="loam-dn-") as tmp_dir:
        p_in = os.path.join(tmp_dir, "in.png")
        p_out = os.path.join(tmp_dir, "out.png")
        Image.fromarray(padded, "RGB").save(p_in)
        subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error", "-i", p_in,
            "-vf", f"nlmeans=s={strength}:p={patch}:r={research}",
            p_out,
        ], check=True)
        drgb = np.array(Image.open(p_out).convert("RGB"))
    Image.fromarray(np.dstack([drgb, rgba[:, :, 3]]), "RGBA").save(dst_png)


def denoise_dir(in_dir, out_dir, strength, patch, research):
    """Batch-denoise frame_%03d.png with alpha-safe RGB padding and spatial nlmeans."""
    os.makedirs(out_dir, exist_ok=True)
    frames = sorted(glob.glob(os.path.join(in_dir, "frame_*.png")))
    if not frames:
        raise RuntimeError(f"No PNG frames found in {in_dir}")
    alphas = []
    with tempfile.TemporaryDirectory(prefix="loam-dn-seq-") as tmp_dir:
        in_seq = os.path.join(tmp_dir, "in")
        out_seq = os.path.join(tmp_dir, "out")
        os.makedirs(in_seq)
        os.makedirs(out_seq)
        for idx, src in enumerate(frames):
            rgba = np.array(Image.open(src).convert("RGBA"))
            alphas.append((os.path.basename(src), rgba[:, :, 3]))
            Image.fromarray(_pad_transparent_rgb(rgba), "RGB").save(
                os.path.join(in_seq, f"frame_{idx:03d}.png")
            )
        run([
            "ffmpeg", "-y", "-loglevel", "error",
            "-start_number", "0", "-i", os.path.join(in_seq, "frame_%03d.png"),
            "-vf", f"nlmeans=s={strength}:p={patch}:r={research}",
            "-start_number", "0", os.path.join(out_seq, "frame_%03d.png"),
        ])
        for idx, (base, alpha) in enumerate(alphas):
            drgb = np.array(Image.open(os.path.join(out_seq, f"frame_{idx:03d}.png")).convert("RGB"))
            Image.fromarray(np.dstack([drgb, alpha]), "RGBA").save(os.path.join(out_dir, base))


def encode_still(src_png, dst_webp, quality=90, alpha_q=98):
    os.makedirs(os.path.dirname(dst_webp), exist_ok=True)
    run([
        "cwebp", "-quiet", "-m", "6",
        "-q", str(quality),
        "-alpha_q", str(alpha_q),
        "-alpha_filter", "best",
        src_png, "-o", dst_webp,
    ])


def encode_anim(frames_dir, dst_webp, loop_count, frame_ms=FRAME_MS, quality=76, alpha_q=80):
    os.makedirs(os.path.dirname(dst_webp), exist_ok=True)
    frames = sorted(glob.glob(os.path.join(frames_dir, "frame_*.png")))
    if not frames:
        raise RuntimeError(f"No PNG frames found in {frames_dir}")
    # Encode per-frame with controlled lossy alpha_q and mux with background dispose (+1)
    # so transparent frames stay small and never leave trails behind moving geometry.
    with tempfile.TemporaryDirectory(prefix="loam-webp-frames-") as tmp_dir:
        mux = ["webpmux"]
        for idx, src in enumerate(frames):
            wf = os.path.join(tmp_dir, f"f_{idx:03d}.webp")
            subprocess.run([
                "cwebp", "-quiet", "-m", "6",
                "-q", str(quality),
                "-alpha_q", str(alpha_q),
                "-alpha_filter", "best",
                src, "-o", wf,
            ], check=True)
            mux.extend(["-frame", wf, f"+{frame_ms}+0+0+1"])
        mux.extend(["-loop", str(loop_count), "-bgcolor", "0,0,0,0", "-o", dst_webp])
        run(mux)


def report_sizes(paths):
    total = 0
    for p in paths:
        sz = os.path.getsize(p)
        total += sz
        print(f"  {os.path.relpath(p, REPO_ROOT)}: {sz / 1024:.1f} KiB")
    print(f"  TOTAL: {total / 1024:.1f} KiB", flush=True)


def build_one(kind, script_name, work_dir, dest_dir, prefix, args):
    script = os.path.join(HERE, script_name)
    if not args.encode_only:
        run([
            "nice", "-n", "15",
            "blender", "--background", "--factory-startup",
            "-t", str(args.threads),
            "--python", script,
            "--",
            "--out", work_dir,
            "--mode", "all",
            "--size", str(args.size),
            "--samples", str(args.samples),
        ])
        if args.beauty_dir:
            run([
                "nice", "-n", "15",
                "blender", "--background", "--factory-startup",
                "-t", str(args.threads),
                "--python", script,
                "--",
                "--out", args.beauty_dir,
                "--mode", "beauty",
                "--beauty-size", str(args.beauty_size),
                "--beauty-samples", str(args.beauty_samples),
            ])

    # Non-local-means spatial denoising (hosts without Blender OpenImageDenoise):
    # smooths porcelain glaze & random-walk leaf SSS while preserving crisp rosetta edges.
    strength, patch, research = (3.3, 5, 11) if kind == "latte" else (2.2, 5, 9)
    clean_dir = os.path.join(work_dir, "clean")
    denoise_single(os.path.join(work_dir, f"{kind}-still.png"),
                   os.path.join(clean_dir, f"{kind}-still.png"), strength, patch, research)
    denoise_dir(os.path.join(work_dir, f"{kind}-arrival"),
                os.path.join(clean_dir, f"{kind}-arrival"), strength, patch, research)
    denoise_dir(os.path.join(work_dir, f"{kind}-loop"),
                os.path.join(clean_dir, f"{kind}-loop"), strength, patch, research)

    still_out = os.path.join(dest_dir, f"{prefix}-still.webp")
    arr_out = os.path.join(dest_dir, f"{prefix}-arrival.webp")
    loop_out = os.path.join(dest_dir, f"{prefix}-loop.webp")

    encode_still(os.path.join(clean_dir, f"{kind}-still.png"), still_out,
                 quality=args.still_quality, alpha_q=args.alpha_quality)
    encode_anim(os.path.join(clean_dir, f"{kind}-arrival"), arr_out,
                loop_count=1, quality=78, alpha_q=82)
    encode_anim(os.path.join(clean_dir, f"{kind}-loop"), loop_out,
                loop_count=0, quality=74, alpha_q=78)
    print(f"[{kind}] Encoded assets:")
    report_sizes([still_out, arr_out, loop_out])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--which", default="all", choices=("all", "sprout", "latte"))
    p.add_argument("--work", default=None, help="Working directory for PNG frame renders")
    p.add_argument("--threads", type=int, default=3)
    p.add_argument("--size", type=int, default=180)
    p.add_argument("--samples", type=int, default=144)
    p.add_argument("--quality", type=int, default=82)
    p.add_argument("--still-quality", type=int, default=90)
    p.add_argument("--alpha-quality", type=int, default=98)
    p.add_argument("--beauty-dir", default=None)
    p.add_argument("--beauty-size", type=int, default=512)
    p.add_argument("--beauty-samples", type=int, default=224)
    p.add_argument("--encode-only", action="store_true",
                   help="Re-encode WebP from existing PNG frames in --work")
    args = p.parse_args()

    work = args.work or tempfile.mkdtemp(prefix="loam-update-icons-")
    os.makedirs(work, exist_ok=True)
    if args.which in ("all", "sprout"):
        build_one("sprout", "render-sprout.py", work, SPROUT_DEST, "sprout", args)
    if args.which in ("all", "latte"):
        build_one("latte", "render-latte.py", work, LATTE_DEST, "update-icon", args)


if __name__ == "__main__":
    main()
