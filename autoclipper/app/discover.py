"""Decide what to clip next: new YouTube uploads, new Twitch broadcasts, and top Twitch clips.

Light on purpose (no numpy/ffmpeg) so the quick pre-check in GitHub Actions can use it.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from . import sources
from .config import Settings
from .db import DB
from .sources import FeedVideo

log = logging.getLogger(__name__)

SIMULCAST_WINDOW = timedelta(hours=3)
STREAM_END_GRACE = timedelta(minutes=30)


def _needs_clipping(db: DB, video_id: str) -> bool:
    src = db.get_source(video_id)
    if src is None or src["status"] in ("new", "processing"):
        return True
    return src["status"] == "failed" and "live" in (src.get("error") or "")


def _same_stream(a: FeedVideo, b_published: str) -> bool:
    ta, tb = sources.parse_time(a.published), sources.parse_time(b_published)
    return bool(ta and tb and abs(ta - tb) <= SIMULCAST_WINDOW)


def _is_simulcast(v: FeedVideo, db: DB, already: list[FeedVideo]) -> bool:
    """The same broadcast on the other platform is already queued or clipped."""
    twitch = sources.is_twitch(v.video_id)
    for other in already:
        if sources.is_twitch(other.video_id) != twitch and _same_stream(v, other.published):
            return True
    for src in db.sources():
        if src["video_id"] == v.video_id or src.get("origin") in ("backlog", "twitch_clip", "manual"):
            continue
        if sources.is_twitch(src["video_id"]) != twitch and _same_stream(v, src.get("published") or ""):
            return True
    return False


def discover(s: Settings, db: DB, now: datetime | None = None,
             youtube_feed: list[FeedVideo] | None = None) -> list[tuple[FeedVideo, str]]:
    """Returns [(video, origin)] to clip now. origin: new | twitch | twitch_clip."""
    now = now or datetime.now(timezone.utc)
    found: list[tuple[FeedVideo, str]] = []

    if s.channel_id:
        feed = youtube_feed if youtube_feed is not None else sources.fetch_channel_feed(s.channel_id)
        for v in feed:
            if sources.wanted(v, s.title_filter, s.start_date) and _needs_clipping(db, v.video_id):
                if s.simulcast_dedupe and db.get_source(v.video_id) is None and _is_simulcast(v, db, []):
                    log.info("skip %s: same stream already clipped from Twitch", v.video_id)
                    continue
                found.append((v, "new"))

    if s.twitch_channel:
        try:
            vods = sources.list_twitch_videos(s.twitch_channel, "archives", s.ytdlp_cookies_path, limit=20)
        except Exception as e:
            log.warning("Twitch broadcasts unavailable: %s", e)
            vods = []
        for v in vods:
            if not sources.wanted(v, s.twitch_title_filter, s.start_date) or not _needs_clipping(db, v.video_id):
                continue
            start = sources.parse_time(v.published)
            if start and v.duration and now - (start + timedelta(seconds=v.duration)) < STREAM_END_GRACE:
                continue  # probably still live; the next run picks it up
            if s.simulcast_dedupe and db.get_source(v.video_id) is None and _is_simulcast(v, db, [f for f, _ in found]):
                log.info("skip %s: same stream already clipped from YouTube", v.video_id)
                continue
            found.append((v, "twitch"))

        if s.twitch_use_clips and s.twitch_clips_per_run > 0:
            try:
                clips = sources.list_twitch_clips(s.twitch_channel, s.twitch_clip_range, s.ytdlp_cookies_path)
            except Exception as e:
                log.warning("Twitch clips unavailable: %s", e)
                clips = []
            fresh = [c for c in clips if (c.views or 0) >= s.twitch_clip_min_views and db.get_source(c.video_id) is None]
            fresh.sort(key=lambda c: -(c.views or 0))
            found += [(c, "twitch_clip") for c in fresh[: s.twitch_clips_per_run]]
    return found
