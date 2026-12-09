import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from app import highlights, media, metadata, publish, render, sources
from app.config import load_settings
from app.db import DB
from app.pipeline import Pipeline


# ---------- helpers ----------
def make_video(path, seconds=150, letterbox=False):
    """Quiet gameplay-like test video with a loud, busy burst at 70-85s."""
    vf = "testsrc2=size=1280x720:rate=30"
    if letterbox:
        vf = "testsrc2=size=1280x540:rate=30,pad=1280:720:0:90:black"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"{vf}:duration={seconds}" if not letterbox else f"{vf}",
            "-f", "lavfi", "-i", f"sine=frequency=330:duration={seconds}",
            "-filter:a", "volume='if(between(t,70,85),1.0,0.02)':eval=frame",
            "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
    )
    return path


@pytest.fixture(scope="session")
def video(tmp_path_factory):
    return make_video(tmp_path_factory.mktemp("v") / "stream.mp4")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("WHISPER_MODEL", "none")
    monkeypatch.setenv("PUBLISH_MODE", "off")
    monkeypatch.setenv("CLIPS_PER_SOURCE", "2")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    s = load_settings()
    s.ensure_dirs()
    return s


# ---------- scoring ----------
def test_loud_burst_wins():
    loud = np.full(300, -40.0)
    loud[200:215] = -5.0
    cands = highlights.score_windows(loud, [], [], 300, window=30, step=5)
    best = highlights.pick_top(cands, 1)[0]
    assert best.start <= 200 and best.end >= 215


def test_hype_words_raise_score():
    loud = np.full(200, -30.0)
    transcript = [{"start": 120, "end": 126, "text": "NO WAY bro that's insane! haha", "words": []}]
    best = highlights.pick_top(highlights.score_windows(loud, [], transcript, 200, window=30), 1)[0]
    assert best.start <= 120 < best.end


def test_pick_top_never_overlaps():
    loud = np.random.default_rng(1).normal(-30, 5, 1200)
    picks = highlights.pick_top(highlights.score_windows(loud, [], [], 1200, window=35), 6, min_gap=45)
    for a, b in zip(picks, picks[1:]):
        assert b.start >= a.end + 45


def test_snap_keeps_length_in_range():
    c = highlights.Candidate(100, 135, 1.0)
    t = [{"start": 98.5, "end": 103, "text": "x", "words": []}, {"start": 133, "end": 137, "text": "y", "words": []}]
    s = highlights.snap_to_speech(c, t, 20, 50, 1000)
    assert s.start <= 98.5 and s.end >= 137 and 20 <= s.length <= 50


# ---------- media ----------
def test_loudness_finds_burst(video):
    loud = media.loudness_per_second(video)
    assert len(loud) >= 149
    assert loud[75] - loud[30] > 20


def test_letterbox_detection(video, tmp_path):
    assert media.letterbox_fraction(video, 10, 5) > 0.95
    lb = make_video(tmp_path / "lb.mp4", seconds=20, letterbox=True)
    assert media.letterbox_fraction(lb, 2, 5) < 0.86


# ---------- captions ----------
def test_ass_has_hook_and_captions():
    words = [{"start": 10 + i * 0.4, "end": 10.35 + i * 0.4, "word": w} for i, w in enumerate("no way he landed that jump".split())]
    ass = render.build_ass(words, 10, 40, hook="Wait for it")
    assert "WAIT FOR IT" in ass and "NO WAY HE" in ass and "LANDED THAT JUMP" in ass
    assert ass.count("Dialogue:") == 3


# ---------- metadata ----------
def test_fallback_metadata_is_valid():
    kws = metadata.load_keywords()
    assert kws[0]["monthly_searches"] >= kws[-1]["monthly_searches"]
    cands = [{"id": i, "start": i * 60, "end": i * 60 + 30, "score": float(i), "transcript": ""} for i in range(5)]
    picks = metadata.fallback_metadata(cands, kws, 3)
    assert [p["id"] for p in picks] == [4, 3, 2]
    for p in picks:
        assert len(p["title"]) <= 100 and "#Shorts" in p["description"]
        assert sum(len(t) + 1 for t in p["tags"]) <= 480
        assert "ending" not in " ".join(p["tags"])


def test_clean_strips_angle_brackets_and_caps_tags():
    p = metadata._clean({"id": 1, "title": "<b>GTA 6</b> wild", "tags": ["x" * 100] * 10})
    assert "<" not in p["title"] and sum(len(t) + 1 for t in p["tags"]) <= 480


# ---------- feed ----------
FEED = """<?xml version="1.0"?><feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
<entry><id>yt:video:AAA111</id><yt:videoId>AAA111</yt:videoId><title>GTA 6 Stunt Stream</title><published>2026-12-11T02:00:00+00:00</published></entry>
<entry><id>yt:video:BBB222</id><yt:videoId>BBB222</yt:videoId><title>Red Dead posse night</title><published>2026-12-10T02:00:00+00:00</published></entry>
<entry><id>yt:video:CCC333</id><yt:videoId>CCC333</yt:videoId><title>GTA 5 throwback</title><published>2025-01-01T02:00:00+00:00</published></entry>
</feed>"""


def test_feed_filtering():
    vids = sources.parse_feed(FEED)
    assert [v.video_id for v in vids] == ["AAA111", "BBB222", "CCC333"]
    keep = [v.video_id for v in vids if sources.wanted(v, ("gta", "grand theft auto"), "2026-11-19")]
    assert keep == ["AAA111"]


# ---------- scheduling ----------
def test_slots_skip_taken_and_past():
    tz = "America/New_York"
    now = datetime(2026, 12, 9, 13, 0, tzinfo=ZoneInfo(tz))
    taken = [datetime(2026, 12, 9, 19, 0, tzinfo=ZoneInfo(tz)).isoformat()]
    slots = publish.next_free_slots(taken, ("12:00", "19:00"), tz, 3, now=now)
    assert [s.strftime("%m-%d %H:%M") for s in slots] == ["12-10 12:00", "12-10 19:00", "12-11 12:00"]


def test_upload_body_schedules_in_utc():
    when = datetime(2026, 12, 10, 12, 0, tzinfo=ZoneInfo("America/New_York"))
    body = publish.build_body("GTA 6 Stunt", "desc", ["gta 6"], when)
    assert body["status"] == {
        "privacyStatus": "private", "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": False, "publishAt": "2026-12-10T17:00:00.000Z",
    }
    assert body["snippet"]["categoryId"] == "20"


# ---------- end to end (no network, no AI) ----------
def test_end_to_end_renders_vertical_shorts(video, settings):
    db = DB(settings.db_path)
    db.add_source("TEST123", "GTA 6 Test Stream", "2026-12-08")
    ids = Pipeline(settings, db).process_source("TEST123", local_path=video)
    assert 1 <= len(ids) <= 2
    clips = db.clips()
    burst = [c for c in clips if c["start_sec"] <= 72 and c["end_sec"] >= 80]
    assert burst, "the loud burst should become a Short"
    for c in clips:
        w, h = media.video_size(c["path"])
        assert (w, h) == (1080, 1920)
        d = media.duration(c["path"])
        assert 19 <= d <= 51
        assert c["status"] == "rendered" and c["title"]
    assert db.get_source("TEST123")["status"] == "done"
    assert video.exists(), "local files are never deleted"
