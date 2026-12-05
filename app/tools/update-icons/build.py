#!/usr/bin/env python3
"""Render and encode Loam's bundled 3D update icons using headless Blender + libwebp.

Outputs:
  Default sprout -> app/public/assets/update-icon/sprout-{arrival,loop,still}.webp
  Latte cup      -> app/public/themes/latte/update-icon-{arrival,loop,still}.webp

Requirements:
  - blender (>= 4.0)
  - ffmpeg (for edge-preserving bilateral RGB denoise with alpha preserved)
  - cwebp, webpmux (from the `webp` package)

Usage:
  python3 app/tools/update-icons/build.py [--which all|sprout|latte] \
    [--work /tmp/loam-update-icons] [--threads 3] [--size 180] [--samples 64] \
    [--quality 82] [--alpha-quality 92] [--beauty-dir /path/to/beauty]
"""
import argparse
import glob
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
SPROUT_DEST = os.path.join(REPO_ROOT, "app", "public", "assets", "update-icon")
LATTE_DEST = os.path.join(REPO_ROOT, "app", "public", "themes", "latte")

FRAME_MS = 50  # 20 fps -> sprout: 50 arrival (2.5 s), 120 loop (6.0 s); latte: 30 arrival (1.5 s), 120 loop (6.0 s)


def run(cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def denoise_pngs(in_pat, out_pat, sigma_s, sigma_r):
    """Apply edge-preserving bilateral denoise to RGB only, leaving the exact
    Cycles straight-alpha channel untouched so transparent edges stay clean."""
    os.makedirs(os.path.dirname(out_pat), exist_ok=True)
    vf = (
        f"split[rgb][a];"
        f"[rgb]format=rgb24,bilateral=sigmaS={sigma_s}:sigmaR={sigma_r}[drgb];"
        f"[a]alphaextract[da];"
        f"[drgb][da]alphamerge,format=rgba"
    )
    run(["ffmpeg", "-y", "-loglevel", "error", "-start_number", "0",
         "-i", in_pat, "-filter_complex", vf, "-start_number", "0", out_pat])


def denoise_single(src_png, dst_png, sigma_s, sigma_r):
    os.makedirs(os.path.dirname(dst_png), exist_ok=True)
    vf = (
        f"split[rgb][a];"
        f"[rgb]format=rgb24,bilateral=sigmaS={sigma_s}:sigmaR={sigma_r}[drgb];"
        f"[a]alphaextract[da];"
        f"[drgb][da]alphamerge,format=rgba"
    )
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", src_png, "-filter_complex", vf, dst_png])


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

    sigma_s, sigma_r = (1.8, 0.08) if kind == "latte" else (0.8, 0.032)
    clean_dir = os.path.join(work_dir, "clean")
    denoise_single(os.path.join(work_dir, f"{kind}-still.png"),
                   os.path.join(clean_dir, f"{kind}-still.png"), sigma_s, sigma_r)
    denoise_pngs(os.path.join(work_dir, f"{kind}-arrival", "frame_%03d.png"),
                 os.path.join(clean_dir, f"{kind}-arrival", "frame_%03d.png"), sigma_s, sigma_r)
    denoise_pngs(os.path.join(work_dir, f"{kind}-loop", "frame_%03d.png"),
                 os.path.join(clean_dir, f"{kind}-loop", "frame_%03d.png"), sigma_s, sigma_r)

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
    p.add_argument("--samples", type=int, default=64)
    p.add_argument("--quality", type=int, default=82)
    p.add_argument("--still-quality", type=int, default=90)
    p.add_argument("--alpha-quality", type=int, default=98)
    p.add_argument("--beauty-dir", default=None)
    p.add_argument("--beauty-size", type=int, default=512)
    p.add_argument("--beauty-samples", type=int, default=128)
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
