#!/usr/bin/env python3
"""Headless Blender 4.x script to model, shade, and render Loam's default
3D update icon: a single seamless organic 4-leaf young green plant (soft vinyl
finish with a tall gently S-curved bending stem, rounded lower cotyledons, and
slightly smaller gently pointed upper true leaves rotated in 3D) emerging from
a lumpy, hand-shaped milk-chocolate block of loam soil with dusty lighter-brown
dry top patches and raised sculpted soil crumbs.

Usage:
  blender --background --factory-startup -t 3 --python render-sprout.py -- \
    --out /path/to/out [--mode beauty|all|arrival|loop|still] [--size 180] [--samples 64]
"""
import argparse
import math
import os
import sys

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector, noise


ARRIVAL_FRAMES = 80  # 4.0 s at 20 fps (close-up on soil -> eased dolly-out as plant grows)
LOOP_FRAMES = 120    # 6.0 s at 20 fps
FPS = 20

# Arrival dolly framing: start close on the dusty soil block & crumbs (no orbit, no shake,
# fixed 74 mm lens to avoid wide-angle distortion) and pull straight back to exact loop framing.
LOOP_CAM_LENS = 74.0
LOOP_CAM_TARGET = (-0.06, 0.0, 0.87)
LOOP_CAM_OFFSET = (0.0, -4.80, 2.87)     # loc = (-0.06, -4.80, 3.74), elev = 30.88 deg, d = 5.592
ARRIVAL_CAM_TARGET_START = (0.03, 0.0, 0.29)
ARRIVAL_CAM_DOLLY_SCALE = 0.585          # ~1.71x close-up (d = 3.27): soil fills ~83% of 180 px frame with soft unclipped contact shadow
ARRIVAL_CLOSE_EXTRA_SAMPLES = 40         # boost samples up to args.samples + 40 on close soil frames to avoid grain

# Proportions: a taller young 4-leaf plant (rounded lower cotyledons + slightly smaller,
# gently pointed upper true leaves turned in 3D) rising from a well-grounded milk-chocolate
# loam soil block (~235 px wide at 512, slightly up from 0ca232c's 205 px).
SOIL_SCALE_XY = 0.61
SOIL_SCALE_Z = 0.51
STEM_Z0 = -0.11
STEM_DZ = 1.06       # exposed stem 0..0.95 (clear lower shaft + clear upper internode between pairs)
STEM_LOW_S = 0.50    # normalized parameter s of the lower cotyledon node (z ~ 0.42)
LOW_LEAF_SCALE = 0.86   # ~65% of 0ca232c's 1.31 leaf size (soft rounded first pair / cotyledons)
TOP_LEAF_SCALE = 0.74   # slightly smaller again (~86% of lower pair), gently pointed true leaves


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
    parser.add_argument("--beauty-samples", type=int, default=192)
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


def arrival_zoom_progress(u):
    """Smooth eased dolly-out progress in [0, 1] for arrival u in [0, 1].
    Zero velocity at both ends (50/50 smoothstep + quintic smootherstep) so the
    camera holds close on the soil & crumbs as the first green tip breaks through,
    then glides out continuously with the growing plant and feathers into loop framing."""
    return 0.5 * smoothstep(0.12, 1.0, u) + 0.5 * smootherstep(0.12, 1.0, u)


def set_camera_for_zoom(handles, zoom_p):
    """Position camera along a pure parallel telephoto dolly (zero orbit, zero shake).
    Uses geometric (exponential) distance interpolation for perceptually uniform zoom speed.
    At zoom_p == 1.0, restores the exact byte-identical loop camera transform."""
    cam = handles["cam"]
    cam.data.lens = LOOP_CAM_LENS
    t_end = handles["cam_target_loop"]
    off_end = handles["cam_offset_loop"]
    if zoom_p >= 1.0:
        cam.location = t_end + off_end
        cam.rotation_euler = (t_end - cam.location).to_track_quat("-Z", "Y").to_euler()
        return
    t_start = Vector(ARRIVAL_CAM_TARGET_START)
    # Geometric distance interpolation so perceived scale changes smoothly
    scale = ARRIVAL_CAM_DOLLY_SCALE ** (1.0 - zoom_p)
    target = t_start.lerp(t_end, zoom_p)
    cam.location = target + off_end * scale
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()


def ease_out_cubic(t):
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_out_back(t, s=1.35):
    t = clamp(t)
    p = t - 1.0
    return 1.0 + p * p * ((s + 1.0) * p + s)


def ease_open_settle(t, overshoot=0.075):
    """Smooth C2 botanical leaf unfold from 0 -> (1 + overshoot) -> exact 1.0.
    Zero velocity at both ends so leaves open outward gently, overshoot slightly,
    and settle cleanly into rest pose with no abrupt snap."""
    t = clamp(t)
    base = smootherstep(0.0, 0.80, t)
    bump = math.sin(math.pi * smootherstep(0.46, 1.0, t)) ** 2
    return base + overshoot * bump


def prayer_bud_rot(side, pair_yaw_deg, spread_deg):
    """Build an orthonormal 3x3 world rotation for a closed upright seedling leaf:
      +X_local (tip) points upward (+Z), angled outward by `spread_deg` from vertical
      +Z_local (upper palm) faces inward toward the opposite leaf (hands together)
      +Y_local (width) stays aligned with the rest pair plane (zero twist flip on SLERP)."""
    y = math.radians(pair_yaw_deg)
    sp = math.radians(spread_deg)
    hx = side * math.cos(y)
    hy = side * math.sin(y)
    xc = Vector((hx * math.sin(sp), hy * math.sin(sp), math.cos(sp))).normalized()
    zc = Vector((-hx * math.cos(sp), -hy * math.cos(sp), math.sin(sp))).normalized()
    yc = zc.cross(xc).normalized()
    return Matrix((xc, yc, zc)).transposed()


def _rodrigues(dx, dy, dz, ax, ay, az, ang):
    """Exact rigid rotation of (dx, dy, dz) around unit axis (ax, ay, az) by `ang` rad."""
    ca = math.cos(ang)
    sa = math.sin(ang)
    omc = 1.0 - ca
    dot = ax * dx + ay * dy + az * dz
    cx = ay * dz - az * dy
    cy = az * dx - ax * dz
    cz = ax * dy - ay * dx
    return (
        dx * ca + cx * sa + ax * dot * omc,
        dy * ca + cy * sa + ay * dot * omc,
        dz * ca + cz * sa + az * dot * omc,
    )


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
    scene.cycles.adaptive_threshold = 0.006
    scene.cycles.use_animated_seed = False
    scene.cycles.seed = 42
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 3
    scene.cycles.transmission_bounces = 2
    scene.cycles.transparent_max_bounces = 8
    scene.cycles.caustics_reflective = False
    scene.cycles.caustics_refractive = False
    scene.cycles.blur_glossy = 1.0
    scene.cycles.sample_clamp_direct = 8.0
    scene.cycles.sample_clamp_indirect = 2.5
    scene.cycles.pixel_filter_type = "GAUSSIAN"
    scene.cycles.filter_width = 1.6

    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS
    scene.render.film_transparent = True
    scene.render.use_persistent_data = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 15

    scene.view_settings.view_transform = "AgX"
    for look_name in ("AgX - Medium High Contrast", "AgX - Base Contrast", "None"):
        try:
            scene.view_settings.look = look_name
            break
        except TypeError:
            continue
    scene.view_settings.exposure = 0.06
    scene.view_settings.gamma = 1.0


def build_world(scene):
    """Warm softbox studio tent calibrated for rich milk-chocolate shadows and creamy sunlit highlights."""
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
    ramp.color_ramp.elements[0].color = hex_rgba("#CFC5BD")
    ramp.color_ramp.elements[1].position = 1.0
    ramp.color_ramp.elements[1].color = hex_rgba("#FAF4EC")

    bg.inputs["Strength"].default_value = 0.27

    nt.links.new(tex_coord.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], map_r.inputs["Value"])
    nt.links.new(map_r.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


def fbm(p, octaves=4, lacunarity=2.1, gain=0.5):
    total = 0.0
    amp = 0.5
    freq = 1.0
    for i in range(octaves):
        offset = Vector((i * 17.3, i * 31.7, i * 11.1))
        total += amp * noise.noise(p * freq + offset)
        freq *= lacunarity
        amp *= gain
    return total


def make_loam_material(name="LoamMat"):
    """Warm milk-chocolate / cocoa soil shader with NO velvet fuzz (Sheen=0),
    dry dusty lighter-brown patches across lumpy top ridges, and smoother
    darker hand-molded sides."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    geom = nt.nodes.new("ShaderNodeNewGeometry")

    # Vertex attribute carrying sculpted top-mask (R), ridge/dryness mask (G), dimple shadow (B)
    vattr = nt.nodes.new("ShaderNodeAttribute")
    vattr.attribute_name = "SoilMask"
    vsep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(vattr.outputs["Color"], vsep.inputs["Color"])

    # Gentle local ambient occlusion (scaled for the smaller loam block; never crushed black)
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 3
    ao.inputs["Distance"].default_value = 0.30 * SOIL_SCALE_XY
    ao_map = nt.nodes.new("ShaderNodeMapRange")
    ao_map.inputs["From Min"].default_value = 0.12
    ao_map.inputs["From Max"].default_value = 1.0
    ao_map.inputs["To Min"].default_value = 0.25
    ao_map.inputs["To Max"].default_value = 1.0
    ao_map.clamp = True
    nt.links.new(ao.outputs["AO"], ao_map.inputs["Value"])

    # Inversely scale procedural noise frequencies so the smaller block retains the exact
    # same earthy dusty patch and clod character as the full-size loam cube.
    tex_inv = 1.0 / 0.72

    # Macro dusty patch noise across top
    n_dust = nt.nodes.new("ShaderNodeTexNoise")
    n_dust.inputs["Scale"].default_value = 2.6 * tex_inv
    n_dust.inputs["Detail"].default_value = 5.0
    n_dust.inputs["Roughness"].default_value = 0.60
    nt.links.new(tex_coord.outputs["Object"], n_dust.inputs["Vector"])

    # Medium clod micro-relief (stronger crumbly texture on left/back top, gentle on smooth sides)
    n_clod = nt.nodes.new("ShaderNodeTexNoise")
    n_clod.inputs["Scale"].default_value = 11.5 * tex_inv
    n_clod.inputs["Detail"].default_value = 9.0
    n_clod.inputs["Roughness"].default_value = 0.66
    nt.links.new(tex_coord.outputs["Object"], n_clod.inputs["Vector"])

    # Fine mineral/earth grain (subtle dry earthen loam pores)
    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.feature = "SMOOTH_F1"
    vor.inputs["Scale"].default_value = 28.0 * tex_inv
    vor.inputs["Smoothness"].default_value = 0.48
    nt.links.new(tex_coord.outputs["Object"], vor.inputs["Vector"])

    # Rich warm milk-chocolate base (sampled directly from sprout-look-1.jpg: sides #3F2419, smooth top #4F3328)
    mix_base = nt.nodes.new("ShaderNodeMix")
    mix_base.data_type = "RGBA"
    mix_base.inputs["A"].default_value = hex_rgba("#352017")  # warm milk-chocolate smooth side
    mix_base.inputs["B"].default_value = hex_rgba("#482D22")  # warm milk-chocolate top base
    nt.links.new(vsep.outputs["Red"], mix_base.inputs["Factor"])

    # Selective dry lighter-brown dusty patches ONLY on raised lumpy ridges (leaves front-right crumb zone darker cocoa!)
    dust_noise = nt.nodes.new("ShaderNodeMapRange")
    dust_noise.inputs["From Min"].default_value = 0.42
    dust_noise.inputs["From Max"].default_value = 0.78
    dust_noise.clamp = True
    nt.links.new(n_dust.outputs["Fac"], dust_noise.inputs["Value"])

    dust_ridge = nt.nodes.new("ShaderNodeMapRange")
    dust_ridge.inputs["From Min"].default_value = 0.46
    dust_ridge.inputs["From Max"].default_value = 0.94
    dust_ridge.interpolation_type = "SMOOTHSTEP"
    dust_ridge.clamp = True
    nt.links.new(vsep.outputs["Green"], dust_ridge.inputs["Value"])

    dust_comb = nt.nodes.new("ShaderNodeMath")
    dust_comb.operation = "MULTIPLY_ADD"
    dust_comb.inputs[1].default_value = 0.72
    nt.links.new(dust_ridge.outputs["Result"], dust_comb.inputs[0])
    dust_nm = nt.nodes.new("ShaderNodeMath")
    dust_nm.operation = "MULTIPLY"
    dust_nm.inputs[1].default_value = 0.34
    nt.links.new(dust_noise.outputs["Result"], dust_nm.inputs[0])
    nt.links.new(dust_nm.outputs["Value"], dust_comb.inputs[2])

    dust_top = nt.nodes.new("ShaderNodeMath")
    dust_top.operation = "MULTIPLY"
    dust_top.use_clamp = True
    nt.links.new(dust_comb.outputs["Value"], dust_top.inputs[0])
    nt.links.new(vsep.outputs["Red"], dust_top.inputs[1])

    mix_dust = nt.nodes.new("ShaderNodeMix")
    mix_dust.data_type = "RGBA"
    mix_dust.inputs["B"].default_value = hex_rgba("#8A5B40")  # warm dry dusty light-brown loam
    nt.links.new(dust_top.outputs["Value"], mix_dust.inputs["Factor"])
    nt.links.new(mix_base.outputs["Result"], mix_dust.inputs["A"])

    # Subtle dusty cool-taupe highlight catch on the smooth top-front rounded shoulder (#6B4E44)
    sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geom.outputs["Normal"], sep_n.inputs["Vector"])
    shoulder = nt.nodes.new("ShaderNodeMapRange")
    shoulder.inputs["From Min"].default_value = 0.55
    shoulder.inputs["From Max"].default_value = 0.96
    shoulder.inputs["To Min"].default_value = 0.0
    shoulder.inputs["To Max"].default_value = 0.16
    shoulder.clamp = True
    nt.links.new(sep_n.outputs["Z"], shoulder.inputs["Value"])

    mix_sh = nt.nodes.new("ShaderNodeMix")
    mix_sh.data_type = "RGBA"
    mix_sh.inputs["B"].default_value = hex_rgba("#644A40")
    nt.links.new(shoulder.outputs["Result"], mix_sh.inputs["Factor"])
    nt.links.new(mix_dust.outputs["Result"], mix_sh.inputs["A"])

    # Gentle warm dark-cocoa AO in sculpted valleys (#1B0F0B)
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.inputs["A"].default_value = hex_rgba("#1B0F0B")
    nt.links.new(ao_map.outputs["Result"], mix_ao.inputs["Factor"])
    nt.links.new(mix_sh.outputs["Result"], mix_ao.inputs["B"])

    # Soft tight earth-tuck shadow right where stem emerges (no hard ring)
    mix_stem_ao = nt.nodes.new("ShaderNodeMix")
    mix_stem_ao.data_type = "RGBA"
    mix_stem_ao.inputs["B"].default_value = hex_rgba("#160C08")
    nt.links.new(vsep.outputs["Blue"], mix_stem_ao.inputs["Factor"])
    nt.links.new(mix_ao.outputs["Result"], mix_stem_ao.inputs["A"])

    # Natural earthy tonal variation
    grain_r = nt.nodes.new("ShaderNodeMapRange")
    grain_r.inputs["From Min"].default_value = 0.24
    grain_r.inputs["From Max"].default_value = 0.80
    grain_r.inputs["To Min"].default_value = 0.78
    grain_r.inputs["To Max"].default_value = 1.12
    grain_r.clamp = True
    nt.links.new(n_clod.outputs["Fac"], grain_r.inputs["Value"])

    mix_grain = nt.nodes.new("ShaderNodeMix")
    mix_grain.data_type = "RGBA"
    mix_grain.blend_type = "MULTIPLY"
    mix_grain.inputs["Factor"].default_value = 0.46
    nt.links.new(mix_stem_ao.outputs["Result"], mix_grain.inputs["A"])
    nt.links.new(grain_r.outputs["Result"], mix_grain.inputs["B"])

    # Roughness: soft matte compacted soil sides (0.79) -> dry powdery dusty top ridges (0.95)
    # (avoids glossy chocolate/fudge sheen while keeping softbox rolloff!)
    r_base = nt.nodes.new("ShaderNodeMapRange")
    r_base.inputs["From Min"].default_value = 0.0
    r_base.inputs["From Max"].default_value = 1.0
    r_base.inputs["To Min"].default_value = 0.79
    r_base.inputs["To Max"].default_value = 0.95
    r_base.clamp = True
    nt.links.new(dust_top.outputs["Value"], r_base.inputs["Value"])

    # Bump modulated by dusty/rough top ridge mask: authentic fine crumbly soil on top, soft smooth sides
    bump_h = nt.nodes.new("ShaderNodeMath")
    bump_h.operation = "MULTIPLY_ADD"
    bump_h.inputs[1].default_value = 0.68
    nt.links.new(n_clod.outputs["Fac"], bump_h.inputs[0])
    vor_m = nt.nodes.new("ShaderNodeMath")
    vor_m.operation = "MULTIPLY"
    vor_m.inputs[1].default_value = 0.32
    nt.links.new(vor.outputs["Distance"], vor_m.inputs[0])
    nt.links.new(vor_m.outputs["Value"], bump_h.inputs[2])

    b_str = nt.nodes.new("ShaderNodeMapRange")
    b_str.inputs["From Min"].default_value = 0.0
    b_str.inputs["From Max"].default_value = 1.0
    b_str.inputs["To Min"].default_value = 0.14
    b_str.inputs["To Max"].default_value = 0.62
    b_str.clamp = True
    nt.links.new(dust_top.outputs["Value"], b_str.inputs["Value"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = 0.022
    nt.links.new(b_str.outputs["Result"], bump.inputs["Strength"])
    nt.links.new(bump_h.outputs["Value"], bump.inputs["Height"])

    bsdf.inputs["Specular IOR Level"].default_value = 0.18
    bsdf.inputs["Sheen Weight"].default_value = 0.0
    bsdf.inputs["Subsurface Weight"].default_value = 0.025
    bsdf.inputs["Subsurface Scale"].default_value = 0.010
    bsdf.inputs["Subsurface Radius"].default_value = (0.75, 0.45, 0.30)

    nt.links.new(mix_grain.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(r_base.outputs["Result"], bsdf.inputs["Roughness"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_crumb_material(name="CrumbMat", top_hex="#7A5A4B", bot_hex="#472F25"):
    """Smooth, slightly dusty sculpted earth-pebble shader that catches clear top
    studio highlights so crumbs unmistakably read as raised 3D lumps resting ON
    the soil surface (never dark holes)."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    geom = nt.nodes.new("ShaderNodeNewGeometry")
    sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geom.outputs["Normal"], sep_n.inputs["Vector"])

    up_map = nt.nodes.new("ShaderNodeMapRange")
    up_map.inputs["From Min"].default_value = -0.15
    up_map.inputs["From Max"].default_value = 0.78
    up_map.interpolation_type = "SMOOTHSTEP"
    up_map.clamp = True
    nt.links.new(sep_n.outputs["Z"], up_map.inputs["Value"])

    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.inputs["A"].default_value = hex_rgba(bot_hex)
    mix.inputs["B"].default_value = hex_rgba(top_hex)
    nt.links.new(up_map.outputs["Result"], mix.inputs["Factor"])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    n_f = nt.nodes.new("ShaderNodeTexNoise")
    n_f.inputs["Scale"].default_value = 18.0
    n_f.inputs["Detail"].default_value = 4.0
    nt.links.new(tc.outputs["Object"], n_f.inputs["Vector"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.16
    bump.inputs["Distance"].default_value = 0.010
    nt.links.new(n_f.outputs["Fac"], bump.inputs["Height"])

    bsdf.inputs["Roughness"].default_value = 0.76
    bsdf.inputs["Specular IOR Level"].default_value = 0.22
    bsdf.inputs["Sheen Weight"].default_value = 0.0
    bsdf.inputs["Subsurface Weight"].default_value = 0.04
    bsdf.inputs["Subsurface Scale"].default_value = 0.015
    bsdf.inputs["Subsurface Radius"].default_value = (0.75, 0.48, 0.34)

    nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_plant_material(name="PlantMat"):
    """One unified soft soft vinyl botanical green material across stem, Y-fork,
    and both thick chubby leaves — zero hard plastic clearcoat stripe, broad
    creamy-yellow satin highlight, and gentle lighter-green subsurface glow."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    # Vertex attribute PlantUV:
    #   R = along-leaf progression u (0 at fork -> 1 at tip); on stem, stem_s
    #   G = midrib glow weight (1 along lush inner leaf center/vein, 0 at outer rim & stem)
    #   B = stem weight (1 on lower stem -> 0 across Y-fork into leaves)
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "PlantMask"
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    nt.links.new(attr.outputs["Color"], sep.inputs["Color"])

    # Slight shift toward spring leaf green (~90 deg hue under AgX) for crisp match to sprout-look-1.jpg
    leaf_ramp = nt.nodes.new("ShaderNodeValToRGB")
    e0 = leaf_ramp.color_ramp.elements[0]
    e0.position = 0.0
    e0.color = hex_rgba("#217A1E")   # rich fresh botanical green at stalk/fork
    e1 = leaf_ramp.color_ramp.elements.new(0.32)
    e1.color = hex_rgba("#35A927")   # vibrant spring leaf-green body
    e2 = leaf_ramp.color_ramp.elements.new(0.75)
    e2.color = hex_rgba("#59CB36")   # fresh sunlit leaf-green upper blade
    e3 = leaf_ramp.color_ramp.elements[1]
    e3.position = 1.0
    e3.color = hex_rgba("#8AE04D")   # warm sunny spring-green rounded tip
    nt.links.new(sep.outputs["Red"], leaf_ramp.inputs["Fac"])

    # Soft luminous chartreuse-cream central midrib glow (lush green surrounds it, never washes chalky!)
    mix_vein = nt.nodes.new("ShaderNodeMix")
    mix_vein.data_type = "RGBA"
    mix_vein.inputs["B"].default_value = hex_rgba("#CEF478")
    vein_scale = nt.nodes.new("ShaderNodeMath")
    vein_scale.operation = "MULTIPLY"
    vein_scale.inputs[1].default_value = 0.52
    nt.links.new(sep.outputs["Green"], vein_scale.inputs[0])
    nt.links.new(vein_scale.outputs["Value"], mix_vein.inputs["Factor"])
    nt.links.new(leaf_ramp.outputs["Color"], mix_vein.inputs["A"])

    # Stem color: exact same fresh green family as leaves, slightly lighter at the soil base
    stem_ramp = nt.nodes.new("ShaderNodeValToRGB")
    stem_ramp.color_ramp.elements[0].position = 0.0
    stem_ramp.color_ramp.elements[0].color = hex_rgba("#4EA532")  # softly lighter fresh green near soil base
    stem_ramp.color_ramp.elements[1].position = 1.0
    stem_ramp.color_ramp.elements[1].color = hex_rgba("#2B8120")  # seamless fork match
    nt.links.new(sep.outputs["Red"], stem_ramp.inputs["Fac"])

    mix_stem_leaf = nt.nodes.new("ShaderNodeMix")
    mix_stem_leaf.data_type = "RGBA"
    nt.links.new(sep.outputs["Blue"], mix_stem_leaf.inputs["Factor"])
    nt.links.new(mix_vein.outputs["Result"], mix_stem_leaf.inputs["A"])
    nt.links.new(stem_ramp.outputs["Color"], mix_stem_leaf.inputs["B"])

    geom = nt.nodes.new("ShaderNodeNewGeometry")
    sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geom.outputs["Normal"], sep_n.inputs["Vector"])
    up_w = nt.nodes.new("ShaderNodeMapRange")
    up_w.inputs["From Min"].default_value = -0.35
    up_w.inputs["From Max"].default_value = 0.85
    up_w.inputs["To Min"].default_value = 0.0
    up_w.inputs["To Max"].default_value = 1.0
    up_w.clamp = True
    nt.links.new(sep_n.outputs["Z"], up_w.inputs["Value"])

    mix_under = nt.nodes.new("ShaderNodeMix")
    mix_under.data_type = "RGBA"
    mix_under.inputs["A"].default_value = hex_rgba("#1E6816")
    under_fac = nt.nodes.new("ShaderNodeMapRange")
    under_fac.inputs["From Min"].default_value = 0.0
    under_fac.inputs["From Max"].default_value = 1.0
    under_fac.inputs["To Min"].default_value = 0.60
    under_fac.inputs["To Max"].default_value = 1.0
    nt.links.new(up_w.outputs["Result"], under_fac.inputs["Value"])
    nt.links.new(under_fac.outputs["Result"], mix_under.inputs["Factor"])
    nt.links.new(mix_stem_leaf.outputs["Result"], mix_under.inputs["B"])

    # Soft-touch Airbnb satin finish: 0.34 on upper leaf blades, slightly softer 0.48 on stem/fork saddle
    r_plant = nt.nodes.new("ShaderNodeMapRange")
    r_plant.inputs["From Min"].default_value = 0.0
    r_plant.inputs["From Max"].default_value = 1.0
    r_plant.inputs["To Min"].default_value = 0.34
    r_plant.inputs["To Max"].default_value = 0.48
    r_plant.clamp = True
    nt.links.new(sep.outputs["Blue"], r_plant.inputs["Value"])

    bsdf.inputs["Specular IOR Level"].default_value = 0.28
    bsdf.inputs["Specular Tint"].default_value = hex_rgba("#DAF89C")
    bsdf.inputs["Coat Weight"].default_value = 0.0
    bsdf.inputs["Subsurface Weight"].default_value = 0.30
    bsdf.inputs["Subsurface Scale"].default_value = 0.072
    bsdf.inputs["Subsurface Radius"].default_value = (0.42, 1.0, 0.16)
    bsdf.inputs["Sheen Weight"].default_value = 0.0

    nt.links.new(mix_under.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(r_plant.outputs["Result"], bsdf.inputs["Roughness"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def build_loam_block(mat):
    """Build a chunky, slightly irregular hand-shaped rounded block of loam soil:
    lumpy uneven top edges with sculpted earthen mounds/shelf ledges, a snug
    natural hollow for the emerging stem (no hard ring or donut crater), and
    smoother compacted sides seated gently on z = 0."""
    mesh = bpy.data.meshes.new("LoamBlockMesh")
    obj = bpy.data.objects.new("LoamBlock", mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=32, use_grid_fill=True)

    # Chunky plush pillow-block proportions with plumb rounded walls (no top overhang!)
    hx, hy, hz = 0.88, 0.87, 0.54
    r_xy = 0.34
    r_z = 0.25

    noise.seed_set(314)
    soil_masks = []

    for v in bm.verts:
        px, py, pz = v.co.x, v.co.y, v.co.z
        sx = px * hx
        sy = py * hy
        sz = pz * hz

        # Slight hand-shaped organic irregularity so the block isn't a clone-perfect cube
        asym_x = 0.028 * math.sin(sy * 2.3 + 0.6) + 0.018 * math.cos(sz * 3.1 - 0.4)
        asym_y = 0.025 * math.cos(sx * 2.1 - 0.5) - 0.016 * (sx * sy)
        sx += asym_x
        sy += asym_y

        ix = hx - r_xy
        iy = hy - r_xy
        iz = hz - r_z
        cx = clamp(sx, -ix, ix)
        cy = clamp(sy, -iy, iy)
        cz = clamp(sz, -iz, iz)
        dx = (sx - cx) / r_xy
        dy = (sy - cy) / r_xy
        dz = (sz - cz) / r_z
        dlen = math.sqrt(dx * dx + dy * dy + dz * dz)
        if dlen > 1e-6:
            rx = cx + (dx / dlen) * r_xy
            ry = cy + (dy / dlen) * r_xy
            rz = cz + (dz / dlen) * r_z
        else:
            rx, ry, rz = sx, sy, sz

        rz += hz  # bottom ~ 0, top ~ 1.08

        top_z = 2.0 * hz
        top_w = smoothstep(top_z * 0.72, top_z * 0.94, rz)
        rim_w = smoothstep(top_z * 0.64, top_z * 0.88, rz) * (1.0 - smoothstep(top_z * 0.94, top_z * 1.02, rz))
        side_w = smoothstep(0.06, 0.24, rz) * (1.0 - top_w)
        r_center = math.sqrt(rx * rx + ry * ry)

        # Uneven, lumpy, organic top rim profile (higher gentle mounds on left & back-right,
        # subtle dip in front-right resting zone for the 3 sculpted soil crumbs!)
        rim_wave = (
            0.048 * math.sin(rx * 3.1 - 0.7) * math.cos(ry * 2.4 + 0.3)
            + 0.036 * noise.noise(Vector((rx * 1.9 + 2.1, ry * 1.9 - 1.3, 0.5)))
        )

        # Soft raised organic earthen mounds (NO poked-in crater dimples!) — rougher on left/back,
        # gently smoothed dark-cocoa shoulder at front-right where the 3 sculpted crumbs rest.
        crumb_zone = math.exp(-((rx - 0.34) ** 2 + (ry + 0.26) ** 2) / (0.46 ** 2))
        left_rough = smoothstep(0.45, -0.55, rx) * 0.65 + 0.35
        lump_scale = (1.0 - 0.84 * crumb_zone) * (0.58 + 0.52 * left_rough)

        n_big = fbm(Vector((rx * 2.1 + 4.3, ry * 2.1 + 1.9, rz * 1.4)), octaves=4, lacunarity=2.1, gain=0.52)
        n_med = fbm(Vector((rx * 4.8 - 1.7, ry * 4.8 + 3.4, rz * 2.2)), octaves=4, lacunarity=2.15, gain=0.52)
        # Fine raised soil clod pillows (positive-biased so valleys stay shallow & mounds look heaped!)
        n_clod_up = abs(fbm(Vector((rx * 3.4 + 2.6, ry * 3.4 - 4.1, 0.9)), octaves=3))
        n_fine = fbm(Vector((rx * 9.2 + 0.4, ry * 9.2 - 1.8, 2.0)), octaves=3)

        # Gentle organic terrace ridge along front-left & subtle back-right shoulder (matching reference)
        ledge = 0.044 * math.exp(-((ry + 0.44 - 0.14 * rx) / 0.105) ** 2) * smoothstep(0.16, -0.58, rx)
        back_ledge = 0.038 * math.exp(-((rx - 0.46) / 0.25) ** 2) * smoothstep(-0.08, 0.56, ry)

        # Clamp negative dips softly so top soil feels heaped & crumbly rather than finger-poked
        heaped_big = max(n_big, -0.16) * 0.115
        heaped_med = max(n_med, -0.18) * 0.048
        terrain = (
            (heaped_big + heaped_med + (n_clod_up - 0.18) * 0.085 + n_fine * 0.024) * lump_scale
            + rim_wave * 0.58
            + ledge
            + back_ledge
            + 0.026 * (1.0 - smoothstep(0.0, 0.92, r_center))
        )
        top_disp = terrain * top_w

        # Gentle vertical inward taper on top rim + soft organic hand-shaped edge irregularity (no notches!)
        taper_in = -0.024 * smoothstep(top_z * 0.55, top_z * 0.98, rz)
        edge_lumpy = n_big * 0.018 * (rim_w + 0.28 * top_w)
        side_soft = fbm(Vector((rx * 2.0 - 0.8, ry * 2.0 + 1.1, rz * 2.2)), octaves=3) * 0.016 * side_w

        if r_center > 1e-5:
            ux, uy = rx / r_center, ry / r_center
        else:
            ux, uy = 0.0, 0.0
        rx += ux * (taper_in + edge_lumpy + side_soft)
        ry += uy * (taper_in + edge_lumpy + side_soft)

        # Snug soft earth pinch right around emerging stem (NO wide crater or hard ring!)
        nest = -0.082 * math.exp(-(r_center / 0.115) ** 2) * top_w
        stem_hill = 0.034 * math.exp(-((rx + 0.12) ** 2 + (ry - 0.08) ** 2) / (0.28 ** 2)) * top_w

        rz += top_disp + nest + stem_hill

        # Ground bottom smoothly on z = 0 with tiny soft bevel
        if rz < 0.025:
            rz = max(0.0, rz * 0.4)

        # Scale finished hand-shaped loam block into a smaller, lower base (plant leads)
        # while keeping the exact sculpted mounds, ledges, and front-right crumb shoulder.
        wx = rx * SOIL_SCALE_XY
        wy = ry * SOIL_SCALE_XY
        wz = rz * SOIL_SCALE_Z
        # Replace stem-tuck pinch in world space so it snugly hugs the full-size emerging stem
        # (undo normalized nest first so there is zero wide crater on the smaller top!)
        wr_center = math.sqrt(wx * wx + wy * wy)
        wz -= nest * SOIL_SCALE_Z
        wz += -0.050 * math.exp(-(wr_center / 0.115) ** 2) * top_w
        if wz < 0.0:
            wz = 0.0
        # Keep subtle top mound relief crisp on the compact block
        wz += top_disp * SOIL_SCALE_Z * 0.20

        v.co = Vector((wx, wy, wz))

        # Selective dry-dust ridge mask: strongest on rough sunlit left & back mounds, low on smooth front-right!
        dry_ridge = clamp(
            0.34 + terrain * 4.8 + 0.38 * (n_clod_up - 0.16) + 0.24 * left_rough - 0.62 * crumb_zone,
            0.0, 1.0,
        )
        stem_shadow = 0.72 * math.exp(-(wr_center / 0.128) ** 2) * top_w
        soil_masks.append((clamp(top_w, 0.0, 1.0), dry_ridge, clamp(stem_shadow, 0.0, 1.0), 1.0))

    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()

    col_attr = mesh.color_attributes.new(name="SoilMask", type="FLOAT_COLOR", domain="POINT")
    flat = []
    for c in soil_masks:
        flat.extend(c)
    col_attr.data.foreach_set("color", flat)

    set_smooth(mesh)
    obj.data.materials.append(mat)
    return obj


def sample_loam_top(loam_obj, x, y):
    """Ray-cast straight down onto the loam block for exact height & surface normal."""
    ok, loc, norm, _idx = loam_obj.ray_cast(Vector((x, y, 3.0)), Vector((0.0, 0.0, -1.0)))
    if ok:
        return loc.z, norm
    return 1.08, Vector((0.0, 0.0, 1.0))


def build_crumb(name, radius, scale_xyz, seed, mat):
    """Build a plump, smooth, rounded earthen lump meant to sit proudly ON top
    of the soil block (flat-ish resting base, plump rounded highlight dome)."""
    mesh = bpy.data.meshes.new(name + "Mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=3, radius=radius)
    noise.seed_set(seed)
    for v in bm.verts:
        p = v.co * (4.0 / max(radius, 0.01)) + Vector((seed * 1.9, seed * 0.7, 0.3))
        n = fbm(p, octaves=3)
        v.co *= 1.0 + n * 0.20
        v.co.x *= scale_xyz[0]
        v.co.y *= scale_xyz[1]
        v.co.z *= scale_xyz[2]
        # Gently flatten bottom cushion so the lump rests solidly on top of soil (not floating, not buried!)
        bot = -radius * scale_xyz[2] * 0.38
        if v.co.z < bot:
            v.co.z = bot + (v.co.z - bot) * 0.25
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj.data.materials.append(mat)
    return obj


def stem_centerline(s):
    """Smooth gently S-curved organic stem spine in camera-aligned space.
    s in [0, 1]: longer visible young-plant stem sweeping subtly left through the
    lower cotyledon node and straightening gracefully upward into the upper crown."""
    x = -0.056 * math.sin(s * math.pi * 1.15) - 0.022 * (s ** 1.5) + 0.036 * math.sin(s * math.pi * 2.0) * (s ** 0.8)
    y = 0.016 * math.sin(s * math.pi)
    z = STEM_Z0 + STEM_DZ * s
    return Vector((x, y, z))


def build_primitive_tube(bm, points_and_radii, segs=22, cap_start=True, cap_end=True):
    """Append a smooth curved circular/oval tube into bmesh `bm`."""
    rings = []
    n = len(points_and_radii)
    for i, (pt, rx, ry) in enumerate(points_and_radii):
        p_prev = points_and_radii[max(0, i - 1)][0]
        p_next = points_and_radii[min(n - 1, i + 1)][0]
        tang = (p_next - p_prev).normalized()
        ref = Vector((0.0, 1.0, 0.0)) if abs(tang.y) < 0.9 else Vector((1.0, 0.0, 0.0))
        bx = ref.cross(tang).normalized()
        by = tang.cross(bx).normalized()
        row = []
        for j in range(segs):
            a = 2.0 * math.pi * j / segs
            row.append(bm.verts.new(pt + bx * (math.cos(a) * rx) + by * (math.sin(a) * ry)))
        rings.append(row)
    for i in range(n - 1):
        r0, r1 = rings[i], rings[i + 1]
        for j in range(segs):
            jn = (j + 1) % segs
            bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
    if cap_start:
        bm.faces.new(list(reversed(rings[0])))
    if cap_end:
        bm.faces.new(rings[-1])


def add_chubby_leaf_to_bm(bm, origin, rot_eul, length, max_width, thickness, arch, cup,
                          stalk_r=0.062, pointed=0.0):
    """Append a thick, chubby, soft-edged soft vinyl leaf (plus seamless flared
    petiole neck) directly into `bm`, ready to be voxel-welded into one
    continuous organic plant mesh.
      pointed = 0.0 -> plush rounded baby cotyledon (soft round oval nose)
      pointed = 1.0 -> slightly narrower, gently pointed young true leaf (still plump soft vinyl)"""
    rot_m = Euler(rot_eul, "XYZ").to_matrix()
    nu = 34
    nv = 24
    rings = []
    for i in range(1, nu):
        # Slightly denser sampling near the rounded tip so cotyledons keep a smooth pillowy nose
        u_lin = i / nu
        u = u_lin if pointed > 0.5 else math.sin(u_lin * math.pi * 0.5) ** 1.15
        u = clamp(u, 0.01, 0.992)
        stalk_w = stalk_r * (1.0 - smoothstep(0.0, 0.24, u))
        # Plump rounded oval cotyledon (pointed=0) vs gently pointed soft-vinyl ovate true leaf (pointed=1)
        blade_round = (math.sin(u * math.pi) ** 0.56) * (0.94 + 0.18 * math.sin(u * math.pi * 0.95))
        tip_taper = 1.0 - 0.28 * (smoothstep(0.55, 1.0, u) ** 1.35)
        blade_point = (math.sin(clamp(u ** 0.88, 0.0, 1.0) * math.pi) ** 0.84) * (1.04 + 0.18 * math.sin(u * math.pi * 0.78)) * tip_taper
        blade = blade_round * (1.0 - pointed) + blade_point * pointed

        half_w = max_width * 0.5 * blade * (0.24 + 0.76 * smoothstep(0.03, 0.24, u)) + stalk_w
        half_w = max(half_w, 0.022)

        # CHUBBY soft vinyl thickness tapering softly into pillowy rounded rims (no sharp needle tips!)
        stalk_t = stalk_r * (1.0 - smoothstep(0.0, 0.24, u))
        tip_thin = 0.30 + 0.10 * pointed
        blade_t = thickness * (0.70 + 0.40 * math.sin(u * math.pi)) * (1.0 - tip_thin * smoothstep(0.68, 1.0, u))
        half_t = max(blade_t, stalk_t)

        cx = u * length
        # Gentle graceful arch rising slightly from fork then curving gently outward
        cz = arch * math.sin(u * math.pi * 0.88) - 0.055 * (u ** 2.2) * length

        blade_mask = smoothstep(0.10, 0.30, u) * (1.0 - smoothstep(0.84, 1.0, u))
        crease_top = thickness * (0.24 + 0.05 * pointed)
        crease_bot = thickness * 0.20
        row = []
        for j in range(nv):
            phi = 2.0 * math.pi * j / nv
            cp = math.cos(phi)  # -1..+1 across leaf width
            sp = math.sin(phi)  # +1 top, -1 bottom
            abs_cp = abs(cp)

            y = cp * half_w
            # Very soft pillowy soft vinyl superellipse cross-section (plump round edges!)
            z_pill = math.copysign(abs(sp) ** 0.68, sp) * half_t * (1.0 - 0.16 * (abs_cp ** 2.2))

            # Cozy soft upward cupping across the width of the leaf
            z_cup = cup * (abs_cp ** 1.65) * half_w * blade_mask

            # Soft gentle rounded midrib crease on upper face + plush keel underneath
            if sp > 0.0:
                z_pill -= crease_top * math.exp(-((abs_cp) / 0.26) ** 2) * sp * blade_mask
            else:
                z_pill -= crease_bot * math.exp(-((abs_cp) / 0.30) ** 2) * (-sp) * blade_mask

            local_p = Vector((cx, y, cz + z_pill + z_cup))
            row.append(bm.verts.new(origin + rot_m @ local_p))
        rings.append(row)

    base_v = bm.verts.new(origin + rot_m @ Vector((-0.035, 0.0, -0.008)))
    tip_z = arch * math.sin(math.pi * 0.88) - 0.055 * length
    tip_v = bm.verts.new(origin + rot_m @ Vector((length * 1.002, 0.0, tip_z)))

    for j in range(nv):
        jn = (j + 1) % nv
        bm.faces.new((base_v, rings[0][jn], rings[0][j]))
    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for j in range(nv):
            jn = (j + 1) % nv
            bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
    for j in range(nv):
        jn = (j + 1) % nv
        bm.faces.new((rings[-1][j], rings[-1][jn], tip_v))


def build_seamless_sprout(mat):
    """Sculpt a young 4-leaf plant: one continuous plump gently S-curved stem,
    a lower pair of soft rounded cotyledons (~64% of 0ca232c's leaf size), and
    a slightly smaller, gently more pointed pair of upper true leaves rotated in
    3D cross-angle at the crown, voxel-welded into ONE seamless soft vinyl mesh!

    Returns `(obj, rig_data)` with generalized per-leaf skinning weights and
    smooth rest spine coordinates so the entire plant bends continuously as one
    living thing with trailing upper-stem lag."""
    low_pt = stem_centerline(STEM_LOW_S)
    top_pt = stem_centerline(1.0)

    # 4 leaves in camera-aligned sprout space (+X right, +Y away/back, +Z up).
    # True 3D spiral/decussate twist (~40-50 deg cross-angle between lower & upper pairs)
    # chosen so all 4 leaves catch distinct light AND retain clean air gaps at 56 px:
    #   - low_l: front-left rounded cotyledon (y < 0 drops screen y cleanly below top_l)
    #   - low_r: right/slightly-back rounded cotyledon (gentle low arch)
    #   - top_l: back-left true leaf, steeper reach, slightly smaller & gently pointed
    #   - top_r: slightly front-right true leaf, higher & steeper reach, gently pointed
    leaf_specs = [
        {
            "name": "low_l",
            "tier": "low",
            "side": -1.0,
            "node_s": STEM_LOW_S,
            "node_z": low_pt.z,
            "origin": low_pt + Vector((-0.026, -0.008, 0.004)),
            "eul": (math.radians(-18.0), math.radians(-11.0), math.radians(192.0)),
            "length": 0.92 * LOW_LEAF_SCALE,
            "width": 0.70 * LOW_LEAF_SCALE,
            "thick": 0.114,
            "arch": 0.118,
            "cup": 0.22,
            "stalk_r": 0.056,
            "pointed": 0.0,
            "glow_lat": 0.48,
            "glow_mul": 0.84,
            "u_bias": 0.0,
        },
        {
            "name": "low_r",
            "tier": "low",
            "side": 1.0,
            "node_s": STEM_LOW_S - 0.025,
            "node_z": stem_centerline(STEM_LOW_S - 0.025).z,
            "origin": stem_centerline(STEM_LOW_S - 0.025) + Vector((0.026, 0.006, -0.006)),
            "eul": (math.radians(20.0), math.radians(-6.0), math.radians(6.0)),
            "length": 0.84 * LOW_LEAF_SCALE,
            "width": 0.64 * LOW_LEAF_SCALE,
            "thick": 0.108,
            "arch": 0.110,
            "cup": 0.23,
            "stalk_r": 0.054,
            "pointed": 0.0,
            "glow_lat": 0.56,
            "glow_mul": 0.92,
            "u_bias": 0.0,
        },
        {
            "name": "top_l",
            "tier": "top",
            "side": -1.0,
            "node_s": 1.0,
            "node_z": top_pt.z,
            "origin": top_pt + Vector((-0.018, 0.010, 0.002)),
            "eul": (math.radians(-28.0), math.radians(-37.0), math.radians(146.0)),
            "length": 0.94 * TOP_LEAF_SCALE,
            "width": 0.58 * TOP_LEAF_SCALE,
            "thick": 0.102,
            "arch": 0.118,
            "cup": 0.24,
            "stalk_r": 0.048,
            "pointed": 0.90,
            "glow_lat": 0.44,
            "glow_mul": 0.86,
            "u_bias": 0.03,
        },
        {
            "name": "top_r",
            "tier": "top",
            "side": 1.0,
            "node_s": 0.975,
            "node_z": stem_centerline(0.975).z,
            "origin": stem_centerline(0.975) + Vector((0.020, -0.008, -0.006)),
            "eul": (math.radians(28.0), math.radians(-37.0), math.radians(-10.0)),
            "length": 0.86 * TOP_LEAF_SCALE,
            "width": 0.53 * TOP_LEAF_SCALE,
            "thick": 0.098,
            "arch": 0.112,
            "cup": 0.25,
            "stalk_r": 0.046,
            "pointed": 0.90,
            "glow_lat": 0.50,
            "glow_mul": 0.94,
            "u_bias": 0.03,
        },
    ]

    bm = bmesh.new()

    # 1. Longer, plump, organically tapered S-curved stem (sturdy at soil -> tender at top crown)
    stem_pts = []
    for i in range(36):
        s = i / 35.0
        pt = stem_centerline(s)
        r_base = 0.086 * (1.0 - 0.34 * (s ** 0.92))  # 0.086 at root -> ~0.070 at low node -> 0.057 at crown
        # Gentle organic swell right at lower cotyledon node and top apical fork
        low_swell = 0.016 * math.exp(-((s - STEM_LOW_S) / 0.085) ** 2)
        top_flare = 0.018 * (smoothstep(0.82, 1.0, s) ** 1.3)
        rx = r_base + (low_swell + top_flare) * 1.35
        ry = r_base + (low_swell + top_flare) * 0.55
        stem_pts.append((pt, rx, ry))
    build_primitive_tube(bm, stem_pts, segs=24)

    # 2. Smooth organic curved branching petiole stalks merging out of the stem at each node
    for sp in leaf_specs:
        rot_m = Euler(sp["eul"], "XYZ").to_matrix()
        leaf_dir = rot_m @ Vector((1.0, 0.0, 0.0))
        s_start = clamp(sp["node_s"] - (0.14 if sp["tier"] == "low" else 0.12), 0.10, 0.96)
        p_start = stem_centerline(s_start) + Vector((0.008 * sp["side"], 0.0, 0.0))
        p_mid = sp["origin"] + leaf_dir * 0.045
        p_end = sp["origin"] + leaf_dir * (0.19 if sp["tier"] == "low" else 0.16)
        rad0 = sp["stalk_r"] * 1.08
        stalk = []
        for k in range(12):
            t = k / 11.0
            mt = 1.0 - t
            pt = p_start * (mt * mt) + p_mid * (2.0 * mt * t) + p_end * (t * t)
            rad = rad0 * (1.0 - 0.10 * t)
            stalk.append((pt, rad * 1.05, rad * 0.95))
        build_primitive_tube(bm, stalk, segs=18)

    # 3. Lower rounded cotyledons + upper gently pointed true leaves
    for sp in leaf_specs:
        add_chubby_leaf_to_bm(
            bm, sp["origin"], sp["eul"],
            sp["length"], sp["width"], sp["thick"], sp["arch"], sp["cup"],
            stalk_r=sp["stalk_r"], pointed=sp["pointed"],
        )

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    mesh = bpy.data.meshes.new("SproutMesh")
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("SproutPlant", mesh)
    bpy.context.collection.objects.link(obj)

    # Weld full stem + 4 branching stalks + 4 leaves into ONE single seamless soft vinyl form!
    remesh = obj.modifiers.new("WeldRemesh", "REMESH")
    remesh.mode = "VOXEL"
    remesh.voxel_size = 0.0115
    remesh.adaptivity = 0.0
    remesh.use_smooth_shade = True

    # Silky soft organic fillets at both nodes without over-rounding the pointed upper tips!
    sm = obj.modifiers.new("FilletSmooth", "SMOOTH")
    sm.factor = 0.54
    sm.iterations = 14

    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(deps)
    baked_mesh = bpy.data.meshes.new_from_object(eval_obj)
    baked_mesh.name = "SproutBakedMesh"
    obj.modifiers.clear()
    old_mesh = obj.data
    obj.data = baked_mesh
    bpy.data.meshes.remove(old_mesh)
    set_smooth(baked_mesh)

    # Precompute matrices, smooth per-leaf ownership weights, rest spine_z, and PlantMask colors
    leaves_rig = []
    for sp in leaf_specs:
        rot = Euler(sp["eul"], "XYZ").to_matrix()
        leaves_rig.append({
            "name": sp["name"],
            "tier": sp["tier"],
            "origin": sp["origin"].copy(),
            "rot": rot,
            "rot_inv": rot.transposed(),
            "node_z": sp["node_z"],
            "length": sp["length"],
            "width": sp["width"],
            "glow_lat": sp["glow_lat"],
            "glow_mul": sp["glow_mul"],
            "u_bias": sp["u_bias"],
        })

    n_leaves = len(leaves_rig)
    rest_data = []
    mask_flat = []

    for v in baked_mesh.vertices:
        p = v.co.copy()
        stem_s = clamp((p.z - STEM_Z0) / STEM_DZ, 0.0, 1.0)
        sc_here = stem_centerline(stem_s)
        d_stem = math.sqrt((p.x - sc_here.x) ** 2 + (p.y - sc_here.y) ** 2 + max(0.0, p.z - top_pt.z) ** 2)

        # Evaluate local frame & distance proxy to each of the 4 leaves
        pls = []
        ds = []
        for lr in leaves_rig:
            pl = lr["rot_inv"] @ (p - lr["origin"])
            ln = lr["length"]
            dl = math.sqrt(
                (max(0.0, -pl.x)) ** 2
                + (max(0.0, pl.x - ln)) ** 2
                + (pl.y * 0.68) ** 2
                + (pl.z * 0.92) ** 2
            )
            pls.append(pl)
            ds.append(dl)

        # Soft partition ownership across leaves using inverse-distance softmax gated by radial emergence from stem
        best_k = min(range(n_leaves), key=lambda k: ds[k])
        d_min = ds[best_k]
        raw_w = [0.0] * n_leaves
        for k, lr in enumerate(leaves_rig):
            pl = pls[k]
            reach = 0.19 if lr["tier"] == "low" else 0.16
            along = smoothstep(0.015, reach, pl.x)
            # Suppress ownership on vertices belonging tightly to the main stem shaft
            stem_clear = smoothstep(0.048, 0.135, d_stem) if p.z <= top_pt.z + 0.03 else 1.0
            if lr["tier"] == "low" and p.z > low_pt.z + 0.24:
                # Never let lower leaf weight bleed onto the upper stem
                along *= 1.0 - smoothstep(low_pt.z + 0.24, low_pt.z + 0.34, p.z)
            prox = math.exp(-((ds[k] - d_min) / 0.048) ** 2)
            raw_w[k] = along * stem_clear * prox

        w_sum = sum(raw_w)
        if w_sum > 1.0:
            inv_s = 1.0 / w_sum
            raw_w = [w * inv_s for w in raw_w]
            w_sum = 1.0

        # Smooth rest spine_z: stem vertices use their own p.z; leaf blades smoothly ride their node_z
        # so neither lower nor upper leaves shear when the curved stem bends!
        clamped_z = clamp(p.z, STEM_Z0, top_pt.z)
        spine_z = clamped_z * (1.0 - w_sum) + sum(raw_w[k] * leaves_rig[k]["node_z"] for k in range(n_leaves))

        # Stem color weight: 1 on pure stem, smoothly blending to 0 into all 4 leaves
        pl_b = pls[best_k]
        lr_b = leaves_rig[best_k]
        w_stem_color = 1.0 - smoothstep(0.04, 0.20, pl_b.x) * smoothstep(0.050, 0.125, d_stem if p.z <= top_pt.z + 0.02 else 1.0)
        if p.z > top_pt.z + 0.06:
            w_stem_color *= 1.0 - smoothstep(top_pt.z + 0.06, top_pt.z + 0.14, p.z)

        # Shader progression (R) & soft luminous chartreuse-cream midrib glow (G)
        u_prog = clamp(pl_b.x / lr_b["length"], 0.0, 1.0)
        half_w_est = max(0.045, lr_b["width"] * 0.5 * (math.sin(clamp(u_prog, 0.05, 0.95) * math.pi) ** 0.72))
        v_lat = abs(pl_b.y) / half_w_est
        is_top = smoothstep(-0.035, 0.05, pl_b.z)
        glow = (
            (1.0 - smoothstep(0.0, lr_b["glow_lat"], v_lat))
            * smoothstep(0.11, 0.34, u_prog)
            * (1.0 - smoothstep(0.75, 0.98, u_prog))
            * (0.28 + 0.72 * is_top)
            * lr_b["glow_mul"]
        )
        u_col = clamp(u_prog + lr_b["u_bias"] * smoothstep(0.08, 0.40, u_prog), 0.0, 1.0)
        r_val = u_col * (1.0 - w_stem_color) + stem_s * w_stem_color
        g_val = glow * (1.0 - w_stem_color)
        mask_flat.extend((clamp(r_val, 0.0, 1.0), clamp(g_val, 0.0, 1.0), clamp(w_stem_color, 0.0, 1.0), 1.0))

        # Store compact tuple: (x, y, z, spine_z, w0, w1, w2, w3)
        rest_data.append((p.x, p.y, p.z, spine_z, raw_w[0], raw_w[1], raw_w[2], raw_w[3]))

    pattr = baked_mesh.color_attributes.new(name="PlantMask", type="FLOAT_COLOR", domain="POINT")
    pattr.data.foreach_set("color", mask_flat)
    obj.data.materials.append(mat)

    rig_data = {
        "obj": obj,
        "rest": rest_data,
        "low_pt": low_pt,
        "top_pt": top_pt,
        "leaves": leaves_rig,
    }
    return obj, rig_data


def _build_spine_lut(z0, stem_len, bend_x_base, bend_y_base, bend_x_upper, bend_y_upper, stem_lift, n_steps=64):
    """Integrate the exact arc-length-preserving 3D bent stem centerline in a fast lookup table."""
    ds = 1.0 / n_steps
    dx = 0.0
    dy = 0.0
    dz = 0.0
    lut = [(0.0, 0.0, 0.0, 0.0, 0.0)]  # (dx, dy, dz_disp, ang_x, ang_y)
    for i in range(1, n_steps + 1):
        sm = (i - 0.5) * ds
        ax_m = bend_x_base * (sm ** 1.25) + bend_x_upper * (sm ** 2.6)
        ay_m = bend_y_base * (sm ** 1.25) + bend_y_upper * (sm ** 2.6)
        # Tangent of Euler((ax, ay, 0), 'XYZ') applied to (0, 0, 1): (sin(ay)*cos(ax), -sin(ax), cos(ay)*cos(ax))
        cax, sax = math.cos(ax_m), math.sin(ax_m)
        cay, say = math.cos(ay_m), math.sin(ay_m)
        seg = stem_len * ds
        dx += say * cax * seg
        dy += -sax * seg
        dz += (cay * cax - 1.0) * seg
        s = i * ds
        ax = bend_x_base * (s ** 1.25) + bend_x_upper * (s ** 2.6)
        ay = bend_y_base * (s ** 1.25) + bend_y_upper * (s ** 2.6)
        lut.append((dx, dy, dz + stem_lift * (s ** 1.6), ax, ay))
    return lut


def deform_sprout(rig_data, bend_x_base, bend_y_base, bend_x_upper, bend_y_upper,
                  leaf_deltas, leaf_scales=None, grow_z=1.0, grow_xy=1.0,
                  z_shift=0.0, stem_lift=0.0, top_grow=1.0, arrival_rig=None):
    """Deform the seamless 4-leaf young plant continuously along its entire curved spine:
      1. Rotate/scale each leaf cleanly around its petiole origin with soft node weights.
      2. Integrate an exact inextensible 3D beam curve with phase-lagged upper-stem whip
         so lower cotyledons sway smoothly with mid-stem and upper true leaves follow
         with organic trailing lag — zero cracks or shear at either node.
      3. Optional `arrival_rig` (None in loop and at arrival u=1.0) drives exact rigid
         Rodrigues/SLERP rotation + uniform isotropic leaf scaling (preserving rest-pose
         curvature without vertical grow_z squash) and soil-anchored upward stem extrusion."""
    mesh = rig_data["obj"].data
    verts = mesh.vertices
    leaves = rig_data["leaves"]
    low_z = rig_data["low_pt"].z
    top_z = rig_data["top_pt"].z
    scales = leaf_scales if leaf_scales is not None else (1.0, 1.0, 1.0, 1.0)

    if arrival_rig is not None:
        _deform_sprout_arrival(
            rig_data, bend_x_base, bend_y_base, bend_x_upper, bend_y_upper,
            scales, stem_lift, top_grow, arrival_rig,
        )
        return

    # Precompute world-space delta matrices and origin tuples for all 4 leaves
    dmats = []
    origs = []
    for k, lr in enumerate(leaves):
        dm = lr["rot"] @ Euler(leaf_deltas[k], "XYZ").to_matrix() @ lr["rot_inv"]
        dmats.append((
            dm[0][0], dm[0][1], dm[0][2],
            dm[1][0], dm[1][1], dm[1][2],
            dm[2][0], dm[2][1], dm[2][2],
        ))
        o = lr["origin"]
        origs.append((o.x, o.y, o.z))

    z0 = -0.04
    stem_len = top_z - z0
    inv_stem_len = 1.0 / stem_len
    n_steps = 64
    lut = _build_spine_lut(z0, stem_len, bend_x_base, bend_y_base, bend_x_upper, bend_y_upper, stem_lift, n_steps)

    # Sample lower-node anchor point on the bent curve when top_grow < 1.0
    use_top_grow = top_grow < 0.999999
    if use_top_grow:
        s_low = clamp((low_z - z0) * inv_stem_len, 0.0, 1.0)
        fl = s_low * n_steps
        il = min(int(fl), n_steps - 1)
        tl = fl - il
        l0, l1 = lut[il], lut[il + 1]
        sc_low = stem_centerline(STEM_LOW_S)
        low_bx = sc_low.x + l0[0] + (l1[0] - l0[0]) * tl
        low_by = sc_low.y + l0[1] + (l1[1] - l0[1]) * tl
        low_bz = low_z + l0[2] + (l1[2] - l0[2]) * tl
        inv_top_span = 1.0 / max(top_z - low_z, 1e-4)

    coords = [0.0] * (len(rig_data["rest"]) * 3)
    inv_dz = 1.0 / STEM_DZ
    m0, m1, m2, m3 = dmats
    o0, o1, o2, o3 = origs
    sc0, sc1, sc2, sc3 = scales

    for idx, (rx, ry, rz, spine_z, w0, w1, w2, w3) in enumerate(rig_data["rest"]):
        px, py, pz = rx, ry, rz

        # 1. Softly weighted per-leaf unfurl / secondary breeze flutter / light-reach open
        if w0 > 1e-4:
            dx, dy, dz = (rx - o0[0]) * sc0, (ry - o0[1]) * sc0, (rz - o0[2]) * sc0
            px += (o0[0] + m0[0] * dx + m0[1] * dy + m0[2] * dz - rx) * w0
            py += (o0[1] + m0[3] * dx + m0[4] * dy + m0[5] * dz - ry) * w0
            pz += (o0[2] + m0[6] * dx + m0[7] * dy + m0[8] * dz - rz) * w0
        if w1 > 1e-4:
            dx, dy, dz = (rx - o1[0]) * sc1, (ry - o1[1]) * sc1, (rz - o1[2]) * sc1
            px += (o1[0] + m1[0] * dx + m1[1] * dy + m1[2] * dz - rx) * w1
            py += (o1[1] + m1[3] * dx + m1[4] * dy + m1[5] * dz - ry) * w1
            pz += (o1[2] + m1[6] * dx + m1[7] * dy + m1[8] * dz - rz) * w1
        if w2 > 1e-4:
            dx, dy, dz = (rx - o2[0]) * sc2, (ry - o2[1]) * sc2, (rz - o2[2]) * sc2
            px += (o2[0] + m2[0] * dx + m2[1] * dy + m2[2] * dz - rx) * w2
            py += (o2[1] + m2[3] * dx + m2[4] * dy + m2[5] * dz - ry) * w2
            pz += (o2[2] + m2[6] * dx + m2[7] * dy + m2[8] * dz - rz) * w2
        if w3 > 1e-4:
            dx, dy, dz = (rx - o3[0]) * sc3, (ry - o3[1]) * sc3, (rz - o3[2]) * sc3
            px += (o3[0] + m3[0] * dx + m3[1] * dy + m3[2] * dz - rx) * w3
            py += (o3[1] + m3[3] * dx + m3[4] * dy + m3[5] * dz - ry) * w3
            pz += (o3[2] + m3[6] * dx + m3[7] * dy + m3[8] * dz - rz) * w3

        # 2. Continuous exact curved-spine bending evaluated at smooth vertex `spine_z`
        s = (spine_z - z0) * inv_stem_len
        if s < 0.0:
            s = 0.0
        elif s > 1.0:
            s = 1.0
        fs = s * n_steps
        ii = int(fs)
        if ii >= n_steps:
            ii = n_steps - 1
        ft = fs - ii
        a0, a1 = lut[ii], lut[ii + 1]
        bdx = a0[0] + (a1[0] - a0[0]) * ft
        bdy = a0[1] + (a1[1] - a0[1]) * ft
        bdz = a0[2] + (a1[2] - a0[2]) * ft
        ang_x = a0[3] + (a1[3] - a0[3]) * ft
        ang_y = a0[4] + (a1[4] - a0[4]) * ft

        sg = (spine_z - STEM_Z0) * inv_dz
        if sg < 0.0:
            sg = 0.0
        elif sg > 1.0:
            sg = 1.0
        scx = -0.056 * math.sin(sg * math.pi * 1.15) - 0.022 * (sg ** 1.5) + 0.036 * math.sin(sg * math.pi * 2.0) * (sg ** 0.8)
        scy = 0.016 * math.sin(sg * math.pi)

        ox = px - scx
        oy = py - scy
        oz = pz - spine_z

        # Optional arrival upper-internode elongation above lower cotyledon node
        bx = scx + bdx
        by = scy + bdy
        bz = spine_z + bdz
        if use_top_grow and spine_z > low_z:
            u_seg = (spine_z - low_z) * inv_top_span
            if u_seg > 1.0:
                u_seg = 1.0
            bx = low_bx + (bx - low_bx) * top_grow
            by = low_by + (by - low_by) * top_grow
            bz = low_bz + (bz - low_bz) * top_grow
            # Slightly slenderize the emerging upper shoot as it pushes out
            if w2 + w3 < 0.99:
                shoot_r = 1.0 - (1.0 - top_grow) * 0.28 * u_seg * (1.0 - (w2 + w3))
                ox *= shoot_r
                oy *= shoot_r

        cy, sy = math.cos(ang_y), math.sin(ang_y)
        cx, sx = math.cos(ang_x), math.sin(ang_x)
        # Exact Euler((ang_x, ang_y, 0), 'XYZ') = Ry(ang_y) @ Rx(ang_x)
        px = bx + cy * ox + sy * sx * oy + sy * cx * oz
        py = by + cx * oy - sx * oz
        pz = bz - sy * ox + cy * sx * oy + cy * cx * oz

        # 3. Arrival growth scaling anchored at soil surface z = 0
        px *= grow_xy
        py *= grow_xy
        pz = pz * grow_z + z_shift

        j = idx * 3
        coords[j] = px
        coords[j + 1] = py
        coords[j + 2] = pz

    verts.foreach_set("co", coords)
    mesh.update()


def _get_arrival_rest(rig_data):
    """Lazily compute exact topologically-separated arrival-only skinning weights without
    touching `rig_data['rest']` (so `apply_loop_pose` and `sprout-still` stay 100% bit-for-bit
    identical).

    Uses mesh-edge connected components outside the stem cylinder so the high back rim of
    `low_l` (z up to ~0.81) can NEVER bleed weight to `top_l` (which hovers above it across
    open air). Every vertex on all 4 leaf blades gets exact single-leaf `w_k = 1.0`, exact
    `spine_z = node_z`, and strict `upper_w = 0.0` (low) / `1.0` (top)."""
    cached = rig_data.get("arrival_rest")
    if cached is not None:
        return cached

    from collections import deque

    mesh = rig_data["obj"].data
    rest = rig_data["rest"]
    n_verts = len(rest)
    leaves = rig_data["leaves"]
    low_pt = rig_data["low_pt"]
    top_pt = rig_data["top_pt"]
    low_z = low_pt.z
    n_leaves = len(leaves)
    inv_dz = 1.0 / STEM_DZ

    # Build vertex adjacency once from mesh edges
    adj = [[] for _ in range(n_verts)]
    for e in mesh.edges:
        a, b = e.vertices[0], e.vertices[1]
        adj[a].append(b)
        adj[b].append(a)

    # Identify stem core vs exterior leaf branches, then find connected components of exterior
    d_stems = [0.0] * n_verts
    is_ext = [False] * n_verts
    for i, (rx, ry, rz, *_tail) in enumerate(rest):
        stem_s = clamp((rz - STEM_Z0) * inv_dz, 0.0, 1.0)
        sc = stem_centerline(stem_s)
        ds_val = math.hypot(rx - sc.x, ry - sc.y)
        d_stems[i] = ds_val
        if rz <= top_pt.z - 0.02:
            is_ext[i] = ds_val > 0.132
        else:
            # Right above the voxel-welded apical fork, r > 0.13 cleanly separates top_l and top_r
            is_ext[i] = math.hypot(rx - top_pt.x, ry - top_pt.y) > 0.130

    owner = [-1] * n_verts
    for i in range(n_verts):
        if not is_ext[i] or owner[i] != -1:
            continue
        comp = []
        q = deque([i])
        owner[i] = -2
        while q:
            u_i = q.popleft()
            comp.append(u_i)
            for nb in adj[u_i]:
                if is_ext[nb] and owner[nb] == -1:
                    owner[nb] = -2
                    q.append(nb)
        # Assign entire connected leaf component to the leaf matching its centroid
        cx = sum(rest[v][0] for v in comp) / len(comp)
        cy = sum(rest[v][1] for v in comp) / len(comp)
        cz = sum(rest[v][2] for v in comp) / len(comp)
        cp = Vector((cx, cy, cz))
        best_k = min(
            range(n_leaves),
            key=lambda k: (cp - (leaves[k]["origin"] + leaves[k]["rot"] @ Vector((leaves[k]["length"] * 0.5, 0.0, 0.0)))).length,
        )
        for v in comp:
            owner[v] = best_k

    # Propagate single-leaf ownership inward across the narrow petiole weld collar (BFS distance)
    collar_owner = list(owner)
    bq = deque(i for i in range(n_verts) if owner[i] >= 0)
    while bq:
        u_i = bq.popleft()
        ok = collar_owner[u_i]
        lr = leaves[ok]
        for nb in adj[u_i]:
            if collar_owner[nb] == -1:
                rx, ry, rz = rest[nb][0], rest[nb][1], rest[nb][2]
                if ok in (2, 3) and rz > top_pt.z - 0.02:
                    if rz < top_pt.z + 0.65 and (rz > top_pt.z + 0.015 or d_stems[nb] > 0.045):
                        collar_owner[nb] = ok
                        bq.append(nb)
                elif abs(rz - lr["node_z"]) < 0.18 and d_stems[nb] > 0.045:
                    collar_owner[nb] = ok
                    bq.append(nb)

    out = []
    for i, (rx, ry, rz, *_tail) in enumerate(rest):
        ok = collar_owner[i]
        raw_w = [0.0, 0.0, 0.0, 0.0]
        if owner[i] >= 0:
            # Pure leaf blade vertex: smooth collar ramp ONLY right near its own petiole root
            k = owner[i]
            lr = leaves[k]
            pl = lr["rot_inv"] @ (Vector((rx, ry, rz)) - lr["origin"])
            reach = 0.165 if lr["tier"] == "low" else 0.140
            along = smoothstep(0.015, reach, pl.x)
            raw_w[k] = along
        elif ok >= 0:
            lr = leaves[ok]
            pl = lr["rot_inv"] @ (Vector((rx, ry, rz)) - lr["origin"])
            reach = 0.165 if lr["tier"] == "low" else 0.140
            along = smoothstep(0.015, reach, pl.x)
            # r_top=0.130 was only needed to separate top_l & top_r topologically; above the
            # apical fork (rz > top_pt.z + 0.025) let inner blade margins follow their leaf fully
            # so no unscaled stem spire pokes between the closed upper true leaves!
            if rz <= top_pt.z + 0.025:
                stem_clear = smoothstep(0.052, 0.128, d_stems[i])
            else:
                stem_clear = 1.0
            raw_w[ok] = along * stem_clear

        w_sum = sum(raw_w)
        clamped_z = clamp(rz, STEM_Z0, top_pt.z)
        spine_z = clamped_z * (1.0 - w_sum) + sum(raw_w[k] * leaves[k]["node_z"] for k in range(n_leaves))

        # Strict topological upper-shoot membership: 0 on ALL lower-leaf vertices!
        if owner[i] in (0, 1):
            upper_w = 0.0
        elif owner[i] in (2, 3):
            upper_w = 1.0
        else:
            w_low = raw_w[0] + raw_w[1]
            upper_w = smoothstep(low_z + 0.015, low_z + 0.11, spine_z) * (1.0 - smoothstep(0.05, 0.35, w_low))

        out.append((rx, ry, rz, spine_z, raw_w[0], raw_w[1], raw_w[2], raw_w[3], upper_w))

    rig_data["arrival_rest"] = out
    return out


def _deform_sprout_arrival(rig_data, bend_x_base, bend_y_base, bend_x_upper, bend_y_upper,
                           scales, stem_lift, top_grow, ar):
    """Arrival-only rigid-leaf botanical growth rig:
      - Every leaf blade (w == 1) receives ONLY exact rigid Rodrigues/SLERP rotation,
        uniform isotropic scale, and small closed-bud pivot seating offset (0 at rest).
        Rest-pose leaf curvature and thickness are preserved identically — zero vertical
        grow_z squash and zero LBS pinch across the petiole weld (0 < w < 1).
      - The seedling translates smoothly upward out of the soil dimple (`stem_push_z`),
        soft-clamping only deeply buried root vertices (pz < -0.05) inside [-0.36, -0.05]
        so nothing ever exits the bottom of LoamBlock while every visible pixel above the
        soil stays completely undistorted.
      - The lateral spine position at the soil exit height is subtracted so a gently bowed
        emerging stem stays anchored right in the center dimple between the crumbs."""
    mesh = rig_data["obj"].data
    verts = mesh.vertices
    leaves = rig_data["leaves"]
    low_z = rig_data["low_pt"].z
    top_z = rig_data["top_pt"].z

    origs = [(lr["origin"].x, lr["origin"].y, lr["origin"].z) for lr in leaves]
    l_axes = ar["leaf_axes"]       # 4x (ax, ay, az, angle_rad)
    l_offs = ar["leaf_offsets"]    # 4x (tx, ty, tz)
    o0, o1, o2, o3 = origs
    ax0, ax1, ax2, ax3 = l_axes
    tf0, tf1, tf2, tf3 = l_offs
    sc0, sc1, sc2, sc3 = scales

    stem_push_z = ar["stem_push_z"]
    low_stem_r = ar["low_stem_r"]
    top_stem_r = ar["top_stem_r"]
    top_z_tuck = ar["top_z_tuck"]
    top_bud_hide = ar["top_bud_hide"]
    underground_vis = ar["underground_vis"]
    exit_anchor_w = ar["exit_anchor_w"]

    z0 = -0.04
    stem_len = top_z - z0
    inv_stem_len = 1.0 / stem_len
    n_steps = 64
    lut = _build_spine_lut(z0, stem_len, bend_x_base, bend_y_base, bend_x_upper, bend_y_upper, stem_lift, n_steps)

    def _sample_lut(z_val):
        s_v = clamp((z_val - z0) * inv_stem_len, 0.0, 1.0)
        fv = s_v * n_steps
        iv = min(int(fv), n_steps - 1)
        tv = fv - iv
        p0, p1 = lut[iv], lut[iv + 1]
        return (
            p0[0] + (p1[0] - p0[0]) * tv,
            p0[1] + (p1[1] - p0[1]) * tv,
            p0[2] + (p1[2] - p0[2]) * tv,
            p0[3] + (p1[3] - p0[3]) * tv,
            p0[4] + (p1[4] - p0[4]) * tv,
        )

    def _stem_xy(z_val):
        sg = clamp((z_val - STEM_Z0) / STEM_DZ, 0.0, 1.0)
        return (
            -0.056 * math.sin(sg * math.pi * 1.15) - 0.022 * (sg ** 1.5) + 0.036 * math.sin(sg * math.pi * 2.0) * (sg ** 0.8),
            0.016 * math.sin(sg * math.pi),
        )

    # Lower-node anchor on the bent spine for upper-internode elongation
    use_top_grow = (top_grow < 0.999999) or (abs(top_z_tuck) > 1e-6) or (top_bud_hide < 0.999999) or (top_stem_r < 0.999999)
    l_bdx, l_bdy, l_bdz, _, _ = _sample_lut(low_z)
    sc_lx, sc_ly = _stem_xy(low_z)
    low_bx = sc_lx + l_bdx
    low_by = sc_ly + l_bdy
    low_bz = low_z + l_bdz
    inv_top_span = 1.0 / max(top_z - low_z, 1e-4)

    # Lateral compensation so the emerging stem passes cleanly through the center soil dimple
    if exit_anchor_w > 1e-6:
        z_exit = clamp(-stem_push_z, STEM_Z0, low_z)
        ex_bdx, ex_bdy, _, _, _ = _sample_lut(z_exit)
        ex_sx, ex_sy = _stem_xy(z_exit)
        anchor_dx = (ex_sx + ex_bdx) * exit_anchor_w
        anchor_dy = (ex_sy + ex_bdy) * exit_anchor_w
    else:
        anchor_dx = 0.0
        anchor_dy = 0.0

    # Precompute full-rotation cos/sin matrices for pure blade vertices (w >= 0.999) for speed
    full_m = []
    for (ax, ay, az, ang) in l_axes:
        ca, sa = math.cos(ang), math.sin(ang)
        omc = 1.0 - ca
        full_m.append((
            ca + ax * ax * omc,      ax * ay * omc - az * sa, ax * az * omc + ay * sa,
            ay * ax * omc + az * sa, ca + ay * ay * omc,      ay * az * omc - ax * sa,
            az * ax * omc - ay * sa, az * ay * omc + ax * sa, ca + az * az * omc,
        ))
    fm0, fm1, fm2, fm3 = full_m

    arrival_rest = _get_arrival_rest(rig_data)
    coords = [0.0] * (len(arrival_rest) * 3)
    inv_dz = 1.0 / STEM_DZ

    for idx, (rx, ry, rz, spine_z, w0, w1, w2, w3, upper_w) in enumerate(arrival_rest):
        # 1. Exact rigid Rodrigues/SLERP leaf rotation + uniform isotropic scale + closed-bud pivot offset
        if w0 >= 0.999:
            dx, dy, dz = (rx - o0[0]) * sc0, (ry - o0[1]) * sc0, (rz - o0[2]) * sc0
            px = o0[0] + tf0[0] + fm0[0] * dx + fm0[1] * dy + fm0[2] * dz
            py = o0[1] + tf0[1] + fm0[3] * dx + fm0[4] * dy + fm0[5] * dz
            pz = o0[2] + tf0[2] + fm0[6] * dx + fm0[7] * dy + fm0[8] * dz
        elif w1 >= 0.999:
            dx, dy, dz = (rx - o1[0]) * sc1, (ry - o1[1]) * sc1, (rz - o1[2]) * sc1
            px = o1[0] + tf1[0] + fm1[0] * dx + fm1[1] * dy + fm1[2] * dz
            py = o1[1] + tf1[1] + fm1[3] * dx + fm1[4] * dy + fm1[5] * dz
            pz = o1[2] + tf1[2] + fm1[6] * dx + fm1[7] * dy + fm1[8] * dz
        elif w2 >= 0.999:
            dx, dy, dz = (rx - o2[0]) * sc2, (ry - o2[1]) * sc2, (rz - o2[2]) * sc2
            px = o2[0] + tf2[0] + fm2[0] * dx + fm2[1] * dy + fm2[2] * dz
            py = o2[1] + tf2[1] + fm2[3] * dx + fm2[4] * dy + fm2[5] * dz
            pz = o2[2] + tf2[2] + fm2[6] * dx + fm2[7] * dy + fm2[8] * dz
        elif w3 >= 0.999:
            dx, dy, dz = (rx - o3[0]) * sc3, (ry - o3[1]) * sc3, (rz - o3[2]) * sc3
            px = o3[0] + tf3[0] + fm3[0] * dx + fm3[1] * dy + fm3[2] * dz
            py = o3[1] + tf3[1] + fm3[3] * dx + fm3[4] * dy + fm3[5] * dz
            pz = o3[2] + tf3[2] + fm3[6] * dx + fm3[7] * dy + fm3[8] * dz
        else:
            px, py, pz = rx, ry, rz
            if w0 > 1e-4:
                s_w = 1.0 + (sc0 - 1.0) * w0
                r_x, r_y, r_z = _rodrigues((rx - o0[0]) * s_w, (ry - o0[1]) * s_w, (rz - o0[2]) * s_w,
                                           ax0[0], ax0[1], ax0[2], ax0[3] * w0)
                px += o0[0] + tf0[0] * w0 + r_x - rx
                py += o0[1] + tf0[1] * w0 + r_y - ry
                pz += o0[2] + tf0[2] * w0 + r_z - rz
            if w1 > 1e-4:
                s_w = 1.0 + (sc1 - 1.0) * w1
                r_x, r_y, r_z = _rodrigues((rx - o1[0]) * s_w, (ry - o1[1]) * s_w, (rz - o1[2]) * s_w,
                                           ax1[0], ax1[1], ax1[2], ax1[3] * w1)
                px += o1[0] + tf1[0] * w1 + r_x - rx
                py += o1[1] + tf1[1] * w1 + r_y - ry
                pz += o1[2] + tf1[2] * w1 + r_z - rz
            if w2 > 1e-4:
                s_w = 1.0 + (sc2 - 1.0) * w2
                r_x, r_y, r_z = _rodrigues((rx - o2[0]) * s_w, (ry - o2[1]) * s_w, (rz - o2[2]) * s_w,
                                           ax2[0], ax2[1], ax2[2], ax2[3] * w2)
                px += o2[0] + tf2[0] * w2 + r_x - rx
                py += o2[1] + tf2[1] * w2 + r_y - ry
                pz += o2[2] + tf2[2] * w2 + r_z - rz
            if w3 > 1e-4:
                s_w = 1.0 + (sc3 - 1.0) * w3
                r_x, r_y, r_z = _rodrigues((rx - o3[0]) * s_w, (ry - o3[1]) * s_w, (rz - o3[2]) * s_w,
                                           ax3[0], ax3[1], ax3[2], ax3[3] * w3)
                px += o3[0] + tf3[0] * w3 + r_x - rx
                py += o3[1] + tf3[1] * w3 + r_y - ry
                pz += o3[2] + tf3[2] * w3 + r_z - rz

        # 2. Continuous exact curved-spine bending evaluated at smooth vertex `spine_z`
        s = (spine_z - z0) * inv_stem_len
        if s < 0.0:
            s = 0.0
        elif s > 1.0:
            s = 1.0
        fs = s * n_steps
        ii = int(fs)
        if ii >= n_steps:
            ii = n_steps - 1
        ft = fs - ii
        a0, a1 = lut[ii], lut[ii + 1]
        bdx = a0[0] + (a1[0] - a0[0]) * ft
        bdy = a0[1] + (a1[1] - a0[1]) * ft
        bdz = a0[2] + (a1[2] - a0[2]) * ft
        ang_x = a0[3] + (a1[3] - a0[3]) * ft
        ang_y = a0[4] + (a1[4] - a0[4]) * ft

        sg = (spine_z - STEM_Z0) * inv_dz
        if sg < 0.0:
            sg = 0.0
        elif sg > 1.0:
            sg = 1.0
        scx = -0.056 * math.sin(sg * math.pi * 1.15) - 0.022 * (sg ** 1.5) + 0.036 * math.sin(sg * math.pi * 2.0) * (sg ** 0.8)
        scy = 0.016 * math.sin(sg * math.pi)

        ox = px - scx
        oy = py - scy
        oz = pz - spine_z

        # Subtle maturation thickening of pure lower-stem shaft only (leaf blades stay 100% rigid)
        if low_stem_r < 0.999999 and spine_z <= low_z:
            w_low = w0 + w1
            if w_low < 0.999:
                stem_part = 1.0 - min(1.0, w_low)
                r_low = 1.0 - (1.0 - low_stem_r) * stem_part
                ox *= r_low
                oy *= r_low

        bx = scx + bdx
        by = scy + bdy
        bz = spine_z + bdz

        # Upper internode elongation + graceful slender apical stem tapering into closed pointed bud
        # Uses `upper_w` so lower cotyledons (even high back rims) are NEVER touched by top_grow!
        is_upper = use_top_grow and (upper_w > 1e-4)
        if is_upper:
            u_seg = clamp((spine_z - low_z) * inv_top_span, 0.0, 1.0)
            tg_eff = 1.0 + (top_grow - 1.0) * upper_w
            bx = low_bx + (bx - low_bx) * tg_eff
            by = low_by + (by - low_by) * tg_eff
            tuck_w = (u_seg * u_seg * (3.0 - 2.0 * u_seg)) * upper_w
            bz = low_bz + (bz - low_bz) * tg_eff + top_z_tuck * tuck_w
            w_top = w2 + w3
            if w_top < 0.999:
                stem_part = (1.0 - min(1.0, w_top)) * upper_w
                # Smoothly bridge low_stem_r at base of upper shoot to top_stem_r at apical bud neck
                seg_r = low_stem_r + (top_stem_r - low_stem_r) * (u_seg ** 0.65)
                r_up = 1.0 - (1.0 - seg_r) * stem_part
                ox *= r_up
                oy *= r_up

        cy, sy = math.cos(ang_y), math.sin(ang_y)
        cx, sx = math.cos(ang_x), math.sin(ang_x)
        px = bx + cy * ox + sy * sx * oy + sy * cx * oz
        py = by + cx * oy - sx * oz
        pz = bz - sy * ox + cy * sx * oy + cy * cx * oz

        # While lower cotyledons are pressed closed, keep a plump rounded green stem dome at the
        # crotch (never inverted into a dark cavity!) and tuck only the upper bud softly inside it.
        if is_upper and top_bud_hide < 0.999999:
            u_seg_h = clamp((spine_z - low_z) * inv_top_span / 0.22, 0.0, 1.0)
            hw = (u_seg_h * u_seg_h * (3.0 - 2.0 * u_seg_h)) * upper_w
            hs_xy = 1.0 - (1.0 - max(0.32, top_bud_hide)) * hw
            hs_z = 1.0 - (1.0 - top_bud_hide) * hw
            cz_hide = low_bz + 0.048
            px = low_bx + (px - low_bx) * hs_xy
            py = low_by + (py - low_by) * hs_xy
            pz = cz_hide + (pz - cz_hide) * hs_z

        # 3. Soil-anchored upward extrusion (ZERO vertical squash on any visible vertex above soil!)
        px -= anchor_dx
        py -= anchor_dy
        pz += stem_push_z

        # Soft-clamp only deeply buried root tail (below rest STEM_Z0=-0.11) so nothing ever pokes
        # below LoamBlock (z_local = -0.491) while rest root vertices stay untouched near u = 1.
        if pz < -0.14:
            pz = -0.14 - 0.25 * math.tanh((-0.14 - pz) / 0.25)

        # Keep seedling completely scaled down inside the solid soil core only before emergence starts
        if underground_vis < 0.999999:
            px *= underground_vis
            py *= underground_vis
            pz = -0.18 + (pz + 0.18) * underground_vis

        j = idx * 3
        coords[j] = px
        coords[j + 1] = py
        coords[j + 2] = pz

    verts.foreach_set("co", coords)
    mesh.update()


def build_contact_shadow_card(name, half_xy, corner_r, pad, yaw_rad, base_alpha=0.28):
    """Noise-free, zero-edge-clipping soft warm rounded-box contact shadow card on z=-0.002."""
    res = 128
    span = half_xy + pad
    img = bpy.data.images.new(name + "Img", width=res, height=res, alpha=True, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    buf = [0.0] * (res * res * 4)
    bx = half_xy - corner_r
    for j in range(res):
        y = ((j + 0.5) / res * 2.0 - 1.0) * span
        for i in range(res):
            x = ((i + 0.5) / res * 2.0 - 1.0) * span
            qx = max(abs(x) - bx, 0.0)
            qy = max(abs(y) - bx, 0.0)
            sd = math.sqrt(qx * qx + qy * qy) - corner_r
            sh_sc = max(half_xy / 0.83, 0.35)
            core = math.exp(-(max(sd + 0.08 * sh_sc, 0.0) / (0.16 * sh_sc)) ** 2) * 0.58
            soft = math.exp(-(max(sd + 0.02 * sh_sc, 0.0) / (0.44 * sh_sc)) ** 2) * 0.46
            r_norm = max(abs(x), abs(y)) / span
            edge_fade = 1.0 - smoothstep(0.66, 0.98, r_norm)
            val = clamp((core + soft) * edge_fade, 0.0, 1.0)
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
    dark.inputs["Color"].default_value = hex_rgba("#221611")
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

    # Slight right-back shift matching the soft upper-left key light
    sh_off = max(half_xy / 0.83, 0.35)
    bpy.ops.mesh.primitive_plane_add(size=span * 2.0, location=(0.14 * sh_off, 0.08 * sh_off, -0.002))
    card = bpy.context.active_object
    card.name = name
    card.rotation_euler = Euler((0.0, 0.0, yaw_rad), "XYZ")
    card.visible_shadow = False
    card.visible_diffuse = False
    card.visible_glossy = False
    card.data.materials.append(mat)
    return card, op_val, base_alpha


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


def build_scene():
    clear_scene()
    scene = bpy.context.scene
    build_world(scene)

    base_yaw = math.radians(-34.0)
    shadow_card, shadow_op, shadow_base = build_contact_shadow_card(
        "ContactShadow",
        half_xy=0.83 * SOIL_SCALE_XY,
        corner_r=0.28 * SOIL_SCALE_XY,
        pad=0.72 * SOIL_SCALE_XY * 1.15,
        yaw_rad=base_yaw,
        base_alpha=0.29,
    )

    loam_mat = make_loam_material("LoamMat")
    # Warm matte milk-chocolate soil pebbles catching gentle top light on the darker smooth shoulder
    crumb_mat_big = make_crumb_material("CrumbMatBig", top_hex="#68483A", bot_hex="#2E1B14")
    crumb_mat_med = make_crumb_material("CrumbMatMed", top_hex="#765343", bot_hex="#341F17")
    plant_mat = make_plant_material("PlantMat")

    rig = bpy.data.objects.new("SproutRig", None)
    bpy.context.collection.objects.link(rig)
    rig.rotation_euler = Euler((0.0, 0.0, base_yaw), "XYZ")

    loam = build_loam_block(loam_mat)
    loam.parent = rig

    # Iconic front-right trio of RAISED smooth soil pebbles resting proudly ON top of the soil
    # (scaled to read clearly on the smaller loam base, nudged slightly outward from the wider stem).
    bpy.context.view_layer.update()
    cs = SOIL_SCALE_XY
    cr = 0.78  # distinct plump pebbles balanced on the grounded soil block
    crumb_specs = [
        # (name, rest_xy, start_xy, radius, scale_xyz, hop_h, t0, t1, spin_deg, seed, mat)
        ("CrumbBig",  (0.41 * cs + 0.02, -0.15 * cs - 0.015), (0.31 * cs + 0.01, -0.10 * cs - 0.01), 0.108 * cr, (1.16, 0.94, 0.72), 0.075, 0.14, 0.52, (26, -32, 38), 401, crumb_mat_big),
        ("CrumbMed",  (0.19 * cs + 0.02, -0.31 * cs - 0.020), (0.12 * cs + 0.01, -0.18 * cs - 0.015), 0.078 * cr, (1.12, 0.92, 0.72), 0.095, 0.11, 0.46, (-38, 30, -45), 402, crumb_mat_med),
        ("CrumbTiny", (0.43 * cs + 0.02, -0.35 * cs - 0.020), (0.38 * cs + 0.015, -0.29 * cs - 0.015), 0.049 * cr, (1.08, 0.96, 0.76), 0.055, 0.19, 0.54, (22, 18, -32), 403, crumb_mat_med),
    ]
    crumbs = []
    for name, (rx, ry), (sx, sy), rad, sc, hop, t0, t1, spin, seed, cmat in crumb_specs:
        c = build_crumb(name, rad, sc, seed, cmat)
        c.parent = rig
        # Seat crumb bottom cushion gently onto surface so the full rounded dome sits ABOVE soil!
        rz, _ = sample_loam_top(loam, rx, ry)
        sz, _ = sample_loam_top(loam, sx, sy)
        seat_off = rad * sc[2] * 0.34
        rest_rot = (math.radians(seed % 11 - 5), math.radians((seed * 7) % 11 - 5), math.radians((seed * 41) % 360))
        crumbs.append({
            "obj": c,
            "rest": Vector((rx, ry, rz + seat_off)),
            "start": Vector((sx, sy, sz + seat_off * 0.85)),
            "hop": hop,
            "t0": t0,
            "t1": t1,
            "spin": tuple(math.radians(a) for a in spin),
            "rest_rot": rest_rot,
        })

    # Place the single seamless organic sprout emerging right out of the top center hollow
    center_z, _ = sample_loam_top(loam, 0.0, 0.0)
    sprout_anchor = bpy.data.objects.new("SproutAnchor", None)
    bpy.context.collection.objects.link(sprout_anchor)
    sprout_anchor.parent = rig
    sprout_anchor.location = Vector((-0.012, 0.012, center_z - 0.015))
    # Counter-rotate yaw so leaves open toward camera cleanly just like sprout-look-1.jpg
    sprout_anchor.rotation_euler = Euler((0.0, 0.0, -base_yaw), "XYZ")

    plant_obj, plant_rig = build_seamless_sprout(plant_mat)
    plant_obj.parent = sprout_anchor

    # Camera: elevated soft telephoto 3/4 (~32 deg elevation, matching previous round)
    # Framed so the taller plant + smaller soil base fill the 180 px frame generously
    # with clean margin left/right/top for the 2x wider sway and upward light-reach beat.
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

    # Warm, soft, sculptural Airbnb studio lighting matching sprout-look-1.jpg:
    # 1. Raking warm key (upper-left-front) carves soft sculpted shadows across lumpy top-left soil
    add_area_light(
        "KeyLight",
        location=(-4.2, -2.3, 4.15),
        target=(0.0, 0.0, 0.95),
        energy=620.0,
        color_hex="#FFF5E4",
        size_x=2.7,
        shape="DISK",
    )
    # 2. Gentle front-right fill keeps milk-chocolate sides rich & soft dusty front-top shoulder sheen
    add_area_light(
        "FillLight",
        location=(3.9, -3.5, 2.9),
        target=(0.08, 0.0, 0.68),
        energy=115.0,
        color_hex="#F0ECE8",
        size_x=4.6,
        shape="DISK",
    )
    # 3. Soft warm overhead-back backlight illuminates translucent leaf rims & separates dark-mode edges
    add_area_light(
        "RimBack",
        location=(1.8, 4.0, 3.5),
        target=(0.0, 0.0, 0.92),
        energy=275.0,
        color_hex="#FFF2DC",
        size_x=3.5,
        shape="DISK",
    )
    # 4. Subtle left-low edge kicker so left soil face reads clearly against dark mode banners
    add_area_light(
        "RimLeft",
        location=(-4.2, 1.5, 1.4),
        target=(0.0, 0.0, 0.52),
        energy=135.0,
        color_hex="#FFE8CC",
        size_x=2.8,
        shape="DISK",
    )
    # 5. Animated glossy-only leaf sheen sweep (visible_diffuse=False -> soil stays untouched!)
    sheen_light = add_area_light(
        "SheenLight",
        location=(-3.2, -3.2, 4.4),
        target=(0.0, 0.0, 1.50),
        energy=0.0,
        color_hex="#FFFFEC",
        size_x=1.85,
        shape="DISK",
    )
    sheen_light.visible_diffuse = False
    sheen_light.visible_shadow = False

    return {
        "scene": scene,
        "cam": cam,
        "cam_target_loop": cam_target.copy(),
        "cam_offset_loop": cam_offset.copy(),
        "rig": rig,
        "base_yaw": base_yaw,
        "crumbs": crumbs,
        "plant_rig": plant_rig,
        "sheen_light": sheen_light,
        "shadow_card": shadow_card,
        "shadow_op": shadow_op,
        "shadow_base": shadow_base,
    }


def apply_loop_pose(handles, t):
    """Seamless 6.0 s periodic loop pose for t in [0, 1).
    The taller S-curved stem sways smoothly with a trailing upper-stem wave;
    lower cotyledons sway moderately and upper true leaves follow with extra lag
    so the 4-leaf plant moves like one living thing. One smooth C2 stretch beat
    per loop (peaking around t = 0.53) opens and lifts the leaves toward the light
    (zero bounce, zero overall scale change); glossy-only sheen sweeps the leaves."""
    t_mod = t % 1.0
    theta = 2.0 * math.pi * t_mod
    one_minus_cos = 0.5 * (1.0 - math.cos(theta))  # 0 at t=0, 1 at t=0.5, 0 at t=1

    # Hold exact fixed loop framing across the entire 6.0 s loop
    set_camera_for_zoom(handles, 1.0)

    # Keep the grounded soil base calm so the plant's stem and tiered leaves lead
    rig = handles["rig"]
    rig.location = Vector((0.0, 0.0, 0.020 * one_minus_cos))
    rig.scale = Vector((1.0, 1.0, 1.0))
    rig.rotation_euler = Euler((
        math.radians(0.40 * math.sin(theta)),
        math.radians(0.55 * math.sin(theta)),
        handles["base_yaw"] + math.radians(0.70 * math.sin(theta)),
    ), "XYZ")

    sc = 1.0 - 0.022 * one_minus_cos
    handles["shadow_card"].scale = Vector((sc, sc, 1.0))
    handles["shadow_op"].outputs[0].default_value = handles["shadow_base"] * (1.0 - 0.08 * one_minus_cos)

    for c in handles["crumbs"]:
        c["obj"].location = c["rest"].copy()
        c["obj"].rotation_euler = Euler(c["rest_rot"], "XYZ")

    # Single smooth C2 light-reach beat per loop (upper crown swells a tiny beat behind lower pair).
    if 0.27 < t_mod < 0.77:
        st_low = (0.5 * (1.0 - math.cos(2.0 * math.pi * (t_mod - 0.27) / 0.50))) ** 1.35
    else:
        st_low = 0.0
    if 0.30 < t_mod < 0.80:
        st_top = (0.5 * (1.0 - math.cos(2.0 * math.pi * (t_mod - 0.30) / 0.50))) ** 1.35
    else:
        st_top = 0.0

    # Continuous full-spine sway with symmetric zero-mean phase-lagged upper-stem whip!
    sway = math.sin(theta)
    sway2 = math.sin(2.0 * theta)
    lag_stem_top = sway - 0.36 * sway2  # exact 0 at t=0, trails base peak by ~0.35 s

    bend_y_base = math.radians(13.5 * sway + 1.4 * st_low)
    bend_y_upper = math.radians(10.5 * lag_stem_top + 1.0 * st_top)
    bend_x_base = math.radians(3.0 * sway2)
    bend_x_upper = math.radians(2.6 * (sway2 - 0.25 * math.sin(3.0 * theta)))
    stem_lift = 0.068 * (0.45 * st_low + 0.55 * st_top)

    # Tiered symmetric zero-mean leaf lag: upper true leaves follow slightly behind lower cotyledons
    lag_ll = sway - 0.22 * sway2
    lag_lr = sway - 0.30 * sway2
    lag_tl = sway - 0.46 * sway2
    lag_tr = sway - 0.56 * sway2

    leaf_deltas = (
        # low_l (rounded cotyledon: gentle sway + open wider & lift on stretch)
        (
            math.radians(3.4 * lag_ll + 7.5 * st_low),
            math.radians(6.8 * lag_ll - 10.5 * st_low),
            math.radians(2.6 * sway + 10.0 * st_low),
        ),
        # low_r (rounded cotyledon)
        (
            math.radians(-3.2 * lag_lr - 7.0 * st_low),
            math.radians(-6.4 * lag_lr - 11.0 * st_low),
            math.radians(-2.4 * sway - 10.0 * st_low),
        ),
        # top_l (true leaf — wider trailing lag & expressive upward reach toward light)
        (
            math.radians(5.0 * lag_tl + 9.5 * st_top),
            math.radians(10.2 * lag_tl - 14.5 * st_top),
            math.radians(3.8 * lag_stem_top + 13.0 * st_top),
        ),
        # top_r (true leaf)
        (
            math.radians(-4.6 * lag_tr - 9.0 * st_top),
            math.radians(-9.6 * lag_tr - 15.0 * st_top),
            math.radians(-3.6 * lag_stem_top - 13.0 * st_top),
        ),
    )
    deform_sprout(
        handles["plant_rig"],
        bend_x_base=bend_x_base,
        bend_y_base=bend_y_base,
        bend_x_upper=bend_x_upper,
        bend_y_upper=bend_y_upper,
        leaf_deltas=leaf_deltas,
        leaf_scales=(1.0, 1.0, 1.0, 1.0),
        grow_z=1.0,
        grow_xy=1.0,
        z_shift=0.0,
        stem_lift=stem_lift,
        top_grow=1.0,
    )

    # Broad soft glossy highlight drifting across the soft vinyl leaves only (0 at seam)
    sheen = handles["sheen_light"]
    sweep_x = -3.8 + 7.6 * t_mod
    sweep_y = -3.6 + 0.5 * math.cos(theta)
    sweep_z = 4.6 + 0.6 * math.sin(theta)
    sheen.location = Vector((sweep_x, sweep_y, sweep_z))
    sheen.rotation_euler = (Vector((0.0, 0.0, 1.42)) - sheen.location).to_track_quat("-Z", "Y").to_euler()
    sheen.data.energy = 600.0 * (math.sin(math.pi * t_mod) ** 1.8)


def apply_arrival_pose(handles, u):
    """One-shot 4.0 s arrival for u in [0, 1]: starts on a close-up of the dusty
    soil block & crumbs (no plant yet), then smoothly dollies straight back
    (C2 quintic ease, no orbit, no shake) as the stem slowly rises out of the
    soil, the lower cotyledons open first, and the top true leaves unfold a beat
    later — landing on the EXACT apply_loop_pose(handles, 0.0) framing & pose at u=1."""
    u = clamp(u, 0.0, 1.0)
    if u >= 1.0:
        apply_loop_pose(handles, 0.0)
        return

    # Pure parallel telephoto dolly-out synced smoothly ahead of the growing plant tip
    set_camera_for_zoom(handles, arrival_zoom_progress(u))

    rig = handles["rig"]
    squash = math.exp(-((u - 0.14) / 0.09) ** 2) * 0.036
    pop = math.exp(-((u - 0.30) / 0.14) ** 2) * 0.020
    sz = 1.0 - squash + pop
    sxy = 1.0 / math.sqrt(sz)
    settle_fade = 1.0 - smoothstep(0.64, 0.94, u)
    sz = 1.0 + (sz - 1.0) * settle_fade
    sxy = 1.0 + (sxy - 1.0) * settle_fade
    lift = math.exp(-((u - 0.30) / 0.13) ** 2) * 0.020 * settle_fade
    rig.location = Vector((0.0, 0.0, lift))
    rig.scale = Vector((sxy, sxy, sz))
    rig.rotation_euler = Euler((0.0, 0.0, handles["base_yaw"]), "XYZ")

    lift_frac = lift / 0.020 if lift > 0 else 0.0
    sh_s = sxy * (1.0 - 0.028 * lift_frac)
    handles["shadow_card"].scale = Vector((sh_s, sh_s, 1.0))
    handles["shadow_op"].outputs[0].default_value = handles["shadow_base"] * (1.0 - 0.08 * lift_frac)

    # Front-right sculpted crumbs hop and roll softly outward as the stem breaks through
    u_crumb = clamp((u - 0.03) / 0.90)
    for c in handles["crumbs"]:
        p = clamp((u_crumb - c["t0"]) / (c["t1"] - c["t0"]))
        pe = smoothstep(0.0, 1.0, p)
        pos = c["start"].lerp(c["rest"], pe)
        if p < 0.78:
            bp = p / 0.78
            pos.z += 4.0 * bp * (1.0 - bp) * c["hop"]
        else:
            bp = (p - 0.78) / 0.22
            pos.z += 4.0 * bp * (1.0 - bp) * c["hop"] * 0.18
        c["obj"].location = pos
        inv = 1.0 - pe
        c["obj"].rotation_euler = Euler((
            c["rest_rot"][0] - c["spin"][0] * inv,
            c["rest_rot"][1] - c["spin"][1] * inv,
            c["rest_rot"][2] - c["spin"][2] * inv,
        ), "XYZ")

    # Stage 1: Rigid-leaf botanical emergence (NO vertical grow_z squash on leaves).
    # Seedling starts tucked safely inside the loam dimple (u <= 0.14), pushes straight up
    # on a gently bowed young stem carrying the closed, prayer-folded lower cotyledon pair
    # (40% uniform scale, palms pressed together pointing up), straightens once clear of
    # the soil, then opens the lower pair outward & down with gentle overshoot and settle.
    underground_vis = smoothstep(0.05, 0.14, u)
    # Stem pushes clearly above the soil by frame 26-28 while lower cotyledons are STILL folded closed;
    # starts deeply tucked (-0.82) so green == 0 strictly through frame ~14 (0.70 s close-up soil hold).
    stem_push_p = smootherstep(0.11, 0.49, u)
    stem_push_z = -0.82 * (1.0 - stem_push_p)
    exit_anchor_w = 1.0 - smoothstep(0.42, 0.68, u)
    low_stem_r = 0.80 + 0.20 * smootherstep(0.18, 0.60, u)

    # Graceful emergence bow as the young stem pushes out of the soil, then smooth straightening
    # (at lower node s=0.46, 0.46**1.25 = 0.38 -> -48 deg base gives ~-18 deg tip bow)
    bow_env = smoothstep(0.11, 0.25, u) * (1.0 - smootherstep(0.30, 0.56, u))
    settle_sway = (1.0 - smoothstep(0.68, 1.0, u)) * smoothstep(0.42, 0.60, u)
    bend_y_base = math.radians(-48.0 * bow_env + 3.0 * math.sin((u - 0.42) * math.pi * 2.4) * settle_sway)
    bend_x_base = math.radians(15.0 * bow_env + 0.9 * math.sin((u - 0.42) * math.pi * 2.0) * settle_sway)
    # Gentle trailing flex on the extending upper shoot, damped cleanly to 0 at u=1
    up_env = smoothstep(0.45, 0.64, u) * (1.0 - smoothstep(0.78, 1.0, u))
    bend_y_upper = math.radians(-10.0 * bow_env + 3.6 * math.sin((u - 0.48) * math.pi * 2.0) * up_env)
    bend_x_upper = math.radians(3.0 * bow_env + 1.1 * math.sin((u - 0.48) * math.pi * 1.8) * up_env)

    # Lower cotyledons: rise folded tightly closed pointing UP like praying hands (40% scale)
    # until a clear bowed stem lifts them above the soil (u = 0.36 / frame 28), then open outward
    # & down continuously with gentle overshoot + settle while scaling uniformly 40% -> 100%.
    open_ll = ease_open_settle((u - 0.36) / 0.32, overshoot=0.072)
    open_lr = ease_open_settle((u - 0.385) / 0.32, overshoot=0.072)
    sc_ll = 0.40 + 0.60 * smootherstep(0.35, 0.65, u)
    sc_lr = 0.40 + 0.60 * smootherstep(0.375, 0.675, u)

    # Upper shoot & true-leaf pair: tucked neatly inside the closed lower hands on a smooth dome,
    # then extends continuously as a slender young stem topped by a crisp closed two-leaf pointed
    # green bud (44% scale), opening a full beat later (u = 0.62 / frame 49) with gentle overshoot.
    top_bud_hide = 0.14 + 0.86 * smootherstep(0.35, 0.51, u)
    top_z_tuck = -0.04 * (1.0 - smootherstep(0.40, 0.56, u))
    top_grow = smootherstep(0.42, 0.72, u)
    top_stem_r = 0.44 + 0.56 * smootherstep(0.58, 0.88, u)

    open_tl = ease_open_settle((u - 0.59) / 0.36, overshoot=0.068)
    open_tr = ease_open_settle((u - 0.62) / 0.35, overshoot=0.068)
    sc_tl = 0.44 + 0.56 * smootherstep(0.57, 0.89, u)
    sc_tr = 0.44 + 0.56 * smootherstep(0.60, 0.92, u)

    # Exact shortest-arc axis-angle from rest rotation to closed upright prayer-bud rotation
    # plus zero-overlap symmetric pivot seating offsets when folded closed (smoothly -> 0 as open -> 1).
    pr = handles["plant_rig"]
    leaves = pr["leaves"]
    low_c = pr["low_pt"]
    top_c = pr["top_pt"]

    pair_cfg = (
        # (leaf_idx, side, pair_yaw_deg, spread_deg, closed_half_sep, z_seat, center_pt, open_val)
        (0, -1.0,   8.0, 6.0, 0.074,  0.000, low_c, open_ll),
        (1,  1.0,   8.0, 6.0, 0.074,  0.000, low_c, open_lr),
        (2, -1.0, -18.0, 7.0, 0.078,  0.000, top_c, open_tl),
        (3,  1.0, -18.0, 7.0, 0.078,  0.000, top_c, open_tr),
    )
    leaf_axes = []
    leaf_offsets = []
    for k, side, yaw_deg, spread_deg, half_sep, z_seat, cpt, op in pair_cfg:
        lr = leaves[k]
        r_closed = prayer_bud_rot(side, yaw_deg, spread_deg)
        q = (r_closed @ lr["rot_inv"]).to_quaternion()
        if q.w < 0.0:
            q.negate()
        axis, full_ang = q.to_axis_angle()
        if axis.length < 1e-8:
            axis = Vector((0.0, 1.0, 0.0))
            full_ang = 0.0
        else:
            axis.normalize()
        ang = full_ang * (1.0 - op)  # op > 1.0 gives gentle natural overshoot past rest
        leaf_axes.append((axis.x, axis.y, axis.z, ang))

        y_rad = math.radians(yaw_deg)
        closed_orig = Vector((
            cpt.x + side * half_sep * math.cos(y_rad),
            cpt.y + side * half_sep * math.sin(y_rad),
            cpt.z + z_seat,
        ))
        off_w = clamp(1.0 - op, 0.0, 1.0)
        off_v = (closed_orig - lr["origin"]) * off_w
        leaf_offsets.append((off_v.x, off_v.y, off_v.z))

    leaf_scales = (sc_ll, sc_lr, sc_tl, sc_tr)
    arrival_rig = {
        "leaf_axes": tuple(leaf_axes),
        "leaf_offsets": tuple(leaf_offsets),
        "stem_push_z": stem_push_z,
        "low_stem_r": low_stem_r,
        "top_stem_r": top_stem_r,
        "top_z_tuck": top_z_tuck,
        "top_bud_hide": top_bud_hide,
        "underground_vis": underground_vis,
        "exit_anchor_w": exit_anchor_w,
    }

    deform_sprout(
        pr,
        bend_x_base=bend_x_base,
        bend_y_base=bend_y_base,
        bend_x_upper=bend_x_upper,
        bend_y_upper=bend_y_upper,
        leaf_deltas=((0.0, 0.0, 0.0),) * 4,
        leaf_scales=leaf_scales,
        top_grow=top_grow,
        arrival_rig=arrival_rig,
    )

    # Gentle sunrise leaf glint as the top true leaves finish opening, tapering to 0 before u=1
    sheen = handles["sheen_light"]
    sheen.location = Vector((-2.2 + 3.0 * u, -3.4, 4.6))
    sheen.rotation_euler = (Vector((0.0, 0.0, 1.42)) - sheen.location).to_track_quat("-Z", "Y").to_euler()
    sheen.data.energy = 240.0 * math.exp(-((u - 0.80) / 0.13) ** 2) * (1.0 - smoothstep(0.89, 0.99, u))


def snapshot_state(handles):
    mesh = handles["plant_rig"]["obj"].data
    co = [0.0] * (len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    return {
        "cam_loc": tuple(handles["cam"].location),
        "cam_rot": tuple(handles["cam"].rotation_euler),
        "cam_lens": float(handles["cam"].data.lens),
        "rig_loc": tuple(handles["rig"].location),
        "rig_scale": tuple(handles["rig"].scale),
        "rig_rot": tuple(handles["rig"].rotation_euler),
        "shadow_scale": tuple(handles["shadow_card"].scale),
        "shadow_op": float(handles["shadow_op"].outputs[0].default_value),
        "sheen_energy": float(handles["sheen_light"].data.energy),
        "crumbs": [(tuple(c["obj"].location), tuple(c["obj"].rotation_euler)) for c in handles["crumbs"]],
        "verts": co,
    }


def verify_seam_and_periodicity(handles):
    """Assert exact loop periodicity (t=0 == t=1) and exact arrival end seam (u=1 == loop t=0, including camera)."""
    apply_loop_pose(handles, 0.0)
    s_l0 = snapshot_state(handles)
    apply_loop_pose(handles, 1.0)
    s_l1 = snapshot_state(handles)
    apply_arrival_pose(handles, 1.0)
    s_a1 = snapshot_state(handles)

    for label, other in (("loop(1.0) vs loop(0.0)", s_l1), ("arrival(1.0) vs loop(0.0)", s_a1)):
        max_v = max(abs(a - b) for a, b in zip(s_l0["verts"], other["verts"]))
        assert max_v < 1e-10, f"{label}: max vertex delta {max_v}"
        for k in ("cam_loc", "cam_rot", "rig_loc", "rig_scale", "rig_rot", "shadow_scale"):
            d = max(abs(a - b) for a, b in zip(s_l0[k], other[k]))
            assert d < 1e-10, f"{label}: {k} delta {d}"
        assert abs(s_l0["cam_lens"] - other["cam_lens"]) < 1e-10, f"{label}: cam_lens delta"
        assert abs(s_l0["shadow_op"] - other["shadow_op"]) < 1e-10, f"{label}: shadow_op delta"
        assert abs(s_l0["sheen_energy"] - other["sheen_energy"]) < 1e-10, f"{label}: sheen_energy delta"
        for (p0, r0), (p1, r1) in zip(s_l0["crumbs"], other["crumbs"]):
            assert max(abs(a - b) for a, b in zip(p0, p1)) < 1e-10, f"{label}: crumb loc delta"
            assert max(abs(a - b) for a, b in zip(r0, r1)) < 1e-10, f"{label}: crumb rot delta"
    apply_arrival_pose(handles, (ARRIVAL_FRAMES - 2) / float(ARRIVAL_FRAMES - 1))
    s_prev = snapshot_state(handles)
    step_end = max(abs(a - b) for a, b in zip(s_l0["verts"], s_prev["verts"]))
    cam_end = max(abs(a - b) for a, b in zip(s_l0["cam_loc"], s_prev["cam_loc"]))
    assert step_end < 0.015, f"arrival end vertex step too abrupt: {step_end}"
    assert cam_end < 0.015, f"arrival end camera step too abrupt: {cam_end}"
    print(f"[verify] OK: loop periodic, arrival(1.0)==loop(0.0) exact (incl. camera), final v_step={step_end:.5f}, cam_step={cam_end:.5f}", flush=True)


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
        apply_loop_pose(handles, 0.0)
        render_frame(scene, os.path.join(args.out, "sprout-beauty-rest.png"))
        apply_loop_pose(handles, 0.54)
        render_frame(scene, os.path.join(args.out, "sprout-beauty-sheen.png"))
        apply_arrival_pose(handles, 0.42)
        render_frame(scene, os.path.join(args.out, "sprout-beauty-arrival-mid.png"))
        apply_arrival_pose(handles, 0.62)
        render_frame(scene, os.path.join(args.out, "sprout-beauty-arrival-pop.png"))
        return

    configure_render(scene, args.size, args.samples)

    if args.mode in ("still", "all"):
        apply_loop_pose(handles, 0.0)
        render_frame(scene, os.path.join(args.out, "sprout-still.png"))

    if args.mode in ("arrival", "all"):
        arr_dir = os.path.join(args.out, "sprout-arrival")
        os.makedirs(arr_dir, exist_ok=True)
        for i in range(ARRIVAL_FRAMES):
            # Map i in [0 .. ARRIVAL_FRAMES-1] -> u in [0.0 .. 1.0] so the final
            # held frame ends EXACTLY on loop frame 0 (including exact sample count!).
            u = i / float(ARRIVAL_FRAMES - 1)
            zp = arrival_zoom_progress(u)
            extra = int(round(ARRIVAL_CLOSE_EXTRA_SAMPLES * (1.0 - smoothstep(0.0, 0.85, zp))))
            scene.cycles.samples = args.samples if i == ARRIVAL_FRAMES - 1 else args.samples + extra
            apply_arrival_pose(handles, u)
            render_frame(scene, os.path.join(arr_dir, f"frame_{i:03d}.png"))
        scene.cycles.samples = args.samples

    if args.mode in ("loop", "all"):
        loop_dir = os.path.join(args.out, "sprout-loop")
        os.makedirs(loop_dir, exist_ok=True)
        for i in range(LOOP_FRAMES):
            t = i / float(LOOP_FRAMES)
            apply_loop_pose(handles, t)
            render_frame(scene, os.path.join(loop_dir, f"frame_{i:03d}.png"))


if __name__ == "__main__":
    main()
