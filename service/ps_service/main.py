"""FastAPI app: /v1 REST API (+ optional upstream web UI at /)."""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from . import config
from .jobs import ACTIVE, Job, JobManager, QueueFull, parse_pin_id
from .models import JobRequest

log = logging.getLogger("ps_service")
SETTINGS = config.load()
os.environ.setdefault("PS_OUTPUT_DIR", SETTINGS.output_dir)   # consumed by upstream web UI
os.environ.setdefault("PS_QUIET", "1")                         # no rich live displays in a server

MANAGER: JobManager | None = None


def manager() -> JobManager:
    global MANAGER
    if MANAGER is None:
        MANAGER = JobManager(SETTINGS)
    return MANAGER


def require_key(x_api_key: str | None = Header(None),
                authorization: str | None = Header(None)) -> None:
    if not SETTINGS.api_key:
        return
    supplied = x_api_key or ""
    if not supplied and authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if not hmac.compare_digest(supplied.encode(), SETTINGS.api_key.encode()):
        raise HTTPException(401, "invalid or missing API key (X-API-Key or Bearer token)")


router = APIRouter(prefix="/v1")
secured = APIRouter(prefix="/v1", dependencies=[Depends(require_key)])


def _compact(pin: dict) -> dict:
    return {k: v for k, v in pin.items() if k != "image_variants"}


def _wait(job: Job, seconds: float) -> None:
    seconds = max(0.0, min(seconds, SETTINGS.max_wait_s))
    if seconds:
        job.done.wait(seconds)


@router.get("/health")
def health():
    return {"ok": True, "auth_required": bool(SETTINGS.api_key)}


@secured.get("/config")
def get_config():
    """Effective defaults and caps. Clients/agents should read this to know what is tunable."""
    return SETTINGS.public()


@secured.post("/jobs", status_code=202)
async def create_job(req: JobRequest, wait: float = Query(0, ge=0, description=(
        "Block up to this many seconds (capped by PS_MAX_WAIT) and return the finished job if it completes"))):
    try:
        job = manager().submit(req)
    except QueueFull as e:
        raise HTTPException(429, str(e))
    if wait:
        await run_in_threadpool(_wait, job, wait)
    return job.view()


@secured.get("/jobs")
def list_jobs(limit: int = Query(50, ge=1, le=200)):
    return {"jobs": manager().list(limit)}


@secured.get("/jobs/{job_id}")
async def get_job(job_id: str, wait: float = Query(0, ge=0)):
    """Status/progress. `wait` long-polls until the job finishes (or the wait elapses)."""
    job = manager().get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    if isinstance(job, dict):
        return {k: v for k, v in job.items() if k != "pins"}
    if wait and job.status in ACTIVE:
        await run_in_threadpool(_wait, job, wait)
    return job.view()


@secured.get("/jobs/{job_id}/result")
def job_result(job_id: str, compact: bool = True, offset: int = Query(0, ge=0),
               limit: int = Query(500, ge=1, le=2000)):
    """Pins of a job (available while running too: partial results)."""
    job = manager().get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    snap = job if isinstance(job, dict) else job.snapshot()
    pins = snap["pins"]
    page = pins[offset:offset + limit]
    return {**{k: v for k, v in snap.items() if k != "pins"},
            "total": len(pins), "offset": offset,
            "pins": [_compact(p) for p in page] if compact else page}


@secured.post("/jobs/{job_id}/cancel")
def cancel(job_id: str):
    if manager().get(job_id) is None:
        raise HTTPException(404, "unknown job")
    return {"cancelled": manager().cancel(job_id)}


@secured.get("/suggest")
async def suggest(q: str = Query(..., min_length=2)):
    from pinterest_scraper.http import build_session
    from pinterest_scraper.scraper import typeahead_suggestions

    def go():
        return typeahead_suggestions(build_session(SETTINGS.proxies or None), q)
    try:
        return {"suggestions": await run_in_threadpool(go)}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"suggest failed: {e}")


@secured.get("/pins/{pin}")
async def pin_details(pin: str):
    """One pin's full metadata, synchronously. `pin` is an id or a pin URL."""
    from pinterest_scraper.http import build_session
    from pinterest_scraper.scraper import extract_pin, get_pin_details

    def go():
        session = build_session(SETTINGS.proxies or None)
        pid = parse_pin_id(pin, session)
        if not pid:
            return None, None
        return pid, extract_pin(get_pin_details(session, pid) or {})
    pid, data = await run_in_threadpool(go)
    if pid is None:
        raise HTTPException(400, "not a pin id/url")
    if not data:
        raise HTTPException(404, "pin not found or blocked")
    return data


def _img_dir() -> Path:
    return (Path(SETTINGS.output_dir) / "images").resolve()


@secured.get("/images/{name}")
def image(name: str):
    d = _img_dir()
    path = (d / name).resolve()
    if not path.is_relative_to(d) or not path.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(path)


@secured.get("/gallery")
def gallery(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
    """Pins saved by earlier jobs (metadata joined with downloaded images)."""
    out = Path(SETTINGS.output_dir)
    meta: dict[str, dict] = {}
    for jf in out.glob("*.json"):
        try:
            items = json.loads(jf.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if isinstance(items, list):
            for p in items:
                if isinstance(p, dict) and p.get("pin_id"):
                    meta[str(p["pin_id"])] = _compact(p)
    pins = list(meta.values())
    return {"total": len(pins), "offset": offset, "pins": pins[offset:offset + limit]}


def build_app() -> FastAPI:
    if SETTINGS.enable_web_ui:
        # Reuse the upstream app (UI + its /api/*). NOTE: upstream routes are unauthenticated.
        from pinterest_scraper.web.server import app as base
        base.title = "Pinterest Scraper"
        app = base
        log.warning("Web UI enabled: upstream /api/* routes are NOT protected by PS_API_KEY")
    else:
        app = FastAPI(title="Pinterest Scraper API", version="0.1.0")
    app.include_router(router)
    app.include_router(secured)
    if not SETTINGS.api_key:
        log.warning("PS_API_KEY is empty: the API is unauthenticated")
    return app


app = build_app()


def main() -> None:
    import uvicorn
    logging.basicConfig(level=SETTINGS.log_level.upper())
    uvicorn.run(app, host=SETTINGS.host, port=SETTINGS.port,
                log_level=SETTINGS.log_level.lower())


if __name__ == "__main__":
    main()
