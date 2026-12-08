from datetime import datetime

import pytest

from validation import (
    CASE_TYPES,
    DOCUMENT_FILENAME_RE,
    ValidationError,
    case_type_options,
    parse_positive_int,
    validate_case_query,
)

NOW = datetime(2026, 6, 1)


def test_valid_query_is_normalised():
    q = validate_case_query({"case_type": "FAO", "case_number": " 42 ", "filing_year": 2024}, now=NOW)
    assert (q.case_type, q.case_number, q.filing_year) == ("FAO", "42", "2024")


@pytest.mark.parametrize("payload", [None, [], "x", 5])
def test_non_object_body_rejected(payload):
    with pytest.raises(ValidationError, match="JSON object"):
        validate_case_query(payload, now=NOW)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"case_type": "FAO", "case_number": "1"},
        {"case_type": "", "case_number": "1", "filing_year": "2024"},
        {"case_type": "FAO", "case_number": None, "filing_year": "2024"},
        {"case_type": "FAO", "case_number": True, "filing_year": "2024"},
        {"case_type": ["FAO"], "case_number": "1", "filing_year": "2024"},
    ],
)
def test_missing_or_wrongly_typed_fields(payload):
    with pytest.raises(ValidationError, match="required"):
        validate_case_query(payload, now=NOW)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("case_type", "<script>", "Invalid case type"),
        ("case_number", "12a", "only digits"),
        ("case_number", "-5", "only digits"),
        ("case_number", "١٢", "only digits"),  # non-ASCII digits
        ("case_number", "12345678901", "at most"),
        ("case_number", "0", "greater than zero"),
        ("filing_year", "1999", "between 2000 and 2026"),
        ("filing_year", "2027", "between 2000 and 2026"),
        ("filing_year", "20x4", "Invalid filing year"),
    ],
)
def test_invalid_fields(field, value, message):
    payload = {"case_type": "FAO", "case_number": "1", "filing_year": "2024", field: value}
    with pytest.raises(ValidationError, match=message):
        validate_case_query(payload, now=NOW)


def test_multiple_errors_are_all_reported():
    with pytest.raises(ValidationError) as exc:
        validate_case_query({"case_type": "BAD", "case_number": "x", "filing_year": "1"}, now=NOW)
    assert len(exc.value.errors) == 3


def test_boundary_years_accepted():
    for year in ("2000", "2026"):
        validate_case_query({"case_type": "FAO", "case_number": "1", "filing_year": year}, now=NOW)


def test_case_type_options_cover_all_types():
    options = case_type_options()
    assert [o["value"] for o in options] == list(CASE_TYPES)
    assert all(o["label"].startswith(o["value"]) for o in options)


@pytest.mark.parametrize(("raw", "expected"), [(None, 7), ("", 7), ("3", 3), ("500", 100)])
def test_parse_positive_int(raw, expected):
    assert parse_positive_int(raw, default=7, maximum=100) == expected


@pytest.mark.parametrize("raw", ["0", "-1", "abc", "1.5"])
def test_parse_positive_int_rejects(raw):
    with pytest.raises(ValidationError):
        parse_positive_int(raw, default=1)


@pytest.mark.parametrize(
    ("name", "ok"),
    [
        ("order_123_2024_1.pdf", True),
        ("interim_order_1_2024_2.pdf", True),
        ("../etc/passwd.pdf", False),
        ("x.txt", False),
        ("a b.pdf", False),
        (".pdf", False),
    ],
)
def test_document_filename_pattern(name, ok):
    assert bool(DOCUMENT_FILENAME_RE.fullmatch(name)) is ok
