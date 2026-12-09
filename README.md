# 🏛️ Court Data Fetcher & Mini-Dashboard

A web app for looking up case status from the **Delhi High Court**. Pick a case type,
enter the case number and filing year, type the court's CAPTCHA, and the app fetches the
case **live from the court's public case-status page**: status, parties, next and last
hearing dates, court number, and links to orders. Results are saved locally so you can
reopen them from history, and a dashboard summarises your searches.

> **Real data only.** There is no mock or demo mode. Every result comes from
> `delhihighcourt.nic.in`; if the court returns nothing or can't be reached, the app says
> so instead of showing placeholder data.

---

## Contents

- [How it works](#how-it-works)
- [Architecture](#architecture)
- [Prerequisites](#prerequisites)
- [Local setup](#local-setup)
- [Configuration](#configuration)
- [API](#api)
- [Database](#database)
- [Testing, linting & type-checking](#testing-linting--type-checking)
- [Deployment](#deployment)
- [Limitations](#limitations)
- [Project structure](#project-structure)
- [License](#license)

## How it works

The court's search page (`/app/get-case-type-status`) is protected by a CAPTCHA and a
server-side session. The app acts as a thin client for it:

1. **Case types.** The backend loads the court's search page and reads the list of case
   types (about 160) from its form. The list is cached for 6 hours.
2. **CAPTCHA.** When the page loads (and after every search), the backend opens a fresh
   session with the court and returns the court's CAPTCHA to the browser, together with a
   signed token that carries the court's session cookies and CSRF token. The token is valid
   for 5 minutes and can be used once. Because the browser holds it, any server instance can
   finish the search (several gunicorn workers, or serverless functions on Vercel).
3. **Search.** You type the CAPTCHA. The backend submits it to the court's
   `validateCaptcha` endpoint, then requests the search results (a DataTables JSON
   response) in the same session, and parses each row into status, parties, dates, court
   number and links.
4. **Save.** Successful results are stored in the `cases` table; every attempt is logged in
   `query_logs`. History entries with a saved result reopen instantly, with no CAPTCHA.

**The CAPTCHA is always solved by you.** The app shows the court's code and submits what
you type, exactly as if you searched on the court's own site. It never reads or solves the
CAPTCHA itself.

## Architecture

```
 Browser (frontend/index.html + static/app.js, styles.css, theme.js)
     │  fetch /api/*
     ▼
 Flask app  (backend/app.py — create_app factory)
     ├── portal.py       DelhiHighCourtPortal: HTTP client + HTML/JSON parsers
     │                        │  requests (cookies, CSRF token, CAPTCHA, DataTables)
     │                        ▼
     │                 delhihighcourt.nic.in/app/get-case-type-status
     ├── database.py     SQLite or PostgreSQL: query_logs, cases, used_sessions, app_meta
     ├── validation.py   request validation (case type checked against the court's list)
     └── config.py       env-driven Config dataclass (+ optional .env)
```

- **Frontend**: plain HTML/CSS/JS, no build step, served by Flask under a strict CSP. All
  server values are HTML-escaped. Loading, empty and error states are explicit, and API
  errors are also logged to the browser console.
- **Backend**: `create_app(config, portal)` lets tests inject a database path and point
  the real HTTP client at a fake court server.
- **Status codes**:
  - `400` invalid input
  - `404` no matching case, or nothing saved
  - `410` CAPTCHA session expired or already used
  - `413` request body too large
  - `422` CAPTCHA rejected by the court
  - `502` the court website failed or changed
  - `500` unexpected error

  Error bodies are `{"success": false, "error": "...", "code": "..."}`.

## Prerequisites

- **Python 3.10+** (CI tests 3.10, 3.12 and 3.13)
- Outbound HTTPS access to `delhihighcourt.nic.in`
- Optional: **Docker** for container deployment

No API keys, browsers or OCR tools are needed.

## Local setup

```bash
git clone https://github.com/kanakkadulkar/Court-Data-Fetcher.git
cd Court-Data-Fetcher
```

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate      # Windows: .venv\Scripts\activate
```

```bash
pip install -r backend/requirements-dev.txt
```

Optionally create a `.env` (all variables have defaults):

```bash
cp .env.example .env
```

Run the development server:

```bash
python backend/app.py
```

Open <http://127.0.0.1:5000>. The SQLite database is created (or upgraded) automatically
at `backend/database/court_data.db`.

## Configuration

All settings are environment variables, optionally loaded from `.env` in the project
root. See [`.env.example`](.env.example) for descriptions.

| Variable | Default | Description |
| --- | --- | --- |
| `COURT_BASE_URL` | `https://delhihighcourt.nic.in` | Court website. Override only for a mirror or test server. |
| `COURT_TIMEOUT_SECONDS` | `15` | Timeout for each request to the court. |
| `COURT_USER_AGENT` | `CourtDataFetcher/1.2 (self-hosted)` | User-Agent sent to the court. |
| `CASE_TYPES_CACHE_SECONDS` | `21600` | How long to cache the court's case-type list. |
| `CAPTCHA_SESSION_TTL_SECONDS` | `300` | How long a shown CAPTCHA stays usable (30–3600). |
| `DATABASE_URL` | *(empty)* | PostgreSQL URL (`postgres://…`). When set, it replaces SQLite. `POSTGRES_URL` is also accepted. **Needed on Vercel** to keep history. |
| `DATABASE_PATH` | `backend/database/court_data.db` (Vercel: `/tmp/court_data.db`) | SQLite file; parent dirs are created. Falls back to the temp directory if the location is read-only. |
| `SECRET_KEY` | *(generated)* | Signs CAPTCHA session tokens (min. 32 chars). If unset, a random key is created and stored in the database. Set it on Vercel when there is no `DATABASE_URL`. |
| `ALLOW_PUBLIC_ACCESS` | `false` | On Vercel, the app refuses to serve pages (503) unless `BASIC_AUTH_PASSWORD` is set or this is `true`. |
| `BASIC_AUTH_PASSWORD` | *(empty)* | If set, the whole site except `/health` requires HTTP Basic auth. **Set this on any public deployment** (min. 12 characters). |
| `BASIC_AUTH_USERNAME` | `admin` | Username for Basic auth. |
| `TRUSTED_PROXIES` | `0` | Reverse proxies in front of the app (`1` on Render/Railway/Fly/nginx). Enables correct scheme/IP and HSTS. |
| `HOST` / `PORT` | `127.0.0.1` / `5000` | Dev server bind address; `PORT` is also used by gunicorn (Docker default `8000`). |
| `WEB_CONCURRENCY` / `GUNICORN_THREADS` / `GUNICORN_TIMEOUT` | `2` / `4` / `60` | gunicorn workers, threads per worker, request timeout (seconds). |
| `FLASK_DEBUG` | `false` | Flask debugger. **Never enable in production.** |
| `CORS_ORIGINS` | *(empty)* | Comma-separated origins allowed to call `/api/*`. |
| `LOG_LEVEL` | `INFO` | Python logging level. |

**Removed in 1.2:** `SCRAPER_MODE`, `MOCK_DELAY_SECONDS`, `SCRAPER_TIMEOUT_SECONDS`. The app
logs a warning at startup if any of them is still set.

## API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | DB status and backend (`sqlite`/`postgresql`), whether storage is persistent, data source URL, version |
| `GET` | `/api/case-types` | Case types from the court `[{value, label}]` (`502` if the court is unreachable) |
| `POST` | `/api/search-session` | Opens a court session → `{session_id, captcha: {kind, value}, expires_in}` |
| `POST` | `/api/fetch-case` | `{case_type, case_number, filing_year, session_id, captcha}` → `{source, source_url, fetched_at, data: {matches: [...]}}` |
| `GET` | `/api/cases?case_type=&case_number=&filing_year=` | Saved result for a case (`404` if none) |
| `DELETE` | `/api/cases?case_type=&case_number=&filing_year=` | Delete a saved result |
| `GET` | `/api/query-history?page=1&per_page=20` | Search log, newest first, with `saved` and `error` per entry |
| `DELETE` | `/api/query-history/<id>` | Delete one log entry |
| `DELETE` | `/api/query-history` | Delete all log entries (saved results are kept) |
| `GET` | `/api/stats` | Totals, success rate, unique cases, saved results, today's count, 7-day activity |

Each item in `matches` has: `case_number`, `status`, `petitioner`, `respondent`,
`next_date`, `last_date`, `court_number`, `links: [{label, url}]` and `details` (any
extra lines the court listed). Empty strings mean the court didn't list that field.

**Validation:**
- `case_type` must be one of the court's case types.
- `case_number` is 1–10 digits and not zero.
- `filing_year` is between 1950 and the current year.
- A CAPTCHA session can be used once.
- Wrong CAPTCHAs and invalid input are not logged.

## Database

SQLite by default, or PostgreSQL when `DATABASE_URL` is set (same tables and queries).
Tables are created automatically on startup with `CREATE TABLE IF NOT EXISTS`, so new
databases are set up and databases from earlier versions are upgraded in place. No
separate migration step is needed.

| Table | Purpose |
| --- | --- |
| `query_logs` | Every search attempt (success or failure, with the error) |
| `cases` | Latest successful result per case type, number and year |
| `used_sessions` | Hashes of CAPTCHA tokens already used, so each can be used once; purged after expiry |
| `app_meta` | The generated token-signing key when `SECRET_KEY` isn't set |

## Testing, linting & type-checking

```bash
pytest
```

```bash
ruff check . && ruff format --check .
```

```bash
mypy
```

The tests never contact the real court. `backend/tests/fake_court.py` is a small HTTP
server that copies the portal's behaviour: session cookie, CSRF token, text CAPTCHA,
`validateCaptcha` (including `419` for a bad token) and the DataTables JSON search. The
API tests run the full chain against it: Flask → real `requests` client → fake court →
database. Database tests run on SQLite and on PostgreSQL: CI uses a Postgres service
container, and locally they use `TEST_DATABASE_URL` or a throwaway server from the optional
`pgserver` package (`pip install pgserver`), and are skipped otherwise.

They cover:
- correct and wrong CAPTCHAs; expired, reused, tampered and cross-instance sessions
- the Vercel entrypoint, the read-only-filesystem fallback, and the lock without a password
- cases that aren't found, and the court being down or unreachable
- saved results, deleting and clearing history, and stats
- validation and config
- upgrading a database from an earlier version

Parser tests cover the court's row formats, hostile HTML, and layout changes.

**CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs lint, format, mypy,
pytest and a gunicorn smoke test on Python 3.10/3.12/3.13, then builds and health-checks
the Docker image.

## Deployment

Production runs gunicorn with [`backend/gunicorn.conf.py`](backend/gunicorn.conf.py),
which binds to `0.0.0.0:$PORT` (default `8000`). Wherever you deploy:

- Set **`BASIC_AUTH_PASSWORD`** as a secret. Without it, anyone who finds the URL can run
  searches through your server and delete your history.
- Set **`TRUSTED_PROXIES=1`** when a platform or reverse proxy terminates TLS in front of the app.
- Keep the database on persistent storage (`DATABASE_PATH`, `/data` in Docker).
- The server needs outbound HTTPS to `delhihighcourt.nic.in`. Hosting in or near India is
  safest; check that searches work from your chosen region.

No build step, migrations or API keys are needed: tables are created on startup.

### Vercel

The repository deploys to Vercel as a single Python function: [`index.py`](index.py)
exposes the Flask `app`, and [`vercel.json`](vercel.json) allows each request up to 60 s
(a search makes up to three requests to the court). Flask serves the page and its static
files, so they are covered by the password too. On Vercel the app trusts Vercel's proxy
(`TRUSTED_PROXIES` defaults to `1`) and refuses to serve pages until a password is set.

Vercel's filesystem is temporary and each function instance has its own, so **connect a
PostgreSQL database** to keep history and saved results: in the Vercel project choose
**Storage → Create Database → Neon** (free tier). Neon adds `DATABASE_URL` for you.
Without one the app still works, but history lives in `/tmp` per instance and disappears;
in that case also set `SECRET_KEY` so CAPTCHAs work across instances.

With the CLI:

```bash
npx vercel link
```

```bash
npx vercel env add BASIC_AUTH_PASSWORD production
```

```bash
npx vercel --prod
```

Or in the dashboard: **Add New → Project**, import the GitHub repository, add
`BASIC_AUTH_PASSWORD` under **Environment Variables**, deploy, then add the Neon database
under **Storage** and redeploy.

### Render (blueprint included)

[`render.yaml`](render.yaml) defines a Docker web service in Singapore with a 1 GB disk at
`/data`, a `/health` check, `TRUSTED_PROXIES=1` and a generated `BASIC_AUTH_PASSWORD`.

1. Push the branch to GitHub.
2. In the Render dashboard choose **New → Blueprint**, select the repository and branch,
   and apply.
3. Open the service's **Environment** tab to read the generated password, then open the
   `https://<service>.onrender.com` URL and sign in as `admin`.

A disk needs a paid instance (`starter`). To try it on the free plan, set `plan: free` and
delete the `disk` block; the app works, but history is lost on each deploy or restart.

### Docker (any VPS)

```bash
docker compose up -d --build
```

The image runs gunicorn as a non-root user on port **8000**, keeps the database in the
`/data` volume, and has a `HEALTHCHECK` on `/health`. Put it behind a TLS reverse proxy
(Caddy, nginx) and set `BASIC_AUTH_PASSWORD` and `TRUSTED_PROXIES=1` in `.env`.

### Without Docker

```bash
pip install -r backend/requirements.txt
```

```bash
gunicorn --chdir backend --config backend/gunicorn.conf.py wsgi:app
```

SQLite suits a single host. For several replicas, set `DATABASE_URL` to a PostgreSQL database.

## Limitations

- **The court's site can change.** Parsing relies on the current form (`case_type`,
  `case_number`, `case_year`, `captcha-code`, the inline `_token`) and the DataTables
  columns `ctype`, `pet` and `orderdate`. If the court changes these, searches fail with a
  clear `502` error rather than wrong data. The parsers are in `backend/portal.py`.
- **What the court's search returns.** Status, parties, next and last dates, court
  number, and the links the court includes, such as the orders page. Order PDFs open on
  the court's website.
- **Be considerate.** Each search makes three requests to the court. Don't automate bulk
  lookups, and follow the court website's terms of use.

## Project structure

```
.
├── backend/
│   ├── app.py               # Flask app factory, routes, error handling
│   ├── portal.py            # Delhi High Court client and parsers
│   ├── database.py          # SQLite/PostgreSQL: query log, saved cases, used CAPTCHAs
│   ├── validation.py        # Request validation
│   ├── config.py            # Environment-driven configuration
│   ├── wsgi.py              # gunicorn entry point
│   ├── gunicorn.conf.py     # production server settings ($PORT, workers, timeout)
│   ├── requirements.txt     # Runtime deps
│   ├── requirements-dev.txt # + pytest, ruff, mypy
│   └── tests/               # pytest suite + fake_court.py
├── frontend/
│   ├── index.html
│   └── static/{app.js,styles.css,theme.js}
├── .github/workflows/ci.yml
├── index.py · vercel.json · .vercelignore · .python-version   # Vercel
├── Dockerfile · docker-compose.yml · .dockerignore · render.yaml
├── .env.example
└── pyproject.toml
```

## License

Released under the MIT License — see [`LICENSE`](LICENSE).
