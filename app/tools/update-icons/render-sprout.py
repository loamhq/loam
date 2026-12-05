#!/usr/bin/env python3
"""Headless Blender 4.x script to model, shade, and render Loam's default
3D update icon: a plump green two-leaf sprout emerging from a soft rounded
block of crumbly loam soil.

Usage:
  blender --background --factory-startup -t 3 --python render-sprout.py -- \
    --out /path/to/out [--mode beauty|all|arrival|loop|still] [--size 180] [--samples 96]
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
    parser.add_argument("--samples", type=int, default=96)
    parser.add_argument("--beauty-samples", type=int, default=160)
    return parser.parse_args(argv)


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def smoothstep(e0, e1, x):
    t = clamp((x - e0) / (e1 - e0))
    return t * t * (3.0 - 2.0 * t)


def ease_out_cubic(t):
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_out_back(t, s=1.45):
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
    scene.cycles.filter_width = 1.65

    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 15

    scene.render.use_persistent_data = True
    scene.view_settings.view_transform = "AgX"
    for look_name in ("AgX - Punchy", "AgX - High Contrast", "AgX - Medium High Contrast", "None"):
        try:
            scene.view_settings.look = look_name
            break
        except TypeError:
            continue
    scene.view_settings.exposure = -0.05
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
    ramp.color_ramp.elements[0].color = hex_rgba("#C8BEB2")
    ramp.color_ramp.elements[1].position = 1.0
    ramp.color_ramp.elements[1].color = hex_rgba("#F5F0E8")

    bg.inputs["Strength"].default_value = 0.24

    nt.links.new(tex_coord.outputs["Generated"], sep.inputs["Vector"])
    nt.links.new(sep.outputs["Z"], map_r.inputs["Value"])
    nt.links.new(map_r.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


def make_loam_material(name="LoamMat", shade_shift=1.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tex_coord.outputs["Object"], sep.inputs["Vector"])

    # Height mask: slightly warmer/drier chestnut loam on top, rich dark espresso soil on sides
    h_map = nt.nodes.new("ShaderNodeMapRange")
    h_map.inputs["From Min"].default_value = 0.28
    h_map.inputs["From Max"].default_value = 0.96
    h_map.clamp = True
    nt.links.new(sep.outputs["Z"], h_map.inputs["Value"])

    # Fast ambient occlusion to deepen soil crevices and the planting dimple
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 2
    ao.inputs["Distance"].default_value = 0.36
    ao_pow = nt.nodes.new("ShaderNodeMath")
    ao_pow.operation = "POWER"
    ao_pow.inputs[1].default_value = 1.85
    nt.links.new(ao.outputs["AO"], ao_pow.inputs[0])

    # Macro soil patch variation
    n_macro = nt.nodes.new("ShaderNodeTexNoise")
    n_macro.inputs["Scale"].default_value = 3.2
    n_macro.inputs["Detail"].default_value = 6.0
    n_macro.inputs["Roughness"].default_value = 0.62
    nt.links.new(tex_coord.outputs["Object"], n_macro.inputs["Vector"])

    # Medium clod grain
    n_med = nt.nodes.new("ShaderNodeTexNoise")
    n_med.inputs["Scale"].default_value = 12.5
    n_med.inputs["Detail"].default_value = 7.0
    n_med.inputs["Roughness"].default_value = 0.68
    nt.links.new(tex_coord.outputs["Object"], n_med.inputs["Vector"])

    # Fine crumbly pores (Voronoi F1)
    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.feature = "SMOOTH_F1"
    vor.inputs["Scale"].default_value = 20.0
    vor.inputs["Smoothness"].default_value = 0.45
    nt.links.new(tex_coord.outputs["Object"], vor.inputs["Vector"])

    # Rich dark fertile chocolate-loam palette matching sprout-look-1.jpg
    mix_side_top = nt.nodes.new("ShaderNodeMix")
    mix_side_top.data_type = "RGBA"
    side_col = tuple(c * shade_shift for c in hex_rgba("#351D10")[:3]) + (1.0,)
    top_col = tuple(c * shade_shift for c in hex_rgba("#64381D")[:3]) + (1.0,)
    mix_side_top.inputs["A"].default_value = side_col
    mix_side_top.inputs["B"].default_value = top_col
    nt.links.new(h_map.outputs["Result"], mix_side_top.inputs["Factor"])

    # Warm sunlit chestnut ridge variation
    mix_patch = nt.nodes.new("ShaderNodeMix")
    mix_patch.data_type = "RGBA"
    warm_col = tuple(c * shade_shift for c in hex_rgba("#7E4926")[:3]) + (1.0,)
    mix_patch.inputs["B"].default_value = warm_col
    patch_fac = nt.nodes.new("ShaderNodeMapRange")
    patch_fac.inputs["From Min"].default_value = 0.36
    patch_fac.inputs["From Max"].default_value = 0.78
    patch_fac.inputs["To Min"].default_value = 0.0
    patch_fac.inputs["To Max"].default_value = 0.48
    patch_fac.clamp = True
    nt.links.new(n_macro.outputs["Fac"], patch_fac.inputs["Value"])
    nt.links.new(patch_fac.outputs["Result"], mix_patch.inputs["Factor"])
    nt.links.new(mix_side_top.outputs["Result"], mix_patch.inputs["A"])

    # Multiply with rich dark-espresso AO in crevices & dimple
    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    crevice_col = tuple(c * shade_shift for c in hex_rgba("#120804")[:3]) + (1.0,)
    mix_ao.inputs["A"].default_value = crevice_col
    nt.links.new(ao_pow.outputs["Value"], mix_ao.inputs["Factor"])
    nt.links.new(mix_patch.outputs["Result"], mix_ao.inputs["B"])

    # Fine grain brightness variation
    mix_grain = nt.nodes.new("ShaderNodeMix")
    mix_grain.data_type = "RGBA"
    mix_grain.blend_type = "MULTIPLY"
    mix_grain.inputs["Factor"].default_value = 0.28
    nt.links.new(mix_ao.outputs["Result"], mix_grain.inputs["A"])
    nt.links.new(n_med.outputs["Fac"], mix_grain.inputs["B"])

    # Roughness: warm matte-velvet loam (0.76 on dry top bumps, 0.95 in crevices)
    r_map = nt.nodes.new("ShaderNodeMapRange")
    r_map.inputs["From Min"].default_value = 0.2
    r_map.inputs["From Max"].default_value = 0.9
    r_map.inputs["To Min"].default_value = 0.95
    r_map.inputs["To Max"].default_value = 0.76
    r_map.clamp = True
    nt.links.new(n_med.outputs["Fac"], r_map.inputs["Value"])

    # Multi-scale bump
    bump_mix = nt.nodes.new("ShaderNodeMath")
    bump_mix.operation = "MULTIPLY_ADD"
    bump_mix.inputs[1].default_value = 0.62
    nt.links.new(n_med.outputs["Fac"], bump_mix.inputs[0])

    vor_mul = nt.nodes.new("ShaderNodeMath")
    vor_mul.operation = "MULTIPLY"
    vor_mul.inputs[1].default_value = 0.38
    nt.links.new(vor.outputs["Distance"], vor_mul.inputs[0])
    nt.links.new(vor_mul.outputs["Value"], bump_mix.inputs[2])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.48
    bump.inputs["Distance"].default_value = 0.035
    nt.links.new(bump_mix.outputs["Value"], bump.inputs["Height"])

    bsdf.inputs["Specular IOR Level"].default_value = 0.22
    bsdf.inputs["Subsurface Weight"].default_value = 0.03
    bsdf.inputs["Subsurface Scale"].default_value = 0.025
    bsdf.inputs["Subsurface Radius"].default_value = (0.85, 0.38, 0.14)
    bsdf.inputs["Sheen Weight"].default_value = 0.09
    bsdf.inputs["Sheen Roughness"].default_value = 0.65
    bsdf.inputs["Sheen Tint"].default_value = hex_rgba("#A8734A")

    nt.links.new(mix_grain.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_leaf_material(name="LeafMat"):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    uv = nt.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "UVMap"
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(uv.outputs["UV"], sep.inputs["Vector"])
    # u (X): 0 at stem/base -> 1 at leaf tip
    # v (Y): 0 at central midrib -> 1 at outer leaf edge

    # Rich, juicy, saturated vibrant green gradient (resists AgX highlight washout!)
    tip_ramp = nt.nodes.new("ShaderNodeValToRGB")
    el0 = tip_ramp.color_ramp.elements[0]
    el0.position = 0.0
    el0.color = hex_rgba("#125A0E")
    el1 = tip_ramp.color_ramp.elements.new(0.32)
    el1.color = hex_rgba("#279B18")
    el2 = tip_ramp.color_ramp.elements.new(0.75)
    el2.color = hex_rgba("#52CC22")
    el3 = tip_ramp.color_ramp.elements[1]
    el3.position = 1.0
    el3.color = hex_rgba("#8AE632")
    nt.links.new(sep.outputs["X"], tip_ramp.inputs["Fac"])

    # Soft luminous chartreuse-yellow midrib highlight matching sprout-look-1.jpg
    vein_map = nt.nodes.new("ShaderNodeMapRange")
    vein_map.inputs["From Min"].default_value = 0.0
    vein_map.inputs["From Max"].default_value = 0.36
    vein_map.inputs["To Min"].default_value = 0.56
    vein_map.inputs["To Max"].default_value = 0.0
    vein_map.interpolation_type = "SMOOTHSTEP"
    vein_map.clamp = True
    nt.links.new(sep.outputs["Y"], vein_map.inputs["Value"])

    base_fade = nt.nodes.new("ShaderNodeMapRange")
    base_fade.inputs["From Min"].default_value = 0.08
    base_fade.inputs["From Max"].default_value = 0.24
    base_fade.clamp = True
    nt.links.new(sep.outputs["X"], base_fade.inputs["Value"])

    tip_fade = nt.nodes.new("ShaderNodeMapRange")
    tip_fade.inputs["From Min"].default_value = 0.78
    tip_fade.inputs["From Max"].default_value = 0.99
    tip_fade.inputs["To Min"].default_value = 1.0
    tip_fade.inputs["To Max"].default_value = 0.20
    tip_fade.clamp = True
    nt.links.new(sep.outputs["X"], tip_fade.inputs["Value"])

    v_mul1 = nt.nodes.new("ShaderNodeMath")
    v_mul1.operation = "MULTIPLY"
    nt.links.new(vein_map.outputs["Result"], v_mul1.inputs[0])
    nt.links.new(base_fade.outputs["Result"], v_mul1.inputs[1])

    v_mul2 = nt.nodes.new("ShaderNodeMath")
    v_mul2.operation = "MULTIPLY"
    nt.links.new(v_mul1.outputs["Value"], v_mul2.inputs[0])
    nt.links.new(tip_fade.outputs["Result"], v_mul2.inputs[1])

    mix_vein = nt.nodes.new("ShaderNodeMix")
    mix_vein.data_type = "RGBA"
    mix_vein.inputs["B"].default_value = hex_rgba("#C8F454")
    nt.links.new(v_mul2.outputs["Value"], mix_vein.inputs["Factor"])
    nt.links.new(tip_ramp.outputs["Color"], mix_vein.inputs["A"])

    # Barely-there organic bump so leaves feel silky & botanical
    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    n_fine = nt.nodes.new("ShaderNodeTexNoise")
    n_fine.inputs["Scale"].default_value = 24.0
    n_fine.inputs["Detail"].default_value = 2.0
    nt.links.new(tex_coord.outputs["Object"], n_fine.inputs["Vector"])

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.006
    bump.inputs["Distance"].default_value = 0.004
    nt.links.new(n_fine.outputs["Fac"], bump.inputs["Height"])

    bsdf.inputs["Roughness"].default_value = 0.25
    bsdf.inputs["Specular IOR Level"].default_value = 0.48
    bsdf.inputs["Coat Weight"].default_value = 0.34
    bsdf.inputs["Coat Roughness"].default_value = 0.14
    bsdf.inputs["Subsurface Weight"].default_value = 0.26
    bsdf.inputs["Subsurface Scale"].default_value = 0.048
    bsdf.inputs["Subsurface Radius"].default_value = (0.42, 1.0, 0.12)
    bsdf.inputs["Sheen Weight"].default_value = 0.05
    bsdf.inputs["Sheen Roughness"].default_value = 0.45

    nt.links.new(mix_vein.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def make_stem_material(name="StemMat"):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")

    uv = nt.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "UVMap"
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(uv.outputs["UV"], sep.inputs["Vector"])

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = hex_rgba("#0E4A0B")
    e_mid = ramp.color_ramp.elements.new(0.5)
    e_mid.color = hex_rgba("#218815")
    ramp.color_ramp.elements[1].position = 1.0
    ramp.color_ramp.elements[1].color = hex_rgba("#44BA24")
    nt.links.new(sep.outputs["X"], ramp.inputs["Fac"])

    bsdf.inputs["Roughness"].default_value = 0.36
    bsdf.inputs["Specular IOR Level"].default_value = 0.32
    bsdf.inputs["Coat Weight"].default_value = 0.08
    bsdf.inputs["Coat Roughness"].default_value = 0.28
    bsdf.inputs["Subsurface Weight"].default_value = 0.20
    bsdf.inputs["Subsurface Scale"].default_value = 0.04
    bsdf.inputs["Subsurface Radius"].default_value = (0.35, 1.0, 0.10)

    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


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


def build_loam_block(mat):
    """Build a soft, rounded pillowy cube of crumbly loam soil with a center
    planting dimple, seated cleanly on z = 0."""
    mesh = bpy.data.meshes.new("LoamBlockMesh")
    obj = bpy.data.objects.new("LoamBlock", mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    # Start from a densely subdivided cube mapped cleanly onto a rounded box
    bmesh.ops.create_cube(bm, size=2.0)
    bmesh.ops.subdivide_edges(
        bm,
        edges=bm.edges[:],
        cuts=24,
        use_grid_fill=True,
    )

    hx, hy, hz = 0.90, 0.90, 0.49
    r_xy = 0.31   # plush vertical corner radius
    r_z = 0.19    # soft top & bottom rim radius

    noise.seed_set(107)

    for v in bm.verts:
        # Project cube [-1, 1]^3 smoothly onto a rounded box
        px, py, pz = v.co.x, v.co.y, v.co.z
        # Stretch into box coordinates first with slightly fuller corners
        sx = px * hx
        sy = py * hy
        sz = pz * hz

        # Inner core box for SDF rounding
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
            # Blend slightly toward full rounded surface so corners are smooth
            nx, ny, nz = dx / dlen, dy / dlen, dz / dlen
            rx = cx + nx * r_xy
            ry = cy + ny * r_xy
            rz = cz + nz * r_z
        else:
            rx, ry, rz = sx, sy, sz

        # Shift so bottom sits near z = 0, top near z = 2 * hz = 0.98
        rz += hz

        # Slight cozy taper: top ~2% narrower and gently domed like soft earth
        top_w = smoothstep(0.18, 0.94, rz)
        side_w = smoothstep(0.04, 0.22, rz) * (1.0 - smoothstep(0.76, 0.96, rz))
        top_flat_w = smoothstep(0.76, 0.94, rz)
        edge_dist = max(abs(rx) / hx, abs(ry) / hy)
        interior_w = 1.0 - smoothstep(0.68, 0.98, edge_dist)

        # Gentle dome on top
        r_center = math.sqrt(rx * rx + ry * ry)
        dome = 0.045 * (1.0 - smoothstep(0.0, 0.95, r_center)) * top_flat_w

        # Sculpt organic crumbly undulations on top (resembling sprout-look-1.jpg)
        p_noise = Vector((rx * 2.25 + 1.4, ry * 2.25 - 0.8, rz * 2.1))
        macro_soil = fbm(p_noise, octaves=4, lacunarity=2.15, gain=0.52)
        ridge_soil = 1.0 - abs(noise.noise(Vector((rx * 4.1 - 2.2, ry * 4.1 + 1.7, rz * 3.0))))
        fine_soil = fbm(Vector((rx * 7.8, ry * 7.8, rz * 7.2)), octaves=3)

        top_disp = (macro_soil * 0.088 + (ridge_soil - 0.55) * 0.036 + fine_soil * 0.020) * top_flat_w
        # Softer organic hand-shaped variation along sides
        side_disp = (macro_soil * 0.028 + fine_soil * 0.011) * (0.35 + 0.65 * side_w)

        # Gentle planting dimple hugging the stem snugly + cozy soft soil lip around it
        dimple_r = 0.165
        dimple = -0.20 * (1.0 - smoothstep(0.03, dimple_r, r_center)) * top_flat_w
        lip = 0.034 * math.exp(-((r_center - 0.19) / 0.095) ** 2) * top_flat_w

        # Slight cozy shelf ridge toward the front-left / back-right for character
        if r_center > 1e-5:
            ux, uy = rx / r_center, ry / r_center
        else:
            ux, uy = 0.0, 0.0

        rx += ux * side_disp * (0.4 + 0.6 * (1.0 - interior_w))
        ry += uy * side_disp * (0.4 + 0.6 * (1.0 - interior_w))
        rz += dome + top_disp + dimple + lip

        # Flatten bottom pad gently so the block grounds softly on z = 0
        if rz < 0.03:
            rz = rz * 0.35
        if rz < 0.0:
            rz = 0.0

        v.co = Vector((rx, ry, rz))

    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj.data.materials.append(mat)
    return obj


def sample_loam_top_z(loam_obj, x, y):
    """Ray-cast straight down onto the loam block to seat crumbs accurately."""
    origin = Vector((x, y, 2.0))
    direction = Vector((0.0, 0.0, -1.0))
    ok, loc, _norm, _idx = loam_obj.ray_cast(origin, direction)
    return loc.z if ok else 0.96


def build_crumb(name, radius, scale_xyz, seed, mat):
    mesh = bpy.data.meshes.new(name + "Mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=3, radius=radius)
    noise.seed_set(seed)
    for v in bm.verts:
        n = fbm(v.co * (5.5 / max(radius, 0.01)) + Vector((seed * 1.7, seed * 0.9, 0.4)), octaves=3)
        v.co *= 1.0 + n * 0.28
        v.co.x *= scale_xyz[0]
        v.co.y *= scale_xyz[1]
        v.co.z *= scale_xyz[2]
        # Slightly flatten underside so pebble rests solidly
        if v.co.z < -radius * scale_xyz[2] * 0.45:
            v.co.z = -radius * scale_xyz[2] * 0.45 + (v.co.z + radius * scale_xyz[2] * 0.45) * 0.35
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj.data.materials.append(mat)
    return obj


def build_stem(mat):
    """Build a plump curved green seedling stem emerging from local z=0 up to
    the leaf fork around z=0.46, with a smooth little fork saddle."""
    mesh = bpy.data.meshes.new("StemMesh")
    obj = bpy.data.objects.new("Stem", mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    rings = 24
    segs = 20
    verts_grid = []
    for i in range(rings + 1):
        t = i / rings
        # Gentle lively curve leaning subtly toward back-left then upright
        cx = -0.028 * math.sin(t * math.pi * 0.9)
        cy = 0.015 * math.sin(t * math.pi)
        cz = t * 0.40
        # Slightly plump tapered stem widening subtly right at the Y-fork collar
        rad = 0.072 * (1.0 - 0.12 * t) + 0.015 * smoothstep(0.72, 1.0, t)
        rx = rad * (1.0 + 0.18 * smoothstep(0.78, 1.0, t))
        ry = rad * (1.0 - 0.08 * smoothstep(0.78, 1.0, t))
        row = []
        for j in range(segs):
            ang = 2.0 * math.pi * j / segs
            x = cx + math.cos(ang) * rx
            y = cy + math.sin(ang) * ry
            row.append(bm.verts.new((x, y, cz)))
        verts_grid.append((t, row))

    for i in range(rings):
        t0, r0 = verts_grid[i]
        t1, r1 = verts_grid[i + 1]
        for j in range(segs):
            jn = (j + 1) % segs
            f = bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
            u0, u1 = t0, t1
            v0, v1 = j / segs, (j + 1) / segs
            f.loops[0][uv_layer].uv = (u0, v0)
            f.loops[1][uv_layer].uv = (u0, v1)
            f.loops[2][uv_layer].uv = (u1, v1)
            f.loops[3][uv_layer].uv = (u1, v0)

    # Smooth spherical Y-fork collar so stem merges invisibly into both petioles
    top_center = bm.verts.new((-0.008, 0.0, 0.430))
    _, top_row = verts_grid[-1]
    for j in range(segs):
        jn = (j + 1) % segs
        f = bm.faces.new((top_row[j], top_row[jn], top_center))
        for loop in f.loops:
            loop[uv_layer].uv = (1.0, 0.0)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj.data.materials.append(mat)
    return obj


def build_leaf(name, length, max_width, thickness, arch, cup, mat):
    """Build a plush, pillowy, softly cupped cotyledon leaf extending along +X
    from its petiole origin at (0, 0, 0), with U = base->tip and V = midrib->edge."""
    mesh = bpy.data.meshes.new(name + "Mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    nu = 36   # along leaf length (base -> tip)
    nv = 24   # around leaf cross-section ellipse

    rings = []
    for i in range(1, nu):
        u = i / nu
        # Smooth C-inf plump rounded oval-teardrop cotyledon silhouette (zero shoulder kink)
        petiole = 0.064 * (1.0 - smoothstep(0.0, 0.18, u))
        blade = (math.sin(u * math.pi) ** 0.66) * (0.64 + 0.52 * (u ** 0.55) * (1.0 - 0.22 * u))
        half_w = max_width * 0.5 * blade * (0.26 + 0.74 * smoothstep(0.02, 0.22, u)) + petiole
        half_w = max(half_w, 0.016)

        # Thickness: chunky round petiole transitioning to soft cushioned blade
        blade_t = thickness * (0.62 + 0.48 * math.sin(u * math.pi)) * (1.0 - 0.36 * smoothstep(0.76, 1.0, u))
        pet_t = 0.060 * (1.0 - smoothstep(0.0, 0.17, u))
        half_t = max(blade_t, pet_t)

        # Centerline height along +X: rises gracefully, soft friendly arch toward tip
        cx = u * length
        cz = arch * math.sin(u * math.pi * 0.90) - 0.065 * (u ** 2.4) * length

        blade_mask = smoothstep(0.09, 0.26, u) * (1.0 - smoothstep(0.84, 1.0, u))

        row = []
        for j in range(nv):
            phi = 2.0 * math.pi * j / nv
            cp = math.cos(phi)  # -1..+1 across width
            sp = math.sin(phi)  # +1 top, -1 bottom
            abs_cp = abs(cp)

            y = cp * half_w

            # Pillowy cross-section (thick soft edges like Airbnb 3D icons)
            edge_fullness = math.copysign(abs(sp) ** 0.76, sp)
            z_local = edge_fullness * half_t * (1.0 - 0.22 * (abs_cp ** 2.1))

            # Gentle upward cupping across the leaf blade
            z_cup = cup * (abs_cp ** 1.85) * half_w * blade_mask
            z_local += z_cup

            # Iconic soft central midrib trough on top + gentle keel ridge underneath
            if sp > 0.0:
                mid_trough = -0.024 * math.exp(-((abs_cp) / 0.22) ** 2) * sp * blade_mask
                z_local += mid_trough
            else:
                mid_keel = -0.020 * math.exp(-((abs_cp) / 0.26) ** 2) * (-sp) * blade_mask
                z_local += mid_keel

            row.append((bm.verts.new((cx, y, cz + z_local)), abs_cp))
        rings.append((u, row))

    base_v = bm.verts.new((-0.02, 0.0, -0.01))
    tip_z = arch * math.sin(math.pi * 0.90) - 0.065 * length
    tip_v = bm.verts.new((length * 1.002, 0.0, tip_z))

    # Base cap fan
    u_first, r_first = rings[0]
    for j in range(nv):
        jn = (j + 1) % nv
        v0, ac0 = r_first[j]
        v1, ac1 = r_first[jn]
        f = bm.faces.new((base_v, v1, v0))
        f.loops[0][uv_layer].uv = (0.0, 0.0)
        f.loops[1][uv_layer].uv = (u_first, ac1)
        f.loops[2][uv_layer].uv = (u_first, ac0)

    # Body quads
    for i in range(len(rings) - 1):
        u0, r0 = rings[i]
        u1, r1 = rings[i + 1]
        for j in range(nv):
            jn = (j + 1) % nv
            a, aca = r0[j]
            b, acb = r0[jn]
            c, acc = r1[jn]
            d, acd = r1[j]
            f = bm.faces.new((a, b, c, d))
            f.loops[0][uv_layer].uv = (u0, aca)
            f.loops[1][uv_layer].uv = (u0, acb)
            f.loops[2][uv_layer].uv = (u1, acc)
            f.loops[3][uv_layer].uv = (u1, acd)

    # Tip cap fan
    u_last, r_last = rings[-1]
    for j in range(nv):
        jn = (j + 1) % nv
        v0, ac0 = r_last[j]
        v1, ac1 = r_last[jn]
        f = bm.faces.new((v0, v1, tip_v))
        f.loops[0][uv_layer].uv = (u_last, ac0)
        f.loops[1][uv_layer].uv = (u_last, ac1)
        f.loops[2][uv_layer].uv = (1.0, 0.0)

    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    set_smooth(mesh)
    obj.data.materials.append(mat)
    return obj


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


def build_contact_shadow_card(name, half_xy, corner_r, pad, yaw_rad, base_alpha=0.34):
    """Noise-free, zero-edge-clipping soft rounded-box contact shadow card on z=0.002."""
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
            # Tight rich contact core + broad soft feather reaching exact 0 before card rim
            core = math.exp(-(max(sd + 0.06, 0.0) / 0.16) ** 2) * 0.62
            soft = math.exp(-(max(sd + 0.02, 0.0) / 0.42) ** 2) * 0.48
            r_norm = max(abs(x), abs(y)) / span
            edge_fade = 1.0 - smoothstep(0.68, 0.98, r_norm)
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
    # Pure unlit dark warm-espresso shadow tint via Emission(strength=0) -> holds RGB with no noise
    diff = nt.nodes.new("ShaderNodeEmission")
    diff.inputs["Color"].default_value = hex_rgba("#1A0F08")
    diff.inputs["Strength"].default_value = 0.0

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
    nt.links.new(diff.outputs["Emission"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])

    bpy.ops.mesh.primitive_plane_add(size=span * 2.0, location=(0.11, 0.06, -0.002))
    card = bpy.context.active_object
    card.name = name
    card.rotation_euler = Euler((0.0, 0.0, yaw_rad), "XYZ")
    card.visible_shadow = False
    card.visible_diffuse = False
    card.visible_glossy = False
    card.data.materials.append(mat)
    return card, op_val, base_alpha


def build_scene():
    clear_scene()
    scene = bpy.context.scene
    build_world(scene)

    base_yaw = math.radians(-30.0)
    shadow_card, shadow_op, shadow_base = build_contact_shadow_card(
        "ContactShadow", half_xy=0.84, corner_r=0.29, pad=0.72, yaw_rad=base_yaw, base_alpha=0.34,
    )

    # Materials
    loam_mat = make_loam_material("LoamMat", shade_shift=1.0)
    crumb_mat_a = make_loam_material("CrumbMatA", shade_shift=0.88)
    crumb_mat_b = make_loam_material("CrumbMatB", shade_shift=1.14)
    leaf_mat = make_leaf_material("LeafMat")
    stem_mat = make_stem_material("StemMat")

    # Root rig for the whole loam block + sprout (rotated ~30 deg like sprout-look-1.jpg)
    rig = bpy.data.objects.new("SproutRig", None)
    bpy.context.collection.objects.link(rig)
    rig.rotation_euler = Euler((0.0, 0.0, base_yaw), "XYZ")

    # Soil block
    loam = build_loam_block(loam_mat)
    loam.parent = rig

    # 5 sculpted organic loam crumbs on top (iconic front-right trio + 2 dimple-rim crumbs)
    crumb_specs = [
        ("CrumbBigFR",   (0.41, -0.17), (0.31, -0.12), 0.100, (1.16, 0.96, 0.68), 0.085, 0.15, 0.56, (28, -36, 40), 201, crumb_mat_a),
        ("CrumbMedFR",   (0.22, -0.33), (0.15, -0.20), 0.072, (1.10, 0.92, 0.66), 0.115, 0.11, 0.49, (-42, 34, -50), 202, crumb_mat_b),
        ("CrumbTinyFR",  (0.45, -0.34), (0.42, -0.30), 0.046, (1.06, 0.95, 0.72), 0.048, 0.21, 0.58, (22, 18, -30), 203, crumb_mat_a),
        ("CrumbRimL",    (-0.27, -0.09), (-0.15, -0.05), 0.058, (1.12, 0.90, 0.68), 0.120, 0.13, 0.52, (48, 32, 65), 204, crumb_mat_b),
        ("CrumbBackR",   (0.26, 0.24), (0.17, 0.17), 0.052, (1.08, 0.94, 0.64), 0.088, 0.17, 0.54, (-30, -40, 35), 206, crumb_mat_b),
    ]
    crumbs = []
    bpy.context.view_layer.update()
    for name, (rx, ry), (sx, sy), rad, sc, hop, t0, t1, spin, seed, cmat in crumb_specs:
        c = build_crumb(name, rad, sc, seed, cmat)
        c.parent = rig
        rz = sample_loam_top_z(loam, rx, ry) + rad * sc[2] * 0.28
        sz = sample_loam_top_z(loam, sx, sy) + rad * sc[2] * 0.22
        rest_rot = (math.radians(seed % 19 - 9), math.radians((seed * 7) % 17 - 8), math.radians((seed * 37) % 360))
        crumbs.append({
            "obj": c,
            "rest": Vector((rx, ry, rz)),
            "start": Vector((sx, sy, sz)),
            "hop": hop,
            "t0": t0,
            "t1": t1,
            "spin": tuple(math.radians(a) for a in spin),
            "rest_rot": rest_rot,
        })

    # Stem root placed snug inside the center dimple of the loam block
    dimple_z = sample_loam_top_z(loam, 0.0, 0.0)
    stem_pivot = bpy.data.objects.new("StemPivot", None)
    bpy.context.collection.objects.link(stem_pivot)
    stem_pivot.parent = rig
    stem_base_z = dimple_z - 0.04
    stem_pivot.location = Vector((0.0, 0.0, stem_base_z))

    stem = build_stem(stem_mat)
    stem.parent = stem_pivot

    # Fork pivot tucked nicely into the stem top so petioles meet smoothly
    fork_pivot = bpy.data.objects.new("ForkPivot", None)
    bpy.context.collection.objects.link(fork_pivot)
    fork_pivot.parent = stem_pivot
    fork_pivot.location = Vector((-0.008, 0.0, 0.352))
    fork_pivot.rotation_euler = Euler((0.0, 0.0, -base_yaw), "XYZ")

    # Left leaf (full, plump, reaching up-left matching sprout-look-1.jpg)
    leaf_l_pivot = bpy.data.objects.new("LeafLeftPivot", None)
    bpy.context.collection.objects.link(leaf_l_pivot)
    leaf_l_pivot.parent = fork_pivot
    leaf_l_pivot.location = Vector((-0.004, 0.0, 0.016))
    leaf_l = build_leaf("LeafLeft", length=1.08, max_width=0.70, thickness=0.078, arch=0.15, cup=0.14, mat=leaf_mat)
    leaf_l.parent = leaf_l_pivot

    # Right leaf (plump, slightly lower, joyful friendly open V toward camera)
    leaf_r_pivot = bpy.data.objects.new("LeafRightPivot", None)
    bpy.context.collection.objects.link(leaf_r_pivot)
    leaf_r_pivot.parent = fork_pivot
    leaf_r_pivot.location = Vector((0.006, 0.0, 0.006))
    leaf_r = build_leaf("LeafRight", length=0.97, max_width=0.65, thickness=0.074, arch=0.14, cup=0.13, mat=leaf_mat)
    leaf_r.parent = leaf_r_pivot

    # Camera: soft telephoto 3/4 view with comfortable margins around soft contact shadow
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens = 72.0
    cam_data.sensor_width = 36.0
    cam = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam_target = Vector((0.02, 0.0, 0.80))
    cam.location = Vector((0.02, -5.45, 3.48))
    cam.rotation_euler = (cam_target - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    # Rich sculptural 3-point + dark-mode edge rim Airbnb studio lighting
    add_area_light(
        "KeyLight",
        location=(-3.6, -2.8, 5.1),
        target=(0.0, 0.0, 0.85),
        energy=500.0,
        color_hex="#FFF7E8",
        size_x=2.8,
        shape="DISK",
    )
    add_area_light(
        "FillLight",
        location=(4.0, -2.4, 2.5),
        target=(0.0, 0.0, 0.65),
        energy=120.0,
        color_hex="#EBF1FF",
        size_x=3.8,
        shape="DISK",
    )
    # Warm rim lights separate dark chocolate loam crisply on dark mode & backlight leaves
    add_area_light(
        "RimLightBack",
        location=(2.2, 3.8, 2.9),
        target=(0.0, 0.0, 0.62),
        energy=320.0,
        color_hex="#FFEDCC",
        size_x=3.0,
        shape="DISK",
    )
    add_area_light(
        "RimLightLeft",
        location=(-3.9, 1.7, 1.35),
        target=(0.0, 0.0, 0.45),
        energy=155.0,
        color_hex="#FFE2BD",
        size_x=2.4,
        shape="DISK",
    )
    # Animated glossy-only sheen light gliding smoothly across the waxy green leaves
    # (visible_diffuse = False ensures the matte loam soil block stays untouched!)
    sheen_light = add_area_light(
        "SheenLight",
        location=(-2.8, -2.6, 4.2),
        target=(0.0, 0.0, 1.32),
        energy=0.0,
        color_hex="#FFFEEB",
        size_x=1.15,
        shape="DISK",
    )
    sheen_light.visible_diffuse = False
    sheen_light.visible_shadow = False

    return {
        "scene": scene,
        "rig": rig,
        "base_yaw": base_yaw,
        "loam": loam,
        "crumbs": crumbs,
        "stem_pivot": stem_pivot,
        "stem_base_z": stem_base_z,
        "leaf_l_pivot": leaf_l_pivot,
        "leaf_r_pivot": leaf_r_pivot,
        "sheen_light": sheen_light,
        "shadow_card": shadow_card,
        "shadow_op": shadow_op,
        "shadow_base": shadow_base,
    }


# Rest leaf orientations (in camera-aligned ForkPivot space, +X right, +Y back, +Z up)
LEFT_REST_EUL = (math.radians(-24.0), math.radians(-38.0), math.radians(162.0))
RIGHT_REST_EUL = (math.radians(26.0), math.radians(-31.0), math.radians(14.0))


def apply_loop_pose(handles, t):
    """Apply seamless periodic loop pose for normalized t in [0, 1).
    At t = 0, offsets equal the exact neutral pose that arrival ends at."""
    theta = 2.0 * math.pi * t
    one_minus_cos = 0.5 * (1.0 - math.cos(theta))  # 0 at t=0, 1 at t=0.5, 0 at t=1

    # Soil block: calm gentle float/bob & microscopic organic rock
    rig = handles["rig"]
    bob = 0.042 * one_minus_cos
    rig.location = Vector((0.0, 0.0, bob))
    rig.scale = Vector((1.0, 1.0, 1.0))
    rig.rotation_euler = Euler((
        math.radians(0.85 * math.sin(theta)),
        math.radians(1.05 * math.sin(theta)),
        handles["base_yaw"] + math.radians(1.2 * math.sin(theta)),
    ), "XYZ")

    # Shadow softens slightly as soil block floats up
    sc = 1.0 - 0.04 * one_minus_cos
    handles["shadow_card"].scale = Vector((sc, sc, 1.0))
    handles["shadow_op"].outputs[0].default_value = handles["shadow_base"] * (1.0 - 0.14 * one_minus_cos)

    # Crumbs rest settled on the soil block
    for c in handles["crumbs"]:
        c["obj"].location = c["rest"].copy()
        c["obj"].rotation_euler = Euler(c["rest_rot"], "XYZ")

    # Stem gentle breeze sway (zero at t = 0)
    sp = handles["stem_pivot"]
    sp.location = Vector((0.0, 0.0, handles["stem_base_z"]))
    sp.scale = Vector((1.0, 1.0, 1.0))
    sway = math.sin(theta)
    sway2 = math.sin(2.0 * theta)
    sp.rotation_euler = Euler((
        math.radians(1.9 * sway2),
        math.radians(5.6 * sway),
        0.0,
    ), "XYZ")

    # Staggered secondary motion on the two plump leaves (shifted so t=0 is exact rest!)
    lag_l = math.sin(theta - 0.55) - math.sin(-0.55)
    lag_r = math.sin(theta - 1.05) - math.sin(-1.05)
    flutter_l = math.sin(2.0 * theta)
    flutter_r = math.sin(2.0 * theta - 0.6) - math.sin(-0.6)

    handles["leaf_l_pivot"].scale = Vector((1.0, 1.0, 1.0))
    handles["leaf_l_pivot"].rotation_euler = Euler((
        LEFT_REST_EUL[0] + math.radians(3.0 * lag_l),
        LEFT_REST_EUL[1] + math.radians(4.8 * lag_l + 1.3 * flutter_l),
        LEFT_REST_EUL[2] + math.radians(2.2 * sway),
    ), "XYZ")

    handles["leaf_r_pivot"].scale = Vector((1.0, 1.0, 1.0))
    handles["leaf_r_pivot"].rotation_euler = Euler((
        RIGHT_REST_EUL[0] - math.radians(2.6 * lag_r),
        RIGHT_REST_EUL[1] - math.radians(4.2 * lag_r + 1.2 * flutter_r),
        RIGHT_REST_EUL[2] - math.radians(2.0 * sway),
    ), "XYZ")

    # Soft glossy sheen light sweeping left-to-right across the leaves' coat layer
    sheen = handles["sheen_light"]
    sweep_x = -3.4 + 6.8 * t
    sweep_y = -3.4 + 0.6 * math.cos(theta)
    sweep_z = 3.9 + 0.7 * math.sin(theta)
    sheen.location = Vector((sweep_x, sweep_y, sweep_z))
    direction = Vector((0.0, 0.0, 1.32)) - sheen.location
    sheen.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    env = math.sin(math.pi * t) ** 1.8
    sheen.data.energy = 780.0 * env


def apply_arrival_pose(handles, u):
    """Apply arrival animation pose for u in [0, 1].
    At u = 1.0, matches apply_loop_pose(handles, 0.0) identically."""
    rig = handles["rig"]
    squash = math.exp(-((u - 0.16) / 0.11) ** 2) * 0.052
    pop = math.exp(-((u - 0.38) / 0.16) ** 2) * 0.034
    sz = 1.0 - squash + pop
    sxy = 1.0 / math.sqrt(sz)
    settle_fade = 1.0 - smoothstep(0.72, 0.96, u)
    sz = 1.0 + (sz - 1.0) * settle_fade
    sxy = 1.0 + (sxy - 1.0) * settle_fade
    lift = math.exp(-((u - 0.36) / 0.14) ** 2) * 0.040 * settle_fade
    rig.location = Vector((0.0, 0.0, lift))
    rig.scale = Vector((sxy, sxy, sz))
    rig.rotation_euler = Euler((0.0, 0.0, handles["base_yaw"]), "XYZ")

    sh_s = sxy * (1.0 - 0.05 * (lift / 0.04 if lift > 0 else 0.0))
    handles["shadow_card"].scale = Vector((sh_s, sh_s, 1.0))
    handles["shadow_op"].outputs[0].default_value = handles["shadow_base"] * (1.0 - 0.12 * (lift / 0.04 if lift > 0 else 0.0))

    # Soil crumbs shift, hop, and roll outward as the sprout pushes through
    for c in handles["crumbs"]:
        p = clamp((u - c["t0"]) / (c["t1"] - c["t0"]))
        pe = ease_out_cubic(p)
        pos = c["start"].lerp(c["rest"], pe)
        # Parabolic micro-hop + tiny second bounce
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

    # Seedling pushes up out of the planting dimple
    sp = handles["stem_pivot"]
    rise_raw = clamp((u - 0.08) / 0.56)
    rise = ease_out_back(rise_raw, s=1.18)
    # Hide deep inside dimple before emergence
    stem_scale = smoothstep(0.05, 0.28, u)
    stem_z_off = -0.34 * (1.0 - clamp(rise, 0.0, 1.15))
    # Subtle joyous wiggle as it pops up, damped to 0 at u = 1.0
    wiggle = math.sin(u * math.pi * 3.0) * (1.0 - smoothstep(0.55, 0.98, u)) * smoothstep(0.16, 0.38, u)
    sp.location = Vector((0.0, 0.0, handles["stem_base_z"] + stem_z_off))
    sp.scale = Vector((
        max(0.001, stem_scale * (1.0 - 0.10 * max(0.0, rise - 1.0))),
        max(0.001, stem_scale * (1.0 - 0.10 * max(0.0, rise - 1.0))),
        max(0.001, stem_scale * (0.35 + 0.65 * rise)),
    ))
    sp.rotation_euler = Euler((0.0, math.radians(4.8 * wiggle), 0.0), "XYZ")

    # Leaves rise folded tightly upright, then unfurl with staggered ease-out overshoot!
    ul = clamp((u - 0.22) / 0.64)
    ur = clamp((u - 0.28) / 0.64)
    open_l = ease_out_back(ul, s=1.32)
    open_r = ease_out_back(ur, s=1.32)
    # Exact settle to 1.0 at u = 1.0
    open_l = open_l + (1.0 - open_l) * smoothstep(0.88, 1.0, u)
    open_r = open_r + (1.0 - open_r) * smoothstep(0.90, 1.0, u)

    scale_l = max(0.001, smoothstep(0.14, 0.44, u) * (0.28 + 0.72 * clamp(open_l, 0.0, 1.08)))
    scale_r = max(0.001, smoothstep(0.18, 0.48, u) * (0.28 + 0.72 * clamp(open_r, 0.0, 1.08)))
    scale_l = scale_l + (1.0 - scale_l) * smoothstep(0.88, 1.0, u)
    scale_r = scale_r + (1.0 - scale_r) * smoothstep(0.90, 1.0, u)

    # Folded pose: pitched sharply upward (-86 deg around local Y lifts +X straight toward +Z!)
    fold_pitch = math.radians(-86.0)
    handles["leaf_l_pivot"].scale = Vector((scale_l, scale_l, scale_l))
    handles["leaf_l_pivot"].rotation_euler = Euler((
        LEFT_REST_EUL[0] * clamp(open_l, 0.0, 1.08),
        fold_pitch + (LEFT_REST_EUL[1] - fold_pitch) * open_l,
        LEFT_REST_EUL[2] + math.radians(14.0) * (1.0 - clamp(open_l, 0.0, 1.0)),
    ), "XYZ")

    handles["leaf_r_pivot"].scale = Vector((scale_r, scale_r, scale_r))
    handles["leaf_r_pivot"].rotation_euler = Euler((
        RIGHT_REST_EUL[0] * clamp(open_r, 0.0, 1.08),
        fold_pitch + (RIGHT_REST_EUL[1] - fold_pitch) * open_r,
        RIGHT_REST_EUL[2] - math.radians(14.0) * (1.0 - clamp(open_r, 0.0, 1.0)),
    ), "XYZ")

    # Gentle sunrise sheen as leaves finish unfurling, tapering to 0 at u = 1.0
    sheen = handles["sheen_light"]
    sheen.location = Vector((-1.8 + 2.4 * u, -3.1, 4.4))
    sheen.rotation_euler = (Vector((0.0, 0.0, 1.42)) - sheen.location).to_track_quat("-Z", "Y").to_euler()
    sheen.data.energy = 190.0 * math.exp(-((u - 0.68) / 0.18) ** 2) * (1.0 - smoothstep(0.85, 1.0, u))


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
        apply_arrival_pose(handles, 0.42)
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
