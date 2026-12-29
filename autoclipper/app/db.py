"""Tiny SQLite store for sources (your streams/videos) and the clips cut from them."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    video_id   TEXT PRIMARY KEY,
    title      TEXT,
    published  TEXT,
    status     TEXT NOT NULL DEFAULT 'new',   -- new | processing | done | skipped | failed
    error      TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clips (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id      TEXT NOT NULL,
    start_sec     REAL NOT NULL,
    end_sec       REAL NOT NULL,
    score         REAL NOT NULL DEFAULT 0,
    reason        TEXT,
    hook          TEXT,
    title         TEXT,
    description   TEXT,
    tags          TEXT,                       -- JSON list
    social_caption TEXT,                      -- TikTok / Reels caption
    path          TEXT,
    status        TEXT NOT NULL DEFAULT 'rendered', -- rendered | scheduled | uploaded | skipped | failed
    publish_at    TEXT,
    youtube_id    TEXT,
    error         TEXT,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_clips_status ON clips(status);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""
MIGRATIONS = [
    "ALTER TABLE sources ADD COLUMN origin TEXT NOT NULL DEFAULT 'new'",  # new | backlog | manual | twitch | twitch_clip
    "ALTER TABLE sources ADD COLUMN game TEXT",
    "ALTER TABLE clips ADD COLUMN transcript TEXT",
    "ALTER TABLE clips ADD COLUMN needs_title INTEGER NOT NULL DEFAULT 0",  # template title: rewrite before posting
    "ALTER TABLE clips ADD COLUMN file_url TEXT",                           # handoff mode: public download link
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(SCHEMA)
            for m in MIGRATIONS:
                try:
                    c.execute(m)
                except sqlite3.OperationalError:
                    pass  # already applied

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        with _lock:
            c = sqlite3.connect(self.path)
            c.row_factory = sqlite3.Row
            try:
                yield c
                c.commit()
            finally:
                c.close()

    # ---- sources ----
    def add_source(self, video_id: str, title: str, published: str, origin: str = "new", game: str = "") -> bool:
        """Returns True if the source is new."""
        with self.conn() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO sources(video_id, title, published, created_at, origin, game) VALUES (?,?,?,?,?,?)",
                (video_id, title, published, now_iso(), origin, game or None),
            )
            return cur.rowcount == 1

    def set_source_status(self, video_id: str, status: str, error: str | None = None) -> None:
        with self.conn() as c:
            c.execute("UPDATE sources SET status=?, error=? WHERE video_id=?", (status, error, video_id))

    def sources(self, status: str | None = None) -> list[dict[str, Any]]:
        with self.conn() as c:
            if status:
                rows = c.execute("SELECT * FROM sources WHERE status=? ORDER BY published", (status,))
            else:
                rows = c.execute("SELECT * FROM sources ORDER BY published DESC")
            return [dict(r) for r in rows]

    def get_source(self, video_id: str) -> dict[str, Any] | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM sources WHERE video_id=?", (video_id,)).fetchone()
            return dict(r) if r else None

    # ---- clips ----
    def add_clip(self, **fields: Any) -> int:
        fields = dict(fields)
        if isinstance(fields.get("tags"), list):
            fields["tags"] = json.dumps(fields["tags"])
        fields.setdefault("created_at", now_iso())
        cols = ",".join(fields)
        marks = ",".join("?" for _ in fields)
        with self.conn() as c:
            cur = c.execute(f"INSERT INTO clips({cols}) VALUES ({marks})", tuple(fields.values()))
            return int(cur.lastrowid)

    def update_clip(self, clip_id: int, **fields: Any) -> None:
        if isinstance(fields.get("tags"), list):
            fields["tags"] = json.dumps(fields["tags"])
        sets = ",".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE clips SET {sets} WHERE id=?", (*fields.values(), clip_id))

    def clips(self, status: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
        with self.conn() as c:
            if status:
                rows = c.execute(
                    "SELECT * FROM clips WHERE status=? ORDER BY score DESC, id LIMIT ?", (status, limit)
                )
            else:
                rows = c.execute("SELECT * FROM clips ORDER BY id DESC LIMIT ?", (limit,))
            out = []
            for r in rows:
                d = dict(r)
                d["tags"] = json.loads(d["tags"]) if d.get("tags") else []
                out.append(d)
            return out

    def get_clip(self, clip_id: int) -> dict[str, Any] | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
            if not r:
                return None
            d = dict(r)
            d["tags"] = json.loads(d["tags"]) if d.get("tags") else []
            return d

    # ---- queue size (used to decide whether to pull from the backlog) ----
    def count_future_scheduled(self, now_iso_str: str) -> int:
        with self.conn() as c:
            rows = c.execute("SELECT publish_at FROM clips WHERE status='scheduled' AND publish_at IS NOT NULL")
            from datetime import datetime as _dt
            now = _dt.fromisoformat(now_iso_str)
            return sum(1 for (p,) in rows if _dt.fromisoformat(p) > now)

    def count_clips_since(self, since_iso: str) -> int:
        with self.conn() as c:
            r = c.execute(
                "SELECT COUNT(*) FROM clips WHERE created_at >= ? AND status NOT IN ('skipped','failed','expired')",
                (since_iso,),
            ).fetchone()
            return int(r[0])

    # ---- small key/value store ----
    def get_meta(self, key: str) -> str | None:
        with self.conn() as c:
            r = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return r[0] if r else None

    def set_meta(self, key: str, value: str) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, value))

    def taken_publish_times(self) -> list[str]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT publish_at FROM clips WHERE publish_at IS NOT NULL AND status IN ('scheduled','uploaded')"
            )
            return [r[0] for r in rows]
