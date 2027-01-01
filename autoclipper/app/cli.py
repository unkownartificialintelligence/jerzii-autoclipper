"""One-shot runs for GitHub Actions (no always-on server needed).

  python -m app.cli run                 # check channel, clip new streams, upload/schedule Shorts
  python -m app.cli run --video ID      # also clip one specific video of yours
  python -m app.cli package --day 2     # long-video package for calendar day 2

Writes a readable report to $GITHUB_STEP_SUMMARY when it exists.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

from . import handoff, packaging, publish
from .check import queue_full
from .config import load_settings
from .db import DB
from .pipeline import Pipeline

log = logging.getLogger("autoclipper")


def summary(lines: list[str]) -> None:
    text = "\n".join(lines) + "\n"
    print(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


BLOCKED = ("sign in to confirm", "not a bot", "http error 429", "http error 403")
MAX_TRIES = 3


def record_failure(db: DB, vid: str, err: str) -> bool:
    """Decide whether a failed stream gets another chance. Returns True if downloads are blocked."""
    low = err.lower()
    if any(b in low for b in BLOCKED):
        db.set_source_status(vid, "new", err[:500])  # not the stream's fault: keep it for later
        return True
    if "still live" in low:
        db.set_source_status(vid, "failed", err[:500])  # discover() re-queues it once it ends
        return False
    tries = int(db.get_meta(f"tries:{vid}") or 0) + 1
    db.set_meta(f"tries:{vid}", str(tries))
    db.set_source_status(vid, "new" if tries < MAX_TRIES else "failed", err[:500])
    return False


def pick_sources(db: DB, video: str | None, limit: int) -> list[str]:
    """Only the video you asked for, or else the newest streams."""
    if video:
        return [video]
    rows = sorted(db.sources("new"), key=lambda r: r["published"] or "", reverse=True)
    return [r["video_id"] for r in rows[:limit]]


def cmd_run(video: str | None) -> int:
    started = time.monotonic()
    s = load_settings()
    s.ensure_dirs()
    db = DB(s.db_path)
    pipe = Pipeline(s, db)  # worker thread is not started: everything runs in order below

    if s.needs_google and s.has_google:
        try:  # a dead login must not use up streams
            publish.check_login(s.google_client_id, s.google_client_secret, s.google_refresh_token)
        except Exception as e:
            summary(["## Jerzii AutoClipper run", "", f"- ❌ Google sign-in no longer works, so nothing was clipped: {str(e)[:200]}"])
            return 1

    for src in db.sources("processing"):  # a run that was cut off left these behind
        record_failure(db, src["video_id"], "the last run stopped before finishing")

    full = queue_full(s, db)
    added = pipe.poll() if (s.channel_id or s.twitch_channel) and not full else []
    if video:
        pipe.enqueue(video)
    todo = pick_sources(db, video, s.max_sources_per_run) if video or not full else []
    errors: list[str] = []
    backlog: list[str] = []
    if not todo:
        try:
            backlog = pipe.fill_from_backlog()
        except Exception as e:
            log.exception("backlog lookup failed")
            errors.append(f"backlog lookup failed: {str(e)[:200]}")
        todo = backlog

    made: list[int] = []
    published: list[dict] = []
    blocked = False
    for n, vid in enumerate(todo):
        if n and time.monotonic() - started > s.run_budget_minutes * 60:
            log.info("time budget used; the rest waits for the next run")
            break
        try:
            made += pipe.process_source(vid)
        except Exception as e:
            log.exception("processing %s failed", vid)
            errors.append(f"{vid}: {str(e)[:200]}")
            blocked = record_failure(db, vid, str(e))
            if blocked:
                errors.append("Downloads are blocked from GitHub. Add the `YTDLP_COOKIES` secret "
                              "(SETUP.md, \"If downloads fail\"). The stream was kept for the next run.")
                break
        published += pipe.publish_due()  # after every stream, so a later failure can't lose these
    if not todo:
        published += pipe.publish_due()
    if s.publish_mode == "handoff":
        handoff.prune(db)
        handoff.write_queue(db, s.data_dir / "queue.json")
    errors += [f"not delivered: {e}" for e in pipe.publish_errors]

    lines = ["## Jerzii AutoClipper run", ""]
    lines.append(f"- Mode: `{s.publish_mode}` · slots {', '.join(s.slots)} ({s.timezone})")
    lines.append(f"- New streams found: {len(added)} · processed: {len(todo)} · Shorts made: {len(made)}")
    if backlog:
        titles = ", ".join((db.get_source(v) or {}).get("title") or v for v in backlog)
        lines.append(f"- No new streams, so clipped from the archive: {titles}")
    lines.append(f"- {'Queued for posting' if s.publish_mode == 'handoff' else 'Uploaded to YouTube'} this run: {len(published)}")
    if not s.channel_id and not s.twitch_channel:
        lines.append("- ⚠️ Neither `YT_CHANNEL_ID` nor `TWITCH_CHANNEL` is set, so nothing was checked.")
    else:
        where = [w for w, on in (("YouTube", s.channel_id), (f"Twitch ({s.twitch_channel})", s.twitch_channel)) if on]
        lines.append(f"- Watching: {' + '.join(where)}")
    if s.needs_google and not s.has_google:
        lines.append("- ⚠️ Google secrets are missing: Shorts were made but not uploaded. Download them from this run's artifacts.")
    for e in errors:
        lines.append(f"- ❌ {e}")
    if published:
        lines += ["", "| Short | Link | Posting time |", "|---|---|---|"]
        for p in published:
            c = db.get_clip(p["clip"]) or {}
            lines.append(
                f"| {c.get('title', '')} | {p['url']} | {p['publish_at'] or 'private'} |"
            )
    new_clips = [db.get_clip(i) for i in made]
    if new_clips:
        lines += ["", "### TikTok / Reels captions", ""]
        for c in new_clips:
            if c:
                lines.append(f"- **{Path(c['path']).name}**: {c['social_caption']}")
    summary(lines)
    return 1 if blocked or pipe.publish_errors or (errors and not made) else 0


def cmd_cut(file: str, out: str, start: float, end: float, hook: str, captions: bool) -> int:
    """Cut one chosen moment from a video file that is already on disk."""
    from . import render, transcribe

    src, dst = Path(file), Path(out)
    dst.parent.mkdir(parents=True, exist_ok=True)
    words = []
    if captions:
        segments = transcribe.transcribe(src, load_settings().whisper_model)
        words = transcribe.words_between(segments, start, end)
    ass = dst.with_suffix(".ass")
    ass.write_text(render.build_ass(words, start, end, hook), encoding="utf-8")
    render.render_short(src, start, end, dst, ass)
    ass.unlink()
    print(dst)
    return 0


def cmd_scan(file: str, count: int) -> int:
    """Print the liveliest moments of a video file, best first, with what is said in each."""
    import json

    from . import highlights, media, transcribe

    src, s = Path(file), load_settings()
    segments = transcribe.transcribe(src, s.whisper_model) if s.whisper_model != "none" else []
    scored = highlights.score_windows(media.loudness_per_second(src), media.scene_changes(src), segments, media.duration(src))
    for c in sorted(highlights.pick_top(scored, k=count), key=lambda c: -c.score):
        print(json.dumps({"start": c.start, "end": c.end, "score": round(c.score, 2),
                          "said": transcribe.text_between(segments, c.start, c.end)}))
    return 0


def cmd_package(day: int) -> int:
    path = packaging.package_day(day)
    summary([f"## Package for day {day}", "", Path(path).read_text(encoding="utf-8")])
    return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="autoclipper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--video", default=None)
    p = sub.add_parser("package")
    p.add_argument("--day", type=int, required=True)
    c = sub.add_parser("cut", help="cut one moment from a local file")
    c.add_argument("--file", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--start", type=float, required=True)
    c.add_argument("--end", type=float, required=True)
    c.add_argument("--hook", default="")
    c.add_argument("--captions", action="store_true")
    n = sub.add_parser("scan", help="list the liveliest moments of a local file")
    n.add_argument("--file", required=True)
    n.add_argument("--count", type=int, default=10)
    k = sub.add_parser("rank", help="build a countdown Short from a JSON file: {title, countdown, moments: [{file, start, end, label}]}; countdown false tells a story in order")
    k.add_argument("--spec", required=True)
    k.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.cmd == "rank":
        import json

        from .ranking import make_ranking
        spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
        print(make_ranking(spec["title"], spec["moments"], Path(a.out), spec.get("countdown", True)))
        sys.exit(0)
    if a.cmd == "cut":
        sys.exit(cmd_cut(a.file, a.out, a.start, a.end, a.hook, a.captions))
    if a.cmd == "scan":
        sys.exit(cmd_scan(a.file, a.count))
    sys.exit(cmd_run(a.video) if a.cmd == "run" else cmd_package(a.day))


if __name__ == "__main__":
    main()
