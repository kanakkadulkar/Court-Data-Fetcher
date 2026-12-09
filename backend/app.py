"""
Court Data Fetcher & Mini-Dashboard - Flask application.
Target: Delhi High Court (https://delhihighcourt.nic.in/)

Run locally:   python app.py
Production:    gunicorn --chdir backend wsgi:app
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Protocol

from flask import Flask, Response, jsonify, render_template, request
from flask_cors import CORS
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from config import PROJECT_ROOT, Config
from database import QueryLogRepository
from portal import (
    CaptchaRejected,
    DelhiHighCourtPortal,
    PortalError,
    PortalSession,
    PortalUnavailable,
)
from validation import (
    CaseQuery,
    ValidationError,
    parse_positive_int,
    validate_captcha_fields,
    validate_case_query,
)

__version__ = "1.2.0"

logger = logging.getLogger(__name__)

MAX_PER_PAGE = 100
MAX_REQUEST_BYTES = 16 * 1024

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


class CourtPortal(Protocol):
    """What the app needs from a court data source (real portal, or a fake in tests)."""

    name: str

    @property
    def search_url(self) -> str: ...

    def get_case_types(self) -> list[str]: ...

    def start_session(self) -> PortalSession: ...

    def search(self, state: PortalSession, query: CaseQuery, captcha_answer: str) -> list[dict[str, Any]]: ...


def _error(
    message: str, status: int, details: list[str] | None = None, code: str | None = None
) -> tuple[Response, int]:
    body: dict[str, Any] = {"success": False, "error": message}
    if code:
        body["code"] = code
    if details:
        body["details"] = details
    return jsonify(body), status


def create_app(config: Config | None = None, portal: CourtPortal | None = None) -> Flask:
    config = config or Config()
    logging.basicConfig(
        level=config.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for name in config.removed_variables_in_use():
        logger.warning("%s is set but no longer used: the app always queries the court website.", name)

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
    if config.trusted_proxies:
        app.wsgi_app = ProxyFix(  # type: ignore[method-assign]
            app.wsgi_app,
            x_for=config.trusted_proxies,
            x_proto=config.trusted_proxies,
            x_host=config.trusted_proxies,
        )
    if not config.basic_auth_password and not config.debug and not config.testing:
        logger.warning(
            "BASIC_AUTH_PASSWORD is not set: anyone who can reach this server can search and delete history."
        )

    repo = QueryLogRepository(config.database_path, config.database_url)
    repo.init_schema()
    if config.on_vercel and not config.database_url:
        logger.warning(
            "Running on Vercel without DATABASE_URL: history is stored in temporary per-instance "
            "storage and will be lost. Connect a Postgres database to keep it."
        )
    if config.on_vercel and not config.database_url and not config.secret_key:
        logger.warning("Set SECRET_KEY on Vercel so CAPTCHA sessions work across function instances.")
    # CAPTCHA sessions are signed tokens held by the browser, so any instance can complete a
    # search that another one started (serverless, several gunicorn workers).
    signer = URLSafeTimedSerializer(
        config.secret_key or repo.get_or_create_secret("captcha_signing_key"),
        salt="court-portal-session",
    )
    court: CourtPortal = portal or DelhiHighCourtPortal(
        base_url=config.court_base_url,
        timeout_seconds=config.court_timeout_seconds,
        user_agent=config.court_user_agent,
        case_types_ttl_seconds=config.case_types_cache_seconds,
    )
    app.extensions["court_repo"] = repo
    app.extensions["court_portal"] = court
    logger.info("Case data source: %s (%s)", court.name, court.search_url)

    def allowed_case_types() -> list[str] | None:
        """Portal case types, or None (shape-only validation) if the portal can't be reached."""
        try:
            return court.get_case_types()
        except PortalError:
            logger.warning("Could not load case types from the court website; validating shape only")
            return None

    def credentials_ok() -> bool:
        auth = request.authorization
        if auth is None or auth.type != "basic":
            return False
        user_ok = hmac.compare_digest((auth.username or "").encode(), config.basic_auth_username.encode())
        password_ok = hmac.compare_digest((auth.password or "").encode(), config.basic_auth_password.encode())
        return user_ok and password_ok

    must_lock = config.on_vercel and not config.basic_auth_password and not config.allow_public_access
    if must_lock:
        logger.error("BASIC_AUTH_PASSWORD is not set: refusing to serve the app publicly on Vercel.")

    @app.before_request
    def require_basic_auth() -> Response | None:
        if request.path == "/health":
            return None
        if must_lock:
            response = jsonify(
                {
                    "success": False,
                    "error": "This deployment is locked: set BASIC_AUTH_PASSWORD "
                    "(or ALLOW_PUBLIC_ACCESS=true) in the project's environment variables.",
                    "code": "not_configured",
                }
            )
            response.status_code = 503
            return response
        if not config.basic_auth_password:
            return None
        if credentials_ok():
            return None
        response = jsonify({"success": False, "error": "Authentication required", "code": "unauthorized"})
        response.status_code = 401
        response.headers["WWW-Authenticate"] = 'Basic realm="Court Data Fetcher", charset="UTF-8"'
        return response

    @app.after_request
    def security_headers(response: Response) -> Response:
        if request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    # Case types ---------------------------------------------------------------------
    @app.get("/api/case-types")
    def get_case_types() -> Any:
        try:
            types = court.get_case_types()
        except PortalError as exc:
            logger.error("Case types unavailable: %s", exc)
            return _error(str(exc), 502, code="portal_unavailable")
        return jsonify({"success": True, "data": [{"value": t, "label": t} for t in types]})

    # Search -------------------------------------------------------------------------
    @app.post("/api/search-session")
    def start_search_session() -> Any:
        """Open a session on the court website and return its CAPTCHA for the user to solve."""
        try:
            state = court.start_session()
        except PortalError as exc:
            logger.error("Could not start court session: %s", exc)
            return _error(str(exc), 502, code="portal_unavailable")
        session_id = signer.dumps(
            {"token": state.token, "cookies": state.cookies, "nonce": secrets.token_urlsafe(8)}
        )
        return jsonify(
            {
                "success": True,
                "session_id": session_id,
                "captcha": state.captcha.to_dict() if state.captcha else None,
                "expires_in": int(config.captcha_session_ttl_seconds),
            }
        )

    @app.post("/api/fetch-case")
    def fetch_case() -> Any:
        payload = request.get_json(silent=True)
        try:
            query = validate_case_query(payload, allowed_types=allowed_case_types())
            session_id, answer = validate_captcha_fields(payload or {})
        except ValidationError as exc:
            return _error(exc.errors[0], 400, exc.errors, code="invalid_input")

        expired = _error(
            "The CAPTCHA has expired. Enter the new code and search again.", 410, code="captcha_expired"
        )
        try:
            stored = signer.loads(session_id, max_age=int(config.captcha_session_ttl_seconds))
        except BadSignature:  # tampered, or SignatureExpired (older than the TTL)
            return expired
        digest = hashlib.sha256(session_id.encode()).hexdigest()
        if not repo.claim_session(digest, time.time() + config.captcha_session_ttl_seconds):
            return expired  # each CAPTCHA can be used once
        state = PortalSession(token=stored["token"], cookies=stored["cookies"])

        def log_failure(message: str, code: str) -> None:
            repo.log_query(
                query.case_type,
                query.case_number,
                query.filing_year,
                {"error": message, "code": code},
                success=False,
            )

        try:
            matches = court.search(state, query, answer)
        except CaptchaRejected as exc:
            # A typo is not a failed lookup, so it isn't logged.
            return _error(str(exc), 422, code="captcha_invalid")
        except PortalUnavailable as exc:
            log_failure(str(exc), "portal_unavailable")
            return _error(str(exc), 502, code="portal_unavailable")
        except PortalError as exc:
            logger.error("Court search failed for %s: %s", query, exc)
            log_failure(str(exc), "portal_error")
            return _error(str(exc), 502, code="portal_error")
        except Exception:
            logger.exception("Unexpected error searching %s", query)
            log_failure("Unexpected error", "internal_error")
            return _error("Failed to fetch case data", 500, code="internal_error")

        if not matches:
            message = "No case found on the Delhi High Court website for these details."
            log_failure(message, "not_found")
            return _error(message, 404, code="not_found")

        fetched_at = repo.save_case(
            query.case_type, query.case_number, query.filing_year, matches, court.name, court.search_url
        )
        repo.log_query(
            query.case_type,
            query.case_number,
            query.filing_year,
            {"matches": len(matches)},
            success=True,
        )
        return jsonify(
            {
                "success": True,
                "source": court.name,
                "source_url": court.search_url,
                "fetched_at": fetched_at,
                "data": {"matches": matches},
            }
        )

    # Saved cases --------------------------------------------------------------------
    def _query_from_args() -> CaseQuery:
        return validate_case_query(dict(request.args))

    @app.get("/api/cases")
    def get_saved_case() -> Any:
        try:
            query = _query_from_args()
        except ValidationError as exc:
            return _error(exc.errors[0], 400, exc.errors, code="invalid_input")
        saved = repo.get_case(query.case_type, query.case_number, query.filing_year)
        if saved is None:
            return _error("No saved result for this case. Search for it to fetch it.", 404, code="not_saved")
        return jsonify(
            {
                "success": True,
                "source": saved["source"],
                "source_url": saved["source_url"],
                "fetched_at": saved["fetched_at"],
                "saved": True,
                "data": {"matches": saved["matches"]},
            }
        )

    @app.delete("/api/cases")
    def delete_saved_case() -> Any:
        try:
            query = _query_from_args()
        except ValidationError as exc:
            return _error(exc.errors[0], 400, exc.errors, code="invalid_input")
        if not repo.delete_case(query.case_type, query.case_number, query.filing_year):
            return _error("No saved result for this case", 404, code="not_saved")
        return jsonify({"success": True})

    # History ------------------------------------------------------------------------
    @app.get("/api/query-history")
    def query_history() -> Any:
        try:
            page = parse_positive_int(request.args.get("page"), default=1)
            per_page = parse_positive_int(request.args.get("per_page"), default=20, maximum=MAX_PER_PAGE)
        except ValidationError as exc:
            return _error("Invalid pagination parameters", 400, exc.errors, code="invalid_input")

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

    @app.delete("/api/query-history/<int:query_id>")
    def delete_history_item(query_id: int) -> Any:
        if not repo.delete_query(query_id):
            return _error("Query not found", 404, code="not_found")
        return jsonify({"success": True})

    @app.delete("/api/query-history")
    def clear_history() -> Any:
        return jsonify({"success": True, "deleted": repo.clear_queries()})

    @app.get("/api/stats")
    def get_stats() -> Response:
        return jsonify({"success": True, "data": repo.stats()})

    @app.get("/health")
    def health_check() -> Any:
        try:
            repo.ping()
            db_ok = True
        except Exception:
            logger.exception("Health check: database unavailable")
            db_ok = False
        body = {
            "status": "healthy" if db_ok else "unhealthy",
            "database": "ok" if db_ok else "error",
            "database_backend": "postgresql" if repo.dialect == "postgres" else "sqlite",
            # SQLite on a serverless host lives in per-instance temporary storage.
            "persistent_storage": repo.dialect == "postgres" or not config.on_vercel,
            "source": court.name,
            "source_url": court.search_url,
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
