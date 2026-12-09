"""Persistence: query log, saved case results, used CAPTCHA tokens and app secrets.

Two backends share one repository class:

* **SQLite** (default): a local file. Used for local development, Docker and VPS hosting.
* **PostgreSQL**: selected when ``DATABASE_URL`` is a ``postgres://`` URL. Used on
  serverless hosts such as Vercel, where the local filesystem is temporary and every
  function instance has its own copy (e.g. Neon, Supabase, Vercel Postgres).
"""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# All statements are idempotent, so they double as the migration for databases created by
# earlier versions (which may also contain unused case_cache/query_stats/portal_sessions tables).
SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS query_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_type TEXT NOT NULL,
    case_number TEXT NOT NULL,
    filing_year TEXT NOT NULL,
    query_timestamp TEXT NOT NULL,
    response_data TEXT,
    success BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_query_logs_created_at ON query_logs (created_at);

CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_type TEXT NOT NULL,
    case_number TEXT NOT NULL,
    filing_year TEXT NOT NULL,
    data TEXT NOT NULL,
    source TEXT NOT NULL,
    source_url TEXT,
    fetched_at TEXT NOT NULL,
    UNIQUE (case_type, case_number, filing_year)
);

CREATE TABLE IF NOT EXISTS used_sessions (
    digest TEXT PRIMARY KEY,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

POSTGRES_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS query_logs (
        id BIGSERIAL PRIMARY KEY,
        case_type TEXT NOT NULL,
        case_number TEXT NOT NULL,
        filing_year TEXT NOT NULL,
        query_timestamp TEXT NOT NULL,
        response_data TEXT,
        success BOOLEAN DEFAULT TRUE,
        created_at TIMESTAMPTZ DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_query_logs_created_at ON query_logs (created_at)",
    """
    CREATE TABLE IF NOT EXISTS cases (
        id BIGSERIAL PRIMARY KEY,
        case_type TEXT NOT NULL,
        case_number TEXT NOT NULL,
        filing_year TEXT NOT NULL,
        data TEXT NOT NULL,
        source TEXT NOT NULL,
        source_url TEXT,
        fetched_at TEXT NOT NULL,
        UNIQUE (case_type, case_number, filing_year)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS used_sessions (
        digest TEXT PRIMARY KEY,
        expires_at DOUBLE PRECISION NOT NULL
    )
    """,
    "CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
]

# Date expressions differ between the two databases; created_at is UTC in both.
_DATE_SQL = {
    "sqlite": {
        "day": "DATE(created_at)",
        "today": "DATE('now')",
        "week_ago": "DATETIME('now', '-7 days')",
    },
    "postgres": {
        "day": "(created_at AT TIME ZONE 'UTC')::date",
        "today": "(now() AT TIME ZONE 'UTC')::date",
        "week_ago": "now() - INTERVAL '7 days'",
    },
}

try:  # PostgreSQL support is optional: only needed when DATABASE_URL is set.
    import psycopg
    from psycopg.rows import dict_row

    DB_ERRORS: tuple[type[Exception], ...] = (sqlite3.Error, psycopg.Error)
except ImportError:  # pragma: no cover - psycopg is in requirements.txt
    psycopg = None  # type: ignore[assignment]
    DB_ERRORS = (sqlite3.Error,)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_postgres_url(url: str) -> bool:
    return url.startswith(("postgres://", "postgresql://"))


class QueryLogRepository:
    """Thin wrapper around the database. Opens a short-lived connection per call, which is
    safe across threads, gunicorn workers and serverless instances."""

    def __init__(self, database_path: str = "", database_url: str = "") -> None:
        self.database_url = database_url
        self.database_path = database_path
        self.dialect = "postgres" if database_url else "sqlite"
        if self.dialect == "postgres" and psycopg is None:  # pragma: no cover
            raise RuntimeError("DATABASE_URL is set but psycopg is not installed")

    @property
    def description(self) -> str:
        if self.dialect == "postgres":
            return "PostgreSQL"
        return f"SQLite at {self.database_path}"

    # Connections -----------------------------------------------------------------------
    @contextmanager
    def _tx(self) -> Iterator[_Executor]:
        """Yield an executor inside a transaction; commit on success, always close."""
        if self.dialect == "postgres":
            with psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=10) as pg:
                yield _Executor(pg, "postgres")
            return
        conn = sqlite3.connect(self.database_path, timeout=10)
        conn.row_factory = sqlite3.Row
        with closing(conn), conn:
            yield _Executor(conn, "sqlite")

    def init_schema(self) -> None:
        if self.dialect == "postgres":
            with self._tx() as db:
                for statement in POSTGRES_SCHEMA:
                    db.execute(statement)
            logger.info("Database ready: PostgreSQL")
            return
        try:
            self._init_sqlite()
        except (OSError, sqlite3.OperationalError) as exc:
            # Read-only filesystem (e.g. serverless): fall back to the temp directory rather
            # than failing to start. Data there is temporary.
            fallback = str(Path(tempfile.gettempdir()) / "court_data.db")
            if self.database_path == fallback:
                raise
            logger.warning(
                "Cannot use database at %s (%s); falling back to temporary %s",
                self.database_path,
                exc,
                fallback,
            )
            self.database_path = fallback
            self._init_sqlite()
        logger.info("Database ready at %s", self.database_path)

    def _init_sqlite(self) -> None:
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.database_path, timeout=10)
        with closing(conn), conn:
            conn.executescript(SQLITE_SCHEMA)

    def ping(self) -> None:
        with self._tx() as db:
            db.one("SELECT 1 AS ok")

    # Query log ------------------------------------------------------------------------
    def log_query(
        self,
        case_type: str,
        case_number: str,
        filing_year: str,
        response_data: dict[str, Any],
        success: bool,
    ) -> None:
        """Persist a query. Failures are logged, never raised, so logging can't break a request."""
        try:
            with self._tx() as db:
                db.execute(
                    """
                    INSERT INTO query_logs (case_type, case_number, filing_year,
                                            query_timestamp, response_data, success)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_type,
                        case_number,
                        filing_year,
                        _utc_now(),
                        json.dumps(response_data, default=str),
                        bool(success),
                    ),
                )
        except DB_ERRORS:
            logger.exception("Failed to log query")

    def history(self, page: int, per_page: int) -> tuple[list[dict[str, Any]], int]:
        offset = (page - 1) * per_page
        with self._tx() as db:
            total = db.one("SELECT COUNT(*) AS n FROM query_logs")["n"]
            rows = db.all(
                """
                SELECT q.id, q.case_type, q.case_number, q.filing_year, q.query_timestamp, q.success,
                       q.response_data,
                       EXISTS (SELECT 1 FROM cases c WHERE c.case_type = q.case_type
                               AND c.case_number = q.case_number AND c.filing_year = q.filing_year)
                           AS saved
                FROM query_logs q
                ORDER BY q.id DESC
                LIMIT ? OFFSET ?
                """,
                (per_page, offset),
            )
        items = []
        for row in rows:
            error = None
            if not row["success"] and row["response_data"]:
                try:
                    error = json.loads(row["response_data"]).get("error")
                except (ValueError, AttributeError):
                    error = None
            items.append(
                {
                    "id": row["id"],
                    "case_type": row["case_type"],
                    "case_number": row["case_number"],
                    "filing_year": row["filing_year"],
                    "timestamp": row["query_timestamp"],
                    "success": bool(row["success"]),
                    "saved": bool(row["saved"]),
                    "error": error,
                }
            )
        return items, total

    def delete_query(self, query_id: int) -> bool:
        with self._tx() as db:
            return db.execute("DELETE FROM query_logs WHERE id = ?", (query_id,)) > 0

    def clear_queries(self) -> int:
        with self._tx() as db:
            return db.execute("DELETE FROM query_logs")

    def stats(self) -> dict[str, Any]:
        d = _DATE_SQL[self.dialect]
        with self._tx() as db:
            row = db.one(
                f"""
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN success THEN 1 ELSE 0 END), 0) AS ok,
                    COALESCE(SUM(CASE WHEN NOT success THEN 1 ELSE 0 END), 0) AS failed,
                    COALESCE(SUM(CASE WHEN {d["day"]} = {d["today"]} THEN 1 ELSE 0 END), 0) AS today
                FROM query_logs
                """  # noqa: S608 - only fixed SQL fragments are interpolated
            )
            unique_cases = db.one(
                """
                SELECT COUNT(*) AS n FROM (
                    SELECT DISTINCT case_type, case_number, filing_year FROM query_logs
                ) AS distinct_cases
                """
            )["n"]
            saved_cases = db.one("SELECT COUNT(*) AS n FROM cases")["n"]
            recent = db.all(
                f"""
                SELECT {d["day"]} AS date, COUNT(*) AS count
                FROM query_logs
                WHERE created_at >= {d["week_ago"]}
                GROUP BY {d["day"]}
                ORDER BY date
                """  # noqa: S608 - only fixed SQL fragments are interpolated
            )

        total = int(row["total"])
        ok = int(row["ok"])
        return {
            "total_queries": total,
            "successful_queries": ok,
            "failed_queries": int(row["failed"]),
            "today_queries": int(row["today"]),
            "unique_cases": int(unique_cases),
            "saved_cases": int(saved_cases),
            "success_rate": round(ok / total * 100, 2) if total else 0,
            "recent_activity": [{"date": str(r["date"]), "count": int(r["count"])} for r in recent],
        }

    # Saved cases ----------------------------------------------------------------------
    def save_case(
        self,
        case_type: str,
        case_number: str,
        filing_year: str,
        matches: list[dict[str, Any]],
        source: str,
        source_url: str,
    ) -> str:
        fetched_at = _utc_now()
        with self._tx() as db:
            db.execute(
                """
                INSERT INTO cases (case_type, case_number, filing_year, data, source, source_url, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (case_type, case_number, filing_year) DO UPDATE SET
                    data = excluded.data, source = excluded.source,
                    source_url = excluded.source_url, fetched_at = excluded.fetched_at
                """,
                (case_type, case_number, filing_year, json.dumps(matches), source, source_url, fetched_at),
            )
        return fetched_at

    def get_case(self, case_type: str, case_number: str, filing_year: str) -> dict[str, Any] | None:
        with self._tx() as db:
            row = db.one(
                """
                SELECT data, source, source_url, fetched_at FROM cases
                WHERE case_type = ? AND case_number = ? AND filing_year = ?
                """,
                (case_type, case_number, filing_year),
            )
        if row is None:
            return None
        return {
            "matches": json.loads(row["data"]),
            "source": row["source"],
            "source_url": row["source_url"],
            "fetched_at": row["fetched_at"],
        }

    def delete_case(self, case_type: str, case_number: str, filing_year: str) -> bool:
        with self._tx() as db:
            deleted = db.execute(
                "DELETE FROM cases WHERE case_type = ? AND case_number = ? AND filing_year = ?",
                (case_type, case_number, filing_year),
            )
        return deleted > 0

    # CAPTCHA tokens -------------------------------------------------------------------
    def claim_session(self, digest: str, expires_at: float) -> bool:
        """Mark a CAPTCHA token as used. Returns False if it was already used."""
        with self._tx() as db:
            db.execute("DELETE FROM used_sessions WHERE expires_at < ?", (time.time(),))
            inserted = db.execute(
                "INSERT INTO used_sessions (digest, expires_at) VALUES (?, ?) "
                "ON CONFLICT (digest) DO NOTHING",
                (digest, expires_at),
            )
        return inserted > 0

    # App secrets ----------------------------------------------------------------------
    def get_or_create_secret(self, key: str) -> str:
        """Return a random secret stored in the database, creating it on first use. Every
        process and instance that shares the database gets the same value."""
        with self._tx() as db:
            db.execute(
                "INSERT INTO app_meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING",
                (key, secrets.token_urlsafe(48)),
            )
            value: str = db.one("SELECT value FROM app_meta WHERE key = ?", (key,))["value"]
        return value


class _Executor:
    """Runs SQL written with ``?`` placeholders on either database."""

    def __init__(self, conn: Any, dialect: str) -> None:
        self.conn = conn
        self.dialect = dialect

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.dialect == "postgres" else sql

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Run a statement and return the number of affected rows."""
        cur = self.conn.execute(self._sql(sql), tuple(params))
        return int(cur.rowcount)

    def one(self, sql: str, params: Sequence[Any] = ()) -> Any:
        return self.conn.execute(self._sql(sql), tuple(params)).fetchone()

    def all(self, sql: str, params: Sequence[Any] = ()) -> list[Any]:
        return list(self.conn.execute(self._sql(sql), tuple(params)).fetchall())
