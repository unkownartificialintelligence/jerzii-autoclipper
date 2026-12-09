import importlib
import json

from fastapi.testclient import TestClient

from app import metadata


def test_claude_picks_are_used(monkeypatch):
    reply = json.dumps([
        {"id": 2, "reason": "clean stunt landing", "hook": "He actually landed it",
         "title": "GTA 6 Stunts: Impossible Jump Landed", "description": "First try.",
         "tags": ["gta 6 stunts", "gta 6"], "social_caption": "first try 😳 #GTA6"},
        {"id": 99, "title": "invented id is dropped"},
    ])
    monkeypatch.setattr(metadata, "ask_claude", lambda *a, **k: "Here you go:\n" + reply)
    cands = [{"id": i, "start": i * 60.0, "end": i * 60 + 30.0, "score": 1.0, "transcript": "t"} for i in range(4)]
    picks = metadata.choose_and_write(cands, "GTA 6 Stream", metadata.load_keywords(), 2, "key", "model")
    assert [p["id"] for p in picks] == [2]
    assert picks[0]["title"].startswith("GTA 6 Stunts") and "#Shorts" in picks[0]["description"]


def test_claude_failure_falls_back(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setattr(metadata, "ask_claude", boom)
    cands = [{"id": i, "start": 0.0, "end": 30.0, "score": float(i), "transcript": ""} for i in range(3)]
    assert len(metadata.choose_and_write(cands, "x", [], 2, "key", "model")) == 2


def test_web_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("API_TOKEN", "secret")
    monkeypatch.setenv("YT_CHANNEL_ID", "")
    import app.main as main
    main = importlib.reload(main)
    cid = main.db.add_clip(video_id="V1", start_sec=10, end_sec=40, score=1.5, title="GTA 6 <Test>",
                           hook="WATCH", description="d", tags=["gta 6"], path=str(tmp_path / "x.mp4"))
    with TestClient(main.app) as client:
        assert client.get("/health").json()["ok"] is True
        assert client.get("/api/queue").status_code == 401
        assert client.get("/api/queue?token=secret").json()[0]["id"] == cid
        page = client.get("/?token=secret").text
        assert "GTA 6 &lt;Test&gt;" in page and "Skip" in page
        assert client.post(f"/api/clips/{cid}/skip", headers={"X-API-Token": "secret"}).json() == {"skipped": cid}
        assert main.db.get_clip(cid)["status"] == "skipped"
