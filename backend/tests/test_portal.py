"""Unit tests for the portal HTML/JSON parsers and the HTTP client."""

from pathlib import Path

import pytest
from fake_court import FORM_HTML

from portal import (
    CaptchaRejected,
    DelhiHighCourtPortal,
    PortalError,
    PortalSession,
    PortalUnavailable,
    parse_case_row,
    parse_form_page,
    parse_search_response,
)
from validation import CaseQuery

BASE = "https://delhihighcourt.nic.in"


def test_parse_form_page():
    form = parse_form_page(FORM_HTML.format(code="4807", token="tok123"))
    assert form.token == "tok123"
    assert form.case_types == ["CRL.A.", "W.P.(C)", "ARB. A. (COMM.)"]
    assert form.years == ["2026", "2025", "2023"]
    assert form.captcha is not None and (form.captcha.kind, form.captcha.value) == ("text", "4807")


def test_parse_form_page_without_text_captcha_falls_back_to_image():
    html = FORM_HTML.format(code="", token="t")
    assert parse_form_page(html).captcha is None


def test_parse_form_page_meta_token():
    html = FORM_HTML.format(code="1", token="x").replace('"_token"', '"other"')
    html = html.replace("<head>", '<head><meta name="csrf-token" content="meta-tok">')
    assert parse_form_page(html).token == "meta-tok"


@pytest.mark.parametrize(
    "html",
    [
        "<html>No token here</html>",
        '<script>"_token": "t"</script><select name="case_year"></select>',
    ],
)
def test_parse_form_page_layout_change(html):
    with pytest.raises(PortalError):
        parse_form_page(html)


def test_parse_case_row_full():
    row = {
        "ctype": "W.P.(C) - 1234 / 2023<br><font color='green'>[DISPOSED]</font><br>"
        "<a href='/app/case-type-status-details/abc'>Orders</a> <a href='javascript:void(0)'>x</a>",
        "pet": "ACME LTD<br>VS.<br>UNION OF INDIA",
        "orderdate": "NEXT DATE: 20/01/2027<br>Last Date: 14/11/2026<br>COURT NO: 31<br>Listed before bench",
    }
    case = parse_case_row(row, BASE)
    assert case == {
        "case_number": "W.P.(C) - 1234 / 2023",
        "status": "DISPOSED",
        "petitioner": "ACME LTD",
        "respondent": "UNION OF INDIA",
        "next_date": "20/01/2027",
        "last_date": "14/11/2026",
        "court_number": "31",
        "links": [{"label": "Orders", "url": f"{BASE}/app/case-type-status-details/abc"}],
        "details": ["Listed before bench"],
    }


def test_parse_case_row_sparse_and_hostile():
    case = parse_case_row({"ctype": "<script>alert(1)</script>FAO 1/2020", "pet": None}, BASE)
    assert case["case_number"] == "FAO 1/2020"
    assert case["petitioner"] == "" and case["respondent"] == ""
    assert case["links"] == []


def test_parse_case_row_versus_spellings():
    for sep in ("VS.", "Vs", "V.", "versus"):
        case = parse_case_row({"pet": f"A B<br>{sep}<br>C D"}, BASE)
        assert (case["petitioner"], case["respondent"]) == ("A B", "C D")


def test_parse_search_response_rejects_bad_payload():
    with pytest.raises(PortalError):
        parse_search_response({"error": "x"}, BASE)
    assert parse_search_response({"data": []}, BASE) == []


# HTTP client against the fake court -------------------------------------------------------


def test_client_case_types_cached(fake_court):
    court, url = fake_court
    portal = DelhiHighCourtPortal(base_url=url, timeout_seconds=5)
    assert portal.get_case_types() == ["CRL.A.", "W.P.(C)", "ARB. A. (COMM.)"]
    calls = len(court.sessions)
    portal.get_case_types()
    assert len(court.sessions) == calls  # served from cache
    assert portal.get_years() == ["2026", "2025", "2023"]


def test_client_full_search(fake_court):
    court, url = fake_court
    portal = DelhiHighCourtPortal(base_url=url, timeout_seconds=5)
    state = portal.start_session()
    assert state.captcha is not None
    matches = portal.search(state, CaseQuery("CRL.A.", "7", "2025"), state.captcha.value)
    assert matches[0]["status"] == "PENDING"
    assert matches[0]["respondent"] == "RAM KUMAR"
    assert court.search_calls == 1


def test_client_wrong_captcha(fake_court):
    _, url = fake_court
    portal = DelhiHighCourtPortal(base_url=url, timeout_seconds=5)
    state = portal.start_session()
    with pytest.raises(CaptchaRejected):
        portal.search(state, CaseQuery("CRL.A.", "7", "2025"), "nope")


def test_client_bad_token_is_session_expired(fake_court):
    _, url = fake_court
    portal = DelhiHighCourtPortal(base_url=url, timeout_seconds=5)
    state = portal.start_session()
    stale = PortalSession(token="stale", cookies=state.cookies)
    with pytest.raises(CaptchaRejected, match="expired"):
        portal.search(stale, CaseQuery("CRL.A.", "7", "2025"), "1234")


def test_client_server_error(fake_court):
    court, url = fake_court
    court.fail_with = 500
    with pytest.raises(PortalUnavailable):
        DelhiHighCourtPortal(base_url=url, timeout_seconds=5).start_session()


def test_client_unreachable():
    with pytest.raises(PortalUnavailable):
        DelhiHighCourtPortal(base_url="http://127.0.0.1:9", timeout_seconds=2).get_case_types()


def test_real_page_snapshot_if_available():
    """Optional: parse a saved copy of the live page (set by developers, not committed)."""
    snapshot = Path(__file__).parent / "fixtures" / "live_form.html"
    if not snapshot.exists():
        pytest.skip("no live snapshot saved")
    form = parse_form_page(snapshot.read_text(encoding="utf-8"))
    assert len(form.case_types) > 50 and form.token
