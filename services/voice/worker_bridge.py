r"""Persistent isolated-venv JSONL worker for Turkish TTS engines.

Supported isolated engines:
- `voxcpm2` (Apache-2.0 · 48kHz · Voice Design + Controllable & Ultimate Zero-Shot Cloning)
- `voxcpm2_ahenk` (Apache-2.0 + CC-BY-4.0 · 48kHz · VoxCPM2 + Ahenk Turkish LoRA, 6 emotions + mı/mi intonation)
- `ema_lightning` (Apache-2.0 · 48kHz · Legacy lightweight narrator)
- `chatterbox_v3` (MIT · 24kHz · Legacy multilingual cloner)
- `moss_nano` (Apache-2.0 · 48kHz CPU · Legacy 100M ONNX)
- `freya_small` (Apache-2.0 · 48kHz · Legacy 183M experimental)

Executed strictly inside each engine's own isolated Python 3.11 venv (`E:\AI_Models\tts_envs\voxcpm2`
or `runtime\tts_envs\<env>`) with `HF_HOME` pointed at its configured cache directory.
"""

from __future__ import annotations

import gc
import inspect
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
import torch


def _emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


_CREATOR_TO_AHENK_EMOTION: dict[str, str] = {
    "dogal_anlatici": "calm",
    "kararli": "angry",
    "sakin_aciklama": "calm",
    "gizem": "calm",
    "korku_fisilti": "calm",
    "calm_mystery": "calm",
    "sicaklik": "empathetic",
    "sicak_samimi": "empathetic",
    "uzgunluk": "sad",
    "heyecan": "cheerful",
    "heyecanli": "cheerful",
    "enerjik_belgesel": "cheerful",
    "hayranlik": "cheerful",
    "mizah": "laughing",
    "saskinlik": "surprised",
    "merak": "surprised",
    "curiosity": "surprised",
    "shock": "surprised",
    "gerilim": "angry",
    "rising_tension": "angry",
    # Direct Ahenk keys
    "angry": "angry",
    "cheerful": "cheerful",
    "sad": "sad",
    "calm": "calm",
    "surprised": "surprised",
    "empathetic": "empathetic",
    "laughing": "laughing",
}

_AHENK_EMOTION_CFG: dict[str, float] = {
    "angry": 2.40,
    "cheerful": 2.30,
    "surprised": 2.35,
    "laughing": 2.30,
    "sad": 2.15,
    "empathetic": 2.10,
    "calm": 2.05,
}

_CREATOR_TO_VOXCPM_STYLE: dict[str, str] = {
    "dogal_anlatici": "natural clear Turkish narrator, studio quality",
    "merak": "curious and engaging tone, rising intrigue",
    "gizem": "mysterious, calm and slightly hushed cinematic tone",
    "sicaklik": "warm, friendly and empathetic tone",
    "sicak_samimi": "warm, sincere, friendly and heartfelt tone",
    "gerilim": "tense, urgent and dramatic documentary tone",
    "korku_fisilti": "low, tense, hushed whispery tone",
    "heyecan": "energetic, excited and enthusiastic tone",
    "heyecanli": "energetic, excited and vibrant documentary storytelling tone",
    "hayranlik": "awestruck, inspiring and admiring cinematic tone",
    "saskinlik": "astonished, surprised tone with expressive emphasis",
    "uzgunluk": "soft, somber and emotional slow tone",
    "mizah": "playful, light and cheerful tone",
    "sakin_aciklama": "calm, articulate and clear explainer tone",
    "kararli": "confident, authoritative and decisive narrator tone",
    "enerjik_belgesel": "energetic modern documentary narrator, crisp pacing",
    "calm_mystery": "mysterious, calm and slightly hushed cinematic tone",
    "curiosity": "curious and engaging tone, rising intrigue",
    "rising_tension": "tense, urgent and dramatic documentary tone",
    "shock": "astonished, surprised tone with sharp dramatic emphasis",
    "determination": "confident, authoritative and decisive narrator tone",
    "urgency": "urgent, breathless high-stakes thriller narrator tone",
    "urgent_radio": "tense urgent radio dispatch voice",
}

_CREATOR_TO_VOXCPM_ANCHOR_EMOTION: dict[str, str] = {
    "dogal_anlatici": "calm, warm and articulate storytelling tone",
    "merak": "curious, intrigued storytelling tone",
    "gizem": "mysterious, low and hushed cinematic tone",
    "sicaklik": "warm, sincere and gentle tone",
    "sicak_samimi": "warm, sincere and gentle tone",
    "gerilim": "tense, dramatic and urgent suspenseful tone",
    "korku_fisilti": "soft, hushed tense whisper tone",
    "heyecan": "energetic, vivid and engaging tone",
    "heyecanli": "energetic, vivid and engaging tone",
    "enerjik_belgesel": "energetic, vivid and engaging tone",
    "hayranlik": "awestruck, inspiring cinematic tone",
    "saskinlik": "surprised, expressive dramatic tone",
    "uzgunluk": "soft, somber and emotional tone",
    "mizah": "playful, light and cheerful tone",
    "sakin_aciklama": "calm, warm and articulate storytelling tone",
    "kararli": "confident, firm and decisive tone",
    "calm_mystery": "mysterious, low and hushed cinematic tone",
    "curiosity": "curious, intrigued storytelling tone",
    "rising_tension": "tense, dramatic and urgent suspenseful tone",
    "shock": "surprised, expressive dramatic tone",
    "determination": "confident, firm and decisive tone",
    "urgency": "tense, dramatic and urgent suspenseful tone",
    "urgent_radio": "tense, dramatic and urgent suspenseful tone",
}

_VOXCPM2_EMOTION_CFG: dict[str, float] = {
    "dogal_anlatici": 2.0,
    "sakin_aciklama": 2.0,
    "sicaklik": 2.1,
    "sicak_samimi": 2.1,
    "uzgunluk": 2.1,
    "calm_mystery": 2.1,
    "merak": 2.2,
    "gizem": 2.2,
    "kararli": 2.2,
    "korku_fisilti": 2.15,
    "mizah": 2.2,
    "gerilim": 2.3,
    "heyecan": 2.3,
    "heyecanli": 2.3,
    "enerjik_belgesel": 2.3,
    "hayranlik": 2.25,
    "saskinlik": 2.3,
    "rising_tension": 2.3,
    "curiosity": 2.2,
    "shock": 2.3,
    "determination": 2.2,
    "urgency": 2.35,
}

_TR_VOICE_PROMPT_KEYWORDS = (
    "erkek", "kadin", "derin", "tok", "sakin", "gerilim", "belgesel", "hikaye",
    "sicak", "genc", "yasli", "olgun", "fisilti", "heyecanli", "sinematik",
    "anlatici", "enerjik", "samimi", "kalin", "ince", "hizli", "yavas",
    "dramatik", "gizemli", "duygulu", "yumusak", "sert", "puruzlu", "net",
    "berrak", "karizmatik", "dogal", "podcast", "haber", "spiker", "uzgun",
    "duygusal", "kararli", "otoriter", "neseli",
)

_TR_TO_EN_VOICE_TRAITS: list[tuple[str, str]] = [
    ("erkek", "male"),
    ("kadin", "female"),
    ("genc", "young"),
    ("olgun", "mature"),
    ("yasli", "older wise"),
    ("derin", "deep"),
    ("tok", "resonant baritone"),
    ("kalin", "low-pitched"),
    ("ince", "bright higher-pitched"),
    ("yumusak", "soft gentle"),
    ("sert", "firm authoritative"),
    ("puruzlu", "slightly raspy"),
    ("sicak", "warm"),
    ("berrak", "crisp articulate"),
    ("net", "crisp articulate"),
    ("karizmatik", "charismatic"),
    ("dogal", "natural"),
    ("belgesel", "documentary narrator"),
    ("hikaye", "storyteller"),
    ("anlatici", "narrator"),
    ("podcast", "podcast host"),
    ("haber", "news anchor"),
    ("spiker", "news anchor"),
    ("sinematik", "cinematic"),
    ("sinema", "cinematic"),
    ("gerilim", "tense thriller suspense"),
    ("gizemli", "mysterious hushed"),
    ("gizem", "mysterious hushed"),
    ("dramatik", "dramatic expressive"),
    ("sakin", "calm composed"),
    ("heyecanli", "energetic excited"),
    ("enerjik", "high-energy dynamic"),
    ("samimi", "friendly intimate"),
    ("fisilti", "hushed whispery"),
    ("uzgun", "emotional somber"),
    ("duygusal", "emotional somber"),
    ("duygulu", "expressive emotional"),
    ("hizli", "brisk punchy pacing"),
    ("yavas", "deliberate unhurried pacing"),
    ("kararli", "confident authoritative"),
    ("otoriter", "confident authoritative"),
    ("neseli", "cheerful lively"),
]


def _normalize_voxcpm2_voice_prompt(prompt: str) -> str:
    raw = (prompt or "").strip("() \t\r\n")
    if not raw:
        return "A warm, expressive Turkish narrator, crisp studio microphone clarity"
    folded = (
        raw.lower()
        .replace("ı", "i")
        .replace("İ", "i")
        .replace("ğ", "g")
        .replace("ü", "u")
        .replace("ş", "s")
        .replace("ö", "o")
        .replace("ç", "c")
        .replace("â", "a")
    )
    has_tr_keyword = any(re.search(rf"\b{kw}\b", folded) for kw in _TR_VOICE_PROMPT_KEYWORDS)
    if raw.isascii() and not has_tr_keyword:
        return raw

    traits: list[str] = []
    seen: set[str] = set()
    for tr_kw, en_trait in _TR_TO_EN_VOICE_TRAITS:
        if re.search(rf"\b{tr_kw}\b", folded) and en_trait not in seen:
            traits.append(en_trait)
            seen.add(en_trait)
    if not traits:
        return "A warm, expressive Turkish narrator, crisp studio microphone clarity"
    return f"A {', '.join(traits)}, Turkish voice, studio microphone clarity"


class IsolatedTTSRunner:
    def __init__(self, engine: str, app_root: Path) -> None:
        self.engine = engine
        self.app_root = app_root
        self.model: Any = None
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.sample_rate = 48000
        self._ahenk_helpers: dict[str, Any] = {}

    def _ensure_loaded(self) -> float:
        if self.model is not None:
            return 0.0
        t0 = time.perf_counter()

        if self.engine == "voxcpm2":
            from voxcpm import VoxCPM

            self.model = VoxCPM.from_pretrained(os.environ.get("VF_VOX_LOCAL_PATH") or "openbmb/VoxCPM2", load_denoiser=False, optimize=False)
            self.sample_rate = int(getattr(self.model.tts_model, "sample_rate", 48000))
            self._load_optional_trnorm()

        elif self.engine == "voxcpm2_ahenk":
            from huggingface_hub import snapshot_download
            from voxcpm import VoxCPM
            from voxcpm.model.voxcpm import LoRAConfig

            repo_dir = snapshot_download(
                "ozgurguler/ahenk-tts-tr",
                allow_patterns=["lora_*", "*.py", "instructions_tr.json", "config.json"],
            )
            if repo_dir not in sys.path:
                sys.path.insert(0, repo_dir)
            import instruction_pick
            import pause_clean

            lora_cfg = json.loads(Path(repo_dir, "lora_config.json").read_text(encoding="utf-8"))["lora_config"]
            self.model = VoxCPM.from_pretrained(
                "openbmb/VoxCPM2",
                load_denoiser=False,
                optimize=False,
                lora_config=LoRAConfig(**lora_cfg),
                lora_weights_path=repo_dir,
            )
            self.sample_rate = int(getattr(self.model.tts_model, "sample_rate", 48000))
            self._ahenk_helpers = {
                "pick": instruction_pick.pick,
                "compose": instruction_pick.compose,
                "clean": pause_clean.clean,
            }
            self._load_optional_trnorm()

        elif self.engine == "ema_lightning":
            from ema_lightning import EMA

            self.model = EMA()
            self.sample_rate = 48000

        elif self.engine == "chatterbox_v3":
            from chatterbox.mtl_tts import ChatterboxMultilingualTTS

            self.model = ChatterboxMultilingualTTS.from_pretrained(device=self.device, t3_model="v3")
            self.sample_rate = int(self.model.sr)

        elif self.engine == "freya_small":
            tp_base = Path(os.environ.get("VF_THIRD_PARTY_DIR") or (self.app_root / "third_party"))
            freya_repo = str(tp_base / "FreyaTTS")
            if freya_repo not in sys.path:
                sys.path.insert(0, freya_repo)
            from freyatts import FreyaTTS

            self.model = FreyaTTS.from_pretrained("freyavoice/freya-tts", device=self.device)
            self.sample_rate = 48000

        elif self.engine == "moss_nano":
            tp_base = Path(os.environ.get("VF_THIRD_PARTY_DIR") or (self.app_root / "third_party"))
            moss_repo = str(tp_base / "MOSS-TTS-Nano")
            if moss_repo not in sys.path:
                sys.path.insert(0, moss_repo)
            import torchaudio

            def _sf_torchaudio_load(uri: Any, *args: Any, **kwargs: Any):
                data, sr = sf.read(str(uri), dtype="float32", always_2d=True)
                return torch.from_numpy(data.T.copy()), int(sr)

            torchaudio.load = _sf_torchaudio_load  # type: ignore[assignment]
            from onnx_tts_runtime import OnnxTtsRuntime

            models_base = Path(os.environ.get("VF_MODELS_DIR") or (self.app_root / "data" / "models"))
            model_dir = models_base / "moss_nano_onnx"
            self.model = OnnxTtsRuntime(
                model_dir=model_dir,
                thread_count=6,
                execution_provider="cpu",
                output_dir=self.app_root / "data" / "voice_cache",
            )
            self.sample_rate = 48000
            self.device = "cpu"
        else:
            raise ValueError(f"Unsupported engine: {self.engine}")
        return round(time.perf_counter() - t0, 3)

    def _load_optional_trnorm(self) -> None:
        try:
            from trnorm import normalize as trnorm_normalize

            self._ahenk_helpers["trnorm"] = trnorm_normalize
        except Exception:
            pass

    def unload(self) -> dict[str, Any]:
        was_loaded = self.model is not None
        self.model = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        return {"ok": True, "unloaded": was_loaded, "engine": self.engine}

    def synthesize(self, req: dict[str, Any]) -> dict[str, Any]:
        text = str(req.get("text") or "").strip()
        out_path = Path(str(req["out_path"]))
        language = str(req.get("language") or "tr").lower()
        seed = int(req.get("seed", 42))
        speed = float(req.get("speed", 1.0))
        exaggeration = float(req.get("exaggeration", 0.58))
        cfg_weight = float(req.get("cfg_weight", 0.42))
        steps = int(req.get("steps", 12))
        emotion = str(req.get("emotion") or "dogal_anlatici").strip()
        voice_prompt = str(req.get("voice_prompt") or "").strip()
        audio_prompt = req.get("audio_prompt_path")
        prompt_text = str(req.get("prompt_text") or "").strip()

        if not text:
            raise ValueError("Empty text for TTS synthesis")
        if not language.startswith("tr") and self.engine in ("ema_lightning", "freya_small", "voxcpm2_ahenk"):
            raise ValueError(f"{self.engine} is Turkish-only; requested language={language}")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_wav = out_path.with_suffix(".tmp.wav")

        load_sec = self._ensure_loaded()
        t0 = time.perf_counter()

        applied_params: dict[str, Any] = {"engine": self.engine, "device": self.device, "language": language, "seed": seed}
        unsupported_params: list[str] = []
        word_timings: list[dict[str, Any]] = []

        if self.engine == "voxcpm2":
            torch.manual_seed(seed)
            if self.device == "cuda":
                torch.cuda.manual_seed_all(seed)
            trnorm_fn = self._ahenk_helpers.get("trnorm")
            norm_text = trnorm_fn(text) if (callable(trnorm_fn) and language.startswith("tr")) else text
            default_cfg = _VOXCPM2_EMOTION_CFG.get(emotion, 2.1)
            cfg_val = max(1.2, min(3.5, float(req.get("cfg_value", default_cfg))))
            inf_steps = max(8, min(24, int(req.get("steps", 16))))

            gen_kwargs: dict[str, Any] = {
                "cfg_value": cfg_val,
                "inference_timesteps": inf_steps,
                "normalize": False,
            }
            # Pass seed, badcase anti-hesitation filter & safe latency caps
            try:
                sig = inspect.signature(self.model.generate)
                if "seed" in sig.parameters:
                    gen_kwargs["seed"] = seed
                if "retry_badcase" in sig.parameters:
                    gen_kwargs["retry_badcase"] = bool(req.get("retry_badcase", True))
                if "retry_badcase_max_times" in sig.parameters:
                    gen_kwargs["retry_badcase_max_times"] = 2
                if "retry_badcase_ratio_threshold" in sig.parameters:
                    gen_kwargs["retry_badcase_ratio_threshold"] = 5.5
                if "max_len" in sig.parameters:
                    gen_kwargs["max_len"] = max(140, min(480, int(len(norm_text) * 2.8)))
            except Exception:
                pass

            if audio_prompt and Path(str(audio_prompt)).is_file():
                gen_kwargs["reference_wav_path"] = str(audio_prompt)
                if prompt_text:
                    # Ultimate Cloning: exact transcript + reference clip for highest fidelity
                    gen_kwargs["prompt_wav_path"] = str(audio_prompt)
                    gen_kwargs["prompt_text"] = prompt_text
                    applied_params["clone_mode"] = "ultimate_cloning"
                    final_text = norm_text
                else:
                    # Controllable Voice Anchor: preserve locked speaker timbre + concise emotion cue
                    applied_params["clone_mode"] = "controllable_cloning"
                    cue = _CREATOR_TO_VOXCPM_ANCHOR_EMOTION.get(emotion, "natural expressive storytelling tone")
                    applied_params["anchor_emotion"] = cue
                    final_text = f"({cue}) {norm_text}"
            else:
                # Voice Design: natural-language persona + non-duplicating emotion control
                base_persona = _normalize_voxcpm2_voice_prompt(voice_prompt)
                emo_cue = _CREATOR_TO_VOXCPM_ANCHOR_EMOTION.get(emotion, "")
                style_desc = f"{base_persona}, {emo_cue}" if emo_cue else base_persona
                final_text = f"({style_desc}) {norm_text}"
                applied_params["voice_design"] = style_desc

            applied_params.update({"cfg_value": cfg_val, "inference_timesteps": inf_steps})
            wav = self.model.generate(text=final_text, **gen_kwargs)
            arr = np.asarray(wav, dtype=np.float32).squeeze()
            sf.write(str(tmp_wav), arr, self.sample_rate, subtype="PCM_16")
            duration_sec = round(len(arr) / float(self.sample_rate), 3)

        elif self.engine == "voxcpm2_ahenk":
            torch.manual_seed(seed)
            if self.device == "cuda":
                torch.cuda.manual_seed_all(seed)
            trnorm_fn = self._ahenk_helpers.get("trnorm")
            pick_fn = self._ahenk_helpers["pick"]
            compose_fn = self._ahenk_helpers["compose"]
            clean_fn = self._ahenk_helpers["clean"]

            norm_text = trnorm_fn(text) if callable(trnorm_fn) else text
            vp_emo = (voice_prompt or "").strip().lower()
            ahenk_emo = vp_emo if vp_emo in _AHENK_EMOTION_CFG else _CREATOR_TO_AHENK_EMOTION.get(emotion, "calm")
            instruction, model_text, picked_lang = pick_fn(ahenk_emo, norm_text, "auto")
            composed = compose_fn(instruction, model_text)

            default_cfg = _AHENK_EMOTION_CFG.get(ahenk_emo, 2.20)
            cfg_val = max(1.2, min(3.5, float(req.get("cfg_value", default_cfg))))
            inf_steps = max(10, min(24, int(req.get("steps", 16))))
            gen_kwargs = {
                "text": composed,
                "cfg_value": cfg_val,
                "inference_timesteps": inf_steps,
                "normalize": False,
            }
            try:
                sig = inspect.signature(self.model.generate)
                if "seed" in sig.parameters:
                    gen_kwargs["seed"] = seed
            except Exception:
                pass
            if audio_prompt:
                unsupported_params.append("audio_prompt_path_lora_locked")

            wav = self.model.generate(**gen_kwargs)
            arr_raw = np.asarray(wav, dtype=np.float32).squeeze()
            try:
                arr = np.asarray(clean_fn(arr_raw, self.sample_rate)[0], dtype=np.float32)
            except Exception:
                arr = arr_raw
            sf.write(str(tmp_wav), arr, self.sample_rate, subtype="PCM_16")
            duration_sec = round(len(arr) / float(self.sample_rate), 3)
            applied_params.update(
                {
                    "ahenk_emotion": ahenk_emo or "plain",
                    "instruction_lang": picked_lang,
                    "cfg_value": cfg_val,
                    "inference_timesteps": inf_steps,
                }
            )

        elif self.engine == "ema_lightning":
            kwargs: dict[str, Any] = {"path": str(tmp_wav), "seed": seed}
            if abs(speed - 1.0) > 0.01:
                try:
                    sp = self.model.say(text, path=str(tmp_wav), seed=seed, speed=max(0.75, min(1.35, speed)))
                    applied_params["speed"] = round(max(0.75, min(1.35, speed)), 3)
                except TypeError:
                    sp = self.model.say(text, **kwargs)
                    unsupported_params.append("speed")
            else:
                sp = self.model.say(text, **kwargs)
                applied_params["speed"] = 1.0
            if req.get("exaggeration") is not None:
                unsupported_params.append("exaggeration")
            if audio_prompt:
                unsupported_params.append("audio_prompt_path")
            self.sample_rate = int(sp.sample_rate)
            duration_sec = round(float(sp.duration), 3)
            word_timings = [
                {"start": round(float(w.start), 3), "end": round(float(w.end), 3), "text": str(w.text)}
                for w in (sp.words or [])
            ]

        elif self.engine == "chatterbox_v3":
            torch.manual_seed(seed)
            if self.device == "cuda":
                torch.cuda.manual_seed_all(seed)
            lang_code = "tr" if language.startswith("tr") else language[:2]
            gen_kwargs = {
                "language_id": lang_code,
                "exaggeration": max(0.15, min(1.2, exaggeration)),
                "cfg_weight": max(0.15, min(0.9, cfg_weight)),
            }
            if audio_prompt and Path(str(audio_prompt)).is_file():
                gen_kwargs["audio_prompt_path"] = str(audio_prompt)
            applied_params.update(gen_kwargs)
            if abs(speed - 1.0) > 0.01:
                unsupported_params.append("speed_native_post_applied")
            wav = self.model.generate(text, **gen_kwargs)
            arr = wav.squeeze().detach().cpu().numpy().astype(np.float32)
            sf.write(str(tmp_wav), arr, self.sample_rate, subtype="PCM_16")
            duration_sec = round(len(arr) / float(self.sample_rate), 3)

        elif self.engine == "freya_small":
            gen_kwargs = {"steps": max(12, min(64, steps)), "seed": seed}
            applied_params.update(gen_kwargs)
            if req.get("exaggeration") is not None:
                unsupported_params.append("exaggeration")
            if audio_prompt:
                unsupported_params.append("audio_prompt_path")
            wav = self.model.synthesize(text, **gen_kwargs)
            self.model.save_wav(wav, str(tmp_wav))
            duration_sec = round(len(wav) / 48000.0, 3)
            self.sample_rate = 48000

        elif self.engine == "moss_nano":
            np.random.seed(seed % (2**31 - 1))
            torch.manual_seed(seed)
            moss_kwargs: dict[str, Any] = {
                "text": text,
                "output_audio_path": str(tmp_wav),
                "sample_mode": "full",
                "do_sample": True,
                "streaming": False,
                "enable_wetext": False,
                "enable_normalize_tts_text": False,
                "seed": seed,
            }
            if audio_prompt and Path(str(audio_prompt)).is_file():
                moss_kwargs["prompt_audio_path"] = str(audio_prompt)
                applied_params["audio_prompt_path"] = str(audio_prompt)
            else:
                builtin = self.model.list_builtin_voices()
                moss_kwargs["voice"] = str(builtin[0]["voice"]) if builtin else None
            if abs(speed - 1.0) > 0.01:
                unsupported_params.append("speed_native")
            result = self.model.synthesize(**moss_kwargs)
            arr_m, sr_m = sf.read(str(result["audio_path"]), dtype="float32")
            self.sample_rate = int(sr_m)
            duration_sec = round(len(arr_m) / float(self.sample_rate), 3)

        os.replace(tmp_wav, out_path)
        synth_sec = round(time.perf_counter() - t0, 3)

        arr_chk, _ = sf.read(str(out_path), dtype="float32")
        peak_amp = round(float(np.max(np.abs(arr_chk))) if len(arr_chk) else 0.0, 4)

        return {
            "ok": True,
            "wav_path": str(out_path),
            "duration_sec": duration_sec,
            "sample_rate": self.sample_rate,
            "load_sec": load_sec,
            "synth_sec": synth_sec,
            "peak_amp": peak_amp,
            "clipped": peak_amp >= 0.995,
            "word_timings": word_timings,
            "applied_params": applied_params,
            "unsupported_params": unsupported_params,
        }


def main() -> None:
    if len(sys.argv) < 3:
        _emit({"ok": False, "error": "Usage: worker_bridge.py <engine> <app_root>"})
        sys.exit(2)
    engine = sys.argv[1]
    app_root = Path(sys.argv[2])
    runner = IsolatedTTSRunner(engine, app_root)
    _emit({"ok": True, "ready": True, "engine": engine, "device": runner.device})

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
            cmd = req.get("cmd")
            if cmd == "ping":
                _emit({"ok": True, "engine": engine, "device": runner.device, "loaded": runner.model is not None})
            elif cmd == "unload":
                _emit(runner.unload())
            elif cmd == "synthesize":
                _emit(runner.synthesize(req))
            elif cmd == "shutdown":
                runner.unload()
                _emit({"ok": True, "shutdown": True})
                break
            else:
                _emit({"ok": False, "error": f"Unknown command: {cmd}"})
        except torch.cuda.OutOfMemoryError as exc:
            runner.unload()
            _emit({"ok": False, "error_code": "CUDA_OOM", "error": str(exc)})
        except Exception as exc:
            _emit({"ok": False, "error_code": "SYNTH_ERROR", "error": str(exc)})


if __name__ == "__main__":
    main()
