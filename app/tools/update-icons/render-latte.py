#!/usr/bin/env python3
"""Headless Blender 4.x script to model, shade, and render Latte & Newspaper's
3D update icon (used when agent-shapes === 'latte-art'): a soft, stylized
glazed cream ceramic cup and saucer with a fresh rosetta latte-art pour and
seamlessly rising, curling steam.

Usage:
  blender --background --factory-startup -t 3 --python render-latte.py -- \
    --out /path/to/out [--mode beauty|all|arrival|loop|still] [--size 180] [--samples 96]
"""
import argparse
import math
import os
import sys

import bmesh
import bpy
from mathutils import Euler, Vector


ARRIVAL_FRAMES = 30  # 1.5 s at 20 fps (arrival unchanged; arrival_ms stays 1500)
LOOP_FRAMES = 120    # 6.0 s at 20 fps (steam rises 33% slower, strictly seamless)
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
    parser.add_argument("--samples", type=int, default=96)
    parser.add_argument("--beauty-samples", type=int, default=160)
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
    scene.cycles.seed = 77
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 3
    scene.cycles.transmission_bounces = 1
    scene.cycles.transparent_max_bounces = 14
    scene.cycles.sample_clamp_direct = 8.0
    scene.cycles.sample_clamp_indirect = 3.5
    scene.cycles.pixel_filter_type = "GAUSSIAN"
    scene.cycles.filter_width = 1.65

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
    ramp.color_ramp.elements[0].color = hex_rgba("#C8B7A2")
    ramp.color_ramp.elements[1].position = 1.0
    ramp.color_ramp.elements[1].color = hex_rgba("#F6EFE5")

    bg.inputs["Strength"].default_value = 0.24

    nt.links.new(tex_coord.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], map_r.inputs["Value"])
    nt.links.new(map_r.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


def sd_capsule(px, py, ax, ay, bx, by):
    pax, pay = px - ax, py - ay
    bax, bay = bx - ax, by - ay
    denom = bax * bax + bay * bay
    h = clamp((pax * bax + pay * bay) / denom, 0.0, 1.0) if denom > 1e-9 else 0.0
    dx = pax - bax * h
    dy = pay - bay * h
    return math.sqrt(dx * dx + dy * dy), h


def sd_rotated_ellipse(px, py, cx, cy, rx, ry, angle):
    ca = math.cos(angle)
    sa = math.sin(angle)
    dx = px - cx
    dy = py - cy
    lx = ca * dx + sa * dy
    ly = -sa * dx + ca * dy
    return math.sqrt((lx / rx) ** 2 + (ly / ry) ** 2) - 1.0


def build_rosetta_image(res=384):
    """Synthesize a crisp, bold, Airbnb-stylized rosetta latte-art data texture
    directly into a Blender float image (no external texture dependencies).

    Channels (linear):
      R: milk foam density mask (0 = pure crema, 1 = creamy white rosetta foam)
      G: normalized pour-arrival reveal time (0 = blooms first, 1 = finishes last)
      B: warm crema tone variation (0 = rich dark outer ring, 1 = golden center)
      A: 1.0
    """
    img = bpy.data.images.new("RosettaArt", width=res, height=res, alpha=True, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    buf = [0.0] * (res * res * 4)

    # Precompute smooth curved swept wing bands around the bottom & sides
    # Coordinate frame: u, v in [-1, 1], +v points away from camera (back of cup, top of rosetta heart),
    # -v points toward camera (front lip where the stem pulls through).
    wing_specs = [
        # (y_center, x_span, curve_up, base_thick, tip_thick, reveal_t0, reveal_t1, strength)
        (-0.62, 0.72, 0.82, 0.086, 0.022, 0.08, 0.42, 0.98),  # grand outer cradle ribbons
        (-0.44, 0.56, 0.58, 0.070, 0.019, 0.18, 0.50, 0.94),  # second feathered wrap
    ]

    # Plump, bold symmetric teardrop leaf petals marching cleanly up the stem (reads crisp at 54px!)
    leaf_pairs = [
        # (cx, cy, rx, ry, tilt_rad, reveal_t0, reveal_t1, strength)
        (0.25, -0.18, 0.21, 0.105, 0.46, 0.30, 0.58, 1.00),
        (0.20,  0.08, 0.18, 0.098, 0.44, 0.44, 0.70, 1.00),
    ]

    def sample_curve_wing(ax, y, y0, x_span, curve_up, t_base, t_tip):
        """Approximate distance & parameter s in [0, 1] to a sweeping barista rosetta wing."""
        best_d = 9.0
        best_s = 0.0
        steps = 18
        prev_x = 0.02
        prev_y = y0
        for k in range(1, steps + 1):
            s = k / steps
            # Sweeps wide outward then curls gracefully back inward near the top
            cx = x_span * math.sin(s * math.pi * 0.74) * (0.94 + 0.16 * s)
            cy = y0 + curve_up * (s ** 1.32) + 0.12 * math.sin(s * math.pi)
            d, h = sd_capsule(ax, y, prev_x, prev_y, cx, cy)
            s_here = (k - 1 + h) / steps
            thick = t_base * (1.0 - s_here) + t_tip * s_here
            # Slight swell at belly around s = 0.35
            thick *= 0.88 + 0.32 * math.sin(s_here * math.pi)
            dn = d / max(thick, 1e-4)
            if dn < best_d:
                best_d = dn
                best_s = s_here
            prev_x, prev_y = cx, cy
        return best_d, best_s

    for j in range(res):
        v = (j + 0.5) / res * 2.0 - 1.0
        for i in range(res):
            u = (i + 0.5) / res * 2.0 - 1.0
            r = math.sqrt(u * u + v * v)

            # Subtle organic hand-poured asymmetry (tiny natural wobble)
            wob = 0.016 * math.sin(v * 5.2 + 0.4) + 0.010 * math.cos(u * 6.0 - 0.3)
            su = u + wob * (1.0 - smoothstep(0.65, 0.98, r))
            sv = v + 0.010 * math.sin(u * 4.5 + 0.7) * (1.0 - smoothstep(0.65, 0.98, r))
            ax = abs(su)

            foam = 0.0
            reveal = 1.0

            def blend_feature(f_val, f_rev):
                nonlocal foam, reveal
                if f_val > foam:
                    # Earliest pour arrival wins where petals overlap smoothly
                    w = smoothstep(0.0, 0.35, f_val - foam)
                    reveal = reveal * (1.0 - w) + f_rev * w
                    foam = f_val
                elif f_val > 0.15:
                    reveal = min(reveal, f_rev)

            # 1. Sweeping outer rosetta wings with subtle concentric milk striping
            for y0, x_span, curve_up, tb, tt, rt0, rt1, strength in wing_specs:
                dn, s_here = sample_curve_wing(ax, sv, y0, x_span, curve_up, tb, tt)
                if dn < 1.38:
                    # Soft feathery foam edge
                    val = (1.0 - smoothstep(0.56, 1.24, dn)) * strength
                    # Gentle internal barista cream feathering on the outer wing
                    val *= 0.86 + 0.14 * math.cos(dn * math.pi * 1.4)
                    rev = rt0 + (rt1 - rt0) * (s_here ** 0.85)
                    blend_feature(val, rev)

            # 2. Delicate soft outer caramel-milk halo ripple embracing the rosetta
            dn_halo, s_halo = sample_curve_wing(ax, sv, -0.64, 0.77, 0.86, 0.044, 0.014)
            if dn_halo < 1.5:
                val_h = (1.0 - smoothstep(0.35, 1.38, dn_halo)) * 0.46
                blend_feature(val_h, 0.12 + 0.36 * s_halo)

            # 3. Three plump symmetric pairs of inner teardrop leaves
            for cx, cy, rx, ry, tilt, rt0, rt1, strength in leaf_pairs:
                de = sd_rotated_ellipse(ax, sv, cx, cy, rx, ry, tilt)
                if de < 0.42:
                    val = (1.0 - smoothstep(-0.22, 0.28, de)) * strength
                    dist_from_stem = clamp(ax / (cx + rx), 0.0, 1.0)
                    rev = rt0 + (rt1 - rt0) * dist_from_stem
                    blend_feature(val, rev)

            # 4. Crowning plump bold white heart with clear twin-lobe cleft at top center
            hx = ax / 0.30
            hy = (sv - 0.43) / 0.27
            hy_shift = hy - 0.72 * math.sqrt(hx * hx + 0.008) + 0.20
            hd = math.sqrt(hx * hx + (hy_shift * 1.04) ** 2)
            if hd < 1.25:
                val_heart = (1.0 - smoothstep(0.68, 1.00, hd)) * 1.0
                rev_heart = 0.58 + 0.24 * clamp(hd, 0.0, 1.0)
                blend_feature(val_heart, rev_heart)

            # 5. Subtle central cream pool base connecting the lower wings
            db = sd_rotated_ellipse(ax, sv, 0.0, -0.49, 0.14, 0.15, 0.0)
            if db < 0.45:
                val_b = (1.0 - smoothstep(-0.2, 0.35, db)) * 0.62
                blend_feature(val_b, 0.10 + 0.18 * clamp((db + 1.0) * 0.5, 0.0, 1.0))

            # 6. Classic barista rosetta pull-through: rich crema cleft flanked by crisp white stem
            if -0.70 <= sv <= 0.54:
                stem_p = clamp((0.52 - sv) / 1.20, 0.0, 1.0)
                stem_w = 0.020 * (1.0 - 0.42 * stem_p) + 0.009
                cut_w = 0.036 * (1.0 - 0.30 * stem_p)
                if sv < 0.32:
                    cut = 1.0 - smoothstep(cut_w * 0.45, cut_w * 1.45, ax)
                    foam *= 1.0 - 0.65 * cut
                stem_val = (1.0 - smoothstep(stem_w * 0.42, stem_w * 1.25, ax)) * 0.96
                stem_val *= smoothstep(-0.70, -0.58, sv) * (1.0 - smoothstep(0.40, 0.54, sv))
                stem_rev = 0.74 + 0.22 * stem_p
                blend_feature(stem_val, stem_rev)

            # Clip gently away from the very outer cup wall so dark golden crema frames the art
            rim_mask = 1.0 - smoothstep(0.79, 0.93, r)
            foam = clamp(foam * rim_mask, 0.0, 1.0)

            # Crema radial warmth (rich dark roasted ring near rim, honey-caramel center)
            swirl = 0.5 + 0.5 * math.sin(r * 14.0 + math.atan2(sv, su) * 2.0)
            crema_tone = (1.0 - smoothstep(0.32, 0.97, r)) * 0.78 + 0.14 * swirl + 0.08
            crema_tone = clamp(crema_tone, 0.0, 1.0)

            idx = (j * res + i) * 4
            buf[idx] = foam
            buf[idx + 1] = clamp(reveal, 0.0, 1.0)
            buf[idx + 2] = crema_tone
            buf[idx + 3] = 1.0

    img.pixels.foreach_set(buf)
    img.pack()
    return img


def make_ceramic_material(name="CeramicMat"):
    """Soft, plush, slightly stylized Airbnb-style warm ivory glazed ceramic."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 4
    ao.inputs["Distance"].default_value = 0.44
    ao_pow = nt.nodes.new("ShaderNodeMath")
    ao_pow.operation = "POWER"
    ao_pow.inputs[1].default_value = 1.45
    nt.links.new(ao.outputs["AO"], ao_pow.inputs[0])

    # Silky warm cream ceramic glaze with toasted-almond AO in saucer well
    mix_col = nt.nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    mix_col.inputs["A"].default_value = hex_rgba("#D0B18E")
    mix_col.inputs["B"].default_value = hex_rgba("#FDF6EB")
    nt.links.new(ao_pow.outputs["Value"], mix_col.inputs["Factor"])

    # Barely-there organic ceramic glaze waviness so the moving highlight feels tactile
    tc = nt.nodes.new("ShaderNodeTexCoord")
    n_glaze = nt.nodes.new("ShaderNodeTexNoise")
    n_glaze.inputs["Scale"].default_value = 9.0
    n_glaze.inputs["Detail"].default_value = 2.0
    nt.links.new(tc.outputs["Object"], n_glaze.inputs["Vector"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.008
    bump.inputs["Distance"].default_value = 0.003
    nt.links.new(n_glaze.outputs["Fac"], bump.inputs["Height"])

    bsdf.inputs["Roughness"].default_value = 0.14
    bsdf.inputs["Specular IOR Level"].default_value = 0.58
    bsdf.inputs["Coat Weight"].default_value = 0.90
    bsdf.inputs["Coat Roughness"].default_value = 0.055
    bsdf.inputs["Subsurface Weight"].default_value = 0.02
    bsdf.inputs["Subsurface Scale"].default_value = 0.025
    bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.84, 0.65)

    nt.links.new(mix_col.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_coffee_material(rosetta_img):
    """Velvety caramel-cinnamon crema + animated rosetta milk foam reveal."""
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
    # Red = foam density, Green = reveal time [0..1], Blue = crema warmth

    # Animated pour progress value node (0.0 = pure crema -> 1.18 = full rosetta)
    pour_val = nt.nodes.new("ShaderNodeValue")
    pour_val.name = "PourProgress"
    pour_val.outputs[0].default_value = 1.25

    # Soft reveal ramp: smoothstep(pour - 0.16, pour, reveal_time) inverted
    diff = nt.nodes.new("ShaderNodeMath")
    diff.operation = "SUBTRACT"
    nt.links.new(pour_val.outputs[0], diff.inputs[0])
    nt.links.new(sep.outputs["Green"], diff.inputs[1])

    rev_map = nt.nodes.new("ShaderNodeMapRange")
    rev_map.inputs["From Min"].default_value = 0.0
    rev_map.inputs["From Max"].default_value = 0.17
    rev_map.interpolation_type = "SMOOTHSTEP"
    rev_map.clamp = True
    nt.links.new(diff.outputs["Value"], rev_map.inputs["Value"])

    # Effective visible foam = foam_mask * reveal_mask
    eff_foam = nt.nodes.new("ShaderNodeMath")
    eff_foam.operation = "MULTIPLY"
    nt.links.new(sep.outputs["Red"], eff_foam.inputs[0])
    nt.links.new(rev_map.outputs["Result"], eff_foam.inputs[1])

    # Crema fine velvety color variation
    tc = nt.nodes.new("ShaderNodeTexCoord")
    n_micro = nt.nodes.new("ShaderNodeTexNoise")
    n_micro.inputs["Scale"].default_value = 32.0
    n_micro.inputs["Detail"].default_value = 5.0
    n_micro.inputs["Roughness"].default_value = 0.58
    nt.links.new(tc.outputs["Object"], n_micro.inputs["Vector"])

    crema_ramp = nt.nodes.new("ShaderNodeValToRGB")
    e0 = crema_ramp.color_ramp.elements[0]
    e0.position = 0.0
    e0.color = hex_rgba("#52260C")
    e1 = crema_ramp.color_ramp.elements.new(0.45)
    e1.color = hex_rgba("#8F4A1B")
    e2 = crema_ramp.color_ramp.elements[1]
    e2.position = 1.0
    e2.color = hex_rgba("#BE7230")
    nt.links.new(sep.outputs["Blue"], crema_ramp.inputs["Fac"])

    # Warm cream milk foam edge transition (rich caramel crema -> crisp steamed milk)
    foam_mix = nt.nodes.new("ShaderNodeMix")
    foam_mix.data_type = "RGBA"
    foam_mix.inputs["B"].default_value = hex_rgba("#FFFDF8")
    nt.links.new(eff_foam.outputs["Value"], foam_mix.inputs["Factor"])
    nt.links.new(crema_ramp.outputs["Color"], foam_mix.inputs["A"])

    # Roughness: velvety matte-satin micro-foam so caramel crema never washes out in glare
    r_map = nt.nodes.new("ShaderNodeMapRange")
    r_map.inputs["From Min"].default_value = 0.0
    r_map.inputs["From Max"].default_value = 1.0
    r_map.inputs["To Min"].default_value = 0.48
    r_map.inputs["To Max"].default_value = 0.56
    r_map.clamp = True
    nt.links.new(eff_foam.outputs["Value"], r_map.inputs["Value"])

    # Subtle height bump: milk foam floats gently proud + tiny micro-foam texture
    b_add = nt.nodes.new("ShaderNodeMath")
    b_add.operation = "MULTIPLY_ADD"
    b_add.inputs[1].default_value = 0.85
    nt.links.new(eff_foam.outputs["Value"], b_add.inputs[0])
    micro_mul = nt.nodes.new("ShaderNodeMath")
    micro_mul.operation = "MULTIPLY"
    micro_mul.inputs[1].default_value = 0.15
    nt.links.new(n_micro.outputs["Fac"], micro_mul.inputs[0])
    nt.links.new(micro_mul.outputs["Value"], b_add.inputs[2])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.09
    bump.inputs["Distance"].default_value = 0.010
    nt.links.new(b_add.outputs["Value"], bump.inputs["Height"])

    bsdf.inputs["Specular IOR Level"].default_value = 0.22
    bsdf.inputs["Coat Weight"].default_value = 0.08
    bsdf.inputs["Coat Roughness"].default_value = 0.28
    bsdf.inputs["Subsurface Weight"].default_value = 0.04
    bsdf.inputs["Subsurface Scale"].default_value = 0.02
    bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.72, 0.40)

    nt.links.new(foam_mix.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat, pour_val


def make_steam_material(name="SteamMat", base_alpha=0.50):
    """Soft, translucent, dual-mode (light & dark legible) stylized 3D steam.
    Uses smooth vertical fade + LayerWeight facing softness so edges dissolve
    like silky warm vapor with zero hard outlines."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    # Warm cream lit mist with slightly richer latte-taupe body so thicker steam reads
    # clearly on BOTH light newsprint/milk-foam (#FAF8F4 / #F4F1EC) and dark roast (#2E2C28)!
    bsdf.inputs["Base Color"].default_value = hex_rgba("#DBD0C2")
    bsdf.inputs["Roughness"].default_value = 0.72
    bsdf.inputs["Specular IOR Level"].default_value = 0.12
    bsdf.inputs["Emission Color"].default_value = hex_rgba("#FFF6EA")
    bsdf.inputs["Emission Strength"].default_value = 0.20

    uv = nt.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "UVMap"
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(uv.outputs["UV"], sep.inputs["Vector"])
    # X = height s in [0..1] along plume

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

    # Soft silhouette feathering using Layer Weight (fuller plume core, dissolved edges)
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

    # Global opacity node (animated during arrival fade-in)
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


def revolve_profile(name, profile_rz, segs=88, mat=None, close_loop=True):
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
        (0.84,  0.000),  # grounded soft foot ring
        (0.95,  0.012),
        (1.12,  0.048),
        (1.28,  0.105),
        (1.41,  0.175),
        (1.485, 0.242),
        (1.505, 0.285),  # plush thick rounded outer edge
        (1.490, 0.328),
        (1.448, 0.352),  # soft lip crest
        (1.385, 0.346),
        (1.275, 0.295),
        (1.115, 0.220),
        (0.925, 0.158),
        (0.745, 0.125),  # gentle inner well shoulder
        (0.640, 0.104),
        (0.560, 0.094),
        (0.320, 0.092),
        (0.0,   0.092),
    ]
    return revolve_profile("Saucer", profile, segs=96, mat=mat, close_loop=False)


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
        (1.016, 1.192),  # outer curve into rounded lip
        (0.992, 1.228),
        (0.960, 1.240),  # plush rounded rim crest (~0.095 thick!)
        (0.926, 1.226),
        (0.906, 1.188),
        (0.902, 1.125),  # inner wall above coffee surface
        (0.896, 1.035),
        (0.875, 0.900),
        (0.0,   0.860),
    ]
    return revolve_profile("Cup", profile, segs=96, mat=mat, close_loop=False)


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
    # Embed ends softly inside cup wall so attachment is seamless
    p0 = Vector((0.92, 0.0, 1.02))
    p1 = Vector((1.56, 0.0, 1.18))
    p2 = Vector((1.58, 0.0, 0.56))
    p3 = Vector((0.84, 0.0, 0.44))

    steps = 36
    segs = 24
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

        # Gentle flare where the handle joins the cup body + plush chunky grip
        flare = 1.0 + 0.34 * (math.exp(-((t) / 0.14) ** 2) + math.exp(-((1.0 - t) / 0.14) ** 2))
        rx = 0.092 * (0.94 + 0.12 * math.sin(t * math.pi)) * flare   # radial thickness
        ry = 0.122 * (0.94 + 0.14 * math.sin(t * math.pi)) * flare   # vertical-ish strap width

        row = []
        for j in range(segs):
            a = 2.0 * math.pi * j / segs
            ca = math.cos(a)
            sa = math.sin(a)
            # Slightly squircle cross-section for chunky ergonomic ceramic feel
            sq_x = math.copysign(abs(ca) ** 0.86, ca) * rx
            sq_y = math.copysign(abs(sa) ** 0.86, sa) * ry
            pos = c + normal * sq_x + side * sq_y
            row.append(bm.verts.new(pos))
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
    # Turn slightly forward-right so the open handle loop reads clearly from front camera
    obj.rotation_euler = Euler((0.0, 0.0, math.radians(-10.0)), "XYZ")
    return obj


def build_coffee_surface(mat):
    """High-res disc inside the cup with meniscus hugging the inner ceramic wall."""
    mesh = bpy.data.meshes.new("CoffeeMesh")
    obj = bpy.data.objects.new("CoffeeSurface", mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    n_rings = 28
    n_segs = 80
    radius = 0.918
    base_z = 1.118

    center_v = bm.verts.new((0.0, 0.0, base_z + 0.012))
    rings = []
    for i in range(1, n_rings + 1):
        rr = i / n_rings
        r = rr * radius
        # Soft central foam pillow + slight concave meniscus hugging rim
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

    # Center fan: ensure consistent +Z normal so zero pinhole artifact appears at (0, 0)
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

    # Save rest vertex Z coordinates so arrival can add a gentle radial pour ripple
    rest_coords = [(v.co.x, v.co.y, v.co.z) for v in mesh.vertices]
    return obj, rest_coords


def build_steam_plume(name, mat, n_len=36, n_seg=14):
    """Create a smooth parametric 3D rising steam ribbon-tube whose vertices are
    updated per frame with an exact periodic upward traveling wave."""
    mesh = bpy.data.meshes.new(name + "Mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.visible_shadow = False

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    rings = []
    for i in range(n_len + 1):
        s = i / n_len
        row = []
        for j in range(n_seg):
            row.append(bm.verts.new((0.0, 0.0, 1.1 + s)))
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


def update_steam_plume(plume_info, spec, phase_t):
    """Update steam plume geometry for periodic normalized phase_t (period = 1.0).
    At phase_t = 0.0 and phase_t = 1.0, every single vertex is mathematically identical."""
    obj, n_len, n_seg = plume_info
    mesh = obj.data
    x0, y0, z0, height, base_r, amp_x, amp_y, waves, phi, drift_x = spec

    centers = []
    for i in range(n_len + 1):
        s = i / n_len
        env = math.sin(s * math.pi * 0.92) * (0.28 + 0.72 * s)
        ang = 2.0 * math.pi * (waves * s - phase_t) + phi
        ang2 = 2.0 * math.pi * (waves * 1.5 * s - phase_t) + phi * 1.7
        cx = x0 + drift_x * (s ** 1.3) + amp_x * env * math.sin(ang) + 0.022 * env * math.cos(ang2)
        cy = y0 + amp_y * env * math.cos(ang)
        cz = z0 + height * s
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

        # Silky ribbon-oval plume that swells gracefully mid-rise and tapers softly at tip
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
            p = c + ax * (math.cos(a) * rx) + ay * (math.sin(a) * ry)
            verts[idx].co = p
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
    """Noise-free, zero-edge-clipping soft circular contact shadow card under saucer."""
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


def build_scene():
    clear_scene()
    scene = bpy.context.scene
    build_world(scene)

    shadow_card, shadow_op, shadow_base = build_disc_shadow_card(
        "ContactShadow", core_r=0.96, pad=0.96, base_alpha=0.34,
    )

    rosetta_img = build_rosetta_image(res=420)
    ceramic_mat = make_ceramic_material("CeramicMat")
    coffee_mat, pour_val = make_coffee_material(rosetta_img)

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
    coffee.rotation_euler = Euler((0.0, 0.0, math.radians(-4.0)), "XYZ")

    # 3 graceful stylized curling steam plumes rising cleanly from behind the crowning heart
    # (slightly thicker & more opaque so steam reads clearly on the light newsprint theme)
    # (x0, y0, z0, height, base_r, amp_x, amp_y, waves, phi, drift_x)
    steam_specs = [
        ("SteamMain",  (-0.04,  0.22, 1.25, 1.24, 0.118, 0.17, 0.05, 1.15, 0.3,  0.07), 0.68),
        ("SteamLeft",  (-0.34,  0.16, 1.24, 0.98, 0.092, 0.13, 0.05, 1.10, 2.3, -0.05), 0.56),
        ("SteamRight", ( 0.28,  0.20, 1.25, 1.02, 0.088, 0.13, 0.05, 1.20, 4.4,  0.09), 0.54),
    ]
    steams = []
    for sname, spec, alpha in steam_specs:
        smat, op_val = make_steam_material(sname + "Mat", base_alpha=alpha)
        pinfo = build_steam_plume(sname, smat)
        pinfo[0].parent = rig
        steams.append((pinfo, spec, op_val, alpha))

    # Camera: soft telephoto elevated 3/4 view (~38 deg) so rosetta & steam BOTH shine cleanly
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens = 74.0
    cam_data.sensor_width = 36.0
    cam = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam_target = Vector((0.08, 0.0, 0.96))
    cam.location = Vector((0.08, -6.18, 4.86))
    cam.rotation_euler = (cam_target - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    # Soft studio lighting matching the sprout icon family
    add_area_light(
        "KeyLight",
        location=(-3.8, -3.1, 5.3),
        target=(0.0, 0.0, 0.85),
        energy=510.0,
        color_hex="#FFF8EC",
        size_x=3.1,
        shape="DISK",
    )
    add_area_light(
        "FillLight",
        location=(4.3, -2.2, 2.7),
        target=(0.1, 0.0, 0.72),
        energy=135.0,
        color_hex="#F0F4FC",
        size_x=3.9,
        shape="DISK",
    )
    add_area_light(
        "RimLight",
        location=(1.2, 4.2, 3.7),
        target=(0.0, 0.0, 1.15),
        energy=240.0,
        color_hex="#FFF0DA",
        size_x=3.4,
        shape="DISK",
    )
    add_area_light(
        "RimLeft",
        location=(-4.2, 1.8, 1.6),
        target=(0.0, 0.0, 0.55),
        energy=95.0,
        color_hex="#FFE5C4",
        size_x=2.5,
        shape="DISK",
    )
    # Animated studio glaze strip light sweeping smoothly across cup belly & saucer rim
    glaze_light = add_area_light(
        "GlazeLight",
        location=(-3.6, -3.5, 2.5),
        target=(0.0, 0.0, 0.68),
        energy=0.0,
        color_hex="#FFFFFF",
        size_x=0.48,
        size_y=2.9,
        shape="RECTANGLE",
    )
    glaze_light.visible_diffuse = False
    glaze_light.visible_shadow = False

    return {
        "scene": scene,
        "rig": rig,
        "cup_group": cup_group,
        "coffee": coffee,
        "coffee_rest": coffee_rest,
        "pour_val": pour_val,
        "steams": steams,
        "glaze_light": glaze_light,
        "shadow_card": shadow_card,
        "shadow_op": shadow_op,
        "shadow_base": shadow_base,
    }


def apply_coffee_ripple(handles, amp, phase):
    mesh = handles["coffee"].data
    rest = handles["coffee_rest"]
    verts = mesh.vertices
    if amp <= 1e-6:
        for i, (rx, ry, rz) in enumerate(rest):
            verts[i].co.z = rz
    else:
        for i, (rx, ry, rz) in enumerate(rest):
            r = math.sqrt(rx * rx + ry * ry)
            env = (1.0 - smoothstep(0.0, 0.90, r)) * smoothstep(0.0, 0.06, r)
            verts[i].co.z = rz + amp * env * math.sin(r * 19.0 - phase)
    mesh.update()


def apply_loop_pose(handles, t):
    """Seamless periodic loop pose for normalized t in [0, 1)."""
    theta = 2.0 * math.pi * t
    one_minus_cos = 0.5 * (1.0 - math.cos(theta))

    # Full crisp rosetta art visible
    handles["pour_val"].outputs[0].default_value = 1.25
    apply_coffee_ripple(handles, 0.0, 0.0)

    # Very calm, subtle warm settle/breathe on the saucer + cup
    rig = handles["rig"]
    rig.location = Vector((0.0, 0.0, 0.014 * one_minus_cos))
    rig.rotation_euler = Euler((0.0, math.radians(0.55 * math.sin(theta)), 0.0), "XYZ")
    handles["cup_group"].location = Vector((0.0, 0.0, 0.0))
    handles["cup_group"].rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")

    # Seamless upward-curling steam waves (exactly 1 full wave cycle per loop!)
    for pinfo, spec, op_val, base_alpha in handles["steams"]:
        update_steam_plume(pinfo, spec, t)
        # Subtle organic breathing of vapor density, strictly periodic
        op_val.outputs[0].default_value = base_alpha * (0.93 + 0.07 * math.cos(theta + spec[8]))

    # Soft studio highlight strip gliding smoothly across the ceramic glaze
    glaze = handles["glaze_light"]
    ang = -1.05 + 2.10 * t
    dist = 4.6
    glaze.location = Vector((math.sin(ang) * dist, -math.cos(ang) * dist, 2.55 + 0.45 * math.sin(math.pi * t)))
    glaze.rotation_euler = (Vector((0.0, 0.0, 0.72)) - glaze.location).to_track_quat("-Z", "Y").to_euler()
    # Smooth intensity bell peaking cleanly across the front cup belly, 0 at seam
    glaze.data.energy = 1150.0 * (math.sin(math.pi * t) ** 1.75)


def apply_arrival_pose(handles, u):
    """Arrival animation pose for u in [0, 1]: rosetta pours in across warm crema,
    with a gentle foam ripple and warm steam waking smoothly into loop frame 0."""
    # Pour progresses smoothly from pure crema (-0.06) to full crisp rosetta (1.25)
    pour_u = smoothstep(0.06, 0.90, u)
    handles["pour_val"].outputs[0].default_value = -0.06 + 1.31 * pour_u

    # Subtle cozy coffee swirl/ripple while milk pours in, settling to 0 by u = 0.94
    rip_env = math.sin(math.pi * clamp((u - 0.06) / 0.86)) ** 1.6
    apply_coffee_ripple(handles, 0.014 * rip_env, u * 16.0)

    # Gentle tiny welcoming rock as the fresh cup settles
    settle = (1.0 - smoothstep(0.0, 0.55, u))
    rig = handles["rig"]
    rig.location = Vector((0.0, 0.0, 0.025 * (settle ** 2)))
    rig.rotation_euler = Euler((0.0, math.radians(-1.8 * math.sin(u * math.pi * 2.0) * settle), 0.0), "XYZ")
    handles["cup_group"].location = Vector((0.0, 0.0, 0.0))
    # Tiny gentle swirl rotation on coffee surface settling straight to -4 deg
    handles["coffee"].rotation_euler = Euler((0.0, 0.0, math.radians(-4.0 + 7.5 * (1.0 - ease_out_cubic(clamp(u / 0.88))))), "XYZ")

    # Steam drifts at the EXACT same upward speed as the loop (-0.25 -> 0.0 mod 1)
    # so phase_t hits 0.0 seamlessly at u = 1.0 with continuous velocity!
    loop_ratio = ARRIVAL_FRAMES / float(LOOP_FRAMES)  # 30 / 120 = 0.25
    steam_phase = (u - 1.0) * loop_ratio
    steam_wake = smoothstep(0.42, 0.96, u)
    for pinfo, spec, op_val, base_alpha in handles["steams"]:
        update_steam_plume(pinfo, spec, steam_phase)
        target_at_zero = base_alpha * (0.93 + 0.07 * math.cos(spec[8]))
        op_val.outputs[0].default_value = target_at_zero * steam_wake

    # Soft welcoming glaze sheen fading to 0 at seam u = 1.0
    glaze = handles["glaze_light"]
    ang = -0.85 + 0.70 * u
    dist = 4.6
    glaze.location = Vector((math.sin(ang) * dist, -math.cos(ang) * dist, 2.7))
    glaze.rotation_euler = (Vector((0.0, 0.0, 0.72)) - glaze.location).to_track_quat("-Z", "Y").to_euler()
    glaze.data.energy = 150.0 * math.exp(-((u - 0.52) / 0.22) ** 2) * (1.0 - smoothstep(0.80, 1.0, u))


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
        render_frame(scene, os.path.join(args.out, "latte-beauty-rest.png"))
        apply_loop_pose(handles, 0.45)
        render_frame(scene, os.path.join(args.out, "latte-beauty-glaze.png"))
        apply_arrival_pose(handles, 0.48)
        render_frame(scene, os.path.join(args.out, "latte-beauty-arrival-mid.png"))
        apply_arrival_pose(handles, 0.20)
        render_frame(scene, os.path.join(args.out, "latte-beauty-arrival-early.png"))
        return

    configure_render(scene, args.size, args.samples)

    if args.mode in ("still", "all"):
        apply_loop_pose(handles, 0.0)
        render_frame(scene, os.path.join(args.out, "latte-still.png"))

    if args.mode in ("arrival", "all"):
        arr_dir = os.path.join(args.out, "latte-arrival")
        os.makedirs(arr_dir, exist_ok=True)
        for i in range(ARRIVAL_FRAMES):
            u = i / float(ARRIVAL_FRAMES)
            apply_arrival_pose(handles, u)
            render_frame(scene, os.path.join(arr_dir, f"frame_{i:03d}.png"))

    if args.mode in ("loop", "all"):
        loop_dir = os.path.join(args.out, "latte-loop")
        os.makedirs(loop_dir, exist_ok=True)
        handles["coffee"].rotation_euler = Euler((0.0, 0.0, math.radians(-4.0)), "XYZ")
        for i in range(LOOP_FRAMES):
            t = i / float(LOOP_FRAMES)
            apply_loop_pose(handles, t)
            render_frame(scene, os.path.join(loop_dir, f"frame_{i:03d}.png"))


if __name__ == "__main__":
    main()
