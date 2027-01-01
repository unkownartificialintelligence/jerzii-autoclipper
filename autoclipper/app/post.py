"""Post one approved Short straight to YouTube with your own Google login.

  python -m app.post outbox/post.json [--check]

post.json: {"file": "short.mp4", "title": "...", "description": "...", "tags": [...],
            "publish_at": "2027-01-05T20:00:00-05:00"}

The video uploads private and YouTube makes it public at publish_at. Nothing is uploaded when
the time is missing or has passed, or when the login belongs to another channel.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import publish
from .config import load_settings

MIN_LEAD = timedelta(minutes=15)  # time to upload and process before the slot
MAX_LEAD = timedelta(days=30)


def load_post(path: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    post = json.loads(path.read_text(encoding="utf-8"))
    title = (post.get("title") or "").strip()
    if not title or len(title) > 100 or "<" in title or ">" in title:
        raise ValueError("the title must be 1 to 100 characters, without < or >")
    when = datetime.fromisoformat(post.get("publish_at") or "")
    if when.tzinfo is None:
        raise ValueError("publish_at needs a time zone, like 2027-01-05T20:00:00-05:00")
    if not now + MIN_LEAD <= when <= now + MAX_LEAD:
        raise ValueError(f"publish_at must be 15 minutes to 30 days from now, not {when.isoformat()}")
    video = (path.parent / post["file"]).resolve()
    if video.parent != path.parent.resolve() or not video.is_file():
        raise ValueError("the video must sit next to post.json")
    return {"title": title, "description": post.get("description") or "", "tags": post.get("tags") or [],
            "publish_at": when, "video": video}


def check_channel(youtube, expected: str) -> str:
    items = youtube.channels().list(part="id,snippet", mine=True).execute().get("items") or []
    if not items or items[0]["id"] != expected:
        found = items[0]["snippet"]["title"] if items else "no channel"
        raise RuntimeError(f"this Google login is for {found}, not your channel; nothing was uploaded")
    return items[0]["snippet"]["title"]


def confirm_scheduled(response: dict, when: datetime) -> None:
    """YouTube's own answer must say private until the right time."""
    status = response.get("status") or {}
    got = status.get("publishAt")
    at = datetime.fromisoformat(got.replace("Z", "+00:00")) if got else None
    if status.get("privacyStatus") != "private" or at is None or abs(at - when) > timedelta(minutes=1):
        raise RuntimeError(f"uploaded as {response.get('id')}, but YouTube did not keep the schedule "
                           f"({status.get('privacyStatus')}, {got}). Check it in YouTube Studio; do not upload it again.")


def main(argv: list[str]) -> int:
    s = load_settings()
    if not s.has_google:
        print("Google login is not set up yet: add the three GOOGLE_ secrets (SETUP.md, \"Post without vidIQ\").")
        return 1
    youtube = publish.youtube_client(s.google_client_id, s.google_client_secret, s.google_refresh_token)
    name = check_channel(youtube, s.channel_id)
    print(f"Signed in to {name}")
    if "--check" in argv:
        return 0
    post = load_post(Path(argv[0]))
    body = publish.build_body(post["title"], post["description"], post["tags"], post["publish_at"])
    response = publish.upload_video(youtube, post["video"], body)
    print(f"Uploaded https://www.youtube.com/watch?v={response['id']}")
    confirm_scheduled(response, post["publish_at"])
    print(f"Goes public {post['publish_at'].isoformat()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
