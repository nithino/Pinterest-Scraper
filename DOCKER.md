# Docker, REST API, n8n and MCP

This fork adds a container layer on top of [EhsanShahbazii/Pinterest-Scraper](https://github.com/EhsanShahbazii/Pinterest-Scraper) (MIT):

| Piece | What | Where |
|---|---|---|
| **REST API** | job-based `/v1` API with auth, defaults, caps, persistence | `service/` → container `pinterest-api` :8000 |
| **MCP server** | 12 tools for agents (streamable-http, SSE or stdio) | `mcp/` → container `pinterest-mcp` :8001 |
| **n8n entry point** | importable workflow: webhook → job → poll → JSON response | `n8n/pinterest-scrape.workflow.json` |

## Run

**Option A — build on the target machine** (needs only Docker + git):
```bash
git clone -b feat/docker-api-mcp-n8n https://github.com/nithino/Pinterest-Scraper && cd Pinterest-Scraper
cp .env.example .env && docker compose up -d --build
```

**Option B — pull prebuilt multi-arch images** from GHCR (built by `.github/workflows/docker.yml`). GHCR packages are private by default: either make them public (GitHub → Packages → Package settings), or `echo $PAT | docker login ghcr.io -u <user> --password-stdin` with a token that has `read:packages`.
```bash
docker compose pull && docker compose up -d --no-build
```

Details below.

```bash
cp .env.example .env        # set PS_API_KEY and MCP_AUTH_TOKEN
docker compose up -d --build
curl localhost:8000/v1/health
curl -H "X-API-Key: $PS_API_KEY" localhost:8000/v1/config     # effective defaults + caps
docker compose --profile n8n up -d                            # optional: n8n on :5678
```

Ports bind to `127.0.0.1` unless you set `PS_BIND=0.0.0.0`. Output (images, JSON/CSV, dedup store, job records) lives in the `pinterest-data` volume (`/data`).

## What the scraper does (inspection summary)

It calls Pinterest's own internal `/resource/*/get/` JSON endpoints (no HTML parsing, no login): `BaseSearchResource` (search), `BoardResource`+`BoardFeedResource` (boards), `PinResource` (one pin / details), `RelatedModulesResource`, `AdvancedTypeaheadResource`. Per request it randomises UA / Accept-Language / Referer, adds delay+jitter, rotates proxies, backs off on 429/403/5xx. Output per pin: original-resolution image URL, all size variants, saves/likes/comments, creator, board, link, colour, video URL. Persistent dedup, batched merge-safe JSON+CSV saves, threaded resumable downloads.

### Changes to upstream code (`src/`)
- `web/server.py`: added missing `import re` (NameError on the cached-results path); output dir from `PS_OUTPUT_DIR`; host/port from `PS_HOST`/`PS_PORT` (it was hard-wired to `127.0.0.1`, unreachable from a container).
- `ui.py`: `PS_QUIET=1` swaps rich live progress for a no-op — rich allows only one live display at a time, so concurrent jobs would crash.
- `http.py`: `PS_HTTP_TIMEOUT` / `PS_HTTP_MAX_RETRIES`.

## Configuration

Every option is a server default (env, see `.env.example`) **and** a per-request override; requests are clamped to caps (`PS_MAX_LIMIT`, `PS_MAX_WORKERS`, floor `PS_MIN_DELAY`) and the *effective* values come back in `options` on the job.

| Option | Env default | Notes |
|---|---|---|
| `limit` | `PS_DEFAULT_LIMIT=25` | per target, ≤ `PS_MAX_LIMIT` |
| `download` | `PS_DEFAULT_DOWNLOAD=false` | originals to `/data/images`, adds `local_url` |
| `details` | `PS_DEFAULT_DETAILS=false` | see caveats |
| `dedup` | `PS_DEFAULT_DEDUP=false` | persisted across jobs/restarts |
| `workers` `delay` `jitter` `batch_size` `min_width` `min_height` | `PS_DEFAULT_*` | as upstream |
| proxies | `PS_PROXIES` | per-request `proxy` only if `PS_ALLOW_REQUEST_PROXY=true` |

## REST API (`X-API-Key: …` or `Authorization: Bearer …`)

| Call | |
|---|---|
| `GET /v1/health` | no auth |
| `GET /v1/config` | defaults, caps, proxy count |
| `POST /v1/jobs?wait=N` | body `{mode: search\|board\|pin\|related, target: str\|[str], …options}`; `wait` blocks ≤ `PS_MAX_WAIT`s; 202 + job view |
| `GET /v1/jobs`, `GET /v1/jobs/{id}?wait=N` | status/progress (long-poll) |
| `GET /v1/jobs/{id}/result?compact=true&offset=&limit=` | pins (partial while running) |
| `POST /v1/jobs/{id}/cancel` | |
| `GET /v1/suggest?q=` · `GET /v1/pins/{id-or-url}` | sync helpers |
| `GET /v1/images/{name}` · `GET /v1/gallery` | downloaded images / saved pins |

```bash
curl -X POST -H "X-API-Key: $PS_API_KEY" -H 'content-type: application/json' \
  'localhost:8000/v1/jobs?wait=45' -d '{"mode":"search","target":"ceramic mug","limit":10,"download":true}'
```
Swagger docs at `/docs`. Set `PS_ENABLE_WEB_UI=true` to also serve upstream's browser UI at `/` (its `/api/*` routes are **not** behind the API key — keep it on localhost).

## n8n
Import `n8n/pinterest-scrape.workflow.json`, create an *HTTP Header Auth* credential (`X-API-Key` = your key), select it on the four HTTP nodes, activate. Then:
```bash
curl -X POST localhost:5678/webhook/pinterest-scrape -H 'content-type: application/json' \
  -d '{"mode":"search","target":"minimalist desk setup","limit":20,"dedup":true}'
```
`api_url` is in the **Config** node (`http://pinterest-api:8000` works when n8n is in the same compose network).

## n8n community node
A typed n8n node (`n8n-node/`, package `n8n-nodes-pinterest-scraper`) is also included — see [n8n-node/README.md](n8n-node/README.md).

## MCP
Tools: `get_scraper_config`, `search_pins`, `scrape_board`, `get_pins`, `related_pins`, `suggest_queries`, `start_scrape_job`, `get_job`, `cancel_job`, `list_jobs`, `list_saved_pins`, `fetch_image` (returns the image so a vision model can see it). Results are slimmed by default; `fields="full"` returns everything.

Remote (compose): endpoint `http://localhost:8001/mcp`, header `Authorization: Bearer $MCP_AUTH_TOKEN`.
```bash
claude mcp add --transport http pinterest http://localhost:8001/mcp --header "Authorization: Bearer $MCP_AUTH_TOKEN"
```
Local stdio (no container for MCP): `MCP_TRANSPORT=stdio PINTEREST_API_URL=http://localhost:8000 PINTEREST_API_KEY=… pinterest-mcp`

## Known caveats (verified live, 2026-12-19)
- Search, board and numeric-id pin lookups work. Search now returns **opaque pin ids** (`e1_Afq…`) that `PinResource` rejects with 404, so `details=true` can't refresh stats for them (the job adds a warning). Their `pin_url` may not open in a browser.
- `related` currently gets **HTTP 412** from Pinterest → 0 pins + warning.
- Logged-out scraping from datacentre IPs gets rate-limited; use `PS_PROXIES` and keep `delay ≥ 1`. Respect Pinterest's ToS and image owners' rights.

## Tests
`pip install . ./service pytest httpx && pytest service/tests` (8 tests: auth, clamping, dedup, cancel, errors, persistence, traversal).
