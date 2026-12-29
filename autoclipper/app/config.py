"""All settings come from environment variables so Railway can manage them."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _get(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return default if value is None or value.strip() == "" else value.strip()


def _bool(name: str, default: bool) -> bool:
    return _get(name, str(default)).lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # Channel to watch (your @Jerzii87.Gaming channel id, starts with UC...)
    channel_id: str
    # Only clip videos whose titles contain one of these words (lowercase, comma separated)
    title_filter: tuple[str, ...]
    # Ignore anything published before this date (GTA 6 launch)
    start_date: str
    data_dir: Path

    anthropic_api_key: str
    anthropic_model: str

    google_client_id: str
    google_client_secret: str
    google_refresh_token: str

    # handoff          = put finished Shorts in this repo's queue for vidIQ to post (no Google project)
    # public_scheduled = upload private with publishAt so YouTube makes it public at the slot
    # private          = upload private only (you flip them public)
    # off              = render only, never upload
    publish_mode: str
    slots: tuple[str, ...]
    timezone: str
    max_uploads_per_run: int

    clips_per_source: int
    clip_min_sec: int
    clip_max_sec: int
    max_source_minutes: int
    skip_letterbox: bool

    whisper_model: str
    ytdlp_cookies_path: str
    poll_minutes: int
    api_token: str

    # Backlog: when nothing new is streamed, clip older streams so the schedule never runs dry
    backlog_enabled: bool
    backlog_title_filter: tuple[str, ...]  # empty = every game
    backlog_min_minutes: int               # skip anything shorter (Shorts, trailers)
    backlog_per_run: int
    backlog_queue_days: int                # stop pulling backlog once this many days of posts are queued
    backlog_tabs: tuple[str, ...]
    queue_max_days: int                    # don't cut more new streams while this many days are queued
    max_sources_per_run: int
    run_budget_minutes: int                # don't start another stream after this long

    # Twitch: your past broadcasts and the clips your viewers make
    twitch_channel: str                    # login name, e.g. jerzii87 (blank = Twitch off)
    twitch_title_filter: tuple[str, ...]   # empty = every stream
    twitch_use_clips: bool
    twitch_clips_per_run: int
    twitch_clip_min_views: int
    twitch_clip_range: str                 # 24h | 7d | 30d | all
    twitch_plug: bool                      # add "Live on Twitch" to every Short's description
    simulcast_dedupe: bool                 # same stream on YouTube and Twitch -> clip it once
    source_max_height: int                 # download resolution cap (saves disk on long VODs)

    @property
    def videos_dir(self) -> Path:
        return self.data_dir / "sources"

    @property
    def clips_dir(self) -> Path:
        return self.data_dir / "clips"

    @property
    def packages_dir(self) -> Path:
        return self.data_dir / "packages"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "autoclipper.db"

    @property
    def needs_google(self) -> bool:
        return self.publish_mode in ("public_scheduled", "private")

    @property
    def has_google(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret and self.google_refresh_token)

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.videos_dir, self.clips_dir, self.packages_dir):
            d.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    return Settings(
        channel_id=_get("YT_CHANNEL_ID"),
        title_filter=tuple(
            w.strip().lower()
            for w in _get("TITLE_FILTER", "gta,grand theft auto").split(",")
            if w.strip()
        ),
        start_date=_get("START_DATE", "2026-11-19"),
        data_dir=Path(_get("DATA_DIR", "/data")),
        anthropic_api_key=_get("ANTHROPIC_API_KEY"),
        anthropic_model=_get("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
        google_client_id=_get("GOOGLE_CLIENT_ID"),
        google_client_secret=_get("GOOGLE_CLIENT_SECRET"),
        google_refresh_token=_get("GOOGLE_REFRESH_TOKEN"),
        publish_mode=_get("PUBLISH_MODE", "public_scheduled"),
        slots=tuple(s.strip() for s in _get("POST_SLOTS", "12:00,19:00").split(",") if s.strip()),
        timezone=_get("TIMEZONE", "America/New_York"),
        max_uploads_per_run=int(_get("MAX_UPLOADS_PER_RUN", "4")),
        clips_per_source=int(_get("CLIPS_PER_SOURCE", "6")),
        clip_min_sec=int(_get("CLIP_MIN_SEC", "20")),
        clip_max_sec=int(_get("CLIP_MAX_SEC", "50")),
        max_source_minutes=int(_get("MAX_SOURCE_MINUTES", "360")),
        skip_letterbox=_bool("SKIP_LETTERBOX", True),
        whisper_model=_get("WHISPER_MODEL", "base"),
        ytdlp_cookies_path=_get("YTDLP_COOKIES_PATH"),
        poll_minutes=int(_get("POLL_MINUTES", "30")),
        api_token=_get("API_TOKEN"),
        backlog_enabled=_bool("BACKLOG_ENABLED", True),
        backlog_title_filter=tuple(
            w.strip().lower() for w in _get("BACKLOG_TITLE_FILTER", "").split(",") if w.strip()
        ),
        backlog_min_minutes=int(_get("BACKLOG_MIN_MINUTES", "10")),
        backlog_per_run=int(_get("BACKLOG_PER_RUN", "1")),
        backlog_queue_days=int(_get("BACKLOG_QUEUE_DAYS", "4")),
        backlog_tabs=tuple(t.strip() for t in _get("BACKLOG_TABS", "streams,videos").split(",") if t.strip()),
        queue_max_days=int(_get("QUEUE_MAX_DAYS", "7")),
        max_sources_per_run=int(_get("MAX_SOURCES_PER_RUN", "2")),
        run_budget_minutes=int(_get("RUN_BUDGET_MINUTES", "150")),
        twitch_channel=_twitch_login(_get("TWITCH_CHANNEL")),
        twitch_title_filter=tuple(
            w.strip().lower() for w in _get("TWITCH_TITLE_FILTER", "").split(",") if w.strip()
        ),
        twitch_use_clips=_bool("TWITCH_USE_CLIPS", True),
        twitch_clips_per_run=int(_get("TWITCH_CLIPS_PER_RUN", "1")),
        twitch_clip_min_views=int(_get("TWITCH_CLIP_MIN_VIEWS", "5")),
        twitch_clip_range=_get("TWITCH_CLIP_RANGE", "7d"),
        twitch_plug=_bool("TWITCH_PLUG", True),
        simulcast_dedupe=_bool("SIMULCAST_DEDUPE", True),
        source_max_height=int(_get("SOURCE_MAX_HEIGHT", "720")),
    )


def _twitch_login(value: str) -> str:
    """Accepts jerzii87, @jerzii87 or https://www.twitch.tv/jerzii87."""
    v = value.strip().rstrip("/")
    if "twitch.tv/" in v:
        v = v.split("twitch.tv/", 1)[1].split("/")[0]
    return v.lstrip("@").lower()
