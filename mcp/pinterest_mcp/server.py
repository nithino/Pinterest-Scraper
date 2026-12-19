"""MCP server: lets an agent drive the Pinterest Scraper REST API.

Env:
  PINTEREST_API_URL   base URL of the REST service   (default http://pinterest-api:8000)
  PINTEREST_API_KEY   key for the REST service       (sent as X-API-Key)
  MCP_TRANSPORT       streamable-http (default) | sse | stdio
  MCP_HOST / MCP_PORT bind address for http transports (0.0.0.0 / 8001)
  MCP_AUTH_TOKEN      if set, http clients must send  Authorization: Bearer <token>
  MCP_MAX_IMAGE_MB    cap for fetch_image (default 8)
"""
from __future__ import annotations

import hmac
import os
from typing import Any, Literal, Optional

import httpx
from mcp.server.fastmcp import FastMCP, Image

API_URL = os.environ.get("PINTEREST_API_URL", "http://pinterest-api:8000").rstrip("/")
API_KEY = os.environ.get("PINTEREST_API_KEY", "")
MAX_IMAGE = int(float(os.environ.get("MCP_MAX_IMAGE_MB", "8")) * 1024 * 1024)

mcp = FastMCP(
    "pinterest-scraper",
    host=os.environ.get("MCP_HOST", "0.0.0.0"),
    port=int(os.environ.get("MCP_PORT", "8001")),
    instructions=(
        "Scrape Pinterest pins (search, boards, specific pins) via a self-hosted service. "
        "Call get_scraper_config first to see server defaults and caps. Short scrapes return "
        "results directly; if a result says status 'running', call get_job with wait_seconds. "
        "Keep limits small and delays >= 1s: be polite to Pinterest. Pinterest search currently "
        "returns opaque pin ids, so 'details' and 'related' can come back empty (see warnings)."
    ),
)

# Fields worth an agent's context window; everything else is available via fields="full".
_SLIM = ("pin_id", "pin_url", "title", "description", "alt_text", "image_url", "width", "height",
         "saves", "likes", "comments", "creator_username", "board_name", "board_url",
         "external_link", "domain", "dominant_color", "is_video", "video_url", "local_file", "local_url")


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=API_URL, headers={"X-API-Key": API_KEY} if API_KEY else {},
                             timeout=httpx.Timeout(90.0, connect=10.0))


async def _api(method: str, path: str, **kw) -> Any:
    async with _client() as c:
        r = await c.request(method, path, **kw)
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise RuntimeError(f"Pinterest API {r.status_code}: {detail}")
    return r.json()


def _slim(pin: dict) -> dict:
    return {k: pin[k] for k in _SLIM if k in pin and pin[k] not in ("", None)}


async def _scrape(mode: str, target: str | list[str], wait_seconds: float, fields: str,
                  max_pins_returned: int, **opts) -> dict:
    body = {"mode": mode, "target": target, **{k: v for k, v in opts.items() if v is not None}}
    job = await _api("POST", "/v1/jobs", params={"wait": wait_seconds}, json=body)
    if job["status"] in ("queued", "running"):
        return {**job, "note": "Still running. Call get_job(job_id, wait_seconds=30), then it returns the pins."}
    return await _with_pins(job, fields, max_pins_returned)


async def _with_pins(job: dict, fields: str, max_pins_returned: int) -> dict:
    res = await _api("GET", f"/v1/jobs/{job['job_id']}/result",
                     params={"compact": fields != "full", "limit": max(1, max_pins_returned)})
    pins = res["pins"] if fields == "full" else [_slim(p) for p in res["pins"]]
    out = {k: res[k] for k in ("job_id", "status", "error", "warnings", "stats", "options",
                               "duplicates_skipped", "files") if k in res}
    out.update(total_pins=res["total"], returned=len(pins), pins=pins)
    return out


Fields = Literal["slim", "full"]


@mcp.tool()
async def get_scraper_config() -> dict:
    """Server defaults (limit, delay, workers, download/details/dedup...), hard caps, proxy and engine settings."""
    return await _api("GET", "/v1/config")


@mcp.tool()
async def search_pins(query: str, limit: Optional[int] = 10, download: Optional[bool] = None,
                      details: Optional[bool] = None, dedup: Optional[bool] = None,
                      min_width: Optional[int] = None, min_height: Optional[int] = None,
                      delay: Optional[float] = None, workers: Optional[int] = None,
                      wait_seconds: float = 45, fields: Fields = "slim") -> dict:
    """Search Pinterest by keyword and return pins (image_url, title, saves, creator, board, link...).

    download: also save original-quality images on the server (adds local_url; use fetch_image to view).
    dedup: skip pins already collected by earlier jobs. details: slower per-pin refresh (often a no-op, see warnings).
    Leave options None to use server defaults. fields='full' includes every image-size variant.
    """
    return await _scrape("search", query, wait_seconds, fields, limit or 10, limit=limit, download=download,
                         details=details, dedup=dedup, min_width=min_width, min_height=min_height,
                         delay=delay, workers=workers)


@mcp.tool()
async def scrape_board(board_url: str, limit: Optional[int] = 25, download: Optional[bool] = None,
                       dedup: Optional[bool] = None, min_width: Optional[int] = None,
                       min_height: Optional[int] = None, delay: Optional[float] = None,
                       wait_seconds: float = 45, fields: Fields = "slim") -> dict:
    """Scrape pins from a Pinterest board URL like https://www.pinterest.com/<user>/<board-slug>/ (must be a board, not a profile)."""
    return await _scrape("board", board_url, wait_seconds, fields, limit or 25, limit=limit,
                         download=download, dedup=dedup, min_width=min_width,
                         min_height=min_height, delay=delay)


@mcp.tool()
async def get_pins(pins: list[str], download: Optional[bool] = None, wait_seconds: float = 45,
                   fields: Fields = "slim") -> dict:
    """Fetch full metadata for specific pins given ids or pin URLs (https://www.pinterest.com/pin/<id>/ or pin.it links)."""
    return await _scrape("pin", pins, wait_seconds, fields, len(pins), limit=len(pins), download=download)


@mcp.tool()
async def related_pins(pin_id: str, limit: Optional[int] = 10, wait_seconds: float = 45,
                       fields: Fields = "slim") -> dict:
    """Visually similar pins for a pin ('more like this'). Pinterest currently rejects this endpoint (HTTP 412) so it may return 0 pins with a warning."""
    return await _scrape("related", pin_id, wait_seconds, fields, limit or 10, limit=limit)


@mcp.tool()
async def suggest_queries(prefix: str) -> dict:
    """Pinterest typeahead: search-query completions and matching creators for a prefix (min 2 chars)."""
    return await _api("GET", "/v1/suggest", params={"q": prefix})


@mcp.tool()
async def start_scrape_job(mode: Literal["search", "board", "pin", "related"], target: str,
                           options: Optional[dict] = None) -> dict:
    """Start a long scrape in the background and return immediately with a job_id (poll with get_job).

    options may include: limit, download, details, dedup, workers, delay, jitter, batch_size,
    min_width, min_height. Use this for large limits or when downloading many images.
    """
    return await _api("POST", "/v1/jobs", json={"mode": mode, "target": target, **(options or {})})


@mcp.tool()
async def get_job(job_id: str, wait_seconds: float = 0, include_pins: bool = True,
                  max_pins_returned: int = 50, fields: Fields = "slim") -> dict:
    """Status/progress of a job; long-polls up to wait_seconds. Once finished (or with partial progress) include_pins returns pins."""
    job = await _api("GET", f"/v1/jobs/{job_id}", params={"wait": wait_seconds})
    if include_pins and job["status"] != "queued":
        return await _with_pins(job, fields, max_pins_returned)
    return job


@mcp.tool()
async def cancel_job(job_id: str) -> dict:
    """Cancel a queued or running job."""
    return await _api("POST", f"/v1/jobs/{job_id}/cancel")


@mcp.tool()
async def list_jobs(limit: int = 20) -> dict:
    """Recent jobs (status, mode, target, counts)."""
    return await _api("GET", "/v1/jobs", params={"limit": limit})


@mcp.tool()
async def list_saved_pins(limit: int = 25, offset: int = 0) -> dict:
    """Pins already saved to the server's output directory by earlier jobs."""
    res = await _api("GET", "/v1/gallery", params={"limit": limit, "offset": offset})
    res["pins"] = [_slim(p) for p in res["pins"]]
    return res


@mcp.tool()
async def fetch_image(local_file: str) -> Image:
    """Return a downloaded image (local_file from a pin, e.g. '123.jpg') so you can look at it. Requires the pin to have been scraped with download=true."""
    async with _client() as c:
        r = await c.get(f"/v1/images/{local_file}")
    if r.status_code != 200:
        raise RuntimeError(f"image not found ({r.status_code}); scrape with download=true first")
    if len(r.content) > MAX_IMAGE:
        raise RuntimeError(f"image is {len(r.content) // 1024} KB, over MCP_MAX_IMAGE_MB")
    fmt = local_file.rsplit(".", 1)[-1].lower().replace("jpg", "jpeg")
    return Image(data=r.content, format=fmt)


class _BearerGuard:
    """ASGI middleware: require Authorization: Bearer <token> on http requests."""

    def __init__(self, app, token: str):
        self.app, self.token = app, token.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/health":
            auth = dict(scope["headers"]).get(b"authorization", b"")
            ok = auth[:7].lower() == b"bearer " and hmac.compare_digest(auth[7:].strip(), self.token)
            if not ok:
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
                return
        await self.app(scope, receive, send)


def main() -> None:
    transport = os.environ.get("MCP_TRANSPORT", "streamable-http")
    if transport == "stdio":
        mcp.run("stdio")
        return
    import uvicorn
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    app = mcp.streamable_http_app() if transport == "streamable-http" else mcp.sse_app()
    app.router.routes.append(Route("/health", lambda r: JSONResponse({"ok": True})))
    token = os.environ.get("MCP_AUTH_TOKEN", "")
    if token:
        app = _BearerGuard(app, token)
    else:
        print("WARNING: MCP_AUTH_TOKEN is empty; the MCP endpoint is unauthenticated", flush=True)
    uvicorn.run(app, host=mcp.settings.host, port=mcp.settings.port, log_level="info")


if __name__ == "__main__":
    main()
