"""SQLite persistence: query log, saved case results, and pending CAPTCHA sessions."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# All statements are idempotent, so this doubles as the migration for databases created
# by earlier versions (which only had query_logs, plus unused case_cache/query_stats tables).
SCHEMA = """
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

CREATE TABLE IF NOT EXISTS portal_sessions (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    expires_at REAL NOT NULL
);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class QueryLogRepository:
    """Thin wrapper around the SQLite database. Opens a short-lived connection per call,
    which is safe across Flask/gunicorn worker threads and processes."""

    def __init__(self, database_path: str) -> None:
        self.database_path = database_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def init_schema(self) -> None:
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript(SCHEMA)
        logger.info("Database ready at %s", self.database_path)

    def ping(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("SELECT 1").fetchone()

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
            with closing(self._connect()) as conn, conn:
                conn.execute(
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
        except sqlite3.Error:
            logger.exception("Failed to log query")

    def history(self, page: int, per_page: int) -> tuple[list[dict[str, Any]], int]:
        offset = (page - 1) * per_page
        with closing(self._connect()) as conn:
            total = conn.execute("SELECT COUNT(*) FROM query_logs").fetchone()[0]
            rows = conn.execute(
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
            ).fetchall()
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
        with closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM query_logs WHERE id = ?", (query_id,))
        return cur.rowcount > 0

    def clear_queries(self) -> int:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM query_logs")
        return cur.rowcount

    def stats(self) -> dict[str, Any]:
        # created_at is written by SQLite as UTC "YYYY-MM-DD HH:MM:SS", so comparisons with
        # datetime('now') / date('now') are consistent regardless of server timezone.
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN success = 1 THEN 1 ELSE 0 END), 0) AS ok,
                    COALESCE(SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END), 0) AS failed,
                    COALESCE(SUM(CASE WHEN DATE(created_at) = DATE('now') THEN 1 ELSE 0 END), 0)
                        AS today
                FROM query_logs
                """
            ).fetchone()
            unique_cases = conn.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT DISTINCT case_type, case_number, filing_year FROM query_logs
                )
                """
            ).fetchone()[0]
            saved_cases = conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
            recent = conn.execute(
                """
                SELECT DATE(created_at) AS date, COUNT(*) AS count
                FROM query_logs
                WHERE created_at >= DATETIME('now', '-7 days')
                GROUP BY DATE(created_at)
                ORDER BY date
                """
            ).fetchall()

        total = row["total"]
        return {
            "total_queries": total,
            "successful_queries": row["ok"],
            "failed_queries": row["failed"],
            "today_queries": row["today"],
            "unique_cases": unique_cases,
            "saved_cases": saved_cases,
            "success_rate": round(row["ok"] / total * 100, 2) if total else 0,
            "recent_activity": [{"date": r["date"], "count": r["count"]} for r in recent],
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
        with closing(self._connect()) as conn, conn:
            conn.execute(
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
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT data, source, source_url, fetched_at FROM cases
                WHERE case_type = ? AND case_number = ? AND filing_year = ?
                """,
                (case_type, case_number, filing_year),
            ).fetchone()
        if row is None:
            return None
        return {
            "matches": json.loads(row["data"]),
            "source": row["source"],
            "source_url": row["source_url"],
            "fetched_at": row["fetched_at"],
        }

    def delete_case(self, case_type: str, case_number: str, filing_year: str) -> bool:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM cases WHERE case_type = ? AND case_number = ? AND filing_year = ?",
                (case_type, case_number, filing_year),
            )
        return cur.rowcount > 0

    # CAPTCHA sessions -----------------------------------------------------------------
    # Stored in SQLite (not process memory) so a session started on one gunicorn worker
    # can be completed on another.
    def put_session(self, session_id: str, state: dict[str, Any], ttl_seconds: float) -> None:
        now = time.time()
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM portal_sessions WHERE expires_at < ?", (now,))
            conn.execute(
                "INSERT INTO portal_sessions (id, state, expires_at) VALUES (?, ?, ?)",
                (session_id, json.dumps(state), now + ttl_seconds),
            )

    def pop_session(self, session_id: str) -> dict[str, Any] | None:
        """Fetch and delete a session (single use). Returns None if missing or expired."""
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT state, expires_at FROM portal_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            conn.execute("DELETE FROM portal_sessions WHERE id = ?", (session_id,))
        if row is None or row["expires_at"] < time.time():
            return None
        state: dict[str, Any] = json.loads(row["state"])
        return state
