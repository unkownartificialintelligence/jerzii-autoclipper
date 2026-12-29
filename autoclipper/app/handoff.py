"""Hand finished Shorts over for posting without a Google Cloud project.

YouTube locks uploads from an unaudited API project to private, so the default mode puts each
finished Short on this repo's `shorts-queue` GitHub Release and lists it in queue.json (on the
autoclipper-state branch) with its title, caption, transcript and suggested posting time.
A connected, approved tool (vidIQ) posts from there.
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .db import DB

TAG = "shorts-queue"
KEEP_DAYS = 14  # after the posting time


def _repo() -> str:
    repo = os.getenv("GITHUB_REPOSITORY", "")
    if not repo:
        raise RuntimeError("GITHUB_REPOSITORY is not set; handoff mode runs on GitHub Actions")
    return repo


def _gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and p.returncode:
        raise RuntimeError(f"gh {args[0]} {args[1]} failed: {p.stderr.strip()[:300]}")
    return p


def upload(path: Path) -> str:
    """Put the file on the release (created on first use) and return its public link."""
    repo = _repo()
    if _gh("release", "view", TAG, "-R", repo, check=False).returncode:
        _gh("release", "create", TAG, "-R", repo, "--title", "Shorts queue",
            "--notes", "Finished Shorts waiting to be posted. Managed by AutoClipper.")
    _gh("release", "upload", TAG, str(path), "-R", repo, "--clobber")
    return f"https://github.com/{repo}/releases/download/{TAG}/{path.name}"


def _recent(clip: dict, now: datetime) -> bool:
    return datetime.fromisoformat(clip["publish_at"]) > now - timedelta(days=KEEP_DAYS)


def write_queue(db: DB, out: Path, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    items = []
    for c in db.clips():
        if not c.get("file_url") or not c.get("publish_at") or not _recent(c, now):
            continue
        src = db.get_source(c["video_id"]) or {}
        items.append({
            "id": c["id"], "file_url": c["file_url"], "publish_at": c["publish_at"],
            "title": c["title"], "description": c["description"], "tags": c["tags"],
            "social_caption": c["social_caption"], "hook": c["hook"], "reason": c["reason"],
            "needs_title": bool(c.get("needs_title")), "transcript": c.get("transcript") or "",
            "source_id": c["video_id"], "source_title": src.get("title") or "", "game": src.get("game") or "",
            "start_sec": c["start_sec"], "end_sec": c["end_sec"],
        })
    items.sort(key=lambda i: i["publish_at"])
    out.write_text(json.dumps({"updated_at": now.isoformat(timespec="seconds"), "shorts": items},
                              indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(items)


def prune(db: DB, now: datetime | None = None) -> None:
    """Remove release files whose posting time passed two weeks ago."""
    now = now or datetime.now(timezone.utc)
    for c in db.clips():
        if c.get("file_url") and c.get("publish_at") and not _recent(c, now):
            _gh("release", "delete-asset", TAG, c["file_url"].rsplit("/", 1)[1], "-R", _repo(), "--yes", check=False)
            db.update_clip(c["id"], file_url=None)
