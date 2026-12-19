"""Server configuration, read once from environment variables (PS_*).

Two kinds of knobs:
  * defaults  - used when a request leaves an option out
  * caps      - hard limits a request can never exceed (clamped, and the
                effective value is reported back on the job)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None or v == "" else v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    v = os.environ.get(name)
    return default if not v else int(v)


def _float(name: str, default: float) -> float:
    v = os.environ.get(name)
    return default if not v else float(v)


def _list(name: str) -> list[str]:
    return [p.strip() for p in os.environ.get(name, "").split(",") if p.strip()]


@dataclass(frozen=True)
class Settings:
    # --- server ---
    host: str = field(default_factory=lambda: os.environ.get("PS_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _int("PS_PORT", 8000))
    api_key: str = field(default_factory=lambda: os.environ.get("PS_API_KEY", ""))
    output_dir: str = field(default_factory=lambda: os.environ.get("PS_OUTPUT_DIR", "/data"))
    enable_web_ui: bool = field(default_factory=lambda: _bool("PS_ENABLE_WEB_UI", False))
    log_level: str = field(default_factory=lambda: os.environ.get("PS_LOG_LEVEL", "info"))

    # --- scrape defaults (per-request overridable) ---
    default_limit: int = field(default_factory=lambda: _int("PS_DEFAULT_LIMIT", 25))
    default_download: bool = field(default_factory=lambda: _bool("PS_DEFAULT_DOWNLOAD", False))
    default_details: bool = field(default_factory=lambda: _bool("PS_DEFAULT_DETAILS", False))
    default_dedup: bool = field(default_factory=lambda: _bool("PS_DEFAULT_DEDUP", False))
    default_workers: int = field(default_factory=lambda: _int("PS_DEFAULT_WORKERS", 4))
    default_delay: float = field(default_factory=lambda: _float("PS_DEFAULT_DELAY", 1.0))
    default_jitter: float = field(default_factory=lambda: _float("PS_DEFAULT_JITTER", 0.5))
    default_batch_size: int = field(default_factory=lambda: _int("PS_DEFAULT_BATCH_SIZE", 10))
    default_min_width: int = field(default_factory=lambda: _int("PS_DEFAULT_MIN_WIDTH", 0))
    default_min_height: int = field(default_factory=lambda: _int("PS_DEFAULT_MIN_HEIGHT", 0))

    # --- proxies ---
    proxies: list[str] = field(default_factory=lambda: _list("PS_PROXIES"))
    allow_request_proxy: bool = field(default_factory=lambda: _bool("PS_ALLOW_REQUEST_PROXY", False))

    # --- caps / politeness floor ---
    max_limit: int = field(default_factory=lambda: _int("PS_MAX_LIMIT", 500))
    max_workers: int = field(default_factory=lambda: _int("PS_MAX_WORKERS", 8))
    min_delay: float = field(default_factory=lambda: _float("PS_MIN_DELAY", 0.5))

    # --- job engine ---
    max_concurrent_jobs: int = field(default_factory=lambda: _int("PS_MAX_CONCURRENT_JOBS", 2))
    max_queued_jobs: int = field(default_factory=lambda: _int("PS_MAX_QUEUED_JOBS", 20))
    job_timeout_s: int = field(default_factory=lambda: _int("PS_JOB_TIMEOUT", 1800))
    job_ttl_s: int = field(default_factory=lambda: _int("PS_JOB_TTL", 24 * 3600))
    max_wait_s: float = field(default_factory=lambda: _float("PS_MAX_WAIT", 55.0))

    def public(self) -> dict:
        """Everything a client may see (no secrets; proxy URLs hidden)."""
        return {
            "defaults": {
                "limit": self.default_limit, "download": self.default_download,
                "details": self.default_details, "dedup": self.default_dedup,
                "workers": self.default_workers, "delay": self.default_delay,
                "jitter": self.default_jitter, "batch_size": self.default_batch_size,
                "min_width": self.default_min_width, "min_height": self.default_min_height,
            },
            "caps": {
                "max_limit": self.max_limit, "max_workers": self.max_workers,
                "min_delay": self.min_delay, "max_wait_seconds": self.max_wait_s,
                "job_timeout_seconds": self.job_timeout_s,
            },
            "proxy": {"server_pool_size": len(self.proxies),
                      "per_request_proxy_allowed": self.allow_request_proxy},
            "engine": {"max_concurrent_jobs": self.max_concurrent_jobs,
                       "max_queued_jobs": self.max_queued_jobs},
            "auth_required": bool(self.api_key),
            "web_ui_enabled": self.enable_web_ui,
        }


def load() -> Settings:
    return Settings()
