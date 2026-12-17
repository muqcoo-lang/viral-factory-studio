"""Viral Video Factory v6.0 — 7-Stage Crash-Resumable Orchestrated Video Pipeline.

Stages (strict max_concurrent_heavy_models = 1 via AIResourceOrchestrator):
1. AI Creative Director (Lemonade Gemma-4-12B-it-GGUF or offline deterministic fallback)
2. Reference Image Studio (Lemonade SDXL-Turbo or ComfyUI checkpoint) -> unload
3. Wan 2.2 Video Engine (ComfyUI 127.0.0.1:8189 warm across sequential scenes) -> unload + verify
4. Professional Voice Studio (VoxCPM2 isolated env: TR/EN, emotion, voice clone) -> unload + verify
5. Subtitle & Audio Studio (faster-whisper word-level timings + orthography + local ambient BGM)
6. AI Enhancement (Real-ESRGAN x4plus batch upscale to 1080p / 4K if enabled) -> unload + verify
7. Final Render Engine & Empirical QC (NVENC/x264/WebM/MOV + contact sheet + FFprobe/FFmpeg/OpenCV QC)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from engines.wan22.comfy_wan22 import get_wan22_engine
from services.orchestrator.ai_resource_orchestrator import get_orchestrator
from services.video_engine.character_bible import build_bible_from_story, get_character
from services.video_engine.enhancement import (
    assemble_final_video,
    make_contact_sheet,
    probe_video_stream,
    resolve_output_dimensions,
    upscale_scenes_batch_realesrgan_comfy,
)
from services.video_engine.profiles import resolve_performance_profile
from services.video_engine.qc_agent_v6 import inspect_final_render, inspect_scene_clip
from services.video_engine.studios import build_studio_prompt, resolve_style_template
from vf_core.config import get_settings

ALL_STAGES = [
    "director_llm",
    "reference_images",
    "wan22_video",
    "voice_tts",
    "subtitle_audio",
    "ai_enhancement",
    "final_render_qc",
]


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _load_checkpoint(ckpt_path: Path) -> dict[str, Any]:
    if not ckpt_path.is_file():
        return {}
    try:
        return json.loads(ckpt_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _emit(progress_cb: Callable[[str, float, str], None] | None, stage: str, pct: float, msg: str) -> None:
    if progress_cb is not None:
        try:
            progress_cb(stage, round(pct, 1), msg)
        except Exception:
            pass


def estimate_job_footprint(duration_sec: int, profile_id: str = "balanced") -> dict[str, Any]:
    """Transparent empirical runtime & disk estimate shown to users for long videos."""
    dur = max(10, int(duration_sec))
    scenes_est = max(2, round(dur / 3.5))
    sec_per_scene = 65 if profile_id == "eco" else 90 if profile_id == "balanced" else 135
    total_sec = scenes_est * sec_per_scene + (scenes_est * 35 if profile_id != "eco" else 0) + 45
    disk_mb = scenes_est * 85 + 250
    return {
        "duration_sec": dur,
        "estimated_scenes": scenes_est,
        "estimated_minutes": round(total_sec / 60.0, 1),
        "estimated_disk_mb": disk_mb,
        "warning_tr": (
            f"{dur} saniyelik video yaklaşık {scenes_est} benzersiz sahne gerektirir (~{round(total_sec / 60.0, 1)} dk, ~{disk_mb} MB geçici disk alanı)."
            if dur >= 60
            else ""
        ),
    }


def _clean_json_block(text: str) -> dict[str, Any] | None:
    text = text.strip()
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def _run_stage1_director(
    request: dict[str, Any],
    *,
    studio_id: str,
    style_id: str,
    character: dict[str, Any],
    work_dir: Path,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Stage 1: AI Creative Director via Lemonade LLM (or offline structured director)."""
    topic = str(request.get("topic") or request.get("title") or "Görsel Hikâye").strip()
    language = str(request.get("language") or "tr").strip().lower()
    duration_sec = max(10, int(request.get("duration_sec") or 30))
    offline_mode = bool(request.get("offline_mode", False))
    emotion = str(request.get("emotion") or "dogal_anlatici").strip()

    target_scene_sec = 3.5 if duration_sec >= 20 else 3.0
    num_scenes = max(2, min(180, round(duration_sec / target_scene_sec)))
    each_dur = round(duration_sec / num_scenes, 2)
    style_tpl = resolve_style_template(studio_id, style_id)
    char_token = character.get("prompt_token") or ""

    plan_json: dict[str, Any] | None = None
    director_engine = "offline_deterministic_director"

    if not offline_mode:
        cfg = get_settings()
        llm_url = f"{cfg.lemonade_base_url.rstrip('/')}/chat/completions"

        def _call_llm(_ctx: Any) -> dict[str, Any] | None:
            sys_prompt = (
                "You are an award-winning Creative Film Director. Return ONLY valid JSON with keys: "
                '"title", "hook_3s", "narration_full", "scenes". '
                f'"scenes" must be an array of EXACTLY {num_scenes} objects, each with: '
                '"scene_index" (0-based int), "visual_action" (English vivid Wan 2.2 visual description keeping character consistent), '
                '"camera_motion" (English camera move), "emotion" (e.g. curious, tense, joyful, dramatic), '
                f'"narration_segment" (natural spoken sentence in {"Turkish" if language == "tr" else "English"}, concise ~6-10 words matching ~{each_dur}s pacing).'
            )
            usr_prompt = (
                f"Topic: {topic}\nStudio: {studio_id} ({style_tpl.name_tr})\n"
                f"Language: {language}\nTarget duration: {duration_sec}s ({num_scenes} scenes)\n"
                f"Character Bible: {char_token}\n"
                "Make frame 1 immediately captivating (strong 3-second hook). Maintain coherent narrative progression across all scenes."
            )
            with httpx.Client(timeout=90.0) as client:
                r = client.post(
                    llm_url,
                    json={
                        "model": cfg.lemonade_default_model,
                        "messages": [
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": usr_prompt},
                        ],
                        "temperature": 0.65,
                        "max_tokens": 1800,
                    },
                )
                if r.status_code != 200:
                    return None
                content = r.json()["choices"][0]["message"]["content"]
                return _clean_json_block(content)

        try:
            orch = get_orchestrator()
            res = orch.execute_managed_stage(
                model_id=get_settings().lemonade_default_model,
                engine="lemonade_llm",
                job_id=job_id,
                min_free_vram_mb=2500,
                require_gpu=False,
                unload_after=True,
                run_fn=_call_llm,
                unload_fn=lambda: orch.unload_lemonade_safely(),
            )
            cand = res.get("result")
            if isinstance(cand, dict) and isinstance(cand.get("scenes"), list) and len(cand["scenes"]) >= 2:
                plan_json = cand
                director_engine = f"lemonade:{get_settings().lemonade_default_model}"
        except Exception:
            plan_json = None

    # Deterministic structured fallback (100% offline capable or if LLM unavailable/malformed)
    if plan_json is None:
        arcs_en = [
            f"dramatic opening wide shot establishing {topic}, intriguing atmospheric movement",
            f"medium close-up focusing on protagonist reacting to {topic}, expressive eyes and hand gesture",
            f"dynamic tracking angle revealing hidden mechanism and glowing detail of {topic}",
            f"tense low-angle confrontation as tension rises around {topic}",
            f"sweeping kinetic transition showing transformation in full motion around {topic}",
            f"intimate reflective close-up capturing emotional realization about {topic}",
            f"panoramic culminating shot with dramatic light shafts concluding the story of {topic}",
            f"resonant closing pullback leaving lingering mystery around {topic}",
        ]
        cams = [
            "slow dramatic push-in",
            "smooth lateral tracking follow",
            "gentle upward tilt reveal",
            "dynamic low-angle gimbal arc",
            "sweeping aerial crane drift",
            "intimate slow zoom on expression",
            "cinematic parallax orbit",
            "measured pullback shot",
        ]
        if language == "en":
            hook = f"What you are about to witness in {topic} changes everything in three seconds."
            beats_nar = [
                f"In the very first second, {topic} reveals an unexpected secret.",
                "Every subtle clue shifts the entire balance of the scene.",
                "Closer inspection uncovers the hidden force driving it forward.",
                "As tension builds, the atmosphere turns electric and alive.",
                "Then comes the turning point nobody saw coming.",
                "Inside that single detail lies the true core of the story.",
                "Everything connects into one unforgettable panoramic moment.",
                "And long after the final frame fades, the question stays with you.",
            ]
        else:
            hook = f"{topic} dünyasında gördüğünüz bu an, bildiğiniz her şeyi üç saniyede değiştirecek."
            beats_nar = [
                f"İlk saniyeden itibaren {topic} etrafında beklenmedik bir gizem beliriyor.",
                "Her küçük ayrıntı, sahnenin bütün dengesini yavaşça değiştiriyor.",
                "Yakından bakıldığında olayın arkasındaki gerçek güç ortaya çıkıyor.",
                "Gerilim yükselirken ışık, gölge ve hareket tek bir ritimde birleşiyor.",
                "Tam o anda kimsenin beklemediği kritik kırılma noktası yaşanıyor.",
                "Bu tek detay, hikâyenin en derin anlamını gözler önüne seriyor.",
                "Tüm parçalar görkemli bir final kadrajında birbirine bağlanıyor.",
                "Son kare solduğunda bile bu sahnenin izi zihninizde kalıyor.",
            ]

        scenes_out: list[dict[str, Any]] = []
        for idx in range(num_scenes):
            arc = arcs_en[idx % len(arcs_en)]
            cam = cams[idx % len(cams)]
            nar = hook if idx == 0 else beats_nar[idx % len(beats_nar)]
            scenes_out.append(
                {
                    "scene_index": idx,
                    "duration_sec": each_dur,
                    "visual_action": f"{arc} (scene {idx + 1} of {num_scenes})",
                    "camera_motion": cam,
                    "emotion": emotion if idx == 0 else "curiosity",
                    "narration_segment": nar,
                }
            )
        plan_json = {
            "title": topic[:120],
            "hook_3s": hook,
            "narration_full": " ".join(s["narration_segment"] for s in scenes_out),
            "scenes": scenes_out,
        }

    # Normalize & enrich scene prompts with Studio template + Character Bible
    raw_scenes = list(plan_json.get("scenes") or [])[:num_scenes]
    while len(raw_scenes) < num_scenes:
        raw_scenes.append(dict(raw_scenes[-1], scene_index=len(raw_scenes)))

    final_scenes: list[dict[str, Any]] = []
    custom_prompts = request.get("scene_prompts") or []
    for idx, sc in enumerate(raw_scenes):
        action = str(custom_prompts[idx] if idx < len(custom_prompts) and custom_prompts[idx] else sc.get("visual_action") or topic)
        cam = str(sc.get("camera_motion") or "")
        built = build_studio_prompt(
            studio_id=studio_id,
            style_id=style_id,
            scene_description=action,
            character_prompt_token=char_token,
            camera_override=cam,
            emotion=str(sc.get("emotion") or emotion),
        )
        final_scenes.append(
            {
                "scene_index": idx,
                "duration_sec": each_dur,
                "visual_action": action,
                "camera_motion": built["camera_motion"],
                "emotion": str(sc.get("emotion") or emotion),
                "narration_segment": str(sc.get("narration_segment") or sc.get("subtitle_text") or "").strip(),
                "positive_prompt": built["positive_prompt"],
                "negative_prompt": built["negative_prompt"],
                "seed": int(character.get("seed") or 202600) + idx * 101,
            }
        )

    full_plan = {
        "title": str(plan_json.get("title") or topic)[:120],
        "hook_3s": str(plan_json.get("hook_3s") or (final_scenes[0]["narration_segment"] if final_scenes else topic)),
        "language": language,
        "studio_id": studio_id,
        "style_id": style_id,
        "director_engine": director_engine,
        "character_bible": character,
        "narration_full": " ".join(s["narration_segment"] for s in final_scenes if s["narration_segment"]),
        "scenes": final_scenes,
        "created_at_utc": datetime.now(UTC).isoformat(),
    }
    _atomic_write_json(work_dir / "director_plan.json", full_plan)
    return full_plan


def _run_stage2_reference_image(
    plan: dict[str, Any],
    *,
    work_dir: Path,
    offline_mode: bool,
    width: int,
    height: int,
    job_id: str | None = None,
) -> Path | None:
    """Stage 2: Optional Reference Image generation via Lemonade SDXL-Turbo (unloaded before Wan 2.2)."""
    ref_out = work_dir / "refs" / "character_ref.png"
    if ref_out.is_file() and ref_out.stat().st_size > 2000:
        return ref_out
    if offline_mode:
        return None

    char_info = plan.get("character_bible") or {}
    existing_refs = char_info.get("reference_images") or []
    for cand in existing_refs:
        if cand and Path(str(cand)).is_file():
            return Path(str(cand))

    cfg = get_settings()
    img_url = f"{cfg.lemonade_base_url.rstrip('/')}/images/generations"
    prompt = plan["scenes"][0]["positive_prompt"] if plan.get("scenes") else char_info.get("prompt_token", "")

    def _gen_ref(_ctx: Any) -> Path | None:
        import base64
        with httpx.Client(timeout=90.0) as client:
            r = client.post(
                img_url,
                json={
                    "model": cfg.lemonade_image_model,
                    "prompt": prompt[:700],
                    "size": f"{width}x{height}",
                    "n": 1,
                    "response_format": "b64_json",
                },
            )
            if r.status_code != 200:
                return None
            data = r.json().get("data") or []
            if not data or not data[0].get("b64_json"):
                return None
            ref_out.parent.mkdir(parents=True, exist_ok=True)
            ref_out.write_bytes(base64.b64decode(data[0]["b64_json"]))
            return ref_out

    try:
        orch = get_orchestrator()
        res = orch.execute_managed_stage(
            model_id=cfg.lemonade_image_model,
            engine="lemonade_sdxl",
            job_id=job_id,
            min_free_vram_mb=3200,
            unload_after=True,
            run_fn=_gen_ref,
            unload_fn=lambda: orch.unload_lemonade_safely(),
        )
        p = res.get("result")
        return p if isinstance(p, Path) and p.is_file() else None
    except Exception:
        return None


def _run_stage4_voiceover(
    plan: dict[str, Any],
    *,
    work_dir: Path,
    language: str,
    voice_id: str,
    voice_profile_id: str | None,
    emotion: str,
    audio_prompt_path: str | None,
    prompt_text: str | None,
    voice_prompt: str | None = None,
    force_resynth: bool = False,
    job_id: str | None = None,
) -> Path:
    """Stage 4: VoxCPM2 professional narration in isolated Orchestrator slot -> unload."""
    from services.voice.engine import VoiceSynthesisRequest, get_voice_manager

    text_to_speak = (plan.get("narration_full") or "").strip()
    if not text_to_speak:
        raise ValueError("Seslendirme metni boş.")

    out_wav = work_dir / "audio" / "voiceover.wav"
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    mgr = get_voice_manager()
    orch = get_orchestrator()

    def _run_tts(_ctx: Any) -> Path:
        ffmpeg = str(get_settings().resolved_ffmpeg_bin)
        scenes_list = plan.get("scenes") or []
        segments_text: list[tuple[int, str, str]] = [
            (int(sc.get("scene_index", i)), str(sc.get("narration_segment") or "").strip(), str(sc.get("emotion") or emotion))
            for i, sc in enumerate(scenes_list)
            if str(sc.get("narration_segment") or "").strip()
        ]
        if not segments_text:
            segments_text = [(0, text_to_speak[:900], emotion)]

        seg_wavs: list[Path] = []
        valid_emotions = {
            "dogal_anlatici", "merak", "gizem", "sicaklik", "sicak_samimi",
            "gerilim", "korku_fisilti", "heyecan", "heyecanli", "hayranlik",
            "saskinlik", "uzgunluk", "mizah", "sakin_aciklama", "kararli", "enerjik_belgesel",
        }
        for s_idx, seg_txt, seg_emo in segments_text:
            if orch._cancelled:
                raise RuntimeError("Üretim kullanıcı tarafından iptal edildi.")
            seg_raw = work_dir / "audio" / f"seg_{s_idx:03d}_raw.wav"
            seg_clean = work_dir / "audio" / f"seg_{s_idx:03d}.wav"
            if force_resynth or not (seg_clean.is_file() and seg_clean.stat().st_size > 1000):
                use_emo = seg_emo if seg_emo in valid_emotions else emotion
                req = VoiceSynthesisRequest(
                    text=seg_txt[:600],
                    language=language,
                    engine="voxcpm2",
                    voice_id=voice_id,
                    voice_profile_id=voice_profile_id,
                    voice_prompt=voice_prompt,
                    emotion=use_emo,
                    audio_prompt_path=audio_prompt_path,
                    prompt_text=prompt_text,
                    seed=42,
                )
                res = mgr.synthesize(req, output_wav=seg_raw)
                raw_p = Path(res.wav_path)
                p = subprocess.run(
                    [
                        ffmpeg, "-y", "-i", str(raw_p),
                        "-af", "silenceremove=start_periods=1:start_silence=0.08:start_threshold=-45dB,"
                               "areverse,silenceremove=start_periods=1:start_silence=0.10:start_threshold=-45dB,areverse,"
                               "apad=pad_dur=0.16",
                        "-ar", "48000", "-ac", "1", str(seg_clean),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                if p.returncode != 0 or not seg_clean.is_file() or seg_clean.stat().st_size < 1000:
                    seg_clean.write_bytes(raw_p.read_bytes())
            seg_wavs.append(seg_clean)

        concat_wav_txt = work_dir / "audio" / "concat_vox.txt"
        concat_wav_txt.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in seg_wavs), encoding="utf-8")
        raw_merged = work_dir / "audio" / "voiceover_merged.wav"
        subprocess.run(
            [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_wav_txt), "-c", "copy", str(raw_merged)],
            capture_output=True,
            check=True,
            timeout=60,
        )
        subprocess.run(
            [ffmpeg, "-y", "-i", str(raw_merged), "-af", "loudnorm=I=-16:TP=-1.5:LRA=9", "-ar", "48000", "-ac", "1", str(out_wav)],
            capture_output=True,
            check=True,
            timeout=60,
        )
        return out_wav

    res = orch.execute_managed_stage(
        model_id="VoxCPM2-48kHz",
        engine="voxcpm2_tts",
        job_id=job_id,
        min_free_vram_mb=3500,
        unload_after=True,
        run_fn=_run_tts,
        unload_fn=lambda: mgr.unload(),
    )
    return Path(res["result"])


def _fmt_srt_time(sec: float) -> str:
    ms = int(round(max(0.0, sec) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms_rem = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms_rem:03d}"


def _fmt_ass_time(sec: float) -> str:
    cs = int(round(max(0.0, sec) * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs_rem = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs_rem:02d}"


_ASS_SPEAKER_COLORS = (
    "&H00FF840A&",  # Apple Blue (BGR)
    "&H000A9FFF&",  # Warm Orange (BGR)
    "&H0058D130&",  # Green (BGR)
    "&H00F25ABF&",  # Purple (BGR)
    "&H005F37FF&",  # Rose (BGR)
)


def _write_clean_ass(
    ass_path: Path,
    words_out: list[dict[str, Any]],
    srt_path: Path,
    *,
    speaker_chunks: list[dict[str, Any]] | None = None,
) -> None:
    """Write broadcast-clean 3-5 word chunked bottom-third ASS subtitles (with optional speaker tags)."""
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Segoe UI Semibold,56,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,3,1,2,70,70,180,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events: list[str] = []
    if speaker_chunks:
        speaker_color_map: dict[str, str] = {}
        for ch in speaker_chunks:
            txt = str(ch.get("text") or "").strip()
            if not txt:
                continue
            spk = str(ch.get("speaker") or "").strip()
            t0 = _fmt_ass_time(float(ch["start"]))
            t1 = _fmt_ass_time(max(float(ch["end"]), float(ch["start"]) + 0.30))
            if spk and spk.lower() not in ("anlatıcı", "anlatici", "narration", "narrator"):
                if spk not in speaker_color_map:
                    speaker_color_map[spk] = _ASS_SPEAKER_COLORS[len(speaker_color_map) % len(_ASS_SPEAKER_COLORS)]
                col = speaker_color_map[spk]
                line_txt = f"{{\\c{col}}}{spk}: {{\\c&H00FFFFFF&}}{txt}"
            else:
                line_txt = txt
            events.append(f"Dialogue: 0,{t0},{t1},Default,,0,0,0,,{line_txt}")
    elif words_out:
        chunk: list[dict[str, Any]] = []
        for w in words_out:
            tok = str(w.get("word") or "").strip()
            if not tok:
                continue
            chunk.append({"word": tok, "start": float(w["start"]), "end": float(w["end"])})
            if len(chunk) >= 4 or tok.endswith((".", "!", "?", ",")):
                txt = " ".join(x["word"] for x in chunk)
                events.append(f"Dialogue: 0,{_fmt_ass_time(chunk[0]['start'])},{_fmt_ass_time(max(chunk[-1]['end'], chunk[0]['start'] + 0.35))},Default,,0,0,0,,{txt}")
                chunk = []
        if chunk:
            txt = " ".join(x["word"] for x in chunk)
            events.append(f"Dialogue: 0,{_fmt_ass_time(chunk[0]['start'])},{_fmt_ass_time(max(chunk[-1]['end'], chunk[0]['start'] + 0.35))},Default,,0,0,0,,{txt}")
    elif srt_path.is_file():
        blocks = srt_path.read_text(encoding="utf-8").strip().split("\n\n")
        for b in blocks:
            parts = [p.strip() for p in b.splitlines() if p.strip()]
            if len(parts) >= 3 and "-->" in parts[1]:
                t0, t1 = [x.strip().replace(",", ".") for x in parts[1].split("-->")]
                # trim ms 3 -> cs 2
                t0 = t0[:-1] if len(t0) >= 4 else t0
                t1 = t1[:-1] if len(t1) >= 4 else t1
                txt = " ".join(parts[2:])
                events.append(f"Dialogue: 0,{t0},{t1},Default,,0,0,0,,{txt}")
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def _build_script_aligned_subtitles(
    dialogue_timings: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    """Generate exact-spelling 3-5 word chunks proportional to actual measured audio timestamps."""
    words_out: list[dict[str, Any]] = []
    srt_blocks: list[str] = []
    chunks_out: list[dict[str, Any]] = []
    unique_speakers = {
        str(d.get("speaker") or "").strip().lower()
        for d in dialogue_timings
        if str(d.get("speaker") or "").strip()
    }
    has_cast = len(unique_speakers) > 1 or any(
        s not in ("anlatıcı", "anlatici", "narration", "narrator") for s in unique_speakers
    )
    srt_idx = 1

    for entry in dialogue_timings:
        txt = str(entry.get("text") or "").strip()
        if not txt:
            continue
        t_start = float(entry.get("start_sec") or 0.0)
        t_end = max(t_start + 0.4, float(entry.get("end_sec") or (t_start + 1.5)))
        span = max(0.35, t_end - t_start)
        speaker = str(entry.get("speaker") or "").strip()
        tokens = txt.split()
        if not tokens:
            continue

        total_chars = sum(max(1, len(tok)) for tok in tokens)
        cur = t_start
        cur_words: list[str] = []
        chunk_start = cur

        for wi, tok in enumerate(tokens):
            w_dur = span * (max(1, len(tok)) / total_chars)
            w_end = min(t_end, cur + w_dur)
            words_out.append({"word": tok, "start": round(cur, 3), "end": round(w_end, 3)})
            if not cur_words:
                chunk_start = cur
            cur_words.append(tok)
            cur = w_end

            is_last = wi == len(tokens) - 1
            if len(cur_words) >= 4 or tok.endswith((".", "!", "?", ",")) or is_last:
                chunk_end = t_end if is_last else max(chunk_start + 0.30, cur)
                chunk_txt = " ".join(cur_words)
                show_spk = speaker if has_cast else ""
                chunks_out.append({"speaker": show_spk, "text": chunk_txt, "start": chunk_start, "end": chunk_end})
                srt_line = f"{show_spk}: {chunk_txt}" if show_spk else chunk_txt
                srt_blocks.append(f"{srt_idx}\n{_fmt_srt_time(chunk_start)} --> {_fmt_srt_time(chunk_end)}\n{srt_line}\n")
                srt_idx += 1
                cur_words = []

    return words_out, srt_blocks, chunks_out


def _run_stage5_subtitles_and_bgm(
    *,
    voice_wav: Path | None,
    plan: dict[str, Any],
    work_dir: Path,
    language: str,
    offline_mode: bool = False,
    dialogue_timings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Stage 5: Script-aligned exact-spelling subtitles (zero ASR hallucination) or Faster-Whisper + BGM."""
    from services.models.model_manager import get_storage_root

    sub_dir = work_dir / "subtitles"
    sub_dir.mkdir(parents=True, exist_ok=True)
    srt_path = sub_dir / "captions.srt"
    ass_path = sub_dir / "captions.ass"
    bgm_path = work_dir / "audio" / "ambient_bgm.wav"
    bgm_path.parent.mkdir(parents=True, exist_ok=True)

    words_out: list[dict[str, Any]] = []
    speaker_chunks: list[dict[str, Any]] | None = None
    asr_engine = "fallback_segment_timing"

    if dialogue_timings:
        words_out, srt_blocks, chunks_out = _build_script_aligned_subtitles(dialogue_timings)
        if srt_blocks:
            srt_path.write_text("\n".join(srt_blocks), encoding="utf-8")
            speaker_chunks = chunks_out
            asr_engine = "script_dialogue_aligned"

    if (not speaker_chunks) and voice_wav and voice_wav.is_file():
        try:
            import numpy as np
            from faster_whisper import WhisperModel
            wroot = get_storage_root() / "whisper_ct2"
            wroot.mkdir(parents=True, exist_ok=True)
            # Decode via FFmpeg -> 16kHz float32 ndarray (avoids PyAV metadata_errors ABI mismatch)
            ffmpeg_bin = str(get_settings().resolved_ffmpeg_bin)
            pcm = subprocess.check_output(
                [ffmpeg_bin, "-v", "error", "-i", str(voice_wav), "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "1", "-ar", "16000", "pipe:1"],
                timeout=30,
            )
            audio_arr = np.frombuffer(pcm, dtype=np.float32)
            # CPU int8 keeps GPU completely untouched after VoxCPM2 unload!
            model = WhisperModel("base", device="cpu", compute_type="int8", download_root=str(wroot), local_files_only=offline_mode)
            script_hint = str(plan.get("narration_full") or "").strip()[:400] or None
            segments, _info = model.transcribe(
                audio_arr,
                language="tr" if language.startswith("tr") else "en",
                word_timestamps=True,
                vad_filter=True,
                initial_prompt=script_hint,
            )
            srt_lines: list[str] = []
            idx = 1
            for seg in segments:
                txt = (seg.text or "").strip()
                if not txt:
                    continue
                srt_lines.append(f"{idx}\n{_fmt_srt_time(seg.start)} --> {_fmt_srt_time(seg.end)}\n{txt}\n")
                idx += 1
                for w in getattr(seg, "words", []) or []:
                    words_out.append({"word": (w.word or "").strip(), "start": round(w.start, 3), "end": round(w.end, 3)})
            if srt_lines:
                srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
                asr_engine = "faster-whisper:base-cpu-int8"
        except Exception:
            pass

    if not srt_path.is_file() or srt_path.stat().st_size < 10:
        # Clean deterministic timing fallback
        cur = 0.0
        lines: list[str] = []
        for i, sc in enumerate(plan.get("scenes") or [], start=1):
            d = float(sc.get("duration_sec") or 3.5)
            txt = (sc.get("narration_segment") or "").strip()
            if txt:
                lines.append(f"{i}\n{_fmt_srt_time(cur)} --> {_fmt_srt_time(cur + d)}\n{txt}\n")
            cur += d
        srt_path.write_text("\n".join(lines), encoding="utf-8")

    # Write studio-grade bottom-third ASS subtitles (3-5 words per cue)
    ffmpeg = str(get_settings().resolved_ffmpeg_bin)
    _write_clean_ass(ass_path, words_out, srt_path, speaker_chunks=speaker_chunks)

    # Generate warm cinematic offline ambient pad matching actual timed audio length
    timed_total = float(dialogue_timings[-1]["end_sec"]) if dialogue_timings else sum(float(s.get("duration_sec") or 3.5) for s in (plan.get("scenes") or []))
    total_dur = timed_total + 4.0
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i",
            f"aevalsrc=0.06*sin(2*PI*110*t)+0.04*sin(2*PI*164.81*t)+0.03*sin(2*PI*220*t):d={max(8.0, total_dur):.1f}:s=44100",
            "-af", "lowpass=f=700,afade=t=in:st=0:d=1.2",
            str(bgm_path),
        ],
        capture_output=True,
        timeout=45,
        check=False,
    )
    return {
        "srt_path": str(srt_path),
        "ass_path": str(ass_path) if ass_path.is_file() else str(srt_path),
        "bgm_path": str(bgm_path) if bgm_path.is_file() else None,
        "word_count": len(words_out),
        "words_sample": words_out[:25],
        "asr_engine": asr_engine,
    }


def run_nextgen_video_pipeline(
    request: dict[str, Any],
    work_dir: Path,
    *,
    progress_cb: Callable[[str, float, str], None] | None = None,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Execute full crash-resumable Stage 1..7 pipeline and save immutable empirical report."""
    work_dir.mkdir(parents=True, exist_ok=True)
    ckpt_path = work_dir / "checkpoint.json"
    ckpt = _load_checkpoint(ckpt_path)

    studio_id = str(request.get("studio_id") or ckpt.get("studio_id") or "realistic_video")
    style_id = str(request.get("style_id") or ckpt.get("style_id") or "photorealistic")
    profile_name = str(request.get("profile") or ckpt.get("profile") or "balanced")
    aspect_ratio = str(request.get("aspect_ratio") or ckpt.get("aspect_ratio") or "9:16")
    output_format = str(request.get("output_format") or ckpt.get("output_format") or "1080x1920")
    container = str(request.get("container") or ckpt.get("container") or "mp4").lower()
    language = str(request.get("language") or ckpt.get("language") or "tr").lower()
    duration_sec = max(10, int(request.get("duration_sec") or ckpt.get("duration_sec") or 30))
    offline_mode = bool(request.get("offline_mode", ckpt.get("offline_mode", False)))
    skip_voice = bool(request.get("skip_voice", False))
    use_reference_image = bool(request.get("use_reference_image", False))
    simulate_crash_after_scene = request.get("simulate_crash_after_scene")

    profile = resolve_performance_profile(profile_name, aspect_ratio=aspect_ratio, overrides=request.get("profile_overrides"))
    target_w, target_h = resolve_output_dimensions(output_format, aspect_ratio)

    char_id = request.get("character_id") or (ckpt.get("character") or {}).get("id")
    character = get_character(str(char_id)) if char_id else None
    if character is None:
        if ckpt.get("character"):
            character = ckpt["character"]
        else:
            character = build_bible_from_story(str(request.get("topic") or "Kahraman"), f"{studio_id}_{style_id}")

    ckpt.setdefault("job_id", job_id)
    ckpt.update(
        {
            "studio_id": studio_id,
            "style_id": style_id,
            "profile": profile["id"],
            "aspect_ratio": aspect_ratio,
            "output_format": output_format,
            "container": container,
            "language": language,
            "duration_sec": duration_sec,
            "offline_mode": offline_mode,
            "character": character,
            "profile_resolved": profile,
            "completed_stages": ckpt.get("completed_stages") or [],
            "scene_results": ckpt.get("scene_results") or {},
            "stage_telemetry": ckpt.get("stage_telemetry") or [],
            "updated_at_utc": datetime.now(UTC).isoformat(),
        }
    )
    _atomic_write_json(ckpt_path, ckpt)

    orch = get_orchestrator()
    orch.clear_flags()

    # ── STAGE 1: AI Creative Director ──────────────────────────────────────────
    if "director_llm" in ckpt["completed_stages"] and (work_dir / "director_plan.json").is_file():
        plan = json.loads((work_dir / "director_plan.json").read_text(encoding="utf-8"))
        _emit(progress_cb, "Konu analizi", 12.0, "Checkpoint bulundu: Yönetmen planı yüklendi.")
    else:
        _emit(progress_cb, "Konu analizi", 8.0, "AI Creative Director senaryo ve Character Bible oluşturuyor...")
        plan = _run_stage1_director(request, studio_id=studio_id, style_id=style_id, character=character, work_dir=work_dir, job_id=job_id)
        ckpt["completed_stages"].append("director_llm")
        ckpt["plan_path"] = str(work_dir / "director_plan.json")
        _atomic_write_json(ckpt_path, ckpt)

    # ── STAGE 2: Reference Image Studio ────────────────────────────────────────
    ref_img_path: Path | None = Path(ckpt["reference_image"]) if ckpt.get("reference_image") and Path(ckpt["reference_image"]).is_file() else None
    if "reference_images" not in ckpt["completed_stages"]:
        if use_reference_image and not offline_mode:
            _emit(progress_cb, "Senaryo yazımı", 18.0, "Karakter tutarlılığı için referans görsel üretiliyor...")
            ref_img_path = _run_stage2_reference_image(plan, work_dir=work_dir, offline_mode=offline_mode, width=profile["width"], height=profile["height"], job_id=job_id)
        if ref_img_path:
            ckpt["reference_image"] = str(ref_img_path)
        ckpt["completed_stages"].append("reference_images")
        _atomic_write_json(ckpt_path, ckpt)

    # ── STAGE 3: Wan 2.2 Video Engine (Single ComfyUI Session Across Scenes) ──
    scenes = plan.get("scenes") or []
    scenes_dir = work_dir / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)

    pending_indices = [
        sc["scene_index"]
        for sc in scenes
        if not (
            str(sc["scene_index"]) in ckpt["scene_results"]
            and ckpt["scene_results"][str(sc["scene_index"])].get("qc_passed")
            and Path(ckpt["scene_results"][str(sc["scene_index"])].get("clip_path", "")).is_file()
        )
    ]

    if pending_indices:
        eng = get_wan22_engine()

        def _run_all_pending_scenes(_ctx: Any) -> list[dict[str, Any]]:
            generated_now: list[dict[str, Any]] = []
            total_s = len(scenes)
            for idx in pending_indices:
                sc = scenes[idx]
                pct = 20.0 + (idx / max(1, total_s)) * 42.0
                _emit(progress_cb, "Görsel üretimi", pct, f"Wan 2.2 Sahne {idx + 1}/{total_s} üretiliyor ({studio_id}/{style_id})...")

                clip_path = scenes_dir / f"scene_{idx:03d}.mp4"
                last_qc: dict[str, Any] = {}
                last_gen: dict[str, Any] = {}
                success = False

                # Exact timing parity: frame_count frames stretched smoothly onto exact scene duration_sec if needed
                for attempt in range(1, 4):  # max 3 automatic QC retries per scene
                    if orch._cancelled:
                        raise RuntimeError("Üretim kullanıcı tarafından iptal edildi.")
                    seed = int(sc.get("seed") or 42000) + (attempt - 1) * 997
                    last_gen = eng.generate_scene_clip(
                        positive_prompt=sc["positive_prompt"],
                        negative_prompt=sc["negative_prompt"],
                        output_mp4=clip_path,
                        width=profile["width"],
                        height=profile["height"],
                        length=profile["frame_count"],
                        fps=profile["fps_native"],
                        steps=profile["steps"],
                        cfg=profile["cfg"],
                        seed=seed,
                        wan_model_id=profile["wan_model_id"],
                        start_image_path=ref_img_path if (idx == 0 and ref_img_path is not None) else None,
                    )
                    last_qc = inspect_scene_clip(clip_path, reference_image=ref_img_path)
                    if last_qc.get("passed"):
                        success = True
                        break

                rec = {
                    "scene_index": idx,
                    "clip_path": str(clip_path),
                    "seed": last_gen.get("seed"),
                    "prompt": sc["positive_prompt"],
                    "qc_passed": success,
                    "qc": last_qc,
                    "gen": last_gen,
                }
                ckpt["scene_results"][str(idx)] = rec
                _atomic_write_json(ckpt_path, ckpt)
                generated_now.append(rec)

                if not success:
                    raise RuntimeError(
                        f"Sahne {idx + 1} 3 otomatik denemeye rağmen kalite kontrolünden geçemedi: {last_qc.get('failures')}"
                    )

                if simulate_crash_after_scene is not None and idx == int(simulate_crash_after_scene):
                    raise RuntimeError(f"SIMULATED_CRASH_AFTER_SCENE_{idx}")

            return generated_now

        stage3_res = orch.execute_managed_stage(
            model_id=f"Wan2.2-TI2V-5B ({profile['wan_model_id']})",
            engine="comfyui_wan22",
            job_id=job_id,
            min_free_vram_mb=4600,
            unload_after=True,
            load_fn=lambda: eng.ensure_started(vram_flags=profile["comfy_vram_flags"], job_id=job_id),
            run_fn=_run_all_pending_scenes,
            unload_fn=lambda: eng.stop(),
        )
        ckpt["stage_telemetry"].append({"stage": "wan22_video", "elapsed_sec": stage3_res["elapsed_sec"], "peak": stage3_res["peak_metrics"], "release_proof": stage3_res["release_proof"]})
        if "wan22_video" not in ckpt["completed_stages"]:
            ckpt["completed_stages"].append("wan22_video")
        _atomic_write_json(ckpt_path, ckpt)
    elif "wan22_video" not in ckpt["completed_stages"]:
        ckpt["completed_stages"].append("wan22_video")
        _atomic_write_json(ckpt_path, ckpt)

    scene_clips = [Path(ckpt["scene_results"][str(sc["scene_index"])]["clip_path"]) for sc in scenes]

    # ── STAGE 4: Professional Voice Studio (VoxCPM2) ───────────────────────────
    voice_wav_path: Path | None = Path(ckpt["voice_wav"]) if ckpt.get("voice_wav") and Path(ckpt["voice_wav"]).is_file() else None
    if not skip_voice and "voice_tts" not in ckpt["completed_stages"]:
        _emit(progress_cb, "Seslendirme", 68.0, "VoxCPM2 duygulu seslendirme sentezleniyor...")
        voice_id = str(request.get("voice_id") or ("tr_voxcpm2_belgesel_erkek" if language.startswith("tr") else "tr_voxcpm2_hikaye_kadin"))
        voice_wav_path = _run_stage4_voiceover(
            plan,
            work_dir=work_dir,
            language=language,
            voice_id=voice_id,
            voice_profile_id=request.get("voice_profile_id"),
            emotion=str(request.get("emotion") or "dogal_anlatici"),
            audio_prompt_path=request.get("audio_prompt_path"),
            prompt_text=request.get("prompt_text"),
            job_id=job_id,
        )
        ckpt["voice_wav"] = str(voice_wav_path)
        ckpt["completed_stages"].append("voice_tts")
        _atomic_write_json(ckpt_path, ckpt)

    # ── STAGE 5: Subtitle & Audio Studio ───────────────────────────────────────
    sub_meta = ckpt.get("subtitle_meta") or {}
    if "subtitle_audio" not in ckpt["completed_stages"]:
        _emit(progress_cb, "Seslendirme", 76.0, "Kelime düzeyinde altyazı ve arka plan ses miksajı hazırlanıyor...")
        sub_meta = _run_stage5_subtitles_and_bgm(voice_wav=voice_wav_path, plan=plan, work_dir=work_dir, language=language, offline_mode=offline_mode)
        ckpt["subtitle_meta"] = sub_meta
        ckpt["completed_stages"].append("subtitle_audio")
        _atomic_write_json(ckpt_path, ckpt)

    # ── STAGE 6: AI Enhancement (Real-ESRGAN 1080p / 4K if enabled) ────────────
    enhanced_clips = scene_clips
    if "ai_enhancement" not in ckpt["completed_stages"]:
        if profile.get("upscale_to_1080p"):
            _emit(progress_cb, "Kurgu ve final", 82.0, "Real-ESRGAN x4plus ile sahneler 1080p çözünürlüğe yükseltiliyor...")
            enhanced_clips = upscale_scenes_batch_realesrgan_comfy(
                scene_clips,
                work_dir / "enhanced_scenes",
                target_w=target_w,
                target_h=target_h,
                fps_out=int(profile["fps_native"]),
                smooth_motion=False,
                job_id=job_id,
            )
            ckpt["enhanced_clips"] = [str(p) for p in enhanced_clips]
        ckpt["completed_stages"].append("ai_enhancement")
        _atomic_write_json(ckpt_path, ckpt)
    elif ckpt.get("enhanced_clips"):
        enhanced_clips = [Path(p) for p in ckpt["enhanced_clips"] if Path(p).is_file()] or scene_clips

    # Conform each unique enhanced/raw scene smoothly to its target scene duration @ 24fps AFTER upscale
    ffmpeg_bin = str(get_settings().resolved_ffmpeg_bin)
    timed_dir = work_dir / "timed_scenes"
    timed_dir.mkdir(parents=True, exist_ok=True)
    conformed_clips: list[Path] = []
    for sc, clip_src in zip(scenes, enhanced_clips, strict=False):
        out_t = timed_dir / f"timed_{sc['scene_index']:03d}.mp4"
        raw_dur = probe_video_stream(clip_src).get("duration_sec") or 2.0
        target_d = max(raw_dur, float(sc.get("duration_sec") or 3.5))
        stretch = min(1.85, max(1.0, target_d / max(0.5, raw_dur)))
        if stretch > 1.02 or (probe_video_stream(clip_src).get("r_frame_rate") != "24/1"):
            subprocess.run(
                [ffmpeg_bin, "-y", "-i", str(clip_src), "-vf", f"setpts={stretch:.4f}*PTS,fps=24", "-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19", "-pix_fmt", "yuv420p", str(out_t)],
                capture_output=True,
                timeout=90,
                check=False,
            )
            if out_t.is_file() and out_t.stat().st_size > 1000:
                conformed_clips.append(out_t)
                continue
        conformed_clips.append(clip_src)

    # ── STAGE 7: Final Render Engine & Empirical QC ────────────────────────────
    _emit(progress_cb, "Kurgu ve final", 92.0, "Nihai render, altyazı birleştirme ve kalite kontrolü çalışıyor...")
    ext = container if container in ("mp4", "webm", "mov") else "mp4"
    master_out = work_dir / f"master.{ext}"
    sub_file = Path(sub_meta["ass_path"]) if sub_meta.get("ass_path") and Path(sub_meta["ass_path"]).is_file() else None
    bgm_file = Path(sub_meta["bgm_path"]) if sub_meta.get("bgm_path") and Path(sub_meta["bgm_path"]).is_file() else None

    render_res = assemble_final_video(
        scene_clips=conformed_clips,
        output_path=master_out,
        target_w=target_w,
        target_h=target_h,
        fps_out=24,
        voice_audio_path=voice_wav_path,
        bgm_audio_path=bgm_file,
        subtitle_path=sub_file,
        container_format=ext,
        target_duration_sec=float(duration_sec),
    )

    sheet_path = work_dir / "contact_sheet.png"
    make_contact_sheet(master_out, sheet_path, cols=4, rows=2)

    final_qc = inspect_final_render(
        master_out,
        expect_audio=True,
        expect_min_width=min(720, target_w, target_h),
        subtitle_path=sub_file,
    )

    ckpt["completed_stages"].append("final_render_qc")
    ckpt["master_output"] = str(master_out)
    ckpt["contact_sheet"] = str(sheet_path) if sheet_path.is_file() else None
    ckpt["final_qc"] = final_qc
    _atomic_write_json(ckpt_path, ckpt)

    report = {
        "job_id": job_id,
        "title": plan["title"],
        "studio_id": studio_id,
        "style_id": style_id,
        "profile": profile["id"],
        "language": language,
        "master_path": str(master_out),
        "contact_sheet_path": str(sheet_path) if sheet_path.is_file() else None,
        "voice_wav_path": str(voice_wav_path) if voice_wav_path else None,
        "subtitle_path": str(sub_file) if sub_file else None,
        "character_bible": character,
        "render": render_res,
        "qc": final_qc,
        "scenes_count": len(scene_clips),
        "orchestrator_history": orch.snapshot()["recent_history"][-15:],
        "checkpoint_path": str(ckpt_path),
    }
    _atomic_write_json(work_dir / "pipeline_report.json", report)
    _emit(progress_cb, "Kurgu ve final", 100.0, f"Tamamlandı! Kalite puanı: {final_qc.get('technical_score')}")
    return report
