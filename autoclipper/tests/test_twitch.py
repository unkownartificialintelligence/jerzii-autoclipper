"""Twitch: past broadcasts, viewer clips, simulcast de-duplication."""
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from app import cli, discover, metadata, sources
from app.config import load_settings
from app.db import DB
from app.sources import FeedVideo

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)


def ts(dt):
    return dt.timestamp()


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("YT_CHANNEL_ID", "")
    monkeypatch.setenv("TWITCH_CHANNEL", "https://www.twitch.tv/Jerzii87/")
    return load_settings()


def test_twitch_login_is_cleaned(s):
    assert s.twitch_channel == "jerzii87"


def test_parse_flat_entries():
    vods = sources.twitch_vods_from_entries([
        {"id": "v2012345678", "title": "GTA 6 chaos", "timestamp": ts(NOW), "duration": 7200, "view_count": 41, "game": "Grand Theft Auto VI"},
        {"url": "https://www.twitch.tv/videos/2099", "title": "no id field", "duration": 60},
        {"id": "v1", "title": "live now", "live_status": "is_live"},
    ])
    assert [v.video_id for v in vods] == ["tw:2012345678", "tw:2099"]
    assert vods[0].game == "Grand Theft Auto VI" and vods[0].published.startswith("2026-12-12T18:00")
    clips = sources.twitch_clips_from_entries([
        {"url": "https://clips.twitch.tv/FunnyCarCrash-AbC_12", "title": "car fly", "view_count": 99, "duration": 28},
        {"url": "https://www.twitch.tv/jerzii87/clip/Other-Slug", "title": "x", "view_count": 3},
    ])
    assert [c.video_id for c in clips] == ["twc:FunnyCarCrash-AbC_12", "twc:Other-Slug"]


def test_urls_and_safe_names():
    assert sources.source_url("tw:2012345678") == "https://www.twitch.tv/videos/2012345678"
    assert sources.source_url("twc:Funny-Slug") == "https://clips.twitch.tv/Funny-Slug"
    assert sources.source_url("dQw4w9WgXcQ") == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert ":" not in sources.safe_name("twc:Funny-Slug")


def test_discover_twitch(s, monkeypatch):
    db = DB(s.db_path)
    vods = [
        FeedVideo("tw:1", "Late night stream", (NOW - timedelta(hours=5)).isoformat(), duration=3 * 3600),   # ended 2h ago
        FeedVideo("tw:2", "Still going", (NOW - timedelta(hours=2)).isoformat(), duration=2 * 3600 - 60),     # ended 1 min ago
        FeedVideo("tw:3", "Old one", "2026-01-01T00:00:00+00:00", duration=3600),                            # before START_DATE
    ]
    clips = [FeedVideo("twc:a", "a", "", 30, views=50), FeedVideo("twc:b", "b", "", 30, views=200),
             FeedVideo("twc:c", "c", "", 30, views=2)]
    monkeypatch.setattr(sources, "list_twitch_videos", lambda *a, **k: vods)
    monkeypatch.setattr(sources, "list_twitch_clips", lambda *a, **k: clips)
    found = discover.discover(s, db, NOW)
    assert [(v.video_id, o) for v, o in found] == [("tw:1", "twitch"), ("twc:b", "twitch_clip")]


def test_simulcast_only_clipped_once(s, monkeypatch):
    monkeypatch.setenv("YT_CHANNEL_ID", "UCx")
    s2 = load_settings()
    db = DB(s2.db_path)
    start = NOW - timedelta(hours=6)
    yt = [FeedVideo("YT1", "GTA 6 stream", (start + timedelta(minutes=5)).isoformat())]
    tw = [FeedVideo("tw:9", "GTA 6 stream", start.isoformat(), duration=3 * 3600)]
    monkeypatch.setattr(sources, "list_twitch_videos", lambda *a, **k: tw)
    monkeypatch.setattr(sources, "list_twitch_clips", lambda *a, **k: [])
    found = discover.discover(s2, db, NOW, youtube_feed=yt)
    assert [v.video_id for v, _ in found] == ["YT1"]
    # and the other way round: Twitch already clipped, YouTube upload of it appears later
    db2 = DB(s2.data_dir / "other.db")
    db2.add_source("tw:9", "GTA 6 stream", start.isoformat(), origin="twitch")
    db2.set_source_status("tw:9", "done")
    assert discover.discover(s2, db2, NOW, youtube_feed=yt) == []
    monkeypatch.setenv("SIMULCAST_DEDUPE", "false")
    assert len(discover.discover(load_settings(), db2, NOW, youtube_feed=yt)) == 1


def test_twitch_failure_does_not_break_youtube(s, monkeypatch):
    monkeypatch.setenv("YT_CHANNEL_ID", "UCx")
    s2 = load_settings()

    def boom(*a, **k):
        raise RuntimeError("twitch down")

    monkeypatch.setattr(sources, "list_twitch_videos", boom)
    monkeypatch.setattr(sources, "list_twitch_clips", boom)
    yt = [FeedVideo("YT1", "GTA 6 stream", NOW.isoformat())]
    assert [v.video_id for v, _ in discover.discover(s2, DB(s2.db_path), NOW, youtube_feed=yt)] == ["YT1"]


def test_game_hint_makes_gta_titles(monkeypatch):
    prompts = []
    monkeypatch.setattr(metadata, "ask_claude", lambda *a, **k: prompts.append(a[2]) or "[]")
    cands = [{"id": 0, "start": 0.0, "end": 30.0, "score": 1.0, "transcript": ""}]
    metadata.choose_and_write(cands, "late night vibes w/ the squad", metadata.load_keywords(), 1, "k", "m",
                              game="Grand Theft Auto VI")
    assert "gta 6 best cars" in prompts[-1] and "#GTA6 and #Shorts" in prompts[-1]
    metadata.choose_and_write(cands, "late night vibes", metadata.load_keywords(), 1, "k", "m", game="Fortnite")
    assert "The game is Fortnite" in prompts[-1] and "gta 6 best cars" not in prompts[-1]
    p = metadata.choose_and_write(cands, "late night vibes", metadata.load_keywords(), 1, "", "m", game="Fortnite")[0]
    assert "gta" not in (p["title"] + " ".join(p["tags"])).lower() and "fortnite" in p["title"].lower()


@pytest.fixture
def clip_file(tmp_path):
    p = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=28",
                    "-f", "lavfi", "-i", "sine=frequency=300:duration=28", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(p)], check=True)
    return p


def test_run_turns_a_viewer_clip_into_one_short(tmp_path, monkeypatch, clip_file):
    summary = tmp_path / "sum.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("YT_CHANNEL_ID", "")
    monkeypatch.setenv("TWITCH_CHANNEL", "jerzii87")
    monkeypatch.setenv("WHISPER_MODEL", "none")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("BACKLOG_ENABLED", "false")
    monkeypatch.setattr(sources, "list_twitch_videos", lambda *a, **k: [])
    monkeypatch.setattr(sources, "list_twitch_clips", lambda *a, **k: [
        FeedVideo("twc:Car-Fly", "GTA 6 car went flying", "", 28, views=120, game="Grand Theft Auto VI")])
    got = {}

    def fake_download(video_id, out_dir, cookies="", max_height=720):
        got["args"] = (video_id, max_height)
        out_dir.mkdir(parents=True, exist_ok=True)
        dst = out_dir / f"{sources.safe_name(video_id)}.mp4"
        dst.write_bytes(clip_file.read_bytes())
        return dst, {"title": "GTA 6 car went flying"}

    monkeypatch.setattr(sources, "download", fake_download)
    assert cli.cmd_run(None) == 0
    assert got["args"] == ("twc:Car-Fly", 720)
    db = DB(tmp_path / "d" / "autoclipper.db")
    clips = db.clips()
    assert len(clips) == 1 and clips[0]["start_sec"] == 0 and 27 <= clips[0]["end_sec"] <= 28.5
    assert "Live on Twitch: https://twitch.tv/jerzii87" in clips[0]["description"]
    assert ":" not in clips[0]["path"].split("/")[-1]
    assert db.get_source("twc:Car-Fly")["game"] == "Grand Theft Auto VI"
    assert "Twitch (jerzii87)" in summary.read_text()
