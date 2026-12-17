"""Local-first audio production package: procedural CC0 synth, offline TTS, faster-whisper ASR, FFmpeg mixer."""

from __future__ import annotations

from engines.audio.asr import (
    ASRError,
    ASRResult,
    ASRSegment,
    ASRUnavailableError,
    SubtitleCue,
    compute_cer,
    compute_wer,
    export_srt_and_vtt,
    generate_subtitles_from_beats,
    resolve_local_whisper_model,
    transcribe_audio,
)
from engines.audio.mixer import (
    AudioMixError,
    AudioMixResult,
    LoudnessMetrics,
    measure_ebur128_loudness,
    mix_audio_stems,
)
from engines.audio.synth import (
    SAMPLE_RATE,
    AudioCueEvent,
    AudioSynthResult,
    cues_from_timeline_shots,
    synthesize_soundtrack,
)
from engines.audio.tts import (
    TTSError,
    TTSResult,
    list_local_voices,
    synthesize_narration,
)

__all__ = [
    "SAMPLE_RATE",
    "ASRError",
    "ASRResult",
    "ASRSegment",
    "ASRUnavailableError",
    "AudioCueEvent",
    "AudioMixError",
    "AudioMixResult",
    "AudioSynthResult",
    "LoudnessMetrics",
    "SubtitleCue",
    "TTSError",
    "TTSResult",
    "compute_cer",
    "compute_wer",
    "cues_from_timeline_shots",
    "export_srt_and_vtt",
    "generate_subtitles_from_beats",
    "list_local_voices",
    "measure_ebur128_loudness",
    "mix_audio_stems",
    "resolve_local_whisper_model",
    "synthesize_narration",
    "synthesize_soundtrack",
    "transcribe_audio",
]
