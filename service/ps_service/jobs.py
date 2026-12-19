"""Job engine: runs scrapes on a bounded thread pool, tracks progress, persists results."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import requests

from pinterest_scraper.config import BASE
from pinterest_scraper.dedupe import DedupeStore
from pinterest_scraper.downloader import download_all
from pinterest_scraper.http import build_session
from pinterest_scraper.scraper import (board_pins, enrich_with_details, extract_pin,
                                       get_pin_details, related_pins, search_pins)
from pinterest_scraper.storage import save_outputs

from .config import Settings
from .models import JobRequest

log = logging.getLogger("ps_service.jobs")

ACTIVE = ("queued", "running")


class Cancelled(Exception):
    pass


class QueueFull(Exception):
    pass


def _stem(mode: str, target: str) -> str:
    t = re.sub(r"https?://(www\.)?pinterest\.[a-z.]+/", "", target)
    t = re.sub(r"[^\w\-]+", "_", t.strip().lower()).strip("_")[:40]
    return f"{mode}-{t or 'pins'}"


def parse_pin_id(ref: str, session: requests.Session | None = None) -> str:
    """Accept a numeric id, a /pin/<id> URL, or a pin.it short link."""
    ref = ref.strip()
    if re.fullmatch(r"[\w\-]+", ref):  # ids are numeric OR opaque ("e1_Afq...") on current Pinterest
        return ref
    if "pin.it" in ref and session is not None:
        try:
            ref = session.get(ref if ref.startswith("http") else "https://" + ref,
                              timeout=15, allow_redirects=True).url
        except requests.RequestException:
            return ""
    m = re.search(r"/pin/([\w\-]+)", ref)
    return m.group(1) if m else ""


def effective_options(req: JobRequest, s: Settings) -> dict[str, Any]:
    """Merge request over defaults, then clamp to caps. Pure function (unit-testable)."""
    pick = lambda v, d: d if v is None else v  # noqa: E731
    proxies = list(s.proxies)
    if req.proxy and s.allow_request_proxy:
        proxies = [p.strip() for p in req.proxy.split(",") if p.strip()]
    return {
        "limit": min(pick(req.limit, s.default_limit), s.max_limit),
        "download": pick(req.download, s.default_download),
        "details": pick(req.details, s.default_details),
        "dedup": pick(req.dedup, s.default_dedup),
        "workers": min(pick(req.workers, s.default_workers), s.max_workers),
        "delay": max(pick(req.delay, s.default_delay), s.min_delay),
        "jitter": pick(req.jitter, s.default_jitter),
        "batch_size": pick(req.batch_size, s.default_batch_size),
        "min_width": pick(req.min_width, s.default_min_width),
        "min_height": pick(req.min_height, s.default_min_height),
        "proxies": len(proxies),
        "_proxy_list": proxies,
    }


class Job:
    def __init__(self, req: JobRequest, opts: dict, out_dir: Path):
        self.id = uuid.uuid4().hex[:12]
        self.req = req
        self.opts = opts
        self.out_dir = out_dir
        self.status = "queued"
        self.phase = ""
        self.progress = {"count": 0, "total": 0}
        self.pins: list[dict] = []
        self.stats: dict = {}
        self.duplicates_skipped = 0
        self.files: dict = {}
        self.error = ""
        self.warnings: list[str] = []
        self.created = time.time()
        self.started: float | None = None
        self.finished: float | None = None
        self.cancel_event = threading.Event()
        self.done = threading.Event()

    # ---- views ----
    def view(self) -> dict:
        pub_opts = {k: v for k, v in self.opts.items() if not k.startswith("_")}
        return {
            "job_id": self.id, "status": self.status, "phase": self.phase,
            "progress": self.progress, "mode": self.req.mode,
            "target": self.req.target, "options": pub_opts,
            "pins_collected": len(self.pins), "duplicates_skipped": self.duplicates_skipped,
            "stats": self.stats, "files": self.files, "error": self.error,
            "warnings": self.warnings,
            "created": self.created, "started": self.started, "finished": self.finished,
        }

    def snapshot(self) -> dict:
        return {**self.view(), "pins": self.pins}

    # ---- control ----
    def checkpoint(self, timeout_s: int) -> None:
        if self.cancel_event.is_set():
            raise Cancelled()
        if self.started and timeout_s and time.time() - self.started > timeout_s:
            raise TimeoutError(f"job exceeded PS_JOB_TIMEOUT={timeout_s}s")


class JobManager:
    def __init__(self, settings: Settings):
        self.s = settings
        self.out_dir = Path(settings.output_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / "jobs").mkdir(exist_ok=True)
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=max(1, settings.max_concurrent_jobs),
                                       thread_name_prefix="scrape")
        self._dedupe: DedupeStore | None = None
        self._dedupe_lock = threading.Lock()

    # ---- public API ----
    def submit(self, req: JobRequest) -> Job:
        self._prune()
        with self.lock:
            active = sum(1 for j in self.jobs.values() if j.status in ACTIVE)
            if active >= self.s.max_concurrent_jobs + self.s.max_queued_jobs:
                raise QueueFull(f"{active} jobs already queued/running")
            job = Job(req, effective_options(req, self.s), self.out_dir)
            self.jobs[job.id] = job
        self.pool.submit(self._run, job)
        return job

    def get(self, job_id: str) -> Job | dict | None:
        job = self.jobs.get(job_id)
        if job:
            return job
        f = self.out_dir / "jobs" / f"{job_id}.json"  # survives restarts
        if f.is_file() and re.fullmatch(r"[0-9a-f]{12}", job_id):
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                return None
        return None

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job or job.status not in ACTIVE:
            return False
        job.cancel_event.set()
        return True

    def list(self, limit: int = 50) -> list[dict]:
        jobs = sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)
        return [j.view() for j in jobs[:limit]]

    # ---- internals ----
    def _prune(self) -> None:
        cutoff = time.time() - self.s.job_ttl_s
        with self.lock:
            for jid in [j.id for j in self.jobs.values()
                        if j.finished and j.finished < cutoff]:
                self.jobs.pop(jid, None)

    def _store(self) -> DedupeStore:
        with self._dedupe_lock:
            if self._dedupe is None:
                self._dedupe = DedupeStore(self.out_dir / ".seen_pins.json",
                                           scan_dir=self.out_dir)
            return self._dedupe

    def _run(self, job: Job) -> None:
        job.started = time.time()
        job.status = "running"
        try:
            self._execute(job)
            job.status = "finished"
        except Cancelled:
            job.status = "cancelled"
        except Exception as e:  # noqa: BLE001
            log.exception("job %s failed", job.id)
            job.status = "error"
            job.error = f"{type(e).__name__}: {e}"
        job.phase = "done"
        job.finished = time.time()
        try:
            (self.out_dir / "jobs" / f"{job.id}.json").write_text(
                json.dumps(job.snapshot(), default=str, ensure_ascii=False), encoding="utf-8")
        except OSError:
            log.warning("could not persist job %s", job.id)
        job.done.set()

    def _execute(self, job: Job) -> None:
        o, req, s = job.opts, job.req, self.s
        cp = lambda: job.checkpoint(s.job_timeout_s)  # noqa: E731
        targets = [req.target] if isinstance(req.target, str) else list(req.target)
        targets = [t.strip() for t in targets if t and t.strip()]
        if not targets:
            raise ValueError("target is empty")

        session = build_session(proxy_pool=o["_proxy_list"] or None)
        job.phase = "collect"
        job.progress = {"count": 0, "total": o["limit"] * len(targets)}
        pins: list[dict] = []
        seen: set[str] = set()

        def add(batch: list[dict]) -> None:
            for p in batch:
                if p["pin_id"] not in seen:
                    seen.add(p["pin_id"])
                    pins.append(p)
            job.pins = list(pins)
            job.progress["count"] = len(pins)

        def save_cb(partial: list[dict]) -> None:
            cp()
            job.progress["count"] = len(set(seen) | {p["pin_id"] for p in partial})

        for t in targets:
            cp()
            if req.mode == "search":
                add(search_pins(session, t, o["limit"], delay=o["delay"], save_cb=save_cb,
                                batch_size=o["batch_size"], jitter=o["jitter"]))
            elif req.mode == "board":
                add(board_pins(session, t, o["limit"], delay=o["delay"], save_cb=save_cb,
                               batch_size=o["batch_size"], jitter=o["jitter"]))
            elif req.mode == "related":
                pid = parse_pin_id(t, session)
                if not pid:
                    raise ValueError(f"not a pin id/url: {t}")
                add(related_pins(session, pid, limit=o["limit"]))
            else:  # pin
                pid = parse_pin_id(t, session)
                if not pid:
                    raise ValueError(f"not a pin id/url: {t}")
                pin = extract_pin(get_pin_details(session, pid) or {})
                add([pin or {"pin_id": pid, "pin_url": f"{BASE}/pin/{pid}/", "title": "",
                             "image_url": "", "width": 0, "height": 0, "is_video": False,
                             "local_file": "", "error": "pin not found or blocked"}])

        if not pins:
            job.warnings.append(
                "No pins returned. Pinterest may be rate-limiting/blocking this IP (HTTP 403/412/429) "
                "or the endpoint changed; try a proxy, higher delay, or check the service logs."
                + (" The 'related' endpoint is known to return HTTP 412 currently." if req.mode == "related" else ""))
        if o["dedup"]:
            store = self._store()
            with self._dedupe_lock:
                before = len(pins)
                pins = store.filter(pins)
                job.duplicates_skipped = before - len(pins)
                if before and not pins:
                    job.warnings.append("All pins were already seen (dedup=true); set dedup=false to re-collect.")
        job.pins = pins
        job.progress = {"count": len(pins), "total": len(pins)}
        cp()

        if pins and o["details"] and req.mode != "pin":
            if any(not str(p["pin_id"]).isdigit() for p in pins):
                job.warnings.append("details=true: Pinterest now returns opaque pin ids on search which "
                                    "PinResource rejects (404); those pins keep their search-time stats.")
            job.phase = "details"
            job.progress = {"count": 0, "total": len(pins)}

            def det_cb(n: int) -> None:
                cp()
                job.progress["count"] = max(job.progress["count"], n)

            enrich_with_details(session, pins, delay=o["delay"], workers=o["workers"],
                                jitter=o["jitter"], progress_cb=det_cb)
            job.pins = pins
            cp()

        if pins and o["download"]:
            job.phase = "download"
            job.progress = {"count": 0, "total": len(pins)}

            def dl_cb(n: int) -> None:
                cp()
                job.progress["count"] = n

            usable = [p for p in pins if p.get("image_url") or p.get("is_video")]
            for p in pins:
                p.setdefault("is_video", False)
                p.setdefault("width", 0)
                p.setdefault("height", 0)
            job.stats = download_all(session, usable, self.out_dir / "images", o["workers"],
                                     o["min_width"], o["min_height"], progress_cb=dl_cb)
            cp()

        for p in pins:
            if p.get("local_file"):
                p["local_url"] = f"/v1/images/{p['local_file']}"

        if pins:
            job.phase = "save"
            saved = save_outputs(pins, self.out_dir, _stem(req.mode, targets[0]) +
                                 ("-batch" if len(targets) > 1 else ""))
            job.files = {"json": Path(saved["json"]).name, "csv": Path(saved["csv"]).name}
            if o["dedup"]:
                with self._dedupe_lock:
                    store.add(pins)
                    store.save()
        job.pins = pins
