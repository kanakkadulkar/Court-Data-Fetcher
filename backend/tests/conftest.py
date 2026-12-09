from __future__ import annotations

import pytest
from fake_court import running_fake_court

from app import create_app
from config import Config
from portal import DelhiHighCourtPortal


@pytest.fixture
def fake_court():
    with running_fake_court() as (court, url):
        yield court, url


@pytest.fixture
def config(tmp_path, fake_court) -> Config:
    _, url = fake_court
    return Config(database_path=str(tmp_path / "test.db"), court_base_url=url, testing=True)


@pytest.fixture
def make_client(config):
    def _make(cfg: Config | None = None):
        cfg = cfg or config
        portal = DelhiHighCourtPortal(base_url=cfg.court_base_url, timeout_seconds=5)
        return create_app(cfg, portal=portal).test_client()

    return _make


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def valid_payload() -> dict[str, str]:
    return {"case_type": "W.P.(C)", "case_number": "1234", "filing_year": "2023"}


@pytest.fixture
def search(client, fake_court):
    """Run a full search: open a CAPTCHA session, then answer it (correctly by default)."""
    court, _ = fake_court

    def _search(payload: dict[str, str], answer: str | None = None):
        session = client.post("/api/search-session").get_json()
        assert session["success"], session
        code = answer if answer is not None else session["captcha"]["value"]
        return client.post(
            "/api/fetch-case", json={**payload, "session_id": session["session_id"], "captcha": code}
        )

    return _search


@pytest.fixture(scope="session")
def postgres_server_url(tmp_path_factory):
    """A PostgreSQL URL for tests: $TEST_DATABASE_URL (CI), else a throwaway local server
    via the optional `pgserver` package. Skipped when neither is available."""
    import os

    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        yield url
        return
    pgserver = pytest.importorskip("pgserver", reason="set TEST_DATABASE_URL or pip install pgserver")
    server = pgserver.get_server(str(tmp_path_factory.mktemp("pg")), cleanup_mode="stop")
    yield server.get_uri()
    server.cleanup()


@pytest.fixture
def postgres_url(postgres_server_url):
    """The test database, emptied before each test."""
    import psycopg

    with psycopg.connect(postgres_server_url) as conn:
        conn.execute("DROP TABLE IF EXISTS query_logs, cases, used_sessions, app_meta")
    return postgres_server_url
