"""Six distinct, studio-grade 9:16 procedural 3D SceneDSL templates for Blender 4.5 LTS.

Templates:
1. ``mechanical_loop``   — Precision brass/anodized-steel planetary gear & escapement pendulum seamless kinetic loop.
2. ``marble_physics``    — Multi-tier helical spiral track with glossy chrome/glass spheres & illuminated domino gates.
3. ``planet_scale``      — Deep-space scientific exoplanet scale comparison with orbital rings & pull-back dolly reveal.
4. ``miniature_diorama`` — Stylized isometric night-to-dawn floating cliff lighthouse & terraced island diorama.
5. ``robot_story``       — Articulated studio automaton discovering and awakening a levitating crystal artifact (3-act story).
6. ``exploded_assembly`` — Precision optical lens barrel / micro-turbine exploded-view & magnetic snap re-assembly.

Determinism & differentiation:
Same ``(template_name, brief, seed, duration_sec, render_profile)`` yields the exact same SceneDSL;
changing ``brief`` or ``seed`` meaningfully varies geometry counts, proportions, color temperature,
camera trajectories, and animation choreography (never mere color swaps).
"""

from __future__ import annotations

import hashlib
import math
import random
import re
import uuid
from typing import Any

from engines.blender.scene_dsl import (
    RESOLUTION_PROFILES,
    CameraSpec,
    ColorManagementSpec,
    KeyframeFloat,
    KeyframeVec3,
    LightingSpec,
    LightSpec,
    MaterialSpec,
    PaletteSpec,
    PrimitiveParams,
    ProceduralMotionSpec,
    RendererName,
    RenderProfileName,
    ResolutionSpec,
    SceneDSL,
    SceneObjectSpec,
    TemplateName,
    TimelineShotSpec,
    TransformKeyframe,
    VFXLimitsSpec,
)

TEMPLATE_NAMES: tuple[TemplateName, ...] = (
    "mechanical_loop",
    "marble_physics",
    "planet_scale",
    "miniature_diorama",
    "robot_story",
    "exploded_assembly",
)

TEMPLATE_CATALOG: dict[TemplateName, dict[str, Any]] = {
    "mechanical_loop": {
        "name": "mechanical_loop",
        "title": "Precision Kinetic Horology Loop",
        "description": "Meshed brass & anodized-steel planetary gears with oscillating escapement pendulum in an exact 360-degree seamless loop.",
        "default_duration_sec": 18,
        "recommended_audio_mood": "precision_minimal",
    },
    "marble_physics": {
        "name": "marble_physics",
        "title": "Helical Marble Cascade and Gates",
        "description": "Multi-tier spiral track with metallic & glass marbles cascading through illuminated tipping domino gates.",
        "default_duration_sec": 20,
        "recommended_audio_mood": "kinetic_marimba",
    },
    "planet_scale": {
        "name": "planet_scale",
        "title": "Deep-Space Exoplanet Scale Reveal",
        "description": "Procedural rocky, oceanic, and ringed gas exoplanets arranged with glowing scale bars and a dramatic dolly pull-back.",
        "default_duration_sec": 22,
        "recommended_audio_mood": "cosmic_ambient",
    },
    "miniature_diorama": {
        "name": "miniature_diorama",
        "title": "Floating Cliff Lighthouse Diorama",
        "description": "Stylized isometric terraced cliff island with glowing cottage windows, rotating lighthouse beacon, and drifting clouds.",
        "default_duration_sec": 20,
        "recommended_audio_mood": "warm_cinematic",
    },
    "robot_story": {
        "name": "robot_story",
        "title": "Automaton and Crystal Awakening (3-Act)",
        "description": "Articulated geometric studio robot with glowing optics discovering and awakening a levitating crystal cube.",
        "default_duration_sec": 20,
        "recommended_audio_mood": "whimsical_wonder",
    },
    "exploded_assembly": {
        "name": "exploded_assembly",
        "title": "Optical Turbine Exploded Assembly",
        "description": "Interlocking lens sleeves, optical rings, turbine blades, and bolts separating cleanly in mid-air then locking back.",
        "default_duration_sec": 18,
        "recommended_audio_mood": "industrial_tech",
    },
}

_CURATED_PALETTES: list[dict[str, str]] = [
    {
        "tag": "brass_slate",
        "background_hex": "#0B0E14",
        "horizon_hex": "#162032",
        "primary_hex": "#D4A359",
        "secondary_hex": "#3B4C63",
        "accent_hex": "#38BDF8",
        "rim_hex": "#F59E0B",
    },
    {
        "tag": "copper_obsidian",
        "background_hex": "#0C0A0E",
        "horizon_hex": "#1F1724",
        "primary_hex": "#CE7952",
        "secondary_hex": "#2B303A",
        "accent_hex": "#5EEAD4",
        "rim_hex": "#FB923C",
    },
    {
        "tag": "titanium_cobalt",
        "background_hex": "#080D16",
        "horizon_hex": "#132238",
        "primary_hex": "#B8C4D4",
        "secondary_hex": "#284B7A",
        "accent_hex": "#60A5FA",
        "rim_hex": "#FBBF24",
    },
    {
        "tag": "emerald_gold",
        "background_hex": "#071110",
        "horizon_hex": "#102824",
        "primary_hex": "#DEB867",
        "secondary_hex": "#1F5E52",
        "accent_hex": "#34D399",
        "rim_hex": "#FDE68A",
    },
    {
        "tag": "ivory_terracotta",
        "background_hex": "#14110F",
        "horizon_hex": "#27201B",
        "primary_hex": "#E6D8C3",
        "secondary_hex": "#B55D44",
        "accent_hex": "#F59E0B",
        "rim_hex": "#93C5FD",
    },
    {
        "tag": "arctic_silver",
        "background_hex": "#0A1019",
        "horizon_hex": "#19293D",
        "primary_hex": "#D8E2EC",
        "secondary_hex": "#4B6584",
        "accent_hex": "#22D3EE",
        "rim_hex": "#F472B6",
    },
]

_KEYWORD_PALETTE_HINTS: dict[str, int] = {
    "gold": 0,
    "brass": 0,
    "watch": 0,
    "clock": 0,
    "copper": 1,
    "bronze": 1,
    "obsidian": 1,
    "volcanic": 1,
    "steel": 2,
    "titanium": 2,
    "cobalt": 2,
    "blue": 2,
    "space": 2,
    "emerald": 3,
    "jade": 3,
    "forest": 3,
    "green": 3,
    "mars": 4,
    "terracotta": 4,
    "sunset": 4,
    "warm": 4,
    "ice": 5,
    "arctic": 5,
    "silver": 5,
    "crystal": 5,
}


def list_templates() -> list[dict[str, Any]]:
    """Return studio-friendly metadata for all 6 procedural 3D templates."""
    return [dict(TEMPLATE_CATALOG[name]) for name in TEMPLATE_NAMES]


def _make_rng(template_name: str, brief: str, seed: int) -> tuple[random.Random, str]:
    digest = hashlib.sha256(f"{template_name}|{seed}|{brief.strip().lower()}".encode()).hexdigest()
    return random.Random(int(digest[:16], 16)), digest[:16]


def _deterministic_uuid(template_name: str, brief: str, seed: int, duration_sec: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"viralfactory:{template_name}:{seed}:{duration_sec}:{brief.strip()}"))


def _safe_title(raw: str | None, fallback: str) -> str:
    candidate = (raw or fallback).strip()
    cleaned = re.sub(r"[^A-Za-z0-9çğışöüÇĞİŞÖÜ _.\-:/()]+", " ", candidate)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return (cleaned[:115] or fallback)


def _resolve_palette(
    brief: str,
    rng: random.Random,
    override: dict[str, str] | PaletteSpec | None,
) -> PaletteSpec:
    if isinstance(override, PaletteSpec):
        return override
    lowered = brief.lower()
    chosen_idx: int | None = None
    for kw, idx in _KEYWORD_PALETTE_HINTS.items():
        if kw in lowered:
            chosen_idx = idx
            break
    if chosen_idx is None:
        chosen_idx = rng.randrange(len(_CURATED_PALETTES))
    base = dict(_CURATED_PALETTES[chosen_idx])
    base.pop("tag", None)
    if isinstance(override, dict):
        for field in (
            "background_hex",
            "horizon_hex",
            "primary_hex",
            "secondary_hex",
            "accent_hex",
            "rim_hex",
        ):
            val = override.get(field)
            if isinstance(val, str) and re.fullmatch(r"^#[0-9A-Fa-f]{6}$", val.strip()):
                base[field] = val.strip().upper()
    return PaletteSpec(**base)


def _resolve_resolution(
    render_profile: RenderProfileName,
    explicit_res: tuple[int, int] | None,
) -> ResolutionSpec:
    if explicit_res is not None:
        return ResolutionSpec(width=explicit_res[0], height=explicit_res[1])
    w, h = RESOLUTION_PROFILES[render_profile]
    return ResolutionSpec(width=w, height=h)


def _samples_for_profile(render_profile: RenderProfileName, renderer: RendererName) -> int:
    if renderer == "CYCLES":
        return {"preview": 16, "balanced": 48, "premium": 96}[render_profile]
    return {"preview": 12, "balanced": 24, "premium": 48}[render_profile]


def _make_contiguous_shots(
    total_frames: int,
    specs: list[tuple[str, str, float, float, float | None, str]],
) -> list[TimelineShotSpec]:
    """Partition [1, total_frames] cleanly without gaps or overlaps.

    ``specs`` items: (shot_id, label, end_fraction, energy_level, focal_length_mm, beat_cue).
    """
    shots: list[TimelineShotSpec] = []
    cur = 1
    for idx, (shot_id, label, end_frac, energy, focal, cue) in enumerate(specs):
        if idx == len(specs) - 1:
            end_f = total_frames
        else:
            remaining_shots = len(specs) - idx - 1
            proposed = max(cur, round(total_frames * end_frac))
            end_f = min(proposed, total_frames - remaining_shots)
        shots.append(
            TimelineShotSpec(
                shot_id=shot_id,
                label=label,
                start_frame=cur,
                end_frame=end_f,
                camera_focal_length_mm=focal,
                energy_level=energy,
                beat_cue=cue,  # type: ignore[arg-type]
            )
        )
        cur = end_f + 1
    return shots


# ---------------------------------------------------------------------------
# Template 1: Precision Kinetic Horology Loop (Exact 360-degree seamless loop)
# ---------------------------------------------------------------------------


def _build_mechanical_loop(
    *,
    scene_id: str,
    title: str,
    brief_hash: str,
    seed: int,
    rng: random.Random,
    palette: PaletteSpec,
    fps: int,
    total_frames: int,
    render_profile: RenderProfileName,
    resolution: ResolutionSpec,
    renderer: RendererName,
) -> SceneDSL:
    planet_count = rng.choice([3, 4, 5, 6])
    sun_teeth = rng.choice([18, 20, 24])
    planet_teeth = rng.choice([10, 12])
    # Exact integer ratio for guaranteed seamless 360-deg loop continuity!
    sun_cycles = rng.choice([1, 2])
    # Planet turns = -sun_cycles * (sun_teeth / planet_teeth); choose teeth pair yielding integer cycles
    if (sun_cycles * sun_teeth) % planet_teeth != 0:
        sun_teeth = 24
        planet_teeth = 12
    planet_cycles = -(sun_cycles * sun_teeth) // planet_teeth
    pendulum_cycles = rng.choice([3, 4, 5])
    pendulum_amp_deg = round(rng.uniform(16.0, 26.0), 2)

    module_size = round(rng.uniform(0.115, 0.14), 4)
    sun_radius = round((sun_teeth * module_size) / 2.0, 4)
    planet_radius = round((planet_teeth * module_size) / 2.0, 4)
    center_dist = round(sun_radius + planet_radius + 0.04, 4)
    outer_ring_r = round(center_dist + planet_radius + 0.35, 4)
    orbit_start = round(rng.uniform(-45.0, 45.0), 1)
    tilt_x = round(rng.uniform(58.0, 74.0), 1)

    materials = [
        MaterialSpec(
            id="mat_brass",
            base_color_hex=palette.primary_hex,
            secondary_color_hex="#9A6D2D",
            metallic=0.94,
            roughness=0.22,
            coat_weight=0.25,
            procedural_pattern="brushed_metal",
            pattern_scale=8.0,
        ),
        MaterialSpec(
            id="mat_anodized_steel",
            base_color_hex=palette.secondary_hex,
            secondary_color_hex="#1C2533",
            metallic=0.86,
            roughness=0.32,
            coat_weight=0.15,
            procedural_pattern="brushed_metal",
            pattern_scale=12.0,
        ),
        MaterialSpec(
            id="mat_chrome",
            base_color_hex="#E2E8F0",
            metallic=0.98,
            roughness=0.12,
            coat_weight=0.4,
        ),
        MaterialSpec(
            id="mat_jewel_glow",
            base_color_hex=palette.accent_hex,
            metallic=0.1,
            roughness=0.08,
            emission_color_hex=palette.accent_hex,
            emission_strength=4.5,
            coat_weight=0.8,
        ),
        MaterialSpec(
            id="mat_dark_chassis",
            base_color_hex="#141923",
            metallic=0.65,
            roughness=0.42,
        ),
    ]

    objects: list[SceneObjectSpec] = [
        # Root chassis tilted upright for dramatic 9:16 portrait presentation
        SceneObjectSpec(
            id="mechanism_root",
            name="Horology Assembly Root",
            primitive="empty",
            location=(0.0, 0.0, 0.45),
            rotation_deg=(tilt_x, 0.0, 0.0),
        ),
        # Brushed baseplate behind gears
        SceneObjectSpec(
            id="baseplate",
            name="Machined Movement Plate",
            primitive="cylinder",
            parent_id="mechanism_root",
            material_id="mat_dark_chassis",
            location=(0.0, 0.0, -0.32),
            params=PrimitiveParams(radius=outer_ring_r + 0.15, depth=0.16, segments=48),
        ),
        # Outer chamfered bezel ring
        SceneObjectSpec(
            id="outer_bezel",
            name="Outer Horology Bezel",
            primitive="ring",
            parent_id="mechanism_root",
            material_id="mat_anodized_steel",
            location=(0.0, 0.0, 0.02),
            params=PrimitiveParams(
                radius=outer_ring_r + 0.24,
                inner_radius=outer_ring_r - 0.05,
                depth=0.42,
                segments=48,
            ),
        ),
        # Glowing outer accent filament
        SceneObjectSpec(
            id="bezel_halo",
            name="Bezel Accent Ring",
            primitive="torus",
            parent_id="mechanism_root",
            material_id="mat_jewel_glow",
            location=(0.0, 0.0, 0.23),
            params=PrimitiveParams(major_radius=outer_ring_r + 0.08, minor_radius=0.028, segments=48),
        ),
        # Central sun gear (seamless exact integer spin)
        SceneObjectSpec(
            id="sun_gear",
            name="Central Sun Spur Gear",
            primitive="gear",
            parent_id="mechanism_root",
            material_id="mat_brass",
            location=(0.0, 0.0, 0.02),
            params=PrimitiveParams(
                radius=sun_radius,
                depth=0.26,
                teeth=sun_teeth,
                tooth_depth=round(module_size * 1.15, 4),
                inner_radius=round(sun_radius * 0.28, 4),
            ),
            procedural_motion=ProceduralMotionSpec(mode="spin", axis="Z", cycles=float(sun_cycles)),
        ),
        # Central jeweled bearing cap
        SceneObjectSpec(
            id="sun_jewel",
            name="Central Ruby Bearing",
            primitive="uv_sphere",
            parent_id="mechanism_root",
            material_id="mat_jewel_glow",
            location=(0.0, 0.0, 0.22),
            scale=(1.0, 1.0, 0.55),
            params=PrimitiveParams(radius=0.22, segments=24),
        ),
    ]

    # Planetary gears + mounting studs + glowing bearings
    for idx in range(planet_count):
        angle_rad = (2.0 * math.pi * idx) / planet_count
        px = round(math.cos(angle_rad) * center_dist, 4)
        py = round(math.sin(angle_rad) * center_dist, 4)
        phase_offset = (180.0 / planet_teeth) if idx % 2 == 0 else 0.0
        objects.append(
            SceneObjectSpec(
                id=f"planet_gear_{idx + 1}",
                name=f"Planetary Gear {idx + 1}",
                primitive="gear",
                parent_id="mechanism_root",
                material_id="mat_anodized_steel" if idx % 2 == 0 else "mat_brass",
                location=(px, py, 0.02),
                rotation_deg=(0.0, 0.0, round(phase_offset, 2)),
                params=PrimitiveParams(
                    radius=planet_radius,
                    depth=0.22,
                    teeth=planet_teeth,
                    tooth_depth=round(module_size * 1.15, 4),
                    inner_radius=round(planet_radius * 0.26, 4),
                ),
                procedural_motion=ProceduralMotionSpec(
                    mode="spin",
                    axis="Z",
                    cycles=float(planet_cycles),
                    phase_deg=round(phase_offset, 2),
                ),
            )
        )
        objects.append(
            SceneObjectSpec(
                id=f"planet_pin_{idx + 1}",
                name=f"Planetary Pivot Pin {idx + 1}",
                primitive="cylinder",
                parent_id="mechanism_root",
                material_id="mat_chrome",
                location=(px, py, 0.04),
                params=PrimitiveParams(radius=0.11, depth=0.38, segments=20),
            )
        )
        # Bezel pillar bolt
        bx = round(math.cos(angle_rad + math.pi / planet_count) * (outer_ring_r + 0.1), 4)
        by = round(math.sin(angle_rad + math.pi / planet_count) * (outer_ring_r + 0.1), 4)
        objects.append(
            SceneObjectSpec(
                id=f"bezel_stud_{idx + 1}",
                name=f"Bezel Stud {idx + 1}",
                primitive="cylinder",
                parent_id="mechanism_root",
                material_id="mat_chrome",
                location=(bx, by, 0.08),
                params=PrimitiveParams(radius=0.075, depth=0.48, segments=12),
            )
        )

    # Escapement pendulum hanging below main gear assembly (exact sinusoidal seamless loop)
    objects.extend(
        [
            SceneObjectSpec(
                id="pendulum_pivot",
                name="Escapement Pendulum Pivot",
                primitive="empty",
                location=(0.0, -0.35, -0.85),
                procedural_motion=ProceduralMotionSpec(
                    mode="pendulum",
                    axis="Y",
                    cycles=float(pendulum_cycles),
                    amplitude=pendulum_amp_deg,
                ),
            ),
            SceneObjectSpec(
                id="pendulum_rod",
                name="Escapement Pendulum Rod",
                primitive="cylinder",
                parent_id="pendulum_pivot",
                material_id="mat_chrome",
                location=(0.0, 0.0, -1.25),
                params=PrimitiveParams(radius=0.045, depth=2.45, segments=16),
            ),
            SceneObjectSpec(
                id="pendulum_bob",
                name="Brass Escapement Bob",
                primitive="cylinder",
                parent_id="pendulum_pivot",
                material_id="mat_brass",
                location=(0.0, 0.0, -2.45),
                rotation_deg=(90.0, 0.0, 0.0),
                params=PrimitiveParams(radius=0.52, depth=0.22, segments=36),
            ),
            SceneObjectSpec(
                id="pendulum_bob_core",
                name="Pendulum Illuminated Core",
                primitive="torus",
                parent_id="pendulum_pivot",
                material_id="mat_jewel_glow",
                location=(0.0, 0.0, -2.45),
                rotation_deg=(90.0, 0.0, 0.0),
                params=PrimitiveParams(major_radius=0.31, minor_radius=0.035, segments=32),
            ),
            # Studio display pedestal stand
            SceneObjectSpec(
                id="stand_plinth",
                name="Studio Pedestal Plinth",
                primitive="cylinder",
                material_id="mat_dark_chassis",
                location=(0.0, 0.0, -4.1),
                params=PrimitiveParams(radius=2.1, depth=0.35, segments=48),
            ),
        ]
    )

    lighting = LightingSpec(
        world_color_hex=palette.background_hex,
        world_strength=0.28,
        cyclorama=True,
        cyclorama_color_hex=palette.horizon_hex,
        cyclorama_roughness=0.68,
        cyclorama_scale=18.0,
        lights=[
            LightSpec(
                id="key_warm",
                light_type="AREA",
                color_hex="#FFE2B8",
                energy=1150.0,
                size=4.0,
                location=(5.0, -6.0, 5.5),
                target=(0.0, 0.0, -0.3),
            ),
            LightSpec(
                id="rim_cool",
                light_type="SPOT",
                color_hex=palette.accent_hex,
                energy=1600.0,
                size=1.8,
                location=(-5.5, 4.5, 3.8),
                target=(0.0, 0.0, -0.2),
                spot_size_deg=55.0,
            ),
            LightSpec(
                id="fill_soft",
                light_type="AREA",
                color_hex="#BFD7FF",
                energy=320.0,
                size=5.5,
                location=(-5.5, -4.5, 1.2),
                target=(0.0, 0.0, -0.5),
                cast_shadow=False,
            ),
        ],
    )

    camera = CameraSpec(
        focal_length_mm=round(rng.uniform(52.0, 64.0), 1),
        use_dof=True,
        fstop=2.8,
        focus_target=(0.0, 0.0, -0.55),
        motion_mode="orbit",
        orbit_radius=round(rng.uniform(8.2, 9.6), 2),
        orbit_start_deg=orbit_start,
        orbit_end_deg=orbit_start + 360.0,  # Exact 360-deg seamless camera orbit
        elevation_start=round(rng.uniform(0.4, 1.4), 2),
        elevation_end=round(rng.uniform(0.4, 1.4), 2),
        elevation_wave_amp=round(rng.uniform(0.35, 0.8), 2),
    )

    shots = _make_contiguous_shots(
        total_frames,
        [
            ("shot_01_hook", "Precision Gear Hook Reveal", 0.25, 0.72, camera.focal_length_mm, "tick"),
            ("shot_02_mesh", "Planetary Tooth Mesh Orbit", 0.52, 0.82, camera.focal_length_mm, "tick"),
            ("shot_03_pendulum", "Escapement Pendulum Peak", 0.78, 0.90, camera.focal_length_mm, "chime"),
            ("shot_04_loop_lock", "360 Phase Loop Lock", 1.0, 0.78, camera.focal_length_mm, "lock"),
        ],
    )

    return SceneDSL(
        scene_id=scene_id,
        title=title,
        template_name="mechanical_loop",
        seed=seed,
        fps=fps,  # type: ignore[arg-type]
        frame_start=1,
        frame_end=total_frames,
        render_profile=render_profile,
        resolution=resolution,
        renderer=renderer,
        samples=_samples_for_profile(render_profile, renderer),
        color_management=ColorManagementSpec(view_transform="AgX", look="AgX - Punchy", exposure=0.15),
        palette=palette,
        lighting=lighting,
        camera=camera,
        materials=materials,
        objects=objects,
        vfx=VFXLimitsSpec(bloom_glare=True, glare_threshold=1.3, vignette_strength=0.14),
        timeline_shots=shots,
        asset_ids=[
            "procedural:vf-blender-horology-gears-v1",
            "procedural:vf-pbr-brushed-metals-v1",
        ],
        metadata={
            "brief_hash": brief_hash,
            "planet_count": planet_count,
            "sun_teeth": sun_teeth,
            "planet_teeth": planet_teeth,
            "seamless_loop": True,
        },
    )


# ---------------------------------------------------------------------------
# Template 2: Helical Marble Cascade & Illuminated Domino Gates
# ---------------------------------------------------------------------------


def _build_marble_physics(
    *,
    scene_id: str,
    title: str,
    brief_hash: str,
    seed: int,
    rng: random.Random,
    palette: PaletteSpec,
    fps: int,
    total_frames: int,
    render_profile: RenderProfileName,
    resolution: ResolutionSpec,
    renderer: RendererName,
) -> SceneDSL:
    helix_turns = round(rng.uniform(2.1, 2.9), 2)
    helix_radius = round(rng.uniform(1.65, 2.25), 2)
    top_z = 3.6
    bottom_z = -2.9
    rail_segments = rng.randint(28, 36)
    marble_count = rng.randint(4, 6)
    gate_count = rng.randint(4, 5)
    pylon_count = rng.choice([3, 4])

    materials = [
        MaterialSpec(
            id="mat_track_steel",
            base_color_hex=palette.secondary_hex,
            metallic=0.88,
            roughness=0.24,
            coat_weight=0.3,
            procedural_pattern="brushed_metal",
            pattern_scale=10.0,
        ),
        MaterialSpec(
            id="mat_marble_chrome",
            base_color_hex="#F1F5F9",
            metallic=0.99,
            roughness=0.05,
            coat_weight=0.6,
        ),
        MaterialSpec(
            id="mat_marble_copper",
            base_color_hex=palette.primary_hex,
            metallic=0.95,
            roughness=0.1,
            coat_weight=0.5,
        ),
        MaterialSpec(
            id="mat_marble_glass",
            base_color_hex=palette.accent_hex,
            metallic=0.05,
            roughness=0.06,
            transmission_weight=0.75,
            ior=1.52,
            emission_color_hex=palette.accent_hex,
            emission_strength=1.4,
        ),
        MaterialSpec(
            id="mat_gate_glow",
            base_color_hex=palette.accent_hex,
            metallic=0.2,
            roughness=0.15,
            emission_color_hex=palette.accent_hex,
            emission_strength=5.2,
        ),
        MaterialSpec(
            id="mat_core_pillar",
            base_color_hex=palette.rim_hex,
            metallic=0.15,
            roughness=0.2,
            emission_color_hex=palette.rim_hex,
            emission_strength=1.8,
            transmission_weight=0.35,
        ),
        MaterialSpec(
            id="mat_bowl",
            base_color_hex="#18202E",
            metallic=0.72,
            roughness=0.28,
            coat_weight=0.35,
        ),
    ]

    objects: list[SceneObjectSpec] = [
        # Illuminated central spine column
        SceneObjectSpec(
            id="central_column",
            name="Central Illuminated Spine",
            primitive="cylinder",
            material_id="mat_core_pillar",
            location=(0.0, 0.0, 0.35),
            params=PrimitiveParams(radius=0.32, depth=7.3, segments=32),
        ),
        # Bottom collector bowl & splitter cone
        SceneObjectSpec(
            id="collector_bowl",
            name="Bottom Collector Dish",
            primitive="ring",
            material_id="mat_bowl",
            location=(0.0, 0.0, bottom_z - 0.55),
            params=PrimitiveParams(radius=helix_radius + 0.7, inner_radius=0.35, depth=0.45, segments=48),
        ),
        SceneObjectSpec(
            id="splitter_cone",
            name="Kinetic Splitter Cone",
            primitive="cone",
            material_id="mat_marble_copper",
            location=(0.0, 0.0, bottom_z - 0.25),
            params=PrimitiveParams(radius=0.85, radius_top=0.08, depth=0.85, segments=32),
        ),
    ]

    # Vertical structural pylons
    for p in range(pylon_count):
        ang = (2.0 * math.pi * p) / pylon_count
        px = round(math.cos(ang) * (helix_radius + 0.38), 3)
        py = round(math.sin(ang) * (helix_radius + 0.38), 3)
        objects.append(
            SceneObjectSpec(
                id=f"pylon_{p + 1}",
                name=f"Support Pylon {p + 1}",
                primitive="cylinder",
                material_id="mat_track_steel",
                location=(px, py, 0.25),
                params=PrimitiveParams(radius=0.065, depth=7.2, segments=14),
            )
        )

    # Helical spiral track segments
    dz_total = bottom_z - top_z
    slope_deg = math.degrees(math.atan2(dz_total, 2.0 * math.pi * helix_turns * helix_radius))
    seg_len = round((2.0 * math.pi * helix_turns * helix_radius) / rail_segments * 1.08, 3)

    for i in range(rail_segments):
        u = (i + 0.5) / rail_segments
        theta = 2.0 * math.pi * helix_turns * u
        rx = round(math.cos(theta) * helix_radius, 3)
        ry = round(math.sin(theta) * helix_radius, 3)
        rz = round(top_z + dz_total * u - 0.22, 3)
        yaw_deg = round(math.degrees(theta) + 90.0, 2)
        objects.append(
            SceneObjectSpec(
                id=f"track_seg_{i + 1:02d}",
                name=f"Helical Track Segment {i + 1}",
                primitive="cube",
                material_id="mat_track_steel",
                location=(rx, ry, rz),
                rotation_deg=(round(-slope_deg, 2), 0.0, yaw_deg),
                scale=(round(seg_len, 3), 0.52, 0.09),
                params=PrimitiveParams(size=1.0, bevel_width=0.02),
            )
        )

    # Illuminated domino gate arches along spiral that tip as the lead marble passes!
    for g in range(gate_count):
        u = (g + 0.7) / (gate_count + 0.5)
        theta = 2.0 * math.pi * helix_turns * u
        gx = round(math.cos(theta) * helix_radius, 3)
        gy = round(math.sin(theta) * helix_radius, 3)
        gz = round(top_z + dz_total * u + 0.05, 3)
        yaw_deg = round(math.degrees(theta) + 90.0, 2)
        pass_frame = max(2, min(total_frames - 12, round(1 + u * (total_frames - 18))))
        objects.append(
            SceneObjectSpec(
                id=f"domino_gate_{g + 1}",
                name=f"Illuminated Gate {g + 1}",
                primitive="arch",
                material_id="mat_gate_glow",
                location=(gx, gy, gz),
                rotation_deg=(0.0, 0.0, yaw_deg),
                params=PrimitiveParams(radius=0.46, inner_radius=0.34, depth=0.14, segments=20),
                keyframes=[
                    TransformKeyframe(frame=1, rotation_deg=(0.0, 0.0, yaw_deg), easing="BEZIER"),
                    TransformKeyframe(frame=max(2, pass_frame - 2), rotation_deg=(0.0, 0.0, yaw_deg), easing="BEZIER"),
                    TransformKeyframe(frame=min(total_frames, pass_frame + 10), rotation_deg=(0.0, 68.0, yaw_deg), easing="BACK"),
                    TransformKeyframe(frame=total_frames, rotation_deg=(0.0, 62.0, yaw_deg), easing="BEZIER"),
                ],
            )
        )

    # Cascading metallic & glass marbles with staggered release phases
    marble_mats = ["mat_marble_chrome", "mat_marble_copper", "mat_marble_glass"]
    for m in range(marble_count):
        stagger_frames = int(m * (total_frames * 0.08))
        m_start = min(total_frames - 20, 1 + stagger_frames)
        m_end = min(total_frames, m_start + int(total_frames * 0.86))
        marble_r = round(rng.uniform(0.24, 0.30), 3)
        objects.append(
            SceneObjectSpec(
                id=f"marble_{m + 1}",
                name=f"Kinetic Marble {m + 1}",
                primitive="uv_sphere",
                material_id=marble_mats[m % len(marble_mats)],
                location=(helix_radius, 0.0, top_z),
                params=PrimitiveParams(radius=marble_r, segments=28),
                procedural_motion=ProceduralMotionSpec(
                    mode="spiral_roll",
                    axis="Z",
                    cycles=helix_turns,
                    orbit_radius=helix_radius,
                    height_delta=dz_total,
                    phase_deg=round(m * 8.0, 1),
                    start_frame=m_start,
                    end_frame=m_end,
                ),
            )
        )

    # Sweeping crane camera tracking the cascading lead marble down the spiral
    cam_locs: list[KeyframeVec3] = []
    cam_targets: list[KeyframeVec3] = []
    steps = 7
    for s in range(steps):
        frac = s / (steps - 1)
        f = max(1, min(total_frames, round(1 + frac * (total_frames - 1))))
        cam_theta = 2.0 * math.pi * (helix_turns * 0.55) * frac + rng.uniform(-0.15, 0.15)
        dist = 7.4 + 2.2 * frac
        cz = round(top_z - 0.3 + dz_total * frac * 0.82 + 1.1, 3)
        tz = round(top_z - 0.5 + dz_total * frac * 0.85, 3)
        cam_locs.append(
            KeyframeVec3(
                frame=f,
                value=(round(math.cos(cam_theta) * dist, 3), round(math.sin(cam_theta) * dist, 3), cz),
                easing="BEZIER",
            )
        )
        cam_targets.append(KeyframeVec3(frame=f, value=(0.0, 0.0, tz), easing="BEZIER"))

    lighting = LightingSpec(
        world_color_hex=palette.background_hex,
        world_strength=0.25,
        cyclorama=True,
        cyclorama_color_hex=palette.horizon_hex,
        cyclorama_roughness=0.58,
        cyclorama_scale=20.0,
        lights=[
            LightSpec(
                id="key_gallery",
                light_type="AREA",
                color_hex="#FFF4E0",
                energy=1300.0,
                size=4.5,
                location=(6.0, -5.0, 7.0),
                target=(0.0, 0.0, 0.5),
            ),
            LightSpec(
                id="rim_accent",
                light_type="SPOT",
                color_hex=palette.accent_hex,
                energy=1800.0,
                size=2.0,
                location=(-6.0, 5.0, 4.0),
                target=(0.0, 0.0, 0.0),
                spot_size_deg=60.0,
            ),
            LightSpec(
                id="bottom_uplight",
                light_type="AREA",
                color_hex=palette.rim_hex,
                energy=480.0,
                size=3.5,
                location=(0.0, -5.5, -2.5),
                target=(0.0, 0.0, -1.5),
                cast_shadow=False,
            ),
        ],
    )

    camera = CameraSpec(
        focal_length_mm=round(rng.uniform(44.0, 54.0), 1),
        use_dof=True,
        fstop=2.4,
        focus_target=(0.0, 0.0, 1.0),
        motion_mode="keyframes",
        location_keyframes=cam_locs,
        target_keyframes=cam_targets,
    )

    shots = _make_contiguous_shots(
        total_frames,
        [
            ("shot_01_drop", "Upper Helix Marble Launch", 0.24, 0.78, 48.0, "impact"),
            ("shot_02_gates", "Illuminated Domino Gate Chain", 0.56, 0.88, 45.0, "chime"),
            ("shot_03_cascade", "Lower Spiral Acceleration", 0.82, 0.94, 42.0, "whoosh"),
            ("shot_04_splitter", "Collector Bowl Payoff", 1.0, 0.85, 38.0, "lock"),
        ],
    )

    return SceneDSL(
        scene_id=scene_id,
        title=title,
        template_name="marble_physics",
        seed=seed,
        fps=fps,  # type: ignore[arg-type]
        frame_start=1,
        frame_end=total_frames,
        render_profile=render_profile,
        resolution=resolution,
        renderer=renderer,
        samples=_samples_for_profile(render_profile, renderer),
        color_management=ColorManagementSpec(view_transform="AgX", look="AgX - High Contrast", exposure=0.12),
        palette=palette,
        lighting=lighting,
        camera=camera,
        materials=materials,
        objects=objects,
        vfx=VFXLimitsSpec(bloom_glare=True, glare_threshold=1.1, vignette_strength=0.12),
        timeline_shots=shots,
        asset_ids=[
            "procedural:vf-blender-helical-track-v1",
            "procedural:vf-pbr-glass-chrome-v1",
        ],
        metadata={
            "brief_hash": brief_hash,
            "marble_count": marble_count,
            "gate_count": gate_count,
            "helix_turns": helix_turns,
        },
    )


# ---------------------------------------------------------------------------
# Template 3: Deep-Space Exoplanet Scientific Scale Comparison
# ---------------------------------------------------------------------------


def _build_planet_scale(
    *,
    scene_id: str,
    title: str,
    brief_hash: str,
    seed: int,
    rng: random.Random,
    palette: PaletteSpec,
    fps: int,
    total_frames: int,
    render_profile: RenderProfileName,
    resolution: ResolutionSpec,
    renderer: RendererName,
) -> SceneDSL:
    planet_count = rng.choice([4, 5])
    # Carefully calibrated vertical/diagonal scale ladder for 9:16 cosmic pull-back reveal
    base_radii = [0.28, 0.54, 0.95, 1.65, 2.55][:planet_count]
    radii = [round(r * rng.uniform(0.92, 1.08), 3) for r in base_radii]

    planet_themes = [
        ("#94A3B8", "#475569", "rocky_noise", 0.82),
        ("#D97742", "#7C2D12", "rocky_noise", 0.76),
        ("#2E86AB", "#1E4E5F", "planet_bands", 0.42),
        ("#E0B973", "#8C5A2B", "planet_bands", 0.58),
        ("#4F86C6", "#1D3557", "planet_bands", 0.48),
    ]
    rng.shuffle(planet_themes[1:3])

    materials: list[MaterialSpec] = [
        MaterialSpec(
            id="mat_orbit_ring",
            base_color_hex=palette.accent_hex,
            metallic=0.1,
            roughness=0.2,
            emission_color_hex=palette.accent_hex,
            emission_strength=3.2,
        ),
        MaterialSpec(
            id="mat_scale_bar",
            base_color_hex=palette.rim_hex,
            metallic=0.2,
            roughness=0.25,
            emission_color_hex=palette.rim_hex,
            emission_strength=4.0,
        ),
        MaterialSpec(
            id="mat_saturn_ring",
            base_color_hex="#D9C398",
            secondary_color_hex="#6D5838",
            metallic=0.1,
            roughness=0.65,
            procedural_pattern="wood_rings",
            pattern_scale=9.0,
            alpha=0.88,
        ),
    ]

    objects: list[SceneObjectSpec] = []
    positions: list[tuple[float, float, float]] = []
    cur_z = -2.2
    x_sign = 1.0 if rng.random() > 0.5 else -1.0

    for idx, rad in enumerate(radii):
        c1, c2, pat, rough = planet_themes[idx % len(planet_themes)]
        mat_id = f"mat_planet_{idx + 1}"
        materials.append(
            MaterialSpec(
                id=mat_id,
                base_color_hex=c1,
                secondary_color_hex=c2,
                metallic=0.02,
                roughness=rough,
                procedural_pattern=pat,  # type: ignore[arg-type]
                pattern_scale=round(rng.uniform(3.0, 7.0), 2),
            )
        )
        if idx > 0:
            cur_z += radii[idx - 1] + rad + 0.85
        px = round(x_sign * (0.28 * idx * (1 if idx % 2 == 0 else -1)), 3)
        py = round(-0.35 * idx, 3)
        pz = round(cur_z, 3)
        positions.append((px, py, pz))
        tilt = round(rng.uniform(6.0, 24.0), 1)

        objects.append(
            SceneObjectSpec(
                id=f"planet_{idx + 1}",
                name=f"Exoplanet {idx + 1}",
                primitive="uv_sphere",
                material_id=mat_id,
                location=(px, py, pz),
                rotation_deg=(tilt, 0.0, 0.0),
                params=PrimitiveParams(radius=rad, segments=48),
                procedural_motion=ProceduralMotionSpec(
                    mode="spin",
                    axis="Z",
                    cycles=round(max(0.5, 2.2 - 0.35 * idx), 2),
                ),
            )
        )
        # Glowing thin scientific orbital ring
        objects.append(
            SceneObjectSpec(
                id=f"orbit_ring_{idx + 1}",
                name=f"Orbital Measurement Ring {idx + 1}",
                primitive="torus",
                material_id="mat_orbit_ring",
                location=(px, py, pz),
                rotation_deg=(tilt + 74.0, round(rng.uniform(-12.0, 12.0), 1), 0.0),
                params=PrimitiveParams(major_radius=round(rad * 1.38, 3), minor_radius=0.016, segments=64),
            )
        )
        # Glowing diameter scale bar beneath each planet
        objects.append(
            SceneObjectSpec(
                id=f"scale_bar_{idx + 1}",
                name=f"Diameter Scale Bar {idx + 1}",
                primitive="cube",
                material_id="mat_scale_bar",
                location=(px, py, round(pz - rad - 0.24, 3)),
                scale=(round(rad * 2.0, 3), 0.04, 0.04),
                params=PrimitiveParams(size=1.0, bevel_width=0.005),
            )
        )
        # Planetary ring system on the largest gas giant(s)
        if idx >= planet_count - 2 and rad >= 1.3:
            objects.append(
                SceneObjectSpec(
                    id=f"gas_ring_{idx + 1}",
                    name=f"Planetary Dust Ring {idx + 1}",
                    primitive="ring",
                    material_id="mat_saturn_ring",
                    location=(px, py, pz),
                    rotation_deg=(tilt + 14.0, -10.0, 0.0),
                    params=PrimitiveParams(
                        radius=round(rad * 1.92, 3),
                        inner_radius=round(rad * 1.24, 3),
                        depth=0.025,
                        segments=64,
                    ),
                )
            )
            # Orbiting shepherd moon
            objects.append(
                SceneObjectSpec(
                    id=f"moon_{idx + 1}",
                    name=f"Shepherd Moon {idx + 1}",
                    primitive="ico_sphere",
                    material_id="mat_planet_1",
                    location=(px, py, pz),
                    params=PrimitiveParams(radius=round(rad * 0.12, 3), subdivisions=2),
                    procedural_motion=ProceduralMotionSpec(
                        mode="orbit_local",
                        axis="Z",
                        cycles=2.0,
                        orbit_radius=round(rad * 1.55, 3),
                    ),
                )
            )

    # Pull-back dolly reveal from tight close-up on smallest rocky world to full galactic scale ladder
    first_pos = positions[0]
    mid_pos = positions[len(positions) // 2]
    last_pos = positions[-1]
    center_z = round((first_pos[2] + last_pos[2]) * 0.52, 3)
    full_dist = round((last_pos[2] - first_pos[2]) * 1.42 + 6.5, 2)

    cam_locs = [
        KeyframeVec3(frame=1, value=(first_pos[0] + 0.6, -2.5, first_pos[2] + 0.15), easing="BEZIER"),
        KeyframeVec3(
            frame=int(total_frames * 0.35),
            value=(mid_pos[0] - 1.2, -6.2, mid_pos[2]),
            easing="BEZIER",
        ),
        KeyframeVec3(
            frame=int(total_frames * 0.72),
            value=(1.8, -full_dist * 0.78, center_z + 0.8),
            easing="BEZIER",
        ),
        KeyframeVec3(frame=total_frames, value=(-1.2, -full_dist, center_z + 1.2), easing="BEZIER"),
    ]
    cam_targets = [
        KeyframeVec3(frame=1, value=first_pos, easing="BEZIER"),
        KeyframeVec3(frame=int(total_frames * 0.35), value=mid_pos, easing="BEZIER"),
        KeyframeVec3(frame=int(total_frames * 0.72), value=(0.0, -0.6, center_z + 0.3), easing="BEZIER"),
        KeyframeVec3(frame=total_frames, value=(0.0, -0.8, center_z + 0.5), easing="BEZIER"),
    ]

    lighting = LightingSpec(
        world_color_hex="#03050B",
        world_strength=0.14,
        starfield_backdrop=True,
        cyclorama=False,
        cyclorama_color_hex="#03050B",
        lights=[
            LightSpec(
                id="solar_key",
                light_type="SUN",
                color_hex="#FFF5E4",
                energy=5.5,
                size=0.5,
                location=(12.0, -10.0, 9.0),
                target=(0.0, 0.0, center_z),
            ),
            LightSpec(
                id="cosmic_rim",
                light_type="AREA",
                color_hex=palette.accent_hex,
                energy=1200.0,
                size=8.0,
                location=(-11.0, 8.0, center_z + 4.0),
                target=(0.0, 0.0, center_z),
            ),
        ],
    )

    camera = CameraSpec(
        focal_length_mm=48.0,
        use_dof=False,
        focus_target=first_pos,
        motion_mode="keyframes",
        location_keyframes=cam_locs,
        target_keyframes=cam_targets,
        lens_keyframes=[
            KeyframeFloat(frame=1, value=55.0, easing="BEZIER"),
            KeyframeFloat(frame=total_frames, value=38.0, easing="BEZIER"),
        ],
    )

    shots = _make_contiguous_shots(
        total_frames,
        [
            ("shot_01_micro", "Rocky Dwarf Hook Close-Up", 0.22, 0.55, 55.0, "impact"),
            ("shot_02_terrestrial", "Terrestrial Scale Pull-Back", 0.50, 0.72, 48.0, "whoosh"),
            ("shot_03_giants", "Ringed Gas Giant Reveal", 0.80, 0.92, 42.0, "chime"),
            ("shot_04_panorama", "Full Cosmic Scale Panorama", 1.0, 0.80, 38.0, "lock"),
        ],
    )

    return SceneDSL(
        scene_id=scene_id,
        title=title,
        template_name="planet_scale",
        seed=seed,
        fps=fps,  # type: ignore[arg-type]
        frame_start=1,
        frame_end=total_frames,
        render_profile=render_profile,
        resolution=resolution,
        renderer=renderer,
        samples=_samples_for_profile(render_profile, renderer),
        color_management=ColorManagementSpec(view_transform="AgX", look="AgX - High Contrast", exposure=0.2),
        palette=palette,
        lighting=lighting,
        camera=camera,
        materials=materials,
        objects=objects,
        vfx=VFXLimitsSpec(bloom_glare=True, glare_threshold=1.0, vignette_strength=0.16),
        timeline_shots=shots,
        asset_ids=[
            "procedural:vf-blender-exoplanets-v1",
            "procedural:vf-pbr-planetary-bands-v1",
        ],
        metadata={
            "brief_hash": brief_hash,
            "planet_count": planet_count,
            "max_radius": max(radii),
        },
    )


# ---------------------------------------------------------------------------
# Template 4: Stylized Isometric Floating Cliff Lighthouse Diorama
# ---------------------------------------------------------------------------


def _build_miniature_diorama(
    *,
    scene_id: str,
    title: str,
    brief_hash: str,
    seed: int,
    rng: random.Random,
    palette: PaletteSpec,
    fps: int,
    total_frames: int,
    render_profile: RenderProfileName,
    resolution: ResolutionSpec,
    renderer: RendererName,
) -> SceneDSL:
    pine_count = rng.randint(4, 7)
    cloud_count = rng.randint(3, 5)
    beacon_rotations = rng.choice([2, 3])
    lighthouse_height = round(rng.uniform(2.5, 3.2), 2)
    orbit_start = round(rng.uniform(-55.0, -15.0), 1)
    orbit_sweep = round(rng.uniform(75.0, 125.0), 1)

    materials = [
        MaterialSpec(
            id="mat_cliff_rock",
            base_color_hex="#334155",
            secondary_color_hex="#1E293B",
            metallic=0.05,
            roughness=0.88,
            procedural_pattern="rocky_noise",
            pattern_scale=5.0,
        ),
        MaterialSpec(
            id="mat_moss_terrace",
            base_color_hex="#2D6A4F",
            secondary_color_hex="#1B4332",
            metallic=0.0,
            roughness=0.82,
            procedural_pattern="rocky_noise",
            pattern_scale=7.0,
        ),
        MaterialSpec(
            id="mat_lighthouse_plaster",
            base_color_hex="#F1EFEA",
            metallic=0.0,
            roughness=0.65,
        ),
        MaterialSpec(
            id="mat_lighthouse_stripe",
            base_color_hex=palette.secondary_hex if palette.secondary_hex != "#3B4C63" else "#B84A39",
            metallic=0.08,
            roughness=0.52,
        ),
        MaterialSpec(
            id="mat_warm_window",
            base_color_hex="#FBBF24",
            metallic=0.0,
            roughness=0.1,
            emission_color_hex="#F59E0B",
            emission_strength=8.5,
        ),
        MaterialSpec(
            id="mat_beacon_beam",
            base_color_hex="#FEF08A",
            metallic=0.0,
            roughness=0.1,
            emission_color_hex="#FDE047",
            emission_strength=4.5,
            alpha=0.32,
            transmission_weight=0.65,
        ),
        MaterialSpec(
            id="mat_pine",
            base_color_hex="#1F513F",
            metallic=0.0,
            roughness=0.78,
        ),
        MaterialSpec(
            id="mat_cloud",
            base_color_hex="#E2E8F0",
            metallic=0.0,
            roughness=0.92,
            emission_color_hex="#93C5FD",
            emission_strength=0.28,
        ),
        MaterialSpec(
            id="mat_roof_copper",
            base_color_hex=palette.primary_hex,
            metallic=0.72,
            roughness=0.32,
        ),
    ]

    objects: list[SceneObjectSpec] = [
        # Root floating island gently bobbing in mid-air
        SceneObjectSpec(
            id="island_root",
            name="Floating Cliff Island Root",
            primitive="empty",
            location=(0.0, 0.0, -0.35),
            procedural_motion=ProceduralMotionSpec(mode="bob", axis="Z", cycles=2.0, amplitude=0.16),
        ),
        # Lower tapered rocky cliff underside
        SceneObjectSpec(
            id="cliff_cone_main",
            name="Floating Cliff Underside",
            primitive="cone",
            parent_id="island_root",
            material_id="mat_cliff_rock",
            location=(0.0, 0.0, -1.65),
            rotation_deg=(180.0, 0.0, 22.0),
            params=PrimitiveParams(radius=2.35, radius_top=0.22, depth=2.9, segments=9),
            smooth_shading=False,
        ),
        # Secondary side rock spur
        SceneObjectSpec(
            id="cliff_spur",
            name="Side Rocky Outcrop",
            primitive="ico_sphere",
            parent_id="island_root",
            material_id="mat_cliff_rock",
            location=(-1.45, 0.55, -0.75),
            scale=(1.1, 0.9, 1.35),
            params=PrimitiveParams(radius=0.85, subdivisions=1),
            smooth_shading=False,
        ),
        # Main terraced moss plateau
        SceneObjectSpec(
            id="terrace_lower",
            name="Lower Island Terrace",
            primitive="cylinder",
            parent_id="island_root",
            material_id="mat_moss_terrace",
            location=(0.0, 0.0, -0.05),
            params=PrimitiveParams(radius=2.4, depth=0.38, segments=12),
            smooth_shading=False,
        ),
        SceneObjectSpec(
            id="terrace_upper",
            name="Upper Lighthouse Terrace",
            primitive="cylinder",
            parent_id="island_root",
            material_id="mat_moss_terrace",
            location=(0.35, 0.25, 0.32),
            params=PrimitiveParams(radius=1.35, depth=0.45, segments=10),
            smooth_shading=False,
        ),
        # Tapered lighthouse tower
        SceneObjectSpec(
            id="lighthouse_tower",
            name="Coastal Lighthouse Tower",
            primitive="cone",
            parent_id="island_root",
            material_id="mat_lighthouse_plaster",
            location=(0.35, 0.25, 0.55 + lighthouse_height * 0.5),
            params=PrimitiveParams(radius=0.56, radius_top=0.36, depth=lighthouse_height, segments=24),
        ),
        # Decorative architectural band
        SceneObjectSpec(
            id="lighthouse_band",
            name="Lighthouse Contrast Band",
            primitive="cylinder",
            parent_id="island_root",
            material_id="mat_lighthouse_stripe",
            location=(0.35, 0.25, 0.55 + lighthouse_height * 0.52),
            params=PrimitiveParams(radius=0.49, depth=0.55, segments=24),
        ),
        # Balcony deck
        SceneObjectSpec(
            id="lighthouse_gallery",
            name="Lighthouse Gallery Deck",
            primitive="cylinder",
            parent_id="island_root",
            material_id="mat_roof_copper",
            location=(0.35, 0.25, 0.55 + lighthouse_height + 0.05),
            params=PrimitiveParams(radius=0.52, depth=0.12, segments=24),
        ),
        # Lantern glowing glass core
        SceneObjectSpec(
            id="lantern_core",
            name="Glowing Lantern Room",
            primitive="cylinder",
            parent_id="island_root",
            material_id="mat_warm_window",
            location=(0.35, 0.25, 0.55 + lighthouse_height + 0.36),
            params=PrimitiveParams(radius=0.31, depth=0.52, segments=20),
        ),
        # Lighthouse roof dome
        SceneObjectSpec(
            id="lighthouse_roof",
            name="Copper Lantern Dome",
            primitive="cone",
            parent_id="island_root",
            material_id="mat_roof_copper",
            location=(0.35, 0.25, 0.55 + lighthouse_height + 0.82),
            params=PrimitiveParams(radius=0.42, radius_top=0.03, depth=0.46, segments=24),
        ),
        # Rotating beacon beam rig
        SceneObjectSpec(
            id="beacon_rig",
            name="Rotating Beacon Rig",
            primitive="empty",
            parent_id="island_root",
            location=(0.35, 0.25, 0.55 + lighthouse_height + 0.36),
            procedural_motion=ProceduralMotionSpec(mode="spin", axis="Z", cycles=float(beacon_rotations)),
        ),
        SceneObjectSpec(
            id="beacon_cone_a",
            name="Beacon Light Cone A",
            primitive="cone",
            parent_id="beacon_rig",
            material_id="mat_beacon_beam",
            location=(2.1, 0.0, 0.0),
            rotation_deg=(0.0, -90.0, 0.0),
            params=PrimitiveParams(radius=0.82, radius_top=0.14, depth=3.8, segments=24),
        ),
        SceneObjectSpec(
            id="beacon_cone_b",
            name="Beacon Light Cone B",
            primitive="cone",
            parent_id="beacon_rig",
            material_id="mat_beacon_beam",
            location=(-2.1, 0.0, 0.0),
            rotation_deg=(0.0, 90.0, 0.0),
            params=PrimitiveParams(radius=0.82, radius_top=0.14, depth=3.8, segments=24),
        ),
        # Keeper's stone cottage + pitched roof + warm glowing windows
        SceneObjectSpec(
            id="cottage_body",
            name="Keeper Cottage",
            primitive="cube",
            parent_id="island_root",
            material_id="mat_lighthouse_plaster",
            location=(-0.92, -0.58, 0.48),
            rotation_deg=(0.0, 0.0, 24.0),
            scale=(0.95, 0.72, 0.68),
            params=PrimitiveParams(size=1.0, bevel_width=0.03),
        ),
        SceneObjectSpec(
            id="cottage_roof",
            name="Cottage Pitched Roof",
            primitive="prism",
            parent_id="island_root",
            material_id="mat_lighthouse_stripe",
            location=(-0.92, -0.58, 1.02),
            rotation_deg=(0.0, 0.0, 24.0),
            scale=(1.08, 0.88, 0.5),
        ),
        SceneObjectSpec(
            id="cottage_win_1",
            name="Warm Cottage Window Front",
            primitive="cube",
            parent_id="island_root",
            material_id="mat_warm_window",
            location=(-0.74, -0.94, 0.52),
            rotation_deg=(0.0, 0.0, 24.0),
            scale=(0.24, 0.06, 0.26),
        ),
        SceneObjectSpec(
            id="cottage_win_2",
            name="Warm Cottage Window Side",
            primitive="cube",
            parent_id="island_root",
            material_id="mat_warm_window",
            location=(-1.38, -0.44, 0.52),
            rotation_deg=(0.0, 0.0, 24.0),
            scale=(0.06, 0.24, 0.26),
        ),
    ]

    # Stylized layered pine trees scattered around lower terrace
    for p in range(pine_count):
        ang = math.radians(110.0 + p * (210.0 / max(1, pine_count - 1)) + rng.uniform(-12.0, 12.0))
        rad_dist = round(rng.uniform(1.35, 2.0), 2)
        tx = round(math.cos(ang) * rad_dist, 3)
        ty = round(math.sin(ang) * rad_dist, 3)
        th = round(rng.uniform(0.65, 1.15), 2)
        objects.append(
            SceneObjectSpec(
                id=f"pine_{p + 1}",
                name=f"Miniature Pine Tree {p + 1}",
                primitive="cone",
                parent_id="island_root",
                material_id="mat_pine",
                location=(tx, ty, 0.14 + th * 0.5),
                params=PrimitiveParams(radius=round(th * 0.34, 3), radius_top=0.02, depth=th, segments=7),
                smooth_shading=False,
            )
        )

    # Drifting stylized clouds orbiting calmly around the floating island
    for c in range(cloud_count):
        c_rad = round(rng.uniform(2.6, 3.8), 2)
        c_z = round(rng.uniform(1.4, 4.1), 2)
        c_phase = round(c * (360.0 / cloud_count) + rng.uniform(-15.0, 15.0), 1)
        objects.append(
            SceneObjectSpec(
                id=f"cloud_{c + 1}",
                name=f"Drifting Miniature Cloud {c + 1}",
                primitive="capsule",
                material_id="mat_cloud",
                location=(0.0, 0.0, c_z),
                rotation_deg=(0.0, 90.0, c_phase),
                scale=(0.55, 0.85, 0.45),
                params=PrimitiveParams(radius=0.42, depth=0.9, segments=16),
                procedural_motion=ProceduralMotionSpec(
                    mode="orbit_local",
                    axis="Z",
                    cycles=0.35,
                    orbit_radius=c_rad,
                    phase_deg=c_phase,
                ),
            )
        )

    lighting = LightingSpec(
        world_color_hex="#0B132B",
        world_strength=0.45,
        cyclorama=True,
        cyclorama_color_hex="#15223B",
        cyclorama_roughness=0.78,
        cyclorama_scale=24.0,
        lights=[
            LightSpec(
                id="dawn_key",
                light_type="AREA",
                color_hex="#FFD6A5",
                energy=1050.0,
                size=5.0,
                location=(6.5, -6.5, 5.0),
                target=(0.0, 0.0, 1.0),
            ),
            LightSpec(
                id="twilight_fill",
                light_type="AREA",
                color_hex="#638ECB",
                energy=580.0,
                size=6.5,
                location=(-6.0, 4.5, 6.5),
                target=(0.0, 0.0, 1.0),
            ),
            LightSpec(
                id="lantern_point",
                light_type="POINT",
                color_hex="#FBBF24",
                energy=320.0,
                size=0.3,
                location=(0.35, 0.25, 0.55 + lighthouse_height),
                target=(0.0, 0.0, 0.0),
            ),
        ],
    )

    camera = CameraSpec(
        focal_length_mm=round(rng.uniform(58.0, 72.0), 1),  # Miniature tilt-shift isometric look
        use_dof=True,
        fstop=2.0,
        focus_target=(0.0, 0.0, 1.15),
        motion_mode="orbit",
        orbit_radius=round(rng.uniform(10.5, 12.2), 2),
        orbit_start_deg=orbit_start,
        orbit_end_deg=orbit_start + orbit_sweep,
        elevation_start=round(rng.uniform(4.2, 5.4), 2),
        elevation_end=round(rng.uniform(3.2, 4.4), 2),
        elevation_wave_amp=0.25,
    )

    shots = _make_contiguous_shots(
        total_frames,
        [
            ("shot_01_establish", "Twilight Island Establish", 0.26, 0.62, camera.focal_length_mm, "chime"),
            ("shot_02_beacon", "Lighthouse Beacon Sweep", 0.58, 0.78, camera.focal_length_mm, "whoosh"),
            ("shot_03_cottage", "Warm Window and Cloud Drift", 0.84, 0.72, camera.focal_length_mm, "chime"),
            ("shot_04_dawn", "Dawn Silhouette Payoff", 1.0, 0.68, camera.focal_length_mm, "lock"),
        ],
    )

    return SceneDSL(
        scene_id=scene_id,
        title=title,
        template_name="miniature_diorama",
        seed=seed,
        fps=fps,  # type: ignore[arg-type]
        frame_start=1,
        frame_end=total_frames,
        render_profile=render_profile,
        resolution=resolution,
        renderer=renderer,
        samples=_samples_for_profile(render_profile, renderer),
        color_management=ColorManagementSpec(view_transform="AgX", look="AgX - Punchy", exposure=0.22),
        palette=palette,
        lighting=lighting,
        camera=camera,
        materials=materials,
        objects=objects,
        vfx=VFXLimitsSpec(bloom_glare=True, glare_threshold=1.0, volumetric_mist=False, vignette_strength=0.18),
        timeline_shots=shots,
        asset_ids=[
            "procedural:vf-blender-lighthouse-diorama-v1",
            "procedural:vf-pbr-stylized-architectural-v1",
        ],
        metadata={
            "brief_hash": brief_hash,
            "pine_count": pine_count,
            "cloud_count": cloud_count,
            "lighthouse_height": lighthouse_height,
        },
    )


# ---------------------------------------------------------------------------
# Template 5: Articulated Automaton & Crystal Awakening (3-Act Mini-Story)
# ---------------------------------------------------------------------------


def _build_robot_story(
    *,
    scene_id: str,
    title: str,
    brief_hash: str,
    seed: int,
    rng: random.Random,
    palette: PaletteSpec,
    fps: int,
    total_frames: int,
    render_profile: RenderProfileName,
    resolution: ResolutionSpec,
    renderer: RendererName,
) -> SceneDSL:
    shard_count = rng.randint(4, 7)
    robot_scale_h = round(rng.uniform(0.92, 1.1), 2)
    f_act1 = max(2, round(total_frames * 0.28))
    f_act2_mid = max(f_act1 + 2, round(total_frames * 0.52))
    f_act2_end = max(f_act2_mid + 2, round(total_frames * 0.72))
    f_act3_peak = max(f_act2_end + 2, round(total_frames * 0.86))

    materials = [
        MaterialSpec(
            id="mat_ceramic_body",
            base_color_hex="#E5E9F0",
            metallic=0.12,
            roughness=0.24,
            coat_weight=0.55,
        ),
        MaterialSpec(
            id="mat_joint_metal",
            base_color_hex=palette.secondary_hex,
            metallic=0.88,
            roughness=0.28,
        ),
        MaterialSpec(
            id="mat_visor_glass",
            base_color_hex="#0B1120",
            metallic=0.2,
            roughness=0.06,
            coat_weight=0.9,
        ),
        MaterialSpec(
            id="mat_optic_eye",
            base_color_hex=palette.accent_hex,
            metallic=0.0,
            roughness=0.08,
            emission_color_hex=palette.accent_hex,
            emission_strength=7.0,
        ),
        MaterialSpec(
            id="mat_crystal",
            base_color_hex=palette.rim_hex,
            metallic=0.1,
            roughness=0.08,
            transmission_weight=0.65,
            ior=1.65,
            emission_color_hex=palette.rim_hex,
            emission_strength=1.2,
            coat_weight=0.8,
        ),
        MaterialSpec(
            id="mat_plinth",
            base_color_hex="#182131",
            metallic=0.45,
            roughness=0.38,
            procedural_pattern="grid_subtle",
            pattern_scale=6.0,
        ),
    ]

    objects: list[SceneObjectSpec] = [
        # Stage pedestal floor
        SceneObjectSpec(
            id="stage_floor",
            name="Studio Stage Pedestal",
            primitive="cylinder",
            material_id="mat_plinth",
            location=(0.0, 0.0, -1.65),
            params=PrimitiveParams(radius=3.4, depth=0.3, segments=48),
        ),
        # Crystal artifact pedestal
        SceneObjectSpec(
            id="crystal_stand",
            name="Crystal Artifact Pedestal",
            primitive="cylinder",
            material_id="mat_joint_metal",
            location=(0.0, -1.35, -1.18),
            params=PrimitiveParams(radius=0.55, depth=0.68, segments=24),
        ),
        # Floating crystal cube — awakens in Act 2 and rises radiantly in Act 3!
        SceneObjectSpec(
            id="crystal_cube",
            name="Dormant Crystal Cube",
            primitive="cube",
            material_id="mat_crystal",
            location=(0.0, -1.35, -0.45),
            rotation_deg=(35.0, 25.0, 0.0),
            scale=(0.56, 0.56, 0.56),
            params=PrimitiveParams(size=1.0, bevel_width=0.06),
            keyframes=[
                TransformKeyframe(frame=1, location=(0.0, -1.35, -0.45), rotation_deg=(35.0, 25.0, 0.0), scale=(0.52, 0.52, 0.52), emission_strength=0.6, easing="BEZIER"),
                TransformKeyframe(frame=f_act1, location=(0.0, -1.35, -0.40), rotation_deg=(35.0, 25.0, 30.0), scale=(0.55, 0.55, 0.55), emission_strength=1.4, easing="BEZIER"),
                TransformKeyframe(frame=f_act2_mid, location=(0.0, -1.25, 0.45), rotation_deg=(45.0, 35.0, 195.0), scale=(0.68, 0.68, 0.68), emission_strength=7.5, easing="CUBIC"),
                TransformKeyframe(frame=f_act2_end, location=(0.0, -1.15, 0.95), rotation_deg=(55.0, 45.0, 360.0), scale=(0.76, 0.76, 0.76), emission_strength=11.0, easing="BEZIER"),
                TransformKeyframe(frame=total_frames, location=(0.0, -1.15, 1.12), rotation_deg=(45.0, 35.0, 540.0), scale=(0.78, 0.78, 0.78), emission_strength=12.5, easing="BEZIER"),
            ],
        ),
        # Articulated Robot Root (approaches, leans in, then celebrates!)
        SceneObjectSpec(
            id="robot_root",
            name="Automaton Root",
            primitive="empty",
            location=(0.0, 1.55, -1.5),
            scale=(1.0, 1.0, robot_scale_h),
            keyframes=[
                TransformKeyframe(frame=1, location=(0.0, 1.65, -1.5), rotation_deg=(0.0, 0.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act1, location=(0.0, 0.72, -1.5), rotation_deg=(4.0, 0.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act2_mid, location=(0.0, 0.48, -1.48), rotation_deg=(8.0, 0.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act2_end, location=(0.0, 0.58, -1.5), rotation_deg=(-4.0, 0.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act3_peak, location=(0.0, 0.58, -1.16), rotation_deg=(-6.0, 0.0, 0.0), easing="BACK"),
                TransformKeyframe(frame=total_frames, location=(0.0, 0.58, -1.5), rotation_deg=(0.0, 0.0, 0.0), easing="BEZIER"),
            ],
        ),
        # Robot legs & chassis
        SceneObjectSpec(
            id="robot_leg_l",
            name="Automaton Left Leg",
            primitive="capsule",
            parent_id="robot_root",
            material_id="mat_joint_metal",
            location=(-0.34, 0.0, 0.42),
            params=PrimitiveParams(radius=0.14, depth=0.68, segments=18),
        ),
        SceneObjectSpec(
            id="robot_leg_r",
            name="Automaton Right Leg",
            primitive="capsule",
            parent_id="robot_root",
            material_id="mat_joint_metal",
            location=(0.34, 0.0, 0.42),
            params=PrimitiveParams(radius=0.14, depth=0.68, segments=18),
        ),
        SceneObjectSpec(
            id="robot_torso",
            name="Automaton Ceramic Torso",
            primitive="cube",
            parent_id="robot_root",
            material_id="mat_ceramic_body",
            location=(0.0, 0.0, 1.32),
            scale=(1.05, 0.76, 1.15),
            params=PrimitiveParams(size=1.0, bevel_width=0.12),
        ),
        SceneObjectSpec(
            id="robot_chest_core",
            name="Automaton Heart Core",
            primitive="torus",
            parent_id="robot_torso",
            material_id="mat_optic_eye",
            location=(0.0, -0.49, 0.08),
            rotation_deg=(90.0, 0.0, 0.0),
            scale=(0.8, 0.8, 0.8),
            params=PrimitiveParams(major_radius=0.22, minor_radius=0.04, segments=28),
        ),
        # Articulated head with curious tilt -> wonder -> proud nod
        SceneObjectSpec(
            id="robot_head",
            name="Automaton Articulated Head",
            primitive="cube",
            parent_id="robot_root",
            material_id="mat_ceramic_body",
            location=(0.0, 0.0, 2.38),
            scale=(0.94, 0.82, 0.76),
            params=PrimitiveParams(size=1.0, bevel_width=0.14),
            keyframes=[
                TransformKeyframe(frame=1, rotation_deg=(6.0, 0.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act1, rotation_deg=(12.0, 18.0, -6.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act2_mid, rotation_deg=(-8.0, -10.0, 4.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act2_end, rotation_deg=(-16.0, 0.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act3_peak, rotation_deg=(-18.0, 12.0, 0.0), easing="BACK"),
                TransformKeyframe(frame=total_frames, rotation_deg=(-10.0, 0.0, 0.0), easing="BEZIER"),
            ],
        ),
        SceneObjectSpec(
            id="robot_visor",
            name="Glossy Dark Visor",
            primitive="cube",
            parent_id="robot_head",
            material_id="mat_visor_glass",
            location=(0.0, -0.42, 0.02),
            scale=(0.82, 0.16, 0.56),
            params=PrimitiveParams(size=1.0, bevel_width=0.05),
        ),
        SceneObjectSpec(
            id="robot_eye_l",
            name="Expressive Optic Eye Left",
            primitive="uv_sphere",
            parent_id="robot_head",
            material_id="mat_optic_eye",
            location=(-0.22, -0.50, 0.04),
            scale=(0.14, 0.06, 0.17),
            params=PrimitiveParams(radius=1.0, segments=20),
        ),
        SceneObjectSpec(
            id="robot_eye_r",
            name="Expressive Optic Eye Right",
            primitive="uv_sphere",
            parent_id="robot_head",
            material_id="mat_optic_eye",
            location=(0.22, -0.50, 0.04),
            scale=(0.14, 0.06, 0.17),
            params=PrimitiveParams(radius=1.0, segments=20),
        ),
        SceneObjectSpec(
            id="robot_antenna",
            name="Signal Antenna",
            primitive="cylinder",
            parent_id="robot_head",
            material_id="mat_joint_metal",
            location=(0.0, 0.0, 0.64),
            params=PrimitiveParams(radius=0.035, depth=0.45, segments=12),
        ),
        SceneObjectSpec(
            id="robot_antenna_tip",
            name="Signal Antenna Tip",
            primitive="uv_sphere",
            parent_id="robot_head",
            material_id="mat_optic_eye",
            location=(0.0, 0.0, 0.90),
            params=PrimitiveParams(radius=0.085, segments=16),
        ),
        # Articulated left and right arms reaching out then raising in celebration!
        SceneObjectSpec(
            id="robot_arm_l_pivot",
            name="Left Shoulder Pivot",
            primitive="empty",
            parent_id="robot_root",
            location=(-0.72, 0.0, 1.72),
            keyframes=[
                TransformKeyframe(frame=1, rotation_deg=(0.0, 0.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act1, rotation_deg=(38.0, 8.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act2_mid, rotation_deg=(82.0, 14.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act3_peak, rotation_deg=(152.0, -18.0, 0.0), easing="BACK"),
                TransformKeyframe(frame=total_frames, rotation_deg=(138.0, -14.0, 0.0), easing="BEZIER"),
            ],
        ),
        SceneObjectSpec(
            id="robot_arm_l_mesh",
            name="Left Articulated Arm",
            primitive="capsule",
            parent_id="robot_arm_l_pivot",
            material_id="mat_joint_metal",
            location=(0.0, 0.0, -0.45),
            params=PrimitiveParams(radius=0.12, depth=0.72, segments=16),
        ),
        SceneObjectSpec(
            id="robot_arm_r_pivot",
            name="Right Shoulder Pivot",
            primitive="empty",
            parent_id="robot_root",
            location=(0.72, 0.0, 1.72),
            keyframes=[
                TransformKeyframe(frame=1, rotation_deg=(0.0, 0.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act1, rotation_deg=(46.0, -8.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act2_mid, rotation_deg=(88.0, -14.0, 0.0), easing="BEZIER"),
                TransformKeyframe(frame=f_act3_peak, rotation_deg=(152.0, 18.0, 0.0), easing="BACK"),
                TransformKeyframe(frame=total_frames, rotation_deg=(138.0, 14.0, 0.0), easing="BEZIER"),
            ],
        ),
        SceneObjectSpec(
            id="robot_arm_r_mesh",
            name="Right Articulated Arm",
            primitive="capsule",
            parent_id="robot_arm_r_pivot",
            material_id="mat_joint_metal",
            location=(0.0, 0.0, -0.45),
            params=PrimitiveParams(radius=0.12, depth=0.72, segments=16),
        ),
    ]

    # Orbiting energy shards awakening around the crystal
    for s in range(shard_count):
        phase = round(s * (360.0 / shard_count), 1)
        objects.append(
            SceneObjectSpec(
                id=f"crystal_shard_{s + 1}",
                name=f"Levitating Shard {s + 1}",
                primitive="prism",
                parent_id="crystal_cube",
                material_id="mat_optic_eye" if s % 2 == 0 else "mat_crystal",
                location=(0.0, 0.0, round(rng.uniform(-0.25, 0.25), 2)),
                scale=(0.16, 0.16, 0.34),
                procedural_motion=ProceduralMotionSpec(
                    mode="orbit_local",
                    axis="Z",
                    cycles=3.0,
                    orbit_radius=round(rng.uniform(0.95, 1.35), 2),
                    phase_deg=phase,
                ),
            )
        )

    cam_locs = [
        KeyframeVec3(frame=1, value=(2.4, -4.6, 1.35), easing="BEZIER"),
        KeyframeVec3(frame=f_act1, value=(3.6, -3.2, 1.05), easing="BEZIER"),
        KeyframeVec3(frame=f_act2_mid, value=(-3.8, -4.4, 1.25), easing="BEZIER"),
        KeyframeVec3(frame=total_frames, value=(1.8, -6.2, 1.85), easing="BEZIER"),
    ]
    cam_targets = [
        KeyframeVec3(frame=1, value=(0.0, 0.6, 0.65), easing="BEZIER"),
        KeyframeVec3(frame=f_act1, value=(0.0, -0.4, 0.25), easing="BEZIER"),
        KeyframeVec3(frame=f_act2_mid, value=(0.0, -0.6, 0.55), easing="BEZIER"),
        KeyframeVec3(frame=total_frames, value=(0.0, -0.2, 0.72), easing="BEZIER"),
    ]

    lighting = LightingSpec(
        world_color_hex=palette.background_hex,
        world_strength=0.3,
        cyclorama=True,
        cyclorama_color_hex=palette.horizon_hex,
        cyclorama_roughness=0.62,
        cyclorama_scale=18.0,
        lights=[
            LightSpec(
                id="story_key",
                light_type="AREA",
                color_hex="#FFF1DC",
                energy=1100.0,
                size=4.0,
                location=(4.8, -5.5, 5.2),
                target=(0.0, 0.0, 0.5),
            ),
            LightSpec(
                id="story_rim",
                light_type="SPOT",
                color_hex=palette.accent_hex,
                energy=1500.0,
                size=2.0,
                location=(-4.8, 5.2, 4.2),
                target=(0.0, 0.0, 0.6),
                spot_size_deg=54.0,
            ),
            LightSpec(
                id="crystal_uplight",
                light_type="POINT",
                color_hex=palette.rim_hex,
                energy=260.0,
                size=0.4,
                location=(0.0, -1.2, 0.4),
                target=(0.0, 0.0, 0.5),
            ),
        ],
    )

    camera = CameraSpec(
        focal_length_mm=50.0,
        use_dof=True,
        fstop=2.4,
        focus_target=(0.0, 0.0, 0.6),
        motion_mode="keyframes",
        location_keyframes=cam_locs,
        target_keyframes=cam_targets,
    )

    shots = _make_contiguous_shots(
        total_frames,
        [
            ("shot_01_curiosity", "Act 1 Automaton Curiosity", 0.28, 0.60, 54.0, "tick"),
            ("shot_02_ignite", "Act 2 Crystal Ignition", 0.55, 0.85, 50.0, "chime"),
            ("shot_03_levitate", "Act 2 Levitation and Shards", 0.74, 0.92, 46.0, "whoosh"),
            ("shot_04_celebrate", "Act 3 Radiant Celebration", 1.0, 0.95, 44.0, "lock"),
        ],
    )

    return SceneDSL(
        scene_id=scene_id,
        title=title,
        template_name="robot_story",
        seed=seed,
        fps=fps,  # type: ignore[arg-type]
        frame_start=1,
        frame_end=total_frames,
        render_profile=render_profile,
        resolution=resolution,
        renderer=renderer,
        samples=_samples_for_profile(render_profile, renderer),
        color_management=ColorManagementSpec(view_transform="AgX", look="AgX - Punchy", exposure=0.14),
        palette=palette,
        lighting=lighting,
        camera=camera,
        materials=materials,
        objects=objects,
        vfx=VFXLimitsSpec(bloom_glare=True, glare_threshold=1.1, vignette_strength=0.14),
        timeline_shots=shots,
        asset_ids=[
            "procedural:vf-blender-automaton-rig-v1",
            "procedural:vf-pbr-ceramic-crystal-v1",
        ],
        metadata={
            "brief_hash": brief_hash,
            "shard_count": shard_count,
            "acts": 3,
        },
    )


# ---------------------------------------------------------------------------
# Template 6: Precision Optical Lens / Micro-Turbine Exploded Assembly
# ---------------------------------------------------------------------------


def _build_exploded_assembly(
    *,
    scene_id: str,
    title: str,
    brief_hash: str,
    seed: int,
    rng: random.Random,
    palette: PaletteSpec,
    fps: int,
    total_frames: int,
    render_profile: RenderProfileName,
    resolution: ResolutionSpec,
    renderer: RendererName,
) -> SceneDSL:
    blade_count = rng.choice([8, 10, 12])
    bolt_count = rng.choice([6, 8])
    explode_span = round(rng.uniform(1.85, 2.45), 2)
    orbit_start = round(rng.uniform(-40.0, 20.0), 1)
    orbit_sweep = round(rng.uniform(140.0, 220.0), 1)

    f_exp_start = max(2, round(total_frames * 0.14))
    f_exp_end = min(total_frames - 4, round(total_frames * 0.94))

    materials = [
        MaterialSpec(
            id="mat_machined_alu",
            base_color_hex="#CBD5E1",
            secondary_color_hex="#64748B",
            metallic=0.95,
            roughness=0.22,
            coat_weight=0.25,
            procedural_pattern="brushed_metal",
            pattern_scale=12.0,
        ),
        MaterialSpec(
            id="mat_anodized_dark",
            base_color_hex=palette.secondary_hex,
            metallic=0.82,
            roughness=0.34,
            procedural_pattern="brushed_metal",
            pattern_scale=16.0,
        ),
        MaterialSpec(
            id="mat_brass_ring",
            base_color_hex=palette.primary_hex,
            metallic=0.94,
            roughness=0.18,
            coat_weight=0.35,
        ),
        MaterialSpec(
            id="mat_optical_glass",
            base_color_hex=palette.accent_hex,
            metallic=0.02,
            roughness=0.04,
            transmission_weight=0.82,
            ior=1.54,
            coat_weight=0.9,
        ),
        MaterialSpec(
            id="mat_sensor_core",
            base_color_hex=palette.accent_hex,
            metallic=0.3,
            roughness=0.1,
            emission_color_hex=palette.accent_hex,
            emission_strength=6.2,
        ),
    ]

    objects: list[SceneObjectSpec] = [
        # Root rotates cleanly so viewer appreciates precision symmetry
        SceneObjectSpec(
            id="assembly_root",
            name="Precision Optical Turbine Root",
            primitive="empty",
            location=(0.0, 0.0, 0.0),
            rotation_deg=(12.0, -8.0, 0.0),
            procedural_motion=ProceduralMotionSpec(mode="spin", axis="Z", cycles=1.0),
        ),
        # Illuminated internal sensor / core shaft (remains centered as anchor)
        SceneObjectSpec(
            id="sensor_core",
            name="Illuminated Optical Core",
            primitive="cylinder",
            parent_id="assembly_root",
            material_id="mat_sensor_core",
            location=(0.0, 0.0, 0.0),
            params=PrimitiveParams(radius=0.46, depth=0.72, segments=36),
        ),
        # Stacked concentric sleeves & optical lenses exploding smoothly along vertical Z axis (ideal for 9:16!)
        SceneObjectSpec(
            id="housing_bottom",
            name="Lower Machined Housing",
            primitive="ring",
            parent_id="assembly_root",
            material_id="mat_anodized_dark",
            location=(0.0, 0.0, -0.58),
            params=PrimitiveParams(radius=1.32, inner_radius=0.88, depth=0.55, segments=48),
            procedural_motion=ProceduralMotionSpec(
                mode="explode_radial",
                explode_vector=(0.0, 0.0, round(-explode_span * 1.05, 3)),
                start_frame=f_exp_start,
                end_frame=f_exp_end,
            ),
        ),
        SceneObjectSpec(
            id="lens_lower",
            name="Rear Optical Glass Element",
            primitive="cylinder",
            parent_id="assembly_root",
            material_id="mat_optical_glass",
            location=(0.0, 0.0, -0.32),
            params=PrimitiveParams(radius=0.92, depth=0.16, segments=40),
            procedural_motion=ProceduralMotionSpec(
                mode="explode_radial",
                explode_vector=(0.0, 0.0, round(-explode_span * 0.62, 3)),
                start_frame=f_exp_start,
                end_frame=f_exp_end,
            ),
        ),
        SceneObjectSpec(
            id="knurled_focus_ring",
            name="Brass Precision Focus Ring",
            primitive="ring",
            parent_id="assembly_root",
            material_id="mat_brass_ring",
            location=(0.0, 0.0, 0.0),
            params=PrimitiveParams(radius=1.42, inner_radius=1.12, depth=0.38, segments=48),
            procedural_motion=ProceduralMotionSpec(
                mode="explode_radial",
                explode_vector=(0.0, 0.0, round(explode_span * 0.25, 3)),
                start_frame=f_exp_start,
                end_frame=f_exp_end,
            ),
        ),
        SceneObjectSpec(
            id="lens_upper",
            name="Front Aspherical Lens",
            primitive="cylinder",
            parent_id="assembly_root",
            material_id="mat_optical_glass",
            location=(0.0, 0.0, 0.36),
            params=PrimitiveParams(radius=1.06, depth=0.18, segments=40),
            procedural_motion=ProceduralMotionSpec(
                mode="explode_radial",
                explode_vector=(0.0, 0.0, round(explode_span * 0.72, 3)),
                start_frame=f_exp_start,
                end_frame=f_exp_end,
            ),
        ),
        SceneObjectSpec(
            id="housing_top",
            name="Upper Lens Hood Sleeve",
            primitive="ring",
            parent_id="assembly_root",
            material_id="mat_machined_alu",
            location=(0.0, 0.0, 0.62),
            params=PrimitiveParams(radius=1.36, inner_radius=1.08, depth=0.52, segments=48),
            procedural_motion=ProceduralMotionSpec(
                mode="explode_radial",
                explode_vector=(0.0, 0.0, round(explode_span * 1.18, 3)),
                start_frame=f_exp_start,
                end_frame=f_exp_end,
            ),
        ),
        SceneObjectSpec(
            id="retainer_ring",
            name="Front Retaining Bezel",
            primitive="torus",
            parent_id="assembly_root",
            material_id="mat_brass_ring",
            location=(0.0, 0.0, 0.88),
            params=PrimitiveParams(major_radius=1.18, minor_radius=0.065, segments=48),
            procedural_motion=ProceduralMotionSpec(
                mode="explode_radial",
                explode_vector=(0.0, 0.0, round(explode_span * 1.52, 3)),
                start_frame=f_exp_start,
                end_frame=f_exp_end,
            ),
        ),
    ]

    # Radial aperture / turbine blades exploding outward radially
    for b in range(blade_count):
        ang = (2.0 * math.pi * b) / blade_count
        bx = round(math.cos(ang) * 0.84, 3)
        by = round(math.sin(ang) * 0.84, 3)
        ex = round(math.cos(ang) * 1.35, 3)
        ey = round(math.sin(ang) * 1.35, 3)
        objects.append(
            SceneObjectSpec(
                id=f"turbine_blade_{b + 1:02d}",
                name=f"Aperture Blade {b + 1}",
                primitive="cube",
                parent_id="assembly_root",
                material_id="mat_machined_alu" if b % 2 == 0 else "mat_anodized_dark",
                location=(bx, by, 0.06),
                rotation_deg=(24.0, 0.0, round(math.degrees(ang) + 28.0, 1)),
                scale=(0.56, 0.22, 0.06),
                params=PrimitiveParams(size=1.0, bevel_width=0.015),
                procedural_motion=ProceduralMotionSpec(
                    mode="explode_radial",
                    explode_vector=(ex, ey, 0.32),
                    start_frame=f_exp_start,
                    end_frame=f_exp_end,
                ),
            )
        )

    # Precision socket bolts exploding upward & slightly outward
    for k in range(bolt_count):
        ang = (2.0 * math.pi * k) / bolt_count
        kx = round(math.cos(ang) * 1.24, 3)
        ky = round(math.sin(ang) * 1.24, 3)
        objects.append(
            SceneObjectSpec(
                id=f"socket_bolt_{k + 1:02d}",
                name=f"Socket Cap Bolt {k + 1}",
                primitive="cylinder",
                parent_id="assembly_root",
                material_id="mat_brass_ring",
                location=(kx, ky, 0.72),
                params=PrimitiveParams(radius=0.06, depth=0.28, segments=6),
                smooth_shading=False,
                procedural_motion=ProceduralMotionSpec(
                    mode="explode_radial",
                    explode_vector=(round(math.cos(ang) * 0.55, 3), round(math.sin(ang) * 0.55, 3), round(explode_span * 1.35, 3)),
                    start_frame=f_exp_start,
                    end_frame=f_exp_end,
                ),
            )
        )

    lighting = LightingSpec(
        world_color_hex=palette.background_hex,
        world_strength=0.32,
        cyclorama=True,
        cyclorama_color_hex=palette.horizon_hex,
        cyclorama_roughness=0.54,
        cyclorama_scale=20.0,
        lights=[
            LightSpec(
                id="studio_softbox_l",
                light_type="AREA",
                color_hex="#F8FAFC",
                energy=1350.0,
                size=4.5,
                location=(-5.5, -5.0, 5.5),
                target=(0.0, 0.0, 0.4),
            ),
            LightSpec(
                id="studio_rim_r",
                light_type="AREA",
                color_hex=palette.accent_hex,
                energy=950.0,
                size=3.5,
                location=(5.8, 3.8, 2.5),
                target=(0.0, 0.0, 0.2),
            ),
            LightSpec(
                id="warm_kick",
                light_type="SPOT",
                color_hex=palette.rim_hex,
                energy=1100.0,
                size=1.6,
                location=(3.5, -6.0, -2.5),
                target=(0.0, 0.0, 0.2),
                spot_size_deg=55.0,
            ),
        ],
    )

    camera = CameraSpec(
        focal_length_mm=round(rng.uniform(48.0, 58.0), 1),
        use_dof=True,
        fstop=3.2,
        focus_target=(0.0, 0.0, 0.35),
        motion_mode="orbit",
        orbit_radius=round(rng.uniform(8.8, 10.4), 2),
        orbit_start_deg=orbit_start,
        orbit_end_deg=orbit_start + orbit_sweep,
        elevation_start=round(rng.uniform(1.6, 2.4), 2),
        elevation_end=round(rng.uniform(2.6, 3.6), 2),
        elevation_wave_amp=0.35,
    )

    shots = _make_contiguous_shots(
        total_frames,
        [
            ("shot_01_assembled", "Assembled Precision Unit", 0.16, 0.65, 54.0, "tick"),
            ("shot_02_explode", "Staggered Radial Explosion", 0.56, 0.90, 48.0, "whoosh"),
            ("shot_03_inspect", "Mid-Air Core Inspection", 0.84, 0.80, 50.0, "chime"),
            ("shot_04_relock", "Crisp Magnetic Re-Assembly", 1.0, 0.96, 52.0, "lock"),
        ],
    )

    return SceneDSL(
        scene_id=scene_id,
        title=title,
        template_name="exploded_assembly",
        seed=seed,
        fps=fps,  # type: ignore[arg-type]
        frame_start=1,
        frame_end=total_frames,
        render_profile=render_profile,
        resolution=resolution,
        renderer=renderer,
        samples=_samples_for_profile(render_profile, renderer),
        color_management=ColorManagementSpec(view_transform="AgX", look="AgX - Punchy", exposure=0.14),
        palette=palette,
        lighting=lighting,
        camera=camera,
        materials=materials,
        objects=objects,
        vfx=VFXLimitsSpec(bloom_glare=True, glare_threshold=1.2, vignette_strength=0.12),
        timeline_shots=shots,
        asset_ids=[
            "procedural:vf-blender-optical-turbine-v1",
            "procedural:vf-pbr-machined-optics-v1",
        ],
        metadata={
            "brief_hash": brief_hash,
            "blade_count": blade_count,
            "bolt_count": bolt_count,
            "explode_span": explode_span,
        },
    )


_BUILDERS = {
    "mechanical_loop": _build_mechanical_loop,
    "marble_physics": _build_marble_physics,
    "planet_scale": _build_planet_scale,
    "miniature_diorama": _build_miniature_diorama,
    "robot_story": _build_robot_story,
    "exploded_assembly": _build_exploded_assembly,
}


def generate_scene_dsl(
    template_name: TemplateName | str,
    *,
    brief: str,
    seed: int = 42,
    palette: dict[str, str] | PaletteSpec | None = None,
    duration_sec: int = 20,
    render_profile: RenderProfileName = "balanced",
    title: str | None = None,
    fps: int = 30,
    resolution: tuple[int, int] | None = None,
    renderer: RendererName = "BLENDER_EEVEE_NEXT",
) -> SceneDSL:
    """Generate a strictly validated, visually distinct 9:16 SceneDSL for the chosen template."""
    if template_name not in _BUILDERS:
        raise ValueError(f"Unknown template_name {template_name!r}; expected one of {TEMPLATE_NAMES}")
    if fps not in (24, 30, 60):
        raise ValueError(f"Unsupported fps {fps}; expected 24, 30, or 60")
    clamped_duration = max(3, min(60, int(duration_sec)))
    total_frames = min(2400, max(60, clamped_duration * fps))

    rng, brief_hash = _make_rng(template_name, brief, seed)
    scene_id = _deterministic_uuid(template_name, brief, seed, clamped_duration)
    resolved_palette = _resolve_palette(brief, rng, palette)
    resolved_res = _resolve_resolution(render_profile, resolution)
    clean_title = _safe_title(title, TEMPLATE_CATALOG[template_name]["title"])  # type: ignore[index]

    builder = _BUILDERS[template_name]
    return builder(
        scene_id=scene_id,
        title=clean_title,
        brief_hash=brief_hash,
        seed=seed,
        rng=rng,
        palette=resolved_palette,
        fps=fps,
        total_frames=total_frames,
        render_profile=render_profile,
        resolution=resolved_res,
        renderer=renderer,
    )
