"""SQLite persistence for query logs and dashboard statistics."""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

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
"""


class QueryLogRepository:
    """Thin wrapper around the SQLite database. Opens a short-lived connection per call,
    which is safe across Flask/gunicorn worker threads."""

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
                        datetime.now(timezone.utc).isoformat(),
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
                SELECT case_type, case_number, filing_year, query_timestamp, success
                FROM query_logs
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (per_page, offset),
            ).fetchall()
        items = [
            {
                "case_type": row["case_type"],
                "case_number": row["case_number"],
                "filing_year": row["filing_year"],
                "timestamp": row["query_timestamp"],
                "success": bool(row["success"]),
            }
            for row in rows
        ]
        return items, total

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
            "success_rate": round(row["ok"] / total * 100, 2) if total else 0,
            "recent_activity": [{"date": r["date"], "count": r["count"]} for r in recent],
        }
