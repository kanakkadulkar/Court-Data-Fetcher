import pytest

from config import Config


def test_defaults(monkeypatch):
    for var in ("COURT_BASE_URL", "CORS_ORIGINS", "FLASK_DEBUG", "PORT", "HOST", "COURT_TIMEOUT_SECONDS"):
        monkeypatch.delenv(var, raising=False)
    cfg = Config()
    assert cfg.court_base_url == "https://delhihighcourt.nic.in"
    assert cfg.court_timeout_seconds == 15
    assert cfg.captcha_session_ttl_seconds == 300
    assert cfg.cors_origins == []
    assert cfg.debug is False
    assert cfg.port == 5000
    assert cfg.database_path.endswith("court_data.db")


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("COURT_BASE_URL", "https://staging.example/")
    monkeypatch.setenv("CORS_ORIGINS", "https://a.example, https://b.example ,")
    monkeypatch.setenv("FLASK_DEBUG", "true")
    monkeypatch.setenv("PORT", "8080")
    cfg = Config()
    assert cfg.court_base_url == "https://staging.example"
    assert cfg.cors_origins == ["https://a.example", "https://b.example"]
    assert cfg.debug is True
    assert cfg.port == 8080


@pytest.mark.parametrize(
    ("var", "value"),
    [
        ("COURT_BASE_URL", "ftp://x"),
        ("COURT_TIMEOUT_SECONDS", "0"),
        ("COURT_TIMEOUT_SECONDS", "abc"),
        ("CAPTCHA_SESSION_TTL_SECONDS", "5"),
        ("TRUSTED_PROXIES", "9"),
        ("BASIC_AUTH_PASSWORD", "short"),
    ],
)
def test_invalid_env_fails_fast(monkeypatch, var, value):
    monkeypatch.setenv(var, value)
    with pytest.raises(ValueError):
        Config()


def test_removed_variables_are_reported(monkeypatch):
    monkeypatch.setenv("SCRAPER_MODE", "mock")
    assert Config.removed_variables_in_use() == ["SCRAPER_MODE"]
