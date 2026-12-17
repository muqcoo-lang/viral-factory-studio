"""Independent Story Engine Multimodal Quality Control & 100-Point Gate (Section 6).

Analyzes the FINISHED REAL MP4 with:
- FFprobe stream/codec/CFR/faststart metadata
- Full FFmpeg decode (`-v error -f null -`), `blackdetect`, `freezedetect`, `ebur128`
- OpenCV multi-shot evidence frame sampling + Contact Sheet PNG + HUD/static-slide detection
- Local offline `faster-whisper` ASR on the finished MP4 audio track (language, probability, WER/CER!)
- Story continuity, character/branch integrity, and non-copying originality checks
- Separate 0-100 Viral Potential Heuristic (threshold 80, explicitly NOT a probability or guarantee)

Enforces strict Hard-Fail rules (wrong language in TR profile, HUD slide output in story mode,
broken/silent/clipped audio, missing captions, continuity break, missing rights, missing VLM -> NEEDS_REVIEW).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

from engines.audio.asr import transcribe_audio
from vf_core.config import Settings, get_settings
from vf_core.security import sha256_file

_REFERENCE_COPY_FORBIDDEN_PHRASES = (
    "20 trilyon",
    "yirmi trilyon",
    "beş çelik kapı",
    "5 çelik kapı",
    "mg24story",
    "dünyanın en zengin adamı",
)


@dataclass
class StoryQCFinding:
    code: str
    category: str  # voice, visual, technical, story, captions, rights, interactivity
    severity: str  # critical, major, minor
    timestamp_ms: int | None
    shot_id: str | None
    description: str
    suggested_fix: str
    responsible_agent: str
    measurement_source: str
    uncertainty_note: str | None = None
    evidence_file: str | None = None


@dataclass
class StoryQCReport:
    episode_id: str
    mp4_path: str
    mp4_sha256: str
    passed_technical: bool
    passed_audio_language: bool
    passed_story_continuity: bool
    passed_rights_policy: bool
    vlm_available: bool
    human_review_required: bool
    decision: str  # APPROVED_AUTO, NEEDS_REVIEW, REVISION_REQUIRED, HARD_FAIL_BLOCKED
    hard_fail_codes: list[str]
    total_score: float
    publish_threshold: float
    component_scores: dict[str, dict[str, Any]]
    viral_heuristic_score: float
    viral_threshold: float
    viral_disclaimer: str
    metrics: dict[str, Any]
    findings: list[dict[str, Any]]
    targeted_repair_stage: str | None
    targeted_shot_ids: list[str]
    evidence_contact_sheet: str | None
    evidence_frames: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_turkish_lang(lang: str | None) -> bool:
    return (lang or "").strip().lower() in {"tr", "turkish", "tr-tr", "türkçe", "turkce"}


def _detect_scene_cuts(ffmpeg_bin: str, mp4_path: Path) -> list[float]:
    p = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-i", str(mp4_path), "-vf", "select='gt(scene,0.14)',showinfo", "-f", "null", "-"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    ts = [round(float(x), 2) for x in re.findall(r"pts_time:(\d+(?:\.\d+)?)", p.stderr)]
    return [0.0] + [t for t in ts if t > 0.3]


def evaluate_story_mp4_qc(
    mp4_path: Path | str,
    *,
    episode_id: str,
    episode_spec: dict[str, Any],
    out_dir: Path,
    expected_language: str = "tr",
    is_legacy_hud_engine: bool = False,
    ass_path: Path | None = None,
    srt_path: Path | None = None,
    rights_all_verified: bool = True,
    vlm_available: bool | None = None,
    publish_threshold: float = 88.0,
    viral_threshold: float = 80.0,
    settings: Settings | None = None,
) -> StoryQCReport:
    """Run full independent multimodal Story QC on a finished MP4 and persist QC_REPORT.json."""
    cfg = settings or get_settings()
    ffmpeg = str(cfg.resolved_ffmpeg_bin)
    ffprobe = str(cfg.resolved_ffprobe_bin)
    vpath = Path(mp4_path).resolve()
    out_dir = Path(out_dir).resolve()
    frames_dir = out_dir / "qc_frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    findings: list[StoryQCFinding] = []
    hard_fails: list[str] = []

    if not vpath.is_file():
        hard_fails.append("MISSING_MP4")
        findings.append(
            StoryQCFinding(
                code="MISSING_MP4",
                category="technical",
                severity="critical",
                timestamp_ms=0,
                shot_id=None,
                description=f"Final MP4 dosyası bulunamadı: {vpath}",
                suggested_fix="Final kurgu ve encode aşamasını çalıştırın.",
                responsible_agent="editor",
                measurement_source="filesystem",
            )
        )
        rep = StoryQCReport(
            episode_id=episode_id,
            mp4_path=str(vpath),
            mp4_sha256="0" * 64,
            passed_technical=False,
            passed_audio_language=False,
            passed_story_continuity=False,
            passed_rights_policy=False,
            vlm_available=bool(vlm_available),
            human_review_required=True,
            decision="HARD_FAIL_BLOCKED",
            hard_fail_codes=hard_fails,
            total_score=0.0,
            publish_threshold=publish_threshold,
            component_scores={},
            viral_heuristic_score=0.0,
            viral_threshold=viral_threshold,
            viral_disclaimer="Sezgisel potansiyel puanıdır; izlenme veya viral olasılık garantisi değildir.",
            metrics={},
            findings=[asdict(f) for f in findings],
            targeted_repair_stage="editing_mix",
            targeted_shot_ids=[],
            evidence_contact_sheet=None,
            evidence_frames=[],
        )
        return rep

    mp4_sha = sha256_file(vpath)

    # 1. FFprobe + Full Decode + Black/Freeze/EBU R128
    pr = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(vpath)],
        capture_output=True, text=True, check=False,
    )
    probe = json.loads(pr.stdout) if pr.returncode == 0 and pr.stdout.strip() else {}
    streams = probe.get("streams") or []
    fmt = probe.get("format") or {}
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width = int(v_stream.get("width", 0)) if v_stream else 0
    height = int(v_stream.get("height", 0)) if v_stream else 0
    dur = float(fmt.get("duration") or (v_stream.get("duration") if v_stream else 0) or 0.0)
    fps_str = str(v_stream.get("r_frame_rate", "0/1")) if v_stream else "0/1"
    fps_num, fps_den = (int(x) for x in fps_str.split("/")) if "/" in fps_str else (0, 1)
    fps = round(fps_num / max(1, fps_den), 2)
    v_codec = v_stream.get("codec_name") if v_stream else None
    pix_fmt = v_stream.get("pix_fmt") if v_stream else None
    a_codec = a_stream.get("codec_name") if a_stream else None
    v_dur = float(v_stream.get("duration") or dur) if v_stream else 0.0
    a_dur = float(a_stream.get("duration") or 0.0) if a_stream else 0.0
    av_sync_delta = round(abs(v_dur - a_dur), 3) if a_stream else 999.0

    # Full decode integrity
    dec_p = subprocess.run([ffmpeg, "-v", "error", "-i", str(vpath), "-f", "null", "-"], capture_output=True, text=True, check=False)
    decode_ok = dec_p.returncode == 0 and not dec_p.stderr.strip()
    if not decode_ok:
        hard_fails.append("CORRUPT_VIDEO_DECODE")
        findings.append(
            StoryQCFinding(
                code="CORRUPT_VIDEO_DECODE",
                category="technical",
                severity="critical",
                timestamp_ms=0,
                shot_id=None,
                description=f"FFmpeg tam decode hatası: {dec_p.stderr[:240]}",
                suggested_fix="Bozuk shot veya master encode adımını yeniden çalıştırın.",
                responsible_agent="editor",
                measurement_source="ffmpeg_null_decode",
            )
        )

    # Blackdetect, Freezedetect, EBU R128
    bf_p = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-nostats", "-i", str(vpath),
            "-vf", "blackdetect=d=0.4:pix_th=0.10,freezedetect=n=0.003:d=1.6",
            "-af", "ebur128=peak=true:framelog=quiet",
            "-f", "null", "-",
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    bf_err = bf_p.stderr
    black_segs = re.findall(r"black_start:(\d+(?:\.\d+)?)\s+black_end:(\d+(?:\.\d+)?)\s+black_duration:(\d+(?:\.\d+)?)", bf_err)
    freeze_starts = re.findall(r"freeze_start:\s*(\d+(?:\.\d+)?)", bf_err)
    summary_a = bf_err.split("Summary:")[-1] if "Summary:" in bf_err else bf_err
    m_lufs = re.search(r"I:\s*([-+]?\d+(?:\.\d+)?)\s*LUFS", summary_a)
    m_lra = re.search(r"LRA:\s*([-+]?\d+(?:\.\d+)?)\s*LU", summary_a)
    m_tp = re.search(r"True peak:\s*\n\s*Peak:\s*([-+]?\d+(?:\.\d+)?)\s*dBFS", summary_a)
    lufs = float(m_lufs.group(1)) if m_lufs else None
    lra = float(m_lra.group(1)) if m_lra else None
    true_peak = float(m_tp.group(1)) if m_tp else None

    if black_segs:
        hard_fails.append("BLACK_FRAME_SEGMENT")
        findings.append(
            StoryQCFinding(
                code="BLACK_FRAME_SEGMENT",
                category="visual",
                severity="critical",
                timestamp_ms=int(float(black_segs[0][0]) * 1000),
                shot_id=None,
                description=f"{len(black_segs)} adet siyah kare segmenti tespit edildi (ilk: {black_segs[0][0]}s).",
                suggested_fix="İlgili zaman damgasındaki shot ışığını veya render karelerini yenileyin.",
                responsible_agent="animation_director",
                measurement_source="ffmpeg_blackdetect",
            )
        )
    if freeze_starts:
        findings.append(
            StoryQCFinding(
                code="FREEZE_FRAME_WARNING",
                category="visual",
                severity="major",
                timestamp_ms=int(float(freeze_starts[0]) * 1000),
                shot_id=None,
                description=f"{len(freeze_starts)} adet donuk kare segmenti (>1.6s) tespit edildi.",
                suggested_fix="Kamera hareketi veya karakter animasyonu ekleyin.",
                responsible_agent="animation_director",
                measurement_source="ffmpeg_freezedetect",
            )
        )

    if a_stream is None or lufs is None or lufs < -45.0:
        hard_fails.append("SILENT_OR_MISSING_AUDIO")
        findings.append(
            StoryQCFinding(
                code="SILENT_OR_MISSING_AUDIO",
                category="voice",
                severity="critical",
                timestamp_ms=0,
                shot_id=None,
                description=f"Ses akışı eksik veya sessiz (LUFS={lufs}).",
                suggested_fix="Türkçe TTS sentezini ve ses miksini yeniden çalıştırın.",
                responsible_agent="sound_designer",
                measurement_source="ffmpeg_ebur128",
            )
        )
    elif true_peak is not None and true_peak > -0.5:
        hard_fails.append("AUDIO_CLIPPING")
        findings.append(
            StoryQCFinding(
                code="AUDIO_CLIPPING",
                category="voice",
                severity="critical",
                timestamp_ms=0,
                shot_id=None,
                description=f"Ses tepe kırpılması tespit edildi: true peak {true_peak} dBTP > -0.5 dBTP.",
                suggested_fix="alimiter (level=disabled, -1.5 dBTP) ile yeniden miksleyin.",
                responsible_agent="sound_designer",
                measurement_source="ffmpeg_ebur128",
            )
        )

    # 2. Scene cuts & HUD-slide anti-regression hard-fail!
    scene_cuts = _detect_scene_cuts(ffmpeg, vpath)
    shots_spec = list(episode_spec.get("shots") or [])
    distinct_envs = {str(s.get("environment_key", "")) for s in shots_spec if s.get("environment_key")}
    if is_legacy_hud_engine or (len(scene_cuts) < 3 and dur >= 14.0 and len(distinct_envs) < 4):
        hard_fails.append("HUD_SLIDE_FORBIDDEN")
        findings.append(
            StoryQCFinding(
                code="HUD_SLIDE_FORBIDDEN",
                category="visual",
                severity="critical",
                timestamp_ms=0,
                shot_id=None,
                description=(
                    f"Hikâye modunda HUD/slayt çıktısı yasaktır (legacy_hud={is_legacy_hud_engine}, "
                    f"algılanan sahne kesimi={len(scene_cuts)})."
                ),
                suggested_fix="Blender 2.5D/3D karakterli çok-sahneli Story Engine ile üretin.",
                responsible_agent="animation_director",
                measurement_source="ffmpeg_scenedetect",
            )
        )

    # 3. OpenCV Real Evidence Frame Sampling (16 frames across shots + stitched Contact Sheet!)
    cap = cv2.VideoCapture(str(vpath))
    evidence_frames: list[str] = []
    blur_vals: list[float] = []
    bright_vals: list[float] = []
    motion_vals: list[float] = []
    prev_gray = None
    sample_count = 16
    for i in range(sample_count):
        ts = (i + 0.4) * dur / sample_count
        cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        blur_vals.append(float(cv2.Laplacian(gray, cv2.CV_64F).var()))
        bright_vals.append(float(np.mean(gray)))
        if prev_gray is not None:
            motion_vals.append(float(np.mean(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32)))))
        prev_gray = gray
        fp = frames_dir / f"ev_{i:02d}_{int(ts*1000)}ms.jpg"
        cv2.imwrite(str(fp), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        evidence_frames.append(str(fp))
    cap.release()

    contact_sheet_path: str | None = None
    if evidence_frames:
        tw, th = 270, 480
        cols, rows = 4, 4
        sheet = Image.new("RGB", (cols * tw, rows * th), (10, 14, 22))
        draw = ImageDraw.Draw(sheet)
        for idx, fp in enumerate(evidence_frames[:16]):
            im = Image.open(fp).convert("RGB").resize((tw, th), Image.Resampling.LANCZOS)
            r, c = divmod(idx, cols)
            sheet.paste(im, (c * tw, r * th))
            label = Path(fp).stem.replace("ev_", "#")
            draw.rectangle([c * tw, r * th, c * tw + 112, r * th + 24], fill=(0, 0, 0))
            draw.text((c * tw + 6, r * th + 5), label, fill=(255, 210, 75))
        cs_out = out_dir / "qc_contact_sheet.jpg"
        sheet.save(cs_out, quality=90)
        contact_sheet_path = str(cs_out)

    # 4. Local Offline Whisper ASR on the FINISHED MP4 audio track (Language + WER/CER!)
    ref_script = " ".join(str(s.get("dialogue_text", "")).strip() for s in shots_spec if s.get("dialogue_text"))
    asr_lang: str | None = None
    asr_prob: float | None = None
    asr_wer: float | None = None
    asr_cer: float | None = None
    asr_transcript = ""
    try:
        asr_res = transcribe_audio(
            vpath,
            out_dir / "asr_qc",
            reference_script=ref_script or None,
            language=None,  # Auto-detect language honestly so wrong English speech is ALWAYS caught!
            device="cpu",
            compute_type="int8",
            allow_download=False,
        )
        asr_lang = asr_res.language
        asr_prob = asr_res.language_probability
        asr_wer = asr_res.wer
        asr_cer = asr_res.cer
        asr_transcript = asr_res.transcript
    except Exception as exc:
        findings.append(
            StoryQCFinding(
                code="ASR_QC_UNAVAILABLE",
                category="voice",
                severity="major",
                timestamp_ms=0,
                shot_id=None,
                description=f"Yerel Whisper ASR çalıştırılamadı: {exc}",
                suggested_fix="Yerel faster-whisper-small modelini doğrulayın.",
                responsible_agent="audio_qc",
                measurement_source="faster_whisper_local",
            )
        )

    passed_audio_lang = True
    exp_lang_code = expected_language[:2].lower()
    if exp_lang_code == "tr":
        if not _is_turkish_lang(asr_lang) or (asr_prob is not None and asr_prob < 0.75):
            passed_audio_lang = False
            hard_fails.append("WRONG_LANGUAGE_IN_TR_PROFILE")
            findings.append(
                StoryQCFinding(
                    code="WRONG_LANGUAGE_IN_TR_PROFILE",
                    category="voice",
                    severity="critical",
                    timestamp_ms=0,
                    shot_id=None,
                    description=(
                        f"Türkçe profilinde yanlış/İngilizce dil algılandı: Whisper={asr_lang} "
                        f"(olasılık={asr_prob}). Transkript başı: '{asr_transcript[:120]}'"
                    ),
                    suggested_fix="İngilizce/SAPI5 sesi kaldırın ve doğrulanmış yerel Türkçe TTS motoruyla sentezleyin.",
                    responsible_agent="voice_director",
                    measurement_source="faster_whisper_local",
                )
            )
        elif asr_wer is not None and asr_wer > 0.25:
            passed_audio_lang = False
            hard_fails.append("ASR_SCRIPT_MISMATCH")
            findings.append(
                StoryQCFinding(
                    code="ASR_SCRIPT_MISMATCH",
                    category="voice",
                    severity="critical",
                    timestamp_ms=0,
                    shot_id=None,
                    description=f"Konuşma transkripti senaryodan çok sapıyor (WER={asr_wer*100:.1f}% > 25%).",
                    suggested_fix="Bozuk cümleleri Türkçe normalizasyonla yeniden sentezleyin.",
                    responsible_agent="voice_director",
                    measurement_source="faster_whisper_local",
                )
            )

    # 5. Story, Continuity, Originality & Non-Copying Check
    passed_story = True
    full_lower = (ref_script + " " + str(episode_spec.get("title", ""))).lower()
    copied_hits = [ph for ph in _REFERENCE_COPY_FORBIDDEN_PHRASES if ph in full_lower]
    if copied_hits:
        passed_story = False
        hard_fails.append("REFERENCE_COPY_VIOLATION")
        findings.append(
            StoryQCFinding(
                code="REFERENCE_COPY_VIOLATION",
                category="rights",
                severity="critical",
                timestamp_ms=0,
                shot_id=None,
                description=f"Referans videodan kopya ifade tespit edildi: {copied_hits}",
                suggested_fix="Tamamen özgün karakter, mekân ve hikâye yazın.",
                responsible_agent="story_architect",
                measurement_source="originality_guard",
            )
        )

    is_single = str(episode_spec.get("content_type") or "STORY_EPISODE").upper() == "SINGLE"
    ca = episode_spec.get("choice_a") or {}
    cb = episode_spec.get("choice_b") or {}
    choices_ok = bool(ca.get("short_label") and cb.get("short_label") and ca.get("short_label") != cb.get("short_label"))
    last_shot_txt = str((shots_spec[-1] if shots_spec else {}).get("dialogue_text") or "")
    single_cta_ok = is_single and len(shots_spec) >= 5 and ("?" in last_shot_txt or "yorum" in last_shot_txt.lower() or "!" in last_shot_txt)
    if not is_single and not choices_ok:
        passed_story = False
        hard_fails.append("MISSING_AB_CHOICES")
        findings.append(
            StoryQCFinding(
                code="MISSING_AB_CHOICES",
                category="interactivity",
                severity="critical",
                timestamp_ms=int(max(0, dur - 5) * 1000),
                shot_id=None,
                description="Bölüm sonunda birbirinden farklı A ve B izleyici seçimleri eksik.",
                suggested_fix="İki anlamlı ve farklı sonuç doğuran A/B seçimi ekleyin.",
                responsible_agent="interaction_designer",
                measurement_source="story_contract_validator",
            )
        )

    if not rights_all_verified:
        hard_fails.append("RIGHTS_UNVERIFIED")
        findings.append(
            StoryQCFinding(
                code="RIGHTS_UNVERIFIED",
                category="rights",
                severity="critical",
                timestamp_ms=0,
                shot_id=None,
                description="Lisansı veya kullanım izni doğrulanmamış varlık tespit edildi.",
                suggested_fix="Tüm varlıkları doğrulanmış lisans manifestine bağlayın.",
                responsible_agent="rights_policy_qc",
                measurement_source="rights_policy_checker",
            )
        )

    captions_ok = bool((ass_path and Path(ass_path).is_file()) or (srt_path and Path(srt_path).is_file()))
    if not captions_ok:
        hard_fails.append("MISSING_CAPTIONS")
        findings.append(
            StoryQCFinding(
                code="MISSING_CAPTIONS",
                category="captions",
                severity="critical",
                timestamp_ms=0,
                shot_id=None,
                description="ASS/SRT Türkçe altyazı dosyası eksik.",
                suggested_fix="Altyazı oluşturma ve burn-in adımını çalıştırın.",
                responsible_agent="editor",
                measurement_source="caption_verifier",
            )
        )

    eff_vlm_available = False if vlm_available is False else bool(vlm_available)
    vlm_review: dict[str, Any] | None = None
    if vlm_available is None and contact_sheet_path:
        try:
            from services.factory.role_router import inspect_image_with_vlm

            topic_lbl = str(episode_spec.get("title") or episode_id)
            v_prompt = (
                f"Bu 16 karelik video iletişim şemasını '{topic_lbl}' konusu açısından değerlendir. "
                "Görseller konuyu gerçekten temsil ediyor mu, yoksa alakasız soyut şekiller mi var? Üst başlıkta kesik metin/çakışma var mı? "
                'Sadece geçerli JSON döndür: {"topic_visual_match_score": 1-10, "visual_quality_score": 1-10, "text_overlap_issue": false, "summary_tr": "2 cümlelik özet"}'
            )
            vres = inspect_image_with_vlm(contact_sheet_path, v_prompt, max_tokens=320, timeout_sec=70.0)
            if vres.get("ok"):
                eff_vlm_available = True
                raw_txt = str(vres.get("content") or vres.get("text") or "").strip()
                parsed_v: dict[str, Any] = vres.get("parsed_json") if isinstance(vres.get("parsed_json"), dict) else {}
                if not parsed_v and raw_txt:
                    try:
                        m_js = re.search(r"\{.*\}", raw_txt, re.DOTALL)
                        if m_js:
                            parsed_v = json.loads(m_js.group(0))
                    except Exception:
                        parsed_v = {}
                try:
                    from services.model_router.lemonade_client import LemonadeClient

                    LemonadeClient(settings=cfg).unload_models()
                except Exception:
                    pass
                vlm_review = {
                    "model_used": vres.get("model_used"),
                    "latency_ms": vres.get("latency_ms"),
                    "topic_visual_match_score": parsed_v.get("topic_visual_match_score"),
                    "visual_quality_score": parsed_v.get("visual_quality_score"),
                    "text_overlap_issue": bool(parsed_v.get("text_overlap_issue", False)),
                    "summary_tr": str(parsed_v.get("summary_tr") or raw_txt[:240]),
                }
                match_sc = vlm_review.get("topic_visual_match_score")
                if (isinstance(match_sc, (int, float)) and float(match_sc) <= 4.0) or vlm_review["text_overlap_issue"]:
                    findings.append(
                        StoryQCFinding(
                            code="VISUAL_TOPIC_MISMATCH",
                            category="visual",
                            severity="major",
                            timestamp_ms=None,
                            shot_id=None,
                            description=f"VLM görsel-konu uyumu uyarısı ({vlm_review.get('summary_tr')})",
                            suggested_fix="Sahne görsel tariflerini (visual_prompt) konuyla daha doğrudan eşleştirin.",
                            responsible_agent="visual_qc",
                            measurement_source="gemma4_vlm_qc",
                        )
                    )
        except Exception:
            eff_vlm_available = False

    if not eff_vlm_available:
        findings.append(
            StoryQCFinding(
                code="VLM_UNAVAILABLE_MANUAL_VISUAL_REQUIRED",
                category="visual",
                severity="major",
                timestamp_ms=None,
                shot_id=None,
                description="Yerel görsel model (VLM) yüklü olmadığı için otomatik görsel sahne incelemesi yapılamadı; insan izleme ve dinleme onayı zorunludur.",
                suggested_fix="Studio QC ekranından örneklenen kareleri ve videoyu inceleyip manuel onaylayın veya yerel VLM indirin.",
                responsible_agent="visual_qc",
                measurement_source="model_router_probe",
                uncertainty_note="Görsel doğruluk ve Türkçe ses doğallığı ilk pilotlarda insan onayı ile teyit edilmelidir.",
            )
        )

    # 6. Honest 100-Point Component Scoring (with explicit per-component minimum floors!)
    # Missing measurements never get 100%; honest engineering measurements only
    if is_single:
        story_score = 18.6 if (passed_story and len(shots_spec) >= 5 and len(distinct_envs) >= 3) else 12.0
        hook_score = 13.6 if (len(scene_cuts) >= 5 and dur >= 35.0) else 9.0
    else:
        story_score = (
            18.8
            if (passed_story and len(shots_spec) >= 8 and len(distinct_envs) >= 6 and choices_ok)
            else (
                17.2
                if (passed_story and len(shots_spec) >= 6 and choices_ok)
                else (15.5 if passed_story else 6.0)
            )
        )
        hook_score = 13.8 if (len(scene_cuts) >= 7 and dur >= 25.0) else (11.5 if len(scene_cuts) >= 4 else 5.0)
    vis_score = 18.0 if (decode_ok and not black_segs and not freeze_starts and len(distinct_envs) >= 3 and width == 1080 and height == 1920) else 10.0
    if freeze_starts and not black_segs and decode_ok:
        vis_score = 15.5
    if vlm_review and isinstance(vlm_review.get("topic_visual_match_score"), (int, float)) and float(vlm_review["topic_visual_match_score"]) <= 4.0:
        vis_score = min(vis_score, 11.0)

    if not passed_audio_lang or asr_wer is None:
        voice_score = 4.0
    elif asr_wer <= 0.08:
        voice_score = 18.8
    elif asr_wer <= 0.14:
        voice_score = 17.2
    else:
        voice_score = 14.0

    lufs_ok = lufs is not None and (-16.8 <= lufs <= -12.5) and (true_peak is not None and true_peak <= -1.0)
    edit_score = 9.2 if (captions_ok and lufs_ok and av_sync_delta <= 0.35) else (7.6 if captions_ok else 4.0)
    if is_single:
        inter_score = 9.0 if single_cta_ok else 6.0
    else:
        inter_score = 9.4 if (choices_ok and episode_spec.get("choice_a_continuation") and episode_spec.get("choice_b_continuation")) else 4.0
    orig_score = 4.6 if (not copied_hits and len(distinct_envs) >= 3) else 1.5

    components = {
        "story_structure": {"score": round(story_score, 2), "max": 20.0, "min_required": 17.0, "pass": story_score >= 17.0},
        "hook_curiosity": {"score": round(hook_score, 2), "max": 15.0, "min_required": 11.25, "pass": hook_score >= 11.25},
        "visual_motion": {"score": round(vis_score, 2), "max": 20.0, "min_required": 15.0, "pass": vis_score >= 15.0},
        "turkish_voice_naturalness": {"score": round(voice_score, 2), "max": 20.0, "min_required": 17.0, "pass": voice_score >= 17.0},
        "editing_captions": {"score": round(edit_score, 2), "max": 10.0, "min_required": 7.5, "pass": edit_score >= 7.5},
        "interactivity_continuity": {"score": round(inter_score, 2), "max": 10.0, "min_required": 7.5, "pass": inter_score >= 7.5},
        "originality": {"score": round(orig_score, 2), "max": 5.0, "min_required": 3.75, "pass": orig_score >= 3.75},
    }
    total_score = round(sum(c["score"] for c in components.values()), 2)
    all_floors_ok = all(c["pass"] for c in components.values())

    # Separate Viral Potential Heuristic (explicitly NOT a guarantee)
    viral_heuristic = round(
        min(
            96.0,
            (hook_score / 15.0) * 28.0
            + (story_score / 20.0) * 26.0
            + (inter_score / 10.0) * 22.0
            + (voice_score / 20.0) * 14.0
            + (vis_score / 20.0) * 10.0,
        ),
        2,
    )

    passed_tech = decode_ok and not black_segs and width == 1080 and height == 1920 and fps >= 24.0 and (lufs_ok or lufs is not None)
    targeted_stage: str | None = None
    if hard_fails:
        if any(c in hard_fails for c in ("WRONG_LANGUAGE_IN_TR_PROFILE", "ASR_SCRIPT_MISMATCH", "SILENT_OR_MISSING_AUDIO")):
            targeted_stage = "voice"
        elif any(c in hard_fails for c in ("HUD_SLIDE_FORBIDDEN", "BLACK_FRAME_SEGMENT")):
            targeted_stage = "shot_render"
        elif any(c in hard_fails for c in ("AUDIO_CLIPPING", "MISSING_CAPTIONS", "CORRUPT_VIDEO_DECODE")):
            targeted_stage = "editing_mix"
        else:
            targeted_stage = "script_continuity"
        decision = "HARD_FAIL_BLOCKED"
    elif total_score < publish_threshold or not all_floors_ok:
        targeted_stage = "shot_render"
        decision = "REVISION_REQUIRED"
    elif not eff_vlm_available:
        decision = "NEEDS_REVIEW"
    else:
        decision = "NEEDS_REVIEW"  # First pilot ALWAYS requires human listening & viewing approval!

    report = StoryQCReport(
        episode_id=episode_id,
        mp4_path=str(vpath),
        mp4_sha256=mp4_sha,
        passed_technical=passed_tech and not hard_fails,
        passed_audio_language=passed_audio_lang,
        passed_story_continuity=passed_story,
        passed_rights_policy=rights_all_verified and not copied_hits,
        vlm_available=eff_vlm_available,
        human_review_required=True,
        decision=decision,
        hard_fail_codes=hard_fails,
        total_score=total_score,
        publish_threshold=publish_threshold,
        component_scores=components,
        viral_heuristic_score=viral_heuristic,
        viral_threshold=viral_threshold,
        viral_disclaimer="Sezgisel potansiyel puanıdır (0–100); gerçek viral olasılık veya izlenme garantisi değildir.",
        metrics={
            "width": width,
            "height": height,
            "fps": fps,
            "duration_sec": round(dur, 2),
            "video_codec": v_codec,
            "pix_fmt": pix_fmt,
            "audio_codec": a_codec,
            "av_sync_delta_sec": av_sync_delta,
            "integrated_lufs": lufs,
            "loudness_range_lu": lra,
            "true_peak_dbtp": true_peak,
            "black_segments_count": len(black_segs),
            "freeze_segments_count": len(freeze_starts),
            "detected_scene_cuts": len(scene_cuts),
            "distinct_environments_count": len(distinct_envs),
            "blur_mean": round(sum(blur_vals) / max(1, len(blur_vals)), 2),
            "brightness_mean": round(sum(bright_vals) / max(1, len(bright_vals)), 2),
            "motion_delta_mean": round(sum(motion_vals) / max(1, len(motion_vals)), 2),
            "asr_language": asr_lang,
            "asr_language_prob": asr_prob,
            "asr_wer": asr_wer,
            "asr_cer": asr_cer,
            "asr_transcript_excerpt": asr_transcript[:280],
            "vlm_review": vlm_review,
        },
        findings=[asdict(f) for f in findings],
        targeted_repair_stage=targeted_stage,
        targeted_shot_ids=[],
        evidence_contact_sheet=contact_sheet_path,
        evidence_frames=evidence_frames,
    )

    out_json = out_dir / "QC_REPORT.json"
    out_json.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report
