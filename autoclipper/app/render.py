"""Turn a moment of a 16:9 stream into a finished 9:16 Short.

Layout: blurred fill background, full gameplay frame in the middle, a hook line at the
top for the first seconds, and bold word-by-word captions in the lower third.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

W, H = 1080, 1920
FONT = "DejaVu Sans"


def _ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def _wrap(hook: str, width: int = 20) -> str:
    """Break a long hook into lines that fit the screen (libass won't: WrapStyle 2)."""
    import textwrap

    return "\\N".join(_esc(line) for line in textwrap.wrap(hook, width))


def build_ass(words: list[dict], clip_start: float, clip_end: float, hook: str = "", per_line: int = 3) -> str:
    """ASS subtitle file: hook at top (first 3.5s) + captions in groups of a few words."""
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{FONT},86,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,2,60,60,520,1
Style: Hook,{FONT},74,&H0000E5FF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,8,70,70,260,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    length = clip_end - clip_start
    if hook:
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(min(3.5, length))},Hook,,0,0,0,,{_wrap(hook.upper())}")

    usable = [w for w in words if w["end"] > clip_start and w["start"] < clip_end and w["word"].strip()]
    for i in range(0, len(usable), per_line):
        group = usable[i : i + per_line]
        start = group[0]["start"] - clip_start
        nxt = usable[i + per_line]["start"] - clip_start if i + per_line < len(usable) else group[-1]["end"] - clip_start
        end = min(max(group[-1]["end"] - clip_start, start + 0.35), nxt if nxt > start else start + 0.6, length)
        text = _esc(" ".join(w["word"].strip() for w in group).upper())
        if text:
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,{text}")
    return header + "\n".join(lines) + "\n"


def render_short(src: Path, start: float, end: float, out: Path, ass_path: Path | None) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    graph = (
        f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:2,eq=brightness=-0.08[bg];"
        # zoom wide gameplay to a square so it fills the phone instead of a thin strip
        f"[0:v]crop='min(iw,ih)':ih,scale={W}:-2:flags=lanczos,unsharp=5:5:0.6[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps=30,format=yuv420p"
    )
    if ass_path is not None:
        graph += f",subtitles=filename='{ass_path.as_posix()}'"
    graph += "[v]"
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(src),
        "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
        "-movflags", "+faststart", str(out),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out
