from datetime import datetime

from scraper import LiveCaseSource, MockCaseSource, build_case_source, parse_case_details
from validation import DOCUMENT_FILENAME_RE, CaseQuery

QUERY = CaseQuery("W.P.(C)", "1234", "2023")


def test_mock_is_deterministic_per_case():
    source = MockCaseSource()
    now = datetime(2026, 6, 1)
    assert source.build_case(QUERY, now=now) == source.build_case(QUERY, now=now)
    other = source.build_case(CaseQuery("FAO", "1", "2020"), now=now)
    assert other["case_number"] == "FAO 1/2020"


def test_mock_fetch_shape():
    result = MockCaseSource().fetch(QUERY)
    assert result["success"] is True
    assert result["source"] == "mock_data"
    data = result["data"]
    assert data["case_number"] == "W.P.(C) 1234/2023"
    assert data["case_type_full"] == "Writ Petition (Civil)"
    assert {"petitioner", "respondent"} <= set(data["parties"])
    assert 1 <= len(data["orders"]) <= 4
    assert data["case_history"][0]["event"] == "Case filed and registered"


def test_mock_dates_never_in_future_for_current_year():
    now = datetime(2026, 2, 10)
    for n in range(1, 60):
        data = MockCaseSource().build_case(CaseQuery("FAO", str(n), "2026"), now=now)
        filing = datetime.strptime(data["filing_date"], "%d/%m/%Y")
        assert datetime(2026, 1, 1) <= filing <= now
        for event in data["case_history"]:
            assert datetime.strptime(event["date"], "%d/%m/%Y") <= now
        for order in data["orders"]:
            assert datetime.strptime(order["date"], "%d/%m/%Y") <= now


def test_mock_pdf_links_match_download_route():
    for n in range(1, 30):
        data = MockCaseSource().build_case(CaseQuery("FAO", str(n), "2022"))
        for order in data["orders"]:
            assert order["pdf_link"].startswith("/download/")
            filename = order["pdf_link"].removeprefix("/download/")
            assert DOCUMENT_FILENAME_RE.fullmatch(filename)
            assert filename.startswith(order["type"].lower().replace(" ", "_"))


def test_build_case_source_modes():
    assert isinstance(build_case_source("mock"), MockCaseSource)
    assert isinstance(build_case_source("live"), LiveCaseSource)


RESULTS_HTML = """
<table>
  <tr><td>Petitioner :</td><td>ACME Ltd</td></tr>
  <tr><td>Respondent</td><td>Union of India</td></tr>
  <tr><td>Status</td><td>Pending</td></tr>
  <tr><td>Next Date</td><td>01/02/2027</td></tr>
</table>
<a href="/orders/123.pdf">Order dated 01.01.2026</a>
<a href="/about">About</a>
"""


def test_parse_case_details_extracts_fields():
    data = parse_case_details(RESULTS_HTML, QUERY, base_url="https://example.test/case/")
    assert data is not None
    assert data["parties"] == {"petitioner": "ACME Ltd", "respondent": "Union of India"}
    assert data["status"] == "Pending"
    assert data["next_hearing"] == "01/02/2027"
    assert data["judge"] == "N/A"
    assert [o["pdf_link"] for o in data["orders"]] == ["https://example.test/orders/123.pdf"]


def test_parse_case_details_returns_none_when_no_case():
    assert parse_case_details("<html><body>No record found</body></html>", QUERY) is None
