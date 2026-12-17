"""Local offline faster-whisper ASR, WER/CER evaluation, and safe-zone SRT/VTT subtitle generator (VID-05).

Design guarantees:
- Checks local HuggingFace cache (``Systran/faster-whisper-small``, then ``faster-whisper-large-v3-turbo``)
  with ``local_files_only=True`` first so no unexpected internet downloads ever occur.
- Extracts real Whisper segment timestamps; NEVER fabricates fake word-level timestamps when only segments exist.
- Computes standard Levenshtein Word Error Rate (WER) and Character Error Rate (CER) with full Turkish UTF-8 support.
- Generates 9:16 portrait safe-zone compliant SRT and WebVTT files (<= 34 chars/line, <= 2 lines/cue).
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from vf_core.config import get_settings
from vf_core.security import sha256_file


class ASRError(RuntimeError):
    """Raised when local ASR execution fails."""


class ASRUnavailableError(ASRError):
    """Raised when faster-whisper or its local cached model is unavailable offline."""


@dataclass
class ASRWord:
    start: float
    end: float
    word: str
    probability: float | None = None


@dataclass
class ASRSegment:
    id: int
    start: float
    end: float
    text: str
    avg_logprob: float | None = None
    no_speech_prob: float | None = None
    words: list[ASRWord] | None = None  # Explicitly None unless real word_timestamps were produced


@dataclass
class SubtitleCue:
    index: int
    start_sec: float
    end_sec: float
    lines: list[str]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@dataclass
class ASRResult:
    source: str  # "faster_whisper_local" or "storyboard_beats"
    model_used: str
    language: str | None
    language_probability: float | None
    transcript: str
    segments: list[ASRSegment]
    word_timestamps_available: bool
    wer: float | None
    cer: float | None
    srt_path: Path | None
    srt_sha256: str | None
    vtt_path: Path | None
    vtt_sha256: str | None
    report_path: Path | None
    cue_count: int
    extra: dict[str, Any] = field(default_factory=dict)


_LOCAL_MODEL_CANDIDATES = (
    "models--Systran--faster-whisper-small",
    "models--Systran--faster-whisper-base",
    "models--Systran--faster-whisper-medium",
    "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo",
)


def _hf_cache_hub_dir() -> Path:
    vf_hf = os.environ.get("VF_HF_CACHE_DIR")
    if vf_hf:
        return Path(vf_hf) / "hub"
    hf_home = os.environ.get("HF_HOME")
    if hf_home:
        return Path(hf_home) / "hub"
    hf_hub_cache = os.environ.get("HUGGINGFACE_HUB_CACHE")
    if hf_hub_cache:
        return Path(hf_hub_cache)
    return Path.home() / ".cache" / "huggingface" / "hub"


def resolve_local_whisper_model(preferred: str | None = None) -> tuple[str, Path] | None:
    """Locate a cached local CTranslate2 faster-whisper snapshot directory without network access."""
    if preferred:
        p = Path(preferred)
        if p.is_dir() and (p / "model.bin").is_file():
            return (p.name, p)

    # Check portable studio isolated whisper caches first (VF_MODELS_DIR/whisper, data/models/whisper & runtime/whisper)
    whisper_roots: list[Path] = []
    if os.environ.get("VF_MODELS_DIR"):
        whisper_roots.append(Path(os.environ["VF_MODELS_DIR"]) / "whisper")
    whisper_roots.extend(
        [
            get_settings().app_root / "data" / "models" / "whisper",
            get_settings().app_root / "runtime" / "whisper",
        ]
    )
    for local_whisper_root in whisper_roots:
        if local_whisper_root.is_dir():
            for sub in sorted(local_whisper_root.iterdir()):
                if sub.is_dir() and (sub / "model.bin").is_file() and (sub / "config.json").is_file():
                    return (f"local/{sub.name}", sub)
                snaps = sub / "snapshots"
                if snaps.is_dir():
                    for snap in sorted(snaps.iterdir(), reverse=True):
                        if snap.is_dir() and (snap / "model.bin").is_file() and (snap / "config.json").is_file():
                            readable_name = sub.name.removeprefix("models--").replace("--", "/")
                            return (readable_name, snap)

    hub = _hf_cache_hub_dir()
    if not hub.is_dir():
        return None

    candidates = list(_LOCAL_MODEL_CANDIDATES)
    if preferred:
        norm = preferred.replace("/", "--")
        pref_dir = f"models--{norm}" if not norm.startswith("models--") else norm
        candidates = [pref_dir] + [c for c in candidates if c != pref_dir]

    for repo_folder in candidates:
        snaps_dir = hub / repo_folder / "snapshots"
        if not snaps_dir.is_dir():
            continue
        for snap in sorted(snaps_dir.iterdir(), reverse=True):
            if snap.is_dir() and (snap / "model.bin").is_file() and (snap / "config.json").is_file():
                readable_name = repo_folder.removeprefix("models--").replace("--", "/")
                return (readable_name, snap)
    return None


def _tr_upper(text: str) -> str:
    """Turkish-aware uppercase so 'i' becomes 'İ' and 'ı' becomes 'I'."""
    return (text or "").replace("i", "İ").replace("ı", "I").upper()


def _tr_lower(text: str) -> str:
    """Turkish-aware lowercase so 'İ' becomes 'i' and 'I' becomes 'ı'."""
    return (text or "").replace("İ", "i").replace("I", "ı").lower()


def _normalize_for_eval_raw(text: str) -> str:
    """Basic Unicode NFC + Turkish lowercase + punctuation strip (no number expansion)."""
    nfc = unicodedata.normalize("NFC", text or "")
    lowered = _tr_lower(nfc).replace("â", "a").replace("î", "i").replace("û", "u")
    # Remove apostrophe inside Turkish suffixed proper nouns (e.g., "deniz'in" -> "denizin")
    lowered = re.sub(r"(?<=\w)['’](?=\w)", "", lowered, flags=re.UNICODE)
    cleaned = re.sub(r"[^\w\s]", " ", lowered, flags=re.UNICODE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _normalize_for_eval(text: str) -> str:
    """Turkish-aware evaluation normalization expanding digits/times/percentages/units identically on ref & hyp."""
    raw = unicodedata.normalize("NFC", text or "")
    # Normalize Whisper decimal dot in frequencies (e.g. "104.7" -> "104,7") and digit+apostrophe suffixes ("23.20'yi" -> "23:20 yi")
    pre = re.sub(r"\b(\d{1,2})[:\.](\d{2})['’]([a-zçğıöşü]+)\b", r"\1:\2 \3", raw, flags=re.IGNORECASE | re.UNICODE)
    pre = re.sub(r"\b(\d{3,})\.(\d)\b", r"\1,\2", pre)
    pre = re.sub(r"\b(\d+)-(\d+)\b", r"\1 \2", pre)
    try:
        from services.voice.turkish_norm import normalize_turkish_for_tts

        expanded = normalize_turkish_for_tts(pre, preserve_sentence_punctuation=False).normalized
    except Exception:
        expanded = pre
    return _normalize_for_eval_raw(expanded)


def _levenshtein(seq_a: list[str] | str, seq_b: list[str] | str) -> int:
    n, m = len(seq_a), len(seq_b)
    if n == 0:
        return m
    if m == 0:
        return n
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        curr = [i] + [0] * m
        ai = seq_a[i - 1]
        for j in range(1, m + 1):
            cost = 0 if ai == seq_b[j - 1] else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[m]


def compute_wer_raw(reference: str, hypothesis: str) -> float:
    """Raw Word Error Rate without digit/unit expansion."""
    ref_words = _normalize_for_eval_raw(reference).split()
    hyp_words = _normalize_for_eval_raw(hypothesis).split()
    if not ref_words:
        return 0.0 if not hyp_words else 1.0
    dist = _levenshtein(ref_words, hyp_words)
    return round(dist / float(len(ref_words)), 4)


def compute_wer(reference: str, hypothesis: str) -> float:
    """Compute Turkish-normalized Word Error Rate (0.0 = exact match)."""
    ref_words = _normalize_for_eval(reference).split()
    hyp_words = _normalize_for_eval(hypothesis).split()
    if not ref_words:
        return 0.0 if not hyp_words else 1.0
    dist = _levenshtein(ref_words, hyp_words)
    return round(dist / float(len(ref_words)), 4)


def compute_cer(reference: str, hypothesis: str) -> float:
    """Compute Turkish-normalized Character Error Rate."""
    ref_chars = _normalize_for_eval(reference).replace(" ", "")
    hyp_chars = _normalize_for_eval(hypothesis).replace(" ", "")
    if not ref_chars:
        return 0.0 if not hyp_chars else 1.0
    dist = _levenshtein(ref_chars, hyp_chars)
    return round(dist / float(len(ref_chars)), 4)


def _wrap_subtitle_lines(text: str, *, max_chars_per_line: int = 34, max_lines: int = 2) -> list[list[str]]:
    """Split text cleanly into safe-zone chunks of at most ``max_lines`` lines x ``max_chars_per_line``."""
    words = re.sub(r"\s+", " ", text or "").strip().split()
    if not words:
        return []

    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        if len(cur) + 1 + len(w) <= max_chars_per_line:
            cur = f"{cur} {w}"
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)

    # Group into cues of up to max_lines
    chunks: list[list[str]] = []
    for i in range(0, len(lines), max_lines):
        chunks.append(lines[i : i + max_lines])
    return chunks


def _format_ts_srt(sec: float) -> str:
    sec = max(0.0, sec)
    ms_total = round(sec * 1000.0)
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"


def _format_ts_vtt(sec: float) -> str:
    return _format_ts_srt(sec).replace(",", ".")


def build_safe_subtitle_cues(
    segments: list[ASRSegment],
    *,
    max_chars_per_line: int = 34,
    max_lines: int = 2,
) -> list[SubtitleCue]:
    """Convert real timestamped segments into monotonic, non-overlapping 9:16 safe-zone cues."""
    cues: list[SubtitleCue] = []
    last_end = 0.0
    idx = 1

    for seg in segments:
        chunks = _wrap_subtitle_lines(seg.text, max_chars_per_line=max_chars_per_line, max_lines=max_lines)
        if not chunks:
            continue
        seg_start = max(last_end, float(seg.start))
        seg_end = max(seg_start + 0.25, float(seg.end))
        span = seg_end - seg_start
        total_chars = sum(sum(len(line) for line in ch) for ch in chunks) or 1

        cursor = seg_start
        for ch_i, chunk_lines in enumerate(chunks):
            ch_chars = sum(len(line) for line in chunk_lines) or 1
            if ch_i == len(chunks) - 1:
                cue_end = seg_end
            else:
                cue_end = min(seg_end - 0.1, cursor + max(0.25, span * (ch_chars / total_chars)))
            cues.append(
                SubtitleCue(
                    index=idx,
                    start_sec=round(cursor, 3),
                    end_sec=round(max(cursor + 0.15, cue_end), 3),
                    lines=chunk_lines,
                )
            )
            last_end = cues[-1].end_sec
            cursor = last_end
            idx += 1

    return cues


def export_srt_and_vtt(
    cues: list[SubtitleCue],
    out_dir: Path,
    *,
    stem: str = "subtitles",
) -> tuple[Path, Path]:
    """Atomically write UTF-8 SRT and WebVTT files."""
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    srt_lines: list[str] = []
    vtt_lines: list[str] = ["WEBVTT", ""]

    for cue in cues:
        srt_lines.append(str(cue.index))
        srt_lines.append(f"{_format_ts_srt(cue.start_sec)} --> {_format_ts_srt(cue.end_sec)}")
        srt_lines.extend(cue.lines)
        srt_lines.append("")

        vtt_lines.append(f"{_format_ts_vtt(cue.start_sec)} --> {_format_ts_vtt(cue.end_sec)}")
        vtt_lines.extend(cue.lines)
        vtt_lines.append("")

    srt_path = out_dir / f"{stem}.srt"
    vtt_path = out_dir / f"{stem}.vtt"
    tmp_srt = out_dir / f"{stem}.tmp.srt"
    tmp_vtt = out_dir / f"{stem}.tmp.vtt"

    tmp_srt.write_text("\n".join(srt_lines), encoding="utf-8")
    os.replace(tmp_srt, srt_path)

    tmp_vtt.write_text("\n".join(vtt_lines), encoding="utf-8")
    os.replace(tmp_vtt, vtt_path)
    return srt_path, vtt_path


def _format_ts_ass(sec: float) -> str:
    sec = max(0.0, sec)
    cs_total = round(sec * 100.0)
    hours, rem = divmod(cs_total, 360_000)
    minutes, rem = divmod(rem, 6_000)
    seconds, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{cs:02d}"


def _escape_ass(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def export_styled_ass(
    word_timings: list[dict[str, Any]],
    out_path: Path,
    *,
    play_res_x: int = 1080,
    play_res_y: int = 1920,
    font_name: str = "Segoe UI",
    font_size: int = 68,
    max_words_per_cue: int = 3,
    margin_v: int = 435,
    margin_l: int = 92,
    margin_r: int = 148,
) -> Path:
    """Generate 9:16 safe-zone high-contrast Turkish burn-in ASS subtitles with active-word gold highlight.

    Each spoken word highlights smoothly in warm amber-gold (`&H0026C8FF`) while surrounding cue words
    remain crisp white (`&H00FFFFFF`) with thick dark outline (`&H000A0D14`, border=5) for instant mobile readability.
    """
    out_path = Path(out_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {play_res_x}",
        f"PlayResY: {play_res_y}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: StoryCaption,{font_name},{font_size},&H00FFFFFF,&H0026C8FF,&H000A0D14,&H80000000,-1,0,0,0,100,100,0.5,0,1,5.5,2.5,2,{margin_l},{margin_r},{margin_v},162",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    clean_words = [
        w for w in word_timings
        if str(w.get("text", "")).strip() and float(w.get("end", 0)) > float(w.get("start", 0))
    ]
    events: list[str] = []

    # Group into fast viral 2-3 word display chunks (respecting sentence punctuation breaks)
    groups: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for w in clean_words:
        cur.append(w)
        txt = str(w["text"]).strip()
        char_len = sum(len(str(x["text"]).strip()) + 1 for x in cur)
        if len(cur) >= max_words_per_cue or char_len >= 22 or txt.endswith((".", "!", "?", "…")):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)

    for grp in groups:
        # Emit crisp per-word active highlight slices so the active spoken word pops in warm gold
        for active_idx, aw in enumerate(grp):
            s_t = float(aw["start"])
            e_t = float(aw["end"])
            if active_idx + 1 < len(grp):
                next_s = float(grp[active_idx + 1]["start"])
                if next_s > e_t and next_s - e_t < 0.35:
                    e_t = next_s
            if e_t <= s_t:
                e_t = s_t + 0.08
            parts: list[str] = []
            for idx_w, w in enumerate(grp):
                tok = _escape_ass(_tr_upper(str(w["text"]).strip()))
                if idx_w == active_idx:
                    parts.append(r"{\c&H0026C8FF&\fscx106\fscy106}" + tok + r"{\c&H00FFFFFF&\fscx100\fscy100}")
                else:
                    parts.append(tok)
            # Split cleanly into 2 balanced lines if >= 2 words and long
            joined_plain = " ".join(str(w["text"]).strip() for w in grp)
            if len(parts) >= 2 and len(joined_plain) > 15:
                mid = (len(parts) + 1) // 2
                line_text = " ".join(parts[:mid]) + r"\N" + " ".join(parts[mid:])
            else:
                line_text = " ".join(parts)
            events.append(
                f"Dialogue: 0,{_format_ts_ass(s_t)},{_format_ts_ass(e_t)},StoryCaption,,0,0,0,,{line_text}"
            )

    tmp_ass = out_path.with_suffix(".tmp.ass")
    tmp_ass.write_text("\n".join(header + events) + "\n", encoding="utf-8-sig")
    os.replace(tmp_ass, out_path)
    return out_path


def _try_lemonade_whisper_transcribe(
    audio_path: Path,
    out_dir: Path,
    *,
    reference_script: str | None = None,
    language: str | None = None,
    max_chars_per_line: int = 34,
) -> ASRResult | None:
    """Use local Lemonade `Whisper-Large-v3-Turbo` as primary ASR when online and downloaded."""
    import subprocess
    import tempfile

    try:
        from services.model_router.lemonade_client import LemonadeClient, LemonadeError

        client = LemonadeClient()
        models = client.list_models(show_all=False)
        whisper_id = get_settings().lemonade_whisper_model or "Whisper-Large-v3-Turbo"
        if not any(m.downloaded and m.id.lower() == whisper_id.lower() for m in models):
            return None

        ffmpeg_bin = get_settings().resolved_ffmpeg_bin
        with tempfile.TemporaryDirectory(prefix="vf_lem_asr_") as tmp_d:
            wav16 = Path(tmp_d) / "asr_16k.wav"
            dec = subprocess.run(
                [str(ffmpeg_bin), "-y", "-hide_banner", "-loglevel", "error", "-i", str(audio_path), "-vn", "-ac", "1", "-ar", "16000", str(wav16)],
                capture_output=True,
                text=True,
                check=False,
            )
            if dec.returncode != 0 or not wav16.is_file():
                return None
            res = client.transcribe_audio(wav16, model=whisper_id, language=(language or "tr"))
    except (ImportError, Exception):
        return None

    segments: list[ASRSegment] = []
    raw_segs = res.get("segments") or []
    for idx, seg in enumerate(raw_segs):
        if not isinstance(seg, dict):
            continue
        txt = re.sub(r"\s+", " ", str(seg.get("text") or "")).strip()
        if not txt:
            continue
        segments.append(
            ASRSegment(
                id=int(seg.get("id", idx)),
                start=round(float(seg.get("start", 0.0)), 3),
                end=round(max(float(seg.get("end", 0.5)), float(seg.get("start", 0.0)) + 0.15), 3),
                text=txt,
                words=None,
            )
        )

    transcript = str(res.get("text") or "").strip() or " ".join(s.text for s in segments).strip()
    if not segments and transcript:
        dur_hint = float((res.get("raw") or {}).get("duration") or 3.0)
        segments.append(ASRSegment(id=0, start=0.0, end=round(max(0.5, dur_hint), 3), text=transcript, words=None))

    if not transcript and not segments:
        return None

    wer = compute_wer(reference_script, transcript) if reference_script else None
    cer = compute_cer(reference_script, transcript) if reference_script else None
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cues = build_safe_subtitle_cues(segments, max_chars_per_line=max_chars_per_line, max_lines=2)
    srt_path, vtt_path = export_srt_and_vtt(cues, out_dir)
    detected_lang = str(res.get("language") or language or "tr")
    detected_prob = (
        round(float(res["language_probability"]), 4)
        if res.get("language_probability") is not None
        else None
    )

    report_path = out_dir / "asr_report.json"
    report_payload: dict[str, Any] = {
        "source": "lemonade_whisper",
        "model_used": str(res.get("model_id") or "Whisper-Large-v3-Turbo"),
        "language": detected_lang,
        "language_probability": detected_prob,
        "word_timestamps_available": False,
        "transcript": transcript,
        "wer": wer,
        "cer": cer,
        "cue_count": len(cues),
        "segments": [asdict(s) for s in segments],
    }
    tmp_rep = out_dir / "asr_report.tmp.json"
    tmp_rep.write_text(json.dumps(report_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_rep, report_path)

    return ASRResult(
        source="lemonade_whisper",
        model_used=str(res.get("model_id") or "Whisper-Large-v3-Turbo"),
        language=detected_lang,
        language_probability=detected_prob,
        transcript=transcript,
        segments=segments,
        word_timestamps_available=False,
        wer=wer,
        cer=cer,
        srt_path=srt_path,
        srt_sha256=sha256_file(srt_path),
        vtt_path=vtt_path,
        vtt_sha256=sha256_file(vtt_path),
        report_path=report_path,
        cue_count=len(cues),
    )


def transcribe_audio(
    audio_path: Path,
    out_dir: Path,
    *,
    reference_script: str | None = None,
    language: str | None = None,
    model_name_or_path: str | None = None,
    device: str = "cpu",
    compute_type: str = "int8",
    word_timestamps: bool = False,
    allow_download: bool = False,
    max_chars_per_line: int = 34,
) -> ASRResult:
    """Transcribe a narration WAV locally (Lemonade Whisper-Large-v3-Turbo primary, faster-whisper fallback)."""
    audio_path = Path(audio_path).resolve()
    if not audio_path.is_file():
        raise ASRError(f"Audio file not found for ASR: {audio_path}")

    if not word_timestamps and (model_name_or_path is None or "large-v3-turbo" in str(model_name_or_path).lower()):
        lem_res = _try_lemonade_whisper_transcribe(
            audio_path,
            out_dir,
            reference_script=reference_script,
            language=language,
            max_chars_per_line=max_chars_per_line,
        )
        if lem_res is not None:
            return lem_res

    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ASRUnavailableError(
            "faster-whisper is not installed in the active Python environment"
        ) from exc

    resolved = resolve_local_whisper_model(model_name_or_path)
    if resolved is not None:
        model_label, snapshot_path = resolved
        model_arg = str(snapshot_path)
        local_only = True
    elif allow_download:
        model_label = model_name_or_path or "Systran/faster-whisper-small"
        model_arg = model_label
        local_only = False
    else:
        raise ASRUnavailableError(
            "No local cached faster-whisper model found (checked Systran/faster-whisper-small in HF cache) "
            "and allow_download=False."
        )

    try:
        import subprocess
        import tempfile
        import soundfile as sf

        # Decode cleanly to 16 kHz mono float32 via bundled FFmpeg to avoid PyAV version incompatibilities
        ffmpeg_bin = get_settings().resolved_ffmpeg_bin
        with tempfile.TemporaryDirectory(prefix="vf_asr_") as tmp_d:
            wav16 = Path(tmp_d) / "asr_16k.wav"
            dec = subprocess.run(
                [str(ffmpeg_bin), "-y", "-hide_banner", "-loglevel", "error", "-i", str(audio_path), "-vn", "-ac", "1", "-ar", "16000", str(wav16)],
                capture_output=True,
                text=True,
                check=False,
            )
            if dec.returncode != 0 or not wav16.is_file():
                raise ASRError(f"FFmpeg 16kHz decode failed for ASR: {dec.stderr[-300:]}")
            audio_np, _sr = sf.read(str(wav16), dtype="float32")
            if getattr(audio_np, "ndim", 1) > 1:
                audio_np = audio_np.mean(axis=1)

        model = WhisperModel(
            model_arg,
            device=device,
            compute_type=compute_type,
            local_files_only=local_only,
        )
        segments_iter, info = model.transcribe(
            audio_np,
            language=language,
            beam_size=5,
            vad_filter=True,
            word_timestamps=word_timestamps,
        )
        segments: list[ASRSegment] = []
        any_real_words = False
        for seg in segments_iter:
            real_words: list[ASRWord] | None = None
            if word_timestamps and getattr(seg, "words", None):
                real_words = [
                    ASRWord(
                        start=round(float(w.start), 3),
                        end=round(float(w.end), 3),
                        word=str(w.word),
                        probability=round(float(w.probability), 4) if getattr(w, "probability", None) is not None else None,
                    )
                    for w in seg.words
                ]
                if real_words:
                    any_real_words = True

            cleaned_text = re.sub(r"\s+", " ", str(seg.text or "")).strip()
            if not cleaned_text:
                continue
            segments.append(
                ASRSegment(
                    id=int(seg.id),
                    start=round(float(seg.start), 3),
                    end=round(float(seg.end), 3),
                    text=cleaned_text,
                    avg_logprob=round(float(seg.avg_logprob), 4) if getattr(seg, "avg_logprob", None) is not None else None,
                    no_speech_prob=round(float(seg.no_speech_prob), 4) if getattr(seg, "no_speech_prob", None) is not None else None,
                    words=real_words,
                )
            )
    except ASRUnavailableError:
        raise
    except Exception as exc:
        raise ASRError(f"faster-whisper transcription failed: {exc}") from exc

    transcript = " ".join(s.text for s in segments).strip()
    wer = compute_wer(reference_script, transcript) if reference_script else None
    cer = compute_cer(reference_script, transcript) if reference_script else None

    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cues = build_safe_subtitle_cues(segments, max_chars_per_line=max_chars_per_line, max_lines=2)
    srt_path, vtt_path = export_srt_and_vtt(cues, out_dir)

    detected_lang_raw = getattr(info, "language", language)
    detected_lang: str | None = str(detected_lang_raw) if detected_lang_raw else None
    raw_prob = getattr(info, "language_probability", None)
    detected_prob: float | None = round(float(raw_prob), 4) if raw_prob is not None else None

    report_path = out_dir / "asr_report.json"
    report_payload: dict[str, Any] = {
        "source": "faster_whisper_local",
        "model_used": model_label,
        "device": device,
        "compute_type": compute_type,
        "language": detected_lang,
        "language_probability": detected_prob,
        "word_timestamps_available": any_real_words,
        "transcript": transcript,
        "wer": wer,
        "cer": cer,
        "cue_count": len(cues),
        "segments": [asdict(s) for s in segments],
    }
    tmp_rep = out_dir / "asr_report.tmp.json"
    tmp_rep.write_text(json.dumps(report_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_rep, report_path)

    return ASRResult(
        source="faster_whisper_local",
        model_used=model_label,
        language=detected_lang,
        language_probability=detected_prob,
        transcript=transcript,
        segments=segments,
        word_timestamps_available=any_real_words,
        wer=wer,
        cer=cer,
        srt_path=srt_path,
        srt_sha256=sha256_file(srt_path),
        vtt_path=vtt_path,
        vtt_sha256=sha256_file(vtt_path),
        report_path=report_path,
        cue_count=len(cues),
    )


def generate_subtitles_from_beats(
    beats: list[dict[str, Any]],
    out_dir: Path,
    *,
    fps: int = 30,
    max_chars_per_line: int = 34,
) -> ASRResult:
    """Build safe-zone SRT/VTT captions from non-verbal storyboard beats (explicitly labeled non-ASR)."""
    segments: list[ASRSegment] = []
    for idx, beat in enumerate(beats, start=1):
        sf = int(beat.get("start_frame", 1))
        ef = int(beat.get("end_frame", sf + fps * 3))
        text = str(beat.get("caption") or beat.get("label") or "").strip()
        if not text:
            continue
        segments.append(
            ASRSegment(
                id=idx,
                start=round((sf - 1) / float(max(1, fps)), 3),
                end=round(ef / float(max(1, fps)), 3),
                text=text,
                words=None,
            )
        )

    cues = build_safe_subtitle_cues(segments, max_chars_per_line=max_chars_per_line, max_lines=2)
    srt_path, vtt_path = export_srt_and_vtt(cues, out_dir)
    return ASRResult(
        source="storyboard_beats",
        model_used="none",
        language=None,
        language_probability=None,
        transcript=" ".join(s.text for s in segments),
        segments=segments,
        word_timestamps_available=False,
        wer=None,
        cer=None,
        srt_path=srt_path,
        srt_sha256=sha256_file(srt_path),
        vtt_path=vtt_path,
        vtt_sha256=sha256_file(vtt_path),
        report_path=None,
        cue_count=len(cues),
    )
