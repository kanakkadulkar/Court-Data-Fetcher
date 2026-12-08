# 🏛️ Court Data Fetcher & Mini-Dashboard

A small web application for looking up case metadata and recent orders from the
**Delhi High Court**. It provides a search form, a results view (parties, key dates,
judge, orders and case history), a query history, and a statistics dashboard. Every
query is logged to SQLite.

> **Data source.** By default the app runs in **mock mode** and serves generated,
> clearly labelled *demo data* — it never contacts the court website. A **live
> scraping** mode exists but is **experimental**: the court portal sits behind a
> CAPTCHA and its markup changes, so live mode fails safely (returns an error) rather
> than inventing data. Review the court website's terms of use before enabling it.

---

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Prerequisites](#prerequisites)
- [Local setup](#local-setup)
- [Configuration](#configuration)
- [API](#api)
- [Testing, linting & type-checking](#testing-linting--type-checking)
- [Deployment](#deployment)
- [Live scraping mode](#live-scraping-mode)
- [Project structure](#project-structure)
- [License](#license)

## Features

- Search by **case type**, **case number** and **filing year**, with server-side validation.
- Results view: parties, filing / next-hearing dates, judge, court number, orders with
  document links, and a case timeline.
- **Query history** (paginated) and **statistics** — total queries, success rate, unique
  cases, today's queries, 7-day activity.
- Deterministic mock data: the same case always returns the same parties and filing date.
- Hardened HTTP layer: strict Content-Security-Policy, output escaping, request-size
  limit, JSON errors for every failure, opt-in CORS allowlist.

## Architecture

```
 Browser (frontend/index.html + static/app.js, styles.css)
     │  fetch /api/*
     ▼
 Flask app  (backend/app.py — create_app factory)
     ├── validation.py   case types, request validation, pagination parsing
     ├── scraper.py      CaseSource implementations
     │     ├── MockCaseSource   (default, offline, deterministic)
     │     └── LiveCaseSource   (Selenium + Tesseract, experimental)
     ├── database.py     QueryLogRepository (SQLite)
     └── config.py       env-driven Config dataclass (+ optional .env)
```

- **Frontend** is plain HTML/CSS/JS with no build step, served by Flask. All
  server-provided values are HTML-escaped before rendering.
- **Backend** is a Flask app created via `create_app(config, case_source)`, which makes it
  easy to inject a temporary database and fake sources in tests.
- **Persistence**: one `query_logs` table. Connections are short-lived per call, so it is
  safe under gunicorn's threaded workers. Timestamps are stored in UTC.
- **Status codes**: `400` invalid input, `404` unknown route/document, `405` wrong method,
  `413` oversized body, `502` the upstream source (court site/scraper) failed, `500`
  unexpected server error. Bodies are always `{"success": false, "error": "..."}`.

## Prerequisites

- **Python 3.10+** (CI tests 3.10, 3.12 and 3.13)
- `pip`
- Optional: **Docker** for container deployment
- Optional, live mode only: **Google Chrome** and the **`tesseract`** OCR binary

## Local setup

```bash
git clone https://github.com/kanakkadulkar/Court-Data-Fetcher.git
cd Court-Data-Fetcher
```

Create a virtual environment and install dependencies (dev requirements include the
runtime ones plus pytest, ruff and mypy):

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate      # Windows: .venv\Scripts\activate
```

```bash
pip install -r backend/requirements-dev.txt
```

Optionally create a `.env` (all variables have safe defaults):

```bash
cp .env.example .env
```

Run the development server:

```bash
python backend/app.py
```

Open <http://127.0.0.1:5000>. The SQLite database is created automatically at
`backend/database/court_data.db` (override with `DATABASE_PATH`). The app can be started
from any working directory.

## Configuration

All configuration is via environment variables, optionally loaded from a `.env` file in
the project root. See [`.env.example`](.env.example) for the annotated list.

| Variable | Default | Description |
| --- | --- | --- |
| `SCRAPER_MODE` | `mock` | `mock` (demo data) or `live` (experimental scraper). Any other value fails at startup. |
| `MOCK_DELAY_SECONDS` | `1.0` | Artificial delay for mock responses so the loading state is visible. `0` disables. |
| `SCRAPER_TIMEOUT_SECONDS` | `15` | Page-load / wait timeout for live scraping. |
| `DATABASE_PATH` | `backend/database/court_data.db` | SQLite file path; parent dirs are created. |
| `HOST` | `127.0.0.1` | Bind address for the dev server (`python backend/app.py`). |
| `PORT` | `5000` | Port for the dev server. |
| `FLASK_DEBUG` | `false` | Flask debugger/reloader. **Never enable in production.** |
| `CORS_ORIGINS` | *(empty)* | Comma-separated origins allowed to call `/api/*` cross-origin. Empty = CORS off (same-origin only). |
| `LOG_LEVEL` | `INFO` | Python logging level. |

No secrets or API keys are required.

## API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/` | Dashboard UI |
| `GET` | `/health` | Health check (DB connectivity, active source, version). `503` if the DB is unavailable. |
| `GET` | `/api/case-types` | Supported case types `[{value, label}]` |
| `POST` | `/api/fetch-case` | Body: `{"case_type": "W.P.(C)", "case_number": "1234", "filing_year": "2023"}` |
| `GET` | `/api/query-history?page=1&per_page=20` | Paginated history, newest first (`per_page` capped at 100) |
| `GET` | `/api/stats` | Totals, success rate, unique cases, today's count, 7-day activity |
| `GET` | `/download/<name>.pdf` | Placeholder document (plain text) for mock-mode order links |

Validation rules for `/api/fetch-case`: `case_type` must be one of the supported types;
`case_number` is 1–10 ASCII digits and not zero; `filing_year` is between 2000 and the
current year. Numbers may be sent as JSON numbers or strings. Invalid requests are not
logged.

Example:

```bash
curl -s -X POST http://127.0.0.1:5000/api/fetch-case -H 'Content-Type: application/json' -d '{"case_type":"FAO","case_number":"42","filing_year":"2024"}'
```

## Testing, linting & type-checking

From the project root, with the dev requirements installed:

```bash
pytest
```

```bash
ruff check . && ruff format --check .
```

```bash
mypy
```

The suite (`backend/tests/`) covers input validation, every API endpoint and error path,
pagination limits, statistics, CORS behaviour, mock-data invariants (determinism, no
future dates, links matching the download route), HTML parsing for live mode, config
validation, and compatibility with databases created by v1.0. Tests use a temporary
SQLite database and never touch the network.

**CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs lint, format check,
mypy, pytest and a gunicorn smoke test on Python 3.10/3.12/3.13, then builds the Docker
image and checks `/health` in a running container.

## Deployment

### Docker

```bash
docker build -t court-data-fetcher .
```

```bash
docker run -d -p 8000:8000 -v court-data:/data --name court-data-fetcher court-data-fetcher
```

Or with Compose (reads `.env` if present, persists the DB in a named volume):

```bash
docker compose up -d --build
```

The image runs gunicorn as a non-root user on port **8000**, stores the database at
`/data/court_data.db`, and defines a `HEALTHCHECK` against `/health`. It contains only the
mock-mode runtime dependencies.

### Without Docker

```bash
pip install -r backend/requirements.txt
```

```bash
gunicorn --chdir backend --bind 0.0.0.0:8000 --workers 2 --threads 4 wsgi:app
```

Put a reverse proxy (nginx, Caddy, a platform load balancer) in front for TLS. SQLite is
fine for a single instance; for multiple replicas, use a shared volume on one host or
migrate `database.py` to a server database.

## Live scraping mode

```bash
pip install -r backend/requirements-scraper.txt
```

```bash
SCRAPER_MODE=live python backend/app.py
```

Requirements: Google Chrome (Selenium Manager fetches the matching driver) and
`tesseract` (`brew install tesseract` / `apt-get install tesseract-ocr`).

How it works: headless Chrome opens the case-status page, fills the form, screenshots the
CAPTCHA element, OCRs it with Tesseract, submits, and parses label/value table rows and
PDF links from the result. **Caveats:**

- This mode has **not** been verified against the current court portal. The form field
  names and URL in `scraper.py` come from an older version of the site and will likely
  need updating; simple OCR also often fails on the CAPTCHA.
- Any failure returns `success: false` with a `502` — it never falls back to fake data.
- Respect the website's terms of service and rate limits.

## Project structure

```
.
├── backend/
│   ├── app.py                   # Flask app factory, routes, error handling
│   ├── wsgi.py                  # WSGI entry point for gunicorn
│   ├── config.py                # Environment-driven configuration
│   ├── database.py              # SQLite query-log repository
│   ├── scraper.py               # Mock and live case data sources
│   ├── validation.py            # Case types and input validation
│   ├── requirements.txt         # Runtime deps
│   ├── requirements-scraper.txt # + live scraping deps
│   ├── requirements-dev.txt     # + test/lint/typecheck deps
│   ├── database/                # Default SQLite location (gitignored)
│   └── tests/                   # pytest suite
├── frontend/
│   ├── index.html
│   └── static/{app.js,styles.css}
├── .github/workflows/ci.yml
├── Dockerfile · docker-compose.yml · .dockerignore
├── .env.example
└── pyproject.toml               # pytest, ruff, mypy config
```

## License

Released under the MIT License — see [`LICENSE`](LICENSE).
