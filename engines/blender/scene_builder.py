"""Self-contained Blender 4.5 LTS headless scene builder & atomic PNG frame renderer.

Executed exclusively by Blender CLI::

    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 \\
        --python scene_builder.py -- \\
        --scene <scene.json> --out-dir <frames_dir> --blend-out <project.blend> \\
        --start-frame 1 --end-frame 450 [--resume] [--playblast]

Constraints:
- Uses ONLY Python standard library + Blender ``bpy`` / ``bmesh`` / ``mathutils`` (no host venv deps).
- Compatible with Blender 4.2–4.5 LTS APIs (``BLENDER_EEVEE_NEXT``, Blender 4.x Principled BSDF sockets,
  slotted Actions in Blender 4.4/4.5, no removed ``use_auto_smooth``).
- Atomic PNG frame writes (``.tmp.png`` -> PNG integrity check -> ``os.replace``) with ``--resume``
  recovery (VID-04) and live ``frame_manifest.json`` telemetry.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    import bmesh
    import bpy
    from mathutils import Vector
except ImportError:  # Allows syntax checks / helper imports outside Blender Python
    bmesh = None
    bpy = None
    Vector = None

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def is_valid_png(path: Path) -> bool:
    """Verify file exists, is non-trivial, starts with PNG magic, and terminates with IEND."""
    try:
        if not path.is_file():
            return False
        size = path.stat().st_size
        if size < 256:
            return False
        with path.open("rb") as fh:
            head = fh.read(8)
            if head != PNG_MAGIC:
                return False
            fh.seek(max(0, size - 32))
            tail = fh.read(32)
            return b"IEND" in tail
    except OSError:
        return False


def hex_to_linear_rgba(hex_color: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    """Convert #RRGGBB sRGB hex color to scene-linear RGBA for Blender shader sockets."""
    raw = hex_color.strip().lstrip("#")
    if len(raw) != 6:
        return (0.5, 0.5, 0.5, alpha)
    r_s = int(raw[0:2], 16) / 255.0
    g_s = int(raw[2:4], 16) / 255.0
    b_s = int(raw[4:6], 16) / 255.0

    def _srgb_to_lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return (_srgb_to_lin(r_s), _srgb_to_lin(g_s), _srgb_to_lin(b_s), float(alpha))


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def compute_playblast_frames(frame_start: int, frame_end: int) -> list[int]:
    """Select deterministic representative frames spanning hook, mid beats, and payoff."""
    span = max(1, frame_end - frame_start)
    candidates = [
        frame_start,
        frame_start + round(span * 0.15),
        frame_start + round(span * 0.35),
        frame_start + round(span * 0.50),
        frame_start + round(span * 0.75),
        frame_end,
    ]
    return sorted({max(frame_start, min(frame_end, f)) for f in candidates})


def _iter_action_fcurves(action: Any) -> list[Any]:
    """Gracefully collect fcurves across Blender 3.x/4.3 and Blender 4.4+/4.5 slotted Actions."""
    curves: list[Any] = []
    if action is None:
        return curves
    with contextlib.suppress(AttributeError, TypeError, RuntimeError):
        if hasattr(action, "fcurves") and action.fcurves is not None:
            curves.extend(list(action.fcurves))
    with contextlib.suppress(AttributeError, TypeError, RuntimeError):
        layers = getattr(action, "layers", None)
        if layers:
            for layer in layers:
                for strip in getattr(layer, "strips", []):
                    for bag in getattr(strip, "channelbags", []):
                        curves.extend(list(getattr(bag, "fcurves", [])))
    return curves


def _set_interpolation_safe(action: Any, interpolation: str = "BEZIER", easing: str = "AUTO") -> None:
    """Apply keyframe interpolation/easing safely on Blender 4.5 slotted Actions."""
    interp_map = {
        "LINEAR": "LINEAR",
        "BEZIER": "BEZIER",
        "SINE": "SINE",
        "QUAD": "QUAD",
        "CUBIC": "CUBIC",
        "BACK": "BACK",
    }
    target_interp = interp_map.get(interpolation, "BEZIER")
    for fc in _iter_action_fcurves(action):
        with contextlib.suppress(AttributeError, TypeError, ValueError, RuntimeError):
            for kp in fc.keyframe_points:
                kp.interpolation = target_interp
                if target_interp not in ("LINEAR", "BEZIER") and hasattr(kp, "easing"):
                    kp.easing = easing


def _clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _configure_render_engine(scene: Any, dsl: dict[str, Any], *, playblast: bool) -> None:
    requested = str(dsl.get("renderer", "BLENDER_EEVEE_NEXT"))
    samples = int(dsl.get("samples", 24))
    if playblast:
        requested = "BLENDER_EEVEE_NEXT"
        samples = min(samples, 10)

    if requested == "CYCLES":
        scene.render.engine = "CYCLES"
        scene.cycles.samples = samples
        if hasattr(scene.cycles, "use_adaptive_sampling"):
            scene.cycles.use_adaptive_sampling = True
        if hasattr(scene.cycles, "use_denoising"):
            scene.cycles.use_denoising = True
        # Attempt OptiX -> CUDA GPU acceleration safely on RTX 3060 Ti, fallback CPU
        gpu_ready = False
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            for backend in ("OPTIX", "CUDA"):
                with contextlib.suppress(AttributeError, TypeError, ValueError, RuntimeError):
                    prefs.compute_device_type = backend
                    prefs.get_devices()
                    enabled = False
                    for dev in prefs.devices:
                        if dev.type == backend:
                            dev.use = True
                            enabled = True
                        else:
                            dev.use = False
                    if enabled:
                        scene.cycles.device = "GPU"
                        gpu_ready = True
                        break
        except (KeyError, AttributeError, RuntimeError):
            gpu_ready = False
        if not gpu_ready:
            scene.cycles.device = "CPU"
    else:
        try:
            scene.render.engine = "BLENDER_EEVEE_NEXT"
        except (TypeError, ValueError):
            scene.render.engine = "BLENDER_EEVEE"
        eevee = getattr(scene, "eevee", None)
        if eevee is not None:
            if hasattr(eevee, "taa_render_samples"):
                eevee.taa_render_samples = samples
            if hasattr(eevee, "use_gtao"):
                eevee.use_gtao = True
            if hasattr(eevee, "use_raytracing"):
                # Keep EEVEE Next fast & VRAM-safe on 8 GB RTX 3060 Ti
                eevee.use_raytracing = False
            if hasattr(eevee, "use_shadows"):
                eevee.use_shadows = True

    res = dsl["resolution"]
    if playblast:
        scene.render.resolution_x = 360
        scene.render.resolution_y = 640
    else:
        scene.render.resolution_x = int(res["width"])
        scene.render.resolution_y = int(res["height"])
    scene.render.resolution_percentage = 100
    scene.render.fps = int(dsl.get("fps", 30))
    scene.render.fps_base = 1.0
    scene.frame_start = int(dsl["frame_start"])
    scene.frame_end = int(dsl["frame_end"])

    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.image_settings.compression = 15
    scene.render.use_file_extension = False

    vfx = dsl.get("vfx", {})
    if hasattr(scene.render, "use_motion_blur"):
        scene.render.use_motion_blur = bool(vfx.get("motion_blur", False)) and not playblast
    if hasattr(scene.render, "motion_blur_shutter"):
        scene.render.motion_blur_shutter = float(vfx.get("motion_blur_shutter", 0.35))

    # Color management (AgX / Filmic / Standard)
    cm = dsl.get("color_management", {})
    vs = scene.view_settings
    for candidate_vt in (cm.get("view_transform", "AgX"), "AgX", "Filmic", "Standard"):
        with contextlib.suppress(TypeError, ValueError, AttributeError):
            vs.view_transform = candidate_vt
            break
    for candidate_look in (cm.get("look", "AgX - Punchy"), "None"):
        with contextlib.suppress(TypeError, ValueError, AttributeError):
            vs.look = candidate_look
            break
    vs.exposure = float(cm.get("exposure", 0.1))
    vs.gamma = float(cm.get("gamma", 1.0))


def _set_bsdf_input(bsdf: Any, name: str, value: Any) -> None:
    if name in bsdf.inputs:
        bsdf.inputs[name].default_value = value


def _build_material(mat_spec: dict[str, Any]) -> Any:
    """Create a Blender 4.5 Principled BSDF PBR material with optional procedural node patterns."""
    mat = bpy.data.materials.new(name=str(mat_spec["id"]))
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out_node = nt.nodes.new("ShaderNodeOutputMaterial")
    out_node.location = (520, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (180, 0)
    nt.links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

    base_rgba = hex_to_linear_rgba(mat_spec["base_color_hex"], 1.0)
    sec_hex = mat_spec.get("secondary_color_hex") or mat_spec["base_color_hex"]
    sec_rgba = hex_to_linear_rgba(sec_hex, 1.0)

    _set_bsdf_input(bsdf, "Base Color", base_rgba)
    _set_bsdf_input(bsdf, "Metallic", float(mat_spec.get("metallic", 0.0)))
    _set_bsdf_input(bsdf, "Roughness", float(mat_spec.get("roughness", 0.35)))
    _set_bsdf_input(bsdf, "Coat Weight", float(mat_spec.get("coat_weight", 0.0)))
    _set_bsdf_input(bsdf, "Transmission Weight", float(mat_spec.get("transmission_weight", 0.0)))
    _set_bsdf_input(bsdf, "IOR", float(mat_spec.get("ior", 1.45)))

    alpha = float(mat_spec.get("alpha", 1.0))
    _set_bsdf_input(bsdf, "Alpha", alpha)
    if alpha < 0.99:
        if hasattr(mat, "surface_render_method"):
            with contextlib.suppress(TypeError, ValueError, AttributeError):
                mat.surface_render_method = "BLENDED"
        elif hasattr(mat, "blend_method"):
            with contextlib.suppress(TypeError, ValueError, AttributeError):
                mat.blend_method = "BLEND"

    em_hex = mat_spec.get("emission_color_hex")
    em_strength = float(mat_spec.get("emission_strength", 0.0))
    if em_hex and em_strength > 0.0:
        _set_bsdf_input(bsdf, "Emission Color", hex_to_linear_rgba(em_hex, 1.0))
        _set_bsdf_input(bsdf, "Emission Strength", em_strength)
    else:
        _set_bsdf_input(bsdf, "Emission Strength", 0.0)

    pattern = str(mat_spec.get("procedural_pattern", "none"))
    scale = float(mat_spec.get("pattern_scale", 4.0))

    if pattern != "none":
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-780, 0)
        mapping = nt.nodes.new("ShaderNodeMapping")
        mapping.location = (-560, 0)
        nt.links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])

        if pattern == "brushed_metal":
            mapping.inputs["Scale"].default_value = (scale * 4.0, scale * 0.4, scale * 4.0)
            noise = nt.nodes.new("ShaderNodeTexNoise")
            noise.location = (-320, -140)
            noise.inputs["Scale"].default_value = 6.0
            noise.inputs["Detail"].default_value = 6.0
            nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.location = (-80, -140)
            base_r = float(mat_spec.get("roughness", 0.25))
            ramp.color_ramp.elements[0].position = 0.2
            ramp.color_ramp.elements[0].color = (max(0.05, base_r - 0.1), max(0.05, base_r - 0.1), max(0.05, base_r - 0.1), 1.0)
            ramp.color_ramp.elements[1].position = 0.85
            ramp.color_ramp.elements[1].color = (min(0.95, base_r + 0.14), min(0.95, base_r + 0.14), min(0.95, base_r + 0.14), 1.0)
            nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
            if "Roughness" in bsdf.inputs:
                nt.links.new(ramp.outputs["Color"], bsdf.inputs["Roughness"])

        elif pattern == "planet_bands":
            wave = nt.nodes.new("ShaderNodeTexWave")
            wave.location = (-320, 80)
            wave.wave_type = "BANDS"
            wave.bands_direction = "Z"
            wave.inputs["Scale"].default_value = scale
            wave.inputs["Distortion"].default_value = 4.5
            wave.inputs["Detail"].default_value = 5.0
            nt.links.new(mapping.outputs["Vector"], wave.inputs["Vector"])

            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.location = (-80, 80)
            ramp.color_ramp.elements[0].position = 0.2
            ramp.color_ramp.elements[0].color = sec_rgba
            ramp.color_ramp.elements[1].position = 0.8
            ramp.color_ramp.elements[1].color = base_rgba
            nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
            nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

        elif pattern == "rocky_noise":
            noise = nt.nodes.new("ShaderNodeTexNoise")
            noise.location = (-320, 60)
            noise.inputs["Scale"].default_value = scale
            noise.inputs["Detail"].default_value = 8.0
            noise.inputs["Roughness"].default_value = 0.65
            nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.location = (-80, 80)
            ramp.color_ramp.elements[0].position = 0.25
            ramp.color_ramp.elements[0].color = sec_rgba
            ramp.color_ramp.elements[1].position = 0.78
            ramp.color_ramp.elements[1].color = base_rgba
            nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
            nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

            bump = nt.nodes.new("ShaderNodeBump")
            bump.location = (-60, -180)
            bump.inputs["Strength"].default_value = 0.18
            nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
            if "Normal" in bsdf.inputs:
                nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

        elif pattern == "grid_subtle":
            checker = nt.nodes.new("ShaderNodeTexChecker")
            checker.location = (-260, 60)
            checker.inputs["Scale"].default_value = scale
            checker.inputs["Color1"].default_value = base_rgba
            checker.inputs["Color2"].default_value = (
                base_rgba[0] * 1.35,
                base_rgba[1] * 1.35,
                base_rgba[2] * 1.35,
                1.0,
            )
            nt.links.new(mapping.outputs["Vector"], checker.inputs["Vector"])
            nt.links.new(checker.outputs["Color"], bsdf.inputs["Base Color"])

        elif pattern == "wood_rings":
            wave = nt.nodes.new("ShaderNodeTexWave")
            wave.location = (-320, 80)
            wave.wave_type = "RINGS"
            wave.rings_direction = "Z"
            wave.inputs["Scale"].default_value = scale
            wave.inputs["Distortion"].default_value = 1.4
            nt.links.new(mapping.outputs["Vector"], wave.inputs["Vector"])

            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.location = (-80, 80)
            ramp.color_ramp.elements[0].position = 0.15
            ramp.color_ramp.elements[0].color = sec_rgba
            ramp.color_ramp.elements[1].position = 0.85
            ramp.color_ramp.elements[1].color = base_rgba
            nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
            nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

    return mat


def _build_world_and_cyclorama(scene: Any, dsl: dict[str, Any]) -> None:
    lighting = dsl["lighting"]
    vfx = dsl.get("vfx", {})

    world = bpy.data.worlds.new("VF_World")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputWorld")
    out.location = (420, 0)
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.location = (140, 60)
    bg.inputs["Color"].default_value = hex_to_linear_rgba(lighting["world_color_hex"], 1.0)
    bg.inputs["Strength"].default_value = float(lighting.get("world_strength", 0.35))
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    if lighting.get("starfield_backdrop"):
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-680, 100)
        vor = nt.nodes.new("ShaderNodeTexVoronoi")
        vor.location = (-440, 140)
        vor.inputs["Scale"].default_value = 160.0
        nt.links.new(tex_coord.outputs["Generated"], vor.inputs["Vector"])

        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.location = (-180, 140)
        ramp.color_ramp.elements[0].position = 0.0
        ramp.color_ramp.elements[0].color = (1.0, 0.98, 0.95, 1.0)
        ramp.color_ramp.elements[1].position = 0.045
        ramp.color_ramp.elements[1].color = hex_to_linear_rgba(lighting["world_color_hex"], 1.0)
        nt.links.new(vor.outputs["Distance"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
        bg.inputs["Strength"].default_value = 0.85

    if vfx.get("volumetric_mist") and float(vfx.get("mist_density", 0.0)) > 0.0:
        vol = nt.nodes.new("ShaderNodeVolumeScatter")
        vol.location = (140, -140)
        vol.inputs["Color"].default_value = hex_to_linear_rgba(lighting["world_color_hex"], 1.0)
        vol.inputs["Density"].default_value = min(0.04, float(vfx["mist_density"]))
        nt.links.new(vol.outputs["Volume"], out.inputs["Volume"])

    # 360-degree seamless studio cyclorama bowl (never blocks orbiting cameras!)
    if lighting.get("cyclorama", True):
        radius = float(lighting.get("cyclorama_scale", 18.0))
        floor_z = -4.5
        bm = bmesh.new()
        seg_u = 48
        # Profile points (r, z) forming flat floor -> curved cove -> tall cylindrical studio wall
        profile = [
            (0.0, floor_z),
            (radius * 0.55, floor_z),
            (radius * 0.72, floor_z + 0.35),
            (radius * 0.86, floor_z + 1.5),
            (radius * 0.95, floor_z + 3.6),
            (radius, floor_z + 6.5),
            (radius, floor_z + 26.0),
        ]
        rings: list[list[Any]] = []
        center_v = bm.verts.new((0.0, 0.0, floor_z))
        for r_val, z_val in profile[1:]:
            ring = []
            for i in range(seg_u):
                ang = (2.0 * math.pi * i) / seg_u
                ring.append(bm.verts.new((math.cos(ang) * r_val, math.sin(ang) * r_val, z_val)))
            rings.append(ring)
        # Floor fan (normals pointing +Z)
        for i in range(seg_u):
            ni = (i + 1) % seg_u
            bm.faces.new((center_v, rings[0][i], rings[0][ni]))
        # Cove & wall quads (normals pointing inward)
        for k in range(len(rings) - 1):
            r0 = rings[k]
            r1 = rings[k + 1]
            for i in range(seg_u):
                ni = (i + 1) % seg_u
                bm.faces.new((r0[i], r1[i], r1[ni], r0[ni]))

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        # Flip normals inward so interior of studio bowl reflects light cleanly
        for face in bm.faces:
            if face.normal.dot(Vector((0.0, 0.0, 2.0)) - face.calc_center_median()) < 0:
                face.normal_flip()

        mesh = bpy.data.meshes.new("VF_StudioCyclorama")
        bm.to_mesh(mesh)
        bm.free()
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
        mesh.update()

        cyc_obj = bpy.data.objects.new("VF_StudioCyclorama", mesh)
        scene.collection.objects.link(cyc_obj)
        cyc_mat = _build_material(
            {
                "id": "mat_studio_cyclorama",
                "base_color_hex": lighting.get("cyclorama_color_hex", "#111722"),
                "metallic": 0.04,
                "roughness": float(lighting.get("cyclorama_roughness", 0.65)),
            }
        )
        cyc_obj.data.materials.append(cyc_mat)


# ---------------------------------------------------------------------------
# Pure bmesh Procedural Geometry Constructors
# ---------------------------------------------------------------------------


def _bmesh_torus(bm: Any, major_r: float, minor_r: float, seg_major: int, seg_minor: int) -> None:
    rings: list[list[Any]] = []
    for i in range(seg_major):
        u = (2.0 * math.pi * i) / seg_major
        cu, su = math.cos(u), math.sin(u)
        ring = []
        for j in range(seg_minor):
            v = (2.0 * math.pi * j) / seg_minor
            r = major_r + minor_r * math.cos(v)
            ring.append(bm.verts.new((r * cu, r * su, minor_r * math.sin(v))))
        rings.append(ring)
    for i in range(seg_major):
        ni = (i + 1) % seg_major
        for j in range(seg_minor):
            nj = (j + 1) % seg_minor
            bm.faces.new((rings[i][j], rings[ni][j], rings[ni][nj], rings[i][nj]))


def _bmesh_ring(bm: Any, outer_r: float, inner_r: float, depth: float, segments: int) -> None:
    inner = max(0.01, min(inner_r, outer_r - 0.02))
    hz = depth * 0.5
    top_out, top_in, bot_out, bot_in = [], [], [], []
    for i in range(segments):
        a = (2.0 * math.pi * i) / segments
        ca, sa = math.cos(a), math.sin(a)
        top_out.append(bm.verts.new((outer_r * ca, outer_r * sa, hz)))
        top_in.append(bm.verts.new((inner * ca, inner * sa, hz)))
        bot_out.append(bm.verts.new((outer_r * ca, outer_r * sa, -hz)))
        bot_in.append(bm.verts.new((inner * ca, inner * sa, -hz)))
    for i in range(segments):
        ni = (i + 1) % segments
        bm.faces.new((top_in[i], top_out[i], top_out[ni], top_in[ni]))
        bm.faces.new((bot_out[i], bot_in[i], bot_in[ni], bot_out[ni]))
        bm.faces.new((bot_out[i], bot_out[ni], top_out[ni], top_out[i]))
        bm.faces.new((top_in[i], top_in[ni], bot_in[ni], bot_in[i]))


def _bmesh_gear(
    bm: Any,
    pitch_r: float,
    depth: float,
    teeth: int,
    tooth_depth: float,
    bore_r: float,
) -> None:
    """Construct a clean procedural involute-profile spur gear with central shaft bore."""
    r_root = max(0.08, pitch_r - tooth_depth * 0.55)
    r_tip = pitch_r + tooth_depth * 0.45
    r_bore = max(0.03, min(bore_r, r_root * 0.62))
    hz = depth * 0.5
    pts_per_tooth = 4
    n_outer = teeth * pts_per_tooth

    top_out, bot_out, top_in, bot_in = [], [], [], []
    for t in range(teeth):
        base_a = (2.0 * math.pi * t) / teeth
        step = (2.0 * math.pi) / teeth
        # 4 profile angles per tooth: root_start -> tip_start -> tip_end -> root_end
        profile = [
            (base_a + step * 0.00, r_root),
            (base_a + step * 0.16, r_tip),
            (base_a + step * 0.46, r_tip),
            (base_a + step * 0.62, r_root),
        ]
        for ang, rad in profile:
            ca, sa = math.cos(ang), math.sin(ang)
            top_out.append(bm.verts.new((rad * ca, rad * sa, hz)))
            bot_out.append(bm.verts.new((rad * ca, rad * sa, -hz)))
            top_in.append(bm.verts.new((r_bore * ca, r_bore * sa, hz)))
            bot_in.append(bm.verts.new((r_bore * ca, r_bore * sa, -hz)))

    for i in range(n_outer):
        ni = (i + 1) % n_outer
        bm.faces.new((top_in[i], top_out[i], top_out[ni], top_in[ni]))
        bm.faces.new((bot_out[i], bot_in[i], bot_in[ni], bot_out[ni]))
        bm.faces.new((bot_out[i], bot_out[ni], top_out[ni], top_out[i]))
        bm.faces.new((top_in[i], top_in[ni], bot_in[ni], bot_in[i]))


def _bmesh_arch(bm: Any, outer_r: float, inner_r: float, depth: float, segments: int) -> None:
    """Extruded semicircular gate arch standing upright in the X-Z plane."""
    inner = max(0.05, min(inner_r, outer_r - 0.04))
    hy = depth * 0.5
    steps = max(8, segments)
    f_out, f_in, b_out, b_in = [], [], [], []
    for i in range(steps + 1):
        a = (math.pi * i) / steps
        ca, sa = math.cos(a), math.sin(a)
        f_out.append(bm.verts.new((outer_r * ca, -hy, outer_r * sa)))
        f_in.append(bm.verts.new((inner * ca, -hy, inner * sa)))
        b_out.append(bm.verts.new((outer_r * ca, hy, outer_r * sa)))
        b_in.append(bm.verts.new((inner * ca, hy, inner * sa)))
    for i in range(steps):
        bm.faces.new((f_in[i], f_out[i], f_out[i + 1], f_in[i + 1]))
        bm.faces.new((b_out[i], b_in[i], b_in[i + 1], b_out[i + 1]))
        bm.faces.new((f_out[i], b_out[i], b_out[i + 1], f_out[i + 1]))
        bm.faces.new((b_in[i], f_in[i], f_in[i + 1], b_in[i + 1]))
    # Cap both feet of the arch
    bm.faces.new((f_out[0], f_in[0], b_in[0], b_out[0]))
    bm.faces.new((f_in[-1], f_out[-1], b_out[-1], b_in[-1]))


def _bmesh_capsule(bm: Any, radius: float, depth: float, segments: int) -> None:
    rings = max(6, segments // 2)
    cyl_half = max(0.01, (depth - 2.0 * radius) * 0.5)
    lat_rings: list[list[Any]] = []
    # Bottom pole
    bot_pole = bm.verts.new((0.0, 0.0, -cyl_half - radius))
    top_pole = bm.verts.new((0.0, 0.0, cyl_half + radius))
    for r_idx in range(1, rings):
        phi = -math.pi * 0.5 + (math.pi * r_idx) / rings
        z_off = -cyl_half if phi < 0 else cyl_half
        rad = radius * math.cos(phi)
        z = z_off + radius * math.sin(phi)
        ring = []
        for s in range(segments):
            theta = (2.0 * math.pi * s) / segments
            ring.append(bm.verts.new((rad * math.cos(theta), rad * math.sin(theta), z)))
        lat_rings.append(ring)
    for s in range(segments):
        ns = (s + 1) % segments
        bm.faces.new((bot_pole, lat_rings[0][ns], lat_rings[0][s]))
        bm.faces.new((top_pole, lat_rings[-1][s], lat_rings[-1][ns]))
    for r_idx in range(len(lat_rings) - 1):
        r0, r1 = lat_rings[r_idx], lat_rings[r_idx + 1]
        for s in range(segments):
            ns = (s + 1) % segments
            bm.faces.new((r0[s], r0[ns], r1[ns], r1[s]))


def _bmesh_prism(bm: Any, size: float) -> None:
    h = size * 0.5
    v = [
        bm.verts.new((-h, -h, -h * 0.5)),
        bm.verts.new((h, -h, -h * 0.5)),
        bm.verts.new((0.0, -h, h)),
        bm.verts.new((-h, h, -h * 0.5)),
        bm.verts.new((h, h, -h * 0.5)),
        bm.verts.new((0.0, h, h)),
    ]
    bm.faces.new((v[0], v[1], v[2]))
    bm.faces.new((v[5], v[4], v[3]))
    bm.faces.new((v[0], v[3], v[4], v[1]))
    bm.faces.new((v[1], v[4], v[5], v[2]))
    bm.faces.new((v[2], v[5], v[3], v[0]))


def _create_primitive_object(
    obj_spec: dict[str, Any],
    scene: Any,
    materials_by_id: dict[str, Any],
) -> Any:
    prim = str(obj_spec["primitive"])
    oid = str(obj_spec["id"])
    params = obj_spec.get("params", {})

    if prim == "empty":
        obj = bpy.data.objects.new(oid, None)
        obj.empty_display_type = "PLAIN_AXES"
        obj.empty_display_size = 0.25
        scene.collection.objects.link(obj)
    else:
        bm = bmesh.new()
        segs = int(params.get("segments", 32))
        if prim == "cube":
            bmesh.ops.create_cube(bm, size=float(params.get("size", 1.0)))
            bevel_w = float(params.get("bevel_width", 0.03))
            if bevel_w > 0.001:
                with contextlib.suppress(RuntimeError, ValueError):
                    bmesh.ops.bevel(
                        bm,
                        geom=list(bm.edges),
                        offset=bevel_w,
                        segments=2,
                        affect="EDGES",
                        clamp_overlap=True,
                    )
        elif prim == "cylinder":
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=segs,
                radius1=float(params.get("radius", 0.5)),
                radius2=float(params.get("radius", 0.5)),
                depth=float(params.get("depth", 1.0)),
            )
        elif prim == "cone":
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=segs,
                radius1=float(params.get("radius", 0.5)),
                radius2=float(params.get("radius_top", 0.0)),
                depth=float(params.get("depth", 1.0)),
            )
        elif prim == "uv_sphere":
            bmesh.ops.create_uvsphere(
                bm,
                u_segments=segs,
                v_segments=max(8, segs // 2),
                radius=float(params.get("radius", 0.5)),
            )
        elif prim == "ico_sphere":
            bmesh.ops.create_icosphere(
                bm,
                subdivisions=int(params.get("subdivisions", 2)),
                radius=float(params.get("radius", 0.5)),
            )
        elif prim == "torus":
            _bmesh_torus(
                bm,
                major_r=float(params.get("major_radius", 1.0)),
                minor_r=float(params.get("minor_radius", 0.12)),
                seg_major=segs,
                seg_minor=max(12, segs // 2),
            )
        elif prim == "plane":
            bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=float(params.get("size", 1.0)) * 0.5)
        elif prim == "ring":
            _bmesh_ring(
                bm,
                outer_r=float(params.get("radius", 1.0)),
                inner_r=float(params.get("inner_radius", 0.65)),
                depth=float(params.get("depth", 0.3)),
                segments=segs,
            )
        elif prim == "gear":
            _bmesh_gear(
                bm,
                pitch_r=float(params.get("radius", 1.0)),
                depth=float(params.get("depth", 0.25)),
                teeth=int(params.get("teeth", 16)),
                tooth_depth=float(params.get("tooth_depth", 0.14)),
                bore_r=float(params.get("inner_radius", 0.25)),
            )
        elif prim == "arch":
            _bmesh_arch(
                bm,
                outer_r=float(params.get("radius", 0.5)),
                inner_r=float(params.get("inner_radius", 0.35)),
                depth=float(params.get("depth", 0.15)),
                segments=segs,
            )
        elif prim == "capsule":
            _bmesh_capsule(
                bm,
                radius=float(params.get("radius", 0.2)),
                depth=float(params.get("depth", 0.8)),
                segments=segs,
            )
        elif prim == "prism":
            _bmesh_prism(bm, size=float(params.get("size", 1.0)))
        else:
            bmesh.ops.create_cube(bm, size=1.0)

        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        mesh = bpy.data.meshes.new(f"Mesh_{oid}")
        bm.to_mesh(mesh)
        bm.free()

        smooth = bool(obj_spec.get("smooth_shading", True))
        if len(mesh.polygons) > 0:
            mesh.polygons.foreach_set("use_smooth", [smooth] * len(mesh.polygons))
        mesh.update()

        obj = bpy.data.objects.new(oid, mesh)
        scene.collection.objects.link(obj)

        mat_id = obj_spec.get("material_id")
        if mat_id and mat_id in materials_by_id:
            mat = materials_by_id[mat_id]
            # Clone material if this object animates emission_strength independently
            if any(kf.get("emission_strength") is not None for kf in obj_spec.get("keyframes", [])):
                mat = mat.copy()
                mat.name = f"{mat_id}_{oid}"
            obj.data.materials.append(mat)

    loc = obj_spec.get("location", (0.0, 0.0, 0.0))
    rot = obj_spec.get("rotation_deg", (0.0, 0.0, 0.0))
    scl = obj_spec.get("scale", (1.0, 1.0, 1.0))
    obj.location = (float(loc[0]), float(loc[1]), float(loc[2]))
    obj.rotation_euler = (
        math.radians(float(rot[0])),
        math.radians(float(rot[1])),
        math.radians(float(rot[2])),
    )
    obj.scale = (float(scl[0]), float(scl[1]), float(scl[2]))
    return obj


def _find_principled_bsdf(obj: Any) -> Any | None:
    if obj.data is None or not hasattr(obj.data, "materials") or not obj.data.materials:
        return None
    mat = obj.data.materials[0]
    if not mat or not mat.use_nodes or not mat.node_tree:
        return None
    for node in mat.node_tree.nodes:
        if node.type == "BSDF_PRINCIPLED":
            return node
    return None


def _apply_object_animation(
    obj: Any,
    obj_spec: dict[str, Any],
    frame_start: int,
    frame_end: int,
) -> None:
    total_frames = max(1, frame_end - frame_start + 1)
    base_loc = tuple(float(v) for v in obj_spec.get("location", (0.0, 0.0, 0.0)))
    base_rot = tuple(math.radians(float(v)) for v in obj_spec.get("rotation_deg", (0.0, 0.0, 0.0)))
    base_scl = tuple(float(v) for v in obj_spec.get("scale", (1.0, 1.0, 1.0)))

    # 1. Explicit Transform Keyframes
    kfs = obj_spec.get("keyframes", [])
    if kfs:
        bsdf = _find_principled_bsdf(obj)
        last_easing = "BEZIER"
        for kf in kfs:
            f = int(kf["frame"])
            last_easing = str(kf.get("easing", "BEZIER"))
            if kf.get("location") is not None:
                loc = kf["location"]
                obj.location = (float(loc[0]), float(loc[1]), float(loc[2]))
                obj.keyframe_insert(data_path="location", frame=f)
            if kf.get("rotation_deg") is not None:
                rot = kf["rotation_deg"]
                obj.rotation_euler = (
                    math.radians(float(rot[0])),
                    math.radians(float(rot[1])),
                    math.radians(float(rot[2])),
                )
                obj.keyframe_insert(data_path="rotation_euler", frame=f)
            if kf.get("scale") is not None:
                scl = kf["scale"]
                obj.scale = (float(scl[0]), float(scl[1]), float(scl[2]))
                obj.keyframe_insert(data_path="scale", frame=f)
            if kf.get("emission_strength") is not None and bsdf is not None and "Emission Strength" in bsdf.inputs:
                bsdf.inputs["Emission Strength"].default_value = float(kf["emission_strength"])
                bsdf.inputs["Emission Strength"].keyframe_insert(data_path="default_value", frame=f)
        if obj.animation_data and obj.animation_data.action:
            _set_interpolation_safe(obj.animation_data.action, last_easing)

    # 2. Safe Declarative Procedural Motion
    pm = obj_spec.get("procedural_motion")
    if not pm:
        return

    mode = str(pm["mode"])
    axis_idx = {"X": 0, "Y": 1, "Z": 2}[str(pm.get("axis", "Z"))]
    cycles = float(pm.get("cycles", 1.0))
    amp = float(pm.get("amplitude", 1.0))
    phase_rad = math.radians(float(pm.get("phase_deg", 0.0)))
    m_start = int(pm["start_frame"]) if pm.get("start_frame") is not None else frame_start
    m_end = int(pm["end_frame"]) if pm.get("end_frame") is not None else frame_end
    span = max(1, m_end - m_start)

    if mode == "spin":
        # Exact constant angular rate across [frame_start, frame_end + 1] for seamless loop continuity
        for f in (frame_start, frame_end + 1):
            frac = (f - frame_start) / float(total_frames)
            rot = list(base_rot)
            rot[axis_idx] = base_rot[axis_idx] + 2.0 * math.pi * cycles * frac
            obj.rotation_euler = tuple(rot)
            obj.keyframe_insert(data_path="rotation_euler", frame=f)
        if obj.animation_data and obj.animation_data.action:
            _set_interpolation_safe(obj.animation_data.action, "LINEAR")

    elif mode == "pendulum":
        step = max(2, total_frames // 90)
        sample_frames = list(range(frame_start, frame_end + 1, step))
        if frame_end + 1 not in sample_frames:
            sample_frames.append(frame_end + 1)
        for f in sample_frames:
            frac = (f - frame_start) / float(total_frames)
            swing = math.radians(amp) * math.sin(2.0 * math.pi * cycles * frac + phase_rad)
            rot = list(base_rot)
            rot[axis_idx] = base_rot[axis_idx] + swing
            obj.rotation_euler = tuple(rot)
            obj.keyframe_insert(data_path="rotation_euler", frame=f)
        if obj.animation_data and obj.animation_data.action:
            _set_interpolation_safe(obj.animation_data.action, "BEZIER")

    elif mode == "bob":
        step = max(3, total_frames // 60)
        sample_frames = list(range(frame_start, frame_end + 1, step))
        if frame_end + 1 not in sample_frames:
            sample_frames.append(frame_end + 1)
        for f in sample_frames:
            frac = (f - frame_start) / float(total_frames)
            loc = list(base_loc)
            loc[axis_idx] = base_loc[axis_idx] + amp * math.sin(2.0 * math.pi * cycles * frac + phase_rad)
            obj.location = tuple(loc)
            obj.keyframe_insert(data_path="location", frame=f)
        if obj.animation_data and obj.animation_data.action:
            _set_interpolation_safe(obj.animation_data.action, "BEZIER")

    elif mode == "orbit_local":
        orbit_r = float(pm.get("orbit_radius", 1.5))
        step = max(2, total_frames // 90)
        sample_frames = list(range(frame_start, frame_end + 1, step))
        if frame_end + 1 not in sample_frames:
            sample_frames.append(frame_end + 1)
        for f in sample_frames:
            frac = (f - frame_start) / float(total_frames)
            theta = 2.0 * math.pi * cycles * frac + phase_rad
            obj.location = (
                base_loc[0] + math.cos(theta) * orbit_r,
                base_loc[1] + math.sin(theta) * orbit_r,
                base_loc[2],
            )
            obj.keyframe_insert(data_path="location", frame=f)
        if obj.animation_data and obj.animation_data.action:
            _set_interpolation_safe(obj.animation_data.action, "BEZIER")

    elif mode == "spiral_roll":
        orbit_r = float(pm.get("orbit_radius", 1.8))
        dz = float(pm.get("height_delta", -6.0))
        step = max(2, span // 80)
        sample_frames = list(range(m_start, m_end + 1, step))
        if m_end not in sample_frames:
            sample_frames.append(m_end)
        # Hold marble at launch point before m_start
        if m_start > frame_start:
            obj.location = (
                math.cos(phase_rad) * orbit_r,
                math.sin(phase_rad) * orbit_r,
                base_loc[2],
            )
            obj.keyframe_insert(data_path="location", frame=frame_start)
        for f in sample_frames:
            u = (f - m_start) / float(span)
            # Mild gravitational acceleration curve
            u_acc = 0.25 * u + 0.75 * (u * u)
            theta = 2.0 * math.pi * cycles * u_acc + phase_rad
            obj.location = (
                math.cos(theta) * orbit_r,
                math.sin(theta) * orbit_r,
                base_loc[2] + dz * u_acc,
            )
            obj.rotation_euler = (u_acc * 18.0, u_acc * 12.0, theta)
            obj.keyframe_insert(data_path="location", frame=f)
            obj.keyframe_insert(data_path="rotation_euler", frame=f)
        if obj.animation_data and obj.animation_data.action:
            _set_interpolation_safe(obj.animation_data.action, "BEZIER")

    elif mode == "pulse_scale":
        step = max(3, total_frames // 60)
        sample_frames = list(range(frame_start, frame_end + 1, step))
        if frame_end + 1 not in sample_frames:
            sample_frames.append(frame_end + 1)
        for f in sample_frames:
            frac = (f - frame_start) / float(total_frames)
            factor = 1.0 + 0.12 * amp * math.sin(2.0 * math.pi * cycles * frac + phase_rad)
            obj.scale = (base_scl[0] * factor, base_scl[1] * factor, base_scl[2] * factor)
            obj.keyframe_insert(data_path="scale", frame=f)

    elif mode == "explode_radial":
        ev = pm.get("explode_vector", (0.0, 0.0, 1.0))
        ex, ey, ez = float(ev[0]), float(ev[1]), float(ev[2])

        def _explode_factor(u: float) -> float:
            if u <= 0.0:
                return 0.0
            if u < 0.36:
                t = u / 0.36
                return 1.0 - (1.0 - t) ** 3
            if u < 0.74:
                t = (u - 0.36) / 0.38
                return 1.0 + 0.045 * math.sin(2.0 * math.pi * t)
            t = min(1.0, (u - 0.74) / 0.26)
            return (1.0 - t) ** 2.4

        step = max(2, span // 64)
        sample_frames = sorted(
            {frame_start, m_start, *range(m_start, m_end + 1, step), m_end, frame_end}
        )
        for f in sample_frames:
            u = 0.0 if f <= m_start else (1.0 if f >= m_end else (f - m_start) / float(span))
            fac = _explode_factor(u)
            obj.location = (base_loc[0] + ex * fac, base_loc[1] + ey * fac, base_loc[2] + ez * fac)
            obj.keyframe_insert(data_path="location", frame=f)
        if obj.animation_data and obj.animation_data.action:
            _set_interpolation_safe(obj.animation_data.action, "BEZIER")


def _build_lights(scene: Any, dsl: dict[str, Any]) -> None:
    for lt in dsl["lighting"]["lights"]:
        l_type = str(lt["light_type"])
        ldata = bpy.data.lights.new(name=str(lt["id"]), type=l_type)
        ldata.energy = float(lt["energy"])
        rgba = hex_to_linear_rgba(lt["color_hex"], 1.0)
        ldata.color = (rgba[0], rgba[1], rgba[2])
        if hasattr(ldata, "use_shadow"):
            ldata.use_shadow = bool(lt.get("cast_shadow", True))
        if l_type == "AREA" and hasattr(ldata, "size"):
            ldata.size = float(lt.get("size", 2.5))
        elif l_type == "SPOT":
            ldata.spot_size = math.radians(float(lt.get("spot_size_deg", 45.0)))
            ldata.spot_blend = float(lt.get("spot_blend", 0.35))
            if hasattr(ldata, "shadow_soft_size"):
                ldata.shadow_soft_size = float(lt.get("size", 1.0))
        elif l_type == "POINT" and hasattr(ldata, "shadow_soft_size"):
            ldata.shadow_soft_size = float(lt.get("size", 0.4))
        elif l_type == "SUN" and hasattr(ldata, "angle"):
            ldata.angle = math.radians(max(0.5, float(lt.get("size", 1.0))))

        lobj = bpy.data.objects.new(name=str(lt["id"]), object_data=ldata)
        scene.collection.objects.link(lobj)
        loc = Vector(lt["location"])
        tgt = Vector(lt["target"])
        lobj.location = loc
        direction = tgt - loc
        if direction.length > 1e-4:
            lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def _build_camera(scene: Any, dsl: dict[str, Any]) -> None:
    cam_spec = dsl["camera"]
    frame_start = int(dsl["frame_start"])
    frame_end = int(dsl["frame_end"])
    total_frames = max(1, frame_end - frame_start + 1)

    target_empty = bpy.data.objects.new("VF_CameraTarget", None)
    target_empty.location = tuple(float(v) for v in cam_spec.get("focus_target", (0.0, 0.0, 0.0)))
    scene.collection.objects.link(target_empty)

    cam_data = bpy.data.cameras.new("VF_MainCamera")
    cam_data.lens = float(cam_spec.get("focal_length_mm", 50.0))
    cam_data.sensor_width = float(cam_spec.get("sensor_width_mm", 36.0))
    cam_data.clip_start = 0.05
    cam_data.clip_end = 250.0
    if bool(cam_spec.get("use_dof", True)):
        cam_data.dof.use_dof = True
        cam_data.dof.focus_object = target_empty
        cam_data.dof.aperture_fstop = float(cam_spec.get("fstop", 2.8))

    cam_obj = bpy.data.objects.new("VF_MainCamera", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    track = cam_obj.constraints.new(type="TRACK_TO")
    track.target = target_empty
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"

    mode = str(cam_spec.get("motion_mode", "orbit"))
    tgt_base = tuple(float(v) for v in cam_spec.get("focus_target", (0.0, 0.0, 0.0)))

    if mode == "keyframes" and cam_spec.get("location_keyframes"):
        for kf in cam_spec["location_keyframes"]:
            cam_obj.location = tuple(float(v) for v in kf["value"])
            cam_obj.keyframe_insert(data_path="location", frame=int(kf["frame"]))
        if cam_obj.animation_data and cam_obj.animation_data.action:
            _set_interpolation_safe(cam_obj.animation_data.action, "BEZIER")
        for tkf in cam_spec.get("target_keyframes", []):
            target_empty.location = tuple(float(v) for v in tkf["value"])
            target_empty.keyframe_insert(data_path="location", frame=int(tkf["frame"]))
        if target_empty.animation_data and target_empty.animation_data.action:
            _set_interpolation_safe(target_empty.animation_data.action, "BEZIER")
    elif mode == "dolly" and cam_spec.get("dolly_start") and cam_spec.get("dolly_end"):
        cam_obj.location = tuple(float(v) for v in cam_spec["dolly_start"])
        cam_obj.keyframe_insert(data_path="location", frame=frame_start)
        cam_obj.location = tuple(float(v) for v in cam_spec["dolly_end"])
        cam_obj.keyframe_insert(data_path="location", frame=frame_end)
        if cam_obj.animation_data and cam_obj.animation_data.action:
            _set_interpolation_safe(cam_obj.animation_data.action, "BEZIER")
    else:
        # Smooth orbital trajectory (exact loop continuity when orbit_end - orbit_start == 360)
        radius = float(cam_spec.get("orbit_radius", 8.5))
        a0 = math.radians(float(cam_spec.get("orbit_start_deg", 0.0)))
        a1 = math.radians(float(cam_spec.get("orbit_end_deg", 360.0)))
        z0 = float(cam_spec.get("elevation_start", 2.0))
        z1 = float(cam_spec.get("elevation_end", 2.4))
        wave = float(cam_spec.get("elevation_wave_amp", 0.35))
        is_full_loop = abs(abs(float(cam_spec.get("orbit_end_deg", 360.0)) - float(cam_spec.get("orbit_start_deg", 0.0))) - 360.0) < 0.01

        step = max(2, total_frames // 72)
        frames = list(range(frame_start, frame_end + 1, step))
        end_mark = frame_end + 1 if is_full_loop else frame_end
        if end_mark not in frames:
            frames.append(end_mark)
        denom = float(total_frames if is_full_loop else max(1, frame_end - frame_start))
        for f in frames:
            u = (f - frame_start) / denom
            ang = a0 + (a1 - a0) * u
            z = z0 + (z1 - z0) * u + wave * math.sin(2.0 * math.pi * u)
            cam_obj.location = (
                tgt_base[0] + math.cos(ang) * radius,
                tgt_base[1] - math.sin(ang) * radius,
                tgt_base[2] + z,
            )
            cam_obj.keyframe_insert(data_path="location", frame=f)
        if cam_obj.animation_data and cam_obj.animation_data.action:
            _set_interpolation_safe(cam_obj.animation_data.action, "LINEAR" if is_full_loop else "BEZIER")

    # Optional focal-length keyframes
    for lkf in cam_spec.get("lens_keyframes", []):
        cam_data.lens = float(lkf["value"])
        cam_data.keyframe_insert(data_path="lens", frame=int(lkf["frame"]))


def _configure_compositor(scene: Any, dsl: dict[str, Any], *, playblast: bool) -> None:
    vfx = dsl.get("vfx", {})
    if playblast or not vfx.get("bloom_glare", True):
        scene.use_nodes = False
        return
    try:
        scene.use_nodes = True
        nt = scene.node_tree
        rl = next((n for n in nt.nodes if n.type == "R_LAYERS"), None)
        comp = next((n for n in nt.nodes if n.type == "COMPOSITE"), None)
        if rl is None or comp is None:
            return
        glare = nt.nodes.new("CompositorNodeGlare")
        glare.location = (180, 120)
        if hasattr(glare, "glare_type"):
            glare.glare_type = "FOG_GLOW"
        if hasattr(glare, "quality"):
            glare.quality = "MEDIUM"
        if hasattr(glare, "threshold"):
            glare.threshold = float(vfx.get("glare_threshold", 1.2))
        elif "Threshold" in glare.inputs:
            glare.inputs["Threshold"].default_value = float(vfx.get("glare_threshold", 1.2))
        if hasattr(glare, "mix"):
            glare.mix = float(vfx.get("glare_mix", -0.45))
        elif "Mix" in glare.inputs:
            glare.inputs["Mix"].default_value = float(vfx.get("glare_mix", -0.45))
        nt.links.new(rl.outputs["Image"], glare.inputs["Image"])
        nt.links.new(glare.outputs["Image"], comp.inputs["Image"])
    except (AttributeError, KeyError, TypeError, ValueError, RuntimeError):
        # Compositor differences across versions must never fail a render
        scene.use_nodes = False


def build_scene_from_dsl(dsl: dict[str, Any], *, playblast: bool = False) -> Any:
    """Construct the complete Blender scene deterministically from a validated SceneDSL dict."""
    _clear_scene()
    scene = bpy.context.scene
    _configure_render_engine(scene, dsl, playblast=playblast)
    _build_world_and_cyclorama(scene, dsl)

    materials_by_id: dict[str, Any] = {}
    for mat_spec in dsl["materials"]:
        materials_by_id[str(mat_spec["id"])] = _build_material(mat_spec)

    objects_by_id: dict[str, Any] = {}
    for obj_spec in dsl["objects"]:
        objects_by_id[str(obj_spec["id"])] = _create_primitive_object(obj_spec, scene, materials_by_id)

    # Wire parent-child hierarchy after all objects exist (preserving local coordinates)
    for obj_spec in dsl["objects"]:
        pid = obj_spec.get("parent_id")
        if pid and pid in objects_by_id:
            child = objects_by_id[str(obj_spec["id"])]
            child.parent = objects_by_id[str(pid)]

    # Apply keyframes & procedural animations
    f_start = int(dsl["frame_start"])
    f_end = int(dsl["frame_end"])
    for obj_spec in dsl["objects"]:
        _apply_object_animation(objects_by_id[str(obj_spec["id"])], obj_spec, f_start, f_end)

    _build_lights(scene, dsl)
    _build_camera(scene, dsl)
    _configure_compositor(scene, dsl, playblast=playblast)
    return scene


def _render_frames_atomic(
    scene: Any,
    dsl: dict[str, Any],
    *,
    out_dir: Path,
    start_frame: int,
    end_frame: int,
    resume: bool,
    playblast: bool,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "frame_manifest.json"

    existing_frames: dict[str, Any] = {}
    if resume and manifest_path.is_file():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(old.get("frames"), dict):
                existing_frames = old["frames"]
        except (OSError, json.JSONDecodeError, TypeError):
            existing_frames = {}

    if playblast:
        target_frames = compute_playblast_frames(start_frame, end_frame)
    else:
        target_frames = list(range(start_frame, end_frame + 1))

    total_target = len(target_frames)
    completed = 0
    resumed_count = 0
    rendered_times: list[float] = []
    frames_map: dict[str, Any] = {}

    manifest: dict[str, Any] = {
        "scene_id": dsl["scene_id"],
        "template_name": dsl["template_name"],
        "render_profile": "preview" if playblast else dsl["render_profile"],
        "playblast": playblast,
        "resolution": {
            "width": scene.render.resolution_x,
            "height": scene.render.resolution_y,
        },
        "fps": scene.render.fps,
        "frame_start": start_frame,
        "frame_end": end_frame,
        "total_target_frames": total_target,
        "completed_frames": 0,
        "resumed_frames": 0,
        "measured_fps": None,
        "avg_frame_sec": None,
        "eta_seconds": None,
        "status": "RENDERING",
        "updated_at": _utc_iso(),
        "frames": frames_map,
    }
    _atomic_write_json(manifest_path, manifest)

    for frame_num in target_frames:
        key = f"{frame_num:04d}"
        final_path = out_dir / f"frame_{key}.png"
        tmp_path = out_dir / f"frame_{key}.tmp.png"

        if resume and is_valid_png(final_path):
            size_bytes = final_path.stat().st_size
            completed += 1
            resumed_count += 1
            prev_info = existing_frames.get(key, {})
            frames_map[key] = {
                "file": final_path.name,
                "size_bytes": size_bytes,
                "render_sec": prev_info.get("render_sec", 0.0),
                "resumed": True,
            }
        else:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            t0 = time.perf_counter()
            scene.frame_set(frame_num)
            scene.render.filepath = str(tmp_path)
            bpy.ops.render.render(write_still=True)
            elapsed = round(time.perf_counter() - t0, 4)

            if not is_valid_png(tmp_path):
                raise RuntimeError(f"Frame {frame_num} produced invalid or empty PNG: {tmp_path}")
            os.replace(tmp_path, final_path)
            size_bytes = final_path.stat().st_size
            completed += 1
            rendered_times.append(elapsed)
            frames_map[key] = {
                "file": final_path.name,
                "size_bytes": size_bytes,
                "render_sec": elapsed,
                "resumed": False,
            }

        avg_sec = round(sum(rendered_times) / len(rendered_times), 4) if rendered_times else None
        measured_fps = round(1.0 / avg_sec, 3) if avg_sec and avg_sec > 0 else None
        remaining = total_target - completed
        eta_sec = round(avg_sec * remaining, 2) if avg_sec is not None else None

        manifest.update(
            {
                "completed_frames": completed,
                "resumed_frames": resumed_count,
                "measured_fps": measured_fps,
                "avg_frame_sec": avg_sec,
                "eta_seconds": eta_sec,
                "updated_at": _utc_iso(),
            }
        )
        _atomic_write_json(manifest_path, manifest)

        progress_event = {
            "frame": frame_num,
            "completed": completed,
            "total": total_target,
            "resumed": frames_map[key]["resumed"],
            "measured_fps": measured_fps,
            "eta_seconds": eta_sec,
        }
        print(f"VF_FRAME_DONE {json.dumps(progress_event)}", flush=True)

    manifest["status"] = "COMPLETED"
    manifest["eta_seconds"] = 0.0
    manifest["updated_at"] = _utc_iso()
    _atomic_write_json(manifest_path, manifest)
    return manifest


def _parse_cli_args(argv: list[str]) -> argparse.Namespace:
    if "--" in argv:
        script_args = argv[argv.index("--") + 1 :]
    else:
        script_args = argv[1:]
    parser = argparse.ArgumentParser(description="Viral Factory AI Blender 4.5 LTS Scene Builder")
    parser.add_argument("--scene", required=True, help="Path to validated scene.json")
    parser.add_argument("--out-dir", required=True, help="Directory for atomic PNG frames")
    parser.add_argument("--blend-out", required=True, help="Output path for project.blend")
    parser.add_argument("--start-frame", type=int, default=None)
    parser.add_argument("--end-frame", type=int, default=None)
    parser.add_argument("--resume", action="store_true", help="Skip already-valid PNG frames")
    parser.add_argument("--playblast", action="store_true", help="Render representative low-res preview frames")
    return parser.parse_args(script_args)


def main() -> int:
    if bpy is None:
        print("ERROR: scene_builder.py must be executed via Blender CLI (--python)", file=sys.stderr)
        return 2

    args = _parse_cli_args(sys.argv)
    scene_path = Path(args.scene).resolve()
    out_dir = Path(args.out_dir).resolve()
    blend_out = Path(args.blend_out).resolve()
    blend_out.parent.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    dsl = json.loads(scene_path.read_text(encoding="utf-8"))
    scene = build_scene_from_dsl(dsl, playblast=bool(args.playblast))

    # Save editable .blend project cleanly before rendering
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_out))
    print(f"VF_BLEND_SAVED {json.dumps({'blend_path': str(blend_out)})}", flush=True)

    start_f = int(args.start_frame) if args.start_frame is not None else int(dsl["frame_start"])
    end_f = int(args.end_frame) if args.end_frame is not None else int(dsl["frame_end"])
    start_f = max(int(dsl["frame_start"]), start_f)
    end_f = min(int(dsl["frame_end"]), end_f)

    _render_frames_atomic(
        scene,
        dsl,
        out_dir=out_dir,
        start_frame=start_f,
        end_frame=end_f,
        resume=bool(args.resume),
        playblast=bool(args.playblast),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
