import json
from datetime import datetime, timedelta, timezone

import pytest

from app import post

NOW = datetime(2027, 1, 5, 12, tzinfo=timezone.utc)


def write(tmp_path, **over):
    (tmp_path / "s.mp4").write_bytes(b"x")
    data = {"file": "s.mp4", "title": "GTA 6", "publish_at": (NOW + timedelta(hours=5)).isoformat()} | over
    p = tmp_path / "post.json"
    p.write_text(json.dumps(data))
    return p


def test_good_post_loads(tmp_path):
    assert post.load_post(write(tmp_path), NOW)["title"] == "GTA 6"


@pytest.mark.parametrize("over", [
    {"publish_at": None}, {"publish_at": "2027-01-05T20:00:00"}, {"publish_at": (NOW - timedelta(hours=1)).isoformat()},
    {"publish_at": (NOW + timedelta(days=90)).isoformat()}, {"title": ""}, {"title": "x" * 101},
    {"file": "../s.mp4"}, {"file": "missing.mp4"},
])
def test_bad_post_is_refused(tmp_path, over):
    with pytest.raises(ValueError):
        post.load_post(write(tmp_path, **over), NOW)


def test_schedule_must_be_confirmed_by_youtube():
    ok = {"id": "a", "status": {"privacyStatus": "private", "publishAt": "2027-01-05T17:00:00Z"}}
    post.confirm_scheduled(ok, NOW + timedelta(hours=5))
    for status in ({"privacyStatus": "public"}, {"privacyStatus": "private"}):
        with pytest.raises(RuntimeError):
            post.confirm_scheduled({"id": "a", "status": status}, NOW + timedelta(hours=5))


class FakeYouTube:
    def __init__(self, cid):
        self.cid = cid

    def channels(self):
        return self

    def list(self, **_):
        return self

    def execute(self):
        return {"items": [{"id": self.cid, "snippet": {"title": "Someone"}}]}


def test_wrong_channel_is_refused():
    assert post.check_channel(FakeYouTube("UCme"), "UCme") == "Someone"
    with pytest.raises(RuntimeError):
        post.check_channel(FakeYouTube("UCother"), "UCme")


def test_story_list_is_in_order_without_numbers():
    from app.ranking import build_list_ass

    rows = [r for r in build_list_ass("Down 5-3", ["4-5", "5-5"], [5, 6], countdown=False).splitlines() if "Row," in r]
    assert not any("1." in r.split("}")[-1] for r in rows)
    assert [r.split("}")[-1] for r in rows if "0:00:05.00,0:00:11.00" in r] == ["4-5", "5-5"]
