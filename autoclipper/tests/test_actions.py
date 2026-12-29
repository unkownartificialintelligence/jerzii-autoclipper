"""The GitHub Actions entry points: quick check and the one-shot run."""
import subprocess

import pytest

from app import check, cli, sources
from app.db import DB
from app.sources import FeedVideo

FEED = [
    FeedVideo("NEW1", "GTA 6 stunt stream", "2026-12-11T02:00:00+00:00"),
    FeedVideo("DONE1", "GTA 6 easter eggs", "2026-12-10T02:00:00+00:00"),
    FeedVideo("LIVE1", "GTA 6 live now", "2026-12-12T02:00:00+00:00"),
    FeedVideo("RDR1", "Red Dead night", "2026-12-12T02:00:00+00:00"),
]


def test_check_finds_only_new_gta_work(tmp_path):
    db = DB(tmp_path / "q.db")
    db.add_source("DONE1", "x", "")
    db.set_source_status("DONE1", "done")
    db.add_source("LIVE1", "x", "")
    db.set_source_status("LIVE1", "failed", "still live or upcoming; will retry after the stream ends")
    todo = check.needs_work(FEED, db, ("gta",), "2026-11-19")
    assert todo == ["NEW1", "LIVE1"]


def test_check_writes_github_output(tmp_path, monkeypatch):
    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("YT_CHANNEL_ID", "UCtest")
    monkeypatch.setenv("PUBLISH_MODE", "off")
    monkeypatch.setattr(sources, "fetch_channel_feed", lambda cid: FEED)
    with pytest.raises(SystemExit):
        check.main()
    assert out.read_text() == "has_work=true\n"


@pytest.fixture
def stream(tmp_path):
    p = tmp_path / "s.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=120",
         "-f", "lavfi", "-i", "sine=frequency=300:duration=120",
         "-filter:a", "volume='if(between(t,60,72),1.0,0.02)':eval=frame",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(p)],
        check=True,
    )
    return p


def test_cli_run_end_to_end(tmp_path, monkeypatch, stream):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("YT_CHANNEL_ID", "UCtest")
    monkeypatch.setenv("WHISPER_MODEL", "none")
    monkeypatch.setenv("CLIPS_PER_SOURCE", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("GOOGLE_REFRESH_TOKEN", "")
    monkeypatch.setenv("BACKLOG_ENABLED", "false")
    monkeypatch.setattr(sources, "fetch_channel_feed", lambda cid: FEED[:1])

    def fake_download(video_id, out_dir, cookies="", max_height=720):
        out_dir.mkdir(parents=True, exist_ok=True)
        dst = out_dir / f"{video_id}.mp4"
        dst.write_bytes(stream.read_bytes())
        return dst, {"title": "GTA 6 stunt stream"}

    monkeypatch.setattr(sources, "download", fake_download)
    assert cli.cmd_run(None) == 0
    text = summary.read_text()
    assert "Shorts made: 1" in text and "Google secrets are missing" in text and "TikTok / Reels" in text
    db = DB(tmp_path / "d" / "autoclipper.db")
    assert db.get_source("NEW1")["status"] == "done"
    assert db.clips("rendered")[0]["start_sec"] <= 62

    # next run on a fresh machine: the file is gone, so the Short is marked expired, not re-uploaded
    for c in db.clips():
        __import__("os").remove(c["path"])
    monkeypatch.setattr(cli.publish, "check_login", lambda *a: None)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "x")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "y")
    monkeypatch.setenv("GOOGLE_REFRESH_TOKEN", "z")
    assert cli.cmd_run(None) == 0
    assert db.clips()[0]["status"] == "expired"


def test_cli_uses_archive_when_nothing_new(tmp_path, monkeypatch, stream):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("YT_CHANNEL_ID", "UCtest")
    monkeypatch.setenv("WHISPER_MODEL", "none")
    monkeypatch.setenv("CLIPS_PER_SOURCE", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("BACKLOG_MIN_MINUTES", "1")
    monkeypatch.setattr(sources, "fetch_channel_feed", lambda cid: [])
    monkeypatch.setattr(sources, "list_channel_archive", lambda *a, **k: [
        FeedVideo("OLD1", "Red Dead Online posse night", "20250101", duration=120, views=500)])

    def fake_download(video_id, out_dir, cookies="", max_height=720):
        out_dir.mkdir(parents=True, exist_ok=True)
        dst = out_dir / f"{video_id}.mp4"
        dst.write_bytes(stream.read_bytes())
        return dst, {"title": "Red Dead Online posse night"}

    monkeypatch.setattr(sources, "download", fake_download)
    assert cli.cmd_run(None) == 0
    text = summary.read_text()
    assert "clipped from the archive: Red Dead Online posse night" in text and "Shorts made: 1" in text
    clip = DB(tmp_path / "d" / "autoclipper.db").clips()[0]
    assert "gta" not in (clip["title"] + " ".join(clip["tags"])).lower()
