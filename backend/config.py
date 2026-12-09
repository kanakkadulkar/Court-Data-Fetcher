"""Application configuration, loaded from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

load_dotenv(PROJECT_ROOT / ".env")

# Vercel sets VERCEL=1 at build and run time. Its filesystem is read-only apart from a
# temporary directory, and requests arrive through Vercel's HTTPS proxy.
ON_VERCEL = os.environ.get("VERCEL", "") == "1"

REMOVED_VARIABLES = ("SCRAPER_MODE", "MOCK_DELAY_SECONDS", "SCRAPER_TIMEOUT_SECONDS")


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be a number, got {value!r}") from exc


def _env_list(name: str, default: list[str]) -> list[str]:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return [item.strip() for item in value.split(",") if item.strip()]


def _default_database_path() -> str:
    if ON_VERCEL:
        return str(Path(tempfile.gettempdir()) / "court_data.db")
    return str(BACKEND_DIR / "database" / "court_data.db")


def _database_url() -> str:
    # Vercel's Postgres/Neon integrations set DATABASE_URL and/or POSTGRES_URL.
    return (os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or "").strip()


@dataclass
class Config:
    database_path: str = field(
        default_factory=lambda: os.environ.get("DATABASE_PATH") or _default_database_path()
    )
    # PostgreSQL connection URL. When set, it is used instead of the SQLite file.
    database_url: str = field(default_factory=_database_url)
    # Signs CAPTCHA session tokens. If unset, a random key is created and stored in the
    # database, which works whenever all instances share that database.
    secret_key: str = field(default_factory=lambda: os.environ.get("SECRET_KEY", ""))
    court_base_url: str = field(
        default_factory=lambda: os.environ.get("COURT_BASE_URL", "https://delhihighcourt.nic.in").rstrip("/")
    )
    court_timeout_seconds: float = field(default_factory=lambda: _env_float("COURT_TIMEOUT_SECONDS", 15.0))
    court_user_agent: str = field(
        default_factory=lambda: os.environ.get("COURT_USER_AGENT", "CourtDataFetcher/1.2 (self-hosted)")
    )
    case_types_cache_seconds: float = field(
        default_factory=lambda: _env_float("CASE_TYPES_CACHE_SECONDS", 6 * 3600)
    )
    captcha_session_ttl_seconds: float = field(
        default_factory=lambda: _env_float("CAPTCHA_SESSION_TTL_SECONDS", 300)
    )
    cors_origins: list[str] = field(default_factory=lambda: _env_list("CORS_ORIGINS", []))
    log_level: str = field(default_factory=lambda: os.environ.get("LOG_LEVEL", "INFO").upper())
    debug: bool = field(default_factory=lambda: _env_bool("FLASK_DEBUG", False))
    host: str = field(default_factory=lambda: os.environ.get("HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env_float("PORT", 5000)))
    # Number of reverse proxies in front of the app (e.g. 1 on Render/Fly/Railway or behind
    # nginx). Lets the app see the real scheme and client IP from X-Forwarded-* headers.
    trusted_proxies: int = field(
        default_factory=lambda: int(_env_float("TRUSTED_PROXIES", 1 if ON_VERCEL else 0))
    )
    # When BASIC_AUTH_PASSWORD is set, every page and API route (except /health) requires
    # HTTP Basic auth. Recommended for any deployment reachable from the internet.
    basic_auth_username: str = field(default_factory=lambda: os.environ.get("BASIC_AUTH_USERNAME", "admin"))
    basic_auth_password: str = field(default_factory=lambda: os.environ.get("BASIC_AUTH_PASSWORD", ""))
    # Without a password, a public deployment on Vercel refuses to serve the app unless this
    # is explicitly set to true.
    allow_public_access: bool = field(default_factory=lambda: _env_bool("ALLOW_PUBLIC_ACCESS", False))
    on_vercel: bool = ON_VERCEL
    testing: bool = False

    def __post_init__(self) -> None:
        if not self.court_base_url.startswith(("http://", "https://")):
            raise ValueError("COURT_BASE_URL must start with http:// or https://")
        if self.court_timeout_seconds <= 0:
            raise ValueError("COURT_TIMEOUT_SECONDS must be > 0")
        if self.case_types_cache_seconds < 0:
            raise ValueError("CASE_TYPES_CACHE_SECONDS must be >= 0")
        if not 30 <= self.captcha_session_ttl_seconds <= 3600:
            raise ValueError("CAPTCHA_SESSION_TTL_SECONDS must be between 30 and 3600")
        if not 0 <= self.trusted_proxies <= 5:
            raise ValueError("TRUSTED_PROXIES must be between 0 and 5")
        if self.basic_auth_password and not self.basic_auth_username:
            raise ValueError("BASIC_AUTH_USERNAME must not be empty when BASIC_AUTH_PASSWORD is set")
        if self.database_url and not self.database_url.startswith(("postgres://", "postgresql://")):
            raise ValueError("DATABASE_URL must be a postgres:// or postgresql:// URL")
        if self.secret_key and len(self.secret_key) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        if self.basic_auth_password and len(self.basic_auth_password) < 12:
            raise ValueError("BASIC_AUTH_PASSWORD must be at least 12 characters")

    @staticmethod
    def removed_variables_in_use() -> list[str]:
        """Old mock/scraper settings that no longer do anything (reported as a startup warning)."""
        return [name for name in REMOVED_VARIABLES if os.environ.get(name)]
