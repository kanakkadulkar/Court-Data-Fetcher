"""End-to-end API tests: Flask app -> real portal client -> fake court over HTTP -> SQLite."""

import sqlite3

import pytest

from app import create_app
from config import Config


def test_index_serves_dashboard_with_security_headers(client):
    res = client.get("/")
    assert res.status_code == 200
    assert b"Court Data Fetcher" in res.data
    assert b"/static/app.js" in res.data
    assert "script-src 'self'" in res.headers["Content-Security-Policy"]
    assert res.headers["X-Content-Type-Options"] == "nosniff"


def test_static_assets_served(client):
    for name in ("app.js", "styles.css", "theme.js"):
        assert client.get(f"/static/{name}").status_code == 200


def test_health_reports_real_source(client, fake_court):
    _, url = fake_court
    body = client.get("/health").get_json()
    assert body["status"] == "healthy"
    assert body["source"] == "delhi_high_court"
    assert body["source_url"] == f"{url}/app/get-case-type-status"


def test_case_types_come_from_portal(client):
    body = client.get("/api/case-types").get_json()
    assert body["success"] is True
    assert [t["value"] for t in body["data"]] == ["CRL.A.", "W.P.(C)", "ARB. A. (COMM.)"]
    assert client.get("/api/case-types").headers["Cache-Control"] == "no-store"


def test_case_types_surface_portal_outage(client, fake_court):
    court, _ = fake_court
    court.fail_with = 503
    res = client.get("/api/case-types")
    assert res.status_code == 502
    assert res.get_json()["code"] == "portal_unavailable"


def test_search_session_returns_captcha(client):
    body = client.post("/api/search-session").get_json()
    assert body["success"] is True
    assert body["captcha"]["kind"] == "text"
    assert body["captcha"]["value"].isdigit()
    assert len(body["session_id"]) >= 16
    assert body["expires_in"] == 300


def test_full_search_saves_and_logs(client, search, valid_payload):
    res = search(valid_payload)
    assert res.status_code == 200, res.get_json()
    body = res.get_json()
    assert body["source"] == "delhi_high_court"
    match = body["data"]["matches"][0]
    assert match["case_number"] == "W.P.(C) - 1234 / 2023"
    assert match["status"] == "DISPOSED"
    assert match["petitioner"] == "ACME INDUSTRIES LTD"
    assert match["respondent"] == "UNION OF INDIA & ORS."
    assert match["last_date"] == "14/11/2026"
    assert match["next_date"] == ""
    assert match["court_number"] == "31"
    assert match["links"][0]["label"] == "Orders"
    assert match["links"][0]["url"].endswith("/app/case-type-status-details/abc")

    # Persisted: readable without another CAPTCHA, and flagged in history.
    saved = client.get("/api/cases", query_string=valid_payload).get_json()
    assert saved["saved"] is True
    assert saved["data"]["matches"] == body["data"]["matches"]
    history = client.get("/api/query-history").get_json()
    assert history["data"][0]["success"] is True
    assert history["data"][0]["saved"] is True


def test_wrong_captcha_is_rejected_and_not_logged(client, search, valid_payload):
    res = search(valid_payload, answer="0000")
    assert res.status_code == 422
    assert res.get_json()["code"] == "captcha_invalid"
    assert client.get("/api/query-history").get_json()["pagination"]["total"] == 0


def test_captcha_session_is_single_use(client, valid_payload):
    session = client.post("/api/search-session").get_json()
    body = {**valid_payload, "session_id": session["session_id"], "captcha": session["captcha"]["value"]}
    assert client.post("/api/fetch-case", json=body).status_code == 200
    again = client.post("/api/fetch-case", json=body)
    assert again.status_code == 410
    assert again.get_json()["code"] == "captcha_expired"


def test_unknown_session_is_expired(client, valid_payload):
    res = client.post("/api/fetch-case", json={**valid_payload, "session_id": "x" * 32, "captcha": "1234"})
    assert res.status_code == 410


def test_not_found_is_logged_as_failure(client, search):
    res = search({"case_type": "CRL.A.", "case_number": "999", "filing_year": "2025"})
    assert res.status_code == 404
    assert res.get_json()["code"] == "not_found"
    item = client.get("/api/query-history").get_json()["data"][0]
    assert item["success"] is False
    assert item["saved"] is False
    assert "No case found" in item["error"]


def test_portal_outage_during_search(client, fake_court, valid_payload):
    court, _ = fake_court
    session = client.post("/api/search-session").get_json()
    court.fail_with = 503
    res = client.post(
        "/api/fetch-case",
        json={**valid_payload, "session_id": session["session_id"], "captcha": session["captcha"]["value"]},
    )
    # validateCaptcha still works on the fake, but the search GET fails with 503.
    assert res.status_code == 502
    assert res.get_json()["code"] == "portal_unavailable"


def test_unreachable_portal(tmp_path):
    cfg = Config(database_path=str(tmp_path / "db.sqlite"), court_base_url="http://127.0.0.1:9", testing=True)
    client = create_app(cfg).test_client()
    res = client.post("/api/search-session")
    assert res.status_code == 502
    assert "could not be reached" in res.get_json()["error"]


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


def test_case_type_must_exist_on_portal(client, search, valid_payload):
    res = search({**valid_payload, "case_type": "FAO"})
    assert res.status_code == 400
    assert res.get_json()["error"] == "Invalid case type"


def test_missing_captcha_fields(client, valid_payload):
    res = client.post("/api/fetch-case", json=valid_payload)
    assert res.status_code == 400
    assert "CAPTCHA" in res.get_json()["error"]


def test_request_too_large(client):
    res = client.post("/api/fetch-case", data="x" * 20000, content_type="application/json")
    assert res.status_code == 413


def test_saved_case_lookup_and_delete(client, search, valid_payload):
    assert client.get("/api/cases", query_string=valid_payload).status_code == 404
    search(valid_payload)
    assert client.get("/api/cases", query_string=valid_payload).status_code == 200
    assert client.delete("/api/cases", query_string=valid_payload).status_code == 200
    assert client.get("/api/cases", query_string=valid_payload).status_code == 404
    assert client.delete("/api/cases", query_string=valid_payload).status_code == 404
    assert client.get("/api/cases", query_string={"case_type": "<x>"}).status_code == 400


def test_history_delete_and_clear(client, search, valid_payload):
    search(valid_payload)
    search({"case_type": "CRL.A.", "case_number": "7", "filing_year": "2025"})
    items = client.get("/api/query-history").get_json()["data"]
    assert len(items) == 2

    assert client.delete(f"/api/query-history/{items[0]['id']}").status_code == 200
    assert client.delete(f"/api/query-history/{items[0]['id']}").status_code == 404
    assert client.get("/api/query-history").get_json()["pagination"]["total"] == 1

    cleared = client.delete("/api/query-history").get_json()
    assert cleared == {"success": True, "deleted": 1}
    assert client.get("/api/query-history").get_json()["data"] == []


def test_stats(client, search, valid_payload):
    empty = client.get("/api/stats").get_json()["data"]
    assert empty["total_queries"] == 0 and empty["success_rate"] == 0 and empty["saved_cases"] == 0

    search(valid_payload)
    search(valid_payload)
    search({"case_type": "CRL.A.", "case_number": "999", "filing_year": "2025"})
    stats = client.get("/api/stats").get_json()["data"]
    assert stats["total_queries"] == 3
    assert stats["successful_queries"] == 2
    assert stats["failed_queries"] == 1
    assert stats["unique_cases"] == 2
    assert stats["saved_cases"] == 1
    assert stats["today_queries"] == 3
    assert stats["success_rate"] == pytest.approx(66.67)


def test_history_pagination(client, search):
    for _ in range(5):
        search({"case_type": "CRL.A.", "case_number": "7", "filing_year": "2025"})
    body = client.get("/api/query-history?page=2&per_page=2").get_json()
    assert body["pagination"] == {"page": 2, "per_page": 2, "total": 5, "pages": 3}
    assert client.get("/api/query-history?per_page=1000").get_json()["pagination"]["per_page"] == 100


@pytest.mark.parametrize("qs", ["per_page=0", "page=0", "page=abc", "per_page=-3"])
def test_history_invalid_pagination(client, qs):
    assert client.get(f"/api/query-history?{qs}").status_code == 400


def test_mock_download_route_removed(client):
    assert client.get("/download/order_1_2023_1.pdf").status_code == 404


def test_unknown_route_and_method(client):
    assert client.get("/api/nope").get_json() == {"success": False, "error": "Endpoint not found"}
    assert client.get("/api/fetch-case").status_code == 405


def test_cors_disabled_by_default(client):
    res = client.get("/api/stats", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in res.headers


def test_cors_allowlist(tmp_path, fake_court):
    _, url = fake_court
    cfg = Config(
        database_path=str(tmp_path / "c.db"),
        court_base_url=url,
        cors_origins=["https://ok.example"],
        testing=True,
    )
    client = create_app(cfg).test_client()
    res = client.get("/api/stats", headers={"Origin": "https://ok.example"})
    assert res.headers["Access-Control-Allow-Origin"] == "https://ok.example"


def test_upgrades_legacy_database(tmp_path, fake_court, valid_payload):
    """A v1.0 database (query_logs + unused tables) is migrated in place on startup."""
    _, url = fake_court
    db = tmp_path / "legacy.db"
    with sqlite3.connect(db) as conn:
        conn.execute(
            """CREATE TABLE query_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, case_type TEXT NOT NULL,
            case_number TEXT NOT NULL, filing_year TEXT NOT NULL, query_timestamp TEXT NOT NULL,
            response_data TEXT, success BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"""
        )
        conn.execute(
            "INSERT INTO query_logs (case_type, case_number, filing_year, query_timestamp,"
            " response_data, success) VALUES ('FAO', '1', '2024', '2025-01-01T00:00:00', '{}', 1)"
        )
        conn.execute("CREATE TABLE case_cache (id INTEGER PRIMARY KEY)")
    client = create_app(Config(database_path=str(db), court_base_url=url, testing=True)).test_client()
    history = client.get("/api/query-history").get_json()["data"]
    assert history[0]["case_type"] == "FAO" and history[0]["saved"] is False


# Production settings ---------------------------------------------------------------
def test_basic_auth_protects_everything_but_health(make_client, config):
    import base64
    from dataclasses import replace

    client = make_client(replace(config, basic_auth_username="admin", basic_auth_password="s3cret-pass-123"))
    assert client.get("/health").status_code == 200

    for path in ("/", "/api/stats", "/api/query-history"):
        resp = client.get(path)
        assert resp.status_code == 401
        assert resp.headers["WWW-Authenticate"].startswith("Basic ")

    def auth(user: str, password: str) -> dict[str, str]:
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        return {"Authorization": f"Basic {token}"}

    assert client.get("/api/stats", headers=auth("admin", "wrong-password")).status_code == 401
    assert client.get("/api/stats", headers=auth("other", "s3cret-pass-123")).status_code == 401
    assert client.get("/api/stats", headers=auth("admin", "s3cret-pass-123")).status_code == 200
    assert client.get("/", headers=auth("admin", "s3cret-pass-123")).status_code == 200


def test_auth_is_off_by_default(client):
    assert client.get("/api/stats").status_code == 200


def test_hsts_only_behind_trusted_https_proxy(make_client, config, client):
    from dataclasses import replace

    forwarded = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.9"}
    # Without TRUSTED_PROXIES the forwarded headers are ignored (they could be spoofed).
    assert "Strict-Transport-Security" not in client.get("/health", headers=forwarded).headers

    proxied = make_client(replace(config, trusted_proxies=1))
    assert "Strict-Transport-Security" in proxied.get("/health", headers=forwarded).headers
    assert "Strict-Transport-Security" not in proxied.get("/health").headers


# Serverless behaviour ---------------------------------------------------------------
def test_captcha_session_works_on_another_instance(make_client, config, valid_payload):
    """Serverless: the CAPTCHA may be shown by one instance and answered on another."""
    first, second = make_client(), make_client()
    session = first.post("/api/search-session").get_json()
    res = second.post(
        "/api/fetch-case",
        json={**valid_payload, "session_id": session["session_id"], "captcha": session["captcha"]["value"]},
    )
    assert res.status_code == 200, res.get_json()


def test_tampered_or_foreign_session_token_is_rejected(make_client, config, tmp_path, valid_payload):
    from dataclasses import replace

    client = make_client()
    session = client.post("/api/search-session").get_json()
    token = session["session_id"]
    tampered = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    body = {**valid_payload, "captcha": session["captcha"]["value"]}
    assert client.post("/api/fetch-case", json={**body, "session_id": tampered}).status_code == 410

    # A deployment with a different key (different database, no SECRET_KEY) can't use it.
    other = make_client(replace(config, database_path=str(tmp_path / "other.db")))
    assert other.post("/api/fetch-case", json={**body, "session_id": token}).status_code == 410


def test_captcha_session_expires(make_client, config, valid_payload, monkeypatch):
    import itsdangerous.timed

    client = make_client()
    session = client.post("/api/search-session").get_json()
    real_time = itsdangerous.timed.time.time
    monkeypatch.setattr(itsdangerous.timed.time, "time", lambda: real_time() + 10_000)
    res = client.post(
        "/api/fetch-case",
        json={**valid_payload, "session_id": session["session_id"], "captcha": session["captcha"]["value"]},
    )
    assert res.status_code == 410


def test_secret_key_env_is_used(make_client, config, tmp_path, valid_payload):
    from dataclasses import replace

    key = "k" * 40
    a = make_client(replace(config, secret_key=key))
    b = make_client(replace(config, secret_key=key, database_path=str(tmp_path / "b.db")))
    session = a.post("/api/search-session").get_json()
    res = b.post(
        "/api/fetch-case",
        json={**valid_payload, "session_id": session["session_id"], "captcha": session["captcha"]["value"]},
    )
    assert res.status_code == 200


def test_vercel_without_password_is_locked(make_client, config):
    from dataclasses import replace

    locked = make_client(replace(config, on_vercel=True, testing=False))
    health = locked.get("/health")
    assert health.status_code == 200
    assert health.get_json()["database_backend"] == "sqlite"
    assert health.get_json()["persistent_storage"] is False
    res = locked.get("/api/stats")
    assert res.status_code == 503
    assert res.get_json()["code"] == "not_configured"
    assert locked.get("/").status_code == 503

    public = make_client(replace(config, on_vercel=True, allow_public_access=True))
    assert public.get("/api/stats").status_code == 200


def test_full_flow_on_postgres(make_client, config, postgres_url, valid_payload):
    from dataclasses import replace

    client = make_client(replace(config, database_url=postgres_url))
    session = client.post("/api/search-session").get_json()
    body = {**valid_payload, "session_id": session["session_id"], "captcha": session["captcha"]["value"]}
    assert client.post("/api/fetch-case", json=body).status_code == 200
    assert client.post("/api/fetch-case", json=body).status_code == 410  # single use

    saved = client.get("/api/cases", query_string=valid_payload).get_json()
    assert saved["saved"] is True
    history = client.get("/api/query-history").get_json()
    assert history["pagination"]["total"] == 1
    assert history["data"][0]["saved"] is True
    stats = client.get("/api/stats").get_json()["data"]
    assert stats["total_queries"] == 1 and stats["saved_cases"] == 1
    health = client.get("/health").get_json()
    assert health["database"] == "ok"
    assert health["database_backend"] == "postgresql"
    assert health["persistent_storage"] is True
