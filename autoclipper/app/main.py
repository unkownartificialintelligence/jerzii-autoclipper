"""Web service: runs the schedule in the background and gives you a dashboard + API.

Endpoints (all but /health need ?token=API_TOKEN or the X-API-Token header):
  GET  /                      dashboard of every Short and where it is
  GET  /api/queue             JSON list of clips (for TikTok/Reels cross-posting tools)
  GET  /clips/{id}.mp4        download a finished Short
  POST /api/run/poll          check the channel for new streams now
  POST /api/run/publish       upload/schedule ready Shorts now
  POST /api/source/{video_id} clip a specific video now
  POST /api/clips/{id}/skip   pull a Short from the queue
  POST /api/package/{day}     write the long-video package for a calendar day
  GET  /packages/{day}        read that package
"""
from __future__ import annotations

import html
import logging
import threading

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse

from . import packaging
from .config import load_settings
from .db import DB
from .pipeline import Pipeline

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("autoclipper")

settings = load_settings()
settings.ensure_dirs()
db = DB(settings.db_path)
pipe = Pipeline(settings, db)
sched = BackgroundScheduler(timezone=settings.timezone)
app = FastAPI(title="Jerzii AutoClipper")


def auth(token: str | None = Query(default=None), x_api_token: str | None = Header(default=None)) -> None:
    if not settings.api_token:
        raise HTTPException(503, "Set API_TOKEN first")
    if (token or x_api_token) != settings.api_token:
        raise HTTPException(401, "bad token")


def _safe(fn, name):
    def run():
        try:
            fn()
        except Exception:
            log.exception("%s failed", name)
    return run


@app.on_event("startup")
def startup() -> None:
    pipe.start()
    def poll_then_backlog():
        pipe.poll()
        if pipe.jobs.empty():
            pipe.fill_from_backlog()

    sched.add_job(_safe(poll_then_backlog, "poll"), "interval", minutes=settings.poll_minutes, id="poll")
    sched.add_job(_safe(pipe.publish_due, "publish"), "interval", minutes=30, id="publish")
    sched.start()
    threading.Thread(target=_safe(pipe.poll, "first poll"), daemon=True).start()
    log.info("AutoClipper up: channel=%s mode=%s slots=%s", settings.channel_id, settings.publish_mode, settings.slots)


@app.on_event("shutdown")
def shutdown() -> None:
    sched.shutdown(wait=False)


@app.get("/health")
def health() -> dict:
    return {"ok": True, "queue": pipe.jobs.qsize()}


@app.get("/api/queue", dependencies=[Depends(auth)])
def api_queue(status: str | None = None) -> list[dict]:
    return db.clips(status)


@app.get("/api/sources", dependencies=[Depends(auth)])
def api_sources() -> list[dict]:
    return db.sources()


@app.get("/clips/{clip_id}.mp4", dependencies=[Depends(auth)])
def clip_file(clip_id: int):
    c = db.get_clip(clip_id)
    if not c or not c.get("path"):
        raise HTTPException(404)
    return FileResponse(c["path"], media_type="video/mp4", filename=f"jerzii_short_{clip_id}.mp4")


@app.post("/api/run/poll", dependencies=[Depends(auth)])
def run_poll() -> dict:
    return {"added": pipe.poll()}


@app.post("/api/run/publish", dependencies=[Depends(auth)])
def run_publish() -> dict:
    return {"published": pipe.publish_due()}


@app.post("/api/source/{video_id}", dependencies=[Depends(auth)])
def add_source(video_id: str) -> dict:
    pipe.enqueue(video_id)
    return {"queued": video_id, "position": pipe.jobs.qsize()}


@app.post("/api/clips/{clip_id}/skip", dependencies=[Depends(auth)])
def skip_clip(clip_id: int) -> dict:
    c = db.get_clip(clip_id)
    if not c:
        raise HTTPException(404)
    if c["status"] != "rendered":
        raise HTTPException(409, "already uploaded; remove it in YouTube Studio")
    db.update_clip(clip_id, status="skipped")
    return {"skipped": clip_id}


@app.post("/api/package/{day}", dependencies=[Depends(auth)])
def make_package(day: int) -> dict:
    return {"file": str(packaging.package_day(day))}


@app.get("/packages/{day}", dependencies=[Depends(auth)], response_class=PlainTextResponse)
def read_package(day: int) -> str:
    p = settings.packages_dir / f"day{day:02d}.md"
    if not p.exists():
        raise HTTPException(404, "not generated yet; POST /api/package/{day}")
    return p.read_text(encoding="utf-8")


STATUS_COLORS = {"rendered": "#f5b301", "scheduled": "#3b82f6", "uploaded": "#22c55e", "failed": "#ef4444", "skipped": "#6b7280"}


@app.get("/", response_class=HTMLResponse, dependencies=[Depends(auth)])
def dashboard(token: str | None = Query(default=None)) -> str:
    clips = db.clips()
    srcs = db.sources()
    t = html.escape(token or "")
    cards = []
    for c in clips:
        color = STATUS_COLORS.get(c["status"], "#999")
        when = html.escape(c.get("publish_at") or "")
        yt = f'<a href="https://youtube.com/shorts/{c["youtube_id"]}" target="_blank">open</a>' if c.get("youtube_id") else ""
        skip = (
            f'<form method="post" action="/api/clips/{c["id"]}/skip?token={t}"><button>Skip</button></form>'
            if c["status"] == "rendered" else ""
        )
        cards.append(f"""
        <div class="card">
          <video src="/clips/{c['id']}.mp4?token={t}" controls preload="none"></video>
          <div class="meta">
            <span class="pill" style="background:{color}">{c['status']}</span> {when} {yt}
            <h3>{html.escape(c.get('title') or '')}</h3>
            <p class="hook">{html.escape(c.get('hook') or '')}</p>
            <p class="small">{html.escape(c.get('reason') or '')}</p>
            <p class="small">src {c['video_id']} @ {int(c['start_sec'])}s · score {c['score']:.2f}</p>
            {skip}
          </div>
        </div>""")
    src_rows = "".join(
        f"<tr><td>{html.escape(s['title'] or s['video_id'])}</td><td>{s['status']}</td><td>{html.escape(s.get('error') or '')}</td></tr>"
        for s in srcs[:20]
    )
    return f"""<!doctype html><html><head><meta name=viewport content="width=device-width,initial-scale=1">
<title>Jerzii AutoClipper</title>
<style>
body{{font-family:system-ui,sans-serif;background:#0b0b10;color:#eee;margin:0;padding:20px}}
h1{{margin:0 0 4px}} .sub{{color:#9aa;margin-bottom:20px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:16px}}
.card{{background:#16161f;border-radius:14px;overflow:hidden}} video{{width:100%;aspect-ratio:9/16;background:#000}}
.meta{{padding:12px}} h3{{font-size:15px;margin:8px 0 4px}} .hook{{color:#ffd54a;font-weight:700;margin:0}}
.small{{color:#8a8f9c;font-size:12px;margin:4px 0}} .pill{{padding:2px 8px;border-radius:99px;font-size:12px;color:#000}}
table{{width:100%;border-collapse:collapse;margin:24px 0;font-size:13px}} td{{border-bottom:1px solid #222;padding:6px}}
button{{background:#333;color:#eee;border:0;border-radius:8px;padding:6px 12px;cursor:pointer}} a{{color:#7cc4ff}}
</style></head><body>
<h1>Jerzii AutoClipper</h1>
<div class="sub">Mode: {settings.publish_mode} · Slots: {", ".join(settings.slots)} ({settings.timezone}) · Jobs waiting: {pipe.jobs.qsize()}</div>
<div class="grid">{''.join(cards) or '<p>No Shorts yet. New GTA streams are checked every ' + str(settings.poll_minutes) + ' minutes.</p>'}</div>
<h2>Sources</h2><table>{src_rows}</table>
</body></html>"""
