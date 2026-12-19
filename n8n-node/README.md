# n8n-nodes-pinterest-scraper

n8n community node for the self-hosted **Pinterest Scraper** REST service in this repo (`../service`). The scraper itself is Python, so the node is a typed client: run the service (see `../DOCKER.md`), then point the node at it.

## Install
- **Community nodes (npm):** n8n → Settings → Community Nodes → Install → `n8n-nodes-pinterest-scraper` *(after you `npm publish` it; not published yet)*.
- **From source / tarball:**
  ```bash
  cd n8n-node && npm install && npm run build && npm pack      # -> n8n-nodes-pinterest-scraper-0.1.0.tgz
  # in your n8n user folder (~/.n8n/nodes, or /home/node/.n8n/nodes in Docker):
  npm install /path/to/n8n-nodes-pinterest-scraper-0.1.0.tgz
  ```
  then restart n8n.

## Credentials — *Pinterest Scraper API*
`API URL` (e.g. `http://pinterest-api:8000` inside the compose network) and `API Key` (= `PS_API_KEY`). The credential test calls `GET /v1/config`.

## Operations
Search Pins · Scrape Board · Get Pins · Related Pins · Suggest Queries · Get Job · Get Job Results · Cancel Job · List Saved Pins · Get Config

Scrape operations take an **Options** collection (download images, dedup, delay, jitter, workers, batch size, min width/height, fetch details, proxy, full pin data). Anything unset uses the server default; the server clamps to its caps. **Wait for Completion** (default on) polls until the job finishes or the timeout elapses (then cancels the job); turn it off to get a `job_id` back and use *Get Job* / *Get Job Results* later. **Output**: one item per pin, or one item holding the job + `pins[]`.

The node is `usableAsTool`, so an n8n AI Agent can call it directly (set `N8N_COMMUNITY_PACKAGES_ALLOW_TOOL_USAGE=true`).

## Test
`npm test` builds, then runs `test/smoke.js` (fake n8n context against a live service: `PS_URL=… PS_KEY=… npm test`).

## Notes
Verified against the real service with a fake execution context, **not yet inside a running n8n**. If a scrape returns no pins, look for `warnings` (Pinterest rate-limits datacentre IPs; `related` currently gets HTTP 412).
