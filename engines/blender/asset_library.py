"""Modular 3D Blender Asset Library & EEVEE Next AgX Cinema Rig for Viral Factory AI Studio 4.1.

Dual-mode module:
1. Host Python API (`list_3d_asset_library`, `ensure_3d_asset_pack`, `render_3d_asset_scene`):
   Manages reusable `.blend` assets on `E:\\ViralFactoryAI_Assets\\3d` (auto-fallback to
   `app_root/data/assets_3d`), enforces RTX 3060 Ti 8 GB VRAM handoff, renders via
   Blender 4.5 LTS headless CLI (`shell=False`, `--factory-startup`, `--disable-autoexec`),
   and encodes H.264 MP4 clips via FFmpeg.
2. Blender 4.5 LTS CLI Worker (`--python asset_library.py -- --mode build_asset|render_scene ...`):
   Builds all 12 modular hero studio 3D scenes with PBR Principled BSDF materials, 3-point +
   rim HDRI-like procedural world lighting, subtle volumetric atmosphere, EEVEE Next AgX
   color management, f/1.8 Depth of Field, and 4 smooth Bezier camera rigs.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

try:
    import bpy
    from mathutils import Vector
except ImportError:  # Host venv Python (outside Blender embedded Python)
    bpy = None
    Vector = None


PREFERRED_E_ASSETS_ROOT = Path(r"E:\ViralFactoryAI_Assets\3d")

CAMERA_RIG_PRESETS: dict[str, dict[str, Any]] = {
    "dolly_in": {
        "label_tr": "Sinematik Yaklaşma (Dolly In)",
        "description_tr": "Özne merkezine pürüzsüz ileri doğru sinematik yaklaşma.",
        "start_az_deg": -14.0,
        "end_az_deg": -4.0,
        "start_dist": 7.4,
        "end_dist": 4.9,
        "start_z": 1.7,
        "end_z": 1.35,
        "focal_mm": 48.0,
    },
    "orbit_hero": {
        "label_tr": "Kahraman Yörünge Turu (Orbit Hero)",
        "description_tr": "Stüdyo öznesi etrafında 48 derecelik akıcı kahraman dönüşü.",
        "start_az_deg": -28.0,
        "end_az_deg": 24.0,
        "start_dist": 6.4,
        "end_dist": 5.8,
        "start_z": 1.9,
        "end_z": 1.55,
        "focal_mm": 50.0,
    },
    "macro_push": {
        "label_tr": "Makro Detay İtişi (Macro Push · f/1.8)",
        "description_tr": "Sığ alan derinliğiyle dokulara ve odak noktasına yakın plan itiş.",
        "start_az_deg": 18.0,
        "end_az_deg": 6.0,
        "start_dist": 4.9,
        "end_dist": 3.55,
        "start_z": 1.25,
        "end_z": 1.05,
        "focal_mm": 68.0,
    },
    "crane_reveal": {
        "label_tr": "Vinç Yükseliş Açılışı (Crane Reveal)",
        "description_tr": "Alçak açıdan yükselerek sahneyi görkemli biçimde ortaya çıkaran vinç hareketi.",
        "start_az_deg": -20.0,
        "end_az_deg": 12.0,
        "start_dist": 6.8,
        "end_dist": 6.1,
        "start_z": 0.55,
        "end_z": 3.1,
        "focal_mm": 42.0,
    },
}

ASSET_3D_CATALOG: dict[str, dict[str, Any]] = {
    "earth_globe": {
        "key": "earth_globe",
        "name_tr": "Dünya Küresi & Yörünge Veri Halkası",
        "category": "küresel_analiz",
        "description_tr": "Prosedürel kıta/okyanus kabartmalı Dünya, atmosferik hale ve dönen uydu yörünge halkaları.",
        "default_accent_hex": "#38BDF8",
        "secondary_hex": "#F59E0B",
        "world_bg_hex": "#060B16",
        "default_camera_motion": "orbit_hero",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.008,
        "pbr_materials": ["Prosedürel Kıta/Okyanus PBR", "Fresnel Atmosfer Camı", "Fırçalanmış Titanyum Halka"],
        "tags": ["dünya", "harita", "jeopolitik", "iklim", "küresel"],
    },
    "ocean_submersible": {
        "key": "ocean_submersible",
        "name_tr": "Derin Deniz Keşif Batiskafı",
        "category": "okyanus_keşif",
        "description_tr": "Titanyum basınç gövdeli batiskaf, ışıklı gözlem kubbesi, projektör kolları ve derin deniz zemini.",
        "default_accent_hex": "#22D3EE",
        "secondary_hex": "#F59E0B",
        "world_bg_hex": "#030A14",
        "default_camera_motion": "dolly_in",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.018,
        "pbr_materials": ["Fırçalanmış Titanyum Gövde", "Yüksek İndisli Kubbe Camı", "Biyolüminesans Emisyon"],
        "tags": ["okyanus", "mariana", "batiskaf", "derin deniz"],
    },
    "solar_eclipse_orrery": {
        "key": "solar_eclipse_orrery",
        "name_tr": "Güneş Tutulması & Gezegen Düzeneği",
        "category": "astronomi",
        "description_tr": "Parlayan güneş korona halkası, pirinç astronomik yörünge kolları, Dünya ve tutulma hizasındaki Ay.",
        "default_accent_hex": "#F59E0B",
        "secondary_hex": "#60A5FA",
        "world_bg_hex": "#05070F",
        "default_camera_motion": "orbit_hero",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.007,
        "pbr_materials": ["Güneş Korona Plazma", "Eskitilmiş Pirinç Yörünge", "Kraterli Ay Regoliti"],
        "tags": ["tutulma", "güneş", "uzay", "astronomi", "yörünge"],
    },
    "server_rack_ai": {
        "key": "server_rack_ai",
        "name_tr": "Yapay Zekâ Veri Merkezi & Nöral Raf",
        "category": "teknoloji_ai",
        "description_tr": "Mat grafit sunucu kabini, GPU bıçak modülleri, nabızlı LED telemetri şeritleri ve nöral kafes düğümleri.",
        "default_accent_hex": "#38BDF8",
        "secondary_hex": "#A855F7",
        "world_bg_hex": "#070A12",
        "default_camera_motion": "macro_push",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.010,
        "pbr_materials": ["Anodize Karbon Grafit", "Füme Temperli Cam", "Yüksek Parlaklık Telemetry LED"],
        "tags": ["yapay zeka", "gpu", "sunucu", "teknoloji", "veri"],
    },
    "dna_helix": {
        "key": "dna_helix",
        "name_tr": "Çift Sarmal DNA & Moleküler Yapı",
        "category": "biyoloji_bilim",
        "description_tr": "18 basamaklı matematiksel çift sarmal omurga, ışıldayan baz çifti köprüleri ve cam laboratuvar zemini.",
        "default_accent_hex": "#14B8A6",
        "secondary_hex": "#F43F5E",
        "world_bg_hex": "#061018",
        "default_camera_motion": "orbit_hero",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.010,
        "pbr_materials": ["Yarı Saydam Biyopolimer", "Emisyonlu Baz Çifti", "Yansıtıcı Cam Podyum"],
        "tags": ["dna", "genetik", "biyoloji", "tıp", "bilim"],
    },
    "finance_gold_bars": {
        "key": "finance_gold_bars",
        "name_tr": "Finans Altın Külçeleri & Yükselen Grafik",
        "category": "ekonomi_finans",
        "description_tr": "24 ayar pahlı metalik altın külçe dizilimi ve arkada yükselen yarı saydam finans sütun grafiği.",
        "default_accent_hex": "#E8A838",
        "secondary_hex": "#10B981",
        "world_bg_hex": "#0A0908",
        "default_camera_motion": "macro_push",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.008,
        "pbr_materials": ["24K Fırçalanmış Altın PBR", "Obsidyen Mermer Zemin", "Zümrüt Cam Grafik Sütunları"],
        "tags": ["altın", "finans", "ekonomi", "borsa", "yatırım"],
    },
    "stadium_arena": {
        "key": "stadium_arena",
        "name_tr": "Stadyum Arenası & Projektör Işıkları",
        "category": "spor",
        "description_tr": "Katmanlı mimari stadyum çanağı, çizgili yeşil saha ve 4 köşe projektör kulesi.",
        "default_accent_hex": "#22C55E",
        "secondary_hex": "#F8FAFC",
        "world_bg_hex": "#060C12",
        "default_camera_motion": "crane_reveal",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.013,
        "pbr_materials": ["Mimari Beton & Çelik", "Stadyum Çim Dokusu", "Yüksek Lümen Projektör"],
        "tags": ["spor", "futbol", "stadyum", "şampiyona", "arena"],
    },
    "rocket_launch": {
        "key": "rocket_launch",
        "name_tr": "Yörünge Roketi & Fırlatma Rampası",
        "category": "uzay_havacılık",
        "description_tr": "Çok kademeli aerodinamik roket gövdesi, kafes fırlatma kulesi ve parlayan motor nozulu.",
        "default_accent_hex": "#F97316",
        "secondary_hex": "#38BDF8",
        "world_bg_hex": "#080B14",
        "default_camera_motion": "crane_reveal",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.014,
        "pbr_materials": ["Seramik Isı Kalkanı Beyazı", "Çelik Kafes Kule", "İtki Alevi Emisyonu"],
        "tags": ["roket", "uzay", "fırlatma", "nasa", "spacex"],
    },
    "ancient_artifact": {
        "key": "ancient_artifact",
        "name_tr": "Antik Kalıntı & Müze Vitrini",
        "category": "tarih_arkeoloji",
        "description_tr": "Yivli mermer sütun kaidesi, dönen altın usturlap halkaları ve dramatik müze vitrini aydınlatması.",
        "default_accent_hex": "#D97706",
        "secondary_hex": "#E2E8F0",
        "world_bg_hex": "#0B0907",
        "default_camera_motion": "orbit_hero",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.011,
        "pbr_materials": ["Damarsı Antik Mermer", "Patinalı Bronz & Altın", "Müze Cam Çerçevesi"],
        "tags": ["tarih", "antik", "arkeoloji", "müze", "uygarlık"],
    },
    "radio_console": {
        "key": "radio_console",
        "name_tr": "Analog Radyo Konsolu & Frekans Osiloskobu",
        "category": "medya_gizem",
        "description_tr": "Eğimli yayın masası, arkadan aydınlatmalı frekans kadranı, ayar düğmeleri ve canlı sinyal çubukları.",
        "default_accent_hex": "#F59E0B",
        "secondary_hex": "#38BDF8",
        "world_bg_hex": "#090B10",
        "default_camera_motion": "macro_push",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.011,
        "pbr_materials": ["Fırçalanmış Alüminyum Panel", "Kehribar Kadran Emisyonu", "Mat Bakalit Düğmeler"],
        "tags": ["radyo", "frekans", "sinema", "yayın", "gizem"],
    },
    "microscope_lab": {
        "key": "microscope_lab",
        "name_tr": "Bilimsel Mikroskop & Laboratuvar Sahnesi",
        "category": "tıp_laboratuvar",
        "description_tr": "Kavisli metalik C-kol mikroskop, üçlü objektif tareti, ışıklı lam tablası ve cam petri kapları.",
        "default_accent_hex": "#06B6D4",
        "secondary_hex": "#A3E635",
        "world_bg_hex": "#070E14",
        "default_camera_motion": "dolly_in",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.009,
        "pbr_materials": ["Klinik Emaye Metal", "Optik Mercek Camı", "Floresan Numune Işığı"],
        "tags": ["mikroskop", "laboratuvar", "tıp", "virüs", "deney"],
    },
    "city_skyline": {
        "key": "city_skyline",
        "name_tr": "Modern Şehir Silüeti & Mimari Kuleler",
        "category": "şehir_mimari",
        "description_tr": "28 gökdelenli prosedürel metropol bloğu, ışıklı cam cepheler ve yükseltilmiş ulaşım ışık şeridi.",
        "default_accent_hex": "#38BDF8",
        "secondary_hex": "#F59E0B",
        "world_bg_hex": "#060A14",
        "default_camera_motion": "crane_reveal",
        "dof_fstop": 1.8,
        "atmosphere_density": 0.012,
        "pbr_materials": ["Yansıtıcı Gökdelen Camı", "Kentsel Grafit Beton", "Sıcak Işık Şeridi"],
        "tags": ["şehir", "mimari", "metropol", "gökdelen", "kentsel"],
    },
}


# ---------------------------------------------------------------------------
# Host-side Asset Library Path & Discovery API
# ---------------------------------------------------------------------------


def get_3d_assets_root(override_root: Path | str | None = None) -> Path:
    """Resolve and create the 3D `.blend` asset directory (`E:\\ViralFactoryAI_Assets\\3d` or fallback)."""
    if override_root is not None:
        root = Path(override_root)
        root.mkdir(parents=True, exist_ok=True)
        return root

    e_drive = Path("E:\\")
    if e_drive.exists():
        try:
            PREFERRED_E_ASSETS_ROOT.mkdir(parents=True, exist_ok=True)
            return PREFERRED_E_ASSETS_ROOT
        except OSError:
            pass

    fallback = Path.cwd() / "data" / "assets_3d"
    try:
        from vf_core.config import get_settings

        fallback = get_settings().app_root / "data" / "assets_3d"
    except Exception:
        pass
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def list_3d_asset_library(assets_root: Path | str | None = None) -> dict[str, Any]:
    """List all 12 modular 3D assets, their `.blend` cache status on disk, and camera rig presets."""
    root = get_3d_assets_root(assets_root)
    is_e_drive = str(root).upper().startswith("E:\\")

    items: list[dict[str, Any]] = []
    built_count = 0
    for key, spec in ASSET_3D_CATALOG.items():
        blend_path = root / f"{key}.blend"
        exists = blend_path.is_file() and blend_path.stat().st_size > 1024
        if exists:
            built_count += 1
        items.append(
            {
                **spec,
                "blend_filename": f"{key}.blend",
                "blend_path": str(blend_path),
                "built": exists,
                "file_size_bytes": blend_path.stat().st_size if exists else 0,
            }
        )

    return {
        "ok": True,
        "assets_root": str(root),
        "drive_mode": "E_DRIVE_ASSET_PACK" if is_e_drive else "APP_ROOT_FALLBACK",
        "total_assets": len(items),
        "built_count": built_count,
        "missing_count": len(items) - built_count,
        "color_management": "EEVEE Next + AgX - Punchy",
        "dof_default_fstop": 1.8,
        "camera_presets": CAMERA_RIG_PRESETS,
        "assets": items,
    }


def _resolve_blender_bin(blender_bin: Path | str | None = None) -> Path:
    if blender_bin:
        return Path(blender_bin)
    try:
        from vf_core.config import get_settings

        cfg_path = get_settings().resolved_blender_bin
        if cfg_path.is_file():
            return cfg_path
    except Exception:
        pass
    which_b = shutil.which("blender")
    if which_b:
        return Path(which_b)
    return (Path(os.environ.get("VF_APP_ROOT") or (Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "ViralFactoryAI")) / "runtime/blender/blender.exe")


def _resolve_ffmpeg_bin(ffmpeg_bin: Path | str | None = None) -> Path:
    if ffmpeg_bin:
        return Path(ffmpeg_bin)
    try:
        from vf_core.config import get_settings

        cfg_path = get_settings().resolved_ffmpeg_bin
        if cfg_path.is_file():
            return cfg_path
    except Exception:
        pass
    which_f = shutil.which("ffmpeg")
    if which_f:
        return Path(which_f)
    return (Path(os.environ.get("VF_APP_ROOT") or (Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "ViralFactoryAI")) / "runtime/ffmpeg/bin/ffmpeg.exe")


def ensure_3d_asset_pack(
    blender_bin: Path | str | None = None,
    *,
    asset_keys: list[str] | None = None,
    force_rebuild: bool = False,
    assets_root: Path | str | None = None,
    timeout_per_asset_sec: float = 90.0,
) -> dict[str, Any]:
    """Use Blender 4.5 LTS CLI in headless mode to build and cache reusable `.blend` assets."""
    root = get_3d_assets_root(assets_root)
    exe = _resolve_blender_bin(blender_bin)
    if not exe.is_file():
        return {
            "ok": False,
            "assets_root": str(root),
            "built": [],
            "skipped_existing": [],
            "failed": [{"asset_key": "*", "error": f"Blender çalıştırılabilir dosyası bulunamadı: {exe}"}],
            "total_ready": 0,
        }

    targets = [k for k in (asset_keys or list(ASSET_3D_CATALOG.keys())) if k in ASSET_3D_CATALOG]
    script_self = Path(__file__).resolve()

    built: list[str] = []
    skipped_existing: list[str] = []
    failed: list[dict[str, str]] = []

    for key in targets:
        blend_path = root / f"{key}.blend"
        if not force_rebuild and blend_path.is_file() and blend_path.stat().st_size > 1024:
            skipped_existing.append(key)
            continue

        spec = ASSET_3D_CATALOG[key]
        cmd = [
            str(exe),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            str(script_self),
            "--",
            "--mode",
            "build_asset",
            "--asset-key",
            key,
            "--blend-out",
            str(blend_path),
            "--accent-hex",
            str(spec["default_accent_hex"]),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_per_asset_sec,
                shell=False,
                check=False,
            )
            if proc.returncode == 0 and blend_path.is_file() and blend_path.stat().st_size > 1024:
                built.append(key)
            else:
                tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-360:]
                failed.append({"asset_key": key, "error": f"Blender rc={proc.returncode}: {tail}"})
        except (OSError, subprocess.SubprocessError) as exc:
            failed.append({"asset_key": key, "error": str(exc)})

    return {
        "ok": len(failed) == 0,
        "assets_root": str(root),
        "blender_bin": str(exe),
        "built": built,
        "skipped_existing": skipped_existing,
        "failed": failed,
        "total_ready": len(built) + len(skipped_existing),
    }


def _composite_title_overlay_on_frames(frames_dir: Path, title_overlay: str, accent_hex: str) -> None:
    """Optionally stamp a clean 9:16 safe-zone Turkish title pill onto rendered PNG frames."""
    clean_title = (title_overlay or "").strip()
    if not clean_title:
        return
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return

    raw_hex = accent_hex.strip().lstrip("#")
    accent_rgb = (232, 168, 56) if len(raw_hex) != 6 else (int(raw_hex[0:2], 16), int(raw_hex[2:4], 16), int(raw_hex[4:6], 16))

    font_path = None
    for cand in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"):
        if os.path.isfile(cand):
            font_path = cand
            break

    txt = clean_title.replace("i", "İ").replace("ı", "I").upper()[:44]
    overlay_cache: Image.Image | None = None
    for frame_png in sorted(frames_dir.glob("frame_*.png")):
        with Image.open(frame_png) as base:
            rgba = base.convert("RGBA")
            w, h = rgba.size
            if overlay_cache is None or overlay_cache.size != (w, h):
                overlay_cache = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                draw = ImageDraw.Draw(overlay_cache, "RGBA")
                scale = w / 1080.0
                font = (
                    ImageFont.truetype(font_path, size=max(14, int(30 * scale)))
                    if font_path
                    else ImageFont.load_default()
                )
                bb = draw.textbbox((0, 0), txt, font=font)
                tw, th = bb[2] - bb[0], bb[3] - bb[1]
                pad_x, pad_y = int(28 * scale), int(14 * scale)
                cx = w // 2
                y0 = int(h * 0.115)  # Safe-zone top pill
                x0 = int(cx - tw / 2 - pad_x)
                x1 = int(cx + tw / 2 + pad_x)
                y1 = int(y0 + th + pad_y * 2)
                draw.rounded_rectangle(
                    [x0, y0, x1, y1],
                    radius=int(18 * scale),
                    fill=(10, 14, 24, 224),
                    outline=(*accent_rgb, 240),
                    width=max(2, int(3 * scale)),
                )
                draw.text(
                    (cx - tw / 2 - bb[0], y0 + pad_y - bb[1]),
                    txt,
                    font=font,
                    fill=(248, 250, 252, 255),
                )
            merged = Image.alpha_composite(rgba, overlay_cache).convert("RGB")
            tmp_png = frame_png.with_suffix(".tmp.png")
            merged.save(tmp_png, format="PNG")
            os.replace(tmp_png, frame_png)


def render_3d_asset_scene(
    asset_key: str,
    out_mp4: Path | str,
    *,
    duration_sec: float = 4.0,
    camera_motion: str = "orbit_hero",
    title_overlay: str = "",
    accent_hex: str = "#E8A838",
    resolution: tuple[int, int] = (1080, 1920),
    fps: int = 30,
    profile: str = "animatic",
    blender_bin: Path | str | None = None,
    ffmpeg_bin: Path | str | None = None,
    assets_root: Path | str | None = None,
    timeout_sec: float = 300.0,
) -> dict[str, Any]:
    """Render a modular 3D hero asset clip via Blender 4.5 EEVEE Next AgX and encode H.264 MP4."""
    resolved_key = asset_key if asset_key in ASSET_3D_CATALOG else "earth_globe"
    resolved_cam = camera_motion if camera_motion in CAMERA_RIG_PRESETS else ASSET_3D_CATALOG[resolved_key]["default_camera_motion"]
    root = get_3d_assets_root(assets_root)
    blend_path = root / f"{resolved_key}.blend"

    b_exe = _resolve_blender_bin(blender_bin)
    f_exe = _resolve_ffmpeg_bin(ffmpeg_bin)
    if not b_exe.is_file():
        raise FileNotFoundError(f"Blender bulunamadı: {b_exe}")
    if not f_exe.is_file():
        raise FileNotFoundError(f"FFmpeg bulunamadı: {f_exe}")

    # RTX 3060 Ti 8 GB VRAM safety: release conflicting GPU models if free VRAM < 2600 MB
    try:
        from services.gpu_orchestrator import query_gpu_vram_mb, unload_all_gpu_consumers

        vram = query_gpu_vram_mb()
        if vram.get("available") and int(vram.get("free_mb") or 0) < 2600:
            unload_all_gpu_consumers(include_lemonade=True, include_tts=True)
    except Exception:
        pass

    out_path = Path(out_mp4).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_w, out_h = int(resolution[0]), int(resolution[1])
    out_w -= out_w % 2
    out_h -= out_h % 2
    fps_i = max(12, min(60, int(fps)))
    dur_f = max(1.0, min(20.0, float(duration_sec)))
    total_frames = max(12, int(round(dur_f * fps_i)))

    # Profile controls internal Blender render speed vs quality (FFmpeg outputs exact target resolution)
    if profile == "animatic":
        render_w = max(360, (out_w // 2) - ((out_w // 2) % 2))
        render_h = max(640, (out_h // 2) - ((out_h // 2) % 2))
        samples = 8
    elif profile == "balanced":
        render_w, render_h = out_w, out_h
        samples = 16
    else:
        render_w, render_h = out_w, out_h
        samples = 28

    t0 = time.perf_counter()
    script_self = Path(__file__).resolve()
    with tempfile.TemporaryDirectory(prefix=f"vf_3d_{resolved_key}_") as tmp_dir_str:
        frames_dir = Path(tmp_dir_str) / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)

        cmd = [
            str(b_exe),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            str(script_self),
            "--",
            "--mode",
            "render_scene",
            "--asset-key",
            resolved_key,
            "--blend-out",
            str(blend_path),
            "--frames-dir",
            str(frames_dir),
            "--camera-motion",
            resolved_cam,
            "--accent-hex",
            accent_hex,
            "--width",
            str(render_w),
            "--height",
            str(render_h),
            "--fps",
            str(fps_i),
            "--frames",
            str(total_frames),
            "--samples",
            str(samples),
            "--profile",
            profile,
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            shell=False,
            check=False,
        )
        if proc.returncode != 0:
            tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-600:]
            raise RuntimeError(f"Blender 3D render başarısız (rc={proc.returncode}): {tail}")

        rendered_pngs = sorted(frames_dir.glob("frame_*.png"))
        if not rendered_pngs:
            raise RuntimeError(f"Blender 3D render hiç PNG kare üretmedi: {frames_dir}")

        if title_overlay.strip():
            _composite_title_overlay_on_frames(frames_dir, title_overlay, accent_hex)

        tmp_mp4 = out_path.with_name(out_path.stem + ".tmp.mp4")
        vf_filters = f"scale={out_w}:{out_h}:flags=lanczos,format=yuv420p"
        ff_cmd = [
            str(f_exe),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-framerate",
            str(fps_i),
            "-i",
            str(frames_dir / "frame_%04d.png"),
            "-vf",
            vf_filters,
            "-c:v",
            "libx264",
            "-preset",
            "fast" if profile == "animatic" else "medium",
            "-crf",
            "21" if profile == "animatic" else "18",
            "-movflags",
            "+faststart",
            str(tmp_mp4),
        ]
        ff_proc = subprocess.run(
            ff_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            shell=False,
            check=False,
        )
        if ff_proc.returncode != 0 or not tmp_mp4.is_file():
            raise RuntimeError(f"FFmpeg 3D MP4 kodlama başarısız: {(ff_proc.stderr or '')[:400]}")
        os.replace(tmp_mp4, out_path)

    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "ok": True,
        "asset_key": resolved_key,
        "camera_motion": resolved_cam,
        "out_mp4": str(out_path),
        "blend_path": str(blend_path),
        "duration_sec": round(len(rendered_pngs) / float(fps_i), 2),
        "resolution": [out_w, out_h],
        "fps": fps_i,
        "profile": profile,
        "frames_rendered": len(rendered_pngs),
        "elapsed_sec": elapsed,
    }


# ---------------------------------------------------------------------------
# Blender 4.5 LTS Embedded Scene Builder & EEVEE Next AgX Cinema Rig
# ---------------------------------------------------------------------------


def _hex_to_lin_rgba(hex_color: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    raw = (hex_color or "#E8A838").strip().lstrip("#")
    if len(raw) != 6:
        return (0.6, 0.4, 0.1, alpha)
    rgb = [int(raw[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]

    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return (_lin(rgb[0]), _lin(rgb[1]), _lin(rgb[2]), float(alpha))


def _set_bsdf(bsdf: Any, name: str, val: Any) -> None:
    if name in bsdf.inputs:
        bsdf.inputs[name].default_value = val


def _make_pbr_material(
    name: str,
    hex_color: str,
    *,
    metallic: float = 0.0,
    roughness: float = 0.35,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    coat_weight: float = 0.0,
    transmission: float = 0.0,
    procedural_noise: bool = False,
    secondary_hex: str | None = None,
) -> Any:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out_node = nt.nodes.new("ShaderNodeOutputMaterial")
    out_node.location = (520, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (180, 0)
    nt.links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

    base_rgba = _hex_to_lin_rgba(hex_color)
    _set_bsdf(bsdf, "Base Color", base_rgba)
    _set_bsdf(bsdf, "Metallic", float(metallic))
    _set_bsdf(bsdf, "Roughness", float(roughness))
    _set_bsdf(bsdf, "Coat Weight", float(coat_weight))
    _set_bsdf(bsdf, "Transmission Weight", float(transmission))
    if emission_hex and emission_strength > 0.0:
        _set_bsdf(bsdf, "Emission Color", _hex_to_lin_rgba(emission_hex))
        _set_bsdf(bsdf, "Emission Strength", float(emission_strength))

    if procedural_noise:
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-560, 0)
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.location = (-340, 60)
        noise.inputs["Scale"].default_value = 4.2
        noise.inputs["Detail"].default_value = 6.0
        noise.inputs["Roughness"].default_value = 0.55
        nt.links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])

        bump = nt.nodes.new("ShaderNodeBump")
        bump.location = (-60, -140)
        bump.inputs["Strength"].default_value = 0.22
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

        if secondary_hex:
            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.location = (-100, 140)
            ramp.color_ramp.elements[0].position = 0.42
            ramp.color_ramp.elements[0].color = base_rgba
            ramp.color_ramp.elements[1].position = 0.58
            ramp.color_ramp.elements[1].color = _hex_to_lin_rgba(secondary_hex)
            nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
            nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def _assign_mat(obj: Any, mat: Any) -> None:
    if obj.data.materials:
        obj.data.materials[0] = mat
    else:
        obj.data.materials.append(mat)


def _shade_smooth(obj: Any) -> None:
    with contextlib.suppress(Exception):
        for poly in obj.data.polygons:
            poly.use_smooth = True


def _add_bevel(obj: Any, width: float = 0.04, segments: int = 3) -> None:
    mod = obj.modifiers.new(name="Bevel", type="BEVEL")
    mod.width = width
    mod.segments = segments


def _configure_world_and_studio_rig(
    scene: Any,
    *,
    world_bg_hex: str,
    accent_hex: str,
    secondary_hex: str,
    atmosphere_density: float,
) -> Any:
    """Set up procedural HDRI-like studio gradient world, subtle volumetric haze, floor & 3-point + rim lights."""
    world = bpy.data.worlds.new("VF_StudioWorld")
    scene.world = world
    world.use_nodes = True
    wnt = world.node_tree
    wnt.nodes.clear()

    w_out = wnt.nodes.new("ShaderNodeOutputWorld")
    w_out.location = (520, 0)
    bg = wnt.nodes.new("ShaderNodeBackground")
    bg.location = (220, 120)
    bg.inputs["Strength"].default_value = 0.72

    tex_coord = wnt.nodes.new("ShaderNodeTexCoord")
    tex_coord.location = (-560, 120)
    sep = wnt.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-360, 120)
    ramp = wnt.nodes.new("ShaderNodeValToRGB")
    ramp.location = (-100, 120)
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = _hex_to_lin_rgba(world_bg_hex)
    ramp.color_ramp.elements[1].position = 0.75
    ramp.color_ramp.elements[1].color = _hex_to_lin_rgba(accent_hex)
    e_mid = ramp.color_ramp.elements.new(0.42)
    e_mid.color = _hex_to_lin_rgba("#121B2E")

    wnt.links.new(tex_coord.outputs["Generated"], sep.inputs["Vector"])
    wnt.links.new(sep.outputs["Z"], ramp.inputs["Fac"])
    wnt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    wnt.links.new(bg.outputs["Background"], w_out.inputs["Surface"])

    # Subtle volumetric atmosphere for depth cues without washing out contrast
    vol = wnt.nodes.new("ShaderNodeVolumeScatter")
    vol.location = (220, -100)
    vol.inputs["Color"].default_value = _hex_to_lin_rgba("#B6D0F2")
    vol.inputs["Density"].default_value = max(0.002, min(0.02, float(atmosphere_density)))
    vol.inputs["Anisotropy"].default_value = 0.55
    wnt.links.new(vol.outputs["Volume"], w_out.inputs["Volume"])

    # Seamless glossy dark studio floor
    bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=18.0, depth=0.2, location=(0.0, 0.0, -0.1))
    floor = bpy.context.active_object
    floor.name = "VF_StudioFloor"
    floor_mat = _make_pbr_material(
        "VF_FloorMat",
        "#0C1018",
        metallic=0.18,
        roughness=0.24,
        coat_weight=0.35,
    )
    _assign_mat(floor, floor_mat)

    # Focus target Empty
    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0.0, 0.0, 1.35))
    focus_empty = bpy.context.active_object
    focus_empty.name = "VF_FocusTarget"

    # 3-Point + Dramatic Rim Cinema Lighting
    light_defs = [
        ("VF_KeyLight", "AREA", (4.5, -4.2, 5.2), 260.0, "#FFF6E8", 3.2),
        ("VF_FillLight", "AREA", (-5.2, -2.5, 2.8), 95.0, secondary_hex, 4.5),
        ("VF_RimLight", "SPOT", (-2.6, 5.4, 4.2), 420.0, accent_hex, 1.8),
        ("VF_AccentUnder", "POINT", (0.0, -1.6, 0.45), 35.0, accent_hex, 0.5),
    ]
    for lname, ltype, loc, energy, lhex, size in light_defs:
        ldata = bpy.data.lights.new(name=lname, type=ltype)
        ldata.energy = energy
        rgba = _hex_to_lin_rgba(lhex)
        ldata.color = (rgba[0], rgba[1], rgba[2])
        if ltype == "AREA":
            ldata.size = size
        elif ltype == "SPOT":
            ldata.spot_size = math.radians(48.0)
            ldata.spot_blend = 0.45
        lobj = bpy.data.objects.new(name=lname, object_data=ldata)
        scene.collection.objects.link(lobj)
        lobj.location = loc
        trk = lobj.constraints.new(type="TRACK_TO")
        trk.target = focus_empty
        trk.track_axis = "TRACK_NEGATIVE_Z"
        trk.up_axis = "UP_Y"

    return focus_empty


def _build_hero_geometry(asset_key: str, accent_hex: str, secondary_hex: str) -> Any:
    """Build distinct multi-part procedural 3D studio hero geometry for each of the 12 catalog presets."""
    bpy.ops.object.empty_add(type="PLAIN_AXES", location=(0.0, 0.0, 0.0))
    hero_root = bpy.context.active_object
    hero_root.name = f"VF_Hero_{asset_key}"

    mat_metal = _make_pbr_material("VF_DarkMetal", "#1E293B", metallic=0.88, roughness=0.26, coat_weight=0.2)
    mat_steel = _make_pbr_material("VF_Steel", "#94A3B8", metallic=0.92, roughness=0.22)
    mat_accent = _make_pbr_material("VF_AccentGlow", accent_hex, metallic=0.2, roughness=0.2, emission_hex=accent_hex, emission_strength=4.2)
    mat_sec = _make_pbr_material("VF_SecGlow", secondary_hex, metallic=0.25, roughness=0.24, emission_hex=secondary_hex, emission_strength=3.0)
    mat_glass = _make_pbr_material("VF_Glass", "#D8F0FF", metallic=0.05, roughness=0.06, coat_weight=0.8, transmission=0.75)

    def _attach(obj: Any) -> Any:
        obj.parent = hero_root
        return obj

    if asset_key == "earth_globe":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=32, radius=1.25, location=(0, 0, 1.55))
        globe = _attach(bpy.context.active_object)
        _shade_smooth(globe)
        earth_mat = _make_pbr_material("VF_EarthPBR", "#0B3B66", metallic=0.05, roughness=0.42, procedural_noise=True, secondary_hex="#2E7D5B")
        _assign_mat(globe, earth_mat)

        bpy.ops.mesh.primitive_torus_add(major_radius=1.78, minor_radius=0.03, location=(0, 0, 1.55), rotation=(math.radians(68), math.radians(18), 0))
        ring1 = _attach(bpy.context.active_object)
        _shade_smooth(ring1)
        _assign_mat(ring1, mat_accent)

        bpy.ops.mesh.primitive_torus_add(major_radius=2.05, minor_radius=0.018, location=(0, 0, 1.55), rotation=(math.radians(112), math.radians(-24), 0))
        ring2 = _attach(bpy.context.active_object)
        _shade_smooth(ring2)
        _assign_mat(ring2, mat_steel)

        bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=0.72, depth=0.22, location=(0, 0, 0.11))
        ped = _attach(bpy.context.active_object)
        _assign_mat(ped, mat_metal)

    elif asset_key == "ocean_submersible":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=28, radius=1.0, location=(0, 0, 1.45))
        hull = _attach(bpy.context.active_object)
        hull.scale = (1.35, 0.85, 0.82)
        _shade_smooth(hull)
        _assign_mat(hull, mat_metal)

        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=24, radius=0.62, location=(0.95, 0, 1.45))
        dome = _attach(bpy.context.active_object)
        _shade_smooth(dome)
        _assign_mat(dome, mat_glass)

        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=0.40, location=(0.82, 0, 1.45))
        core = _attach(bpy.context.active_object)
        _shade_smooth(core)
        _assign_mat(core, mat_accent)

        for side in (-1.0, 1.0):
            bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.22, depth=0.7, location=(-0.65, side * 0.95, 1.45), rotation=(0, math.radians(90), 0))
            pod = _attach(bpy.context.active_object)
            _shade_smooth(pod)
            _assign_mat(pod, mat_steel)
            bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=0.14, location=(1.15, side * 0.55, 1.08))
            lamp = _attach(bpy.context.active_object)
            _assign_mat(lamp, mat_sec)

    elif asset_key == "solar_eclipse_orrery":
        mat_brass = _make_pbr_material("VF_Brass", "#C89D46", metallic=0.95, roughness=0.22)
        mat_sun = _make_pbr_material("VF_SolarCore", "#FFB020", emission_hex="#FF9F1C", emission_strength=9.0, roughness=0.1)

        bpy.ops.mesh.primitive_uv_sphere_add(segments=40, ring_count=28, radius=0.78, location=(0, 0.9, 1.65))
        sun = _attach(bpy.context.active_object)
        _shade_smooth(sun)
        _assign_mat(sun, mat_sun)

        bpy.ops.mesh.primitive_torus_add(major_radius=0.92, minor_radius=0.05, location=(0, 0.85, 1.65), rotation=(math.radians(90), 0, 0))
        corona = _attach(bpy.context.active_object)
        _shade_smooth(corona)
        _assign_mat(corona, mat_accent)

        bpy.ops.mesh.primitive_uv_sphere_add(segments=36, ring_count=24, radius=0.74, location=(0, 0.05, 1.65))
        moon = _attach(bpy.context.active_object)
        _shade_smooth(moon)
        _assign_mat(moon, _make_pbr_material("VF_MoonDark", "#141822", roughness=0.78, procedural_noise=True, secondary_hex="#2A3142"))

        for rad, tilt in ((1.65, 8.0), (2.25, -5.1)):
            bpy.ops.mesh.primitive_torus_add(major_radius=rad, minor_radius=0.032, location=(0, 0.45, 1.65), rotation=(math.radians(tilt), 0, 0))
            orr = _attach(bpy.context.active_object)
            _shade_smooth(orr)
            _assign_mat(orr, mat_brass)

        bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=0.12, depth=1.55, location=(0, 0.45, 0.78))
        stem = _attach(bpy.context.active_object)
        _assign_mat(stem, mat_brass)

    elif asset_key == "server_rack_ai":
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 1.55))
        chassis = _attach(bpy.context.active_object)
        chassis.scale = (1.25, 1.1, 2.95)
        _add_bevel(chassis, 0.04, 3)
        _assign_mat(chassis, mat_metal)

        for idx in range(9):
            z = 0.42 + idx * 0.28
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, -0.58, z))
            blade = _attach(bpy.context.active_object)
            blade.scale = (1.06, 0.08, 0.16)
            _assign_mat(blade, mat_steel)

            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, -0.63, z))
            led = _attach(bpy.context.active_object)
            led.scale = (0.82, 0.02, 0.032)
            _assign_mat(led, mat_accent if idx % 3 != 1 else mat_sec)

        # Floating neural lattice nodes above rack
        for i in range(6):
            ang = i * (2.0 * math.pi / 6.0)
            bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=0.12, location=(math.cos(ang) * 0.75, math.sin(ang) * 0.75, 3.35 + 0.15 * math.sin(ang * 2)))
            node = _attach(bpy.context.active_object)
            _assign_mat(node, mat_accent if i % 2 == 0 else mat_sec)

    elif asset_key == "dna_helix":
        steps = 18
        for i in range(steps):
            t = i / float(steps - 1)
            z = 0.35 + t * 2.85
            ang = t * math.pi * 3.2
            r = 0.78
            x1, y1 = math.cos(ang) * r, math.sin(ang) * r
            x2, y2 = -x1, -y1
            for px, py, m_use in ((x1, y1, mat_accent), (x2, y2, mat_sec)):
                bpy.ops.mesh.primitive_uv_sphere_add(segments=20, ring_count=14, radius=0.135, location=(px, py, z))
                sp = _attach(bpy.context.active_object)
                _shade_smooth(sp)
                _assign_mat(sp, m_use)
            bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.042, depth=r * 1.9, location=(0, 0, z), rotation=(0, math.radians(90), ang))
            rung = _attach(bpy.context.active_object)
            _shade_smooth(rung)
            _assign_mat(rung, mat_steel if i % 2 == 0 else mat_glass)

    elif asset_key == "finance_gold_bars":
        mat_gold = _make_pbr_material("VF_Gold24K", "#F0B93A", metallic=1.0, roughness=0.17, coat_weight=0.3)
        bar_positions = [
            (-0.72, -0.25, 0.22, 0.06),
            (0.0, -0.25, 0.22, 0.0),
            (0.72, -0.25, 0.22, -0.05),
            (-0.36, -0.22, 0.56, 0.02),
            (0.36, -0.22, 0.56, -0.03),
            (0.0, -0.20, 0.90, 0.08),
        ]
        for bx, by, bz, rz in bar_positions:
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(bx, by, bz), rotation=(0, 0, rz))
            bar = _attach(bpy.context.active_object)
            bar.scale = (0.62, 1.32, 0.30)
            _add_bevel(bar, 0.05, 3)
            _assign_mat(bar, mat_gold)

        # Rising translucent chart pillars behind
        for idx, h_val in enumerate((0.9, 1.35, 1.85, 2.45, 3.05)):
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-1.1 + idx * 0.55, 1.15, h_val / 2.0))
            col = _attach(bpy.context.active_object)
            col.scale = (0.34, 0.34, h_val)
            _add_bevel(col, 0.03, 2)
            _assign_mat(col, mat_sec if idx >= 3 else mat_accent)

    elif asset_key == "stadium_arena":
        mat_turf = _make_pbr_material("VF_Turf", "#15803D", roughness=0.68, procedural_noise=True, secondary_hex="#16A34A")
        bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=1.55, depth=0.14, location=(0, 0, 0.22))
        pitch = _attach(bpy.context.active_object)
        pitch.scale = (1.28, 0.88, 1.0)
        _assign_mat(pitch, mat_turf)

        for tier_i, (r_maj, r_min, tz) in enumerate(((1.82, 0.26, 0.48), (2.06, 0.24, 0.88), (2.22, 0.14, 1.24))):
            bpy.ops.mesh.primitive_torus_add(major_radius=r_maj, minor_radius=r_min, location=(0, 0, tz))
            bowl = _attach(bpy.context.active_object)
            bowl.scale = (1.25, 0.88, 0.72)
            _shade_smooth(bowl)
            _assign_mat(bowl, mat_steel if tier_i == 2 else mat_metal)

        for sx in (-1.9, 1.9):
            for sy in (-1.3, 1.3):
                bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.06, depth=2.3, location=(sx, sy, 1.15))
                tower = _attach(bpy.context.active_object)
                _assign_mat(tower, mat_steel)
                bpy.ops.mesh.primitive_cube_add(size=0.28, location=(sx, sy, 2.35))
                lamp = _attach(bpy.context.active_object)
                _assign_mat(lamp, mat_sec)

    elif asset_key == "rocket_launch":
        mat_ceramic = _make_pbr_material("VF_CeramicWhite", "#E2E8F0", metallic=0.12, roughness=0.28, coat_weight=0.45)
        bpy.ops.mesh.primitive_cylinder_add(vertices=40, radius=0.38, depth=2.45, location=(0, 0, 1.65))
        body = _attach(bpy.context.active_object)
        _shade_smooth(body)
        _assign_mat(body, mat_ceramic)

        bpy.ops.mesh.primitive_cone_add(vertices=40, radius1=0.38, radius2=0.02, depth=0.92, location=(0, 0, 3.33))
        nose = _attach(bpy.context.active_object)
        _shade_smooth(nose)
        _assign_mat(nose, mat_metal)

        for k in range(4):
            ang = k * (math.pi / 2.0)
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(math.cos(ang) * 0.48, math.sin(ang) * 0.48, 0.78), rotation=(0, 0, ang))
            fin = _attach(bpy.context.active_object)
            fin.scale = (0.42, 0.06, 0.68)
            _assign_mat(fin, mat_metal)

        bpy.ops.mesh.primitive_cone_add(vertices=28, radius1=0.32, radius2=0.18, depth=0.48, location=(0, 0, 0.25))
        plume = _attach(bpy.context.active_object)
        _assign_mat(plume, mat_accent)

        # Gantry tower
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-1.15, 0.25, 1.75))
        gantry = _attach(bpy.context.active_object)
        gantry.scale = (0.36, 0.36, 3.45)
        _assign_mat(gantry, mat_steel)

    elif asset_key == "ancient_artifact":
        mat_marble = _make_pbr_material("VF_Marble", "#D6D1C7", roughness=0.36, procedural_noise=True, secondary_hex="#8C857B")
        mat_bronze = _make_pbr_material("VF_BronzeGold", "#C28B37", metallic=0.92, roughness=0.28)
        bpy.ops.mesh.primitive_cylinder_add(vertices=20, radius=0.68, depth=1.25, location=(0, 0, 0.625))
        col = _attach(bpy.context.active_object)
        _assign_mat(col, mat_marble)

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 1.32))
        cap = _attach(bpy.context.active_object)
        cap.scale = (1.55, 1.55, 0.16)
        _add_bevel(cap, 0.03, 2)
        _assign_mat(cap, mat_marble)

        for rad, rx, ry in ((0.76, 22, 15), (0.58, -48, 35), (0.40, 72, -25)):
            bpy.ops.mesh.primitive_torus_add(major_radius=rad, minor_radius=0.045, location=(0, 0, 2.25), rotation=(math.radians(rx), math.radians(ry), 0))
            ring = _attach(bpy.context.active_object)
            _shade_smooth(ring)
            _assign_mat(ring, mat_bronze)

        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=0.22, location=(0, 0, 2.25))
        relic = _attach(bpy.context.active_object)
        _assign_mat(relic, mat_accent)

    elif asset_key == "radio_console":
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 1.05), rotation=(math.radians(-16), 0, 0))
        desk = _attach(bpy.context.active_object)
        desk.scale = (2.35, 1.25, 0.85)
        _add_bevel(desk, 0.04, 3)
        _assign_mat(desk, mat_metal)

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, -0.52, 1.32), rotation=(math.radians(-16), 0, 0))
        dial = _attach(bpy.context.active_object)
        dial.scale = (1.65, 0.08, 0.36)
        _assign_mat(dial, mat_accent)

        for kx in (-0.82, -0.45, 0.45, 0.82):
            bpy.ops.mesh.primitive_cylinder_add(vertices=28, radius=0.14, depth=0.18, location=(kx, -0.58, 0.92), rotation=(math.radians(74), 0, 0))
            knob = _attach(bpy.context.active_object)
            _shade_smooth(knob)
            _assign_mat(knob, mat_steel)

        # Signal bars above console
        for bi in range(9):
            bh = 0.25 + 0.52 * abs(math.sin(bi * 0.7 + 0.5))
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-0.8 + bi * 0.2, 0.15, 1.65 + bh / 2.0))
            bar = _attach(bpy.context.active_object)
            bar.scale = (0.10, 0.08, bh)
            _assign_mat(bar, mat_sec if bi % 2 else mat_accent)

    elif asset_key == "microscope_lab":
        mat_lab = _make_pbr_material("VF_LabWhite", "#E2E8F0", metallic=0.25, roughness=0.24, coat_weight=0.5)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.16))
        base = _attach(bpy.context.active_object)
        base.scale = (1.45, 1.75, 0.28)
        _add_bevel(base, 0.04, 3)
        _assign_mat(base, mat_lab)

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0.58, 1.35), rotation=(math.radians(-14), 0, 0))
        arm = _attach(bpy.context.active_object)
        arm.scale = (0.32, 0.36, 2.25)
        _add_bevel(arm, 0.04, 2)
        _assign_mat(arm, mat_lab)

        bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=0.24, depth=0.95, location=(0, -0.15, 2.25), rotation=(math.radians(22), 0, 0))
        tube = _attach(bpy.context.active_object)
        _shade_smooth(tube)
        _assign_mat(tube, mat_metal)

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, -0.18, 1.05))
        stage = _attach(bpy.context.active_object)
        stage.scale = (1.05, 0.95, 0.09)
        _assign_mat(stage, mat_metal)

        bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=0.22, depth=0.05, location=(0, -0.18, 1.13))
        sample = _attach(bpy.context.active_object)
        _assign_mat(sample, mat_accent)

    else:  # city_skyline
        mat_win = _make_pbr_material("VF_CityGlass", "#102138", metallic=0.65, roughness=0.14, coat_weight=0.6, procedural_noise=True, secondary_hex=accent_hex)
        idx = 0
        for gx in range(-3, 4):
            for gy in range(-2, 2):
                idx += 1
                dist_c = math.hypot(gx * 0.62, gy * 0.68)
                bh = max(0.45, 3.2 - dist_c * 0.72 + ((idx * 37) % 10) * 0.12)
                bw = 0.42 + ((idx * 17) % 4) * 0.06
                bpy.ops.mesh.primitive_cube_add(size=1.0, location=(gx * 0.66, gy * 0.72, bh / 2.0))
                bldg = _attach(bpy.context.active_object)
                bldg.scale = (bw, bw, bh)
                _add_bevel(bldg, 0.015, 2)
                _assign_mat(bldg, mat_win if idx % 3 != 0 else mat_metal)
                if bh > 2.2:
                    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(gx * 0.66, gy * 0.72, bh + 0.04))
                    crown = _attach(bpy.context.active_object)
                    crown.scale = (bw * 0.86, bw * 0.86, 0.05)
                    _assign_mat(crown, mat_accent if idx % 2 == 0 else mat_sec)

    return hero_root


def _setup_cinema_camera(
    scene: Any,
    focus_target: Any,
    *,
    camera_motion: str,
    total_frames: int,
    dof_fstop: float = 1.8,
) -> Any:
    preset = CAMERA_RIG_PRESETS.get(camera_motion, CAMERA_RIG_PRESETS["orbit_hero"])
    cam_data = bpy.data.cameras.new(name="VF_CinemaCamera")
    cam_data.lens = float(preset["focal_mm"])
    cam_data.sensor_width = 36.0
    cam_data.dof.use_dof = True
    cam_data.dof.focus_object = focus_target
    cam_data.dof.aperture_fstop = float(dof_fstop)

    cam_obj = bpy.data.objects.new(name="VF_CinemaCamera", object_data=cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    trk = cam_obj.constraints.new(type="TRACK_TO")
    trk.target = focus_target
    trk.track_axis = "TRACK_NEGATIVE_Z"
    trk.up_axis = "UP_Y"

    def _cam_pos(az_deg: float, dist: float, z: float) -> tuple[float, float, float]:
        rad = math.radians(az_deg)
        return (math.sin(rad) * dist, -math.cos(rad) * dist, z)

    mid_az = (preset["start_az_deg"] + preset["end_az_deg"]) * 0.5
    mid_dist = (preset["start_dist"] + preset["end_dist"]) * 0.5
    mid_z = (preset["start_z"] + preset["end_z"]) * 0.5
    mid_frame = max(2, total_frames // 2)

    keyframes = [
        (1, _cam_pos(preset["start_az_deg"], preset["start_dist"], preset["start_z"])),
        (mid_frame, _cam_pos(mid_az, mid_dist, mid_z)),
        (total_frames, _cam_pos(preset["end_az_deg"], preset["end_dist"], preset["end_z"])),
    ]
    for frame_i, pos in keyframes:
        cam_obj.location = pos
        cam_obj.keyframe_insert(data_path="location", frame=frame_i)
    return cam_obj


def _configure_eevee_agx(
    scene: Any,
    *,
    width: int,
    height: int,
    fps: int,
    total_frames: int,
    samples: int,
    profile: str,
) -> None:
    try:
        scene.render.engine = "BLENDER_EEVEE_NEXT"
    except (TypeError, ValueError):
        scene.render.engine = "BLENDER_EEVEE"

    eevee = getattr(scene, "eevee", None)
    if eevee is not None:
        if hasattr(eevee, "taa_render_samples"):
            eevee.taa_render_samples = int(samples)
        if hasattr(eevee, "use_gtao"):
            eevee.use_gtao = True
        if hasattr(eevee, "use_shadows"):
            eevee.use_shadows = True
        if hasattr(eevee, "use_raytracing"):
            eevee.use_raytracing = False  # RTX 3060 Ti 8 GB VRAM safety

    scene.render.resolution_x = int(width)
    scene.render.resolution_y = int(height)
    scene.render.resolution_percentage = 100
    scene.render.fps = int(fps)
    scene.render.fps_base = 1.0
    scene.frame_start = 1
    scene.frame_end = int(total_frames)
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.use_file_extension = False

    if hasattr(scene.render, "use_motion_blur"):
        scene.render.use_motion_blur = profile == "final"

    vs = scene.view_settings
    for vt in ("AgX", "Filmic", "Standard"):
        with contextlib.suppress(TypeError, ValueError, AttributeError):
            vs.view_transform = vt
            break
    for lk in ("AgX - Punchy", "None"):
        with contextlib.suppress(TypeError, ValueError, AttributeError):
            vs.look = lk
            break
    vs.exposure = 0.15
    vs.gamma = 1.0


def _blender_cli_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Viral Factory AI Studio Modular 3D Asset Builder & Renderer")
    parser.add_argument("--mode", choices=("build_asset", "render_scene"), required=True)
    parser.add_argument("--asset-key", required=True)
    parser.add_argument("--blend-out", required=True)
    parser.add_argument("--frames-dir", default="")
    parser.add_argument("--camera-motion", default="orbit_hero")
    parser.add_argument("--accent-hex", default="#E8A838")
    parser.add_argument("--width", type=int, default=540)
    parser.add_argument("--height", type=int, default=960)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--frames", type=int, default=120)
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--profile", default="animatic")
    args = parser.parse_args(argv)

    if bpy is None:
        raise RuntimeError("This CLI mode must be executed inside Blender's Python runtime.")

    spec = ASSET_3D_CATALOG.get(args.asset_key, ASSET_3D_CATALOG["earth_globe"])
    accent = args.accent_hex or spec["default_accent_hex"]
    secondary = spec["secondary_hex"]
    blend_out = Path(args.blend_out)
    blend_out.parent.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    focus_empty = _configure_world_and_studio_rig(
        scene,
        world_bg_hex=spec["world_bg_hex"],
        accent_hex=accent,
        secondary_hex=secondary,
        atmosphere_density=float(spec.get("atmosphere_density", 0.01)),
    )
    hero_root = _build_hero_geometry(spec["key"], accent, secondary)

    # Subtle continuous hero rotation so every frame stays alive and cinematic
    hero_root.rotation_euler = (0.0, 0.0, math.radians(-10.0))
    hero_root.keyframe_insert(data_path="rotation_euler", frame=1)
    hero_root.rotation_euler = (0.0, 0.0, math.radians(26.0))
    hero_root.keyframe_insert(data_path="rotation_euler", frame=max(2, int(args.frames)))

    _setup_cinema_camera(
        scene,
        focus_empty,
        camera_motion=args.camera_motion,
        total_frames=max(2, int(args.frames)),
        dof_fstop=float(spec.get("dof_fstop", 1.8)),
    )
    _configure_eevee_agx(
        scene,
        width=args.width,
        height=args.height,
        fps=args.fps,
        total_frames=max(2, int(args.frames)),
        samples=args.samples,
        profile=args.profile,
    )

    bpy.ops.wm.save_as_mainfile(filepath=str(blend_out))
    if args.mode == "build_asset":
        print(json.dumps({"ok": True, "mode": "build_asset", "asset_key": spec["key"], "blend": str(blend_out)}))
        return 0

    frames_dir = Path(args.frames_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)
    for f_idx in range(1, int(args.frames) + 1):
        scene.frame_set(f_idx)
        out_png = frames_dir / f"frame_{f_idx:04d}.png"
        scene.render.filepath = str(out_png)
        bpy.ops.render.render(write_still=True)

    print(json.dumps({"ok": True, "mode": "render_scene", "asset_key": spec["key"], "frames": int(args.frames)}))
    return 0


if __name__ == "__main__" and bpy is not None:
    raw_argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    raise SystemExit(_blender_cli_main(raw_argv))


__all__ = [
    "ASSET_3D_CATALOG",
    "CAMERA_RIG_PRESETS",
    "PREFERRED_E_ASSETS_ROOT",
    "ensure_3d_asset_pack",
    "get_3d_assets_root",
    "list_3d_asset_library",
    "render_3d_asset_scene",
]
