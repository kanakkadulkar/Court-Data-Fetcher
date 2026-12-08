import pytest

from config import Config


def test_defaults(monkeypatch):
    for var in ("SCRAPER_MODE", "MOCK_DELAY_SECONDS", "CORS_ORIGINS", "FLASK_DEBUG", "PORT", "HOST"):
        monkeypatch.delenv(var, raising=False)
    cfg = Config()
    assert cfg.scraper_mode == "mock"
    assert cfg.cors_origins == []
    assert cfg.debug is False
    assert cfg.port == 5000
    assert cfg.host == "127.0.0.1"
    assert cfg.database_path.endswith("court_data.db")


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("SCRAPER_MODE", "LIVE")
    monkeypatch.setenv("CORS_ORIGINS", "https://a.example, https://b.example ,")
    monkeypatch.setenv("FLASK_DEBUG", "true")
    monkeypatch.setenv("PORT", "8080")
    cfg = Config()
    assert cfg.scraper_mode == "live"
    assert cfg.cors_origins == ["https://a.example", "https://b.example"]
    assert cfg.debug is True
    assert cfg.port == 8080


@pytest.mark.parametrize(
    ("var", "value"),
    [
        ("SCRAPER_MODE", "scrape"),
        ("MOCK_DELAY_SECONDS", "-1"),
        ("MOCK_DELAY_SECONDS", "abc"),
        ("SCRAPER_TIMEOUT_SECONDS", "0"),
    ],
)
def test_invalid_env_fails_fast(monkeypatch, var, value):
    monkeypatch.setenv(var, value)
    with pytest.raises(ValueError):
        Config()
