"""Countdown Shorts ("Ranking my GTA 6 getaways") built from several moments."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from .render import FONT, H, W, _esc, _ts, _wrap, render_short


def build_list_ass(title: str, labels: list[str], lengths: list[float], countdown: bool = True) -> str:
    """Title on top and a list that fills in: last place to first, or top to bottom for a story."""
    total = sum(lengths)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Title,{FONT},74,&H0000E5FF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,8,70,70,230,1
Style: Row,{FONT},46,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,5,1,7,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    rows = [f"Dialogue: 1,{_ts(0)},{_ts(total)},Title,,0,0,0,,{_wrap(title.upper())}"]
    n, starts = len(labels), [sum(lengths[:i]) for i in range(len(lengths))]
    for i, (label, start) in enumerate(zip(labels, starts)):
        place = n - i if countdown else i + 1  # in a countdown the first moment shown is last place
        mark = f"{place}. " if countdown else ""
        pos = f"{{\\pos(40,{450 + (place - 1) * 66})}}"
        if start > 0 and countdown:
            rows.append(f"Dialogue: 0,{_ts(0)},{_ts(start)},Row,,0,0,0,,{pos}{place}.")
        now = start + lengths[i]
        rows.append(f"Dialogue: 0,{_ts(start)},{_ts(now)},Row,,0,0,0,,{pos}{{\\c&H00E5FF&}}{mark}{_esc(label)}")
        if now < total:
            rows.append(f"Dialogue: 0,{_ts(now)},{_ts(total)},Row,,0,0,0,,{pos}{mark}{_esc(label)}")
    return head + "\n".join(rows) + "\n"


def make_ranking(title: str, moments: list[dict], out: Path, countdown: bool = True) -> Path:
    """moments in the order shown: {"file", "start", "end", "label"}; a countdown starts with last place."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        parts = [render_short(Path(m["file"]), m["start"], m["end"], Path(tmp) / f"{i}.mp4", None)
                 for i, m in enumerate(moments)]
        ass = Path(tmp) / "list.ass"
        ass.write_text(build_list_ass(title, [m["label"] for m in moments],
                                      [m["end"] - m["start"] for m in moments], countdown), encoding="utf-8")
        cmd = ["ffmpeg", "-y", "-v", "error"]
        for p in parts:
            cmd += ["-i", str(p)]
        joined = "".join(f"[{i}:v][{i}:a]" for i in range(len(parts)))
        graph = f"{joined}concat=n={len(parts)}:v=1:a=1[j][a];[j]subtitles=filename='{ass.as_posix()}'[v]"
        cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "20", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out
