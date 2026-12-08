"""
Court Data Fetcher & Mini-Dashboard - Flask application.
Target: Delhi High Court (https://delhihighcourt.nic.in/)

Run locally:   python app.py
Production:    gunicorn --chdir backend wsgi:app
"""

from __future__ import annotations

import io
import logging
from datetime import datetime, timezone
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, send_file
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

from config import PROJECT_ROOT, Config
from database import QueryLogRepository
from scraper import CaseSource, build_case_source
from validation import (
    DOCUMENT_FILENAME_RE,
    ValidationError,
    case_type_options,
    parse_positive_int,
    validate_case_query,
)

__version__ = "1.1.0"

logger = logging.getLogger(__name__)

MAX_PER_PAGE = 100
MAX_REQUEST_BYTES = 16 * 1024

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


def _error(message: str, status: int, details: list[str] | None = None) -> tuple[Response, int]:
    body: dict[str, Any] = {"success": False, "error": message}
    if details:
        body["details"] = details
    return jsonify(body), status


def create_app(config: Config | None = None, case_source: CaseSource | None = None) -> Flask:
    config = config or Config()
    logging.basicConfig(
        level=config.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    app = Flask(
        __name__,
        template_folder=str(PROJECT_ROOT / "frontend"),
        static_folder=str(PROJECT_ROOT / "frontend" / "static"),
    )
    app.config.update(
        TESTING=config.testing,
        MAX_CONTENT_LENGTH=MAX_REQUEST_BYTES,
        JSON_SORT_KEYS=False,
    )
    if config.cors_origins:
        CORS(app, resources={r"/api/*": {"origins": config.cors_origins}})

    repo = QueryLogRepository(config.database_path)
    repo.init_schema()
    source = case_source or build_case_source(
        config.scraper_mode,
        mock_delay_seconds=config.mock_delay_seconds,
        timeout_seconds=config.scraper_timeout_seconds,
    )
    app.extensions["court_repo"] = repo
    app.extensions["court_source"] = source
    logger.info("Using case source: %s", source.name)

    @app.after_request
    def security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        return response

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/api/case-types")
    def get_case_types() -> Response:
        return jsonify({"success": True, "data": case_type_options()})

    @app.post("/api/fetch-case")
    def fetch_case() -> Any:
        payload = request.get_json(silent=True)
        try:
            query = validate_case_query(payload)
        except ValidationError as exc:
            return _error(exc.errors[0], 400, exc.errors)

        try:
            result = source.fetch(query)
        except Exception:
            logger.exception("Case source raised for %s", query)
            result = {"success": False, "source": source.name, "error": "Failed to fetch case data"}

        repo.log_query(
            query.case_type, query.case_number, query.filing_year, result, bool(result.get("success"))
        )
        # Upstream failure (court site/scraper) -> 502, not a bug in this service.
        return (jsonify(result), 200) if result.get("success") else (jsonify(result), 502)

    @app.get("/api/query-history")
    def query_history() -> Any:
        try:
            page = parse_positive_int(request.args.get("page"), default=1)
            per_page = parse_positive_int(request.args.get("per_page"), default=20, maximum=MAX_PER_PAGE)
        except ValidationError as exc:
            return _error("Invalid pagination parameters", 400, exc.errors)

        items, total = repo.history(page, per_page)
        return jsonify(
            {
                "success": True,
                "data": items,
                "pagination": {
                    "page": page,
                    "per_page": per_page,
                    "total": total,
                    "pages": (total + per_page - 1) // per_page,
                },
            }
        )

    @app.get("/api/stats")
    def get_stats() -> Response:
        return jsonify({"success": True, "data": repo.stats()})

    @app.get("/download/<filename>")
    def download_file(filename: str) -> Any:
        """Serves a placeholder document for links produced by the mock data source."""
        if not DOCUMENT_FILENAME_RE.fullmatch(filename):
            return _error("Document not found", 404)

        text = (
            "DELHI HIGH COURT - DEMONSTRATION DOCUMENT\n"
            f"{'=' * 50}\n\n"
            f"Document: {filename}\n"
            f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n\n"
            "This placeholder is served because the app is running with mock data.\n"
            "In live mode, order links point directly at documents on the court website.\n"
        )
        return send_file(
            io.BytesIO(text.encode("utf-8")),
            mimetype="text/plain",
            as_attachment=True,
            download_name=filename[: -len(".pdf")] + ".txt",
        )

    @app.get("/health")
    def health_check() -> Any:
        try:
            repo.history(1, 1)
            db_ok = True
        except Exception:
            logger.exception("Health check: database unavailable")
            db_ok = False
        body = {
            "status": "healthy" if db_ok else "unhealthy",
            "database": "ok" if db_ok else "error",
            "source": source.name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "version": __version__,
        }
        return jsonify(body), (200 if db_ok else 503)

    @app.errorhandler(HTTPException)
    def http_error(exc: HTTPException) -> Any:
        messages = {404: "Endpoint not found", 405: "Method not allowed", 413: "Request too large"}
        return _error(messages.get(exc.code or 500, exc.description or "Error"), exc.code or 500)

    @app.errorhandler(Exception)
    def unhandled_error(exc: Exception) -> Any:
        logger.exception("Unhandled error")
        return _error("Internal server error", 500)

    return app


if __name__ == "__main__":
    cfg = Config()
    logger.info("Starting Court Data Fetcher on %s:%s (debug=%s)", cfg.host, cfg.port, cfg.debug)
    create_app(cfg).run(host=cfg.host, port=cfg.port, debug=cfg.debug)
