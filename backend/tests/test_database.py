"""Repository behaviour on both backends (SQLite and PostgreSQL)."""

from __future__ import annotations

import os
import stat
import time

import pytest

from database import QueryLogRepository

MATCH = [{"case_number": "W.P.(C) 1/2024", "status": "PENDING"}]


@pytest.fixture(params=["sqlite", "postgres"])
def repo(request, tmp_path):
    if request.param == "sqlite":
        r = QueryLogRepository(str(tmp_path / "t.db"))
    else:
        r = QueryLogRepository(database_url=request.getfixturevalue("postgres_url"))
    r.init_schema()
    r.init_schema()  # idempotent
    return r


def test_query_log_history_and_stats(repo):
    repo.log_query("W.P.(C)", "1", "2024", {"ok": True}, success=True)
    repo.log_query("W.P.(C)", "1", "2024", {"error": "Court down"}, success=False)
    repo.log_query("CRL.A.", "7", "2025", {"ok": True}, success=True)
    repo.save_case("W.P.(C)", "1", "2024", MATCH, "delhi_high_court", "https://court.example")

    items, total = repo.history(page=1, per_page=2)
    assert total == 3
    assert [i["case_type"] for i in items] == ["CRL.A.", "W.P.(C)"]
    assert items[1]["error"] == "Court down" and items[1]["success"] is False
    assert items[1]["saved"] is True and items[0]["saved"] is False

    stats = repo.stats()
    assert stats["total_queries"] == 3
    assert stats["successful_queries"] == 2
    assert stats["failed_queries"] == 1
    assert stats["today_queries"] == 3
    assert stats["unique_cases"] == 2
    assert stats["saved_cases"] == 1
    assert stats["success_rate"] == pytest.approx(66.67)
    assert len(stats["recent_activity"]) == 1
    assert stats["recent_activity"][0]["count"] == 3
    assert len(stats["recent_activity"][0]["date"]) == 10  # YYYY-MM-DD

    assert repo.delete_query(items[0]["id"]) is True
    assert repo.delete_query(items[0]["id"]) is False
    assert repo.clear_queries() == 2
    assert repo.stats()["total_queries"] == 0


def test_saved_cases_upsert_and_delete(repo):
    repo.save_case("W.P.(C)", "1", "2024", MATCH, "src", "https://a")
    repo.save_case("W.P.(C)", "1", "2024", [{"status": "DISPOSED"}], "src", "https://b")
    saved = repo.get_case("W.P.(C)", "1", "2024")
    assert saved["matches"] == [{"status": "DISPOSED"}]
    assert saved["source_url"] == "https://b"
    assert repo.delete_case("W.P.(C)", "1", "2024") is True
    assert repo.get_case("W.P.(C)", "1", "2024") is None
    assert repo.delete_case("W.P.(C)", "1", "2024") is False


def test_claim_session_is_single_use_and_purges_expired(repo):
    assert repo.claim_session("abc", time.time() + 60) is True
    assert repo.claim_session("abc", time.time() + 60) is False
    assert repo.claim_session("old", time.time() - 1) is True
    # Expired claims are purged on the next claim, so the digest can be claimed again.
    assert repo.claim_session("old", time.time() + 60) is True


def test_secret_is_created_once_and_shared(repo):
    first = repo.get_or_create_secret("k")
    assert len(first) >= 32
    assert repo.get_or_create_secret("k") == first
    other = QueryLogRepository(repo.database_path, repo.database_url)
    assert other.get_or_create_secret("k") == first


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions as non-root")
def test_read_only_location_falls_back_to_temp(tmp_path, monkeypatch):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    try:
        repo = QueryLogRepository(str(locked / "sub" / "court.db"))
        repo.init_schema()
        assert repo.database_path == str(tmp_path / "tmp" / "court_data.db")
        repo.log_query("W.P.(C)", "1", "2024", {}, success=True)
        assert repo.stats()["total_queries"] == 1
    finally:
        locked.chmod(stat.S_IRWXU)
