"""Fast pre-check (a few seconds, light dependencies): is there anything new to clip?

GitHub Actions runs this first and skips the heavy setup when there is nothing to do,
which keeps scheduled runs to about a minute each.
"""
from __future__ import annotations

import os
import sys

from datetime import datetime, timedelta, timezone

from .config import Settings, load_settings
from .db import DB
from .discover import discover
from .sources import FeedVideo, fetch_channel_feed, wanted


def needs_work(feed: list[FeedVideo], db: DB, title_filter: tuple[str, ...], start_date: str) -> list[str]:
    todo = []
    for v in feed:
        if not wanted(v, title_filter, start_date):
            continue
        src = db.get_source(v.video_id)
        if src is None or src["status"] in ("new", "processing"):
            todo.append(v.video_id)
        elif src["status"] == "failed" and "live" in (src.get("error") or ""):
            todo.append(v.video_id)
    return todo


def _waiting(s: Settings, db: DB, days: int, now: datetime) -> int:
    if s.publish_mode in ("public_scheduled", "handoff"):
        return db.count_future_scheduled(now.isoformat())
    # private/off: count what was made recently instead
    return db.count_clips_since((now - timedelta(days=days)).isoformat(timespec="seconds"))


def queue_full(s: Settings, db: DB, now: datetime | None = None) -> bool:
    """Enough days are queued: wait, then cut the newest stream, so posts stay fresh."""
    now = now or datetime.now(timezone.utc)
    return _waiting(s, db, s.queue_max_days, now) >= len(s.slots) * s.queue_max_days


def backlog_wanted(s: Settings, db: DB, now: datetime | None = None) -> bool:
    """True when the queue is running low and older streams should be clipped."""
    if not s.backlog_enabled or not (s.channel_id or s.twitch_channel):
        return False
    now = now or datetime.now(timezone.utc)
    target = len(s.slots) * s.backlog_queue_days
    if _waiting(s, db, s.backlog_queue_days, now) >= target:
        return False
    empty_since = db.get_meta("backlog_empty_at")
    if empty_since and datetime.fromisoformat(empty_since) > now - timedelta(days=1):
        return False
    return True


def main() -> None:
    s = load_settings()
    s.ensure_dirs()
    forced = bool(os.getenv("VIDEO_ID") or os.getenv("PACKAGE_DAY"))
    todo: list[str] = []
    db = DB(s.db_path)
    if queue_full(s, db):
        print(f"{s.queue_max_days} days of Shorts are already queued: waiting for room")
    elif s.channel_id or s.twitch_channel:
        try:
            todo = [v.video_id for v, _ in discover(s, db)]
            todo += [r["video_id"] for st in ("new", "processing") for r in db.sources(st) if r["video_id"] not in todo]
        except Exception as e:  # if a feed is down, do a full run rather than miss a stream
            print(f"feed check failed ({e}); running anyway")
            todo = ["?"]
    backlog = False
    if not todo and (s.channel_id or s.twitch_channel):
        backlog = backlog_wanted(s, db)
    can_publish = s.has_google or not s.needs_google
    if not can_publish and not forced:
        # don't use up streams making Shorts that can't be uploaded yet
        print("::warning title=AutoClipper is not posting::Google secrets are not set, so nothing was clipped. "
              "Add them, or set PUBLISH_MODE to handoff.")
        todo, backlog = [], False
    if os.getenv("GITHUB_ACTIONS") == "true" and not s.ytdlp_cookies_path and not s.twitch_channel and not forced:
        # YouTube refuses downloads from GitHub's machines without cookies; don't fail 4 times a day
        print("::warning title=AutoClipper is waiting::YouTube blocks downloads from GitHub. "
              "Add the YTDLP_COOKIES secret to clip here (SETUP.md, If downloads fail).")
        todo, backlog = [], False
    has_work = forced or bool(todo) or backlog
    print(f"has_work={has_work} new={todo} backlog={backlog}")
    out = os.getenv("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"has_work={'true' if has_work else 'false'}\n")
    sys.exit(0)


if __name__ == "__main__":
    main()
