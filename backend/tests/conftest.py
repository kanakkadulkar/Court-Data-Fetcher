from __future__ import annotations

from typing import Any

import pytest

from app import create_app
from config import Config
from scraper import MockCaseSource
from validation import CaseQuery


class FailingSource:
    name = "failing"

    def fetch(self, query: CaseQuery) -> dict[str, Any]:
        return {"success": False, "source": self.name, "error": "Upstream unavailable"}


class RaisingSource:
    name = "raising"

    def fetch(self, query: CaseQuery) -> dict[str, Any]:
        raise RuntimeError("boom")


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(database_path=str(tmp_path / "test.db"), mock_delay_seconds=0, testing=True)


@pytest.fixture
def make_client(config):
    def _make(source=None):
        app = create_app(config, case_source=source or MockCaseSource())
        return app.test_client()

    return _make


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def valid_payload() -> dict[str, str]:
    return {"case_type": "W.P.(C)", "case_number": "1234", "filing_year": "2023"}
