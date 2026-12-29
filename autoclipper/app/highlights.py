"""Score every moment of a stream and pick the best non-overlapping windows for Shorts.

Signals (all free, no AI credits):
  * loudness spikes  - crashes, explosions, you or your squad reacting
  * action density   - how many hard visual changes happen in the window
  * hype speech      - reaction words in the transcript ("no way", "bro", laughter...)
Claude then re-ranks the top candidates by reading their transcripts (see metadata.py).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

HYPE_WORDS = (
    "no way", "oh my god", "omg", "let's go", "lets go", "bro", "yo", "what", "crazy",
    "insane", "haha", "lol", "wait", "run", "go go", "clutch", "nah", "wow", "holy",
)


@dataclass
class Candidate:
    start: float
    end: float
    score: float
    parts: dict = field(default_factory=dict)

    @property
    def length(self) -> float:
        return self.end - self.start


def _zscore(x: np.ndarray) -> np.ndarray:
    if x.size == 0:
        return x
    sd = float(x.std())
    return (x - float(x.mean())) / sd if sd > 1e-6 else np.zeros_like(x)


# whole words only: "yo" must not count every "you", nor "run" every "drunk"
_HYPE = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in HYPE_WORDS) + r"|(?:ha){2,})\b")


def hype_score(text: str) -> float:
    hits = len(_HYPE.findall(text.lower())) + text.count("!")
    return min(hits, 10) / 10.0


def score_windows(
    loudness: np.ndarray,
    scene_times: list[float],
    transcript: list[dict],
    total_duration: float,
    window: int = 35,
    step: int = 5,
) -> list[Candidate]:
    """Score sliding windows across the whole video."""
    n = int(total_duration)
    if n < window:
        window = max(5, n)
    loud = np.asarray(loudness, dtype=np.float32)[:n] if len(loudness) else np.full(n, -90.0)
    if loud.size < n:
        loud = np.pad(loud, (0, n - loud.size), constant_values=float(loud.min() if loud.size else -90))
    lz = _zscore(loud)

    scenes_per_sec = np.zeros(n + 1, dtype=np.float32)
    for t in scene_times:
        if 0 <= t < n:
            scenes_per_sec[int(t)] += 1
    scene_cum = np.concatenate([[0.0], np.cumsum(scenes_per_sec)])

    cands: list[Candidate] = []
    raw_scene, raw_peak, raw_mean, raw_hype = [], [], [], []
    starts = list(range(0, max(1, n - window + 1), step))
    for s in starts:
        e = s + window
        seg = lz[s:e]
        peak = float(np.percentile(seg, 90)) if seg.size else 0.0
        mean = float(seg.mean()) if seg.size else 0.0
        scenes = float(scene_cum[min(e, n)] - scene_cum[s])
        text = " ".join(t["text"] for t in transcript if t["end"] > s and t["start"] < e)
        raw_peak.append(peak)
        raw_mean.append(mean)
        raw_scene.append(scenes)
        raw_hype.append(hype_score(text))

    sc = _zscore(np.array(raw_scene, dtype=np.float32))
    for i, s in enumerate(starts):
        parts = {
            "loud_peak": raw_peak[i],
            "loud_mean": raw_mean[i],
            "action": float(sc[i]) if sc.size else 0.0,
            "hype": raw_hype[i],
        }
        score = 0.45 * parts["loud_peak"] + 0.2 * parts["loud_mean"] + 0.2 * parts["action"] + 1.2 * parts["hype"]
        cands.append(Candidate(float(s), float(min(s + window, total_duration)), float(score), parts))
    return cands


def pick_top(cands: list[Candidate], k: int, min_gap: float = 45.0) -> list[Candidate]:
    """Best k windows that don't overlap (with a gap so Shorts don't repeat the same moment)."""
    chosen: list[Candidate] = []
    for c in sorted(cands, key=lambda c: c.score, reverse=True):
        if all(c.end + min_gap <= o.start or c.start >= o.end + min_gap for o in chosen):
            chosen.append(c)
        if len(chosen) >= k:
            break
    return sorted(chosen, key=lambda c: c.start)


def snap_to_speech(c: Candidate, transcript: list[dict], min_len: float, max_len: float, total: float) -> Candidate:
    """Nudge edges so a clip doesn't start or end mid-sentence, keeping length in range."""
    start, end = c.start, c.end
    for seg in transcript:
        if seg["start"] < start < seg["end"] and start - seg["start"] <= 4:
            start = seg["start"]
        if seg["start"] < end < seg["end"] and seg["end"] - end <= 4:
            end = seg["end"]
    start = max(0.0, start - 0.3)
    end = min(total, end + 0.4)
    if end - start > max_len:
        end = start + max_len
    if end - start < min_len:
        end = min(total, start + min_len)
        start = max(0.0, end - min_len)
    return Candidate(round(start, 2), round(end, 2), c.score, c.parts)
