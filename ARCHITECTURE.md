# Architecture

## Data pipeline

```
Purrwikimania (/relics public page)
        │  scraper_relics.py (retry + exponential backoff, --level default 16)
        ▼
outputs/relics.json            flat relic records with stats per star
outputs/relics-source.json     raw scraped snapshot (curves, star, sets, ...)
outputs/set-bonuses.json       decoded set bonuses
        │
        ├── pull_advisor.py ──► advisor payload (Python model)
        │                           │
        ▼                           ▼
build_relics_app.py  +  app/ (template, CSS, storage.js, app.js, series-unlock-order.json)
        │               advisor.js (JS port, parity-tested against Python)
        ├──► outputs/relics-app.html   (local dev page, cached icons, same-origin API)
        └──► docs/index.html           (GitHub Pages, remote icons, optional Cloud Run API)
                    │
                    ▼
       Tests workflow succeeds on main → Deploy to GitHub Pages workflow
```

## Runtime (hosted)

```
Browser (GitHub Pages)
   │  HTTPS fetch, cookies / Bearer session token, X-Requested-With: RelicApp
   ▼
cloud_server.py on Cloud Run
   ├── Discord OAuth2 (login/callback, allowlisted `next` redirects)
   ├── Firestore
   │     users/{discord_id}              profile + created_at/updated_at
   │     sessions/{sha256(token)}        expires_at (Firestore TTL policy)
   │     collections/{discord_id}        owned stars, shards, unlocked count, updated_at
   │                                     (optimistic concurrency via If-Match/transaction)
   └── /api/import-screenshot
         │ auth required (unless --dev) + per-IP sliding-window rate limit
         │ Pillow header check (max 8192 px / 16.7M pixels, 8 MB body) before decoding
         ▼
       subprocess: import_relics_from_screenshot.py --element ... --output ...
         OpenCV card detection + icon matching (baked icon cache in the image)
```

Local development uses the same handler with `--dev`: `outputs/` is served statically and
the collection is stored in `outputs/collection.json`; no cloud credentials are needed.
`docker-compose.yml` wraps this mode, with the container running as non-root and exposing
`HEALTHCHECK` on `/api/health`.

## Security and reliability decisions

- **Standard-library HTTP server:** `http.server.ThreadingHTTPServer` keeps the Cloud Run
  image dependency-light (no web framework) and cold starts fast. Request parsing,
  validation and security helpers live in pure functions (`relic_common.py`) covered by
  pytest; the handler itself is integration-tested with an in-process server.
- **Sessions:** only SHA-256 token hashes are stored as Firestore document ids; cookies
  are `HttpOnly` (+ `Secure; SameSite=None` over HTTPS). Expired sessions are rejected on
  read and removed by a Firestore TTL policy on `sessions.expires_at`.
- **OAuth redirects:** `next` must be a same-origin relative path or an allowlisted
  canonical origin; control characters, backslashes, protocol-relative URLs and
  userinfo URLs are rejected.
- **CSRF/CORS:** writes require `X-Requested-With: RelicApp` and an allowlisted or
  same-origin `Origin`; POST bodies are limited to 8 MB.
- **Collection writes:** owned and shard keys must be known relic ids, entries are
  capped, and `updated_at` is a strictly increasing version checked with
  `If-Match`/a Firestore transaction; conflicts return `409` with the current state.
  Writes from older clients that omit `shards` preserve the stored shard inventory.
- **Error handling:** unexpected exceptions are logged server-side with tracebacks and
  return a generic `{"error": "Internal server error"}` body.
- **Screenshot endpoint:** requires a signed-in Discord session in Cloud Run (disabled
  only in explicit `--dev` mode), is limited per client IP, validates image dimensions
  before OpenCV decodes the bitmap, and runs the recognizer in a subprocess with a
  bounded timeout.
- **Importer caches:** the icon cache is reused across all slots within one recognition
  run (the HTTP server starts a fresh process per request to isolate OpenCV failures).
  Asset paths are resolved from `__file__` and can be overridden via
  `RELIC_DATA_PATH` / `RELIC_ICON_CACHE_DIR`.

## Tests and CI

- `tests/test_relic_common.py` — origin canonicalisation, `next` allowlist, cookies,
  timestamps and normalisation.
- `tests/test_cloud_server.py` — in-memory Firestore fakes, hashed sessions/TTL expiry,
  rate limiter, image validation, optimistic concurrency and HTTP endpoint integration.
- `tests/test_scraper_relics.py` — `calculated_stats`, star/level boundaries, set bonuses,
  retry/backoff and HTTP status handling.
- `tests/test_pull_advisor.py` — advisor model, set bonuses, and Python↔JS parity via Node.
- `tests/test_importer.py` — importer unit checks plus 13 screenshot regression fixtures
  compared against semantic baselines (161/161 relics matched) using 1,102 vendored icons.
- `tests/test_frontend.py` — safe `localStorage` wrappers in Node, snapshot date, JSON
  series unlock order, template assembly and built-script syntax check.
- `tests.yml` runs ruff, mypy and pytest without `continue-on-error` and smoke-builds the
  page. `deploy-pages.yml` triggers via `workflow_run` only after Tests succeeds on
  `main`; `deploy-cloud-run.yml` deploys through Workload Identity Federation.
