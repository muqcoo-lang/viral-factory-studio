"""Word-by-Word Animated Viral Captions, Fact-Check Source Badge & Platform Safe Zones (Studio 4.1).

Features:
- Generates word-by-word animated ``.ass`` subtitles (UTF-8-SIG, Turkish ``çğışöüÇĞİŞÖÜ`` native)
  with 4 distinct broadcast styles:
    * ``viral_pop_amber``       : 3-4 words/chunk, active word pops in cinema gold ``#F5B749``
                                  with crisp scale pulse ``{\\fscx108\\fscy108}``, dark outline,
                                  strictly positioned in safe zone (``MarginV=360`` at 1080x1920).
    * ``cinema_warm_highlight`` : Editorial warm ivory active highlight on muted stone inactive words.
    * ``modern_bold``           : High-contrast punchy white + electric cyan/amber active emphasis.
    * ``minimal_clean``         : Subtle documentary subtitle with clean dark translucent pill backing.
- Standard ``.srt`` export from word timings.
- Clean **Fact-Check Source Badge** (``Kaynak: NASA / BBC``) rendered in top-left safe zone
  (``x=56, y=195`` at 1080x1920) as a crisp semi-transparent dark pill with subtle border —
  never colliding with TikTok / Reels / Shorts UI chrome!
- FFmpeg burn-in helper ``burn_viral_captions_and_badge(...)`` with atomic output & Windows path escaping.
- Exact normalized safe-zone geometry specs via ``get_safe_zone_specs()``.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from vf_core.config import get_settings
from vf_core.security import sha256_file


class ViralCaptionError(RuntimeError):
    """Raised when subtitle generation or FFmpeg burn-in fails."""


def _tr_upper(text: str) -> str:
    """Turkish-aware uppercase ('i' -> 'İ', 'ı' -> 'I')."""
    return (text or "").replace("i", "İ").replace("ı", "I").upper()


def _hex_to_ass_bgr(color_hex: str, alpha_hex: str = "00") -> str:
    """Convert ``#RRGGBB`` to ASS ``&HAABBGGRR`` format."""
    raw = color_hex.strip().lstrip("#")
    if len(raw) != 6:
        raw = "F5B749"
    rr, gg, bb = raw[0:2].upper(), raw[2:4].upper(), raw[4:6].upper()
    return f"&H{alpha_hex.upper()}{bb}{gg}{rr}"


def _escape_ass_text(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", " ")


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a Windows path safely for FFmpeg libass filter syntax."""
    posix = str(path.resolve()).replace("\\", "/")
    posix = posix.replace(":", r"\:").replace("'", r"\'")
    return posix


def _format_ts_ass(sec: float) -> str:
    sec = max(0.0, float(sec))
    cs_total = round(sec * 100.0)
    hours, rem = divmod(cs_total, 360_000)
    minutes, rem = divmod(rem, 6_000)
    seconds, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{cs:02d}"


def _format_ts_srt(sec: float) -> str:
    sec = max(0.0, float(sec))
    ms_total = round(sec * 1000.0)
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"


def _resolve_ffmpeg(ffmpeg_bin: Path | None = None) -> Path:
    exe = Path(ffmpeg_bin) if ffmpeg_bin else get_settings().resolved_ffmpeg_bin
    if exe.is_file():
        return exe
    which = shutil.which("ffmpeg")
    if which:
        return Path(which)
    raise ViralCaptionError(f"FFmpeg binary not found at: {exe}")


def _load_badge_font(size_px: int, *, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [Path(r"C:\Windows\Fonts\segoeuib.ttf"), Path(r"C:\Windows\Fonts\arialbd.ttf")]
        if bold
        else [Path(r"C:\Windows\Fonts\segoeui.ttf"), Path(r"C:\Windows\Fonts\arial.ttf")]
    )
    for p in candidates:
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size=max(12, int(size_px)))
            except OSError:
                pass
    return ImageFont.load_default()


CAPTION_STYLES: dict[str, dict[str, Any]] = {
    "viral_pop_amber": {
        "id": "viral_pop_amber",
        "label_tr": "Viral Altın Pop (Amber)",
        "description_tr": "3-4 kelimelik yüksek kontrastlı blok; konuşulan kelime sinema altını (#F5B749) ve hafif ölçek darbesiyle öne çıkar.",
        "font_name": "Segoe UI",
        "font_size_1080": 68,
        "bold": -1,
        "uppercase": True,
        "inactive_hex": "#FFFFFF",
        "active_hex": "#F5B749",
        "accent_alt_hex": "#F5B749",
        "outline_hex": "#0A0D14",
        "back_hex": "#000000",
        "back_alpha": "85",
        "border_style": 1,
        "outline": 5.5,
        "shadow": 2.4,
        "spacing": 0.6,
        "active_scale": 108,
        "margin_v_1920": 360,
        "margin_l_1080": 86,
        "margin_r_1080": 154,
        "max_words": 4,
        "max_chars": 26,
    },
    "cinema_warm_highlight": {
        "id": "cinema_warm_highlight",
        "label_tr": "Sinema Sıcak Vurgu",
        "description_tr": "Belgesel ve biyografi anlatımları için sıcak fildişi aktif vurgu ve yumuşak taş tonunda pasif kelimeler.",
        "font_name": "Segoe UI",
        "font_size_1080": 60,
        "bold": -1,
        "uppercase": False,
        "inactive_hex": "#C7C1B6",
        "active_hex": "#FFF5D6",
        "accent_alt_hex": "#F5C469",
        "outline_hex": "#101218",
        "back_hex": "#0B0D12",
        "back_alpha": "78",
        "border_style": 1,
        "outline": 4.2,
        "shadow": 2.8,
        "spacing": 0.4,
        "active_scale": 104,
        "margin_v_1920": 380,
        "margin_l_1080": 90,
        "margin_r_1080": 154,
        "max_words": 4,
        "max_chars": 28,
    },
    "modern_bold": {
        "id": "modern_bold",
        "label_tr": "Modern Bold (Camgöbeği & Altın)",
        "description_tr": "Yüksek enerjili teknik ve trend videoları için güçlü beyaz tipografi ve parlak camgöbeği/altın kelime darbesi.",
        "font_name": "Bahnschrift",
        "font_size_1080": 72,
        "bold": -1,
        "uppercase": True,
        "inactive_hex": "#F8FAFC",
        "active_hex": "#38BDF8",
        "accent_alt_hex": "#F5B749",
        "outline_hex": "#070B12",
        "back_hex": "#000000",
        "back_alpha": "90",
        "border_style": 1,
        "outline": 6.0,
        "shadow": 2.5,
        "spacing": 0.8,
        "active_scale": 110,
        "margin_v_1920": 370,
        "margin_l_1080": 84,
        "margin_r_1080": 154,
        "max_words": 3,
        "max_chars": 24,
    },
    "minimal_clean": {
        "id": "minimal_clean",
        "label_tr": "Minimal Belgesel",
        "description_tr": "Sade, göz yormayan yarı saydam kutulu belgesel altyazısı.",
        "font_name": "Segoe UI",
        "font_size_1080": 48,
        "bold": 0,
        "uppercase": False,
        "inactive_hex": "#E2E8F0",
        "active_hex": "#FFFFFF",
        "accent_alt_hex": "#F5B749",
        "outline_hex": "#0B0F17",
        "back_hex": "#0B0F17",
        "back_alpha": "55",
        "border_style": 3,
        "outline": 10.0,
        "shadow": 0.0,
        "spacing": 0.2,
        "active_scale": 102,
        "margin_v_1920": 395,
        "margin_l_1080": 92,
        "margin_r_1080": 154,
        "max_words": 5,
        "max_chars": 34,
    },
}


def list_caption_styles() -> list[dict[str, Any]]:
    """Return metadata for all 4 viral caption presets."""
    return [
        {
            "id": cfg["id"],
            "label_tr": cfg["label_tr"],
            "description_tr": cfg["description_tr"],
            "active_hex": cfg["active_hex"],
            "inactive_hex": cfg["inactive_hex"],
            "font_name": cfg["font_name"],
            "active_scale": cfg["active_scale"],
        }
        for cfg in CAPTION_STYLES.values()
    ]


def get_safe_zone_specs() -> dict[str, Any]:
    """Return exact normalized [0.0..1.0] safe-zone & HUD exclusion polygons for vertical platforms.

    All coordinates are normalized ``(x, y)`` where ``(0, 0)`` is top-left and ``(1, 1)`` is bottom-right.
    """
    def _rect_poly(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
        return [[round(x0, 4), round(y0, 4)], [round(x1, 4), round(y0, 4)], [round(x1, 4), round(y1, 4)], [round(x0, 4), round(y1, 4)]]

    def _spec(
        platform: str,
        label: str,
        top: float,
        bottom: float,
        left: float,
        right: float,
        notes_tr: str,
    ) -> dict[str, Any]:
        sx0, sy0, sx1, sy1 = left, top, 1.0 - right, 1.0 - bottom
        return {
            "platform": platform,
            "label": label,
            "margins_norm": {
                "top": top,
                "bottom": bottom,
                "left": left,
                "right": right,
            },
            "safe_rect_norm": {"x0": round(sx0, 4), "y0": round(sy0, 4), "x1": round(sx1, 4), "y1": round(sy1, 4)},
            "safe_polygon_norm": _rect_poly(sx0, sy0, sx1, sy1),
            "safe_rect_1080x1920": {
                "x0": round(sx0 * 1080),
                "y0": round(sy0 * 1920),
                "x1": round(sx1 * 1080),
                "y1": round(sy1 * 1920),
            },
            "exclusion_zones_norm": {
                "top_hud": _rect_poly(0.0, 0.0, 1.0, top),
                "bottom_hud": _rect_poly(0.0, 1.0 - bottom, 1.0, 1.0),
                "right_actions": _rect_poly(1.0 - right, top, 1.0, 1.0 - bottom),
                "left_gutter": _rect_poly(0.0, top, left, 1.0 - bottom),
            },
            "notes_tr": notes_tr,
        }

    return {
        "aspect_ratio": "9:16",
        "reference_resolution": {"width": 1080, "height": 1920},
        "source_badge_anchor_1080x1920": {"x": 56, "y": 195},
        "platforms": {
            "tiktok": _spec(
                "tiktok",
                "TikTok",
                top=0.13,
                bottom=0.23,
                left=0.06,
                right=0.14,
                notes_tr="Üstte Takip/Sana Özel sekmeleri (%13), sağda beğeni/yorum/paylaşım sütunu (%14), altta kullanıcı adı ve ses çubuğu (%23).",
            ),
            "instagram_reels": _spec(
                "instagram_reels",
                "Instagram Reels",
                top=0.14,
                bottom=0.22,
                left=0.06,
                right=0.13,
                notes_tr="Üstte Reels başlığı/kamera (%14), sağda etkileşim ikonları (%13), altta açıklama/ses çubuğu (%22).",
            ),
            "youtube_shorts": _spec(
                "youtube_shorts",
                "YouTube Shorts",
                top=0.13,
                bottom=0.21,
                left=0.06,
                right=0.14,
                notes_tr="Üstte arama/menü (%13), sağda beğeni/yorum/remix (%14), altta kanal/abone/başlık alanı (%21).",
            ),
            "universal_9x16": _spec(
                "universal_9x16",
                "Evrensel 9:16 Güvenli Alan (TikTok + Reels + Shorts)",
                top=0.14,
                bottom=0.22,
                left=0.06,
                right=0.14,
                notes_tr="Üç platformda da HUD öğeleriyle çakışmayan birleşik güvenli kadraj (%14 üst, %22 alt, %14 sağ temiz).",
            ),
        },
    }


def _normalize_word_timings(word_timings: list[Any]) -> list[dict[str, Any]]:
    """Normalize dict or dataclass word timing entries into ``{'text', 'start', 'end'}``."""
    out: list[dict[str, Any]] = []
    for item in word_timings or []:
        if isinstance(item, dict):
            raw_text = str(item.get("word") if item.get("word") is not None else item.get("text", "")).strip()
            start = float(item.get("start", item.get("start_sec", 0.0)))
            end = float(item.get("end", item.get("end_sec", start + 0.12)))
        else:
            raw_text = str(getattr(item, "word", None) or getattr(item, "text", "") or "").strip()
            start = float(getattr(item, "start", getattr(item, "start_sec", 0.0)))
            end = float(getattr(item, "end", getattr(item, "end_sec", start + 0.12)))
        if not raw_text:
            continue
        if end <= start:
            end = start + 0.08
        out.append({"text": raw_text, "start": round(start, 3), "end": round(end, 3)})
    return out


def word_timings_from_text(
    text: str,
    start_sec: float = 0.0,
    end_sec: float = 4.0,
) -> list[dict[str, Any]]:
    """Distribute proportional word timings across a spoken span when only segment text is available."""
    words = re.sub(r"\s+", " ", (text or "").strip()).split()
    if not words:
        return []
    dur = max(0.25, float(end_sec) - float(start_sec))
    weights = [max(2.0, float(len(re.sub(r"[^\wçğıöşüÇĞİÖŞÜ]", "", w))) + (1.8 if w.endswith((".", "!", "?", ",")) else 0.0)) for w in words]
    w_sum = sum(weights) or 1.0
    cursor = float(start_sec)
    result: list[dict[str, Any]] = []
    for idx, (w, wt) in enumerate(zip(words, weights, strict=False)):
        step = dur * (wt / w_sum)
        w_end = float(end_sec) if idx == len(words) - 1 else min(float(end_sec), cursor + step)
        result.append({"text": w, "word": w, "start": round(cursor, 3), "end": round(max(cursor + 0.05, w_end), 3)})
        cursor = w_end
    return result


def _group_words_into_chunks(
    clean_words: list[dict[str, Any]],
    *,
    max_words: int = 4,
    max_chars: int = 26,
) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for idx, w in enumerate(clean_words):
        # Break chunk if there is a natural pause > 0.55s before this word
        if cur and (w["start"] - cur[-1]["end"]) > 0.55:
            groups.append(cur)
            cur = []
        cur.append(w)
        txt = w["text"]
        char_len = sum(len(x["text"]) + 1 for x in cur)
        is_sentence_end = txt.endswith((".", "!", "?", "…"))
        is_pause_punct = txt.endswith((",", ";", ":")) and len(cur) >= 2
        if len(cur) >= max_words or char_len >= max_chars or is_sentence_end or is_pause_punct:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def _is_numeric_or_key_token(token: str) -> bool:
    return bool(re.search(r"\d|%|₺|\$|€", token))


def _build_ass_source_badge_events(
    source_badge: str,
    total_end_sec: float,
    play_res: tuple[int, int],
) -> list[str]:
    """Emit crisp ASS Layer-2 vector pill + text for top-left safe-zone fact-check badge."""
    badge_txt = re.sub(r"\s+", " ", (source_badge or "").strip())
    if not badge_txt:
        return []
    w, h = play_res
    sx = w / 1080.0
    sy = h / 1920.0
    bx = round(56 * sx)
    by = round(195 * sy)
    font_px = max(18, round(26 * sx))
    # Estimate clean pill width for proportional Segoe UI
    est_text_w = int(len(badge_txt) * font_px * 0.54)
    pill_w = max(round(180 * sx), est_text_w + round(58 * sx))
    pill_h = round(48 * sy)
    r = round(pill_h * 0.48)

    # Rounded rectangle vector path in ASS \p1 drawing syntax (origin at top-left of pill)
    # Bezier corner approx k = 0.552 * r
    k = round(r * 0.552)
    x0, y0, x1, y1 = 0, 0, pill_w, pill_h
    pill_path = (
        f"m {x0 + r} {y0} "
        f"l {x1 - r} {y0} "
        f"b {x1 - r + k} {y0} {x1} {y0 + r - k} {x1} {y0 + r} "
        f"l {x1} {y1 - r} "
        f"b {x1} {y1 - r + k} {x1 - r + k} {y1} {x1 - r} {y1} "
        f"l {x0 + r} {y1} "
        f"b {x0 + r - k} {y1} {x0} {y1 - r + k} {x0} {y1 - r} "
        f"l {x0} {y0 + r} "
        f"b {x0} {y0 + r - k} {x0 + r - k} {y0} {x0 + r} {y0}"
    )
    dot_r = max(4, round(6 * sx))
    dot_x = bx + round(20 * sx)
    dot_y = by + pill_h // 2
    dot_path = (
        f"m {dot_r} 0 "
        f"b {dot_r} {round(dot_r * 0.55)} {round(dot_r * 0.55)} {dot_r} 0 {dot_r} "
        f"b {-round(dot_r * 0.55)} {dot_r} {-dot_r} {round(dot_r * 0.55)} {-dot_r} 0 "
        f"b {-dot_r} {-round(dot_r * 0.55)} {-round(dot_r * 0.55)} {-dot_r} 0 {-dot_r} "
        f"b {round(dot_r * 0.55)} {-dot_r} {dot_r} {-round(dot_r * 0.55)} {dot_r} 0"
    )

    end_ts = _format_ts_ass(max(1.0, total_end_sec))
    pill_override = (
        f"{{\\an7\\pos({bx},{by})\\bord1.5\\shad0"
        f"\\1c&H18120D&\\1a&H38&\\3c&HFFFFFF&\\3a&HC8&\\p1}}{pill_path}{{\\p0}}"
    )
    dot_override = (
        f"{{\\an5\\pos({dot_x},{dot_y})\\bord0\\shad0"
        f"\\1c&H81B910&\\1a&H00&\\p1}}{dot_path}{{\\p0}}"
    )
    text_x = bx + round(36 * sx)
    text_y = by + round(pill_h * 0.50)
    text_override = f"{{\\an4\\pos({text_x},{text_y})}}{_escape_ass_text(badge_txt)}"

    return [
        f"Dialogue: 2,0:00:00.00,{end_ts},SourceBadgeBg,,0,0,0,,{pill_override}",
        f"Dialogue: 3,0:00:00.00,{end_ts},SourceBadgeBg,,0,0,0,,{dot_override}",
        f"Dialogue: 4,0:00:00.00,{end_ts},SourceBadgeText,,0,0,0,,{text_override}",
    ]


def build_viral_word_ass(
    word_timings: list[dict[str, Any]],
    out_ass: Path,
    style: str = "viral_pop_amber",
    play_res: tuple[int, int] = (1080, 1920),
    source_badge: str = "",
    *,
    max_words_per_chunk: int | None = None,
    brand_accent_hex: str | None = None,
) -> Path:
    """Generate a word-by-word animated ``.ass`` subtitle file with Turkish UTF-8 & safe-zone precision.

    Args:
        word_timings: List of ``{"word"|"text", "start", "end"}`` timing dicts.
        out_ass: Destination ``.ass`` file path (written atomically with UTF-8 BOM).
        style: One of ``viral_pop_amber``, ``cinema_warm_highlight``, ``modern_bold``, ``minimal_clean``.
        play_res: ``(width, height)`` script resolution, default ``(1080, 1920)``.
        source_badge: Optional fact-check source text (e.g. ``"Kaynak: NASA / BBC"``) anchored in top-left safe zone.
        max_words_per_chunk: Optional override for words per display chunk (defaults to style preset 3-5).
        brand_accent_hex: Optional ``#RRGGBB`` override for active-word pop color.
    """
    if style not in CAPTION_STYLES:
        raise ViralCaptionError(
            f"Bilinmeyen altyazı stili: {style!r}. Geçerli stiller: {', '.join(CAPTION_STYLES)}"
        )
    cfg = CAPTION_STYLES[style]
    w, h = int(play_res[0]), int(play_res[1])
    sx = w / 1080.0
    sy = h / 1920.0
    is_landscape = w > h

    font_size = max(24, round(cfg["font_size_1080"] * (h / 1080.0 if is_landscape else sx)))
    margin_v = round(92 * (h / 1080.0)) if is_landscape else round(cfg["margin_v_1920"] * sy)
    margin_l = round(110 * (w / 1920.0)) if is_landscape else round(cfg["margin_l_1080"] * sx)
    margin_r = round(110 * (w / 1920.0)) if is_landscape else round(cfg["margin_r_1080"] * sx)
    outline_px = round(cfg["outline"] * (h / 1080.0 if is_landscape else sx), 2)
    shadow_px = round(cfg["shadow"] * (h / 1080.0 if is_landscape else sx), 2)

    active_hex = (brand_accent_hex or cfg["active_hex"]).strip()
    alt_hex = cfg["accent_alt_hex"]
    inactive_ass = _hex_to_ass_bgr(cfg["inactive_hex"])
    active_ass = _hex_to_ass_bgr(active_hex)
    alt_ass = _hex_to_ass_bgr(alt_hex)
    outline_ass = _hex_to_ass_bgr(cfg["outline_hex"])
    back_ass = _hex_to_ass_bgr(cfg["back_hex"], cfg["back_alpha"])
    badge_font_px = max(18, round(25 * (h / 1080.0 if is_landscape else sx)))

    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"Title: Viral Factory Studio Captions ({style})",
        f"PlayResX: {w}",
        f"PlayResY: {h}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        (
            f"Style: ViralMain,{cfg['font_name']},{font_size},{inactive_ass},{active_ass},{outline_ass},{back_ass},"
            f"{cfg['bold']},0,0,0,100,100,{cfg['spacing']},0,{cfg['border_style']},{outline_px},{shadow_px},"
            f"2,{margin_l},{margin_r},{margin_v},162"
        ),
        (
            f"Style: SourceBadgeBg,Segoe UI,{badge_font_px},&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,&H00000000,"
            f"0,0,0,0,100,100,0,0,1,1,0,7,0,0,0,162"
        ),
        (
            f"Style: SourceBadgeText,Segoe UI,{badge_font_px},&H00F8FAFC,&H00F8FAFC,&H00090D14,&H00000000,"
            f"-1,0,0,0,100,100,0.4,0,1,0,0,4,0,0,0,162"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    clean_words = _normalize_word_timings(word_timings)
    max_w = int(max_words_per_chunk) if max_words_per_chunk is not None else int(cfg["max_words"])
    groups = _group_words_into_chunks(clean_words, max_words=max_w, max_chars=int(cfg["max_chars"]))

    events: list[str] = []
    scale_pct = int(cfg["active_scale"])
    use_upper = bool(cfg["uppercase"])
    active_c_tag = active_ass[2:]  # strip &H? Keep &H00BBGGRR -> strip leading &H -> actually ASS \c takes &HBBGGRR&
    inactive_c_tag = inactive_ass[4:]  # BBGGRR
    inactive_c_rgb = inactive_c_tag    # BBGGRR
    active_c_rgb = active_ass[4:]      # BBGGRR
    alt_c_rgb = alt_ass[4:]            # BBGGRR

    max_end_sec = 0.0
    for grp in groups:
        for active_idx, aw in enumerate(grp):
            s_t = float(aw["start"])
            e_t = float(aw["end"])
            if active_idx + 1 < len(grp):
                next_s = float(grp[active_idx + 1]["start"])
                if next_s > e_t and (next_s - e_t) < 0.40:
                    e_t = next_s
            if e_t <= s_t:
                e_t = s_t + 0.08
            max_end_sec = max(max_end_sec, e_t)

            parts: list[str] = []
            for idx_w, w_obj in enumerate(grp):
                raw_tok = w_obj["text"]
                tok = _escape_ass_text(_tr_upper(raw_tok) if use_upper else raw_tok)
                if idx_w == active_idx:
                    col = alt_c_rgb if (style == "modern_bold" and _is_numeric_or_key_token(raw_tok)) else active_c_rgb
                    # Crisp pop-in with exact requested active scale tag (\fscx108\fscy108 for viral_pop_amber)
                    if style == "minimal_clean":
                        parts.append(f"{{\\c&H{col}&\\b1}}{tok}{{\\c&H{inactive_c_rgb}&\\b0}}")
                    else:
                        parts.append(
                            f"{{\\c&H{col}&\\fscx{scale_pct}\\fscy{scale_pct}}}{tok}"
                            f"{{\\c&H{inactive_c_rgb}&\\fscx100\\fscy100}}"
                        )
                else:
                    parts.append(tok)

            plain_len = sum(len(x["text"]) + 1 for x in grp)
            if len(parts) >= 3 and plain_len > 17:
                mid = (len(parts) + 1) // 2
                line_text = " ".join(parts[:mid]) + r"\N" + " ".join(parts[mid:])
            else:
                line_text = " ".join(parts)

            events.append(
                f"Dialogue: 0,{_format_ts_ass(s_t)},{_format_ts_ass(e_t)},ViralMain,,0,0,0,,{line_text}"
            )

    if source_badge and source_badge.strip():
        events.extend(_build_ass_source_badge_events(source_badge, max(2.0, max_end_sec + 0.5), (w, h)))

    out_path = Path(out_ass).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.stem}.{os.getpid()}.tmp.ass")
    tmp_path.write_text("\n".join(header + events) + "\n", encoding="utf-8-sig")
    os.replace(tmp_path, out_path)
    return out_path


def export_srt_from_word_timings(
    word_timings: list[dict[str, Any]],
    out_srt: Path,
    *,
    max_words_per_chunk: int = 4,
    max_chars_per_chunk: int = 28,
) -> Path:
    """Export clean UTF-8 ``.srt`` cues grouped consistently with viral word chunks."""
    clean_words = _normalize_word_timings(word_timings)
    groups = _group_words_into_chunks(clean_words, max_words=max_words_per_chunk, max_chars=max_chars_per_chunk)

    lines: list[str] = []
    for idx, grp in enumerate(groups, start=1):
        s_t = float(grp[0]["start"])
        e_t = max(s_t + 0.12, float(grp[-1]["end"]))
        text = " ".join(w["text"] for w in grp)
        lines.append(str(idx))
        lines.append(f"{_format_ts_srt(s_t)} --> {_format_ts_srt(e_t)}")
        lines.append(text)
        lines.append("")

    out_path = Path(out_srt).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.stem}.{os.getpid()}.tmp.srt")
    tmp_path.write_text("\n".join(lines), encoding="utf-8")
    os.replace(tmp_path, out_path)
    return out_path


def render_source_badge_png(
    source_badge: str,
    out_png: Path,
    *,
    play_res: tuple[int, int] = (1080, 1920),
) -> Path:
    """Render an anti-aliased RGBA Fact-Check Source Badge pill PNG for FFmpeg overlay."""
    badge_txt = re.sub(r"\s+", " ", (source_badge or "").strip())
    w, h = int(play_res[0]), int(play_res[1])
    sx = w / 1080.0
    sy = h / 1920.0
    scale = (h / 1080.0) if w > h else sx

    font = _load_badge_font(round(25 * scale), bold=True)
    # Supersample 2x for ultra-crisp rounded borders & anti-aliased dot
    ss = 2
    font_ss = _load_badge_font(round(25 * scale * ss), bold=True)
    probe_img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    pdraw = ImageDraw.Draw(probe_img)
    bb = pdraw.textbbox((0, 0), badge_txt, font=font_ss)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]

    pad_x = round(24 * scale * ss)
    dot_d = round(12 * scale * ss)
    dot_gap = round(12 * scale * ss)
    pad_y = round(13 * scale * ss)
    pill_w = pad_x + dot_d + dot_gap + tw + pad_x
    pill_h = max(round(48 * scale * ss), th + pad_y * 2)

    img = Image.new("RGBA", (pill_w + 16, pill_h + 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    ox, oy = 8, 8
    radius = pill_h // 2

    # Semi-transparent dark glass pill with subtle crisp border
    draw.rounded_rectangle(
        [ox, oy, ox + pill_w, oy + pill_h],
        radius=radius,
        fill=(11, 15, 24, 196),
        outline=(255, 255, 255, 58),
        width=max(2, round(1.5 * scale * ss)),
    )
    # Verified emerald indicator dot
    dx0 = ox + pad_x
    dy0 = oy + (pill_h - dot_d) // 2
    draw.ellipse([dx0, dy0, dx0 + dot_d, dy0 + dot_d], fill=(16, 185, 129, 255))

    # Crisp Turkish UTF-8 badge label
    tx = dx0 + dot_d + dot_gap - bb[0]
    ty = oy + (pill_h - th) // 2 - bb[1]
    draw.text((tx, ty), badge_txt, font=font_ss, fill=(248, 250, 252, 245))

    final = img.resize((img.width // ss, img.height // ss), Image.Resampling.LANCZOS)
    out_path = Path(out_png).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.stem}.{os.getpid()}.tmp.png")
    final.save(str(tmp_path), "PNG")
    os.replace(tmp_path, out_path)
    return out_path


def burn_viral_captions_and_badge(
    video_path: Path,
    out_mp4: Path,
    *,
    ass_path: Path | None = None,
    word_timings: list[dict[str, Any]] | None = None,
    style: str = "viral_pop_amber",
    source_badge: str = "",
    play_res: tuple[int, int] = (1080, 1920),
    ffmpeg_bin: Path | None = None,
    crf: int = 18,
    preset: str = "medium",
    timeout_sec: float = 180.0,
) -> dict[str, Any]:
    """Burn animated word-by-word ``.ass`` captions and/or top-left safe-zone Fact-Check Source Badge into MP4."""
    exe = _resolve_ffmpeg(ffmpeg_bin)
    src = Path(video_path).resolve()
    if not src.is_file():
        raise ViralCaptionError(f"Girdi videosu bulunamadı: {src}")

    out_path = Path(out_mp4).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_path.with_name(f"{out_path.stem}.{os.getpid()}.tmp.mp4")

    with tempfile.TemporaryDirectory(prefix="vf_vcap_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        active_ass: Path | None = Path(ass_path).resolve() if ass_path is not None else None
        embed_badge_in_png = bool(source_badge and source_badge.strip())

        if active_ass is None and word_timings:
            # Render captions into temp ASS (source badge rendered via crisp anti-aliased PNG overlay below)
            active_ass = build_viral_word_ass(
                word_timings,
                tmp_root / "viral_captions.ass",
                style=style,
                play_res=play_res,
                source_badge="",
            )
        elif active_ass is not None and not active_ass.is_file():
            raise ViralCaptionError(f"ASS altyazı dosyası bulunamadı: {active_ass}")
        elif active_ass is not None and embed_badge_in_png:
            # Avoid duplicate badge if the provided ASS already contains SourceBadgeText
            try:
                if "SourceBadgeText" in active_ass.read_text(encoding="utf-8", errors="ignore"):
                    embed_badge_in_png = False
            except OSError:
                pass

        cmd: list[str] = [str(exe), "-hide_banner", "-y", "-i", str(src)]
        filter_complex_parts: list[str] = []

        if embed_badge_in_png:
            badge_png = render_source_badge_png(source_badge, tmp_root / "source_badge.png", play_res=play_res)
            cmd.extend(["-i", str(badge_png)])
            w, h = play_res
            bx = round(56 * (w / 1080.0))
            by = round(195 * (h / 1920.0))
            if active_ass is not None:
                esc = _escape_ffmpeg_filter_path(active_ass)
                filter_complex_parts.append(f"[0:v]ass='{esc}'[vcap]")
                filter_complex_parts.append(f"[vcap][1:v]overlay={bx}:{by}:shortest=1[vout]")
            else:
                filter_complex_parts.append(f"[0:v][1:v]overlay={bx}:{by}:shortest=1[vout]")
            cmd.extend(["-filter_complex", ";".join(filter_complex_parts), "-map", "[vout]", "-map", "0:a?"])
        elif active_ass is not None:
            esc = _escape_ffmpeg_filter_path(active_ass)
            cmd.extend(["-vf", f"ass='{esc}'", "-map", "0:v:0", "-map", "0:a?"])
        else:
            cmd.extend(["-map", "0:v:0", "-map", "0:a?"])

        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                preset,
                "-crf",
                str(crf),
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(tmp_mp4),
            ]
        )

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
        if proc.returncode != 0 or not tmp_mp4.is_file() or tmp_mp4.stat().st_size == 0:
            tmp_mp4.unlink(missing_ok=True)
            raise ViralCaptionError(f"FFmpeg altyazı/rozet yakma başarısız: {proc.stderr[-500:]}")

    os.replace(tmp_mp4, out_path)
    return {
        "output_path": str(out_path),
        "sha256": sha256_file(out_path),
        "size_bytes": out_path.stat().st_size,
        "style": style,
        "source_badge": source_badge.strip(),
        "burned_ass": str(active_ass) if ass_path else "generated_inline",
    }
