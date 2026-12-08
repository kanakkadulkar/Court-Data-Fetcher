"""Application configuration, loaded from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

load_dotenv(PROJECT_ROOT / ".env")

VALID_SCRAPER_MODES = ("mock", "live")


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
    scraper_mode: str = field(default_factory=lambda: os.environ.get("SCRAPER_MODE", "mock").lower())
    mock_delay_seconds: float = field(default_factory=lambda: _env_float("MOCK_DELAY_SECONDS", 1.0))
    scraper_timeout_seconds: float = field(
        default_factory=lambda: _env_float("SCRAPER_TIMEOUT_SECONDS", 15.0)
    )
    cors_origins: list[str] = field(default_factory=lambda: _env_list("CORS_ORIGINS", []))
    log_level: str = field(default_factory=lambda: os.environ.get("LOG_LEVEL", "INFO").upper())
    debug: bool = field(default_factory=lambda: _env_bool("FLASK_DEBUG", False))
    host: str = field(default_factory=lambda: os.environ.get("HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env_float("PORT", 5000)))
    testing: bool = False

    def __post_init__(self) -> None:
        if self.scraper_mode not in VALID_SCRAPER_MODES:
            raise ValueError(f"SCRAPER_MODE must be one of {VALID_SCRAPER_MODES}, got {self.scraper_mode!r}")
        if self.mock_delay_seconds < 0:
            raise ValueError("MOCK_DELAY_SECONDS must be >= 0")
        if self.scraper_timeout_seconds <= 0:
            raise ValueError("SCRAPER_TIMEOUT_SECONDS must be > 0")
