"""Find new videos/streams (YouTube RSS + Twitch, no API quota) and download them.

Source ids: a YouTube video id as-is, "tw:<number>" for a Twitch VOD/highlight,
"twc:<slug>" for a Twitch clip made by a viewer.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import httpx

log = logging.getLogger(__name__)

RSS_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"


@dataclass
class FeedVideo:
    video_id: str
    title: str
    published: str  # ISO timestamp
    duration: float | None = None  # seconds, when known
    views: int | None = None
    game: str = ""


TWITCH_VOD = "tw:"
TWITCH_CLIP = "twc:"


def is_twitch(video_id: str) -> bool:
    return video_id.startswith(TWITCH_VOD) or video_id.startswith(TWITCH_CLIP)


def source_url(video_id: str) -> str:
    if video_id.startswith(TWITCH_CLIP):
        return f"https://clips.twitch.tv/{video_id[len(TWITCH_CLIP):]}"
    if video_id.startswith(TWITCH_VOD):
        return f"https://www.twitch.tv/videos/{video_id[len(TWITCH_VOD):]}"
    return f"https://www.youtube.com/watch?v={video_id}"


def safe_name(video_id: str) -> str:
    """File-system and ffmpeg-filter safe (no colons)."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", video_id)


def parse_time(value: str) -> datetime | None:
    """ISO timestamps from either platform; None for anything else."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso_from_ts(ts) -> str:
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return ""


def _flat_entries(url: str, cookies_path: str = "", limit: int = 50) -> list[dict]:
    import yt_dlp

    opts = {"extract_flat": "in_playlist", "quiet": True, "skip_download": True, "playlistend": limit}
    if cookies_path and Path(cookies_path).exists():
        opts["cookiefile"] = cookies_path
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return list(info.get("entries") or [])


def twitch_vods_from_entries(entries: list[dict]) -> list[FeedVideo]:
    out = []
    for e in entries:
        raw = str(e.get("id") or "")
        m = re.search(r"/videos/(\d+)", str(e.get("url") or ""))
        num = raw.lstrip("v") if raw.lstrip("v").isdigit() else (m.group(1) if m else "")
        if not num or e.get("live_status") == "is_live":
            continue
        out.append(FeedVideo(
            video_id=TWITCH_VOD + num,
            title=e.get("title") or "",
            published=_iso_from_ts(e.get("timestamp")),
            duration=float(e["duration"]) if e.get("duration") else None,
            views=int(e["view_count"]) if e.get("view_count") is not None else None,
            game=str(e.get("game") or e.get("category") or ""),
        ))
    return out


def twitch_clips_from_entries(entries: list[dict]) -> list[FeedVideo]:
    out = []
    for e in entries:
        url = str(e.get("url") or "")
        m = re.search(r"(?:clips\.twitch\.tv/|/clip/)([A-Za-z0-9_-]+)", url)
        slug = m.group(1) if m else str(e.get("id") or "")
        if not slug:
            continue
        out.append(FeedVideo(
            video_id=TWITCH_CLIP + slug,
            title=e.get("title") or "",
            published=_iso_from_ts(e.get("timestamp")),
            duration=float(e["duration"]) if e.get("duration") else None,
            views=int(e["view_count"]) if e.get("view_count") is not None else None,
            game=str(e.get("game") or e.get("category") or ""),
        ))
    return out


def list_twitch_videos(login: str, kind: str = "archives", cookies_path: str = "", limit: int = 50) -> list[FeedVideo]:
    """kind: archives (past broadcasts) | highlights | uploads | all."""
    url = f"https://www.twitch.tv/{login}/videos?filter={kind}&sort=time"
    return twitch_vods_from_entries(_flat_entries(url, cookies_path, limit))


def list_twitch_clips(login: str, range_: str = "7d", cookies_path: str = "", limit: int = 50) -> list[FeedVideo]:
    url = f"https://www.twitch.tv/{login}/clips?filter=clips&range={range_}"
    return twitch_clips_from_entries(_flat_entries(url, cookies_path, limit))


def parse_feed(xml_text: str) -> list[FeedVideo]:
    feed = feedparser.parse(xml_text)
    out: list[FeedVideo] = []
    for e in feed.entries:
        vid = getattr(e, "yt_videoid", None) or e.get("id", "").split(":")[-1]
        if not vid:
            continue
        out.append(FeedVideo(video_id=vid, title=e.get("title", ""), published=e.get("published", "")))
    return out


def fetch_channel_feed(channel_id: str) -> list[FeedVideo]:
    resp = httpx.get(RSS_URL.format(channel_id=channel_id), timeout=30, follow_redirects=True)
    resp.raise_for_status()
    return parse_feed(resp.text)


def strip_hashtags(title: str) -> str:
    """"LIVE COD: Wake & Bake #FYP #GTA6" -> "LIVE COD: Wake & Bake". Hashtags are for reach
    and often name games that aren't in the video, so they never decide which game it is."""
    return re.sub(r"\s+", " ", re.sub(r"#\w+", " ", title or "")).strip()


def wanted(video: FeedVideo, title_filter: tuple[str, ...], start_date: str) -> bool:
    if start_date and video.published and video.published[:10] < start_date:
        return False
    if not title_filter:
        return True
    t = strip_hashtags(video.title).lower()
    return any(w in t for w in title_filter)


def list_channel_archive(channel_id: str, tabs: tuple[str, ...] = ("streams", "videos"),
                         cookies_path: str = "", limit: int = 300) -> list[FeedVideo]:
    """Every past stream/video on the channel (not just the 15 the RSS feed shows). No API quota."""
    import yt_dlp

    opts = {"extract_flat": "in_playlist", "quiet": True, "skip_download": True, "playlistend": limit}
    if cookies_path and Path(cookies_path).exists():
        opts["cookiefile"] = cookies_path
    seen: dict[str, FeedVideo] = {}
    with yt_dlp.YoutubeDL(opts) as ydl:
        for tab in tabs:
            try:
                info = ydl.extract_info(f"https://www.youtube.com/channel/{channel_id}/{tab}", download=False)
            except Exception as e:  # a channel with no streams tab, etc.
                log.info("archive tab %s unavailable: %s", tab, e)
                continue
            for e in info.get("entries") or []:
                vid = e.get("id")
                if not vid or vid in seen or e.get("live_status") in ("is_live", "is_upcoming"):
                    continue
                seen[vid] = FeedVideo(
                    video_id=vid,
                    title=e.get("title") or "",
                    published=str(e.get("timestamp") or e.get("upload_date") or ""),
                    duration=float(e["duration"]) if e.get("duration") else None,
                    views=int(e["view_count"]) if e.get("view_count") is not None else None,
                )
    return list(seen.values())


def pick_backlog(archive: list[FeedVideo], is_known, title_filter: tuple[str, ...], min_minutes: int,
                 n: int) -> list[FeedVideo]:
    """Unused older videos, GTA first, then the ones that already got the most views."""
    pool = []
    for v in archive:
        if is_known(v.video_id):
            continue
        if v.duration is not None and v.duration < min_minutes * 60:
            continue
        t = strip_hashtags(v.title).lower()
        if title_filter and not any(w in t for w in title_filter):
            continue
        pool.append(v)
    gta = ("gta", "grand theft auto")
    pool.sort(key=lambda v: (not any(w in strip_hashtags(v.title).lower() for w in gta), -(v.views or 0)))
    return pool[:n]


def download(video_id: str, out_dir: Path, cookies_path: str = "", max_height: int = 720) -> tuple[Path, dict]:
    """Download one of your own YouTube videos, Twitch VODs or Twitch clips. Returns (path, info).

    720p is the default cap: a 6-hour stream at 1080p60 can be bigger than a free
    GitHub runner's disk, and Shorts are mostly the middle of the frame anyway.
    """
    import yt_dlp

    out_dir.mkdir(parents=True, exist_ok=True)
    h = int(max_height)
    name = safe_name(video_id)
    opts = {
        "format": (f"bv*[height<={h}][fps<=30][ext=mp4]+ba[ext=m4a]/bv*[height<={h}][ext=mp4]+ba[ext=m4a]/"
                   f"bv*[height<={h}]+ba/b[height<={h}][fps<=30]/b[height<={h}]/b"),
        "merge_output_format": "mp4",
        "outtmpl": str(out_dir / f"{name}.%(ext)s"),
        "quiet": True,
        "noprogress": True,
        "retries": 5,
    }
    if cookies_path and Path(cookies_path).exists():
        opts["cookiefile"] = cookies_path
    url = source_url(video_id)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            raise RuntimeError("still live or upcoming; will retry after the stream ends")
        ydl.download([url])
    path = out_dir / f"{name}.mp4"
    if not path.exists():
        matches = list(out_dir.glob(f"{name}.*"))
        if not matches:
            raise RuntimeError("download finished but no file was found")
        path = matches[0]
    return path, info
