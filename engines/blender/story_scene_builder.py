"""Blender 4.5 LTS Stylized 2.5D/3D Cinematic Story Scene Builder & Shot Renderer.

Executed strictly inside Blender 4.5 LTS (`--background --factory-startup --disable-autoexec --python`)
reading a validated JSON shot spec (`shot_spec.json`). Zero arbitrary code execution.

Builds genuine 3D physical environments, articulated stylized characters (Ece Karahan with head/brows/
blinking eyelids/talking jaw visemes/arms/flashlight/headset), volumetric-style cinematic lighting,
animated props (spinning tape reels, ticking clocks, oscillating radio waveforms, snowstorm,
rotating crimson beacons, flashlight beam revealing Deniz's carved mark), and camera choreography.
"""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path
from typing import Any

import bpy
from mathutils import Euler, Vector


def _hex_rgba(hex_str: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    h = hex_str.strip().lstrip("#")
    r, g, b = int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0
    # sRGB to linear approximation for Blender Principled BSDF
    return (r**2.2, g**2.2, b**2.2, alpha)


def _clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _make_mat(
    name: str,
    color_hex: str,
    *,
    roughness: float = 0.55,
    metallic: float = 0.0,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    alpha: float = 1.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = _hex_rgba(color_hex, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if emission_hex and emission_strength > 0:
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = _hex_rgba(emission_hex, 1.0)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission_strength
    if alpha < 0.999 and "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = alpha
        if hasattr(mat, "blend_method"):
            mat.blend_method = "BLEND"
    return mat


def _smooth_shade(obj: bpy.types.Object) -> None:
    if obj.type == "MESH" and obj.data and hasattr(obj.data, "polygons"):
        for p in obj.data.polygons:
            p.use_smooth = True


def _add_cube(
    name: str,
    loc: tuple[float, float, float],
    scale: tuple[float, float, float],
    mat: bpy.types.Material,
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    parent: bpy.types.Object | None = None,
    bevel: float = 0.0,
    smooth: bool = False,
) -> bpy.types.Object:
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    obj.rotation_euler = Euler(rot, "XYZ")
    obj.data.materials.append(mat)
    if bevel > 0:
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 3
    if smooth:
        _smooth_shade(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def _add_cyl(
    name: str,
    loc: tuple[float, float, float],
    radius: float,
    depth: float,
    mat: bpy.types.Material,
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    vertices: int = 48,
    parent: bpy.types.Object | None = None,
    smooth: bool = True,
) -> bpy.types.Object:
    bpy.ops.mesh.primitive_cylinder_add(vertices=vertices, radius=radius, depth=depth, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.rotation_euler = Euler(rot, "XYZ")
    obj.data.materials.append(mat)
    if smooth:
        _smooth_shade(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def _add_torus(
    name: str,
    loc: tuple[float, float, float],
    major_radius: float,
    minor_radius: float,
    mat: bpy.types.Material,
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> bpy.types.Object:
    bpy.ops.mesh.primitive_torus_add(
        major_segments=64,
        minor_segments=16,
        major_radius=major_radius,
        minor_radius=minor_radius,
        location=loc,
    )
    obj = bpy.context.active_object
    obj.name = name
    obj.rotation_euler = Euler(rot, "XYZ")
    obj.data.materials.append(mat)
    _smooth_shade(obj)
    return obj


def _add_sphere(
    name: str,
    loc: tuple[float, float, float],
    radius: float,
    mat: bpy.types.Material,
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    parent: bpy.types.Object | None = None,
) -> bpy.types.Object:
    bpy.ops.mesh.primitive_uv_sphere_add(segments=36, ring_count=24, radius=radius, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    obj.rotation_euler = Euler(rot, "XYZ")
    obj.data.materials.append(mat)
    _smooth_shade(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def _add_cone(
    name: str,
    loc: tuple[float, float, float],
    r1: float,
    r2: float,
    depth: float,
    mat: bpy.types.Material,
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    parent: bpy.types.Object | None = None,
    cast_shadow: bool = True,
) -> bpy.types.Object:
    bpy.ops.mesh.primitive_cone_add(vertices=48, radius1=r1, radius2=r2, depth=depth, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.rotation_euler = Euler(rot, "XYZ")
    obj.data.materials.append(mat)
    _smooth_shade(obj)
    if not cast_shadow and hasattr(obj, "visible_shadow"):
        obj.visible_shadow = False
    if parent is not None:
        obj.parent = parent
    return obj


def _add_text_3d(
    name: str,
    body: str,
    loc: tuple[float, float, float],
    size: float,
    mat: bpy.types.Material,
    rot: tuple[float, float, float] = (math.pi / 2, 0.0, 0.0),
    align_x: str = "CENTER",
    extrude: float = 0.008,
    parent: bpy.types.Object | None = None,
) -> bpy.types.Object:
    bpy.ops.object.text_add(location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.body = body
    obj.data.size = size
    obj.data.extrude = extrude
    obj.data.align_x = align_x
    obj.data.align_y = "CENTER"
    # Load Windows Segoe UI Bold so Turkish UTF-8 glyphs (ÇĞİÖŞÜ) render crisply in 3D!
    for fpath in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"):
        if os.path.isfile(fpath):
            try:
                obj.data.font = bpy.data.fonts.load(fpath, check_existing=True)
                break
            except Exception:
                pass
    obj.rotation_euler = Euler(rot, "XYZ")
    obj.data.materials.append(mat)
    if parent is not None:
        obj.parent = parent
    return obj


def _add_light(
    name: str,
    ltype: str,
    loc: tuple[float, float, float],
    energy: float,
    color_hex: str,
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0),
    size: float = 0.8,
    spot_deg: float = 55.0,
) -> bpy.types.Object:
    ldata = bpy.data.lights.new(name=name, type=ltype)
    ldata.energy = energy
    rgba = _hex_rgba(color_hex)
    ldata.color = (rgba[0], rgba[1], rgba[2])
    if ltype == "AREA":
        ldata.size = size
    elif ltype == "SPOT":
        ldata.spot_size = math.radians(spot_deg)
        ldata.spot_blend = 0.45
        ldata.shadow_soft_size = 0.15
    elif ltype == "POINT":
        ldata.shadow_soft_size = 0.2
    obj = bpy.data.objects.new(name=name, object_data=ldata)
    bpy.context.collection.objects.link(obj)
    obj.location = loc
    obj.rotation_euler = Euler(rot, "XYZ")
    return obj


def _build_stylized_ece(
    loc: tuple[float, float, float],
    rot_z: float,
    *,
    total_frames: int,
    emotion: str = "calm_mystery",
    is_speaking: bool = False,
    holding_flashlight: bool = False,
    reaching_console: bool = False,
    walking: bool = False,
) -> dict[str, bpy.types.Object]:
    """Build articulated stylized 3D protagonist Ece Karahan with head, brows, blinking eyes, jaw & arms."""
    root = bpy.data.objects.new("Ece_RigRoot", None)
    bpy.context.collection.objects.link(root)
    root.location = loc
    root.rotation_euler = Euler((0.0, 0.0, rot_z), "XYZ")

    mat_parka = _make_mat("Ece_Parka", "#17636E", roughness=0.56)
    mat_parka_dark = _make_mat("Ece_ParkaDark", "#0F3D46", roughness=0.64)
    mat_zip = _make_mat("Ece_ZipOrange", "#F28A2E", roughness=0.32, metallic=0.18)
    mat_pants = _make_mat("Ece_Pants", "#1E293B", roughness=0.72)
    mat_boots = _make_mat("Ece_Boots", "#111827", roughness=0.45, metallic=0.1)
    mat_skin = _make_mat("Ece_Skin", "#E5BC9E", roughness=0.44)
    mat_hair = _make_mat("Ece_Hair", "#261B14", roughness=0.42)
    mat_eye_white = _make_mat("Ece_EyeWhite", "#F8FAFC", roughness=0.08)
    mat_iris = _make_mat("Ece_Iris", "#4A3022", roughness=0.08)
    mat_pupil = _make_mat("Ece_Pupil", "#070B12", roughness=0.04)
    mat_catchlight = _make_mat("Ece_Catchlight", "#FFFFFF", emission_hex="#FFFFFF", emission_strength=6.0)
    mat_lip = _make_mat("Ece_Lip", "#B9675B", roughness=0.38)
    mat_mouth_in = _make_mat("Ece_MouthIn", "#3B181A", roughness=0.8)
    mat_headset = _make_mat("Ece_Headset", "#1F2937", roughness=0.28, metallic=0.65)
    mat_headset_led = _make_mat("Ece_HeadsetLED", "#22D3EE", emission_hex="#22D3EE", emission_strength=4.5)
    mat_badge = _make_mat("Ece_Badge", "#F1F5F9", roughness=0.3, emission_hex="#E2E8F0", emission_strength=0.45)

    # Legs & boots (local offset (0, -0.025, -0.39) puts boots strictly at floor Z=0.05!)
    leg_l = _add_cyl("Ece_LegL", (-0.095, 0.0, 0.44), 0.066, 0.78, mat_pants, parent=root)
    leg_r = _add_cyl("Ece_LegR", (0.095, 0.0, 0.44), 0.066, 0.78, mat_pants, parent=root)
    _add_sphere("Ece_BootL", (0.0, -0.028, -0.385), 0.068, mat_boots, scale=(1.02, 1.38, 0.72), parent=leg_l)
    _add_sphere("Ece_BootR", (0.0, -0.028, -0.385), 0.068, mat_boots, scale=(1.02, 1.38, 0.72), parent=leg_r)

    # Torso pivot (smooth sculpted winter parka + padded collar & shoulder caps!)
    torso_piv = bpy.data.objects.new("Ece_TorsoPivot", None)
    bpy.context.collection.objects.link(torso_piv)
    torso_piv.location = (0.0, 0.0, 0.84)
    torso_piv.parent = root

    _add_sphere("Ece_TorsoCore", (0.0, 0.0, 0.27), 0.21, mat_parka, scale=(0.98, 0.64, 1.38), parent=torso_piv)
    _add_sphere("Ece_ParkaHem", (0.0, 0.0, 0.06), 0.195, mat_parka_dark, scale=(1.02, 0.68, 0.45), parent=torso_piv)
    _add_sphere("Ece_Collar", (0.0, 0.0, 0.54), 0.125, mat_parka_dark, scale=(1.12, 1.05, 0.48), parent=torso_piv)
    _add_sphere("Ece_HoodBack", (0.0, 0.11, 0.50), 0.11, mat_parka_dark, scale=(1.15, 0.78, 0.85), parent=torso_piv)
    _add_cyl("Ece_Zipper", (0.0, -0.132, 0.27), 0.011, 0.48, mat_zip, parent=torso_piv)
    _add_cube("Ece_Badge", (0.095, -0.132, 0.37), (0.062, 0.008, 0.082), mat_badge, parent=torso_piv, bevel=0.006, smooth=True)

    # Neck & Smooth Stylized Head Pivot
    head_piv = bpy.data.objects.new("Ece_HeadPivot", None)
    bpy.context.collection.objects.link(head_piv)
    head_piv.location = (0.0, 0.0, 0.61)
    head_piv.parent = torso_piv

    _add_cyl("Ece_Neck", (0.0, 0.0, 0.04), 0.050, 0.11, mat_skin, parent=head_piv)
    _add_sphere("Ece_Head", (0.0, 0.0, 0.19), 0.134, mat_skin, scale=(0.93, 0.99, 1.09), parent=head_piv)
    # Sculpted rounded smooth hair crown, side locks & ponytail bun (clean silhouette with zero protruding bumps)
    _add_sphere("Ece_HairCap", (0.0, 0.020, 0.238), 0.141, mat_hair, scale=(0.97, 1.03, 0.96), parent=head_piv)
    _add_sphere("Ece_HairSideL", (-0.112, -0.015, 0.195), 0.052, mat_hair, scale=(0.55, 0.95, 1.65), rot=(0.0, 0.0, 0.16), parent=head_piv)
    _add_sphere("Ece_HairSideR", (0.112, -0.015, 0.195), 0.052, mat_hair, scale=(0.55, 0.95, 1.65), rot=(0.0, 0.0, -0.16), parent=head_piv)
    _add_sphere("Ece_HairBun", (0.0, 0.145, 0.215), 0.066, mat_hair, scale=(0.95, 1.0, 1.0), parent=head_piv)
    # Smooth soft stylized nose
    _add_sphere("Ece_Nose", (0.0, -0.130, 0.180), 0.016, mat_skin, scale=(0.82, 1.12, 1.05), parent=head_piv)

    # Expressive Pixar-style eyes with glossy iris, pupil, specular catchlights & curved upper lids
    eyelids: list[bpy.types.Object] = []
    for side, sx in (("L", -0.044), ("R", 0.044)):
        _add_sphere(f"Ece_EyeW_{side}", (sx, -0.112, 0.208), 0.023, mat_eye_white, scale=(1.08, 0.68, 1.02), parent=head_piv)
        _add_sphere(f"Ece_Iris_{side}", (sx, -0.125, 0.208), 0.014, mat_iris, scale=(1.0, 0.48, 1.0), parent=head_piv)
        _add_sphere(f"Ece_Pupil_{side}", (sx, -0.130, 0.208), 0.008, mat_pupil, scale=(1.0, 0.35, 1.0), parent=head_piv)
        _add_sphere(f"Ece_Catch_{side}", (sx - 0.005, -0.134, 0.214), 0.0034, mat_catchlight, parent=head_piv)
        lid = _add_sphere(f"Ece_Lid_{side}", (sx, -0.116, 0.226), 0.025, mat_skin, scale=(1.14, 0.78, 0.34), parent=head_piv)
        eyelids.append(lid)

    # Smooth sculpted curved eyebrows
    brow_angle = 0.0
    brow_z = 0.246
    if emotion in ("shock", "anxious_whisper", "urgent_whisper"):
        brow_angle = -0.20
        brow_z = 0.255
    elif emotion in ("determination", "urgency", "rising_tension"):
        brow_angle = 0.22
        brow_z = 0.243
    elif emotion in ("curiosity", "calm_mystery"):
        brow_angle = -0.08
        brow_z = 0.249
    _add_sphere("Ece_BrowL", (-0.045, -0.124, brow_z), 0.011, mat_hair, scale=(2.35, 0.55, 0.42), rot=(0.0, brow_angle, 0.14), parent=head_piv)
    _add_sphere("Ece_BrowR", (0.045, -0.124, brow_z), 0.011, mat_hair, scale=(2.35, 0.55, 0.42), rot=(0.0, -brow_angle, -0.14), parent=head_piv)

    # Smooth expressive mouth + inner mouth cavity
    mouth = _add_sphere("Ece_Mouth", (0.0, -0.126, 0.134), 0.022, mat_lip, scale=(1.25, 0.45, 0.34), parent=head_piv)
    mouth_in = _add_sphere("Ece_MouthIn", (0.0, -0.127, 0.134), 0.016, mat_mouth_in, scale=(0.95, 0.35, 0.15), parent=head_piv)

    # Radio Headset with headband & ear cups
    _add_cyl("Ece_EarCupL", (-0.134, 0.0, 0.195), 0.036, 0.026, mat_headset, rot=(0.0, math.pi / 2, 0.0), parent=head_piv)
    _add_cyl("Ece_EarCupR", (0.134, 0.0, 0.195), 0.036, 0.026, mat_headset, rot=(0.0, math.pi / 2, 0.0), parent=head_piv)
    _add_cyl("Ece_MicBoom", (-0.112, -0.062, 0.155), 0.004, 0.12, mat_headset, rot=(math.radians(65), 0.0, math.radians(-22)), parent=head_piv)
    _add_sphere("Ece_MicLED", (-0.088, -0.115, 0.136), 0.008, mat_headset_led, parent=head_piv)

    # Smooth Articulated Arms with rounded shoulders & sleeves
    arm_l = bpy.data.objects.new("Ece_ArmL", None)
    bpy.context.collection.objects.link(arm_l)
    arm_l.location = (-0.205, 0.0, 0.45)
    arm_l.parent = torso_piv
    _add_sphere("Ece_ShoulderL", (0.0, 0.0, 0.0), 0.066, mat_parka, parent=arm_l)
    _add_cyl("Ece_UpperArmL", (0.0, 0.0, -0.22), 0.056, 0.44, mat_parka, parent=arm_l)
    _add_sphere("Ece_HandL", (0.0, 0.0, -0.46), 0.044, mat_skin, parent=arm_l)

    arm_r = bpy.data.objects.new("Ece_ArmR", None)
    bpy.context.collection.objects.link(arm_r)
    arm_r.location = (0.205, 0.0, 0.45)
    arm_r.parent = torso_piv
    _add_sphere("Ece_ShoulderR", (0.0, 0.0, 0.0), 0.066, mat_parka, parent=arm_r)
    _add_cyl("Ece_UpperArmR", (0.0, 0.0, -0.22), 0.056, 0.44, mat_parka, parent=arm_r)
    _add_sphere("Ece_HandR", (0.0, 0.0, -0.46), 0.044, mat_skin, parent=arm_r)

    if reaching_console:
        arm_r.rotation_euler = Euler((math.radians(-68), 0.0, math.radians(-12)), "XYZ")
        arm_l.rotation_euler = Euler((math.radians(-52), 0.0, math.radians(15)), "XYZ")
    elif holding_flashlight:
        # Arm extended forward (-Y in world = -Z in arm_r local when X = -85 deg!)
        arm_r.rotation_euler = Euler((math.radians(-85), 0.0, math.radians(-6)), "XYZ")
        mat_fl = _make_mat("Flashlight_Body", "#1E293B", roughness=0.32, metallic=0.82)
        mat_lens = _make_mat("Flashlight_Lens", "#F8FAFC", emission_hex="#E0F2FE", emission_strength=14.0)
        mat_beam = _make_mat("Flashlight_Beam", "#BAE6FD", emission_hex="#7DD3FC", emission_strength=1.4, alpha=0.11)
        # Properly aligned along -Z in arm_r space so beam shoots FORWARD down the corridor!
        _add_cyl("Ece_Flashlight", (0.0, 0.0, -0.53), 0.024, 0.22, mat_fl, rot=(0.0, 0.0, 0.0), parent=arm_r)
        _add_cyl("Ece_FlashlightLens", (0.0, 0.0, -0.645), 0.028, 0.015, mat_lens, rot=(0.0, 0.0, 0.0), parent=arm_r)
        _add_cone("Ece_FlashlightCone", (0.0, 0.0, -1.52), 0.40, 0.030, 1.75, mat_beam, rot=(0.0, 0.0, 0.0), parent=arm_r, cast_shadow=False)
    else:
        arm_l.rotation_euler = Euler((math.radians(-16), 0.0, math.radians(8)), "XYZ")
        arm_r.rotation_euler = Euler((math.radians(-22), 0.0, math.radians(-10)), "XYZ")

    # Keyframe genuine life: breathing, subtle head turn, natural blinking, talking visemes, optional walk stride
    step = max(3, total_frames // 24)
    for f in range(1, total_frames + 1, step):
        t = (f - 1) / max(1.0, float(total_frames - 1))
        torso_piv.location.z = 0.84 + 0.011 * math.sin(t * 2.0 * math.pi * 1.8)
        torso_piv.keyframe_insert(data_path="location", frame=f)

        head_piv.rotation_euler = Euler(
            (
                math.radians(3.2 * math.sin(t * 2.0 * math.pi * 1.1)),
                math.radians(1.8 * math.cos(t * 2.0 * math.pi * 0.8)),
                math.radians(7.5 * math.sin(t * 2.0 * math.pi * 0.7)),
            ),
            "XYZ",
        )
        head_piv.keyframe_insert(data_path="rotation_euler", frame=f)

        if is_speaking:
            open_h = 0.34 + 0.62 * abs(math.sin(t * 2.0 * math.pi * 6.5))
            mouth.scale = (1.20, 0.45, open_h)
            mouth.keyframe_insert(data_path="scale", frame=f)
            mouth_in.scale = (0.95, 0.35, open_h * 0.75)
            mouth_in.keyframe_insert(data_path="scale", frame=f)
        elif emotion == "shock":
            open_h = 0.68 + 0.14 * math.sin(t * 8.0)
            mouth.scale = (0.95, 0.45, open_h)
            mouth.keyframe_insert(data_path="scale", frame=f)
            mouth_in.scale = (0.75, 0.35, open_h * 0.78)
            mouth_in.keyframe_insert(data_path="scale", frame=f)

        if holding_flashlight:
            arm_r.rotation_euler = Euler(
                (math.radians(-85 + 3.5 * math.sin(t * 2.0 * math.pi)), 0.0, math.radians(-6 + 12.0 * math.sin(t * math.pi * 1.4))),
                "XYZ",
            )
            arm_r.keyframe_insert(data_path="rotation_euler", frame=f)
        elif reaching_console:
            arm_r.rotation_euler = Euler(
                (math.radians(-68 + 8.0 * math.sin(t * 2.0 * math.pi * 2.5)), 0.0, math.radians(-12 + 6.0 * math.cos(t * 6.0))),
                "XYZ",
            )
            arm_r.keyframe_insert(data_path="rotation_euler", frame=f)

        if walking:
            stride = math.radians(15.0) * math.sin(t * 2.0 * math.pi * 2.0)
            leg_l.rotation_euler = Euler((stride, 0.0, 0.0), "XYZ")
            leg_r.rotation_euler = Euler((-stride, 0.0, 0.0), "XYZ")
            leg_l.keyframe_insert(data_path="rotation_euler", frame=f)
            leg_r.keyframe_insert(data_path="rotation_euler", frame=f)
            root.location.y = loc[1] + 0.55 * t
            root.keyframe_insert(data_path="location", frame=f)

    # Natural curved eyelid blink around 35% and 78% of shot
    for blink_frac in (0.35, 0.78):
        bf = max(4, min(total_frames - 4, int(total_frames * blink_frac)))
        for lid in eyelids:
            lid.location.z = 0.226
            lid.scale.z = 0.34
            lid.keyframe_insert(data_path="location", frame=bf - 2)
            lid.keyframe_insert(data_path="scale", frame=bf - 2)
            lid.location.z = 0.209
            lid.scale.z = 0.98
            lid.keyframe_insert(data_path="location", frame=bf)
            lid.keyframe_insert(data_path="scale", frame=bf)
            lid.location.z = 0.226
            lid.scale.z = 0.34
            lid.keyframe_insert(data_path="location", frame=bf + 3)
            lid.keyframe_insert(data_path="scale", frame=bf + 3)

    return {"root": root, "head": head_piv, "torso": torso_piv}


def _add_snow_particles(bounds: tuple[float, float, float, float, float, float], total_frames: int, count: int = 34) -> None:
    mat_snow = _make_mat("Snow_Flake", "#E8F1F8", emission_hex="#BAE6FD", emission_strength=1.6, alpha=0.75)
    x0, x1, y0, y1, z0, z1 = bounds
    for i in range(count):
        fx = x0 + ((i * 37) % 100) / 100.0 * (x1 - x0)
        fy = y0 + ((i * 53) % 100) / 100.0 * (y1 - y0)
        fz = z0 + ((i * 71) % 100) / 100.0 * (z1 - z0)
        sp = _add_sphere(f"Snow_{i:02d}", (fx, fy, fz), 0.011 + (i % 3) * 0.004, mat_snow)
        sp.keyframe_insert(data_path="location", frame=1)
        sp.location = (fx + 0.55, fy, z0 + ((fz - z0 - 1.0) % max(0.5, z1 - z0)))
        sp.keyframe_insert(data_path="location", frame=total_frames)


def _build_environment_and_camera(spec: dict[str, Any], total_frames: int) -> None:
    env = str(spec.get("environment_key") or "radio_room")
    framing = str(spec.get("framing") or "medium_character")
    cam_motion = str(spec.get("camera_motion") or "slow_push_in")
    emotion = str(spec.get("emotion") or "calm_mystery")
    clock_str = str(spec.get("clock_display") or "23:10")
    speaker = str(spec.get("speaker") or "narrator_tr")
    is_ece_speaking = speaker == "ece_karahan"

    # Shared studio-crafted PBR materials
    mat_wall = _make_mat("Station_Wall", "#182332", roughness=0.72, metallic=0.18)
    mat_floor = _make_mat("Station_Floor", "#111924", roughness=0.65, metallic=0.25)
    mat_steel = _make_mat("Station_Steel", "#2D3D50", roughness=0.42, metallic=0.72)
    mat_desk = _make_mat("Console_Body", "#1F2937", roughness=0.45, metallic=0.45)
    mat_cyan = _make_mat("Glow_Cyan", "#22D3EE", emission_hex="#22D3EE", emission_strength=6.5)
    mat_amber = _make_mat("Glow_Amber", "#F59E0B", emission_hex="#F59E0B", emission_strength=6.0)
    mat_red = _make_mat("Glow_Red", "#EF4444", emission_hex="#EF4444", emission_strength=8.5)
    mat_white = _make_mat("Glow_White", "#F8FAFC", emission_hex="#F8FAFC", emission_strength=4.5)
    mat_night = _make_mat("Night_Sky", "#060D1A", emission_hex="#0C1E38", emission_strength=1.4)
    mat_yellow = _make_mat("Tag_Yellow", "#FACC15", roughness=0.4, emission_hex="#FACC15", emission_strength=1.4)
    mat_brass = _make_mat("Brass_Rim", "#B47B2B", roughness=0.32, metallic=0.82)

    cam_start = Vector((0.0, -3.4, 1.48))
    cam_end = Vector((0.0, -2.9, 1.48))
    cam_target = Vector((0.0, 0.2, 1.38))
    lens_mm = 42.0

    # --- ENVIRONMENT 1: RADIO CONTROL ROOM ---
    if env == "radio_room":
        _add_cube("Floor", (0.0, 0.0, -0.05), (7.0, 7.0, 0.1), mat_floor)
        _add_cube("BackWall", (0.0, 2.2, 1.8), (7.0, 0.2, 4.0), mat_wall)
        _add_cube("LeftWall", (-2.6, 0.0, 1.8), (0.2, 7.0, 4.0), mat_wall)
        _add_cube("RightWall", (2.6, 0.0, 1.8), (0.2, 7.0, 4.0), mat_wall)
        # Night frosted window on back wall with industrial steel mullions + snowstorm visible in recess
        _add_cube("WindowSky", (0.0, 2.085, 2.05), (2.24, 0.02, 1.38), mat_night)
        _add_cube("WinFrameL", (-1.12, 2.02, 2.05), (0.09, 0.14, 1.44), mat_steel)
        _add_cube("WinFrameR", (1.12, 2.02, 2.05), (0.09, 0.14, 1.44), mat_steel)
        _add_cube("WinFrameT", (0.0, 2.02, 2.74), (2.34, 0.14, 0.09), mat_steel)
        _add_cube("WinFrameB", (0.0, 2.02, 1.36), (2.34, 0.14, 0.09), mat_steel)
        _add_cube("WinMullionV1", (-0.38, 2.01, 2.05), (0.035, 0.05, 1.36), mat_steel)
        _add_cube("WinMullionV2", (0.38, 2.01, 2.05), (0.035, 0.05, 1.36), mat_steel)
        _add_cube("WinMullionH", (0.0, 2.01, 2.05), (2.22, 0.05, 0.035), mat_steel)
        _add_snow_particles((-1.02, 1.02, 2.03, 2.06, 1.44, 2.66), total_frames, count=34)

        # Equipment side racks with subtle warm/cyan status LEDs for architectural depth
        for rx in (-1.75, 1.75):
            _add_cube(f"Rack_{rx}", (rx, 1.85, 1.15), (0.62, 0.55, 2.3), mat_desk, bevel=0.02)
            for iz in range(4):
                _add_sphere(f"RackLED_{rx}_{iz}", (rx - 0.15 if rx > 0 else rx + 0.15, 1.56, 0.7 + iz * 0.35), 0.018, mat_cyan if iz % 2 == 0 else mat_amber)

        # Heavy Radio Console Desk in foreground/midground
        _add_cube("ConsoleDesk", (0.0, 0.75, 0.48), (2.4, 0.92, 0.96), mat_desk, bevel=0.03)
        _add_cube("ConsoleUpper", (0.0, 0.98, 1.12), (2.2, 0.42, 0.36), mat_steel, rot=(math.radians(15), 0.0, 0.0), bevel=0.02)
        # Glowing monitors & animated waveform bars
        _add_cube("MonitorLeft", (-0.52, 0.80, 1.15), (0.62, 0.05, 0.30), mat_cyan)
        _add_cube("MonitorRight", (0.52, 0.80, 1.15), (0.62, 0.05, 0.30), mat_red if "dual" in str(spec.get("lighting_preset")) else mat_amber)
        # Spinning analog tape reels on console
        for rx, rname in ((-0.15, "ReelL"), (0.15, "ReelR")):
            reel = _add_cyl(rname, (rx, 0.77, 1.15), 0.11, 0.04, mat_brass, rot=(math.pi / 2, 0.0, 0.0))
            _add_cube(f"{rname}_Spoke", (0.0, 0.0, 0.025), (0.19, 0.025, 0.015), mat_floor, parent=reel)
            reel.keyframe_insert(data_path="rotation_euler", frame=1)
            reel.rotation_euler = Euler((math.pi / 2, math.pi * 4.0, 0.0), "XYZ")
            reel.keyframe_insert(data_path="rotation_euler", frame=total_frames)
        # Wall Clock
        _add_cyl("WallClockRim", (-1.55, 2.04, 2.25), 0.28, 0.06, mat_brass, rot=(math.pi / 2, 0.0, 0.0))
        _add_text_3d("WallClockTxt", clock_str[:5], (-1.55, 1.99, 2.25), 0.14, mat_white)

        # Articulated Ece Character inside the Radio Room
        _build_stylized_ece(
            (0.08, -0.05, 0.0),
            math.radians(18 if framing == "wide_establishing" else 8),
            total_frames=total_frames,
            emotion=emotion,
            is_speaking=is_ece_speaking,
            reaching_console=(framing == "medium_character"),
        )

        # Warm tungsten desk lamp + cool arctic window moonlight + cyan console bounce + clean face fill
        _add_light("WarmKey", "AREA", (1.35, -0.95, 2.25), 185.0, "#FBBF24", rot=(math.radians(54), 0.0, math.radians(38)), size=1.3)
        _add_light("ArcticRim", "AREA", (0.0, 1.85, 2.25), 115.0, "#60A5FA", rot=(math.radians(-68), 0.0, 0.0), size=1.9)
        _add_light("ConsoleGlow", "POINT", (0.0, 0.40, 1.28), 58.0, "#22D3EE")
        _add_light("RoomFill", "AREA", (-1.45, -1.6, 1.85), 75.0, "#93C5FD", rot=(math.radians(65), 0.0, math.radians(-35)), size=1.5)

        if framing == "wide_establishing":
            cam_start, cam_end, cam_target, lens_mm = Vector((0.45, -3.55, 1.65)), Vector((0.18, -2.75, 1.56)), Vector((0.0, 0.45, 1.38)), 34.0
        elif framing == "medium_closeup":
            cam_start, cam_end, cam_target, lens_mm = Vector((-0.38, -1.62, 1.58)), Vector((0.28, -1.48, 1.58)), Vector((0.06, -0.02, 1.54)), 52.0
        else:
            cam_start, cam_end, cam_target, lens_mm = Vector((0.25, -2.25, 1.58)), Vector((0.05, -1.85, 1.55)), Vector((0.04, 0.12, 1.42)), 44.0

    # --- ENVIRONMENT 2: RADIO CONSOLE MACRO INSERT ---
    elif env == "radio_console_closeup":
        _add_cube("BackPanel", (0.0, 0.25, 1.0), (2.4, 0.15, 2.2), mat_desk)
        # Dual large tape reels rotating smoothly
        for rx, rname in ((-0.32, "BigReelL"), (0.32, "BigReelR")):
            reel = _add_cyl(rname, (rx, 0.12, 1.38), 0.24, 0.06, mat_brass, rot=(math.pi / 2, 0.0, 0.0))
            _add_cube(f"{rname}_Bar1", (0.0, 0.0, 0.035), (0.42, 0.045, 0.02), mat_floor, parent=reel)
            _add_cube(f"{rname}_Bar2", (0.0, 0.0, 0.035), (0.045, 0.42, 0.02), mat_floor, parent=reel)
            reel.keyframe_insert(data_path="rotation_euler", frame=1)
            reel.rotation_euler = Euler((math.pi / 2, math.pi * 6.0, 0.0), "XYZ")
            reel.keyframe_insert(data_path="rotation_euler", frame=total_frames)
        # Animated audio oscilloscope bars (real undulating motion)
        is_crimson = "crimson" in str(spec.get("lighting_preset"))
        bar_mat = mat_red if is_crimson else mat_cyan
        for i in range(13):
            bx = -0.54 + i * 0.09
            bar = _add_cube(f"Wave_{i:02d}", (bx, 0.12, 0.88), (0.052, 0.04, 0.18), bar_mat)
            for f in range(1, total_frames + 1, max(3, total_frames // 20)):
                t = (f - 1) / max(1.0, float(total_frames - 1))
                h = 0.08 + 0.34 * abs(math.sin(t * 2.0 * math.pi * 3.0 + i * 0.55))
                bar.scale = (0.052, 0.04, h)
                bar.keyframe_insert(data_path="scale", frame=f)
        _add_text_3d("FreqReadout", "104.7 MHz", (0.0, 0.11, 0.56), 0.14, mat_amber)
        _add_light("MacroLight", "AREA", (0.0, -1.6, 1.5), 95.0, "#EF4444" if is_crimson else "#38BDF8", rot=(math.radians(78), 0.0, 0.0), size=1.4)
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.18, -1.65, 1.12)), Vector((0.18, -1.45, 1.05)), Vector((0.0, 0.12, 1.05)), 48.0

    # --- ENVIRONMENT 3: CLOCK ANOMALY (+10 MINUTE SPLIT) ---
    elif env == "clock_anomaly_closeup":
        _add_cube("Wall", (0.0, 0.25, 1.2), (3.0, 0.15, 3.2), mat_wall)
        # Top: Smooth 64-vertex Analog Station Wall Clock reading 23:10 with 12 hour ticks & hands
        _add_cyl("AnalogRim", (0.0, 0.14, 1.54), 0.40, 0.08, mat_brass, rot=(math.pi / 2, 0.0, 0.0), vertices=64)
        _add_cyl("AnalogFace", (0.0, 0.11, 1.54), 0.355, 0.04, mat_floor, rot=(math.pi / 2, 0.0, 0.0), vertices=64)
        for h_i in range(12):
            ang = h_i * (math.pi / 6.0)
            tx = 0.30 * math.sin(ang)
            tz = 1.54 + 0.30 * math.cos(ang)
            _add_cube(f"Tick_{h_i}", (tx, 0.08, tz), (0.016, 0.012, 0.048), mat_brass, rot=(0.0, ang, 0.0))
        _add_text_3d("AnalogLabel", "İSTASYON SAATİ", (0.0, 0.08, 2.04), 0.068, mat_white)
        _add_text_3d("AnalogTime", "23:10", (0.0, 0.07, 1.54), 0.175, mat_cyan)
        # Bottom: Glowing Red Recorder Digital Timestamp reading 23:20
        _add_cube("RecBox", (0.0, 0.12, 0.78), (1.15, 0.12, 0.44), mat_desk, bevel=0.025)
        _add_text_3d("RecLabel", "KAYIT ZAMAN DAMGASI", (0.0, 0.05, 1.07), 0.062, mat_amber)
        _add_text_3d("RecTime", "23:20", (0.0, 0.05, 0.78), 0.21, mat_red)
        # Pulsing crimson LED
        led = _add_sphere("RecLED", (-0.44, 0.04, 0.78), 0.044, mat_red)
        for f in range(1, total_frames + 1, max(3, total_frames // 14)):
            s = 0.85 + 0.35 * abs(math.sin((f / max(1, total_frames)) * math.pi * 6.0))
            led.scale = (s, s, s)
            led.keyframe_insert(data_path="scale", frame=f)
        _add_light("ClockKey", "AREA", (0.0, -1.8, 1.5), 115.0, "#F8FAFC", rot=(math.radians(82), 0.0, 0.0), size=1.4)
        _add_light("RedPulse", "POINT", (0.0, -0.7, 0.78), 60.0, "#EF4444")
        cam_start, cam_end, cam_target, lens_mm = Vector((0.0, -2.55, 1.28)), Vector((0.0, -2.10, 1.24)), Vector((0.0, 0.10, 1.24)), 42.0

    # --- ENVIRONMENT 4: ECE EXTREME CLOSE-UP FACE (DRAMATIC EMOTION) ---
    elif env == "ece_ecu_face":
        _add_cube("DarkBG", (0.0, 1.4, 1.5), (4.0, 0.1, 4.0), mat_night)
        # Subtle glowing background console out-of-focus dots
        _add_sphere("BgGlow1", (-0.65, 1.1, 1.85), 0.14, mat_cyan)
        _add_sphere("BgGlow2", (0.72, 1.1, 1.42), 0.12, mat_red)
        _build_stylized_ece(
            (0.0, 0.0, 0.0),
            0.0,
            total_frames=total_frames,
            emotion=emotion,
            is_speaking=is_ece_speaking,
        )
        # Dramatic split portrait lighting (cyan/amber/red rim)
        if "dual" in str(spec.get("lighting_preset")):
            _add_light("SplitLeftRed", "AREA", (-1.1, -0.9, 1.72), 85.0, "#EF4444", rot=(math.radians(78), 0.0, math.radians(-42)), size=0.9)
            _add_light("SplitRightCyan", "AREA", (1.1, -0.9, 1.72), 85.0, "#22D3EE", rot=(math.radians(78), 0.0, math.radians(42)), size=0.9)
        else:
            _add_light("CyanFace", "AREA", (-0.75, -1.1, 1.75), 95.0, "#38BDF8", rot=(math.radians(75), 0.0, math.radians(-26)), size=0.8)
            _add_light("WarmRim", "AREA", (1.05, 0.55, 1.88), 80.0, "#F59E0B", rot=(math.radians(65), 0.0, math.radians(135)), size=0.7)
        cam_start, cam_end, cam_target, lens_mm = Vector((0.0, -1.08, 1.65)), Vector((0.0, -0.84, 1.65)), Vector((0.0, -0.02, 1.64)), 68.0

    # --- ENVIRONMENT 5: CORRIDOR / DENIZ'S WALL MARK ---
    elif env in ("corridor", "corridor_mark", "deniz_mark_closeup"):
        _add_cube("CorFloor", (0.0, 0.0, -0.05), (2.4, 12.0, 0.1), mat_floor)
        _add_cube("CorCeil", (0.0, 0.0, 2.85), (2.4, 12.0, 0.1), mat_wall)
        _add_cube("CorWallL", (-1.2, 0.0, 1.4), (0.14, 12.0, 2.9), mat_wall)
        _add_cube("CorWallR", (1.2, 0.0, 1.4), (0.14, 12.0, 2.9), mat_wall)
        _add_cube("EndBulkhead", (0.0, 4.5, 1.4), (2.4, 0.2, 2.9), mat_steel)
        # Industrial steel rib arches down the corridor
        for ry in (-1.5, 0.2, 1.9, 3.6):
            _add_cube(f"RibL_{ry}", (-1.08, ry, 1.4), (0.16, 0.16, 2.8), mat_steel)
            _add_cube(f"RibR_{ry}", (1.08, ry, 1.4), (0.16, 0.16, 2.8), mat_steel)
            _add_cube(f"RibT_{ry}", (0.0, ry, 2.72), (2.3, 0.16, 0.16), mat_steel)
        # Overhead flickering amber emergency tube
        _add_cube("OverheadTube", (0.0, 1.2, 2.66), (0.8, 0.08, 0.06), mat_amber)

        # Deniz's carved compass-frequency mark + yellow-striped badge placed cleanly on bulkhead
        if env in ("corridor_mark", "deniz_mark_closeup"):
            mark_y = 2.65 if env == "corridor_mark" else 1.2
            mark_x = 0.0 if env == "deniz_mark_closeup" else 0.22
            if env == "deniz_mark_closeup":
                _add_cube("DetailPlate", (0.0, 1.32, 1.45), (1.8, 0.12, 2.2), mat_steel)
            _add_cyl("MarkRing", (mark_x, mark_y - 0.05, 1.54), 0.24, 0.02, mat_cyan, rot=(math.pi / 2, 0.0, 0.0), vertices=64)
            _add_cyl("MarkInner", (mark_x, mark_y - 0.06, 1.54), 0.19, 0.025, mat_wall, rot=(math.pi / 2, 0.0, 0.0), vertices=64)
            _add_cube("MarkNeedle", (mark_x, mark_y - 0.08, 1.54), (0.028, 0.02, 0.34), mat_yellow, rot=(0.0, math.radians(28), 0.0))
            _add_text_3d("MarkNumbers", "01  ·  02", (mark_x, mark_y - 0.08, 1.16), 0.115, mat_white)
            _add_cube("DenizTag", (mark_x, mark_y - 0.07, 0.90), (0.34, 0.02, 0.17), mat_yellow, bevel=0.01)
            _add_text_3d("DenizTagTxt", "DENİZ KAYA", (mark_x, mark_y - 0.09, 0.90), 0.052, mat_floor)

        if env == "corridor":
            # Ece walking down the illuminated steel station corridor facing forward (+Y -> rotated 180 deg)
            _build_stylized_ece((0.0, 0.45, 0.0), math.radians(172), total_frames=total_frames, emotion=emotion, holding_flashlight=True, walking=True)
            _add_light("CorAmber", "AREA", (0.0, 1.2, 2.55), 145.0, "#F59E0B", rot=(0.0, 0.0, 0.0), size=1.1)
            _add_light("CorBlueFill", "AREA", (0.0, -1.2, 1.95), 115.0, "#60A5FA", rot=(math.radians(72), 0.0, 0.0), size=1.6)
            _add_light("CorBackRim", "AREA", (0.0, 3.8, 2.1), 130.0, "#38BDF8", rot=(math.radians(-70), 0.0, 0.0), size=1.5)
            _add_light("CorFlash", "SPOT", (0.25, 0.9, 1.25), 220.0, "#E0F2FE", rot=(math.radians(92), 0.0, math.radians(176)), spot_deg=44.0)
            cam_start, cam_end, cam_target, lens_mm = Vector((0.15, -1.85, 1.48)), Vector((0.05, -0.95, 1.45)), Vector((0.0, 1.8, 1.38)), 32.0
        elif env == "corridor_mark":
            # Over-the-shoulder reveal: Ece facing bulkhead (+Y, rot_z=162 deg) shining flashlight directly onto Deniz's mark!
            _build_stylized_ece((-0.44, 1.05, 0.0), math.radians(162), total_frames=total_frames, emotion=emotion, holding_flashlight=True)
            _add_light("BeamSpot", "SPOT", (-0.20, 1.15, 1.42), 240.0, "#BAE6FD", rot=(math.radians(92), 0.0, math.radians(164)), spot_deg=42.0)
            _add_light("CorRim", "AREA", (-0.85, 0.25, 2.15), 120.0, "#F59E0B", rot=(math.radians(55), 0.0, math.radians(-30)), size=1.1)
            _add_light("CorSoftFill", "AREA", (0.85, 0.5, 1.8), 75.0, "#38BDF8", rot=(math.radians(65), 0.0, math.radians(40)), size=1.3)
            cam_start, cam_end, cam_target, lens_mm = Vector((-0.68, -0.35, 1.56)), Vector((-0.45, 0.15, 1.52)), Vector((0.16, 2.60, 1.42)), 40.0
        else:  # deniz_mark_closeup
            _add_light("SpotDetail", "SPOT", (0.0, -0.6, 1.48), 180.0, "#E0F2FE", rot=(math.radians(88), 0.0, 0.0), spot_deg=46.0)
            _add_light("DetailFill", "AREA", (0.6, -0.8, 1.8), 65.0, "#93C5FD", rot=(math.radians(70), 0.0, math.radians(25)), size=1.2)
            cam_start, cam_end, cam_target, lens_mm = Vector((0.0, -0.68, 1.56)), Vector((0.0, -0.58, 1.24)), Vector((0.0, 1.15, 1.30)), 44.0

    # --- ENVIRONMENT 6: DUAL CHANNELS / TRANSMITTER DOOR / CHOICE SPLIT ---
    elif env == "dual_channel_closeup":
        _add_cube("Panel", (0.0, 0.25, 1.2), (2.8, 0.15, 2.8), mat_desk)
        # Upper Monitor: KANAL 01 · VERİCİ (Crimson) — positioned cleanly below top safe badge
        _add_cube("Scr1", (0.0, 0.15, 1.56), (1.14, 0.06, 0.54), mat_floor, bevel=0.025)
        _add_cube("Scr1Border", (0.0, 0.16, 1.56), (1.20, 0.04, 0.60), mat_red)
        _add_text_3d("Scr1Title", "KANAL 01 · VERİCİ", (0.0, 0.10, 1.72), 0.076, mat_red)
        # Lower Monitor: KANAL 02 · DENİZ (Cyan)
        _add_cube("Scr2", (0.0, 0.15, 0.78), (1.14, 0.06, 0.54), mat_floor, bevel=0.025)
        _add_cube("Scr2Border", (0.0, 0.16, 0.78), (1.20, 0.04, 0.60), mat_cyan)
        _add_text_3d("Scr2Title", "KANAL 02 · DENİZ", (0.0, 0.10, 0.94), 0.076, mat_cyan)
        # Animated signal bars in both channels
        for i in range(9):
            bx = -0.38 + i * 0.095
            b1 = _add_cube(f"Ch1B_{i}", (bx, 0.10, 1.44), (0.048, 0.03, 0.12), mat_red)
            b2 = _add_cube(f"Ch2B_{i}", (bx, 0.10, 0.66), (0.048, 0.03, 0.12), mat_cyan)
            for f in range(1, total_frames + 1, max(3, total_frames // 16)):
                t = (f - 1) / max(1.0, float(total_frames - 1))
                b1.scale.z = 0.06 + 0.21 * abs(math.sin(t * 18.0 + i * 0.8))
                b2.scale.z = 0.05 + 0.17 * (1.0 if ((int(t * 14) + i) % 3 == 0) else 0.25)
                b1.keyframe_insert(data_path="scale", frame=f)
                b2.keyframe_insert(data_path="scale", frame=f)
        _add_light("DualL", "AREA", (0.0, -1.8, 1.3), 95.0, "#E2E8F0", rot=(math.radians(82), 0.0, 0.0), size=1.6)
        cam_start, cam_end, cam_target, lens_mm = Vector((0.0, -2.55, 1.24)), Vector((0.0, -2.12, 1.24)), Vector((0.0, 0.12, 1.24)), 42.0

    # --- ENVIRONMENT 7: DEEP OCEAN MARIANA BATHYSPHERE (SINGLE VIRAL CINEMA) ---
    elif env == "ocean_abyss_sub":
        mat_abyss = _make_mat("AbyssRock", "#091829", roughness=0.88)
        mat_sub_hull = _make_mat("SubTitanium", "#E2E8F0", roughness=0.26, metallic=0.72)
        mat_sub_trim = _make_mat("SubCoral", "#E84545", roughness=0.35, metallic=0.25)
        mat_dome = _make_mat("SubDome", "#7DD3FC", roughness=0.06, metallic=0.1, emission_hex="#38BDF8", emission_strength=1.6, alpha=0.62)
        mat_beam = _make_mat("SubBeam", "#BAE6FD", emission_hex="#38BDF8", emission_strength=1.8, alpha=0.14)
        mat_bio_c = _make_mat("BioCyan", "#22D3EE", emission_hex="#22D3EE", emission_strength=5.5)
        mat_bio_m = _make_mat("BioMagenta", "#EC4899", emission_hex="#F472B6", emission_strength=4.8)

        # Towering abyssal trench cliffs flanking both sides
        for cx, cy, cz, sx, sy, sz in [
            (-2.4, 2.2, 0.8, 2.2, 3.8, 6.2),
            (2.5, 2.6, 0.6, 2.4, 3.8, 6.0),
            (-1.9, 5.2, 1.8, 3.2, 2.6, 7.2),
            (2.1, 5.5, 1.5, 3.0, 2.6, 6.8),
        ]:
            _add_cube(f"Cliff_{cx}_{cy}", (cx, cy, cz), (sx, sy, sz), mat_abyss, rot=(0.08, -0.05, cx * 0.2), bevel=0.22, smooth=True)

        # Deep-sea titanium explorer submarine descending smoothly
        sub_root = bpy.data.objects.new("SubRoot", None)
        bpy.context.collection.objects.link(sub_root)
        sub_root.location = (0.0, 0.9, 1.65)
        _add_sphere("SubBody", (0.0, 0.0, 0.0), 0.68, mat_sub_hull, scale=(1.05, 1.35, 0.92), parent=sub_root)
        _add_cyl("SubStripe", (0.0, 0.12, 0.0), 0.70, 0.16, mat_sub_trim, rot=(math.pi / 2, 0.0, 0.0), parent=sub_root)
        _add_sphere("SubViewport", (0.0, -0.72, -0.02), 0.44, mat_dome, parent=sub_root)
        _add_cyl("SubFinL", (-0.72, 0.35, 0.0), 0.16, 0.46, mat_sub_trim, rot=(math.pi / 2, 0.0, 0.0), parent=sub_root)
        _add_cyl("SubFinR", (0.72, 0.35, 0.0), 0.16, 0.46, mat_sub_trim, rot=(math.pi / 2, 0.0, 0.0), parent=sub_root)
        # Dual glowing searchlight cones cutting the abyss
        for lx in (-0.36, 0.36):
            _add_sphere(f"SubLamp_{lx}", (lx, -0.82, -0.24), 0.08, mat_bio_c, parent=sub_root)
            _add_cone(f"SubCone_{lx}", (lx * 1.35, -2.35, -0.58), 0.72, 0.08, 3.1, mat_beam, rot=(math.radians(-78), 0.0, 0.0), parent=sub_root, cast_shadow=False)

        sub_root.keyframe_insert(data_path="location", frame=1)
        sub_root.location = (0.06, 0.42, 1.18)
        sub_root.keyframe_insert(data_path="location", frame=total_frames)

        # Physical 3D vertical depth-scale ruler on left edge showing real descent (0m -> 4.000m -> 8.500m -> 10.900m)
        mat_ruler = _make_mat("DepthRuler", "#38BDF8", emission_hex="#38BDF8", emission_strength=3.2)
        mat_marker = _make_mat("DepthNeedle", "#F59E0B", emission_hex="#F59E0B", emission_strength=6.5)
        _add_cube("DepthScaleBar", (-1.02, -0.35, 1.45), (0.025, 0.02, 1.75), mat_ruler)
        for idx_tick, (tz, lbl) in enumerate([(2.18, "0 M"), (1.68, "4.000 M"), (1.18, "8.500 M"), (0.68, "10.900 M")]):
            _add_cube(f"DepthTick_{idx_tick}", (-0.96, -0.35, tz), (0.12, 0.02, 0.018), mat_ruler)
            _add_text_3d(f"DepthLbl_{idx_tick}", lbl, (-0.82, -0.35, tz), 0.055, mat_ruler, align_x="LEFT")
        needle = _add_sphere("DepthNeedleObj", (-1.02, -0.38, 2.02), 0.055, mat_marker)
        needle.keyframe_insert(data_path="location", frame=1)
        needle.location = (-1.02, -0.38, 1.56)
        needle.keyframe_insert(data_path="location", frame=total_frames)

        # Floating bioluminescent particles & drifting abyssal orbs
        for i in range(28):
            ang = i * 1.17
            px = math.sin(ang) * (1.25 + (i % 3) * 0.35)
            py = -0.8 + (i % 7) * 0.72
            pz = 0.2 + (i % 8) * 0.42
            orb = _add_sphere(f"BioOrb_{i}", (px, py, pz), 0.028 + (i % 3) * 0.015, mat_bio_c if i % 3 else mat_bio_m)
            orb.keyframe_insert(data_path="location", frame=1)
            orb.location = (px + 0.18 * math.cos(ang), py, pz + 0.48)
            orb.keyframe_insert(data_path="location", frame=total_frames)

        _add_light("AbyssTop", "AREA", (0.0, 0.0, 4.8), 180.0, "#0284C7", rot=(0.0, 0.0, 0.0), size=4.0)
        _add_light("SubKey", "SPOT", (-1.4, -2.5, 2.6), 240.0, "#38BDF8", rot=(math.radians(65), 0.0, math.radians(-26)), spot_deg=55.0)
        _add_light("SubWarm", "POINT", (0.0, 0.18, 1.55), 85.0, "#F97316")
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.55, -3.55, 1.25)), Vector((0.35, -2.75, 1.48)), Vector((0.0, 0.65, 1.42)), 36.0

    elif env == "ocean_viewport_explorer":
        mat_cabin = _make_mat("CabinHull", "#0E1726", roughness=0.45, metallic=0.65)
        mat_ring = _make_mat("CabinRing", "#334155", roughness=0.28, metallic=0.82)
        mat_amber_g = _make_mat("DepthAmber", "#F59E0B", emission_hex="#F59E0B", emission_strength=4.5)
        mat_cyan_g = _make_mat("OceanGlow", "#22D3EE", emission_hex="#38BDF8", emission_strength=4.2)
        mat_magenta = _make_mat("BioPink", "#F472B6", emission_hex="#EC4899", emission_strength=5.2)

        # Curved submersible cabin interior + giant circular front ocean portal
        _add_cube("CabFloor", (0.0, 0.0, -0.05), (3.6, 4.2, 0.1), mat_cabin)
        _add_cube("CabWallL", (-1.6, 0.2, 1.45), (0.18, 4.2, 3.2), mat_cabin)
        _add_cube("CabWallR", (1.6, 0.2, 1.45), (0.18, 4.2, 3.2), mat_cabin)
        _add_cyl("PortalRing", (0.0, 1.45, 1.52), 1.12, 0.22, mat_ring, rot=(math.pi / 2, 0.0, 0.0), vertices=64)
        _add_cyl("PortalInnerGlow", (0.0, 1.58, 1.52), 0.98, 0.06, _make_mat("DeepSeaBackdrop", "#03152A", emission_hex="#07264A", emission_strength=1.8), rot=(math.pi / 2, 0.0, 0.0), vertices=64)

        # Glowing depth readout panel inside cabin
        _add_cube("DepthBox", (0.78, 0.55, 1.12), (0.58, 0.14, 0.34), mat_cabin, rot=(0.0, 0.0, math.radians(-24)), bevel=0.02)
        _add_text_3d("DepthVal", str(spec.get("diegetic_metric") or "4.000 M"), (0.76, 0.47, 1.12), 0.095, mat_amber_g, rot=(math.pi / 2, 0.0, math.radians(-24)))

        # Glowing bioluminescent creatures drifting right outside the glass dome!
        for j in range(6):
            jx = -0.58 + j * 0.24
            jz = 1.25 + (j % 3) * 0.28
            j_orb = _add_sphere(f"OutBio_{j}", (jx, 1.42, jz), 0.075, mat_cyan_g if j % 2 == 0 else mat_magenta)
            j_orb.keyframe_insert(data_path="location", frame=1)
            j_orb.location = (jx + 0.16, 1.42, jz + 0.26)
            j_orb.keyframe_insert(data_path="location", frame=total_frames)

        # Stylized 3D Explorer inside the cabin reacting with wonder!
        _build_stylized_ece(
            (-0.18, -0.05, 0.0),
            math.radians(22),
            total_frames=total_frames,
            emotion=emotion,
            is_speaking=is_ece_speaking,
            reaching_console=True,
        )
        _add_light("PortalOceanLight", "AREA", (0.0, 1.25, 1.55), 175.0, "#38BDF8", rot=(math.radians(-85), 0.0, 0.0), size=1.5)
        _add_light("CabinWarmKey", "AREA", (0.95, -1.1, 1.85), 95.0, "#FB923C", rot=(math.radians(68), 0.0, math.radians(38)), size=1.0)
        _add_light("FaceFill", "AREA", (-0.85, -1.35, 1.72), 85.0, "#7DD3FC", rot=(math.radians(74), 0.0, math.radians(-30)), size=1.1)
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.34, -1.82, 1.58)), Vector((0.22, -1.45, 1.56)), Vector((-0.02, 0.25, 1.52)), 44.0

    elif env == "ocean_biolum_creature":
        # Breathtaking 3D macro of pulsing bioluminescent deep-sea crown jellyfish (Atolla)
        mat_bell = _make_mat("JellyBell", "#0EA5E9", roughness=0.08, emission_hex="#22D3EE", emission_strength=3.6, alpha=0.82)
        mat_core = _make_mat("JellyCore", "#EC4899", roughness=0.1, emission_hex="#F43F5E", emission_strength=6.8)
        mat_ring = _make_mat("JellyRing", "#A855F7", roughness=0.12, emission_hex="#C084FC", emission_strength=5.4)
        mat_tent = _make_mat("JellyTent", "#38BDF8", roughness=0.15, emission_hex="#38BDF8", emission_strength=2.8)

        j_root = bpy.data.objects.new("JellyRoot", None)
        bpy.context.collection.objects.link(j_root)
        j_root.location = (0.0, 0.6, 1.55)
        bell = _add_sphere("JellyBellMesh", (0.0, 0.0, 0.14), 0.56, mat_bell, scale=(1.15, 1.15, 0.68), parent=j_root)
        _add_sphere("JellyCoreMesh", (0.0, 0.0, 0.08), 0.28, mat_core, scale=(1.0, 1.0, 0.72), parent=j_root)
        # Pulsing radial bioluminescent crown ring (12 glowing nodes)
        for k in range(12):
            ang = k * (2.0 * math.pi / 12.0)
            rx, ry = 0.54 * math.cos(ang), 0.54 * math.sin(ang)
            _add_sphere(f"CrownNode_{k}", (rx, ry, -0.02), 0.055, mat_ring if k % 2 == 0 else mat_core, parent=j_root)
            # Trailing glowing tentacles
            t_obj = _add_cyl(f"Tentacle_{k}", (rx * 0.78, ry * 0.78, -0.68), 0.014, 1.15, mat_tent, parent=j_root)
            for f in range(1, total_frames + 1, max(3, total_frames // 18)):
                tt = (f - 1) / max(1.0, float(total_frames - 1))
                sway = math.radians(14.0 * math.sin(tt * 2.0 * math.pi * 2.0 + k * 0.6))
                t_obj.rotation_euler = Euler((sway, sway * 0.5, 0.0), "XYZ")
                t_obj.keyframe_insert(data_path="rotation_euler", frame=f)

        # Rhythmic jellyfish propulsion pulse!
        for f in range(1, total_frames + 1, max(3, total_frames // 20)):
            tt = (f - 1) / max(1.0, float(total_frames - 1))
            pulse = 1.0 + 0.14 * math.sin(tt * 2.0 * math.pi * 2.2)
            bell.scale = (1.15 * pulse, 1.15 * pulse, 0.68 / pulse)
            bell.keyframe_insert(data_path="scale", frame=f)
            j_root.location = (0.08 * math.sin(tt * math.pi), 0.6, 1.38 + 0.36 * tt)
            j_root.keyframe_insert(data_path="location", frame=f)

        # Sparkling deep-sea plankton bokeh
        for i in range(32):
            a = i * 0.93
            sp = _add_sphere(f"Plankton_{i}", (math.sin(a) * 1.4, 0.2 + (i % 6) * 0.5, 0.3 + (i % 9) * 0.32), 0.022, mat_tent if i % 2 else mat_ring)
            sp.keyframe_insert(data_path="location", frame=1)
            sp.location = (sp.location.x + 0.14 * math.cos(a), sp.location.y, sp.location.z + 0.32)
            sp.keyframe_insert(data_path="location", frame=total_frames)

        _add_light("JellyCyanKey", "AREA", (-1.1, -1.6, 2.2), 145.0, "#22D3EE", rot=(math.radians(65), 0.0, math.radians(-30)), size=1.5)
        _add_light("JellyPinkRim", "AREA", (1.2, 0.4, 1.8), 140.0, "#EC4899", rot=(math.radians(78), 0.0, math.radians(120)), size=1.3)
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.45, -2.35, 1.42)), Vector((0.38, -1.85, 1.62)), Vector((0.0, 0.6, 1.52)), 46.0

    elif env == "ocean_vent_discovery":
        # Seabed hydrothermal chimney glowing ember-coral + ascending thermal light rings + depth finale
        mat_seabed = _make_mat("SeabedRock", "#0B1524", roughness=0.9)
        mat_chimney = _make_mat("VentChimney", "#1C2433", roughness=0.82)
        mat_lava = _make_mat("VentEmber", "#F97316", emission_hex="#EF4444", emission_strength=7.5)
        mat_plume = _make_mat("VentPlume", "#38BDF8", emission_hex="#0EA5E9", emission_strength=2.2, alpha=0.22)

        _add_cube("Seabed", (0.0, 1.0, -0.05), (8.0, 8.0, 0.2), mat_seabed)
        # Sculpted mineral chimneys
        _add_cone("MainChimney", (0.0, 1.25, 0.88), 0.62, 0.24, 1.85, mat_chimney)
        _add_cone("SideChimneyL", (-0.75, 1.55, 0.55), 0.38, 0.16, 1.25, mat_chimney)
        _add_cone("SideChimneyR", (0.72, 1.42, 0.62), 0.42, 0.18, 1.35, mat_chimney)
        # Molten thermal fissures & glowing core mouth
        _add_sphere("VentCoreGlow", (0.0, 1.25, 1.80), 0.22, mat_lava)
        _add_sphere("VentGlowL", (-0.75, 1.55, 1.15), 0.12, mat_lava)
        _add_sphere("VentGlowR", (0.72, 1.42, 1.28), 0.14, mat_lava)

        # Rising shimmering bioluminescent thermal plume spheres
        for i in range(18):
            p_orb = _add_sphere(f"Plume_{i}", (0.14 * math.sin(i * 1.3), 1.25 + 0.1 * math.cos(i), 1.85 + (i % 6) * 0.22), 0.12 + (i % 4) * 0.04, mat_plume)
            p_orb.keyframe_insert(data_path="location", frame=1)
            p_orb.location = (p_orb.location.x * 1.4, p_orb.location.y, p_orb.location.z + 1.15)
            p_orb.keyframe_insert(data_path="location", frame=total_frames)

        _add_text_3d("DepthBadge3D", "10.900 METRE · MARİANA", (0.0, 0.92, 2.38), 0.115, mat_cyan)
        # Seafloor basalt boulders & glowing hydrothermal tube-worm ecology clusters
        mat_worm_stem = _make_mat("TubeWormStem", "#CBD5E1", roughness=0.45)
        mat_worm_plume = _make_mat("TubeWormPlume", "#F43F5E", emission_hex="#FB7185", emission_strength=4.5)
        for bi, (bx, by, br) in enumerate([(-1.25, 0.9, 0.34), (1.18, 0.85, 0.38), (-0.55, 0.52, 0.24), (0.62, 0.48, 0.22)]):
            _add_sphere(f"BasaltRock_{bi}", (bx, by, 0.06), br, mat_seabed, scale=(1.35, 1.1, 0.65))
        for wi in range(10):
            wx = -0.95 + wi * 0.21
            wy = 0.62 + (wi % 3) * 0.16
            wh = 0.28 + (wi % 4) * 0.08
            _add_cyl(f"TubeStem_{wi}", (wx, wy, wh * 0.5), 0.022, wh, mat_worm_stem, rot=(0.08 * math.sin(wi), 0.06 * math.cos(wi), 0.0))
            _add_sphere(f"TubeTip_{wi}", (wx, wy, wh + 0.03), 0.036, mat_worm_plume)
        _add_light("VentOrange", "POINT", (0.0, 1.05, 1.95), 280.0, "#F97316")
        _add_light("AbyssCyanFill", "AREA", (-1.4, -1.5, 2.8), 160.0, "#38BDF8", rot=(math.radians(55), 0.0, math.radians(-30)), size=2.2)
        cam_start, cam_end, cam_target, lens_mm = Vector((0.35, -2.55, 1.22)), Vector((-0.28, -2.05, 1.98)), Vector((0.0, 1.25, 1.48)), 38.0

    elif env == "ocean_predator_alarm":
        # Cause-and-effect scene: Atolla jellyfish firing pulsing concentric alarm shockwave rings that illuminate an approaching abyssal predator!
        mat_wave_c = _make_mat("AlarmWaveCyan", "#22D3EE", emission_hex="#38BDF8", emission_strength=6.2, alpha=0.55)
        mat_wave_r = _make_mat("AlarmWaveRed", "#F43F5E", emission_hex="#EF4444", emission_strength=7.2, alpha=0.65)
        mat_pred = _make_mat("AbyssPredator", "#09111E", roughness=0.35, metallic=0.15)
        mat_pred_eye = _make_mat("PredatorEye", "#FACC15", emission_hex="#F59E0B", emission_strength=7.5)
        mat_jcore = _make_mat("AlarmCore", "#EC4899", emission_hex="#F472B6", emission_strength=7.0)

        # Glowing Atolla alarm emitter at left-foreground
        _add_sphere("AlarmJellyBell", (-0.42, 0.25, 1.42), 0.28, mat_wave_c, scale=(1.15, 1.15, 0.65))
        _add_sphere("AlarmJellyCore", (-0.42, 0.25, 1.38), 0.14, mat_jcore)

        # 4 expanding concentric alarm light rings sweeping across the frame
        for ri in range(4):
            ring = _add_cyl(
                f"AlarmRing_{ri}",
                (-0.42, 0.25, 1.40),
                0.35 + ri * 0.18,
                0.035,
                mat_wave_r if ri % 2 == 0 else mat_wave_c,
                rot=(math.pi / 2, 0.0, math.radians(-22)),
                vertices=64,
            )
            ring.scale = (0.45, 0.45, 1.0)
            ring.keyframe_insert(data_path="scale", frame=1)
            ring.scale = (2.15 + ri * 0.45, 2.15 + ri * 0.45, 1.0)
            ring.keyframe_insert(data_path="scale", frame=total_frames)

        # Dark deep-sea predator silhouette retreating/turning away in upper-right background!
        pred_root = bpy.data.objects.new("PredatorRoot", None)
        bpy.context.collection.objects.link(pred_root)
        pred_root.location = (0.72, 2.35, 1.82)
        _add_sphere("PredBody", (0.0, 0.0, 0.0), 0.55, mat_pred, scale=(1.75, 0.62, 0.58), parent=pred_root)
        _add_cone("PredTail", (0.95, 0.0, 0.0), 0.36, 0.04, 0.72, mat_pred, rot=(0.0, 0.0, -math.pi / 2), parent=pred_root)
        _add_sphere("PredEyeL", (-0.62, -0.26, 0.10), 0.055, mat_pred_eye, parent=pred_root)
        pred_root.keyframe_insert(data_path="location", frame=1)
        pred_root.location = (0.36, 1.95, 1.96)
        pred_root.keyframe_insert(data_path="location", frame=total_frames)

        _add_text_3d("AlarmGauge", "8.500 M · BİYOLÜMİNESANS ALARMI", (0.0, 0.85, 2.34), 0.088, mat_wave_c)
        _add_light("AlarmPulseLight", "POINT", (-0.42, -0.25, 1.45), 320.0, "#F43F5E")
        _add_light("PredatorRim", "SPOT", (-0.8, 0.2, 2.4), 260.0, "#22D3EE", rot=(math.radians(62), 0.0, math.radians(-42)), spot_deg=60.0)
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.25, -2.55, 1.48)), Vector((0.28, -2.15, 1.60)), Vector((0.10, 0.95, 1.56)), 40.0

    elif env == "ocean_trench_ascent":
        # Finale: dramatic upward vista from glowing Mariana trench canyon floor past rising bubbles toward distant blue ocean surface
        mat_canyon = _make_mat("CanyonWall", "#081424", roughness=0.9)
        mat_bubble = _make_mat("AscentBubble", "#BAE6FD", emission_hex="#38BDF8", emission_strength=3.2, alpha=0.52)
        mat_sunshaft = _make_mat("SurfaceLight", "#0284C7", emission_hex="#38BDF8", emission_strength=2.6, alpha=0.22)
        mat_floor_g = _make_mat("TrenchEmber", "#F97316", emission_hex="#FB923C", emission_strength=5.0)

        for cx, cy, cz, sx, sy, sz in [
            (-1.95, 1.6, 1.8, 1.6, 3.2, 6.2),
            (1.95, 1.8, 1.8, 1.6, 3.2, 6.2),
            (0.0, 3.8, 0.2, 5.2, 2.6, 0.6),
        ]:
            _add_cube(f"TrenchWall_{cx}_{cz}", (cx, cy, cz), (sx, sy, sz), mat_canyon, bevel=0.18, smooth=True)
        # Distant glowing ocean surface light shafts streaming down from above
        for si in (-0.45, 0.0, 0.45):
            _add_cone(f"SunShaft_{si}", (si, 1.85, 3.65), 0.95, 0.22, 4.2, mat_sunshaft, cast_shadow=False)
        # Warm glowing fissure far below
        _add_sphere("TrenchFloorGlow", (0.0, 1.5, 0.15), 0.36, mat_floor_g, scale=(1.8, 1.0, 0.28))
        # Ascending streams of glowing marine bubbles
        for i in range(26):
            bx = math.sin(i * 1.4) * 0.95
            by = 0.6 + (i % 5) * 0.45
            bz = 0.35 + (i % 8) * 0.42
            bub = _add_sphere(f"RiseBub_{i}", (bx, by, bz), 0.032 + (i % 3) * 0.014, mat_bubble)
            bub.keyframe_insert(data_path="location", frame=1)
            bub.location = (bx + 0.12 * math.cos(i), by, bz + 1.35)
            bub.keyframe_insert(data_path="location", frame=total_frames)
        _add_text_3d("UnexploredStat", "%80 KEŞFEDİLMEDİ", (0.0, 1.35, 2.38), 0.12, mat_bubble)
        _add_light("SurfaceShaftKey", "AREA", (0.0, 1.2, 5.2), 340.0, "#38BDF8", rot=(0.0, 0.0, 0.0), size=3.6)
        _add_light("FloorEmberUp", "POINT", (0.0, 1.2, 0.45), 140.0, "#F97316")
        cam_start, cam_end, cam_target, lens_mm = Vector((0.0, -2.35, 0.92)), Vector((0.0, -1.95, 1.58)), Vector((0.0, 1.5, 2.35)), 34.0

    # --- ENVIRONMENT 8: SPACE / SOLAR ECLIPSE ORBITAL MECHANICS (ZERO JELLYFISH!) ---
    elif env == "space_eclipse_orbit":
        mat_sun = _make_mat("SunPhotosphere", "#FDB813", emission_hex="#F59E0B", emission_strength=9.5)
        mat_earth = _make_mat("EarthBlue", "#1D4ED8", roughness=0.42, metallic=0.05)
        mat_land = _make_mat("EarthLand", "#10B981", roughness=0.72)
        mat_moon = _make_mat("MoonRegolith", "#94A3B8", roughness=0.88)
        mat_orbit = _make_mat("OrbitRingIce", "#8ED8F8", emission_hex="#8ED8F8", emission_strength=4.2)
        mat_tilt = _make_mat("TiltRingAmber", "#E5A94C", emission_hex="#E5A94C", emission_strength=5.0)
        mat_star = _make_mat("SpaceStar", "#F7F5F0", emission_hex="#FFFFFF", emission_strength=5.5)

        # Deep cosmos starfield
        for i in range(42):
            sx = math.sin(i * 1.73) * 3.8
            sy = 3.2 + (i % 7) * 0.75
            sz = -0.5 + (i % 11) * 0.42
            _add_sphere(f"Star_{i}", (sx, sy, sz), 0.014 + (i % 3) * 0.006, mat_star)

        # Distant glowing Sun on left horizon
        _add_sphere("SunBody", (-1.55, 2.8, 1.75), 0.68, mat_sun)
        # Earth at center with subtle continent patches & axial spin
        earth_root = bpy.data.objects.new("EarthRoot", None)
        bpy.context.collection.objects.link(earth_root)
        earth_root.location = (0.12, 0.85, 1.35)
        _add_sphere("EarthCore", (0.0, 0.0, 0.0), 0.42, mat_earth, parent=earth_root)
        _add_sphere("EarthPatch1", (0.14, -0.34, 0.14), 0.16, mat_land, scale=(1.3, 0.4, 0.9), parent=earth_root)
        _add_sphere("EarthPatch2", (-0.18, -0.33, -0.08), 0.14, mat_land, scale=(1.1, 0.4, 1.2), parent=earth_root)
        earth_root.keyframe_insert(data_path="rotation_euler", frame=1)
        earth_root.rotation_euler = Euler((0.0, 0.0, math.radians(65)), "XYZ")
        earth_root.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        # Ecliptic plane ring (ice-blue) vs Moon's 5.1° tilted orbital ring (warm amber) — crisp hollow torus rings!
        _add_torus("EclipticRing", (0.12, 0.85, 1.35), 1.05, 0.018, mat_orbit, rot=(math.radians(82), 0.0, 0.0))
        _add_torus("LunarTiltRing", (0.12, 0.85, 1.35), 1.05, 0.022, mat_tilt, rot=(math.radians(72), math.radians(14), 0.0))

        # Moon orbiting smoothly along the tilted plane toward alignment node
        moon = _add_sphere("MoonBody", (-0.68, 0.35, 1.58), 0.14, mat_moon)
        for f in range(1, total_frames + 1, max(3, total_frames // 20)):
            tt = (f - 1) / max(1.0, float(total_frames - 1))
            ang = math.radians(-145 + 95 * tt)
            moon.location = (0.12 + 0.98 * math.cos(ang), 0.85 + 0.72 * math.sin(ang), 1.35 + 0.24 * math.sin(ang))
            moon.keyframe_insert(data_path="location", frame=f)

        _add_text_3d("OrbitLabel", str(spec.get("diegetic_metric") or "5.1° YÖRÜNGE EĞİMİ"), (0.0, 0.55, 2.28), 0.105, mat_orbit)
        _add_light("SunKey", "POINT", (-1.35, 1.8, 1.85), 520.0, "#FDE68A")
        _add_light("CosmosFill", "AREA", (1.2, -1.6, 2.2), 95.0, "#8ED8F8", rot=(math.radians(65), 0.0, math.radians(32)), size=2.0)
        cam_start, cam_end, cam_target, lens_mm = Vector((0.35, -2.55, 1.68)), Vector((-0.28, -1.98, 1.48)), Vector((0.0, 0.95, 1.45)), 38.0

    elif env == "space_eclipse_totality":
        # Total Solar Eclipse: obsidian Moon disc occluding radiant blazing pearly-gold solar corona + diamond ring
        mat_moon_dark = _make_mat("EclipseMoon", "#05070B", roughness=0.95)
        mat_corona_in = _make_mat("CoronaInner", "#FFFBEB", emission_hex="#FEF3C7", emission_strength=11.0)
        mat_corona_out = _make_mat("CoronaOuter", "#F59E0B", emission_hex="#E5A94C", emission_strength=5.2, alpha=0.45)
        mat_diamond = _make_mat("DiamondRing", "#FFFFFF", emission_hex="#8ED8F8", emission_strength=16.0)
        mat_star = _make_mat("TotalityStar", "#E2E8F0", emission_hex="#F7F5F0", emission_strength=4.5)

        for i in range(38):
            _add_sphere(f"TotStar_{i}", (math.sin(i * 2.1) * 2.9, 3.2 + (i % 5) * 0.5, 0.2 + (i % 10) * 0.34), 0.012, mat_star)

        # Inner bright solar limb + radial sweeping plasma corona petals
        _add_sphere("SunCoronaCore", (0.0, 1.52, 1.54), 0.61, mat_corona_in)
        corona_root = bpy.data.objects.new("CoronaRoot", None)
        bpy.context.collection.objects.link(corona_root)
        corona_root.location = (0.0, 1.62, 1.54)
        for k in range(16):
            ang = k * (2.0 * math.pi / 16.0)
            r_len = 0.92 + (k % 3) * 0.28
            _add_cone(
                f"CoronaRay_{k}",
                (math.cos(ang) * 0.65, 0.0, math.sin(ang) * 0.65),
                0.24,
                0.02,
                r_len,
                mat_corona_out,
                rot=(0.0, math.pi / 2 - ang, 0.0),
                parent=corona_root,
                cast_shadow=False,
            )
        corona_root.keyframe_insert(data_path="rotation_euler", frame=1)
        corona_root.rotation_euler = Euler((0.0, math.radians(24), 0.0), "XYZ")
        corona_root.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        # Dark Moon disc gliding precisely into totality + flashing diamond-ring highlight!
        moon_occ = _add_sphere("EclipseMoonDisc", (-0.16, 1.25, 1.54), 0.59, mat_moon_dark)
        moon_occ.keyframe_insert(data_path="location", frame=1)
        moon_occ.location = (0.0, 1.25, 1.54)
        moon_occ.keyframe_insert(data_path="location", frame=total_frames)

        diamond = _add_sphere("DiamondFlash", (0.56, 1.32, 1.68), 0.095, mat_diamond)
        for f in range(1, total_frames + 1, max(3, total_frames // 16)):
            tt = (f - 1) / max(1.0, float(total_frames - 1))
            s = 1.45 * math.exp(-((tt - 0.35) ** 2) / 0.08) + 0.22
            diamond.scale = (s, s, s)
            diamond.keyframe_insert(data_path="scale", frame=f)

        _add_text_3d("TotalityTitle", str(spec.get("diegetic_metric") or "TAM GÜNEŞ TUTULMASI"), (0.0, 0.95, 2.42), 0.098, mat_corona_in)
        _add_light("CoronaAmber", "POINT", (0.0, 0.85, 1.54), 260.0, "#F59E0B")
        _add_light("CoronaIce", "POINT", (0.55, 0.90, 1.68), 180.0, "#8ED8F8")
        cam_start, cam_end, cam_target, lens_mm = Vector((0.0, -2.35, 1.50)), Vector((0.0, -1.78, 1.54)), Vector((0.0, 1.35, 1.54)), 44.0

    elif env == "space_eclipse_shadow":
        # Low-orbit Earth vista showing the dark circular lunar umbra shadow sweeping across curved atmosphere
        mat_planet = _make_mat("OrbitalEarth", "#0F3D6E", roughness=0.48)
        mat_atmo = _make_mat("AtmoGlow", "#8ED8F8", emission_hex="#38BDF8", emission_strength=4.5, alpha=0.35)
        mat_umbra = _make_mat("UmbraShadow", "#05070C", roughness=0.98)
        mat_track = _make_mat("ShadowTrack", "#E5A94C", emission_hex="#F59E0B", emission_strength=5.5)

        _add_sphere("BigEarth", (0.0, 2.8, -0.85), 2.55, mat_planet)
        _add_sphere("EarthAtmoRim", (0.0, 2.88, -0.85), 2.63, mat_atmo)
        # Moving circular umbra shadow sweeping along the golden totality track
        umbra = _add_sphere("UmbraSpot", (-0.65, 0.52, 0.92), 0.34, mat_umbra, scale=(1.2, 0.35, 1.0))
        umbra.keyframe_insert(data_path="location", frame=1)
        umbra.location = (0.68, 0.56, 1.08)
        umbra.keyframe_insert(data_path="location", frame=total_frames)
        # Glowing totality path markers
        for ti in range(7):
            tx = -0.82 + ti * 0.27
            _add_sphere(f"TrackDot_{ti}", (tx, 0.56, 0.88 + ti * 0.032), 0.026, mat_track)

        _add_text_3d("ShadowSpeed", str(spec.get("diegetic_metric") or "GÖLGE HIZI · 2.400 KM/SA"), (0.0, 0.35, 2.24), 0.092, mat_track)
        _add_light("OrbitalSun", "AREA", (-2.2, -1.2, 3.2), 340.0, "#FEF3C7", rot=(math.radians(52), 0.0, math.radians(-38)), size=2.4)
        _add_light("AtmoBlue", "AREA", (1.6, 0.2, 2.5), 140.0, "#8ED8F8", rot=(math.radians(60), 0.0, math.radians(40)), size=2.0)
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.35, -2.15, 1.72)), Vector((0.35, -1.85, 1.56)), Vector((0.0, 0.85, 1.12)), 38.0

    # --- ENVIRONMENT 9: CINEMA / BIOGRAPHY 35MM PROJECTOR, STAGE & FILMSTRIP (ZERO JELLYFISH!) ---
    elif env == "cinema_bio_projector":
        # Classic dark cinema booth with brushed brass 35mm film projector, spinning reels & volumetric golden beam
        mat_booth = _make_mat("BoothGraphite", "#0C0E14", roughness=0.78)
        mat_metal = _make_mat("ProjectorSteel", "#27303F", roughness=0.32, metallic=0.82)
        mat_gold = _make_mat("CinemaBrass", "#E5A94C", roughness=0.26, metallic=0.88)
        mat_lens_g = _make_mat("ProjectorLens", "#FFFBEB", emission_hex="#FDE68A", emission_strength=14.0)
        mat_beam = _make_mat("ProjectorBeam", "#FDE68A", emission_hex="#E5A94C", emission_strength=1.8, alpha=0.14)
        mat_dust = _make_mat("CinemaDust", "#FEF3C7", emission_hex="#F7F5F0", emission_strength=3.2)

        _add_cube("BoothFloor", (0.0, 0.0, -0.05), (6.0, 6.0, 0.1), mat_booth)
        _add_cube("BoothBack", (0.0, 2.4, 1.8), (6.0, 0.2, 4.0), mat_booth)
        # Projector pedestal & precision housing
        _add_cyl("ProjStand", (-0.18, 0.45, 0.55), 0.14, 1.10, mat_metal)
        _add_cube("ProjBody", (-0.18, 0.45, 1.24), (0.64, 0.42, 0.44), mat_metal, bevel=0.03)
        _add_cyl("ProjLens", (0.28, 0.45, 1.24), 0.11, 0.34, mat_gold, rot=(0.0, math.pi / 2, 0.0))
        _add_sphere("ProjLampGlow", (0.46, 0.45, 1.24), 0.095, mat_lens_g)
        # Sweeping amber cinema light cone cutting across frame!
        _add_cone("ProjLightCone", (1.85, 0.45, 1.24), 0.78, 0.09, 2.75, mat_beam, rot=(0.0, -math.pi / 2, 0.0), cast_shadow=False)

        # Dual giant rotating 35mm brass film reels on top of projector!
        for rx, rz, rname in ((-0.42, 1.72, "FilmReelA"), (0.08, 1.72, "FilmReelB")):
            reel = _add_cyl(rname, (rx, 0.42, rz), 0.26, 0.055, mat_gold, rot=(math.pi / 2, 0.0, 0.0), vertices=48)
            _add_cube(f"{rname}_S1", (0.0, 0.0, 0.03), (0.46, 0.04, 0.02), mat_booth, parent=reel)
            _add_cube(f"{rname}_S2", (0.0, 0.0, 0.03), (0.04, 0.46, 0.02), mat_booth, parent=reel)
            reel.keyframe_insert(data_path="rotation_euler", frame=1)
            reel.rotation_euler = Euler((math.pi / 2, math.pi * 5.0, 0.0), "XYZ")
            reel.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        # Floating golden film-dust motes inside projection beam
        for i in range(24):
            dx = 0.4 + (i % 8) * 0.22
            dy = 0.25 + ((i * 3) % 5) * 0.10
            dz = 0.85 + (i % 6) * 0.15
            mote = _add_sphere(f"Dust_{i}", (dx, dy, dz), 0.012 + (i % 2) * 0.006, mat_dust)
            mote.keyframe_insert(data_path="location", frame=1)
            mote.location = (dx + 0.14, dy, dz + 0.18 * math.sin(i))
            mote.keyframe_insert(data_path="location", frame=total_frames)

        _add_text_3d("CinemaHeader", str(spec.get("diegetic_metric") or "35MM SİNEMA ARŞİVİ"), (0.0, 0.25, 2.08), 0.088, mat_gold)
        _add_light("ProjWarmKey", "AREA", (0.95, -1.25, 2.1), 195.0, "#E5A94C", rot=(math.radians(65), 0.0, math.radians(32)), size=1.4)
        _add_light("BoothCoolRim", "AREA", (-1.5, 1.4, 2.2), 110.0, "#8ED8F8", rot=(math.radians(60), 0.0, math.radians(-135)), size=1.6)
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.45, -2.35, 1.56)), Vector((0.35, -1.85, 1.48)), Vector((0.10, 0.45, 1.38)), 42.0

    elif env == "cinema_bio_stage":
        # Prestigious theater / film soundstage with dark velvet drapes, warm amber spotlight, brass mic & animated clapperboard
        mat_stage_fl = _make_mat("StageWood", "#171411", roughness=0.42, metallic=0.12)
        mat_curtain = _make_mat("VelvetCurtain", "#2B0D14", roughness=0.88)
        mat_gold = _make_mat("StageGold", "#E5A94C", roughness=0.25, metallic=0.86)
        mat_slate = _make_mat("SlateBlack", "#0B0D12", roughness=0.45)
        mat_stripe = _make_mat("SlateWhite", "#F7F5F0", emission_hex="#F7F5F0", emission_strength=1.2)
        mat_spot = _make_mat("StageSpotCone", "#FEF3C7", emission_hex="#E5A94C", emission_strength=1.6, alpha=0.11)

        _add_cube("StageFloor", (0.0, 0.4, -0.05), (6.0, 5.0, 0.1), mat_stage_fl)
        # Sculpted velvet backdrop pleats
        for ci in range(-4, 5):
            _add_cyl(f"Curtain_{ci}", (ci * 0.44, 2.15, 1.85), 0.25, 3.8, mat_curtain, vertices=24)
        # Dramatic overhead golden spotlight shaft
        _add_cone("SpotBeam", (0.0, 0.45, 1.85), 1.05, 0.18, 3.6, mat_spot, cast_shadow=False)

        # Vintage brass cinema microphone stand at center-left
        _add_cyl("MicBase", (-0.36, 0.55, 0.04), 0.22, 0.06, mat_gold)
        _add_cyl("MicPole", (-0.36, 0.55, 0.78), 0.022, 1.48, mat_gold)
        _add_sphere("MicHead", (-0.36, 0.55, 1.56), 0.095, mat_gold, scale=(0.85, 0.85, 1.25))

        # 3D Director's Clapperboard in foreground right with animated clapping top arm!
        clap_root = bpy.data.objects.new("ClapRoot", None)
        bpy.context.collection.objects.link(clap_root)
        clap_root.location = (0.34, 0.15, 1.16)
        clap_root.rotation_euler = Euler((0.0, 0.0, math.radians(-14)), "XYZ")
        _add_cube("SlateBody", (0.0, 0.0, 0.0), (0.68, 0.04, 0.48), mat_slate, parent=clap_root, bevel=0.01)
        _add_text_3d("SlateTxt", str(spec.get("diegetic_metric") or "SAHNE · 01"), (0.0, -0.028, 0.02), 0.068, mat_stripe, parent=clap_root)
        clap_arm = _add_cube("SlateArm", (0.0, 0.0, 0.28), (0.68, 0.045, 0.085), mat_stripe, parent=clap_root)
        clap_arm.rotation_euler = Euler((0.0, math.radians(26), 0.0), "XYZ")
        clap_arm.keyframe_insert(data_path="rotation_euler", frame=1)
        clap_arm.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
        clap_arm.keyframe_insert(data_path="rotation_euler", frame=max(8, total_frames // 3))
        clap_arm.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        _add_light("StageTopSpot", "SPOT", (0.0, 0.1, 3.8), 420.0, "#FDE68A", rot=(0.0, 0.0, 0.0), spot_deg=44.0)
        _add_light("StageIceBack", "AREA", (-1.5, 1.5, 2.1), 115.0, "#8ED8F8", rot=(math.radians(65), 0.0, math.radians(-135)), size=1.6)
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.28, -2.25, 1.46)), Vector((0.26, -1.72, 1.44)), Vector((0.0, 0.45, 1.28)), 42.0

    elif env == "cinema_bio_filmstrip":
        # Sweeping 3D curved celluloid 35mm film strip ribbon gliding smoothly through obsidian editorial space
        mat_film = _make_mat("CelluloidDark", "#12151E", roughness=0.22, metallic=0.35)
        mat_frame_a = _make_mat("FrameWarm", "#E5A94C", emission_hex="#E5A94C", emission_strength=3.6)
        mat_frame_b = _make_mat("FrameIce", "#8ED8F8", emission_hex="#8ED8F8", emission_strength=3.2)
        mat_trophy = _make_mat("GoldStatue", "#E5A94C", roughness=0.18, metallic=0.92)

        strip_root = bpy.data.objects.new("FilmStripRoot", None)
        bpy.context.collection.objects.link(strip_root)
        strip_root.location = (0.0, 0.85, 1.48)
        for fi in range(9):
            ang = (fi - 4) * 0.24
            fx = math.sin(ang) * 1.45
            fy = math.cos(ang) * 0.85 - 0.85
            fz = (fi - 4) * 0.12
            _add_cube(f"FilmSeg_{fi}", (fx, fy, fz), (0.42, 0.025, 0.34), mat_film, rot=(0.0, 0.0, -ang), parent=strip_root, bevel=0.008)
            _add_cube(f"FilmWin_{fi}", (fx, fy - 0.016, fz), (0.30, 0.01, 0.22), mat_frame_a if fi % 2 == 0 else mat_frame_b, rot=(0.0, 0.0, -ang), parent=strip_root)
        strip_root.keyframe_insert(data_path="rotation_euler", frame=1)
        strip_root.rotation_euler = Euler((0.0, 0.0, math.radians(-22)), "XYZ")
        strip_root.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        # Stylized Golden Cinema Award Trophy silhouette on center pedestal
        _add_cyl("TrophyBase", (0.0, 0.55, 0.68), 0.24, 0.18, mat_film)
        _add_cyl("TrophyColumn", (0.0, 0.55, 1.15), 0.085, 0.78, mat_trophy)
        _add_sphere("TrophyCrown", (0.0, 0.55, 1.62), 0.14, mat_trophy, scale=(0.95, 0.95, 1.25))

        _add_text_3d("CareerStat", str(spec.get("diegetic_metric") or "160+ FİLM · 2 OSCAR"), (0.0, 0.40, 2.28), 0.105, mat_frame_a)
        _add_light("StripGold", "AREA", (1.2, -1.5, 2.2), 210.0, "#FDE68A", rot=(math.radians(65), 0.0, math.radians(32)), size=1.5)
        _add_light("StripIce", "AREA", (-1.3, -1.2, 1.8), 145.0, "#8ED8F8", rot=(math.radians(70), 0.0, math.radians(-35)), size=1.4)
        cam_start, cam_end, cam_target, lens_mm = Vector((0.38, -2.35, 1.48)), Vector((-0.32, -1.82, 1.56)), Vector((0.0, 0.65, 1.45)), 40.0

    # --- ENVIRONMENT 10: HISTORY / PERIOD MARITIME HORIZON (INSPIRED BY 01.PNG SON SEFER) ---
    elif env == "history_period_horizon":
        mat_sea = _make_mat("NorthSea", "#0A1320", roughness=0.22, metallic=0.35)
        mat_hull = _make_mat("IronHull", "#1B222D", roughness=0.62, metallic=0.65)
        mat_lantern = _make_mat("ShipLantern", "#E5A94C", emission_hex="#F59E0B", emission_strength=9.5)
        mat_fog = _make_mat("SeaMist", "#94A3B8", emission_hex="#8ED8F8", emission_strength=1.1, alpha=0.14)

        _add_cube("SeaPlane", (0.0, 2.0, -0.05), (14.0, 14.0, 0.1), mat_sea)
        # Dramatic riveted steel vessel prow & superstructure rising through arctic fog
        ship = bpy.data.objects.new("VesselRoot", None)
        bpy.context.collection.objects.link(ship)
        ship.location = (0.0, 1.65, 0.0)
        _add_cube("ShipHull", (0.0, 0.0, 0.55), (1.35, 3.6, 1.15), mat_hull, bevel=0.06, parent=ship)
        _add_cube("ShipBridge", (0.0, 0.45, 1.45), (1.05, 1.25, 0.85), mat_hull, bevel=0.04, parent=ship)
        _add_cyl("ShipFunnel", (0.0, 0.95, 2.05), 0.24, 0.95, mat_hull, parent=ship)
        _add_sphere("BridgeLantern", (0.0, -0.22, 1.52), 0.11, mat_lantern, parent=ship)
        ship.keyframe_insert(data_path="rotation_euler", frame=1)
        ship.rotation_euler = Euler((math.radians(1.6), math.radians(-2.2), 0.0), "XYZ")
        ship.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        # Drifting atmospheric fog layers
        for fi in range(12):
            fg = _add_sphere(f"Fog_{fi}", (-1.8 + fi * 0.34, 0.4 + (fi % 4) * 0.7, 0.5 + (fi % 3) * 0.4), 0.45, mat_fog, scale=(1.8, 0.8, 0.55))
            fg.keyframe_insert(data_path="location", frame=1)
            fg.location = (fg.location.x + 0.55, fg.location.y, fg.location.z)
            fg.keyframe_insert(data_path="location", frame=total_frames)

        _add_text_3d("PeriodHeader", str(spec.get("diegetic_metric") or "TARİH ARŞİVİ"), (0.0, 0.55, 2.38), 0.10, mat_lantern)
        _add_light("HorizonCold", "AREA", (0.0, 3.5, 3.2), 240.0, "#8ED8F8", rot=(math.radians(-62), 0.0, 0.0), size=3.5)
        _add_light("LanternWarm", "POINT", (0.0, 1.25, 1.52), 260.0, "#E5A94C")
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.38, -2.45, 1.32)), Vector((0.32, -1.92, 1.52)), Vector((0.0, 1.45, 1.38)), 38.0

    # --- ENVIRONMENT 11: EDITORIAL TECH / SCIENCE / GENERAL ARCHITECTURAL STUDIO ---
    elif env in ("tech_editorial_stage", "tech_data_monolith"):
        mat_stage = _make_mat("StudioGraphite", "#0C0E14", roughness=0.45, metallic=0.25)
        mat_prism = _make_mat("OpticalGlass", "#1E293B", roughness=0.12, metallic=0.65)
        mat_ice = _make_mat("StudioIce", "#8ED8F8", emission_hex="#8ED8F8", emission_strength=5.8)
        mat_amb = _make_mat("StudioAmber", "#E5A94C", emission_hex="#E5A94C", emission_strength=6.2)

        _add_cube("EdFloor", (0.0, 0.5, -0.05), (8.0, 8.0, 0.1), mat_stage)
        # Architectural floating obsidian monolith + rotating ice-blue & amber precision rings
        mono = _add_cube("HeroMonolith", (0.0, 0.95, 1.42), (0.72, 0.72, 1.35), mat_prism, rot=(0.0, 0.0, math.radians(24)), bevel=0.05, smooth=True)
        mono.keyframe_insert(data_path="rotation_euler", frame=1)
        mono.rotation_euler = Euler((math.radians(8), math.radians(-6), math.radians(68)), "XYZ")
        mono.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        ring1 = _add_torus("OpticRing1", (0.0, 0.95, 1.42), 0.88, 0.024, mat_ice, rot=(math.radians(72), math.radians(18), 0.0))
        ring1.keyframe_insert(data_path="rotation_euler", frame=1)
        ring1.rotation_euler = Euler((math.radians(72), math.radians(18), math.pi * 1.5), "XYZ")
        ring1.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        ring2 = _add_torus("OpticRing2", (0.0, 0.95, 1.42), 1.08, 0.020, mat_amb, rot=(math.radians(108), math.radians(-22), 0.0))
        ring2.keyframe_insert(data_path="rotation_euler", frame=1)
        ring2.rotation_euler = Euler((math.radians(108), math.radians(-22), -math.pi * 1.2), "XYZ")
        ring2.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        for i in range(18):
            ang = i * 0.72
            sp = _add_sphere(f"Node_{i}", (math.sin(ang) * 1.35, 0.65 + (i % 4) * 0.4, 0.55 + (i % 6) * 0.34), 0.026, mat_ice if i % 2 == 0 else mat_amb)
            sp.keyframe_insert(data_path="location", frame=1)
            sp.location = (sp.location.x, sp.location.y, sp.location.z + 0.32)
            sp.keyframe_insert(data_path="location", frame=total_frames)

        _add_text_3d("EditorialMetric", str(spec.get("diegetic_metric") or "DERİN ANALİZ"), (0.0, 0.42, 2.32), 0.10, mat_ice)
        _add_light("EdIceKey", "AREA", (-1.4, -1.6, 2.4), 210.0, "#8ED8F8", rot=(math.radians(60), 0.0, math.radians(-32)), size=1.8)
        _add_light("EdAmberRim", "AREA", (1.5, 0.6, 2.1), 195.0, "#E5A94C", rot=(math.radians(72), 0.0, math.radians(125)), size=1.5)
        cam_start, cam_end, cam_target, lens_mm = Vector((-0.38, -2.45, 1.46)), Vector((0.35, -1.92, 1.56)), Vector((0.0, 0.92, 1.44)), 40.0

    else:  # transmitter_door or choice_split_ab
        _add_cube("TdFloor", (0.0, 0.0, -0.05), (4.5, 6.0, 0.1), mat_floor)
        _add_cube("TdWall", (0.0, 2.0, 1.6), (4.5, 0.2, 3.6), mat_wall)
        # Heavy Bolted Steel Transmitter Door
        _add_cube("DoorFrame", (0.0, 1.88, 1.38), (1.58, 0.18, 2.52), mat_steel, bevel=0.03)
        _add_cube("DoorSlab", (0.0, 1.82, 1.35), (1.36, 0.14, 2.34), mat_desk, bevel=0.02)
        _add_cyl("DoorWheel", (0.0, 1.72, 1.32), 0.26, 0.05, mat_brass, rot=(math.pi / 2, 0.0, 0.0))
        _add_text_3d("DoorSign", "VERİCİ ODASI · 01", (0.0, 1.73, 2.22), 0.092, mat_red)
        # Rotating crimson emergency beacon above door
        beacon = _add_cyl("Beacon", (0.0, 1.78, 2.66), 0.09, 0.14, mat_red)
        beacon_light = _add_light("BeaconSpot", "SPOT", (0.0, 1.68, 2.66), 240.0, "#EF4444", rot=(math.radians(65), 0.0, 0.0), spot_deg=65.0)
        beacon_light.keyframe_insert(data_path="rotation_euler", frame=1)
        beacon_light.rotation_euler = Euler((math.radians(65), 0.0, math.pi * 2.0), "XYZ")
        beacon_light.keyframe_insert(data_path="rotation_euler", frame=total_frames)

        # Cyan Comms Panel beside door (representing Choice B!)
        _add_cube("CommsBox", (1.05, 1.80, 1.35), (0.44, 0.16, 0.62), mat_steel, bevel=0.02)
        _add_cube("CommsScreen", (1.05, 1.71, 1.42), (0.34, 0.02, 0.30), mat_cyan)

        _build_stylized_ece(
            (-0.18, 0.35, 0.0),
            math.radians(168 if env == "transmitter_door" else 155),
            total_frames=total_frames,
            emotion=emotion,
            holding_flashlight=(env == "transmitter_door"),
        )
        _add_light("DoorRedKey", "AREA", (-1.1, -0.5, 2.1), 115.0, "#EF4444", rot=(math.radians(64), 0.0, math.radians(-35)), size=1.2)
        _add_light("DoorCyanKey", "AREA", (1.3, 0.4, 1.7), 95.0, "#22D3EE", rot=(math.radians(74), 0.0, math.radians(40)), size=1.0)
        if env == "choice_split_ab":
            cam_start, cam_end, cam_target, lens_mm = Vector((0.0, -3.15, 1.52)), Vector((0.0, -2.95, 1.56)), Vector((0.0, 1.6, 1.46)), 34.0
        else:
            cam_start, cam_end, cam_target, lens_mm = Vector((0.0, -2.25, 1.48)), Vector((0.0, -3.15, 1.55)), Vector((0.0, 1.55, 1.45)), 36.0

    # --- CAMERA CHOREOGRAPHY ---
    cam_data = bpy.data.cameras.new("StoryCam")
    cam_data.lens = lens_mm
    cam_data.clip_start = 0.05
    cam_data.clip_end = 100.0
    cam_obj = bpy.data.objects.new("StoryCam", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj

    target_empty = bpy.data.objects.new("CamTarget", None)
    bpy.context.collection.objects.link(target_empty)
    target_empty.location = cam_target
    track = cam_obj.constraints.new(type="TRACK_TO")
    track.target = target_empty
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"

    steps_cam = max(2, total_frames // 15)
    for f in range(1, total_frames + 1, steps_cam):
        t = (f - 1) / max(1.0, float(total_frames - 1))
        # Smooth cubic ease
        ease = t * t * (3.0 - 2.0 * t)
        pos = cam_start.lerp(cam_end, ease)
        if cam_motion in ("handheld_subtle", "subtle_shake"):
            amp = 0.028 if cam_motion == "subtle_shake" else 0.015
            pos.x += amp * math.sin(t * 24.0)
            pos.z += amp * 0.7 * math.cos(t * 19.0)
        cam_obj.location = pos
        cam_obj.keyframe_insert(data_path="location", frame=f)
    cam_obj.location = cam_end
    cam_obj.keyframe_insert(data_path="location", frame=total_frames)


def _configure_render(spec: dict[str, Any], total_frames: int, frames_dir: Path) -> None:
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x = int(spec.get("width", 1080))
    scene.render.resolution_y = int(spec.get("height", 1920))
    scene.render.resolution_percentage = 100
    scene.render.fps = int(spec.get("fps", 30))
    scene.frame_start = int(spec.get("start_frame", 1))
    scene.frame_end = int(spec.get("end_frame", total_frames))

    # Optimized EEVEE Next stylized lighting settings for crisp, speckle-free RTX 3060 Ti 1080x1920 renders
    if hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = int(spec.get("samples", 16))
        if hasattr(scene.eevee, "use_raytracing"):
            scene.eevee.use_raytracing = False
        if hasattr(scene.eevee, "use_shadows"):
            scene.eevee.use_shadows = True
        if hasattr(scene.eevee, "use_shadow_jitter_viewport"):
            scene.eevee.use_shadow_jitter_viewport = False
        if hasattr(scene.eevee, "shadow_ray_count"):
            scene.eevee.shadow_ray_count = 2
        if hasattr(scene.eevee, "shadow_step_count"):
            scene.eevee.shadow_step_count = 6

    # World dark arctic night ambiance
    world = bpy.data.worlds.new("StoryWorld")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = _hex_rgba("#07101E", 1.0)
        bg.inputs["Strength"].default_value = 0.45

    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        pass
    scene.view_settings.exposure = 0.2

    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.compression = 15
    scene.render.filepath = str(frames_dir / "frame_")


def main() -> None:
    argv = sys.argv
    if "--" not in argv:
        raise SystemExit("Usage: blender --background --factory-startup --disable-autoexec --python story_scene_builder.py -- <shot_spec.json>")
    args = argv[argv.index("--") + 1 :]
    spec_path = Path(args[0]).resolve()
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    frames_dir = Path(spec["frames_dir"]).resolve()
    frames_dir.mkdir(parents=True, exist_ok=True)
    total_frames = max(12, int(spec["total_frames"]))

    _clear_scene()
    _build_environment_and_camera(spec, total_frames)
    _configure_render(spec, total_frames, frames_dir)

    # Render frame-by-frame with resume skipping valid existing frames
    resume = bool(spec.get("resume", True))
    scene = bpy.context.scene
    for f in range(scene.frame_start, scene.frame_end + 1):
        out_png = frames_dir / f"frame_{f:04d}.png"
        if resume and out_png.is_file() and out_png.stat().st_size > 1024:
            continue
        tmp_png = frames_dir / f"frame_{f:04d}.tmp.png"
        scene.frame_set(f)
        scene.render.filepath = str(tmp_png)
        bpy.ops.render.render(write_still=True)
        if tmp_png.is_file():
            os.replace(tmp_png, out_png)
        print(f"STORY_FRAME_DONE {f}/{total_frames}", flush=True)


if __name__ == "__main__":
    main()
