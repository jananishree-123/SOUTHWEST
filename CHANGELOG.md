# Southwest Fare Intelligence Suite — Changelog

---

## v3.0.0 — 2026 (Current)

### 🚀 Major New Features

#### Multi-Route Batch Scraping
- Submit up to 20 routes in a single batch job
- All routes run concurrently with configurable worker count
- Per-job live status tracking (queued → running → done/failed)
- Batch-level aggregate CSV + Excel output
- Resume support — skip already-scraped route/date combos
- Batch summary JSON auto-saved alongside aggregate CSV

#### Multi-Date Scraping
- Scrape a single route across multiple dates in parallel
- Presets: `next_7_days`, `next_14_days`, `next_30_days`
- Custom date lists (`["MM/DD/YYYY", ...]`)
- Custom date ranges (`date_range: [start, end]`)
- Fare calendar view in dashboard

#### Live SSE Progress Streaming
- Real-time Server-Sent Events for both dashboard and API
- `/batch/{batch_id}/stream` — stream individual job events
- Dashboard auto-updates job table, progress bar, activity log
- No polling needed — push-based updates

#### New API Endpoints (FastAPI)
- `POST /batch-scrape` — multi-route batch
- `POST /multi-date-scrape` — multi-date convenience endpoint
- `GET  /batch/{batch_id}` — poll batch state
- `GET  /batch/{batch_id}/stream` — SSE stream
- `GET  /batch/{batch_id}/download` — download aggregate CSV
- `GET  /batches` — list recent batches

#### God-Level Dark UI
- Full tabbed layout: Single Scrape / Multi-Route Batch / Multi-Date / History / Monitor
- Route Builder with drag-to-add, per-route date scope
- Quick-add popular Southwest routes
- Live job status table with status badges
- Activity log with timestamped events
- Fare calendar grid for multi-date results
- Price history chart (canvas-based, no dependencies)
- Active batch monitor panel
- Responsive design for all screen sizes

### 🔧 Improvements

#### `multi_scraper.py` — Core Engine
- `MultiScraper` class with `ThreadPoolExecutor`
- `BatchConfig` / `RouteSpec` / `ScrapeJob` / `BatchResult` dataclasses
- Per-thread proxy slot assignment (round-robin)
- Staggered thread launch (configurable delay)
- Per-job timeout enforcement
- Full Rich TUI when run from terminal
- `scrape_multi_route()` and `scrape_multi_date()` convenience functions

#### `batch_manager.py` — Shared State Store
- Thread-safe singleton
- Shared between Flask dashboard and FastAPI
- SSE pub/sub callback system
- Batch history persistence (JSONL)
- Auto-cleanup of old batches

#### `create_client.py` — Client Management
- New `upgrade` command (change tier)
- New `enable` command (re-activate disabled client)
- Tier-based worker limits enforced in API
- Quota pre-check before batch submission (prevents over-spend)

#### `main.py` — Unified Entry Point
- `--multi-date ORIG DEST SCOPE` CLI mode
- `--batch` mode reads `batch_routes.json` with date override prompt
- Concurrent API + dashboard server startup
- Startup banner with all URLs and CLI modes

### 🐛 Bug Fixes
- Fixed SSE stream not closing on batch completion
- Fixed aggregate CSV missing when all jobs fail gracefully
- Fixed worker count exceeding tier limit via API
- Fixed batch history JSONL append failing on first run

---

## v2.0.0 — B2B Release

- FastAPI B2B wrapper with API key auth
- Rate limiting (per-minute)
- Monthly quota management (per tier)
- Client portal HTML page
- S3 delivery integration
- Health monitoring endpoint
- Single-job async scraping

---

## v1.0.0 — Initial Release

- Core Southwest Airlines fare scraper
- Selenium + undetected-chromedriver
- CSV + Excel export
- Flask dashboard
- Basic scheduler
- Proxy rotation
