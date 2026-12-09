from datetime import datetime

import pytest

from validation import (
    ValidationError,
    parse_positive_int,
    validate_captcha_fields,
    validate_case_query,
)

NOW = datetime(2026, 6, 1)
TYPES = ["FAO", "W.P.(C)", "ARB. A. (COMM.)"]


def test_valid_query_is_normalised():
    q = validate_case_query({"case_type": "FAO", "case_number": " 42 ", "filing_year": 2024}, TYPES, NOW)
    assert (q.case_type, q.case_number, q.filing_year) == ("FAO", "42", "2024")


def test_portal_case_types_with_spaces_and_parens():
    validate_case_query(
        {"case_type": "ARB. A. (COMM.)", "case_number": "1", "filing_year": "2020"}, TYPES, NOW
    )


def test_shape_only_validation_when_types_unknown():
    validate_case_query({"case_type": "ANY.TYPE", "case_number": "1", "filing_year": "2020"}, None, NOW)
    with pytest.raises(ValidationError, match="Invalid case type"):
        validate_case_query({"case_type": "<script>", "case_number": "1", "filing_year": "2020"}, None, NOW)


@pytest.mark.parametrize("payload", [None, [], "x", 5])
def test_non_object_body_rejected(payload):
    with pytest.raises(ValidationError, match="JSON object"):
        validate_case_query(payload, TYPES, NOW)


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
        validate_case_query(payload, TYPES, NOW)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("case_type", "CRL.A", "Invalid case type"),
        ("case_number", "12a", "only digits"),
        ("case_number", "١٢", "only digits"),
        ("case_number", "12345678901", "at most"),
        ("case_number", "0", "greater than zero"),
        ("filing_year", "1949", "between 1950 and 2026"),
        ("filing_year", "2027", "between 1950 and 2026"),
        ("filing_year", "20x4", "Invalid filing year"),
    ],
)
def test_invalid_fields(field, value, message):
    payload = {"case_type": "FAO", "case_number": "1", "filing_year": "2024", field: value}
    with pytest.raises(ValidationError, match=message):
        validate_case_query(payload, TYPES, NOW)


def test_multiple_errors_are_all_reported():
    with pytest.raises(ValidationError) as exc:
        validate_case_query({"case_type": "BAD", "case_number": "x", "filing_year": "1"}, TYPES, NOW)
    assert len(exc.value.errors) == 3


@pytest.mark.parametrize(
    ("payload", "ok"),
    [
        ({"session_id": "a" * 32, "captcha": "4807"}, True),
        ({"session_id": "a" * 32, "captcha": "AB12"}, True),
        ({"session_id": "short", "captcha": "4807"}, False),
        ({"session_id": "a" * 32, "captcha": ""}, False),
        ({"session_id": "a" * 32, "captcha": "48 07"}, False),
        ({"session_id": "a" * 32, "captcha": "1" * 13}, False),
        ({"captcha": "4807"}, False),
    ],
)
def test_validate_captcha_fields(payload, ok):
    if ok:
        assert validate_captcha_fields(payload) == (payload["session_id"], payload["captcha"])
    else:
        with pytest.raises(ValidationError):
            validate_captcha_fields(payload)


@pytest.mark.parametrize(("raw", "expected"), [(None, 7), ("", 7), ("3", 3), ("500", 100)])
def test_parse_positive_int(raw, expected):
    assert parse_positive_int(raw, default=7, maximum=100) == expected


@pytest.mark.parametrize("raw", ["0", "-1", "abc", "1.5"])
def test_parse_positive_int_rejects(raw):
    with pytest.raises(ValidationError):
        parse_positive_int(raw, default=1)
