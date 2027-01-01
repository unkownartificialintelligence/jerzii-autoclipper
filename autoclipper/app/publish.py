"""Posting slots and YouTube uploads (YouTube Data API v3, your own OAuth app).

Note: YouTube keeps videos uploaded by an *unverified* API project private. Until your
Google Cloud project passes YouTube's API audit, scheduled Shorts will upload but stay
private. See SETUP.md, step 6.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

GAMING_CATEGORY = "20"


def next_free_slots(
    taken_iso: list[str], slots: tuple[str, ...], tz: str, count: int, now: datetime | None = None,
    min_lead_minutes: int = 30,
) -> list[datetime]:
    """The next `count` posting times (e.g. 12:00 and 19:00 local) not already used."""
    zone = ZoneInfo(tz)
    now = (now or datetime.now(zone)).astimezone(zone)
    taken = set()
    for t in taken_iso:
        try:
            taken.add(datetime.fromisoformat(t).astimezone(zone).replace(second=0, microsecond=0))
        except ValueError:
            continue
    times = sorted(tuple(int(x) for x in s.split(":")) for s in slots)
    out: list[datetime] = []
    day = now.date()
    while len(out) < count:
        for hh, mm in times:
            slot = datetime(day.year, day.month, day.day, hh, mm, tzinfo=zone)
            if slot <= now + timedelta(minutes=min_lead_minutes) or slot in taken:
                continue
            out.append(slot)
            if len(out) >= count:
                break
        day += timedelta(days=1)
    return out


def youtube_client(client_id: str, client_secret: str, refresh_token: str):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials(
        None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"],
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def check_login(client_id: str, client_secret: str, refresh_token: str) -> None:
    """Raises if the saved Google login has expired or was revoked."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    Credentials(None, refresh_token=refresh_token, token_uri="https://oauth2.googleapis.com/token",
                client_id=client_id, client_secret=client_secret).refresh(Request())


def build_body(title: str, description: str, tags: list[str], publish_at: datetime | None) -> dict:
    status: dict = {
        "privacyStatus": "private",
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": False,  # real gameplay you captured
    }
    if publish_at is not None:
        status["publishAt"] = publish_at.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return {
        "snippet": {"title": title[:100], "description": description[:4900], "tags": tags, "categoryId": GAMING_CATEGORY},
        "status": status,
    }


def upload(youtube, path: Path, body: dict, retries: int = 5) -> str:
    return upload_video(youtube, path, body, retries)["id"]


def upload_video(youtube, path: Path, body: dict, retries: int = 5) -> dict:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    media = MediaFileUpload(str(path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    attempt = 0
    while response is None:
        try:
            _status, response = request.next_chunk()
        except HttpError as e:
            if e.resp.status in (500, 502, 503, 504) and attempt < retries:
                attempt += 1
                time.sleep(2**attempt)
                continue
            raise
    return response
