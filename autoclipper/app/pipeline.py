"""The full loop: find new streams -> cut Shorts -> write metadata -> schedule uploads."""
from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path

from . import handoff, highlights, media, metadata, publish, render, sources, transcribe
from .config import Settings
from .db import DB

log = logging.getLogger(__name__)


class Pipeline:
    def __init__(self, settings: Settings, db: DB):
        self.s = settings
        self.db = db
        self.jobs: "queue.Queue[str]" = queue.Queue()
        self._worker = threading.Thread(target=self._work, daemon=True, name="clipper")
        self._started = False
        self.publish_errors: list[str] = []

    # ---------- background worker (one heavy job at a time) ----------
    def start(self) -> None:
        if not self._started:
            self._worker.start()
            self._started = True
            for src in self.db.sources("new") + self.db.sources("processing"):
                self.jobs.put(src["video_id"])

    def _work(self) -> None:
        while True:
            vid = self.jobs.get()
            try:
                self.process_source(vid)
            except Exception as e:  # keep the worker alive
                log.exception("processing %s failed", vid)
                self.db.set_source_status(vid, "failed", str(e)[:500])
            finally:
                self.jobs.task_done()

    # ---------- step 1: watch the channel ----------
    def poll(self) -> list[str]:
        """New YouTube uploads, new Twitch broadcasts and top Twitch clips."""
        from .discover import discover

        if not (self.s.channel_id or self.s.twitch_channel):
            log.warning("neither YT_CHANNEL_ID nor TWITCH_CHANNEL is set; skipping poll")
            return []
        added = []
        for v, origin in discover(self.s, self.db):
            if self.db.add_source(v.video_id, v.title, v.published, origin=origin, game=v.game):
                added.append(v.video_id)
            elif (src := self.db.get_source(v.video_id)) and src["status"] == "failed":
                self.db.set_source_status(v.video_id, "new")  # stream had ended by now
            else:
                continue
            self.jobs.put(v.video_id)
        if added:
            log.info("new sources: %s", added)
        return added

    def fill_from_backlog(self, now=None) -> list[str]:
        """No new streams? Queue older ones so there is always something to post.

        Stops once enough Shorts are waiting (BACKLOG_QUEUE_DAYS of posting slots), so the
        schedule never runs weeks ahead, and pauses for a day once the archive is used up.
        """
        from datetime import datetime, timezone

        from .check import backlog_wanted

        s = self.s
        now = now or datetime.now(timezone.utc)
        if not backlog_wanted(s, self.db, now):
            return []
        archive: list = []
        if s.channel_id:
            archive += sources.list_channel_archive(s.channel_id, s.backlog_tabs, s.ytdlp_cookies_path)
        if s.twitch_channel:
            for kind in ("highlights", "archives"):  # highlights never expire; old broadcasts do
                try:
                    archive += sources.list_twitch_videos(s.twitch_channel, kind, s.ytdlp_cookies_path, limit=100)
                except Exception as e:
                    log.info("Twitch %s unavailable: %s", kind, e)
        picks = sources.pick_backlog(
            archive, lambda vid: self.db.get_source(vid) is not None,
            s.backlog_title_filter, s.backlog_min_minutes, s.backlog_per_run,
        )
        if not picks:
            self.db.set_meta("backlog_empty_at", now.isoformat(timespec="seconds"))
            log.info("backlog: every older stream has been clipped")
            return []
        for v in picks:
            self.db.add_source(v.video_id, v.title, v.published, origin="backlog", game=v.game)
            self.jobs.put(v.video_id)
        log.info("backlog: queued %s", [v.video_id for v in picks])
        return [v.video_id for v in picks]

    def enqueue(self, video_id: str, title: str = "manual") -> None:
        self.db.add_source(video_id, title, "", origin="manual")
        self.db.set_source_status(video_id, "new")
        self.jobs.put(video_id)

    # ---------- step 2: cut Shorts from one source ----------
    def process_source(self, video_id: str, local_path: Path | None = None) -> list[int]:
        s = self.s
        s.ensure_dirs()
        self.db.set_source_status(video_id, "processing")
        src = self.db.get_source(video_id) or {"title": video_id}
        title = src.get("title") or video_id

        game = src.get("game") or ""
        if local_path is None:
            path, info = sources.download(video_id, s.videos_dir, s.ytdlp_cookies_path, s.source_max_height)
            title = info.get("title") or title
            game = game or str(info.get("game") or info.get("category") or "")
        else:
            path = local_path
        total = media.duration(path)
        if src.get("origin") == "backlog" and total < s.backlog_min_minutes * 60:
            if local_path is None:
                path.unlink(missing_ok=True)
            self.db.set_source_status(video_id, "skipped", "too short for the backlog")
            return []
        if total > s.max_source_minutes * 60:
            log.info("%s is long (%.0f min); analysing all of it", video_id, total / 60)

        transcript = transcribe.transcribe(path, s.whisper_model) if s.whisper_model != "none" else []
        cands = []
        if src.get("origin") == "twitch_clip":
            # a viewer already picked this moment: keep the whole clip (up to 60s), no scoring
            end = round(min(total, 60.0), 2)
            pool = []
            if not (s.skip_letterbox and media.letterbox_fraction(path, 0.0, min(end, 20.0)) < 0.86):
                cands.append({"id": 0, "start": 0.0, "end": end, "score": 1.0,
                              "transcript": transcribe.text_between(transcript, 0.0, end)})
        else:
            loud = media.loudness_per_second(path)
            scenes = media.scene_changes(path)
            window = int((s.clip_min_sec + s.clip_max_sec) / 2)
            scored = highlights.score_windows(loud, scenes, transcript, total, window=window)
            pool = highlights.pick_top(scored, k=s.clips_per_source * 3)

        for i, c in enumerate(pool):
            c = highlights.snap_to_speech(c, transcript, s.clip_min_sec, s.clip_max_sec, total)
            if s.skip_letterbox and media.letterbox_fraction(path, c.start, c.end - c.start) < 0.86:
                log.info("skip %s %.0f-%.0f: looks like a cutscene", video_id, c.start, c.end)
                continue
            cands.append(
                {"id": i, "start": c.start, "end": c.end, "score": c.score,
                 "transcript": transcribe.text_between(transcript, c.start, c.end)}
            )
        if not cands:
            self.db.set_source_status(video_id, "done", "no usable moments found")
            return []

        k = 1 if src.get("origin") == "twitch_clip" else s.clips_per_source
        picks = metadata.choose_and_write(
            cands, title, metadata.load_keywords(), k, s.anthropic_api_key, s.anthropic_model, game=game
        )
        if s.twitch_plug and s.twitch_channel:
            for p in picks:
                p["description"] = f"{p['description']}\n\nLive on Twitch: https://twitch.tv/{s.twitch_channel}"
        by_id = {c["id"]: c for c in cands}
        made: list[int] = []
        for p in picks:
            c = by_id[p["id"]]
            out = s.clips_dir / f"{sources.safe_name(video_id)}_{int(c['start'])}.mp4"
            ass = out.with_suffix(".ass")
            ass.write_text(
                render.build_ass(transcribe.words_between(transcript, c["start"], c["end"]), c["start"], c["end"], p["hook"]),
                encoding="utf-8",
            )
            try:
                render.render_short(path, c["start"], c["end"], out, ass)
            except Exception as e:
                log.warning("render failed for %s@%s: %s", video_id, c["start"], e)
                continue
            made.append(
                self.db.add_clip(
                    video_id=video_id, start_sec=c["start"], end_sec=c["end"], score=c["score"],
                    reason=p["reason"], hook=p["hook"], title=p["title"], description=p["description"],
                    tags=p["tags"], social_caption=p["social_caption"], path=str(out), status="rendered",
                    transcript=c["transcript"][:3000], needs_title=int(p.get("needs_title", False)),
                )
            )
        if local_path is None:
            path.unlink(missing_ok=True)  # free the disk; the VOD stays on YouTube/Twitch
        self.db.set_source_status(video_id, "done")
        log.info("%s -> %d Shorts", video_id, len(made))
        return made

    # ---------- step 3: schedule and upload ----------
    def publish_due(self) -> list[dict]:
        s = self.s
        if s.publish_mode == "off":
            return []
        if s.needs_google and not s.has_google:
            log.warning("Google credentials missing; Shorts stay in the queue")
            return []
        ready = []
        for clip in self.db.clips("rendered", limit=s.max_uploads_per_run * 3):
            if not clip.get("path") or not Path(clip["path"]).exists():
                # file is gone (e.g. a GitHub Actions run ended before uploading)
                self.db.update_clip(clip["id"], status="expired", error="video file no longer available")
                continue
            ready.append(clip)
            if len(ready) >= s.max_uploads_per_run:
                break
        if not ready:
            return []
        hand = s.publish_mode == "handoff"
        yt = None if hand else publish.youtube_client(
            s.google_client_id, s.google_client_secret, s.google_refresh_token)
        slots = publish.next_free_slots(self.db.taken_publish_times(), s.slots, s.timezone, len(ready))
        results = []
        for clip, slot in zip(ready, slots):
            if hand:
                try:
                    url = handoff.upload(Path(clip["path"]))
                except Exception as e:
                    self.db.update_clip(clip["id"], status="failed", error=str(e)[:500])
                    self.publish_errors.append(f"{clip['title']}: {str(e)[:200]}")
                    log.exception("handoff failed for clip %s", clip["id"])
                    continue
                self.db.update_clip(clip["id"], status="scheduled", file_url=url, publish_at=slot.isoformat(), error=None)
                results.append({"clip": clip["id"], "url": url, "publish_at": slot.isoformat()})
                continue
            when = slot if s.publish_mode == "public_scheduled" else None
            body = publish.build_body(clip["title"], clip["description"], clip["tags"], when)
            try:
                yt_id = publish.upload(yt, Path(clip["path"]), body)
            except Exception as e:
                self.db.update_clip(clip["id"], status="failed", error=str(e)[:500])
                self.publish_errors.append(f"{clip['title']}: {str(e)[:200]}")
                log.exception("upload failed for clip %s", clip["id"])
                if "quotaExceeded" in str(e) or "uploadLimitExceeded" in str(e):
                    break
                continue
            status = "scheduled" if when else "uploaded"
            self.db.update_clip(
                clip["id"], status=status, youtube_id=yt_id, publish_at=(when.isoformat() if when else None), error=None
            )
            results.append({"clip": clip["id"], "youtube_id": yt_id, "url": f"https://youtube.com/shorts/{yt_id}", "publish_at": when.isoformat() if when else None})
        return results
