"""Things that would quietly lose streams or mislabel them."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from app import check, cli, handoff, highlights, metadata, sources
from app.config import load_settings
from app.db import DB
from app.pipeline import Pipeline
from app.sources import FeedVideo

COD = "LIVE COD BO6: Wake & Bake #FYP #Gamer #RDR2 #Update #COD #Gaming #GTA6"
GTA = "GTA6 LIVE: Jay & Lu Story 9 #FYP #Gamer #RDR2 #Update #COD #Gaming #GTA6"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("YT_CHANNEL_ID", "UCtest")
    monkeypatch.setenv("PUBLISH_MODE", "handoff")
    monkeypatch.setenv("GITHUB_REPOSITORY", "me/clips")
    for k in ("TWITCH_CHANNEL", "ANTHROPIC_API_KEY", "GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT", "VIDEO_ID", "PACKAGE_DAY"):
        monkeypatch.delenv(k, raising=False)
    s = load_settings()
    s.ensure_dirs()
    monkeypatch.setattr(sources, "fetch_channel_feed", lambda cid: [])
    monkeypatch.setattr(sources, "list_channel_archive", lambda *a, **k: [])
    return s, DB(s.db_path)


def fake_clips(monkeypatch, s, db, per_source=1):
    order = []

    def process(self, vid):
        order.append(vid)
        ids = []
        for i in range(per_source):
            p = s.clips_dir / f"{vid}_{i}.mp4"
            p.write_bytes(b"x")
            ids.append(db.add_clip(video_id=vid, start_sec=i, end_sec=i + 30, title=vid, tags=[], path=str(p),
                                   transcript="no way", needs_title=1))
        db.set_source_status(vid, "done")
        return ids

    monkeypatch.setattr(Pipeline, "process_source", process)
    monkeypatch.setattr(handoff, "upload", lambda p: f"https://x/{p.name}")
    return order


def test_hashtags_never_decide_the_game():
    assert not metadata.is_gta(COD) and metadata.is_gta(GTA)
    v = lambda t: FeedVideo("a", t, "2026-12-28T00:00:00+00:00")
    assert not sources.wanted(v(COD), ("gta",), "") and sources.wanted(v(GTA), ("gta",), "")
    pick = metadata.choose_and_write([{"id": 0, "start": 0, "end": 30, "score": 1, "transcript": ""}], COD,
                                     metadata.load_keywords(), 1, "", "m")[0]
    assert "gta" not in json.dumps(pick).lower()


def test_hype_counts_whole_words():
    assert highlights.hype_score("you should do your thing with a drunk brother") == 0
    assert highlights.hype_score("yo bro hahaha") == pytest.approx(0.3)


def test_newest_streams_first_and_limited(env, monkeypatch):
    s, db = env
    for d in (1, 2, 3):
        db.add_source(f"v{d}", "GTA 6", f"2026-12-0{d}T00:00:00+00:00")
    order = fake_clips(monkeypatch, s, db)
    assert cli.cmd_run(None) == 0
    assert order == ["v3", "v2"]
    q = json.loads((s.data_dir / "queue.json").read_text())["shorts"]
    assert [i["source_id"] for i in q] == ["v3", "v2"]
    assert q[0]["needs_title"] and q[0]["transcript"] == "no way" and q[0]["file_url"] == "https://x/v3_0.mp4"


def test_blocked_download_keeps_the_stream_and_fails_loudly(env, monkeypatch):
    s, db = env
    db.add_source("a", "GTA 6", "2026-12-02T00:00:00+00:00")
    db.add_source("b", "GTA 6", "2026-12-01T00:00:00+00:00")
    seen = []

    def boom(self, vid):
        seen.append(vid)
        raise RuntimeError("Sign in to confirm you're not a bot")

    monkeypatch.setattr(Pipeline, "process_source", boom)
    assert cli.cmd_run(None) == 1
    assert seen == ["a"] and db.get_source("a")["status"] == "new"


def test_other_failures_get_three_tries(env):
    _, db = env
    db.add_source("a", "t", "")
    for want in ("new", "new", "failed"):
        cli.record_failure(db, "a", "ffmpeg died")
        assert db.get_source("a")["status"] == want


def test_interrupted_stream_is_picked_up_again(env, monkeypatch):
    s, db = env
    db.add_source("a", "GTA 6", "")
    db.set_source_status("a", "processing")
    order = fake_clips(monkeypatch, s, db)
    cli.cmd_run(None)
    assert order == ["a"]


def test_first_stream_is_delivered_even_if_the_second_fails(env, monkeypatch):
    s, db = env
    db.add_source("good", "GTA 6", "2026-12-02")
    db.add_source("bad", "GTA 6", "2026-12-01")
    fake_clips(monkeypatch, s, db)
    ok = Pipeline.process_source
    delivered = []
    monkeypatch.setattr(handoff, "upload", lambda p: delivered.append(p.name) or "https://x/" + p.name)

    def process(self, vid):
        if vid == "bad":
            assert delivered == ["good_0.mp4"]
            raise RuntimeError("x")
        return ok(self, vid)

    monkeypatch.setattr(Pipeline, "process_source", process)
    cli.cmd_run(None)
    assert db.get_source("bad")["status"] == "new"


def test_failed_delivery_turns_the_run_red(env, monkeypatch):
    s, db = env
    db.add_source("a", "GTA 6", "")
    fake_clips(monkeypatch, s, db)
    monkeypatch.setattr(handoff, "upload", lambda p: (_ for _ in ()).throw(RuntimeError("no space")))
    assert cli.cmd_run(None) == 1


def test_waits_when_a_week_is_queued(env, monkeypatch):
    s, db = env
    soon = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    for _ in range(14):
        db.add_clip(video_id="x", start_sec=0, end_sec=1, status="scheduled", publish_at=soon)
    assert check.queue_full(s, db)
    db.add_source("a", "GTA 6", "")
    order = fake_clips(monkeypatch, s, db)
    assert cli.cmd_run(None) == 0 and order == []


def test_old_files_are_pruned(env, monkeypatch):
    _, db = env
    calls = []
    monkeypatch.setattr(handoff, "_gh", lambda *a, **k: calls.append(a))
    old = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
    cid = db.add_clip(video_id="x", start_sec=0, end_sec=1, status="scheduled", publish_at=old, file_url="https://x/o.mp4")
    handoff.prune(db)
    assert calls[0][:4] == ("release", "delete-asset", "shorts-queue", "o.mp4") and not db.get_clip(cid)["file_url"]


def test_long_hooks_are_wrapped_to_fit():
    from app.render import build_ass

    text = build_ass([], 0, 10, "Hiding from the cops in a smoke shop")
    assert "HIDING FROM THE COPS\\NIN A SMOKE SHOP" in text


def test_transcribe_handles_silent_files(tmp_path):
    import subprocess

    from app import transcribe

    f = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=1", str(f)], check=True)
    assert transcribe.transcribe(f) == []


@pytest.mark.parametrize("cookies,expected", [("", "false"), ("/tmp/c.txt", "true")])
def test_github_waits_for_cookies(tmp_path, monkeypatch, cookies, expected):
    from app import check

    out = tmp_path / "out"
    for k, v in {"GITHUB_ACTIONS": "true", "GITHUB_OUTPUT": str(out), "DATA_DIR": str(tmp_path / "d"),
                 "YT_CHANNEL_ID": "UCtest", "PUBLISH_MODE": "handoff", "YTDLP_COOKIES_PATH": cookies,
                 "TWITCH_CHANNEL": "", "VIDEO_ID": "", "PACKAGE_DAY": ""}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(check, "discover", lambda s, db: [(FeedVideo("N1", "GTA 6", "2026-12-28"), "feed")])
    with pytest.raises(SystemExit):
        check.main()
    assert f"has_work={expected}" in out.read_text()


def test_ranking_counts_down_to_first_place():
    from app.ranking import build_list_ass

    rows = [r for r in build_list_ass("Ranking my getaways", ["worst", "best"], [5, 6]).splitlines() if "Row," in r]
    assert any("2. worst" in r and "0:00:00.00" in r for r in rows)
    assert any("1. best" in r and "0:00:05.00,0:00:11.00" in r for r in rows)
