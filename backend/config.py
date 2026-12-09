"""Application configuration, loaded from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

load_dotenv(PROJECT_ROOT / ".env")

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


@dataclass
class Config:
    database_path: str = field(
        default_factory=lambda: os.environ.get(
            "DATABASE_PATH", str(BACKEND_DIR / "database" / "court_data.db")
        )
    )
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
    trusted_proxies: int = field(default_factory=lambda: int(_env_float("TRUSTED_PROXIES", 0)))
    # When BASIC_AUTH_PASSWORD is set, every page and API route (except /health) requires
    # HTTP Basic auth. Recommended for any deployment reachable from the internet.
    basic_auth_username: str = field(default_factory=lambda: os.environ.get("BASIC_AUTH_USERNAME", "admin"))
    basic_auth_password: str = field(default_factory=lambda: os.environ.get("BASIC_AUTH_PASSWORD", ""))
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
        if self.basic_auth_password and len(self.basic_auth_password) < 12:
            raise ValueError("BASIC_AUTH_PASSWORD must be at least 12 characters")

    @staticmethod
    def removed_variables_in_use() -> list[str]:
        """Old mock/scraper settings that no longer do anything (reported as a startup warning)."""
        return [name for name in REMOVED_VARIABLES if os.environ.get(name)]
