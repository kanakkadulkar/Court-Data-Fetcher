import sqlite3

import pytest
from conftest import FailingSource, RaisingSource

from app import create_app
from config import Config


def post_case(client, payload):
    return client.post("/api/fetch-case", json=payload)


def test_index_serves_dashboard_with_security_headers(client):
    res = client.get("/")
    assert res.status_code == 200
    assert b"Court Data Fetcher" in res.data
    assert b"/static/app.js" in res.data
    assert "script-src 'self'" in res.headers["Content-Security-Policy"]
    assert res.headers["X-Content-Type-Options"] == "nosniff"


def test_static_assets_served(client):
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/theme.js").status_code == 200


def test_health(client):
    res = client.get("/health")
    assert res.status_code == 200
    body = res.get_json()
    assert body["status"] == "healthy"
    assert body["database"] == "ok"
    assert body["source"] == "mock_data"


def test_case_types(client):
    body = client.get("/api/case-types").get_json()
    assert body["success"] is True
    assert {"value": "FAO", "label": "FAO (First Appeal from Order)"} in body["data"]


def test_fetch_case_success_is_logged(client, valid_payload):
    res = post_case(client, valid_payload)
    assert res.status_code == 200
    body = res.get_json()
    assert body["success"] is True
    assert body["data"]["case_number"] == "W.P.(C) 1234/2023"

    history = client.get("/api/query-history").get_json()
    assert history["pagination"]["total"] == 1
    assert history["data"][0]["case_number"] == "1234"
    assert history["data"][0]["success"] is True


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        ("null", "application/json"),
        ("[1,2]", "application/json"),
        ("{bad json", "application/json"),
        ("case_type=FAO", "application/x-www-form-urlencoded"),
    ],
)
def test_fetch_case_rejects_malformed_bodies(client, body, content_type):
    res = client.post("/api/fetch-case", data=body, content_type=content_type)
    assert res.status_code == 400
    assert res.get_json()["success"] is False


def test_fetch_case_rejects_unknown_case_type_and_does_not_log(client, valid_payload):
    res = post_case(client, {**valid_payload, "case_type": "<img src=x onerror=alert(1)>"})
    assert res.status_code == 400
    assert res.get_json()["error"] == "Invalid case type"
    assert client.get("/api/query-history").get_json()["pagination"]["total"] == 0


def test_fetch_case_accepts_numeric_json_values(client):
    res = post_case(client, {"case_type": "FAO", "case_number": 7, "filing_year": 2021})
    assert res.status_code == 200


def test_request_too_large(client):
    res = client.post("/api/fetch-case", data="x" * 20000, content_type="application/json")
    assert res.status_code == 413


def test_upstream_failure_returns_502_and_is_logged(make_client, valid_payload):
    client = make_client(FailingSource())
    res = post_case(client, valid_payload)
    assert res.status_code == 502
    assert res.get_json()["error"] == "Upstream unavailable"
    stats = client.get("/api/stats").get_json()["data"]
    assert stats["failed_queries"] == 1
    assert stats["success_rate"] == 0


def test_source_exception_is_contained(make_client, valid_payload):
    client = make_client(RaisingSource())
    res = post_case(client, valid_payload)
    assert res.status_code == 502
    assert "boom" not in res.get_data(as_text=True)


def test_stats(client, valid_payload):
    empty = client.get("/api/stats").get_json()["data"]
    assert empty["total_queries"] == 0 and empty["success_rate"] == 0

    post_case(client, valid_payload)
    post_case(client, valid_payload)
    post_case(client, {**valid_payload, "case_number": "99"})
    stats = client.get("/api/stats").get_json()["data"]
    assert stats["total_queries"] == 3
    assert stats["successful_queries"] == 3
    assert stats["unique_cases"] == 2
    assert stats["today_queries"] == 3
    assert stats["success_rate"] == 100.0
    assert sum(day["count"] for day in stats["recent_activity"]) == 3


def test_unique_cases_does_not_collide_on_concatenation(client):
    # "FAO" + "12" + "2023" vs "FAO" + "1" + "22023"-style collisions in the old implementation
    post_case(client, {"case_type": "FAO", "case_number": "12", "filing_year": "2023"})
    post_case(client, {"case_type": "FAO", "case_number": "122", "filing_year": "2023"})
    assert client.get("/api/stats").get_json()["data"]["unique_cases"] == 2


def test_history_pagination(client, valid_payload):
    for n in range(1, 6):
        post_case(client, {**valid_payload, "case_number": str(n)})
    body = client.get("/api/query-history?page=2&per_page=2").get_json()
    assert body["pagination"] == {"page": 2, "per_page": 2, "total": 5, "pages": 3}
    assert [item["case_number"] for item in body["data"]] == ["3", "2"]  # newest first

    capped = client.get("/api/query-history?per_page=1000").get_json()
    assert capped["pagination"]["per_page"] == 100


@pytest.mark.parametrize("qs", ["per_page=0", "page=0", "page=abc", "per_page=-3"])
def test_history_invalid_pagination(client, qs):
    res = client.get(f"/api/query-history?{qs}")
    assert res.status_code == 400


def test_download_valid_document(client):
    res = client.get("/download/order_1234_2023_1.pdf")
    assert res.status_code == 200
    assert res.mimetype == "text/plain"
    assert "order_1234_2023_1.txt" in res.headers["Content-Disposition"]
    assert b"DEMONSTRATION DOCUMENT" in res.data


@pytest.mark.parametrize("name", ["evil.html", "a%20b.pdf", "..%2Fsecret.pdf", "x" * 120 + ".pdf"])
def test_download_rejects_bad_names(client, name):
    assert client.get(f"/download/{name}").status_code == 404


def test_unknown_route_and_method(client):
    assert client.get("/api/nope").get_json() == {"success": False, "error": "Endpoint not found"}
    assert client.get("/api/fetch-case").status_code == 405


def test_cors_disabled_by_default(client):
    res = client.get("/api/case-types", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in res.headers


def test_cors_allowlist(tmp_path):
    cfg = Config(database_path=str(tmp_path / "c.db"), cors_origins=["https://ok.example"], testing=True)
    client = create_app(cfg).test_client()
    res = client.get("/api/case-types", headers={"Origin": "https://ok.example"})
    assert res.headers["Access-Control-Allow-Origin"] == "https://ok.example"


def test_works_with_legacy_database(tmp_path, valid_payload):
    # Databases created by v1.0 had extra tables; the app must still start and use them.
    db = tmp_path / "legacy.db"
    with sqlite3.connect(db) as conn:
        conn.execute(
            """CREATE TABLE query_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, case_type TEXT NOT NULL,
            case_number TEXT NOT NULL, filing_year TEXT NOT NULL, query_timestamp TEXT NOT NULL,
            response_data TEXT, success BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"""
        )
        conn.execute("CREATE TABLE case_cache (id INTEGER PRIMARY KEY)")
    client = create_app(Config(database_path=str(db), testing=True)).test_client()
    assert post_case(client, valid_payload).status_code == 200
