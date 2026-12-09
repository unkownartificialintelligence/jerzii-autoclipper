"""One-shot runs for GitHub Actions (no always-on server needed).

  python -m app.cli run                 # check channel, clip new streams, upload/schedule Shorts
  python -m app.cli run --video ID      # also clip one specific video of yours
  python -m app.cli package --day 2     # long-video package for calendar day 2

Writes a readable report to $GITHUB_STEP_SUMMARY when it exists.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from . import packaging
from .config import load_settings
from .db import DB
from .pipeline import Pipeline

log = logging.getLogger("autoclipper")


def summary(lines: list[str]) -> None:
    text = "\n".join(lines) + "\n"
    print(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def cmd_run(video: str | None) -> int:
    s = load_settings()
    s.ensure_dirs()
    db = DB(s.db_path)
    pipe = Pipeline(s, db)  # worker thread is not started: everything runs in order below

    added = pipe.poll() if (s.channel_id or s.twitch_channel) else []
    if video:
        pipe.enqueue(video)
    todo = [src["video_id"] for src in db.sources("new")]
    backlog: list[str] = []
    if not todo:
        try:
            backlog = pipe.fill_from_backlog()
        except Exception as e:
            log.exception("backlog lookup failed")
            errors_backlog = f"backlog lookup failed: {str(e)[:200]}"
        else:
            errors_backlog = ""
        todo = backlog
    else:
        errors_backlog = ""

    made: list[int] = []
    errors: list[str] = [errors_backlog] if errors_backlog else []
    for vid in todo:
        try:
            made += pipe.process_source(vid)
        except Exception as e:
            log.exception("processing %s failed", vid)
            db.set_source_status(vid, "failed", str(e)[:500])
            errors.append(f"{vid}: {str(e)[:200]}")

    published = pipe.publish_due()

    lines = ["## Jerzii AutoClipper run", ""]
    lines.append(f"- Mode: `{s.publish_mode}` · slots {', '.join(s.slots)} ({s.timezone})")
    lines.append(f"- New streams found: {len(added)} · processed: {len(todo)} · Shorts made: {len(made)}")
    if backlog:
        titles = ", ".join((db.get_source(v) or {}).get("title") or v for v in backlog)
        lines.append(f"- No new streams, so clipped from the archive: {titles}")
    lines.append(f"- Uploaded to YouTube this run: {len(published)}")
    if not s.channel_id and not s.twitch_channel:
        lines.append("- ⚠️ Neither `YT_CHANNEL_ID` nor `TWITCH_CHANNEL` is set, so nothing was checked.")
    else:
        where = [w for w, on in (("YouTube", s.channel_id), (f"Twitch ({s.twitch_channel})", s.twitch_channel)) if on]
        lines.append(f"- Watching: {' + '.join(where)}")
    if not (s.google_client_id and s.google_client_secret and s.google_refresh_token) and s.publish_mode != "off":
        lines.append("- ⚠️ Google secrets are missing: Shorts were made but not uploaded. Download them from this run's artifacts.")
    for e in errors:
        lines.append(f"- ❌ {e}")
    if published:
        lines += ["", "| Short | YouTube | Goes public |", "|---|---|---|"]
        for p in published:
            c = db.get_clip(p["clip"]) or {}
            lines.append(
                f"| {c.get('title', '')} | https://youtube.com/shorts/{p['youtube_id']} | {p['publish_at'] or 'private'} |"
            )
    new_clips = [db.get_clip(i) for i in made]
    if new_clips:
        lines += ["", "### TikTok / Reels captions", ""]
        for c in new_clips:
            if c:
                lines.append(f"- **{Path(c['path']).name}**: {c['social_caption']}")
    summary(lines)
    return 1 if errors and not made else 0


def cmd_package(day: int) -> int:
    path = packaging.package_day(day)
    summary([f"## Package for day {day}", "", Path(path).read_text(encoding="utf-8")])
    return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="autoclipper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--video", default=None)
    p = sub.add_parser("package")
    p.add_argument("--day", type=int, required=True)
    a = ap.parse_args()
    sys.exit(cmd_run(a.video) if a.cmd == "run" else cmd_package(a.day))


if __name__ == "__main__":
    main()
