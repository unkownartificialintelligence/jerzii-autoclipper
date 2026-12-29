"""Speech-to-text with word timings (faster-whisper, runs on CPU, free)."""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)


@lru_cache(maxsize=2)
def _model(name: str):
    from faster_whisper import WhisperModel

    return WhisperModel(name, device="cpu", compute_type="int8")


def _audio(path: Path):
    """16 kHz mono samples via ffmpeg, so new PyAV releases can't break captions."""
    import subprocess

    import numpy as np

    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
        check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def transcribe(path: Path, model_name: str = "base") -> list[dict]:
    """Returns [{start, end, text, words: [{start, end, word}]}]. Empty list if no speech."""
    from .media import has_audio

    if not has_audio(path):
        return []
    model = _model(model_name)
    segments, _info = model.transcribe(_audio(path), vad_filter=True, word_timestamps=True)
    out = []
    for s in segments:
        out.append(
            {
                "start": float(s.start),
                "end": float(s.end),
                "text": s.text.strip(),
                "words": [
                    {"start": float(w.start), "end": float(w.end), "word": w.word}
                    for w in (s.words or [])
                ],
            }
        )
    log.info("transcribed %s: %d segments", path.name, len(out))
    return out


def text_between(segments: list[dict], start: float, end: float) -> str:
    return " ".join(s["text"] for s in segments if s["end"] > start and s["start"] < end).strip()


def words_between(segments: list[dict], start: float, end: float) -> list[dict]:
    words = []
    for s in segments:
        for w in s.get("words", []):
            if w["end"] > start and w["start"] < end:
                words.append(w)
    return words
