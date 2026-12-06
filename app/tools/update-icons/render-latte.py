#!/usr/bin/env python3
"""Headless Blender 4.x script to model, shade, and render Latte & Newspaper's
3D update icon (used when agent-shapes === 'latte-art'): a smooth, glossy warm
cream ceramic cup and saucer with a real 4.0 s barista rosetta pour arrival,
a seamless 6.0 s living loop (soft coffee shimmer, faint surface ripple, and
once-per-loop light draft bending the steam), and an exact arrival->loop seam.

Usage:
  blender --background --factory-startup -t 3 --python render-latte.py -- \
    --out /path/to/out [--mode beauty|all|arrival|loop|still] [--size 180] [--samples 160]
"""
import argparse
import math
import os
import sys

import bmesh
import bpy
try:
    import numpy as np
except ModuleNotFoundError:
    import site
    _user_site = site.getusersitepackages()
    if _user_site and os.path.isdir(_user_site) and _user_site not in sys.path:
        sys.path.append(_user_site)
    import numpy as np
from mathutils import Euler, Vector


ARRIVAL_FRAMES = 80  # 4.0 s at 20 fps (close-up on dark crema -> pour -> eased dolly-out)
LOOP_FRAMES = 120    # 6.0 s at 20 fps (strictly seamless)
FPS = 20

# Camera language matching render-sprout.py: pure parallel telephoto dolly (fixed 74 mm lens,
# zero orbit, zero shake) opening close above the dark crema and gliding to exact loop framing.
LOOP_CAM_LENS = 74.0
LOOP_CAM_TARGET = (0.08, 0.0, 0.96)
LOOP_CAM_OFFSET = (0.0, -6.18, 4.86)  # loc = (0.08, -6.18, 5.82), elev = 38.18 deg, d = 7.862
ARRIVAL_CAM_TARGET_START = (0.05, 0.03, 1.14)
ARRIVAL_CAM_DOLLY_SCALE = 0.67        # ~1.49x close-up: dark crema dominates even at 56 px

COFFEE_RADIUS = 0.918
COFFEE_BASE_Z = 1.118
COFFEE_YAW_RAD = math.radians(-4.0)
ROSETTA_RES = 512

# Subtle adaptive sample boost on close pour frames where the surface fills the frame
ARRIVAL_CLOSE_EXTRA_SAMPLES = 32


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="Output directory for PNG frames")
    parser.add_argument(
        "--mode",
        default="all",
        choices=("beauty", "all", "arrival", "loop", "still"),
    )
    parser.add_argument("--size", type=int, default=180, help="Square frame resolution")
    parser.add_argument("--beauty-size", type=int, default=512)
    parser.add_argument("--samples", type=int, default=144)
    parser.add_argument("--beauty-samples", type=int, default=224)
    return parser.parse_args(argv)


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def smoothstep(e0, e1, x):
    if e1 == e0:
        return 0.0 if x < e0 else 1.0
    t = clamp((x - e0) / (e1 - e0))
    return t * t * (3.0 - 2.0 * t)


def smootherstep(e0, e1, x):
    """C2 quintic ease (zero velocity and zero acceleration at both ends)."""
    if e1 == e0:
        return 0.0 if x < e0 else 1.0
    t = clamp((x - e0) / (e1 - e0))
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def np_smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def arrival_zoom_progress(u):
    """Smooth eased dolly-out progress in [0, 1] matching sprout's camera language:
    holds close above dark crema as the milk stream lands and blooms, then glides
    back smoothly through the pour and feathers into exact loop framing before u = 1."""
    return 0.5 * smoothstep(0.14, 0.96, u) + 0.5 * smootherstep(0.14, 0.96, u)


def set_camera_for_zoom(handles, zoom_p):
    """Pure parallel telephoto dolly (zero orbit, zero shake) using geometric
    distance interpolation for perceptually steady pull-back speed.
    At zoom_p >= 1.0, restores the exact loop camera transform."""
    cam = handles["cam"]
    cam.data.lens = LOOP_CAM_LENS
    t_end = handles["cam_target_loop"]
    off_end = handles["cam_offset_loop"]
    if zoom_p >= 1.0:
        cam.location = t_end + off_end
        cam.rotation_euler = (t_end - cam.location).to_track_quat("-Z", "Y").to_euler()
        return
    t_start = Vector(ARRIVAL_CAM_TARGET_START)
    dolly_scale = handles["dolly_scale"]
    scale = dolly_scale ** (1.0 - zoom_p)
    target = t_start.lerp(t_end, zoom_p)
    cam.location = target + off_end * scale
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()


def set_smooth(mesh):
    n = len(mesh.polygons)
    if n:
        mesh.polygons.foreach_set("use_smooth", [True] * n)
    mesh.update()


def srgb_to_linear(c):
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def hex_rgba(hex_str, alpha=1.0):
    h = hex_str.lstrip("#")
    r = srgb_to_linear(int(h[0:2], 16) / 255.0)
    g = srgb_to_linear(int(h[2:4], 16) / 255.0)
    b = srgb_to_linear(int(h[4:6], 16) / 255.0)
    return (r, g, b, alpha)


def configure_render(scene, size, samples):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.use_denoising = False
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.005
    scene.cycles.use_animated_seed = False
    scene.cycles.seed = 77
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 1
    scene.cycles.transmission_bounces = 0
    scene.cycles.transparent_max_bounces = 14
    scene.cycles.caustics_reflective = False
    scene.cycles.caustics_refractive = False
    scene.cycles.blur_glossy = 1.0
    scene.cycles.sample_clamp_direct = 8.0
    scene.cycles.sample_clamp_indirect = 1.5
    scene.cycles.pixel_filter_type = "GAUSSIAN"
    scene.cycles.filter_width = 1.65

    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS
    scene.render.film_transparent = True
    # Dynamic per-frame rosetta texture updates require fresh Cycles image upload
    scene.render.use_persistent_data = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 15

    scene.view_settings.view_transform = "AgX"
    for look_name in ("AgX - Punchy", "AgX - High Contrast", "AgX - Medium High Contrast", "None"):
        try:
            scene.view_settings.look = look_name
            break
        except TypeError:
            continue
    scene.view_settings.exposure = -0.02
    scene.view_settings.gamma = 1.0


def build_world(scene):
    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    map_r = nt.nodes.new("ShaderNodeMapRange")

    map_r.inputs["From Min"].default_value = -0.35
    map_r.inputs["From Max"].default_value = 0.85
    map_r.inputs["To Min"].default_value = 0.0
    map_r.inputs["To Max"].default_value = 1.0

    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = hex_rgba("#CEB89B")
    ramp.color_ramp.elements[1].position = 1.0
    ramp.color_ramp.elements[1].color = hex_rgba("#FAF1E4")

    bg.inputs["Strength"].default_value = 0.28

    nt.links.new(tex_coord.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], map_r.inputs["Value"])
    nt.links.new(map_r.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


# ---------------------------------------------------------------------------
# Procedural Barista Rosetta + Dynamic Pour Choreography (vectorized NumPy)
# ---------------------------------------------------------------------------

def _sd_curve_field(ax, y, pts, thicks):
    """Exact vectorized distance to piecewise-linear spine divided by interpolated width."""
    best_dn = np.full_like(ax, 9.0)
    best_s = np.zeros_like(ax)
    n = len(pts) - 1
    for k in range(n):
        x0, y0 = pts[k]
        x1, y1 = pts[k + 1]
        dx = x1 - x0
        dy = y1 - y0
        denom = dx * dx + dy * dy + 1e-12
        h = np.clip(((ax - x0) * dx + (y - y0) * dy) / denom, 0.0, 1.0)
        px = ax - (x0 + dx * h)
        py = y - (y0 + dy * h)
        d = np.sqrt(px * px + py * py)
        th = thicks[k] + (thicks[k + 1] - thicks[k]) * h
        dn = d / np.maximum(th, 1e-4)
        mask = dn < best_dn
        best_dn = np.where(mask, dn, best_dn)
        best_s = np.where(mask, (k + h) / n, best_s)
    return best_dn, best_s


def _make_wrap_arc(y_bot, rx, ry, theta_max, hook_in, t_root, t_belly, t_tip, belly_s=0.45, steps=28):
    """Smooth elliptical-vortex sweeping milk ribbon wrapping organically around the cup bowl."""
    pts, thicks = [], []
    yc = y_bot + ry
    for k in range(steps + 1):
        s = k / steps
        th_ang = -0.5 * math.pi + s * theta_max
        spiral = 1.0 - hook_in * (max(0.0, s - 0.48) / 0.52) ** 1.85
        x = rx * math.cos(th_ang) * spiral
        y = yc + ry * math.sin(th_ang) * (1.0 - 0.16 * hook_in * (s ** 2.1))
        pts.append((x, y))
        if s < belly_s:
            u = s / belly_s
            th = t_root + (t_belly - t_root) * (math.sin(u * math.pi * 0.5) ** 0.85)
        else:
            u = (s - belly_s) / (1.0 - belly_s)
            th = t_belly * ((1.0 - u) ** 1.50) + t_tip * u
        thicks.append(th)
    return pts, thicks


def _make_rosetta_frond(y_root, x_tip, y_tip, c1x_frac, c1y_off, c2x_frac, c2y_off,
                        t_root, t_belly, t_tip, belly_s=0.54, steps=18):
    """Cubic-Bezier barista rosetta leaf frond: pinched inner root, sweeping belly, crisp pointed tip."""
    p0 = (0.010, y_root)
    p1 = (x_tip * c1x_frac, y_root + c1y_off)
    p2 = (x_tip * c2x_frac, y_tip + c2y_off)
    p3 = (x_tip, y_tip)
    pts, thicks = [], []
    for k in range(steps + 1):
        s = k / steps
        mt = 1.0 - s
        x = mt ** 3 * p0[0] + 3 * mt ** 2 * s * p1[0] + 3 * mt * s ** 2 * p2[0] + s ** 3 * p3[0]
        y = mt ** 3 * p0[1] + 3 * mt ** 2 * s * p1[1] + 3 * mt * s ** 2 * p2[1] + s ** 3 * p3[1]
        pts.append((x, y))
        if s < belly_s:
            u = s / belly_s
            th = t_root + (t_belly - t_root) * (math.sin(u * math.pi * 0.5) ** 0.76)
        else:
            u = (s - belly_s) / (1.0 - belly_s)
            th = t_belly * math.sqrt(max(0.0, 1.0 - u * u)) * (1.0 - 0.34 * u) + t_tip * u
        thicks.append(th)
    return pts, thicks


def stream_target_uv(u):
    """Normalized coffee-disc landing coords (sx, sy) in [-1, 1]^2 for arrival u in [0, 1].
    +v points away from camera (far crown), -v toward camera (front lip pull-through exit)."""
    if u < 0.23:
        # Phase 1: stream lands at lower-center; white spot blooms and begins gentle wrap shimmy
        p = smoothstep(0.09, 0.23, u)
        sx = 0.09 * math.sin(2.0 * math.pi * 1.0 * p) * smoothstep(0.13, 0.23, u)
        sy = -0.38 + 0.11 * p
        return sx, sy
    elif u < 0.57:
        # Phase 2: rhythmic barista side-to-side wiggle backing up toward the far side (+v)
        p = (u - 0.23) / (0.57 - 0.23)
        # 4 full oscillations (8 half-swings: alternating right/left across the 4 nested leaf tiers)
        env = smoothstep(0.0, 0.11, p) * (1.0 - 0.45 * p) * (1.0 - smoothstep(0.89, 1.0, p))
        sx = 0.36 * env * math.sin(2.0 * math.pi * 4.0 * p)
        sy = -0.27 + (0.52 - (-0.27)) * (0.25 * p + 0.75 * smoothstep(0.0, 1.0, p))
        return sx, sy
    elif u < 0.64:
        # Brief pause at far apex laying down the delicate crowning rosetta bud
        p = (u - 0.57) / (0.64 - 0.57)
        return 0.0, 0.52 + 0.05 * smoothstep(0.0, 1.0, p)
    elif u < 0.79:
        # Phase 3: lift slightly & single crisp pull-through straight forward to front lip (-v)
        p = smootherstep(0.64, 0.79, u)
        return 0.0, 0.57 + (-0.68 - 0.57) * p
    return 0.0, -0.68


def coffee_uv_to_world_xy(su, sv):
    """Transform normalized coffee UV (su, sv) in [-1, 1]^2 into world (x, y)
    accounting for COFFEE_RADIUS and COFFEE_YAW_RAD so stream lands pixel-accurately."""
    lx = su * COFFEE_RADIUS
    ly = sv * COFFEE_RADIUS
    cy = math.cos(COFFEE_YAW_RAD)
    sy = math.sin(COFFEE_YAW_RAD)
    return lx * cy - ly * sy, lx * sy + ly * cy


def coffee_rest_z(x, y):
    rr = clamp(math.sqrt(x * x + y * y) / COFFEE_RADIUS, 0.0, 1.0)
    pillow = 0.012 * (1.0 - smoothstep(0.0, 0.78, rr))
    meniscus = 0.022 * (smoothstep(0.84, 1.0, rr) ** 1.8)
    return COFFEE_BASE_Z + pillow + meniscus


class RosettaSynthesizer:
    """Synthesizes crisp 512x512 linear RGBA data textures directly into Blender's float image:
      R: milk foam density mask [0 = pure crema, 1 = crisp steamed milk foam]
      G: internal micro-foam sheen highlight weight
      B: espresso crema warmth tone [0 = dark roasted outer rim, 1 = golden caramel center]
      A: 1.0
    """

    def __init__(self, res=ROSETTA_RES):
        self.res = res
        lin = (np.arange(res, dtype=np.float32) + 0.5) / res * 2.0 - 1.0
        u, v = np.meshgrid(lin, lin)
        r = np.sqrt(u * u + v * v)
        self.u, self.v, self.r = u, v, r

        # Subtle hand-poured organic S-flow (never sterile vector symmetry)
        cw = 1.0 - np_smoothstep(0.65, 0.96, r)
        self.su = u + (0.020 * np.sin(v * 2.7 - 0.28) + 0.007 * np.cos(u * 4.4 + 0.3)) * cw
        self.sv = v + (0.008 * np.sin(u * 3.2 + 0.4)) * cw
        self.rim_mask = 1.0 - np_smoothstep(0.83, 0.92, r)

        # Silky golden-caramel crema with smooth dark rim halo (zero center pinwheel!)
        ang = np.arctan2(self.sv, self.su)
        swirl_env = np_smoothstep(0.08, 0.36, r) * (1.0 - np_smoothstep(0.75, 0.96, r))
        swirl = 0.5 + 0.5 * swirl_env * np.sin(r * 12.0 + ang * 2.0) * np.cos(r * 6.5 - ang)
        self.crema_t = np.clip(
            (1.0 - np_smoothstep(0.38, 0.96, r)) * 0.78 + 0.14 * swirl + 0.08,
            0.0, 1.0,
        ).astype(np.float32)

        # 3 lush sweeping nested outer base wraps (curling fluidly inside the circular bowl)
        self.wraps = [
            (*_make_wrap_arc(-0.56, 0.78, 0.51, 2.08, 0.32, 0.030, 0.058, 0.005, 0.44), 0.95, 0.12, 0.28),
            (*_make_wrap_arc(-0.42, 0.64, 0.41, 1.98, 0.28, 0.028, 0.059, 0.005, 0.45), 0.98, 0.15, 0.31),
            (*_make_wrap_arc(-0.27, 0.50, 0.31, 1.86, 0.24, 0.026, 0.057, 0.005, 0.47), 1.00, 0.19, 0.35),
        ]

        # 4 sharp, nested, progressively smaller curved rosetta fern leaves marching toward far side (+v)
        # Alternates right (+x) then left (-x) in sync with stream_target_uv's sin(2pi * 4 * p) wiggle!
        self.fronds = [
            (*_make_rosetta_frond(-0.11, 0.44,  0.11, 0.48,  0.00, 0.88, -0.07, 0.022, 0.073, 0.006, 0.52), 0.235, 0.278),
            (*_make_rosetta_frond( 0.08, 0.355, 0.27, 0.47,  0.01, 0.86, -0.05, 0.021, 0.066, 0.006, 0.54), 0.320, 0.362),
            (*_make_rosetta_frond( 0.26, 0.27,  0.41, 0.46,  0.02, 0.85, -0.04, 0.019, 0.058, 0.006, 0.56), 0.405, 0.448),
            (*_make_rosetta_frond( 0.42, 0.185, 0.53, 0.46,  0.02, 0.83, -0.03, 0.018, 0.050, 0.005, 0.58), 0.490, 0.532),
        ]

        self._unwarped_cache = None
        self._final_buf = None
        self._last_key = None

        self.buf = np.empty((res, res, 4), dtype=np.float32)
        self.buf[:, :, 2] = self.crema_t
        self.buf[:, :, 3] = 1.0

    def _eval_fields(self, pull_p):
        if pull_p <= 1e-6 and self._unwarped_cache is not None:
            return self._unwarped_cache
        su, sv = self.su, self.sv
        if pull_p > 1e-6:
            tip_v = 0.57 + (-0.68 - 0.57) * pull_p
            pulled = np_smoothstep(tip_v - 0.05, tip_v + 0.13, sv) * (1.0 - np_smoothstep(0.55, 0.70, sv))
            drag = 0.074 * smoothstep(0.0, 0.10, pull_p) * pulled
            sv_w = sv + drag * np.exp(-((su / 0.125) ** 2))
            su_w = su * (1.0 + 0.065 * pulled * np.exp(-((su / 0.15) ** 2)))
        else:
            su_w, sv_w = su, sv
        ax = np.abs(su_w)
        wrap_fields = [_sd_curve_field(ax, sv_w, pts, ths) for (pts, ths, *_) in self.wraps]
        frond_fields = [_sd_curve_field(ax, sv_w, pts, ths) for (pts, ths, *_) in self.fronds]
        # Compact, sharp-edged crowning barista twin-lobe apex bud (proportioned to the fern, NOT a lollipop!)
        hx = ax / 0.132
        hy = (sv_w - 0.575) / 0.112
        hy_s = hy - 0.62 * np.sqrt(hx * hx + 0.012) + 0.18
        crown_hd = np.sqrt(hx * hx + (hy_s * 1.06) ** 2)
        res = (wrap_fields, frond_fields, crown_hd)
        if pull_p <= 1e-6:
            self._unwarped_cache = res
        return res

    def _compute_foam(self, u_arr):
        if u_arr <= 0.086:
            return np.zeros_like(self.u)
        pull_p = smootherstep(0.64, 0.79, u_arr) if u_arr > 0.64 else 0.0
        wrap_fields, frond_fields, crown_hd = self._eval_fields(pull_p)
        foam = np.zeros_like(self.u)

        # 0. Blooming white milk spot where stream first lands on dark crema (smoothly feeds base wraps!)
        if u_arr < 0.31:
            spot_in = smoothstep(0.088, 0.165, u_arr)
            spot_out = 1.0 - smoothstep(0.19, 0.30, u_arr)
            grow = smoothstep(0.088, 0.22, u_arr)
            rx = 0.065 + 0.25 * grow
            ry = 0.060 + 0.145 * grow
            cy = -0.39 - 0.05 * grow
            ds = np.sqrt((self.su / rx) ** 2 + ((self.sv - cy) / ry) ** 2)
            spot = (1.0 - np_smoothstep(0.72, 1.02, ds)) * spot_in * spot_out * 0.99
            foam = np.maximum(foam, spot)

        # 1. Outer sweeping base wraps blooming outward radially from the landing pool
        for (pts, ths, strength, u0, u1), (dn, s) in zip(self.wraps, wrap_fields):
            g = smoothstep(u0, u1, u_arr)
            if g <= 1e-4:
                continue
            tip_soft = 1.0 - 0.35 * (s ** 3.8)
            dn_g = dn / (0.52 + 0.48 * g)
            s_mask = 1.0 if g >= 0.999 else (1.0 - np_smoothstep(max(0.0, g - 0.18), g + 0.02, s))
            gut = (1.0 - np_smoothstep(0.92, 1.48, dn_g)) * 0.86 * s_mask * min(1.0, g * 1.5)
            foam *= (1.0 - gut)
            val = (1.0 - np_smoothstep(0.72, 1.01, dn_g)) * strength * tip_soft * s_mask
            foam = np.maximum(foam, val)

        # 2. Four sharp nested curved rosetta fern leaves — left & right bloom alternately with wiggle!
        w_r = np_smoothstep(-0.04, 0.04, self.su)
        for (pts, ths, u_r, u_l), (dn, s) in zip(self.fronds, frond_fields):
            gr = smoothstep(u_r, u_r + 0.115, u_arr)
            gl = smoothstep(u_l, u_l + 0.115, u_arr)
            if gr <= 1e-4 and gl <= 1e-4:
                continue
            g_map = gl * (1.0 - w_r) + gr * w_r
            dn_g = dn / (0.48 + 0.52 * g_map)
            s_mask = np.where(
                g_map >= 0.999,
                1.0,
                1.0 - np_smoothstep(np.maximum(0.0, g_map - 0.22), g_map + 0.02, s),
            )
            s_mask *= np_smoothstep(0.0, 0.14, g_map)
            gut = (1.0 - np_smoothstep(0.92, 1.45, dn_g)) * 0.90 * s_mask
            foam *= (1.0 - gut)
            val = (1.0 - np_smoothstep(0.72, 1.00, dn_g)) * s_mask
            foam = np.maximum(foam, val)

        # 3. Crisp small crowning apex bud at far side (+v)
        gc = smoothstep(0.555, 0.648, u_arr)
        if gc > 1e-4:
            dn_c = crown_hd / (0.34 + 0.66 * gc)
            gut = (1.0 - np_smoothstep(0.90, 1.38, dn_c)) * 0.86 * gc
            foam *= (1.0 - gut)
            val_c = (1.0 - np_smoothstep(0.77, 1.00, dn_c)) * min(1.0, gc * 1.45)
            foam = np.maximum(foam, val_c)

        # 4. Crisp live white contact pool directly beneath the falling milk stream landing tip
        if 0.088 < u_arr < 0.785:
            sx, sy = stream_target_uv(u_arr)
            is_pull = smoothstep(0.62, 0.67, u_arr)
            rad = 0.068 * (1.0 - 0.60 * is_pull)
            fade = smoothstep(0.088, 0.115, u_arr) * (1.0 - smoothstep(0.745, 0.785, u_arr))
            dp = np.sqrt((self.u - sx) ** 2 + (self.v - sy) ** 2) / rad
            dot = (1.0 - np_smoothstep(0.55, 1.02, dp)) * fade * 0.98
            foam = np.maximum(foam, dot)

        # 5. Single decisive barista pull-through: clean caramel groove + razor-sharp white stem
        if pull_p > 0.004:
            tip_v = 0.57 + (-0.68 - 0.57) * pull_p
            stem_ax = np.abs(self.su)
            active = np_smoothstep(tip_v - 0.02, tip_v + 0.04, self.sv)
            stem_p = np.clip((0.55 - self.sv) / 1.24, 0.0, 1.0)
            cut_w = 0.034 * (1.0 - 0.30 * stem_p) + 0.014
            cut = (1.0 - np_smoothstep(cut_w * 0.48, cut_w * 1.12, stem_ax)) * active
            cut *= np_smoothstep(-0.69, -0.58, self.sv) * (1.0 - np_smoothstep(0.47, 0.56, self.sv))
            foam *= (1.0 - 0.94 * cut)

            stem_w = 0.0135 * (1.0 - 0.48 * stem_p) + 0.0055
            stem_val = (1.0 - np_smoothstep(stem_w * 0.52, stem_w * 1.06, stem_ax)) * 0.99
            stem_val *= active * np_smoothstep(-0.70, -0.60, self.sv) * (1.0 - np_smoothstep(0.45, 0.53, self.sv))
            foam = np.maximum(foam, stem_val)

        return np.clip(foam * self.rim_mask, 0.0, 1.0).astype(np.float32)

    def update_image(self, img, u_arr, tex_node=None):
        """Write rosetta state for u_arr in [0, 1] (>= 0.84 is exact final loop art).
        Calls update() + tag invalidation so Cycles never serves a stale cached buffer."""
        is_final = u_arr >= 0.84
        key = "FINAL" if is_final else round(float(u_arr), 6)
        if key == self._last_key:
            return
        if is_final:
            if self._final_buf is None:
                f = self._compute_foam(1.0)
                b = self.buf.copy()
                b[:, :, 0] = f
                b[:, :, 1] = f * f
                self._final_buf = np.ascontiguousarray(b.ravel())
            img.pixels.foreach_set(self._final_buf)
        else:
            f = self._compute_foam(u_arr)
            self.buf[:, :, 0] = f
            self.buf[:, :, 1] = f * f
            img.pixels.foreach_set(self.buf.ravel())
        img.update()
        img.update_tag()
        if tex_node is not None:
            tex_node.image = img
        self._last_key = key


# ---------------------------------------------------------------------------
# Materials
# ---------------------------------------------------------------------------

def make_ceramic_material(name="CeramicMat"):
    """Smooth, glossy, warm butter-cream glazed ceramic porcelain — zero speckle,
    crisp clearcoat reflection, warm toasted-almond ambient occlusion in the well."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 8
    ao.inputs["Distance"].default_value = 0.42
    ao_pow = nt.nodes.new("ShaderNodeMath")
    ao_pow.operation = "POWER"
    ao_pow.inputs[1].default_value = 1.48
    nt.links.new(ao.outputs["AO"], ao_pow.inputs[0])

    # Luminous warm butter-cream porcelain glaze with toasted-almond shadow well
    mix_col = nt.nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.inputs["A"].default_value = hex_rgba("#BB9971")
    mix_col.inputs["B"].default_value = hex_rgba("#FEF6E8")
    nt.links.new(ao_pow.outputs["Value"], mix_col.inputs["Factor"])

    # Pure glass-smooth porcelain glaze (no micro-bump noise, no noisy SSS)
    bsdf.inputs["Roughness"].default_value = 0.09
    bsdf.inputs["Specular IOR Level"].default_value = 0.56
    bsdf.inputs["IOR"].default_value = 1.52
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.025
    bsdf.inputs["Coat IOR"].default_value = 1.55
    bsdf.inputs["Subsurface Weight"].default_value = 0.0

    nt.links.new(mix_col.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_coffee_material(rosetta_img):
    """Rich velvety golden-caramel espresso crema + crisp silky wet rosetta micro-foam."""
    mat = bpy.data.materials.new("CoffeeMat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    uv = nt.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "UVMap"

    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = rosetta_img
    tex.extension = "CLIP"
    tex.interpolation = "Cubic"
    nt.links.new(uv.outputs["UV"], tex.inputs["Vector"])

    sep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(tex.outputs["Color"], sep.inputs["Color"])
    # Red = crisp milk foam density, Green = foam^2 core, Blue = crema warmth

    crema_ramp = nt.nodes.new("ShaderNodeValToRGB")
    e0 = crema_ramp.color_ramp.elements[0]
    e0.position = 0.0
    e0.color = hex_rgba("#461E07")
    e1 = crema_ramp.color_ramp.elements.new(0.42)
    e1.color = hex_rgba("#8D4614")
    e2 = crema_ramp.color_ramp.elements[1]
    e2.position = 1.0
    e2.color = hex_rgba("#CC7A2C")
    nt.links.new(sep.outputs["Blue"], crema_ramp.inputs["Fac"])

    foam_mix = nt.nodes.new("ShaderNodeMix")
    foam_mix.data_type = "RGBA"
    foam_mix.inputs["B"].default_value = hex_rgba("#FFFDF6")
    nt.links.new(sep.outputs["Red"], foam_mix.inputs["Factor"])
    nt.links.new(crema_ramp.outputs["Color"], foam_mix.inputs["A"])

    # Velvety satin micro-foam roughness: keeps crema rich & deep without pale glare,
    # while catching a delicate moving specular highlight from CoffeeShimmerLight.
    r_map = nt.nodes.new("ShaderNodeMapRange")
    r_map.inputs["From Min"].default_value = 0.0
    r_map.inputs["From Max"].default_value = 1.0
    r_map.inputs["To Min"].default_value = 0.44
    r_map.inputs["To Max"].default_value = 0.54
    r_map.clamp = True
    nt.links.new(sep.outputs["Red"], r_map.inputs["Value"])

    # Subtle glossy wet micro-foam coat on crema, tighter roughness so shimmer stays
    # a delicate localized moving sheen instead of lifting the entire coffee disc pale.
    c_map = nt.nodes.new("ShaderNodeMapRange")
    c_map.inputs["From Min"].default_value = 0.0
    c_map.inputs["From Max"].default_value = 1.0
    c_map.inputs["To Min"].default_value = 0.14
    c_map.inputs["To Max"].default_value = 0.04
    c_map.clamp = True
    nt.links.new(sep.outputs["Red"], c_map.inputs["Value"])

    # Subtle pillowed relief where milk foam floats gently proud of crema (zero grainy noise!)
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.055
    bump.inputs["Distance"].default_value = 0.008
    nt.links.new(sep.outputs["Red"], bump.inputs["Height"])

    bsdf.inputs["Specular IOR Level"].default_value = 0.18
    bsdf.inputs["Coat Roughness"].default_value = 0.105
    bsdf.inputs["Subsurface Weight"].default_value = 0.0

    nt.links.new(foam_mix.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
    nt.links.new(c_map.outputs["Result"], bsdf.inputs["Coat Weight"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat, tex


def make_milk_stream_material(name="MilkStreamMat"):
    """Glossy, silky poured steamed milk ribbon from off-frame above.
    Uses subtle warm cream-latte shading along grazing edges so the bright white
    stream reads crisply against BOTH light newsprint (#FAF8F4) above the cup AND
    dark espresso crema inside the cup, with a soft top feather near row 0."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    # Gentle cylindrical grazing warmth so silhouette reads cleanly on light backgrounds
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.36
    col_mix = nt.nodes.new("ShaderNodeMix")
    col_mix.data_type = "RGBA"
    col_mix.inputs["A"].default_value = hex_rgba("#FFFEFA")
    col_mix.inputs["B"].default_value = hex_rgba("#D6C2AA")
    nt.links.new(lw.outputs["Facing"], col_mix.inputs["Factor"])

    bsdf.inputs["Roughness"].default_value = 0.11
    bsdf.inputs["Specular IOR Level"].default_value = 0.55
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.03
    bsdf.inputs["Emission Color"].default_value = hex_rgba("#FFFDF8")
    bsdf.inputs["Emission Strength"].default_value = 0.08
    nt.links.new(col_mix.outputs["Result"], bsdf.inputs["Base Color"])

    # Soft feather near the top end (UV.x in [0.68..1.0]) so the stream dissolves
    # cleanly without a hard horizontal edge on a transparent floating icon.
    mix = nt.nodes.new("ShaderNodeMixShader")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    uv = nt.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "UVMap"
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(uv.outputs["UV"], sep.inputs["Vector"])

    fade_val = nt.nodes.new("ShaderNodeValue")
    fade_val.name = "TopFadeOn"
    fade_val.outputs[0].default_value = 1.0

    fade_top = nt.nodes.new("ShaderNodeMapRange")
    fade_top.inputs["From Min"].default_value = 0.68
    fade_top.inputs["From Max"].default_value = 1.0
    fade_top.inputs["To Min"].default_value = 1.0
    fade_top.inputs["To Max"].default_value = 0.0
    fade_top.interpolation_type = "SMOOTHSTEP"
    fade_top.clamp = True
    nt.links.new(sep.outputs["X"], fade_top.inputs["Value"])

    # When fade_val = 0 (during detached falling cut-off tail), keep top rounded end solid!
    alpha_mix = nt.nodes.new("ShaderNodeMapRange")
    nt.links.new(fade_val.outputs[0], alpha_mix.inputs["Value"])
    alpha_mix.inputs["To Min"].default_value = 1.0
    nt.links.new(fade_top.outputs["Result"], alpha_mix.inputs["To Max"])

    nt.links.new(alpha_mix.outputs["Result"], mix.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix.inputs[1])
    nt.links.new(bsdf.outputs["BSDF"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat, fade_val


def make_steam_material(name="SteamMat", base_alpha=0.50):
    """Soft, translucent, dual-mode (light & dark legible) stylized 3D steam.
    Preserves the approved thickness, color, opacity, and vertical/edge softness."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    bsdf.inputs["Base Color"].default_value = hex_rgba("#DBD0C2")
    bsdf.inputs["Roughness"].default_value = 0.72
    bsdf.inputs["Specular IOR Level"].default_value = 0.12
    bsdf.inputs["Emission Color"].default_value = hex_rgba("#FFF6EA")
    bsdf.inputs["Emission Strength"].default_value = 0.20

    uv = nt.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "UVMap"
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(uv.outputs["UV"], sep.inputs["Vector"])

    fade_in = nt.nodes.new("ShaderNodeMapRange")
    fade_in.inputs["From Min"].default_value = 0.0
    fade_in.inputs["From Max"].default_value = 0.26
    fade_in.interpolation_type = "SMOOTHSTEP"
    fade_in.clamp = True
    nt.links.new(sep.outputs["X"], fade_in.inputs["Value"])

    fade_out = nt.nodes.new("ShaderNodeMapRange")
    fade_out.inputs["From Min"].default_value = 0.62
    fade_out.inputs["From Max"].default_value = 1.0
    fade_out.inputs["To Min"].default_value = 1.0
    fade_out.inputs["To Max"].default_value = 0.0
    fade_out.interpolation_type = "SMOOTHSTEP"
    fade_out.clamp = True
    nt.links.new(sep.outputs["X"], fade_out.inputs["Value"])

    vert_env = nt.nodes.new("ShaderNodeMath")
    vert_env.operation = "MULTIPLY"
    nt.links.new(fade_in.outputs["Result"], vert_env.inputs[0])
    nt.links.new(fade_out.outputs["Result"], vert_env.inputs[1])

    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.42
    inv_f = nt.nodes.new("ShaderNodeMath")
    inv_f.operation = "SUBTRACT"
    inv_f.inputs[0].default_value = 1.0
    nt.links.new(lw.outputs["Facing"], inv_f.inputs[1])

    edge_pow = nt.nodes.new("ShaderNodeMath")
    edge_pow.operation = "POWER"
    edge_pow.inputs[1].default_value = 1.25
    nt.links.new(inv_f.outputs["Value"], edge_pow.inputs[0])

    op_val = nt.nodes.new("ShaderNodeValue")
    op_val.name = "SteamOpacity"
    op_val.outputs[0].default_value = base_alpha

    m1 = nt.nodes.new("ShaderNodeMath")
    m1.operation = "MULTIPLY"
    nt.links.new(vert_env.outputs["Value"], m1.inputs[0])
    nt.links.new(edge_pow.outputs["Value"], m1.inputs[1])

    m2 = nt.nodes.new("ShaderNodeMath")
    m2.operation = "MULTIPLY"
    nt.links.new(m1.outputs["Value"], m2.inputs[0])
    nt.links.new(op_val.outputs[0], m2.inputs[1])

    nt.links.new(m2.outputs["Value"], mix.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix.inputs[1])
    nt.links.new(bsdf.outputs["BSDF"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat, op_val


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

def revolve_profile(name, profile_rz, segs=96, mat=None, close_loop=True):
    """Build a silky smooth revolved solid mesh from a 2D (r, z) profile list."""
    mesh = bpy.data.meshes.new(name + "Mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    rings = []
    for r, z in profile_rz:
        if r <= 1e-5:
            rings.append(("pole", bm.verts.new((0.0, 0.0, z))))
        else:
            row = []
            for j in range(segs):
                a = 2.0 * math.pi * j / segs
                row.append(bm.verts.new((r * math.cos(a), r * math.sin(a), z)))
            rings.append(("ring", row))

    n = len(rings)
    pairs = n if close_loop else n - 1
    for i in range(pairs):
        k0, d0 = rings[i]
        k1, d1 = rings[(i + 1) % n]
        if k0 == "pole" and k1 == "ring":
            for j in range(segs):
                jn = (j + 1) % segs
                bm.faces.new((d0, d1[j], d1[jn]))
        elif k0 == "ring" and k1 == "pole":
            for j in range(segs):
                jn = (j + 1) % segs
                bm.faces.new((d0[j], d1, d0[jn]))
        elif k0 == "ring" and k1 == "ring":
            for j in range(segs):
                jn = (j + 1) % segs
                bm.faces.new((d0[j], d0[jn], d1[jn], d1[j]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    if mat:
        obj.data.materials.append(mat)
    return obj


def build_saucer(mat):
    """Plump, friendly glazed stoneware saucer seated cleanly on z = 0."""
    profile = [
        (0.0,   0.015),
        (0.55,  0.012),
        (0.72,  0.002),
        (0.84,  0.000),
        (0.95,  0.012),
        (1.12,  0.048),
        (1.28,  0.105),
        (1.41,  0.175),
        (1.485, 0.242),
        (1.505, 0.285),
        (1.490, 0.328),
        (1.448, 0.352),
        (1.385, 0.346),
        (1.275, 0.295),
        (1.115, 0.220),
        (0.925, 0.158),
        (0.745, 0.125),
        (0.640, 0.104),
        (0.560, 0.094),
        (0.320, 0.092),
        (0.0,   0.092),
    ]
    return revolve_profile("Saucer", profile, segs=112, mat=mat, close_loop=False)


def build_cup(mat):
    """Plump, thick-walled café latte bowl-cup with a plush rounded lip."""
    profile = [
        (0.0,   0.095),
        (0.46,  0.095),
        (0.56,  0.104),
        (0.64,  0.145),
        (0.73,  0.225),
        (0.82,  0.345),
        (0.90,  0.500),
        (0.96,  0.675),
        (0.998, 0.855),
        (1.018, 1.020),
        (1.022, 1.135),
        (1.016, 1.192),
        (0.992, 1.228),
        (0.960, 1.240),
        (0.926, 1.226),
        (0.906, 1.188),
        (0.902, 1.125),
        (0.896, 1.035),
        (0.875, 0.900),
        (0.0,   0.860),
    ]
    return revolve_profile("Cup", profile, segs=112, mat=mat, close_loop=False)


def cubic_bezier(p0, p1, p2, p3, t):
    mt = 1.0 - t
    return (
        p0 * (mt ** 3)
        + p1 * (3.0 * mt * mt * t)
        + p2 * (3.0 * mt * t * t)
        + p3 * (t ** 3)
    )


def build_handle(mat):
    """Chunky, smooth, soft-rounded café ear handle on the right (+X) side."""
    mesh = bpy.data.meshes.new("HandleMesh")
    obj = bpy.data.objects.new("Handle", mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    p0 = Vector((0.92, 0.0, 1.02))
    p1 = Vector((1.56, 0.0, 1.18))
    p2 = Vector((1.58, 0.0, 0.56))
    p3 = Vector((0.84, 0.0, 0.44))

    steps = 40
    segs = 28
    rings = []
    for i in range(steps + 1):
        t = i / steps
        c = cubic_bezier(p0, p1, p2, p3, t)
        dt = 0.002
        c_prev = cubic_bezier(p0, p1, p2, p3, max(0.0, t - dt))
        c_next = cubic_bezier(p0, p1, p2, p3, min(1.0, t + dt))
        tangent = (c_next - c_prev).normalized()
        side = Vector((0.0, 1.0, 0.0))
        normal = side.cross(tangent).normalized()

        flare = 1.0 + 0.34 * (math.exp(-((t) / 0.14) ** 2) + math.exp(-((1.0 - t) / 0.14) ** 2))
        rx = 0.092 * (0.94 + 0.12 * math.sin(t * math.pi)) * flare
        ry = 0.122 * (0.94 + 0.14 * math.sin(t * math.pi)) * flare

        row = []
        for j in range(segs):
            a = 2.0 * math.pi * j / segs
            ca = math.cos(a)
            sa = math.sin(a)
            sq_x = math.copysign(abs(ca) ** 0.86, ca) * rx
            sq_y = math.copysign(abs(sa) ** 0.86, sa) * ry
            row.append(bm.verts.new(c + normal * sq_x + side * sq_y))
        rings.append(row)

    for i in range(steps):
        r0 = rings[i]
        r1 = rings[i + 1]
        for j in range(segs):
            jn = (j + 1) % segs
            bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj.data.materials.append(mat)
    obj.rotation_euler = Euler((0.0, 0.0, math.radians(-10.0)), "XYZ")
    return obj


def build_coffee_surface(mat):
    """High-res disc inside the cup with meniscus hugging the inner ceramic wall."""
    mesh = bpy.data.meshes.new("CoffeeMesh")
    obj = bpy.data.objects.new("CoffeeSurface", mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    n_rings = 34
    n_segs = 88
    radius = COFFEE_RADIUS
    base_z = COFFEE_BASE_Z

    center_v = bm.verts.new((0.0, 0.0, base_z + 0.012))
    rings = []
    for i in range(1, n_rings + 1):
        rr = i / n_rings
        r = rr * radius
        pillow = 0.012 * (1.0 - smoothstep(0.0, 0.78, rr))
        meniscus = 0.022 * smoothstep(0.84, 1.0, rr) ** 1.8
        z = base_z + pillow + meniscus
        row = []
        for j in range(n_segs):
            a = 2.0 * math.pi * j / n_segs
            x = r * math.cos(a)
            y = r * math.sin(a)
            row.append((bm.verts.new((x, y, z)), x / radius, y / radius))
        rings.append(row)

    r0 = rings[0]
    for j in range(n_segs):
        jn = (j + 1) % n_segs
        va, ua, va_y = r0[j]
        vb, ub, vb_y = r0[jn]
        f = bm.faces.new((center_v, va, vb))
        f.loops[0][uv_layer].uv = (0.5, 0.5)
        f.loops[1][uv_layer].uv = (0.5 + 0.5 * ua, 0.5 + 0.5 * va_y)
        f.loops[2][uv_layer].uv = (0.5 + 0.5 * ub, 0.5 + 0.5 * vb_y)

    for i in range(n_rings - 1):
        ra = rings[i]
        rb = rings[i + 1]
        for j in range(n_segs):
            jn = (j + 1) % n_segs
            v0, u0, y0 = ra[j]
            v1, u1, y1 = ra[jn]
            v2, u2, y2 = rb[jn]
            v3, u3, y3 = rb[j]
            f = bm.faces.new((v0, v1, v2, v3))
            f.loops[0][uv_layer].uv = (0.5 + 0.5 * u0, 0.5 + 0.5 * y0)
            f.loops[1][uv_layer].uv = (0.5 + 0.5 * u1, 0.5 + 0.5 * y1)
            f.loops[2][uv_layer].uv = (0.5 + 0.5 * u2, 0.5 + 0.5 * y2)
            f.loops[3][uv_layer].uv = (0.5 + 0.5 * u3, 0.5 + 0.5 * y3)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    for f in bm.faces:
        if f.normal.z < 0.0:
            f.normal_flip()
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj.data.materials.append(mat)

    rest_coords = [(v.co.x, v.co.y, v.co.z) for v in mesh.vertices]
    return obj, rest_coords


def build_milk_stream(mat, n_len=38, n_seg=18):
    """Capped parametric 3D tube representing the falling silky stream of steamed milk."""
    mesh = bpy.data.meshes.new("MilkStreamMesh")
    obj = bpy.data.objects.new("MilkStream", mesh)
    bpy.context.collection.objects.link(obj)
    obj.visible_shadow = True

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    bot_pole = bm.verts.new((0.0, 0.0, 1.12))
    rings = []
    for i in range(n_len + 1):
        s = i / n_len
        row = [bm.verts.new((0.0, 0.0, 1.12 + s)) for _ in range(n_seg)]
        rings.append((s, row))
    top_pole = bm.verts.new((0.0, 0.0, 2.12))

    # Bottom cap
    s0, r0 = rings[0]
    for j in range(n_seg):
        jn = (j + 1) % n_seg
        f = bm.faces.new((bot_pole, r0[jn], r0[j]))
        for lp in f.loops:
            lp[uv_layer].uv = (0.0, j / n_seg)

    for i in range(n_len):
        sa, ra = rings[i]
        sb, rb = rings[i + 1]
        for j in range(n_seg):
            jn = (j + 1) % n_seg
            f = bm.faces.new((ra[j], ra[jn], rb[jn], rb[j]))
            v0, v1 = j / n_seg, (j + 1) / n_seg
            f.loops[0][uv_layer].uv = (sa, v0)
            f.loops[1][uv_layer].uv = (sa, v1)
            f.loops[2][uv_layer].uv = (sb, v1)
            f.loops[3][uv_layer].uv = (sb, v0)

    # Top cap
    sn, rn = rings[-1]
    for j in range(n_seg):
        jn = (j + 1) % n_seg
        f = bm.faces.new((top_pole, rn[j], rn[jn]))
        for lp in f.loops:
            lp[uv_layer].uv = (1.0, j / n_seg)

    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj.data.materials.append(mat)
    obj.hide_render = True
    return obj, n_len, n_seg


def _frustum_top_z(cam, x, y, target_ndc_y=0.95):
    """Solve exact world Z along vertical line (x, y, z) projecting to normalized
    vertical camera coordinate target_ndc_y in [-1, 1] (square aspect 1:1)."""
    cam_pos = cam.location
    rot = cam.rotation_euler.to_matrix()
    fwd = -rot.col[2]   # camera -Z (looking direction)
    up = rot.col[1]     # camera +Y (screen up)
    half_tan = (0.5 * cam.data.sensor_width) / cam.data.lens
    k = target_ndc_y * half_tan
    dx = x - cam_pos.x
    dy = y - cam_pos.y
    # Solve: (P - cam_pos) . up = k * ((P - cam_pos) . fwd) for dz = z - cam_pos.z
    num = k * (dx * fwd.x + dy * fwd.y) - (dx * up.x + dy * up.y)
    den = up.z - k * fwd.z
    if abs(den) < 1e-6:
        return 2.6
    return cam_pos.z + num / den


def update_milk_stream(handles, u):
    """Update the 3D falling steamed-milk stream for arrival u in [0, 1].
    Outside u in (0.032, 0.852), the stream is hidden so the loop seam has zero residue."""
    obj, n_len, n_seg = handles["stream_info"]
    fade_val = handles["stream_fade"]

    if u <= 0.032 or u >= 0.852:
        obj.hide_render = True
        return

    obj.hide_render = False
    sx_now, sy_now = stream_target_uv(u)
    wx_now, wy_now = coffee_uv_to_world_xy(sx_now, sy_now)
    z_surf = coffee_rest_z(wx_now, wy_now) - 0.008

    # Slight pull-through thinning (barista lifts pitcher -> finer thread for stem!)
    pull_thin = smoothstep(0.61, 0.69, u)

    # Slight upper-right (+X) & back (+Y) offset for a natural graceful pouring arc
    arc_dx = 0.20 * (1.0 - 0.30 * pull_thin)
    arc_dy = 0.10

    # Place stream top right inside the top of the current camera frustum so the
    # soft TopFade dissolves cleanly to alpha=0 before pixel row 0 at every dolly zoom level.
    z_source = _frustum_top_z(handles["cam"], wx_now + arc_dx, wy_now + arc_dy, target_ndc_y=0.94)
    z_source = max(z_source, z_surf + 0.72)

    # Entry drop (u = 0.032..0.092): bottom tip falls under gravity onto the dark crema
    if u < 0.092:
        p_in = (u - 0.032) / (0.092 - 0.032)
        z_bot = z_source + (z_surf - z_source) * (p_in ** 1.55)
        touching = False
    else:
        z_bot = z_surf
        touching = True

    # Cut-off drop (u = 0.788..0.852): stream detaches from spout and tail drops cleanly into cup
    if u > 0.788:
        p_out = (u - 0.788) / (0.852 - 0.788)
        z_top = z_source + (z_surf + 0.015 - z_source) * (p_out ** 1.45)
        detached = True
        tail_fade = 1.0 - smoothstep(0.55, 1.0, p_out)
    else:
        z_top = z_source
        detached = False
        tail_fade = 1.0

    if fade_val is not None:
        fade_val.outputs[0].default_value = 0.0 if detached else 1.0

    base_r = (0.049 * (1.0 - 0.36 * pull_thin)) * (0.35 + 0.65 * tail_fade)

    # Physical falling-ribbon lag: parcels lower in the stream were poured slightly earlier!
    fall_lag = 0.024
    centers = []
    for i in range(n_len + 1):
        s = i / n_len  # 0 at bottom tip, 1 at top
        cz = z_bot + (z_top - z_bot) * s
        # Compute normalized height along full [z_surf .. z_source] for accurate free-fall lag
        h_frac = clamp((cz - z_surf) / max(z_source - z_surf, 1e-4), 0.0, 1.0)
        u_parcel = clamp(u - (1.0 - h_frac) * fall_lag, 0.0, 1.0)
        pu, pv = stream_target_uv(u_parcel)
        px, py = coffee_uv_to_world_xy(pu, pv)
        # Parabolic pouring trajectory curving gently from upper-right spout into vertical plunge
        parab = h_frac ** 1.65
        cx = px + arc_dx * parab
        cy = py + arc_dy * parab
        centers.append((s, h_frac, Vector((cx, cy, cz))))

    mesh = obj.data
    verts = mesh.vertices
    # Bottom pole (rounded falling nose before touch, submerged slightly when touching)
    bot_c = centers[0][2]
    verts[0].co = bot_c - Vector((0.0, 0.0, 0.0 if touching else base_r * 0.9))

    idx = 1
    for i in range(n_len + 1):
        s, h_frac, c = centers[i]
        c_prev = centers[max(0, i - 1)][2]
        c_next = centers[min(n_len, i + 1)][2]
        tang = c_next - c_prev
        if tang.length < 1e-6:
            tang = Vector((0.0, 0.0, 1.0))
        else:
            tang.normalize()
        ref = Vector((0.0, 1.0, 0.0))
        right = ref.cross(tang).normalized()
        fwd = tang.cross(right).normalized()

        # Fluid continuity: slightly wider near spout, sleek neck mid-fall, glossy meniscus collar at touch
        r = base_r * (0.86 + 0.34 * (h_frac ** 1.3))
        if touching:
            collar = 1.0 + 0.72 * math.exp(-((s / 0.065) ** 2)) * (1.0 - 0.55 * pull_thin)
            r *= collar
        else:
            # Smooth rounded leading droplet bulb as the stream first plunges down
            nose = math.sin(min(1.0, s / 0.14) * math.pi * 0.5)
            bulb = 1.0 + 0.25 * math.exp(-(((s - 0.09) / 0.08) ** 2))
            r *= max(0.08, nose) * bulb
        if detached:
            # Smooth tapered trailing droplet pinch at the detached top end
            top_taper = math.sin(min(1.0, (1.0 - s) / 0.18) * math.pi * 0.5)
            r *= max(0.05, top_taper)

        for j in range(n_seg):
            a = 2.0 * math.pi * j / n_seg
            verts[idx].co = c + right * (math.cos(a) * r) + fwd * (math.sin(a) * r)
            idx += 1

    top_c = centers[-1][2]
    verts[idx].co = top_c + Vector((0.0, 0.0, base_r * 0.4 if detached else 0.0))
    mesh.update()


def build_steam_plume(name, mat, n_len=36, n_seg=14):
    """Smooth parametric 3D rising steam ribbon-tube updated per frame."""
    mesh = bpy.data.meshes.new(name + "Mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.visible_shadow = False

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    rings = []
    for i in range(n_len + 1):
        s = i / n_len
        row = [bm.verts.new((0.0, 0.0, 1.1 + s)) for _ in range(n_seg)]
        rings.append((s, row))

    for i in range(n_len):
        s0, r0 = rings[i]
        s1, r1 = rings[i + 1]
        for j in range(n_seg):
            jn = (j + 1) % n_seg
            f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
            v0, v1 = j / n_seg, (j + 1) / n_seg
            f.loops[0][uv_layer].uv = (s0, v0)
            f.loops[1][uv_layer].uv = (s0, v1)
            f.loops[2][uv_layer].uv = (s1, v1)
            f.loops[3][uv_layer].uv = (s1, v0)

    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj.data.materials.append(mat)
    return obj, n_len, n_seg


def steam_draft_gust(t_loop, s):
    """Single gentle, smooth C2 light draft once per 6.0 s loop.
    Strictly 0.0 (with zero velocity & acceleration) near t=0 and t=1 for exact wrap."""
    if t_loop <= 0.0 or t_loop >= 1.0:
        return 0.0
    # Slight upward wave propagation: lower plume senses the breeze a beat before the tip
    te = t_loop - 0.055 * s
    rise = smootherstep(0.28, 0.49, te)
    fall = 1.0 - smootherstep(0.53, 0.80, te)
    return rise * fall


def update_steam_plume(plume_info, spec, phase_t, draft_t=0.0, draft_gain=1.0):
    """Update steam plume geometry for periodic normalized phase_t (period = 1.0),
    keeping the approved thickness & upward speed, with an optional gentle draft."""
    obj, n_len, n_seg = plume_info
    mesh = obj.data
    x0, y0, z0, height, base_r, amp_x, amp_y, waves, phi, drift_x = spec

    centers = []
    for i in range(n_len + 1):
        s = i / n_len
        env = math.sin(s * math.pi * 0.92) * (0.28 + 0.72 * s)
        ang = 2.0 * math.pi * (waves * s - phase_t) + phi
        ang2 = 2.0 * math.pi * (waves * 1.5 * s - phase_t) + phi * 1.7
        gust = steam_draft_gust(draft_t, s) * draft_gain
        bend_x = 0.24 * (s ** 1.48) * gust
        bend_z = -0.034 * (s ** 1.38) * gust  # gentle arc-length preserving dip when bent
        bend_y = 0.028 * (s ** 1.4) * gust
        cx = x0 + drift_x * (s ** 1.3) + amp_x * env * math.sin(ang) + 0.022 * env * math.cos(ang2) + bend_x
        cy = y0 + amp_y * env * math.cos(ang) + bend_y
        cz = z0 + height * s + bend_z
        centers.append((s, Vector((cx, cy, cz))))

    verts = mesh.vertices
    idx = 0
    for i in range(n_len + 1):
        s, c = centers[i]
        c_prev = centers[max(0, i - 1)][1]
        c_next = centers[min(n_len, i + 1)][1]
        tangent = (c_next - c_prev).normalized()
        ref = Vector((0.0, 1.0, 0.0))
        right = ref.cross(tangent).normalized()
        fwd = tangent.cross(right).normalized()

        width_env = 0.42 + 0.72 * math.sin(s * math.pi) ** 0.72
        puff = 1.0 + 0.16 * math.sin(2.0 * math.pi * (waves * s - phase_t) + phi * 0.8)
        rx = base_r * 1.32 * width_env * puff
        ry = base_r * 0.78 * width_env * puff

        twist = 0.85 * math.sin(2.0 * math.pi * (s - phase_t) + phi)
        ct, st = math.cos(twist), math.sin(twist)
        ax = right * ct + fwd * st
        ay = -right * st + fwd * ct

        for j in range(n_seg):
            a = 2.0 * math.pi * j / n_seg
            verts[idx].co = c + ax * (math.cos(a) * rx) + ay * (math.sin(a) * ry)
            idx += 1

    mesh.update()


def add_area_light(name, location, target, energy, color_hex, size_x, size_y=None, shape="DISK"):
    data = bpy.data.lights.new(name, type="AREA")
    data.energy = energy
    data.color = hex_rgba(color_hex)[:3]
    data.shape = shape
    data.size = size_x
    if size_y is not None and shape in ("RECTANGLE", "ELLIPSE"):
        data.size_y = size_y
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.location = Vector(location)
    direction = Vector(target) - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    return obj


def build_disc_shadow_card(name, core_r, pad, base_alpha=0.34):
    """Noise-free soft circular contact shadow card under the saucer."""
    res = 128
    span = core_r + pad
    img = bpy.data.images.new(name + "Img", width=res, height=res, alpha=True, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    buf = [0.0] * (res * res * 4)
    for j in range(res):
        y = ((j + 0.5) / res * 2.0 - 1.0) * span
        for i in range(res):
            x = ((i + 0.5) / res * 2.0 - 1.0) * span
            r = math.sqrt(x * x + y * y)
            sd = r - core_r
            tight = math.exp(-(max(sd + 0.14, 0.0) / 0.24) ** 2) * 0.65
            soft = math.exp(-(max(sd + 0.04, 0.0) / 0.58) ** 2) * 0.48
            edge_fade = 1.0 - smoothstep(0.68, 0.98, r / span)
            val = clamp((tight + soft) * edge_fade, 0.0, 1.0)
            idx = (j * res + i) * 4
            buf[idx] = val
            buf[idx + 1] = val
            buf[idx + 2] = val
            buf[idx + 3] = 1.0
    img.pixels.foreach_set(buf)
    img.pack()

    mat = bpy.data.materials.new(name + "Mat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    dark = nt.nodes.new("ShaderNodeEmission")
    dark.inputs["Color"].default_value = hex_rgba("#1A0F08")
    dark.inputs["Strength"].default_value = 0.0

    uv = nt.nodes.new("ShaderNodeUVMap")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "CLIP"
    op_val = nt.nodes.new("ShaderNodeValue")
    op_val.name = "ShadowOpacity"
    op_val.outputs[0].default_value = base_alpha
    mul = nt.nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    nt.links.new(uv.outputs["UV"], tex.inputs["Vector"])
    nt.links.new(tex.outputs["Color"], mul.inputs[0])
    nt.links.new(op_val.outputs[0], mul.inputs[1])
    nt.links.new(mul.outputs["Value"], mix.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix.inputs[1])
    nt.links.new(dark.outputs["Emission"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])

    bpy.ops.mesh.primitive_plane_add(size=span * 2.0, location=(0.14, 0.06, -0.002))
    card = bpy.context.active_object
    card.name = name
    card.visible_shadow = False
    card.visible_diffuse = False
    card.visible_glossy = False
    card.data.materials.append(mat)
    return card, op_val, base_alpha


def build_scene(dolly_scale=ARRIVAL_CAM_DOLLY_SCALE):
    clear_scene()
    scene = bpy.context.scene
    build_world(scene)

    shadow_card, shadow_op, shadow_base = build_disc_shadow_card(
        "ContactShadow", core_r=0.96, pad=0.96, base_alpha=0.36,
    )

    rosetta_img = bpy.data.images.new(
        "RosettaArt", width=ROSETTA_RES, height=ROSETTA_RES, alpha=True, float_buffer=True
    )
    rosetta_img.colorspace_settings.name = "Non-Color"
    synth = RosettaSynthesizer(res=ROSETTA_RES)
    synth.update_image(rosetta_img, 1.0)

    ceramic_mat = make_ceramic_material("CeramicMat")
    coffee_mat, rosetta_tex = make_coffee_material(rosetta_img)
    milk_mat, stream_fade = make_milk_stream_material("MilkStreamMat")

    rig = bpy.data.objects.new("LatteRig", None)
    bpy.context.collection.objects.link(rig)

    saucer = build_saucer(ceramic_mat)
    saucer.parent = rig

    cup_group = bpy.data.objects.new("CupGroup", None)
    bpy.context.collection.objects.link(cup_group)
    cup_group.parent = rig

    cup = build_cup(ceramic_mat)
    cup.parent = cup_group

    handle = build_handle(ceramic_mat)
    handle.parent = cup_group

    coffee, coffee_rest = build_coffee_surface(coffee_mat)
    coffee.parent = cup_group
    coffee.rotation_euler = Euler((0.0, 0.0, COFFEE_YAW_RAD), "XYZ")

    stream_info = build_milk_stream(milk_mat)
    stream_info[0].parent = rig

    # Exact approved steam thickness, height, wave structure, opacity, and speed (1 wave / 6.0 s)
    # (name, (x0, y0, z0, height, base_r, amp_x, amp_y, waves, phi, drift_x), alpha, draft_gain)
    steam_specs = [
        ("SteamMain",  (-0.04,  0.22, 1.25, 1.24, 0.118, 0.17, 0.05, 1.15, 0.3,  0.07), 0.68, 1.00),
        ("SteamLeft",  (-0.34,  0.16, 1.24, 0.98, 0.092, 0.13, 0.05, 1.10, 2.3, -0.05), 0.56, 0.90),
        ("SteamRight", ( 0.28,  0.20, 1.25, 1.02, 0.088, 0.13, 0.05, 1.20, 4.4,  0.09), 0.54, 1.08),
    ]
    steams = []
    for sname, spec, alpha, dgain in steam_specs:
        smat, op_val = make_steam_material(sname + "Mat", base_alpha=alpha)
        pinfo = build_steam_plume(sname, smat)
        pinfo[0].parent = rig
        steams.append((pinfo, spec, op_val, alpha, dgain))

    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens = LOOP_CAM_LENS
    cam_data.sensor_width = 36.0
    cam = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam_target = Vector(LOOP_CAM_TARGET)
    cam_offset = Vector(LOOP_CAM_OFFSET)
    cam.location = cam_target + cam_offset
    cam.rotation_euler = (cam_target - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    # Warm café-studio lighting sculpted for glossy butter-cream porcelain (matching reference)
    add_area_light(
        "KeyLight",
        location=(-3.7, -3.2, 5.0),
        target=(0.0, 0.0, 0.85),
        energy=510.0,
        color_hex="#FFF5E2",
        size_x=2.4,
        shape="DISK",
    )
    add_area_light(
        "FillLight",
        location=(4.4, -2.5, 2.5),
        target=(0.1, 0.0, 0.65),
        energy=105.0,
        color_hex="#FFF0DC",
        size_x=3.2,
        shape="DISK",
    )
    # Place RimLight further right/lower so it catches the glossy cup rim & handle
    # without casting pale glare across the dark caramel coffee surface.
    add_area_light(
        "RimLight",
        location=(3.2, 3.6, 2.7),
        target=(0.0, 0.0, 0.95),
        energy=220.0,
        color_hex="#FFECD0",
        size_x=2.4,
        shape="DISK",
    )
    add_area_light(
        "RimLeft",
        location=(-4.2, 1.8, 1.65),
        target=(0.0, 0.0, 0.52),
        energy=95.0,
        color_hex="#FFE6C4",
        size_x=2.0,
        shape="DISK",
    )

    # Permanent crisp softbox catchlights so porcelain always reads glossy (including still & t=0!)
    spec_left = add_area_light(
        "SpecWindowLeft",
        location=(-3.0, -3.9, 2.85),
        target=(-0.22, -0.1, 0.65),
        energy=720.0,
        color_hex="#FFFEFA",
        size_x=0.52,
        size_y=2.2,
        shape="RECTANGLE",
    )
    spec_left.visible_diffuse = False
    spec_left.visible_shadow = False

    spec_right = add_area_light(
        "SpecLipRight",
        location=(3.1, -1.6, 3.65),
        target=(0.88, 0.0, 0.42),
        energy=310.0,
        color_hex="#FFF9EE",
        size_x=0.45,
        size_y=1.4,
        shape="RECTANGLE",
    )
    spec_right.visible_diffuse = False
    spec_right.visible_shadow = False

    # Animated subtle ceramic glaze sheen strip gliding across front cup belly during loop
    glaze_light = add_area_light(
        "GlazeLight",
        location=(-3.6, -3.5, 2.5),
        target=(0.0, 0.0, 0.68),
        energy=0.0,
        color_hex="#FFFFFF",
        size_x=0.45,
        size_y=2.4,
        shape="RECTANGLE",
    )
    glaze_light.visible_diffuse = False
    glaze_light.visible_shadow = False

    # Dedicated soft localized warm shimmer band mirror-aligned to the horizontal coffee surface
    # (camera offset is (0, -6.18, 3.74) from coffee z=1.12 -> reflection points along (0, +0.855, +0.518))
    shimmer_light = add_area_light(
        "CoffeeShimmerLight",
        location=(-1.9, 4.15, 3.68),
        target=(0.0, 0.0, COFFEE_BASE_Z),
        energy=0.0,
        color_hex="#FFF1D6",
        size_x=0.28,
        size_y=1.15,
        shape="RECTANGLE",
    )
    shimmer_light.visible_diffuse = False
    shimmer_light.visible_shadow = False

    return {
        "scene": scene,
        "cam": cam,
        "cam_target_loop": cam_target.copy(),
        "cam_offset_loop": cam_offset.copy(),
        "dolly_scale": dolly_scale,
        "rig": rig,
        "cup_group": cup_group,
        "coffee": coffee,
        "coffee_rest": coffee_rest,
        "rosetta_img": rosetta_img,
        "rosetta_tex": rosetta_tex,
        "synth": synth,
        "stream_info": stream_info,
        "stream_fade": stream_fade,
        "steams": steams,
        "glaze_light": glaze_light,
        "shimmer_light": shimmer_light,
        "shadow_card": shadow_card,
        "shadow_op": shadow_op,
        "shadow_base": shadow_base,
    }


def apply_coffee_ripple(handles, amp, phase, cx=0.0, cy=0.0, freq=22.0, dimple=0.0, loop_wave=0.0, loop_t=0.0):
    """Displace coffee surface vertices smoothly: localized splash dimple/ring during pour,
    or a very faint periodic liquid shimmer wave during the 6 s loop."""
    mesh = handles["coffee"].data
    rest = handles["coffee_rest"]
    verts = mesh.vertices
    if amp <= 1e-7 and abs(dimple) <= 1e-7 and loop_wave <= 1e-7:
        for i, (_, _, rz) in enumerate(rest):
            verts[i].co.z = rz
        mesh.update()
        return

    for i, (rx, ry, rz) in enumerate(rest):
        r_cup = math.sqrt(rx * rx + ry * ry)
        wall_damp = 1.0 - smoothstep(0.68, COFFEE_RADIUS, r_cup)
        dz = 0.0
        if amp > 1e-7 or abs(dimple) > 1e-7:
            dx = rx - cx
            dy = ry - cy
            d = math.sqrt(dx * dx + dy * dy)
            ring_env = math.exp(-((d / 0.44) ** 2)) * wall_damp
            dz += amp * ring_env * math.sin(d * freq - phase)
            if abs(dimple) > 1e-7:
                dz -= dimple * math.exp(-((d / 0.095) ** 2)) * wall_damp
        if loop_wave > 1e-7:
            # Very soft slow liquid breathing ripple traveling gently across the warm cup
            wave = math.sin(r_cup * 9.5 - 2.0 * math.pi * loop_t)
            tilt = 0.45 * math.sin(rx * 3.8 + ry * 2.2 - 2.0 * math.pi * loop_t)
            dz += loop_wave * wall_damp * (0.65 * wave + 0.35 * tilt)
        verts[i].co.z = rz + dz
    mesh.update()


def apply_loop_pose(handles, t):
    """Seamless periodic loop pose for normalized t in [0, 1). Camera holds completely still."""
    t_mod = t % 1.0
    theta = 2.0 * math.pi * t_mod

    set_camera_for_zoom(handles, 1.0)
    handles["synth"].update_image(handles["rosetta_img"], 1.0, handles["rosetta_tex"])
    update_milk_stream(handles, 1.0)  # hidden cleanly

    # Keep cup & saucer calmly grounded on contact shadow (no floating/bobbing)
    rig = handles["rig"]
    rig.location = Vector((0.0, 0.0, 0.0))
    rig.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    handles["cup_group"].location = Vector((0.0, 0.0, 0.0))
    handles["cup_group"].rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    handles["coffee"].rotation_euler = Euler((0.0, 0.0, COFFEE_YAW_RAD), "XYZ")

    # Subtle faint coffee surface ripple peaking mid-loop, exact 0.0 at t=0 and t=1
    ripple_env = math.sin(math.pi * t_mod) ** 2
    apply_coffee_ripple(handles, 0.0, 0.0, loop_wave=0.0038 * ripple_env, loop_t=t_mod)

    # Seamless upward-curling steam (exact 1 cycle / 6 s) + once-per-loop gentle draft to the right
    for pinfo, spec, op_val, base_alpha, dgain in handles["steams"]:
        pinfo[0].hide_render = False
        update_steam_plume(pinfo, spec, t_mod, draft_t=t_mod, draft_gain=dgain)
        op_val.outputs[0].default_value = base_alpha * (0.93 + 0.07 * math.cos(theta + spec[8]))

    # Soft localized golden shimmer gliding gently across the wet coffee surface once per loop
    shimmer = handles["shimmer_light"]
    sh_p = smoothstep(0.10, 0.90, t_mod)
    sh_x = -2.15 + 4.30 * sh_p
    shimmer.location = Vector((sh_x, 4.18, 3.68 + 0.12 * math.sin(math.pi * sh_p)))
    shimmer.rotation_euler = (Vector((sh_x * 0.28, 0.0, COFFEE_BASE_Z)) - shimmer.location).to_track_quat("-Z", "Y").to_euler()
    sh_bell = math.sin(math.pi * clamp((t_mod - 0.08) / 0.84)) ** 2.0 if 0.08 < t_mod < 0.92 else 0.0
    shimmer.data.energy = 130.0 * sh_bell

    # Subtle secondary ceramic glaze sheen drifting across cup belly (0 at seam!)
    glaze = handles["glaze_light"]
    ang = -0.95 + 1.90 * t_mod
    dist = 4.6
    glaze.location = Vector((math.sin(ang) * dist, -math.cos(ang) * dist, 2.58 + 0.32 * math.sin(math.pi * t_mod)))
    glaze.rotation_euler = (Vector((0.0, 0.0, 0.72)) - glaze.location).to_track_quat("-Z", "Y").to_euler()
    glaze.data.energy = 380.0 * (math.sin(math.pi * t_mod) ** 2.0)


def apply_arrival_pose(handles, u):
    """4.0 s real barista pour arrival for u in [0, 1], ending mathematically identically
    on loop frame 0 (u = 1.0 == loop t = 0.0) across camera, art, cup, stream, lights, and steam."""
    u = clamp(u, 0.0, 1.0)
    if u >= 1.0:
        apply_loop_pose(handles, 0.0)
        return

    set_camera_for_zoom(handles, arrival_zoom_progress(u))
    handles["synth"].update_image(handles["rosetta_img"], u, handles["rosetta_tex"])
    update_milk_stream(handles, u)

    # Grounded cup & saucer stay still on the counter while milk is poured in
    rig = handles["rig"]
    rig.location = Vector((0.0, 0.0, 0.0))
    rig.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    handles["cup_group"].location = Vector((0.0, 0.0, 0.0))
    handles["cup_group"].rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    handles["coffee"].rotation_euler = Euler((0.0, 0.0, COFFEE_YAW_RAD), "XYZ")

    # Live pouring dimple + gentle silky ripple centered right at stream landing point
    sx, sy = stream_target_uv(u)
    cx_loc = sx * COFFEE_RADIUS
    cy_loc = sy * COFFEE_RADIUS
    pour_on = smoothstep(0.088, 0.12, u) * (1.0 - smoothstep(0.78, 0.94, u))
    pull_scale = 1.0 - 0.45 * smoothstep(0.62, 0.70, u)
    rip_amp = 0.0062 * pour_on * pull_scale
    dimple = 0.0060 * smoothstep(0.088, 0.115, u) * (1.0 - smoothstep(0.79, 0.85, u)) * pull_scale
    apply_coffee_ripple(handles, rip_amp, u * 36.0, cx=cx_loc, cy=cy_loc, freq=21.0, dimple=dimple)

    # Steam awakens gently right as the pour finishes (u = 0.75..0.98), advancing at the
    # EXACT same per-frame upward speed as the loop so velocity & state match at u = 1.0!
    step_ratio = (ARRIVAL_FRAMES - 1) / float(LOOP_FRAMES)
    steam_phase = (u - 1.0) * step_ratio
    steam_wake = smootherstep(0.74, 0.98, u)
    for pinfo, spec, op_val, base_alpha, dgain in handles["steams"]:
        if steam_wake <= 1e-5:
            pinfo[0].hide_render = True
            op_val.outputs[0].default_value = 0.0
        else:
            pinfo[0].hide_render = False
            update_steam_plume(pinfo, spec, steam_phase, draft_t=0.0, draft_gain=dgain)
            target_at_zero = base_alpha * (0.93 + 0.07 * math.cos(spec[8]))
            op_val.outputs[0].default_value = target_at_zero * steam_wake

    # Subtle live highlight catching the freshly poured milk ripple, fading strictly to 0 by u = 0.95
    shimmer = handles["shimmer_light"]
    shimmer.location = Vector((-1.1 + 1.4 * u, 4.15, 3.72))
    shimmer.rotation_euler = (Vector((0.0, 0.0, COFFEE_BASE_Z)) - shimmer.location).to_track_quat("-Z", "Y").to_euler()
    shimmer.data.energy = 55.0 * smoothstep(0.10, 0.28, u) * (1.0 - smoothstep(0.78, 0.95, u))

    glaze = handles["glaze_light"]
    glaze.location = Vector((-3.6, -3.5, 2.58))
    glaze.rotation_euler = (Vector((0.0, 0.0, 0.72)) - glaze.location).to_track_quat("-Z", "Y").to_euler()
    glaze.data.energy = 0.0


def snapshot_state(handles):
    coffee_m = handles["coffee"].data
    coffee_co = [0.0] * (len(coffee_m.vertices) * 3)
    coffee_m.vertices.foreach_get("co", coffee_co)
    steam_states = []
    for pinfo, _, op_val, _, _ in handles["steams"]:
        sm = pinfo[0].data
        sco = [0.0] * (len(sm.vertices) * 3)
        sm.vertices.foreach_get("co", sco)
        steam_states.append((bool(pinfo[0].hide_render), float(op_val.outputs[0].default_value), sco))
    return {
        "cam_loc": tuple(handles["cam"].location),
        "cam_rot": tuple(handles["cam"].rotation_euler),
        "cam_lens": float(handles["cam"].data.lens),
        "rig_loc": tuple(handles["rig"].location),
        "rig_rot": tuple(handles["rig"].rotation_euler),
        "coffee_co": coffee_co,
        "steam_states": steam_states,
        "stream_hidden": bool(handles["stream_info"][0].hide_render),
        "glaze_e": float(handles["glaze_light"].data.energy),
        "shimmer_e": float(handles["shimmer_light"].data.energy),
        "art_key": handles["synth"]._last_key,
    }


def verify_seam_and_periodicity(handles):
    """Assert exact loop periodicity (t=0 == t=1) and exact arrival end seam (u=1 == loop t=0)."""
    apply_loop_pose(handles, 0.0)
    s_l0 = snapshot_state(handles)
    apply_loop_pose(handles, 1.0)
    s_l1 = snapshot_state(handles)
    apply_arrival_pose(handles, 1.0)
    s_a1 = snapshot_state(handles)

    for label, other in (("loop(1.0) vs loop(0.0)", s_l1), ("arrival(1.0) vs loop(0.0)", s_a1)):
        for k in ("cam_loc", "cam_rot", "rig_loc", "rig_rot"):
            d = max(abs(a - b) for a, b in zip(s_l0[k], other[k]))
            assert d < 1e-10, f"{label}: {k} delta {d}"
        assert abs(s_l0["cam_lens"] - other["cam_lens"]) < 1e-10, f"{label}: cam_lens delta"
        assert max(abs(a - b) for a, b in zip(s_l0["coffee_co"], other["coffee_co"])) < 1e-10, f"{label}: coffee delta"
        assert s_l0["stream_hidden"] == other["stream_hidden"] is True, f"{label}: stream not hidden"
        assert abs(s_l0["glaze_e"] - other["glaze_e"]) < 1e-10, f"{label}: glaze_e delta"
        assert abs(s_l0["shimmer_e"] - other["shimmer_e"]) < 1e-10, f"{label}: shimmer_e delta"
        assert s_l0["art_key"] == other["art_key"] == "FINAL", f"{label}: art not FINAL"
        for idx, (st0, st1) in enumerate(zip(s_l0["steam_states"], other["steam_states"])):
            assert st0[0] == st1[0] is False, f"{label}: steam[{idx}] hidden"
            assert abs(st0[1] - st1[1]) < 1e-10, f"{label}: steam[{idx}] opacity delta"
            assert max(abs(a - b) for a, b in zip(st0[2], st1[2])) < 1e-10, f"{label}: steam[{idx}] vert delta"

    # Also verify smooth final step entering loop frame 0
    apply_arrival_pose(handles, (ARRIVAL_FRAMES - 2) / float(ARRIVAL_FRAMES - 1))
    s_prev = snapshot_state(handles)
    cam_step = max(abs(a - b) for a, b in zip(s_l0["cam_loc"], s_prev["cam_loc"]))
    assert cam_step < 0.015, f"arrival end camera step too abrupt: {cam_step}"
    print(f"[verify] OK: loop periodic, arrival(1.0)==loop(0.0) exact, final cam_step={cam_step:.6f}", flush=True)


def render_frame(scene, filepath):
    scene.render.filepath = filepath
    bpy.ops.render.render(write_still=True)


def main():
    args = parse_args()
    os.makedirs(args.out, exist_ok=True)
    handles = build_scene()
    verify_seam_and_periodicity(handles)
    scene = handles["scene"]

    if args.mode == "beauty":
        configure_render(scene, args.beauty_size, args.beauty_samples)
        scene.render.use_persistent_data = False
        apply_loop_pose(handles, 0.0)
        render_frame(scene, os.path.join(args.out, "latte-beauty-rest.png"))
        apply_loop_pose(handles, 0.50)
        render_frame(scene, os.path.join(args.out, "latte-beauty-draft-shimmer.png"))
        apply_arrival_pose(handles, 0.36)
        render_frame(scene, os.path.join(args.out, "latte-beauty-pour-wiggle.png"))
        apply_arrival_pose(handles, 0.71)
        render_frame(scene, os.path.join(args.out, "latte-beauty-pour-pull.png"))
        return

    configure_render(scene, args.size, args.samples)

    if args.mode in ("still", "all"):
        scene.render.use_persistent_data = False
        apply_loop_pose(handles, 0.0)
        render_frame(scene, os.path.join(args.out, "latte-still.png"))

    if args.mode in ("arrival", "all"):
        arr_dir = os.path.join(args.out, "latte-arrival")
        os.makedirs(arr_dir, exist_ok=True)
        final_uploaded = False
        for i in range(ARRIVAL_FRAMES):
            # Map i in [0 .. ARRIVAL_FRAMES-1] -> u in [0.0 .. 1.0] so the final held
            # frame matches loop frame 0 byte-identically (including exact sample count).
            u = i / float(ARRIVAL_FRAMES - 1)
            zp = arrival_zoom_progress(u)
            extra = int(round(ARRIVAL_CLOSE_EXTRA_SAMPLES * (1.0 - smoothstep(0.0, 0.85, zp))))
            scene.cycles.samples = args.samples if i == ARRIVAL_FRAMES - 1 else args.samples + extra
            apply_arrival_pose(handles, u)
            # Keep persistent data off while the rosetta buffer changes; once FINAL is
            # uploaded on the first settled frame, reuse scene data for speed (0 px diff).
            is_final = handles["synth"]._last_key == "FINAL"
            scene.render.use_persistent_data = is_final and final_uploaded
            render_frame(scene, os.path.join(arr_dir, f"frame_{i:03d}.png"))
            if is_final:
                final_uploaded = True
        scene.cycles.samples = args.samples

    if args.mode in ("loop", "all"):
        loop_dir = os.path.join(args.out, "latte-loop")
        os.makedirs(loop_dir, exist_ok=True)
        for i in range(LOOP_FRAMES):
            t = i / float(LOOP_FRAMES)
            apply_loop_pose(handles, t)
            # Ensure frame 0 uploads the FINAL rosetta image cleanly, then keep persistent data.
            scene.render.use_persistent_data = i > 0
            render_frame(scene, os.path.join(loop_dir, f"frame_{i:03d}.png"))


if __name__ == "__main__":
    main()
