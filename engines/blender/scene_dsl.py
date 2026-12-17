"""Strictly validated Pydantic v2 SceneDSL for procedural 9:16 3D rendering in Blender 4.5 LTS.

Zero-Trust contract:
- No arbitrary Python code, Blender expressions, shell tokens, or file URLs are permitted anywhere in the DSL.
- Resource budgets (frame count <= 2400, object count <= 150, bounded subdivision/teeth/particles) protect
  local Windows 11 + RTX 3060 Ti (8 GB VRAM) hardware from runaway renders.
- Timeline shots are strictly validated for gap-free, overlap-free coverage of [frame_start, frame_end].
- Every scene tracks explicit ``asset_ids`` for downstream license/rights auditing.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_FRAME_COUNT = 2400
MAX_OBJECTS = 150
MAX_MATERIALS = 48
MAX_LIGHTS = 8
MAX_SHOTS = 24

RESOLUTION_PROFILES: dict[str, tuple[int, int]] = {
    "preview": (360, 640),
    "balanced": (720, 1280),
    "premium": (1080, 1920),
}

ALLOWED_PROFILE_RESOLUTIONS: dict[str, set[tuple[int, int]]] = {
    "preview": {(360, 640)},
    "balanced": {(720, 1280), (1080, 1920)},
    "premium": {(1080, 1920)},
}

TemplateName = Literal[
    "mechanical_loop",
    "marble_physics",
    "planet_scale",
    "miniature_diorama",
    "robot_story",
    "exploded_assembly",
]

RendererName = Literal["BLENDER_EEVEE_NEXT", "CYCLES"]
RenderProfileName = Literal["preview", "balanced", "premium"]
EasingName = Literal["LINEAR", "BEZIER", "SINE", "QUAD", "CUBIC", "BACK"]
PrimitiveName = Literal[
    "cube",
    "cylinder",
    "cone",
    "uv_sphere",
    "ico_sphere",
    "torus",
    "plane",
    "gear",
    "ring",
    "capsule",
    "arch",
    "prism",
    "empty",
]

Vec3 = tuple[float, float, float]

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-:]{0,95}$")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9çğışöüÇĞİŞÖÜ][A-Za-z0-9çğışöüÇĞİŞÖÜ _.\-:/()]{0,119}$")

_FORBIDDEN_SUBSTRINGS = (
    "__",
    "import ",
    "eval(",
    "exec(",
    "compile(",
    "open(",
    "bpy.",
    "os.",
    "sys.",
    "subprocess",
    "lambda ",
    "$(",
    "${",
    "`",
    ";",
    "|",
    "file://",
    "http://",
    "https://",
    "..",
    "\\",
    "\x00",
)


def _assert_safe_string(value: str, *, field_name: str, strict_id: bool = False) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be empty")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in stripped):
        raise ValueError(f"{field_name} contains disallowed control characters")
    lowered = stripped.lower()
    for bad in _FORBIDDEN_SUBSTRINGS:
        if bad in lowered:
            raise ValueError(f"{field_name} contains disallowed token: {bad!r}")
    pattern = _SAFE_ID_RE if strict_id else _SAFE_NAME_RE
    if not pattern.fullmatch(stripped):
        raise ValueError(f"{field_name} contains disallowed characters: {stripped!r}")
    return stripped


def _assert_hex_color(value: str, *, field_name: str = "color") -> str:
    if not isinstance(value, str) or not _HEX_COLOR_RE.fullmatch(value.strip()):
        raise ValueError(f"{field_name} must be a 6-digit hex string like #1A2B3C")
    return value.strip().upper()


def _assert_finite_vec3(v: Vec3, *, limit: float = 500.0, field_name: str = "vec3") -> Vec3:
    if len(v) != 3:
        raise ValueError(f"{field_name} must have exactly 3 numeric elements")
    out: list[float] = []
    for item in v:
        val = float(item)
        if math.isnan(val) or math.isinf(val) or abs(val) > limit:
            raise ValueError(f"{field_name} component out of safe bounds [-{limit}, {limit}]: {val}")
        out.append(round(val, 5))
    return (out[0], out[1], out[2])


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class ResolutionSpec(_StrictModel):
    width: int = Field(default=1080, ge=360, le=1080)
    height: int = Field(default=1920, ge=640, le=1920)

    @model_validator(mode="after")
    def _validate_portrait_9_16(self) -> ResolutionSpec:
        ratio = self.width / self.height
        if abs(ratio - (9.0 / 16.0)) > 0.01:
            raise ValueError(
                f"Resolution {self.width}x{self.height} violates strict 9:16 portrait aspect ratio"
            )
        if self.width % 2 != 0 or self.height % 2 != 0:
            raise ValueError("Resolution width and height must be even integers for H.264 yuv420p")
        return self


class ColorManagementSpec(_StrictModel):
    view_transform: Literal["AgX", "Filmic", "Standard"] = "AgX"
    look: Literal[
        "None",
        "AgX - Punchy",
        "AgX - High Contrast",
        "AgX - Medium High Contrast",
        "AgX - Base Contrast",
    ] = "AgX - Punchy"
    exposure: float = Field(default=0.1, ge=-3.0, le=3.0)
    gamma: float = Field(default=1.0, ge=0.5, le=2.2)


class PaletteSpec(_StrictModel):
    background_hex: str = "#0B0E14"
    horizon_hex: str = "#162032"
    primary_hex: str = "#D4A359"
    secondary_hex: str = "#384B66"
    accent_hex: str = "#38BDF8"
    rim_hex: str = "#F59E0B"

    @field_validator(
        "background_hex",
        "horizon_hex",
        "primary_hex",
        "secondary_hex",
        "accent_hex",
        "rim_hex",
    )
    @classmethod
    def _check_hex(cls, v: str, info: Any) -> str:
        return _assert_hex_color(v, field_name=str(info.field_name))


class LightSpec(_StrictModel):
    id: str
    light_type: Literal["AREA", "SPOT", "POINT", "SUN"] = "AREA"
    color_hex: str = "#FFFFFF"
    energy: float = Field(default=450.0, ge=0.0, le=25000.0)
    size: float = Field(default=2.5, ge=0.05, le=20.0)
    location: Vec3 = (4.0, -5.0, 6.0)
    target: Vec3 = (0.0, 0.0, 0.0)
    cast_shadow: bool = True
    spot_size_deg: float = Field(default=45.0, ge=5.0, le=150.0)
    spot_blend: float = Field(default=0.35, ge=0.0, le=1.0)

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        return _assert_safe_string(v, field_name="light.id", strict_id=True)

    @field_validator("color_hex")
    @classmethod
    def _check_color(cls, v: str) -> str:
        return _assert_hex_color(v, field_name="light.color_hex")

    @field_validator("location", "target")
    @classmethod
    def _check_vec(cls, v: Vec3, info: Any) -> Vec3:
        return _assert_finite_vec3(v, limit=200.0, field_name=f"light.{info.field_name}")


class LightingSpec(_StrictModel):
    world_color_hex: str = "#090D14"
    world_strength: float = Field(default=0.35, ge=0.0, le=3.0)
    starfield_backdrop: bool = False
    cyclorama: bool = True
    cyclorama_color_hex: str = "#111722"
    cyclorama_roughness: float = Field(default=0.65, ge=0.05, le=1.0)
    cyclorama_scale: float = Field(default=14.0, ge=5.0, le=60.0)
    lights: list[LightSpec] = Field(min_length=1, max_length=MAX_LIGHTS)

    @field_validator("world_color_hex", "cyclorama_color_hex")
    @classmethod
    def _check_color(cls, v: str, info: Any) -> str:
        return _assert_hex_color(v, field_name=f"lighting.{info.field_name}")

    @model_validator(mode="after")
    def _check_unique_light_ids(self) -> LightingSpec:
        ids = [lt.id for lt in self.lights]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate light IDs are not permitted")
        return self


class KeyframeVec3(_StrictModel):
    frame: int = Field(ge=1, le=MAX_FRAME_COUNT)
    value: Vec3
    easing: EasingName = "BEZIER"

    @field_validator("value")
    @classmethod
    def _check_value(cls, v: Vec3) -> Vec3:
        return _assert_finite_vec3(v, limit=250.0, field_name="keyframe.value")


class KeyframeFloat(_StrictModel):
    frame: int = Field(ge=1, le=MAX_FRAME_COUNT)
    value: float = Field(ge=12.0, le=200.0)
    easing: EasingName = "BEZIER"


class CameraSpec(_StrictModel):
    focal_length_mm: float = Field(default=50.0, ge=18.0, le=135.0)
    sensor_width_mm: float = Field(default=36.0, ge=16.0, le=50.0)
    use_dof: bool = True
    fstop: float = Field(default=2.8, ge=1.2, le=22.0)
    focus_target: Vec3 = (0.0, 0.0, 0.0)
    motion_mode: Literal["orbit", "dolly", "tracking", "static_subtle", "keyframes"] = "orbit"
    orbit_radius: float = Field(default=7.5, ge=1.5, le=45.0)
    orbit_start_deg: float = Field(default=0.0, ge=-720.0, le=720.0)
    orbit_end_deg: float = Field(default=360.0, ge=-720.0, le=720.0)
    elevation_start: float = Field(default=2.2, ge=-20.0, le=30.0)
    elevation_end: float = Field(default=2.8, ge=-20.0, le=30.0)
    elevation_wave_amp: float = Field(default=0.35, ge=0.0, le=4.0)
    dolly_start: Vec3 | None = None
    dolly_end: Vec3 | None = None
    location_keyframes: list[KeyframeVec3] = Field(default_factory=list, max_length=64)
    target_keyframes: list[KeyframeVec3] = Field(default_factory=list, max_length=64)
    lens_keyframes: list[KeyframeFloat] = Field(default_factory=list, max_length=32)

    @field_validator("focus_target")
    @classmethod
    def _check_focus(cls, v: Vec3) -> Vec3:
        return _assert_finite_vec3(v, limit=200.0, field_name="camera.focus_target")

    @field_validator("dolly_start", "dolly_end")
    @classmethod
    def _check_dolly(cls, v: Vec3 | None, info: Any) -> Vec3 | None:
        if v is None:
            return None
        return _assert_finite_vec3(v, limit=200.0, field_name=f"camera.{info.field_name}")


class MaterialSpec(_StrictModel):
    id: str
    base_color_hex: str = "#CBD5E1"
    secondary_color_hex: str | None = None
    metallic: float = Field(default=0.0, ge=0.0, le=1.0)
    roughness: float = Field(default=0.35, ge=0.02, le=1.0)
    emission_color_hex: str | None = None
    emission_strength: float = Field(default=0.0, ge=0.0, le=50.0)
    coat_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    transmission_weight: float = Field(default=0.0, ge=0.0, le=1.0)
    ior: float = Field(default=1.45, ge=1.0, le=2.5)
    alpha: float = Field(default=1.0, ge=0.0, le=1.0)
    procedural_pattern: Literal[
        "none",
        "brushed_metal",
        "planet_bands",
        "rocky_noise",
        "grid_subtle",
        "wood_rings",
    ] = "none"
    pattern_scale: float = Field(default=4.0, ge=0.1, le=50.0)

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        return _assert_safe_string(v, field_name="material.id", strict_id=True)

    @field_validator("base_color_hex")
    @classmethod
    def _check_base_hex(cls, v: str) -> str:
        return _assert_hex_color(v, field_name="material.base_color_hex")

    @field_validator("secondary_color_hex", "emission_color_hex")
    @classmethod
    def _check_opt_hex(cls, v: str | None, info: Any) -> str | None:
        if v is None:
            return None
        return _assert_hex_color(v, field_name=f"material.{info.field_name}")


class PrimitiveParams(_StrictModel):
    size: float = Field(default=1.0, ge=0.02, le=40.0)
    radius: float = Field(default=0.5, ge=0.01, le=25.0)
    radius_top: float = Field(default=0.0, ge=0.0, le=25.0)
    depth: float = Field(default=1.0, ge=0.01, le=40.0)
    major_radius: float = Field(default=1.0, ge=0.05, le=25.0)
    minor_radius: float = Field(default=0.12, ge=0.005, le=8.0)
    inner_radius: float = Field(default=0.6, ge=0.01, le=24.0)
    teeth: int = Field(default=16, ge=6, le=48)
    tooth_depth: float = Field(default=0.14, ge=0.02, le=1.2)
    bevel_width: float = Field(default=0.03, ge=0.0, le=0.5)
    segments: int = Field(default=32, ge=6, le=64)
    subdivisions: int = Field(default=2, ge=0, le=3)


class TransformKeyframe(_StrictModel):
    frame: int = Field(ge=1, le=MAX_FRAME_COUNT)
    location: Vec3 | None = None
    rotation_deg: Vec3 | None = None
    scale: Vec3 | None = None
    emission_strength: float | None = Field(default=None, ge=0.0, le=50.0)
    easing: EasingName = "BEZIER"

    @field_validator("location")
    @classmethod
    def _check_loc(cls, v: Vec3 | None) -> Vec3 | None:
        return None if v is None else _assert_finite_vec3(v, limit=200.0, field_name="keyframe.location")

    @field_validator("rotation_deg")
    @classmethod
    def _check_rot(cls, v: Vec3 | None) -> Vec3 | None:
        return None if v is None else _assert_finite_vec3(v, limit=36000.0, field_name="keyframe.rotation_deg")

    @field_validator("scale")
    @classmethod
    def _check_scale(cls, v: Vec3 | None) -> Vec3 | None:
        if v is None:
            return None
        checked = _assert_finite_vec3(v, limit=50.0, field_name="keyframe.scale")
        if any(c <= 0.0001 for c in checked):
            raise ValueError("keyframe.scale components must be strictly positive")
        return checked


class ProceduralMotionSpec(_StrictModel):
    """Safe declarative motion primitives — strictly no arbitrary expressions."""

    mode: Literal[
        "spin",
        "pendulum",
        "bob",
        "orbit_local",
        "spiral_roll",
        "pulse_scale",
        "explode_radial",
    ]
    axis: Literal["X", "Y", "Z"] = "Z"
    cycles: float = Field(default=1.0, ge=-16.0, le=16.0)
    amplitude: float = Field(default=1.0, ge=-180.0, le=180.0)
    phase_deg: float = Field(default=0.0, ge=-360.0, le=360.0)
    orbit_radius: float = Field(default=0.0, ge=0.0, le=30.0)
    height_delta: float = Field(default=0.0, ge=-25.0, le=25.0)
    explode_vector: Vec3 = (0.0, 0.0, 0.0)
    start_frame: int | None = Field(default=None, ge=1, le=MAX_FRAME_COUNT)
    end_frame: int | None = Field(default=None, ge=1, le=MAX_FRAME_COUNT)

    @field_validator("explode_vector")
    @classmethod
    def _check_explode(cls, v: Vec3) -> Vec3:
        return _assert_finite_vec3(v, limit=25.0, field_name="procedural_motion.explode_vector")


class SceneObjectSpec(_StrictModel):
    id: str
    name: str
    primitive: PrimitiveName
    location: Vec3 = (0.0, 0.0, 0.0)
    rotation_deg: Vec3 = (0.0, 0.0, 0.0)
    scale: Vec3 = (1.0, 1.0, 1.0)
    parent_id: str | None = None
    material_id: str | None = None
    params: PrimitiveParams = Field(default_factory=PrimitiveParams)
    smooth_shading: bool = True
    keyframes: list[TransformKeyframe] = Field(default_factory=list, max_length=64)
    procedural_motion: ProceduralMotionSpec | None = None

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        return _assert_safe_string(v, field_name="object.id", strict_id=True)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return _assert_safe_string(v, field_name="object.name", strict_id=False)

    @field_validator("parent_id", "material_id")
    @classmethod
    def _check_opt_ids(cls, v: str | None, info: Any) -> str | None:
        if v is None:
            return None
        return _assert_safe_string(v, field_name=f"object.{info.field_name}", strict_id=True)

    @field_validator("location")
    @classmethod
    def _check_loc(cls, v: Vec3) -> Vec3:
        return _assert_finite_vec3(v, limit=200.0, field_name="object.location")

    @field_validator("rotation_deg")
    @classmethod
    def _check_rot(cls, v: Vec3) -> Vec3:
        return _assert_finite_vec3(v, limit=3600.0, field_name="object.rotation_deg")

    @field_validator("scale")
    @classmethod
    def _check_scale(cls, v: Vec3) -> Vec3:
        checked = _assert_finite_vec3(v, limit=50.0, field_name="object.scale")
        if any(c <= 0.0001 for c in checked):
            raise ValueError("object.scale components must be strictly positive")
        return checked


class VFXLimitsSpec(_StrictModel):
    bloom_glare: bool = True
    glare_threshold: float = Field(default=1.1, ge=0.2, le=10.0)
    glare_mix: float = Field(default=-0.45, ge=-1.0, le=0.5)
    vignette_strength: float = Field(default=0.14, ge=0.0, le=0.45)
    volumetric_mist: bool = False
    mist_density: float = Field(default=0.012, ge=0.0, le=0.05)
    max_particles: int = Field(default=0, ge=0, le=120)
    motion_blur: bool = False
    motion_blur_shutter: float = Field(default=0.35, ge=0.05, le=0.75)


class TimelineShotSpec(_StrictModel):
    shot_id: str
    label: str
    start_frame: int = Field(ge=1, le=MAX_FRAME_COUNT)
    end_frame: int = Field(ge=1, le=MAX_FRAME_COUNT)
    camera_focal_length_mm: float | None = Field(default=None, ge=18.0, le=135.0)
    energy_level: float = Field(default=0.5, ge=0.0, le=1.0)
    beat_cue: Literal["none", "impact", "tick", "chime", "whoosh", "lock"] = "none"

    @field_validator("shot_id")
    @classmethod
    def _check_shot_id(cls, v: str) -> str:
        return _assert_safe_string(v, field_name="shot.shot_id", strict_id=True)

    @field_validator("label")
    @classmethod
    def _check_label(cls, v: str) -> str:
        return _assert_safe_string(v, field_name="shot.label", strict_id=False)

    @model_validator(mode="after")
    def _check_range(self) -> TimelineShotSpec:
        if self.end_frame < self.start_frame:
            raise ValueError(f"Shot {self.shot_id}: end_frame < start_frame")
        return self


class SceneDSL(_StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scene_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    title: str = Field(default="Untitled 3D Scene")
    template_name: TemplateName
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    fps: Literal[24, 30, 60] = 30
    frame_start: int = Field(default=1, ge=1, le=MAX_FRAME_COUNT)
    frame_end: int = Field(default=450, ge=2, le=MAX_FRAME_COUNT)
    render_profile: RenderProfileName = "balanced"
    resolution: ResolutionSpec = Field(default_factory=lambda: ResolutionSpec(width=720, height=1280))
    renderer: RendererName = "BLENDER_EEVEE_NEXT"
    samples: int = Field(default=24, ge=4, le=128)
    color_management: ColorManagementSpec = Field(default_factory=ColorManagementSpec)
    palette: PaletteSpec = Field(default_factory=PaletteSpec)
    lighting: LightingSpec
    camera: CameraSpec = Field(default_factory=CameraSpec)
    materials: list[MaterialSpec] = Field(min_length=1, max_length=MAX_MATERIALS)
    objects: list[SceneObjectSpec] = Field(min_length=1, max_length=MAX_OBJECTS)
    vfx: VFXLimitsSpec = Field(default_factory=VFXLimitsSpec)
    timeline_shots: list[TimelineShotSpec] = Field(min_length=1, max_length=MAX_SHOTS)
    asset_ids: list[str] = Field(min_length=1, max_length=64)
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("scene_id")
    @classmethod
    def _check_uuid(cls, v: str) -> str:
        try:
            parsed = uuid.UUID(str(v))
        except (ValueError, AttributeError) as exc:
            raise ValueError(f"scene_id must be a valid UUID: {v!r}") from exc
        return str(parsed)

    @field_validator("title")
    @classmethod
    def _check_title(cls, v: str) -> str:
        return _assert_safe_string(v, field_name="title", strict_id=False)

    @field_validator("asset_ids")
    @classmethod
    def _check_assets(cls, v: list[str]) -> list[str]:
        cleaned = [_assert_safe_string(item, field_name="asset_ids", strict_id=True) for item in v]
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("Duplicate entries in asset_ids are not permitted")
        return cleaned

    @field_validator("metadata")
    @classmethod
    def _check_metadata(cls, v: dict[str, str | int | float | bool]) -> dict[str, str | int | float | bool]:
        if len(v) > 24:
            raise ValueError("metadata may contain at most 24 entries")
        sanitized: dict[str, str | int | float | bool] = {}
        for k, val in v.items():
            safe_k = _assert_safe_string(k, field_name="metadata.key", strict_id=True)
            if isinstance(val, str):
                sanitized[safe_k] = _assert_safe_string(val, field_name=f"metadata.{safe_k}", strict_id=False)
            elif isinstance(val, (bool, int, float)):
                sanitized[safe_k] = val
            else:
                raise TypeError(f"Unsupported metadata value type for key {safe_k}")
        return sanitized

    @model_validator(mode="after")
    def _validate_cross_references(self) -> SceneDSL:
        # 1. Frame range bounds
        if self.frame_end <= self.frame_start:
            raise ValueError("frame_end must be strictly greater than frame_start")
        total_frames = self.frame_end - self.frame_start + 1
        if total_frames > MAX_FRAME_COUNT:
            raise ValueError(f"Frame count {total_frames} exceeds safe limit {MAX_FRAME_COUNT}")

        # 2. Resolution profile compliance
        allowed_res = ALLOWED_PROFILE_RESOLUTIONS[self.render_profile]
        if (self.resolution.width, self.resolution.height) not in allowed_res:
            raise ValueError(
                f"Resolution {self.resolution.width}x{self.resolution.height} not allowed for profile "
                f"'{self.render_profile}' (allowed: {sorted(allowed_res)})"
            )

        # 3. Unique material IDs & object IDs
        mat_ids = {m.id for m in self.materials}
        if len(mat_ids) != len(self.materials):
            raise ValueError("Duplicate material IDs detected")

        obj_map: dict[str, SceneObjectSpec] = {}
        for obj in self.objects:
            if obj.id in obj_map:
                raise ValueError(f"Duplicate object ID detected: {obj.id}")
            obj_map[obj.id] = obj
            if obj.material_id is not None and obj.material_id not in mat_ids:
                raise ValueError(f"Object '{obj.id}' references unknown material_id '{obj.material_id}'")
            for kf in obj.keyframes:
                if kf.frame < self.frame_start or kf.frame > self.frame_end + 1:
                    raise ValueError(
                        f"Object '{obj.id}' keyframe {kf.frame} outside [{self.frame_start}, {self.frame_end + 1}]"
                    )

        # 4. Parent hierarchy existence & acyclicity
        for obj in self.objects:
            if obj.parent_id is not None:
                if obj.parent_id not in obj_map:
                    raise ValueError(f"Object '{obj.id}' references unknown parent_id '{obj.parent_id}'")
                seen: set[str] = {obj.id}
                cur: str | None = obj.parent_id
                while cur is not None:
                    if cur in seen:
                        raise ValueError(f"Circular parent hierarchy detected involving '{obj.id}'")
                    seen.add(cur)
                    cur = obj_map[cur].parent_id

        # 5. Contiguous, overlap-free, gap-free timeline shots
        shots = sorted(self.timeline_shots, key=lambda s: s.start_frame)
        shot_ids = [s.shot_id for s in shots]
        if len(shot_ids) != len(set(shot_ids)):
            raise ValueError("Duplicate timeline shot_id detected")
        if shots[0].start_frame != self.frame_start:
            raise ValueError(
                f"Timeline gap at start: first shot begins at frame {shots[0].start_frame}, "
                f"expected {self.frame_start}"
            )
        if shots[-1].end_frame != self.frame_end:
            raise ValueError(
                f"Timeline gap at end: last shot ends at frame {shots[-1].end_frame}, "
                f"expected {self.frame_end}"
            )
        for prev, curr in itertools.pairwise(shots):
            if curr.start_frame <= prev.end_frame:
                raise ValueError(
                    f"Timeline overlap between '{prev.shot_id}' (ends {prev.end_frame}) "
                    f"and '{curr.shot_id}' (starts {curr.start_frame})"
                )
            if curr.start_frame != prev.end_frame + 1:
                raise ValueError(
                    f"Timeline gap between '{prev.shot_id}' (ends {prev.end_frame}) "
                    f"and '{curr.shot_id}' (starts {curr.start_frame})"
                )
        object.__setattr__(self, "timeline_shots", shots)
        return self

    @property
    def total_frames(self) -> int:
        return self.frame_end - self.frame_start + 1

    @property
    def duration_sec(self) -> float:
        return round(self.total_frames / self.fps, 3)

    def to_canonical_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, indent=2)

    def scene_sha256(self) -> str:
        return hashlib.sha256(self.to_canonical_json().encode("utf-8")).hexdigest()


def validate_scene_dsl(source: dict[str, Any] | str | Path | SceneDSL) -> SceneDSL:
    """Parse and strictly validate a SceneDSL from dict, JSON string, file path, or model."""
    if isinstance(source, SceneDSL):
        return SceneDSL.model_validate(source.model_dump(mode="python"))
    if isinstance(source, Path):
        data = json.loads(source.read_text(encoding="utf-8"))
        return SceneDSL.model_validate(data)
    if isinstance(source, str):
        data = json.loads(source)
        return SceneDSL.model_validate(data)
    return SceneDSL.model_validate(source)
