"""Case types and input validation shared by the API and the scraper."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

MIN_FILING_YEAR = 2000
MAX_CASE_NUMBER_LENGTH = 10

# value -> full description
CASE_TYPES: dict[str, str] = {
    "CRL.A": "Criminal Appeal",
    "CRL.M.C": "Criminal Miscellaneous",
    "W.P.(C)": "Writ Petition (Civil)",
    "W.P.(CRL)": "Writ Petition (Criminal)",
    "C.M.": "Civil Miscellaneous",
    "FAO": "First Appeal from Order",
    "RFA": "Regular First Appeal",
    "CS(OS)": "Civil Suit (Original Side)",
    "CS(COMM)": "Commercial Suit",
    "CONT.CAS(C)": "Contempt Case (Civil)",
    "ARB.P.": "Arbitration Petition",
    "I.A.": "Interlocutory Application",
    "CRL.REV.P.": "Criminal Revision Petition",
    "BAIL APPLN.": "Bail Application",
    "MAT.APP.": "Matrimonial Appeal",
    "EFA": "Execution First Appeal",
    "LPA": "Letters Patent Appeal",
}

# Filenames for mock documents: letters, digits, underscore, dash, dot; must end in .pdf
DOCUMENT_FILENAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,100}\.pdf$")


def case_type_options() -> list[dict[str, str]]:
    return [{"value": value, "label": f"{value} ({desc})"} for value, desc in CASE_TYPES.items()]


def describe_case_type(case_type: str) -> str:
    return CASE_TYPES.get(case_type, case_type)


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
    if value is None:
        return ""
    if isinstance(value, bool):  # bool is an int subclass; reject explicitly
        return ""
    if isinstance(value, (int, str)):
        return str(value).strip()
    return ""


def validate_case_query(payload: Any, now: datetime | None = None) -> CaseQuery:
    """Validate a fetch-case request body. Raises ValidationError listing every problem."""
    if not isinstance(payload, dict):
        raise ValidationError(["Request body must be a JSON object"])

    case_type = _as_clean_str(payload.get("case_type"))
    case_number = _as_clean_str(payload.get("case_number"))
    filing_year = _as_clean_str(payload.get("filing_year"))

    if not (case_type and case_number and filing_year):
        raise ValidationError(["All fields are required: case_type, case_number, filing_year"])

    errors: list[str] = []
    current_year = (now or datetime.now()).year

    if case_type not in CASE_TYPES:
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
