"""Backlog mode: clip older streams when nothing new has been streamed."""
from datetime import datetime, timedelta, timezone

import pytest

from app import check, metadata, sources
from app.config import load_settings
from app.db import DB
from app.pipeline import Pipeline
from app.sources import FeedVideo

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

ARCHIVE = [
    FeedVideo("RDR_BIG", "Red Dead Online posse night", "20250101", duration=7200, views=9000),
    FeedVideo("GTA5_OLD", "GTA 5 heist stream", "20250301", duration=5400, views=300),
    FeedVideo("SHORT1", "quick clip", "20250401", duration=40, views=50000),
    FeedVideo("FORT", "Fortnite with the squad", "20250501", duration=3600, views=1200),
    FeedVideo("UNKNOWN_LEN", "Minecraft build stream", "20250601", duration=None, views=10),
]


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("YT_CHANNEL_ID", "UCtest")
    monkeypatch.setenv("PUBLISH_MODE", "public_scheduled")
    monkeypatch.setenv("POST_SLOTS", "12:00,19:00")
    monkeypatch.setenv("BACKLOG_QUEUE_DAYS", "4")
    for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
        monkeypatch.setenv(k, "x")
    return load_settings()


def test_pick_backlog_prefers_gta_then_views_and_skips_shorts():
    picks = sources.pick_backlog(ARCHIVE, lambda v: v == "FORT", (), 10, 5)
    assert [p.video_id for p in picks] == ["GTA5_OLD", "RDR_BIG", "UNKNOWN_LEN"]


def test_pick_backlog_title_filter():
    picks = sources.pick_backlog(ARCHIVE, lambda v: False, ("red dead", "fortnite"), 10, 5)
    assert [p.video_id for p in picks] == ["RDR_BIG", "FORT"]


def test_backlog_only_when_queue_is_low(s):
    db = DB(s.db_path)
    assert check.backlog_wanted(s, db, NOW)
    # 8 Shorts scheduled in the future = 4 days x 2 slots -> queue is full
    for i in range(8):
        db.add_clip(video_id="X", start_sec=0, end_sec=30, status="scheduled",
                    publish_at=(NOW + timedelta(hours=12 * (i + 1))).isoformat())
    assert not check.backlog_wanted(s, db, NOW)
    # once some of them are in the past, it wants more again
    assert check.backlog_wanted(s, db, NOW + timedelta(days=2))


def test_backlog_pauses_a_day_when_archive_used_up(s, monkeypatch):
    db = DB(s.db_path)
    pipe = Pipeline(s, db)
    monkeypatch.setattr(sources, "list_channel_archive", lambda *a, **k: [])
    assert pipe.fill_from_backlog(NOW) == []
    assert not check.backlog_wanted(s, db, NOW + timedelta(hours=6))
    assert check.backlog_wanted(s, db, NOW + timedelta(hours=25))


def test_fill_from_backlog_queues_one_per_run(s, monkeypatch):
    db = DB(s.db_path)
    pipe = Pipeline(s, db)
    monkeypatch.setattr(sources, "list_channel_archive", lambda *a, **k: ARCHIVE)
    assert pipe.fill_from_backlog(NOW) == ["GTA5_OLD"]
    assert db.get_source("GTA5_OLD")["origin"] == "backlog"
    assert pipe.fill_from_backlog(NOW) == ["RDR_BIG"]  # never repeats a stream


def test_check_reports_backlog_work(s, tmp_path, monkeypatch):
    out = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(sources, "fetch_channel_feed", lambda cid: [])
    with pytest.raises(SystemExit):
        check.main()
    assert out.read_text() == "has_work=true\n"
    monkeypatch.setenv("BACKLOG_ENABLED", "false")
    out.write_text("")
    with pytest.raises(SystemExit):
        check.main()
    assert out.read_text() == "has_work=false\n"


def test_old_db_gets_origin_column(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE sources (video_id TEXT PRIMARY KEY, title TEXT, published TEXT, status TEXT NOT NULL DEFAULT 'new', error TEXT, created_at TEXT NOT NULL)")
    c.execute("INSERT INTO sources VALUES ('A','t','', 'done', NULL, '2026-12-01')")
    c.commit()
    c.close()
    db = DB(path)
    assert db.get_source("A")["origin"] == "new"


# ---------- titles for footage from other games ----------
def test_non_gta_fallback_has_no_gta_tags():
    cands = [{"id": 0, "start": 0.0, "end": 30.0, "score": 1.0, "transcript": ""}]
    p = metadata.choose_and_write(cands, "Red Dead Online posse night | Jerzii87", metadata.load_keywords(), 1, "", "m")[0]
    blob = (p["title"] + p["description"] + " ".join(p["tags"]) + p["social_caption"]).lower()
    assert "gta" not in blob and "red dead online posse night" in blob


def test_non_gta_prompt_drops_gta_keywords(monkeypatch):
    seen = {}

    def fake(api_key, model, prompt, max_tokens=4000):
        seen["prompt"] = prompt
        return '[{"id": 0, "title": "Red Dead Online: Wildest Posse Escape", "tags": ["red dead online"]}]'

    monkeypatch.setattr(metadata, "ask_claude", fake)
    cands = [{"id": 0, "start": 0.0, "end": 30.0, "score": 1.0, "transcript": "run run"}]
    p = metadata.choose_and_write(cands, "Red Dead Online posse night", metadata.load_keywords(), 1, "k", "m")[0]
    assert "Call it GTA 6 only if" in seen["prompt"] and "monthly searches" not in seen["prompt"]
    assert "#GTA6" not in p["description"] and "#Shorts" in p["description"]


def test_gta_prompt_keeps_keywords(monkeypatch):
    seen = {}
    monkeypatch.setattr(metadata, "ask_claude", lambda *a, **k: seen.setdefault("p", a[2]) and "[]")
    cands = [{"id": 0, "start": 0.0, "end": 30.0, "score": 1.0, "transcript": ""}]
    metadata.choose_and_write(cands, "GTA 6 stunt stream", metadata.load_keywords(), 1, "k", "m")
    assert "gta 6 best cars" in seen["p"] and "#GTA6 and #Shorts" in seen["p"]


def test_check_waits_for_google_keys(s, tmp_path, monkeypatch):
    out = tmp_path / "gh_out2"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GOOGLE_REFRESH_TOKEN", "")
    monkeypatch.setattr(sources, "fetch_channel_feed", lambda cid: [FeedVideo("N1", "GTA 6 new", "2026-12-12T00:00:00+00:00")])
    with pytest.raises(SystemExit):
        check.main()
    assert out.read_text() == "has_work=false\n"
    monkeypatch.setenv("VIDEO_ID", "abc")  # a manual run still goes ahead
    out.write_text("")
    with pytest.raises(SystemExit):
        check.main()
    assert out.read_text() == "has_work=true\n"
