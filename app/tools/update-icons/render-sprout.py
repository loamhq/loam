#!/usr/bin/env python3
"""Headless Blender 4.x script to model, shade, and render Loam's default
3D update icon: a single seamless organic plump green two-leaf sprout
(soft soft vinyl finish with curved bending stem and thick cupped leaves)
emerging from a lumpy, hand-shaped milk-chocolate block of loam soil with
dusty lighter-brown dry top patches and raised sculpted soil crumbs.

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


ARRIVAL_FRAMES = 30  # 1.5 s at 20 fps
LOOP_FRAMES = 80     # 4.0 s at 20 fps
FPS = 20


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
    parser.add_argument("--samples", type=int, default=64)
    parser.add_argument("--beauty-samples", type=int, default=112)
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


def ease_out_cubic(t):
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_out_back(t, s=1.35):
    t = clamp(t)
    p = t - 1.0
    return 1.0 + p * p * ((s + 1.0) * p + s)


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
    scene.cycles.adaptive_threshold = 0.015
    scene.cycles.use_animated_seed = False
    scene.cycles.seed = 42
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 3
    scene.cycles.transmission_bounces = 2
    scene.cycles.transparent_max_bounces = 8
    scene.cycles.sample_clamp_direct = 8.0
    scene.cycles.sample_clamp_indirect = 3.5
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

    # Gentle local ambient occlusion (kept warm milk-chocolate, never crushed black)
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 3
    ao.inputs["Distance"].default_value = 0.30
    ao_map = nt.nodes.new("ShaderNodeMapRange")
    ao_map.inputs["From Min"].default_value = 0.12
    ao_map.inputs["From Max"].default_value = 1.0
    ao_map.inputs["To Min"].default_value = 0.25
    ao_map.inputs["To Max"].default_value = 1.0
    ao_map.clamp = True
    nt.links.new(ao.outputs["AO"], ao_map.inputs["Value"])

    # Macro dusty patch noise across top
    n_dust = nt.nodes.new("ShaderNodeTexNoise")
    n_dust.inputs["Scale"].default_value = 2.6
    n_dust.inputs["Detail"].default_value = 5.0
    n_dust.inputs["Roughness"].default_value = 0.60
    nt.links.new(tex_coord.outputs["Object"], n_dust.inputs["Vector"])

    # Medium clod micro-relief (stronger crumbly texture on left/back top, gentle on smooth sides)
    n_clod = nt.nodes.new("ShaderNodeTexNoise")
    n_clod.inputs["Scale"].default_value = 11.5
    n_clod.inputs["Detail"].default_value = 9.0
    n_clod.inputs["Roughness"].default_value = 0.66
    nt.links.new(tex_coord.outputs["Object"], n_clod.inputs["Vector"])

    # Fine mineral/earth grain (subtle dry earthen loam pores)
    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.feature = "SMOOTH_F1"
    vor.inputs["Scale"].default_value = 28.0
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
    bump.inputs["Distance"].default_value = 0.032
    nt.links.new(b_str.outputs["Result"], bump.inputs["Strength"])
    nt.links.new(bump_h.outputs["Value"], bump.inputs["Height"])

    bsdf.inputs["Specular IOR Level"].default_value = 0.18
    bsdf.inputs["Sheen Weight"].default_value = 0.0
    bsdf.inputs["Subsurface Weight"].default_value = 0.025
    bsdf.inputs["Subsurface Scale"].default_value = 0.015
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

    # Lush, warm, soft botanical green calibrated directly against sprout-look-1.jpg
    leaf_ramp = nt.nodes.new("ShaderNodeValToRGB")
    e0 = leaf_ramp.color_ramp.elements[0]
    e0.position = 0.0
    e0.color = hex_rgba("#357D24")   # soft fresh botanical green at stalk/fork
    e1 = leaf_ramp.color_ramp.elements.new(0.32)
    e1.color = hex_rgba("#4CA930")   # friendly lush apple-lime body
    e2 = leaf_ramp.color_ramp.elements.new(0.75)
    e2.color = hex_rgba("#78CC42")   # warm sunlit yellow-green upper blade
    e3 = leaf_ramp.color_ramp.elements[1]
    e3.position = 1.0
    e3.color = hex_rgba("#AEE05D")   # warm sunny yellow-green rounded tip
    nt.links.new(sep.outputs["Red"], leaf_ramp.inputs["Fac"])

    # Soft luminous chartreuse-cream central midrib glow (lush green surrounds it, never washes white!)
    mix_vein = nt.nodes.new("ShaderNodeMix")
    mix_vein.data_type = "RGBA"
    mix_vein.inputs["B"].default_value = hex_rgba("#DFF28C")
    vein_scale = nt.nodes.new("ShaderNodeMath")
    vein_scale.operation = "MULTIPLY"
    vein_scale.inputs[1].default_value = 0.62
    nt.links.new(sep.outputs["Green"], vein_scale.inputs[0])
    nt.links.new(vein_scale.outputs["Value"], mix_vein.inputs["Factor"])
    nt.links.new(leaf_ramp.outputs["Color"], mix_vein.inputs["A"])

    # Stem color: exact same soft green family as leaves, slightly lighter at the soil base
    stem_ramp = nt.nodes.new("ShaderNodeValToRGB")
    stem_ramp.color_ramp.elements[0].position = 0.0
    stem_ramp.color_ramp.elements[0].color = hex_rgba("#64AA40")  # softly lighter yellow-green near soil base
    stem_ramp.color_ramp.elements[1].position = 1.0
    stem_ramp.color_ramp.elements[1].color = hex_rgba("#3D8727")  # seamless fork match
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
    mix_under.inputs["A"].default_value = hex_rgba("#2D6F1D")
    under_fac = nt.nodes.new("ShaderNodeMapRange")
    under_fac.inputs["From Min"].default_value = 0.0
    under_fac.inputs["From Max"].default_value = 1.0
    under_fac.inputs["To Min"].default_value = 0.60
    under_fac.inputs["To Max"].default_value = 1.0
    nt.links.new(up_w.outputs["Result"], under_fac.inputs["Value"])
    nt.links.new(under_fac.outputs["Result"], mix_under.inputs["Factor"])
    nt.links.new(mix_stem_leaf.outputs["Result"], mix_under.inputs["B"])

    # Soft-touch Airbnb satin finish: 0.34 on upper leaf blades, slightly softer 0.46 on stem/fork saddle
    r_plant = nt.nodes.new("ShaderNodeMapRange")
    r_plant.inputs["From Min"].default_value = 0.0
    r_plant.inputs["From Max"].default_value = 1.0
    r_plant.inputs["To Min"].default_value = 0.34
    r_plant.inputs["To Max"].default_value = 0.48
    r_plant.clamp = True
    nt.links.new(sep.outputs["Blue"], r_plant.inputs["Value"])

    bsdf.inputs["Specular IOR Level"].default_value = 0.34
    bsdf.inputs["Specular Tint"].default_value = hex_rgba("#EEF8C0")
    bsdf.inputs["Coat Weight"].default_value = 0.0
    bsdf.inputs["Subsurface Weight"].default_value = 0.32
    bsdf.inputs["Subsurface Scale"].default_value = 0.062
    bsdf.inputs["Subsurface Radius"].default_value = (0.58, 1.0, 0.18)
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

        v.co = Vector((rx, ry, rz))

        # Selective dry-dust ridge mask: strongest on rough sunlit left & back mounds, low on smooth front-right!
        dry_ridge = clamp(
            0.34 + terrain * 4.8 + 0.38 * (n_clod_up - 0.16) + 0.24 * left_rough - 0.62 * crumb_zone,
            0.0, 1.0,
        )
        stem_shadow = 0.72 * math.exp(-(r_center / 0.125) ** 2) * top_w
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
    """Smooth gently curved organic stem spine in camera-aligned space.
    s in [0, 1]: snug cozy stem proportion matching sprout-look-1.jpg."""
    x = -0.048 * (s ** 1.65) + 0.018 * math.sin(s * math.pi)
    y = 0.010 * math.sin(s * math.pi)
    z = -0.10 + 0.39 * s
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


def add_chubby_leaf_to_bm(bm, origin, rot_eul, length, max_width, thickness, arch, cup):
    """Append a thick, chubby, soft-edged soft vinyl cotyledon leaf (plus seamless
    flared petiole neck) directly into `bm`, ready to be voxel-welded into one
    continuous organic sprout mesh."""
    rot_m = Euler(rot_eul, "XYZ").to_matrix()
    nu = 34
    nv = 24
    rings = []
    for i in range(1, nu):
        u = i / nu
        # Plump rounded oval-almond cotyledon matching sprout-look-1.jpg (soft rounded nose, no sharp corner)
        stalk_w = 0.068 * (1.0 - smoothstep(0.0, 0.24, u))
        blade = (math.sin(u * math.pi) ** 0.86) * (0.94 + 0.30 * math.sin(u * math.pi * 0.90))
        half_w = max_width * 0.5 * blade * (0.24 + 0.76 * smoothstep(0.03, 0.24, u)) + stalk_w
        half_w = max(half_w, 0.020)

        # CHUBBY soft vinyl thickness tapering softly into pillowy rounded rims
        stalk_t = 0.068 * (1.0 - smoothstep(0.0, 0.24, u))
        blade_t = thickness * (0.68 + 0.42 * math.sin(u * math.pi)) * (1.0 - 0.34 * smoothstep(0.70, 1.0, u))
        half_t = max(blade_t, stalk_t)

        cx = u * length
        # Gentle graceful arch rising slightly from fork then curving gently outward
        cz = arch * math.sin(u * math.pi * 0.88) - 0.055 * (u ** 2.2) * length

        blade_mask = smoothstep(0.10, 0.30, u) * (1.0 - smoothstep(0.84, 1.0, u))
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
                z_pill -= 0.032 * math.exp(-((abs_cp) / 0.26) ** 2) * sp * blade_mask
            else:
                z_pill -= 0.026 * math.exp(-((abs_cp) / 0.30) ** 2) * (-sp) * blade_mask

            local_p = Vector((cx, y, cz + z_pill + z_cup))
            row.append(bm.verts.new(origin + rot_m @ local_p))
        rings.append(row)

    base_v = bm.verts.new(origin + rot_m @ Vector((-0.04, 0.0, -0.01)))
    tip_z = arch * math.sin(math.pi * 0.88) - 0.055 * length
    tip_v = bm.verts.new(origin + rot_m @ Vector((length * 1.005, 0.0, tip_z)))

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
    """Sculpt the curved plump stem, organic Y-fork saddle, left thick leaf,
    and right slightly smaller turned thick leaf, then voxel-weld and smooth
    them into ONE SINGLE continuous seamless soft vinyl mesh!

    Returns `(obj, rig_data)` where `rig_data` carries precomputed rest vertex
    positions and smooth analytic spine/leaf deformation weights so the stem
    bends smoothly along its curve during both arrival and loop."""
    fork_pt = stem_centerline(1.0)

    # Leaf specifications in camera-aligned sprout space (+X right, +Y back, +Z up)
    # Matching sprout-look-1.jpg closely:
    #   - Left leaf: lush, plump, broad teardrop arching up-left, slightly forward
    #   - Right leaf: slightly smaller & lower, turned more outward/toward viewer for broad creamy highlight
    left_spec = {
        "origin": fork_pt + Vector((-0.020, 0.006, 0.002)),
        "eul": (math.radians(-30.0), math.radians(-38.0), math.radians(152.0)),
        "length": 0.94,
        "width": 0.65,
        "thick": 0.128,
        "arch": 0.16,
        "cup": 0.24,
    }
    right_spec = {
        "origin": fork_pt + Vector((0.020, -0.006, -0.030)),
        "eul": (math.radians(31.0), math.radians(-24.0), math.radians(16.0)),
        "length": 0.83,
        "width": 0.57,
        "thick": 0.120,
        "arch": 0.15,
        "cup": 0.25,
    }

    bm = bmesh.new()

    # 1. Curved plump organic stem widening smoothly toward the Y-fork saddle
    stem_pts = []
    for i in range(22):
        s = i / 21.0
        pt = stem_centerline(s)
        # Slightly plump & tapering softly upward, then flaring gently into the fork
        r_base = 0.088 * (1.0 - 0.10 * s)
        fork_flare = 0.024 * (smoothstep(0.60, 1.0, s) ** 1.4)
        rx = r_base + fork_flare * 1.45
        ry = r_base + fork_flare * 0.45
        stem_pts.append((pt, rx, ry))
    build_primitive_tube(bm, stem_pts, segs=24)

    # 2. Smooth organic curved left & right branching petiole stalks merging out of the stem
    for sp, side_sign in ((left_spec, -1.0), (right_spec, 1.0)):
        rot_m = Euler(sp["eul"], "XYZ").to_matrix()
        leaf_dir = rot_m @ Vector((1.0, 0.0, 0.0))
        p_start = stem_centerline(0.68) + Vector((0.010 * side_sign, 0.0, 0.0))
        p_mid = sp["origin"] + leaf_dir * 0.04
        p_end = sp["origin"] + leaf_dir * 0.19
        stalk = []
        for k in range(12):
            t = k / 11.0
            mt = 1.0 - t
            pt = p_start * (mt * mt) + p_mid * (2.0 * mt * t) + p_end * (t * t)
            rad = 0.078 * (1.0 - 0.08 * t)
            stalk.append((pt, rad * 1.06, rad * 0.96))
        build_primitive_tube(bm, stalk, segs=20)

    # 3. Left & right thick, chubby, cupped cotyledon leaves
    for sp in (left_spec, right_spec):
        add_chubby_leaf_to_bm(
            bm, sp["origin"], sp["eul"],
            sp["length"], sp["width"], sp["thick"], sp["arch"], sp["cup"],
        )

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    mesh = bpy.data.meshes.new("SproutMesh")
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("SproutPlant", mesh)
    bpy.context.collection.objects.link(obj)

    # Weld stem + branching stalks + BOTH leaves into ONE single seamless soft vinyl form!
    remesh = obj.modifiers.new("WeldRemesh", "REMESH")
    remesh.mode = "VOXEL"
    remesh.voxel_size = 0.012
    remesh.adaptivity = 0.0
    remesh.use_smooth_shade = True

    # Smooth the Y-fork fillets into silky soft Airbnb organic curvature!
    sm = obj.modifiers.new("FilletSmooth", "SMOOTH")
    sm.factor = 0.58
    sm.iterations = 18

    # Bake modifiers once onto the mesh so per-frame analytic spine/leaf deformation is blazing fast
    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(deps)
    baked_mesh = bpy.data.meshes.new_from_object(eval_obj)
    baked_mesh.name = "SproutBakedMesh"
    obj.modifiers.clear()
    old_mesh = obj.data
    obj.data = baked_mesh
    bpy.data.meshes.remove(old_mesh)
    set_smooth(baked_mesh)

    # Precompute smooth analytic PlantMask vertex colors AND soft bend/unfurl skinning weights
    rot_l_inv = Euler(left_spec["eul"], "XYZ").to_matrix().transposed()
    rot_r_inv = Euler(right_spec["eul"], "XYZ").to_matrix().transposed()
    orig_l = left_spec["origin"]
    orig_r = right_spec["origin"]
    len_l = left_spec["length"]
    len_r = right_spec["length"]
    wid_l = left_spec["width"]
    wid_r = right_spec["width"]

    rest_data = []
    mask_flat = []

    for v in baked_mesh.vertices:
        p = v.co.copy()
        # Local coordinates inside left & right leaf frames
        pl = rot_l_inv @ (p - orig_l)
        pr = rot_r_inv @ (p - orig_r)

        ul = clamp(pl.x / len_l, 0.0, 1.0)
        ur = clamp(pr.x / len_r, 0.0, 1.0)

        # Signed distance proxy to left leaf core vs right leaf core vs stem
        dl = math.sqrt((max(0.0, -pl.x)) ** 2 + (max(0.0, pl.x - len_l)) ** 2 + (pl.y * 0.65) ** 2 + (pl.z * 0.9) ** 2)
        dr = math.sqrt((max(0.0, -pr.x)) ** 2 + (max(0.0, pr.x - len_r)) ** 2 + (pr.y * 0.65) ** 2 + (pr.z * 0.9) ** 2)

        # Stem parameter s in [0, 1] from base z=-0.10 to fork z=0.29
        stem_s = clamp((p.z - (-0.10)) / 0.39, 0.0, 1.0)

        # Smooth leaf ownership weights blending effortlessly through the Y-fork saddle!
        in_l = smoothstep(-0.02, 0.17, pl.x) * (1.0 if dl <= dr else math.exp(-((dl - dr) / 0.055) ** 2))
        in_r = smoothstep(-0.02, 0.17, pr.x) * (1.0 if dr < dl else math.exp(-((dr - dl) / 0.055) ** 2))
        # Ensure clean partition so fork saddle blends smoothly with zero sharp kink
        side_bias = smoothstep(-0.09, 0.09, p.x - fork_pt.x)
        wl = smoothstep(0.0, 0.21, pl.x) * (1.0 - side_bias * smoothstep(0.0, 0.16, pr.x))
        wr = smoothstep(0.0, 0.21, pr.x) * (1.0 - (1.0 - side_bias) * smoothstep(0.0, 0.16, pl.x))
        w_sum = wl + wr
        if w_sum > 1.0:
            wl /= w_sum
            wr /= w_sum

        # Clamp stem_w = 1 on stem below fork, fading smoothly to 0 as vertex moves into either leaf
        w_stem_color = 1.0 - smoothstep(0.05, 0.24, max(pl.x if dl <= dr else -1.0, pr.x if dr < dl else -1.0))
        w_stem_color *= 1.0 - smoothstep(0.28, 0.39, p.z)

        # Shader progression (R) & soft luminous chartreuse-cream midrib glow (G)
        if dl <= dr:
            u_prog = ul
            half_w_est = max(0.06, wid_l * 0.5 * (math.sin(clamp(ul, 0.05, 0.95) * math.pi) ** 0.75))
            v_lat = abs(pl.y) / half_w_est
            is_top = smoothstep(-0.04, 0.06, pl.z)
            glow = (
                (1.0 - smoothstep(0.0, 0.46, v_lat))
                * smoothstep(0.12, 0.36, ul)
                * (1.0 - smoothstep(0.74, 0.98, ul))
                * (0.28 + 0.72 * is_top)
                * 0.86
            )
        else:
            u_prog = ur
            half_w_est = max(0.06, wid_r * 0.5 * (math.sin(clamp(ur, 0.05, 0.95) * math.pi) ** 0.75))
            v_lat = abs(pr.y) / half_w_est
            is_top = smoothstep(-0.04, 0.06, pr.z)
            # Slightly warmer broader sunlit central glow on the turned right leaf like sprout-look-1.jpg
            glow = (
                (1.0 - smoothstep(0.0, 0.56, v_lat))
                * smoothstep(0.10, 0.32, ur)
                * (1.0 - smoothstep(0.76, 0.99, ur))
                * (0.30 + 0.70 * is_top)
            )

        r_val = u_prog * (1.0 - w_stem_color) + stem_s * w_stem_color
        g_val = glow * (1.0 - w_stem_color)
        mask_flat.extend((clamp(r_val, 0.0, 1.0), clamp(g_val, 0.0, 1.0), clamp(w_stem_color, 0.0, 1.0), 1.0))

        # Store spine-bend parameter: vertices on stem bend progressively along [0..1],
        # vertices above fork ride the exact tangent frame at s = 1.0!
        rest_data.append((p.x, p.y, p.z, stem_s, wl, wr))

    pattr = baked_mesh.color_attributes.new(name="PlantMask", type="FLOAT_COLOR", domain="POINT")
    pattr.data.foreach_set("color", mask_flat)
    obj.data.materials.append(mat)

    rig_data = {
        "obj": obj,
        "rest": rest_data,
        "fork_pt": fork_pt,
        "orig_l": orig_l,
        "orig_r": orig_r,
        "rot_l": Euler(left_spec["eul"], "XYZ").to_matrix(),
        "rot_l_inv": rot_l_inv,
        "rot_r": Euler(right_spec["eul"], "XYZ").to_matrix(),
        "rot_r_inv": rot_r_inv,
    }
    return obj, rig_data


def deform_sprout(rig_data, bend_x, bend_y, left_delta_eul, right_delta_eul,
                  left_scale=1.0, right_scale=1.0, grow_z=1.0, grow_xy=1.0, z_shift=0.0):
    """Deform the single seamless sprout mesh smoothly:
      1. Rotate/scale left & right leaves cleanly around their petiole origins
         with soft Y-fork blend weights (zero cracks, organic elastic stretch).
      2. Bend the curved stem continuously along its spine (quadratic arc:
         fixed at soil root s=0, curving smoothly to tangent angle (bend_x, bend_y)
         at s=1; leaves above fork ride the smooth bent tip frame!)."""
    mesh = rig_data["obj"].data
    verts = mesh.vertices
    fork = rig_data["fork_pt"]
    ol = rig_data["orig_l"]
    or_ = rig_data["orig_r"]
    rl = rig_data["rot_l"]
    rli = rig_data["rot_l_inv"]
    rr = rig_data["rot_r"]
    rri = rig_data["rot_r_inv"]

    # Local-frame delta matrices for left & right leaf unfurl/flutter
    dl_m = rl @ Euler(left_delta_eul, "XYZ").to_matrix() @ rli
    dr_m = rr @ Euler(right_delta_eul, "XYZ").to_matrix() @ rri

    # Precompute tip displacement & rotation for continuous curved spine bend (length L = 0.50)
    z0 = -0.04
    stem_len = fork.z - z0
    # Smooth beam deflection under gentle breeze: angle(s) = bend * s^1.35, offset = integral(sin(angle))
    tip_rx = bend_x
    tip_ry = bend_y
    tip_dx = math.sin(bend_y) * stem_len * 0.44
    tip_dy = -math.sin(bend_x) * stem_len * 0.44
    tip_dz = -(1.0 - math.cos(math.sqrt(bend_x * bend_x + bend_y * bend_y))) * stem_len * 0.42
    tip_rot = Euler((tip_rx, tip_ry, 0.0), "XYZ").to_matrix()

    coords = [0.0] * (len(rig_data["rest"]) * 3)
    for idx, (rx, ry, rz, stem_s, wl, wr) in enumerate(rig_data["rest"]):
        px, py, pz = rx, ry, rz

        # 1. Softly weighted organic leaf unfurl / secondary breeze flutter
        if wl > 1e-4:
            dx, dy, dz = (rx - ol.x) * left_scale, (ry - ol.y) * left_scale, (rz - ol.z) * left_scale
            tx = ol.x + dl_m[0][0] * dx + dl_m[0][1] * dy + dl_m[0][2] * dz
            ty = ol.y + dl_m[1][0] * dx + dl_m[1][1] * dy + dl_m[1][2] * dz
            tz = ol.z + dl_m[2][0] * dx + dl_m[2][1] * dy + dl_m[2][2] * dz
            px += (tx - rx) * wl
            py += (ty - ry) * wl
            pz += (tz - rz) * wl
        if wr > 1e-4:
            dx, dy, dz = (rx - or_.x) * right_scale, (ry - or_.y) * right_scale, (rz - or_.z) * right_scale
            tx = or_.x + dr_m[0][0] * dx + dr_m[0][1] * dy + dr_m[0][2] * dz
            ty = or_.y + dr_m[1][0] * dx + dr_m[1][1] * dy + dr_m[1][2] * dz
            tz = or_.z + dr_m[2][0] * dx + dr_m[2][1] * dy + dr_m[2][2] * dz
            px += (tx - rx) * wr
            py += (ty - ry) * wr
            pz += (tz - rz) * wr

        # 2. Continuous curved stem bending along spine (s=0 anchored firmly inside soil!)
        if pz <= fork.z:
            s = clamp((pz - z0) / stem_len, 0.0, 1.0)
            s_pow = s * s * (0.65 + 0.35 * s)  # zero slope at soil emergence -> C2 smooth curve!
            ang_x = bend_x * (s ** 1.35)
            ang_y = bend_y * (s ** 1.35)
            # Spine centerline at s
            scx = -0.048 * (s ** 1.65) + 0.018 * math.sin(s * math.pi)
            scy = 0.010 * math.sin(s * math.pi)
            ox = px - scx
            oy = py - scy
            ca_y, sa_y = math.cos(ang_y), math.sin(ang_y)
            ca_x, sa_x = math.cos(ang_x), math.sin(ang_x)
            # Small-angle smooth cross-section tilt around curved centerline
            nx = scx + tip_dx * s_pow + ox * ca_y
            ny = scy + tip_dy * s_pow + oy * ca_x
            nz = pz + tip_dz * s_pow - ox * sa_y + oy * sa_x
            px, py, pz = nx, ny, nz
        else:
            # Above fork: ride the exact bent stem tip frame cleanly without distorting chubby leaves
            ox = px - fork.x
            oy = py - fork.y
            oz = pz - fork.z
            px = fork.x + tip_dx + tip_rot[0][0] * ox + tip_rot[0][1] * oy + tip_rot[0][2] * oz
            py = fork.y + tip_dy + tip_rot[1][0] * ox + tip_rot[1][1] * oy + tip_rot[1][2] * oz
            pz = fork.z + tip_dz + tip_rot[2][0] * ox + tip_rot[2][1] * oy + tip_rot[2][2] * oz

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
            core = math.exp(-(max(sd + 0.08, 0.0) / 0.16) ** 2) * 0.58
            soft = math.exp(-(max(sd + 0.02, 0.0) / 0.44) ** 2) * 0.46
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
    bpy.ops.mesh.primitive_plane_add(size=span * 2.0, location=(0.14, 0.08, -0.002))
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
        "ContactShadow", half_xy=0.83, corner_r=0.28, pad=0.72, yaw_rad=base_yaw, base_alpha=0.29,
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
    # (matching sprout-look-1.jpg — zero tiny dark hole-like dots around the rim!)
    bpy.context.view_layer.update()
    crumb_specs = [
        # (name, rest_xy, start_xy, radius, scale_xyz, hop_h, t0, t1, spin_deg, seed, mat)
        ("CrumbBig",  (0.41, -0.15), (0.31, -0.10), 0.108, (1.16, 0.94, 0.72), 0.090, 0.14, 0.56, (26, -32, 38), 401, crumb_mat_big),
        ("CrumbMed",  (0.19, -0.31), (0.12, -0.18), 0.078, (1.12, 0.92, 0.72), 0.120, 0.11, 0.49, (-38, 30, -45), 402, crumb_mat_med),
        ("CrumbTiny", (0.43, -0.35), (0.38, -0.29), 0.049, (1.08, 0.96, 0.76), 0.065, 0.20, 0.58, (22, 18, -32), 403, crumb_mat_med),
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
    sprout_anchor.location = Vector((-0.02, 0.02, center_z - 0.02))
    # Counter-rotate yaw so leaves open toward camera cleanly just like sprout-look-1.jpg
    sprout_anchor.rotation_euler = Euler((0.0, 0.0, -base_yaw), "XYZ")

    plant_obj, plant_rig = build_seamless_sprout(plant_mat)
    plant_obj.parent = sprout_anchor

    # Camera: elevated soft telephoto 3/4 (~37 deg elevation like sprout-look-1.jpg)
    # Framed generously for crisp 56 px reading with full breathing room for contact shadow
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens = 74.0
    cam_data.sensor_width = 36.0
    cam = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam_target = Vector((0.02, 0.0, 0.84))
    cam.location = Vector((0.02, -5.65, 4.38))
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
    """Seamless periodic loop pose for t in [0, 1).
    Stem bends continuously along its curved spine; leaves sway with staggered lag;
    soft broad glossy sheen glides across the leaves only; soil gently breathes."""
    theta = 2.0 * math.pi * t
    one_minus_cos = 0.5 * (1.0 - math.cos(theta))  # 0 at t=0, 1 at t=0.5, 0 at t=1

    rig = handles["rig"]
    rig.location = Vector((0.0, 0.0, 0.036 * one_minus_cos))
    rig.scale = Vector((1.0, 1.0, 1.0))
    rig.rotation_euler = Euler((
        math.radians(0.65 * math.sin(theta)),
        math.radians(0.85 * math.sin(theta)),
        handles["base_yaw"] + math.radians(1.0 * math.sin(theta)),
    ), "XYZ")

    sc = 1.0 - 0.035 * one_minus_cos
    handles["shadow_card"].scale = Vector((sc, sc, 1.0))
    handles["shadow_op"].outputs[0].default_value = handles["shadow_base"] * (1.0 - 0.12 * one_minus_cos)

    for c in handles["crumbs"]:
        c["obj"].location = c["rest"].copy()
        c["obj"].rotation_euler = Euler(c["rest_rot"], "XYZ")

    # Continuous curved spine bend (zero at t=0 so arrival transitions seamlessly!)
    sway = math.sin(theta)
    sway2 = math.sin(2.0 * theta)
    bend_y = math.radians(7.2 * sway)
    bend_x = math.radians(2.1 * sway2)

    # Staggered secondary flutter on left & right thick leaves (zeroed at t=0)
    lag_l = math.sin(theta - 0.55) - math.sin(-0.55)
    lag_r = math.sin(theta - 1.05) - math.sin(-1.05)
    flutter = math.sin(2.0 * theta)

    left_delta = (
        math.radians(2.2 * lag_l),
        math.radians(4.2 * lag_l + 1.0 * flutter),
        math.radians(1.6 * sway),
    )
    right_delta = (
        math.radians(-2.0 * lag_r),
        math.radians(-3.8 * lag_r + 0.9 * flutter),
        math.radians(-1.5 * sway),
    )
    deform_sprout(
        handles["plant_rig"],
        bend_x=bend_x,
        bend_y=bend_y,
        left_delta_eul=left_delta,
        right_delta_eul=right_delta,
    )

    # Broad soft glossy highlight drifting across the soft vinyl leaves only
    sheen = handles["sheen_light"]
    sweep_x = -3.8 + 7.6 * t
    sweep_y = -3.6 + 0.5 * math.cos(theta)
    sweep_z = 4.4 + 0.6 * math.sin(theta)
    sheen.location = Vector((sweep_x, sweep_y, sweep_z))
    sheen.rotation_euler = (Vector((0.0, 0.0, 1.50)) - sheen.location).to_track_quat("-Z", "Y").to_euler()
    sheen.data.energy = 620.0 * (math.sin(math.pi * t) ** 1.8)


def apply_arrival_pose(handles, u):
    """One-shot 1.5 s arrival for u in [0, 1]: gentle soil anticipation squash,
    raised crumbs hop & roll into their resting trio, and the seamless curved
    sprout pushes out of the earth with folded chubby leaves that unfurl cleanly
    into the exact apply_loop_pose(handles, 0.0) state."""
    rig = handles["rig"]
    squash = math.exp(-((u - 0.16) / 0.11) ** 2) * 0.048
    pop = math.exp(-((u - 0.38) / 0.16) ** 2) * 0.030
    sz = 1.0 - squash + pop
    sxy = 1.0 / math.sqrt(sz)
    settle_fade = 1.0 - smoothstep(0.72, 0.96, u)
    sz = 1.0 + (sz - 1.0) * settle_fade
    sxy = 1.0 + (sxy - 1.0) * settle_fade
    lift = math.exp(-((u - 0.36) / 0.14) ** 2) * 0.036 * settle_fade
    rig.location = Vector((0.0, 0.0, lift))
    rig.scale = Vector((sxy, sxy, sz))
    rig.rotation_euler = Euler((0.0, 0.0, handles["base_yaw"]), "XYZ")

    sh_s = sxy * (1.0 - 0.04 * (lift / 0.036 if lift > 0 else 0.0))
    handles["shadow_card"].scale = Vector((sh_s, sh_s, 1.0))
    handles["shadow_op"].outputs[0].default_value = handles["shadow_base"] * (1.0 - 0.10 * (lift / 0.036 if lift > 0 else 0.0))

    # Front-right sculpted crumbs hop and roll softly outward as the sprout breaks through
    for c in handles["crumbs"]:
        p = clamp((u - c["t0"]) / (c["t1"] - c["t0"]))
        pe = ease_out_cubic(p)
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

    # Seedling emerges smoothly from inside the loam block, hidden cleanly below top for u < 0.08
    vis = smoothstep(0.05, 0.28, u)
    rise_raw = clamp((u - 0.08) / 0.56)
    rise = ease_out_back(rise_raw, s=1.15)
    rise = rise + (1.0 - rise) * smoothstep(0.86, 1.0, u)
    grow_z = max(0.002, vis * (0.28 + 0.72 * rise))
    grow_xy = max(0.002, vis * (1.0 - 0.08 * max(0.0, rise - 1.0)))
    z_shift = -0.32 * (1.0 - clamp(vis * rise, 0.0, 1.0))

    # Organic bending wiggle along the curved stem as it pops up, damped to exact 0 at u=1
    wiggle = math.sin(u * math.pi * 2.8) * (1.0 - smoothstep(0.56, 0.98, u)) * smoothstep(0.16, 0.36, u)
    bend_y = math.radians(9.0 * wiggle)
    bend_x = math.radians(2.8 * math.sin(u * math.pi * 2.0) * (1.0 - smoothstep(0.50, 0.96, u)))

    # Chubby leaves start folded upright together and unfurl with staggered soft elastic settle
    ul = clamp((u - 0.20) / 0.64)
    ur = clamp((u - 0.27) / 0.64)
    open_l = ease_out_back(ul, s=1.24)
    open_r = ease_out_back(ur, s=1.24)
    open_l = open_l + (1.0 - open_l) * smoothstep(0.88, 1.0, u)
    open_r = open_r + (1.0 - open_r) * smoothstep(0.90, 1.0, u)

    fold_l = 1.0 - open_l
    fold_r = 1.0 - open_r
    # Positive local-Y pitch rotates +X downward, negative rotates +X upward toward vertical fold!
    left_delta = (
        math.radians(22.0 * clamp(fold_l, -0.2, 1.0)),
        math.radians(-46.0 * fold_l),
        math.radians(10.0 * clamp(fold_l, 0.0, 1.0)),
    )
    right_delta = (
        math.radians(-24.0 * clamp(fold_r, -0.2, 1.0)),
        math.radians(-52.0 * fold_r),
        math.radians(-10.0 * clamp(fold_r, 0.0, 1.0)),
    )
    sl = clamp(0.32 + 0.68 * smoothstep(0.16, 0.56, u), 0.32, 1.0)
    sr = clamp(0.30 + 0.70 * smoothstep(0.21, 0.62, u), 0.30, 1.0)

    deform_sprout(
        handles["plant_rig"],
        bend_x=bend_x,
        bend_y=bend_y,
        left_delta_eul=left_delta,
        right_delta_eul=right_delta,
        left_scale=sl,
        right_scale=sr,
        grow_z=grow_z,
        grow_xy=grow_xy,
        z_shift=z_shift,
    )

    # Gentle sunrise leaf glint as leaves unfurl, tapering cleanly to 0 at u=1
    sheen = handles["sheen_light"]
    sheen.location = Vector((-2.0 + 2.8 * u, -3.4, 4.5))
    sheen.rotation_euler = (Vector((0.0, 0.0, 1.50)) - sheen.location).to_track_quat("-Z", "Y").to_euler()
    sheen.data.energy = 260.0 * math.exp(-((u - 0.68) / 0.18) ** 2) * (1.0 - smoothstep(0.84, 1.0, u))


def render_frame(scene, filepath):
    scene.render.filepath = filepath
    bpy.ops.render.render(write_still=True)


def main():
    args = parse_args()
    os.makedirs(args.out, exist_ok=True)
    handles = build_scene()
    scene = handles["scene"]

    if args.mode == "beauty":
        configure_render(scene, args.beauty_size, args.beauty_samples)
        apply_loop_pose(handles, 0.0)
        render_frame(scene, os.path.join(args.out, "sprout-beauty-rest.png"))
        apply_loop_pose(handles, 0.42)
        render_frame(scene, os.path.join(args.out, "sprout-beauty-sheen.png"))
        apply_arrival_pose(handles, 0.44)
        render_frame(scene, os.path.join(args.out, "sprout-beauty-arrival-mid.png"))
        apply_arrival_pose(handles, 0.22)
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
            u = i / float(ARRIVAL_FRAMES)
            apply_arrival_pose(handles, u)
            render_frame(scene, os.path.join(arr_dir, f"frame_{i:03d}.png"))

    if args.mode in ("loop", "all"):
        loop_dir = os.path.join(args.out, "sprout-loop")
        os.makedirs(loop_dir, exist_ok=True)
        for i in range(LOOP_FRAMES):
            t = i / float(LOOP_FRAMES)
            apply_loop_pose(handles, t)
            render_frame(scene, os.path.join(loop_dir, f"frame_{i:03d}.png"))


if __name__ == "__main__":
    main()
