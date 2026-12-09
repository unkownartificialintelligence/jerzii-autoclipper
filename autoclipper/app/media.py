"""Low-level media analysis with ffmpeg: duration, loudness per second, scene cuts, letterbox check."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import numpy as np


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def probe(path: Path) -> dict:
    out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    return json.loads(out.stdout)


def duration(path: Path) -> float:
    return float(probe(path)["format"]["duration"])


def video_size(path: Path) -> tuple[int, int]:
    for s in probe(path)["streams"]:
        if s.get("codec_type") == "video":
            return int(s["width"]), int(s["height"])
    raise ValueError("no video stream")


def has_audio(path: Path) -> bool:
    return any(s.get("codec_type") == "audio" for s in probe(path)["streams"])


def loudness_per_second(path: Path, rate: int = 4000) -> np.ndarray:
    """RMS loudness in dBFS for each second of audio. Streams the decode so long VODs stay light."""
    if not has_audio(path):
        return np.full(int(duration(path)) + 1, -90.0)
    proc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"],
        stdout=subprocess.PIPE,
    )
    assert proc.stdout is not None
    chunk = rate * 2  # one second of 16-bit mono
    values: list[float] = []
    while True:
        buf = proc.stdout.read(chunk)
        if not buf:
            break
        samples = np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(samples**2))) if samples.size else 0.0
        values.append(20 * np.log10(max(rms, 1e-5)))
    proc.wait()
    return np.array(values, dtype=np.float32)


_PTS = re.compile(r"pts_time:([0-9.]+)")


def scene_changes(path: Path, threshold: float = 0.3) -> list[float]:
    """Timestamps (seconds) of hard visual cuts/action changes, sampled at 2 fps on a tiny frame."""
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "info", "-i", str(path), "-an",
            "-vf", f"fps=2,scale=160:-2,select='gt(scene\\,{threshold})',showinfo",
            "-f", "null", "-",
        ],
        capture_output=True, text=True,
    )
    return [float(m) for m in _PTS.findall(proc.stderr)]


_CROP = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")


def letterbox_fraction(path: Path, start: float, length: float) -> float:
    """Share of the frame height that is real picture (1.0 = full frame, ~0.75 = cinematic bars).

    Story cutscenes in many games are framed with black bars, so a low value suggests a
    cutscene. Rockstar removes clips that are only cutscenes, so the pipeline skips those
    windows. Check this against your own GTA 6 footage and turn SKIP_LETTERBOX off if needed.
    """
    _, h = video_size(path)
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "info", "-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", str(path),
            "-an", "-vf", "fps=1,cropdetect=limit=24:round=2:reset=0", "-f", "null", "-",
        ],
        capture_output=True, text=True,
    )
    crops = _CROP.findall(proc.stderr)
    if not crops:
        return 1.0
    heights = sorted(int(c[1]) for c in crops)
    median_h = heights[len(heights) // 2]
    return min(1.0, median_h / h)
