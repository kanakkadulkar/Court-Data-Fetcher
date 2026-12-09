"""Request validation shared by the API routes.

Case types are not hardcoded: the authoritative list comes from the court portal
(see ``portal.DelhiHighCourtPortal.get_case_types``) and is passed in as ``allowed_types``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

MIN_FILING_YEAR = 1950
MAX_CASE_NUMBER_LENGTH = 10
MAX_CAPTCHA_LENGTH = 12

# Shape check used before the portal's list is available, and as a safety net.
CASE_TYPE_RE = re.compile(r"^[A-Za-z0-9 .()\-&/,]{1,40}$")
# Signed tokens (itsdangerous, URL-safe base64 plus "." separators) carrying the court session.
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_\-.]{16,8192}$")


@dataclass(frozen=True)
class CaseQuery:
    case_type: str
    case_number: str
    filing_year: str


class ValidationError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


def _as_clean_str(value: Any) -> str:
    if value is None or isinstance(value, bool):  # bool is an int subclass; reject explicitly
        return ""
    if isinstance(value, (int, str)):
        return str(value).strip()
    return ""


def validate_case_query(
    payload: Any, allowed_types: list[str] | None = None, now: datetime | None = None
) -> CaseQuery:
    """Validate case_type / case_number / filing_year. Raises ValidationError listing every problem."""
    if not isinstance(payload, dict):
        raise ValidationError(["Request body must be a JSON object"])

    case_type = _as_clean_str(payload.get("case_type"))
    case_number = _as_clean_str(payload.get("case_number"))
    filing_year = _as_clean_str(payload.get("filing_year"))

    if not (case_type and case_number and filing_year):
        raise ValidationError(["All fields are required: case_type, case_number, filing_year"])

    errors: list[str] = []
    current_year = (now or datetime.now()).year

    if not CASE_TYPE_RE.fullmatch(case_type) or (
        allowed_types is not None and case_type not in allowed_types
    ):
        errors.append("Invalid case type")

    if not case_number.isascii() or not case_number.isdigit():
        errors.append("Case number must contain only digits")
    elif len(case_number) > MAX_CASE_NUMBER_LENGTH:
        errors.append(f"Case number must be at most {MAX_CASE_NUMBER_LENGTH} digits")
    elif int(case_number) == 0:
        errors.append("Case number must be greater than zero")

    if not filing_year.isascii() or not filing_year.isdigit():
        errors.append("Invalid filing year")
    elif not MIN_FILING_YEAR <= int(filing_year) <= current_year:
        errors.append(f"Filing year must be between {MIN_FILING_YEAR} and {current_year}")

    if errors:
        raise ValidationError(errors)

    return CaseQuery(case_type=case_type, case_number=case_number, filing_year=filing_year)


def validate_captcha_fields(payload: dict[str, Any]) -> tuple[str, str]:
    """Return (session_id, captcha_answer) or raise ValidationError."""
    session_id = _as_clean_str(payload.get("session_id"))
    answer = _as_clean_str(payload.get("captcha"))
    errors = []
    if not SESSION_ID_RE.fullmatch(session_id):
        errors.append("CAPTCHA session is missing or invalid; load a new CAPTCHA")
    if not answer:
        errors.append("Enter the CAPTCHA code")
    elif len(answer) > MAX_CAPTCHA_LENGTH or not answer.isalnum():
        errors.append("CAPTCHA code looks invalid")
    if errors:
        raise ValidationError(errors)
    return session_id, answer


def parse_positive_int(raw: str | None, default: int, maximum: int | None = None) -> int:
    """Parse a query-string integer, raising ValidationError if it isn't a positive int."""
    if raw is None or raw == "":
        return default
    if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
        raise ValidationError([f"Expected a positive integer, got {raw!r}"])
    value = int(raw)
    if maximum is not None:
        value = min(value, maximum)
    return value
