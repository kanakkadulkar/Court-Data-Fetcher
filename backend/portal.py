"""
Client for the Delhi High Court case-status portal
(https://delhihighcourt.nic.in/app/get-case-type-status).

How the portal works (verified December 2026):

1. ``GET /app/get-case-type-status`` returns the search form. It sets session cookies
   (``hc_application_session``, ``XSRF-TOKEN``), embeds a CSRF token in its JavaScript,
   lists the valid case types and years, and shows a CAPTCHA code.
2. ``POST /app/validateCaptcha`` with ``_token`` and ``captchaInput`` marks the session as
   having passed the CAPTCHA.
3. ``GET /app/get-case-type-status`` as a DataTables AJAX request (``case_type``,
   ``case_number``, ``case_year`` + paging params) returns JSON rows with ``ctype``
   (case number, status, links), ``pet`` (parties) and ``orderdate`` (dates, court number).

The CAPTCHA is solved by the person using this app: we relay it to them and submit
what they type. This module never reads or solves the CAPTCHA on its own.
"""

from __future__ import annotations

import base64
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from validation import CaseQuery

logger = logging.getLogger(__name__)

SEARCH_PATH = "/app/get-case-type-status"
VALIDATE_CAPTCHA_PATH = "/app/validateCaptcha"
CAPTCHA_IMAGE_PATH = "/app/getCaptcha"
SOURCE_NAME = "delhi_high_court"

_TOKEN_RE = re.compile(r"""["']_token["']\s*:\s*["']([^"']+)["']""")
_META_TOKEN_RE = re.compile(r"""<meta[^>]+name=["']csrf-token["'][^>]+content=["']([^"']+)["']""", re.I)


class PortalError(Exception):
    """The portal returned something we couldn't use (layout change, server error)."""


class PortalUnavailable(PortalError):
    """The portal could not be reached (network error, timeout, 5xx)."""


class CaptchaRejected(PortalError):
    """The portal said the CAPTCHA answer was wrong."""


@dataclass
class Captcha:
    kind: str  # "text" (code shown as text, as on the portal) or "image" (data: URL)
    value: str

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "value": self.value}


@dataclass
class FormPage:
    token: str
    case_types: list[str]
    years: list[str]
    captcha: Captcha | None
    cookies: dict[str, str] = field(default_factory=dict)


@dataclass
class PortalSession:
    """State needed to finish a search after the user answers the CAPTCHA."""

    token: str
    cookies: dict[str, str]
    captcha: Captcha | None = None  # None once restored from storage


# ------------------------------------------------------------------------------------------
# Pure parsing helpers (unit-tested against fixtures)
# ------------------------------------------------------------------------------------------


def parse_form_page(html: str) -> FormPage:
    soup = BeautifulSoup(html, "html.parser")

    token_match = _TOKEN_RE.search(html) or _META_TOKEN_RE.search(html)
    if not token_match:
        raise PortalError("Could not find the CSRF token on the court's search page")

    def options(name: str) -> list[str]:
        select = soup.find("select", attrs={"name": name})
        if select is None:
            raise PortalError(f"Search form has no '{name}' field; the portal layout may have changed")
        return [
            str(opt.get("value", "")).strip()
            for opt in select.find_all("option")
            if str(opt.get("value", "")).strip()
        ]

    captcha: Captcha | None = None
    code_el = soup.find(id="captcha-code")
    if code_el is not None and code_el.get_text(strip=True):
        captcha = Captcha("text", code_el.get_text(strip=True))

    return FormPage(
        token=token_match.group(1),
        case_types=options("case_type"),
        years=options("case_year"),
        captcha=captcha,
    )


def _html_lines(fragment: Any) -> list[str]:
    """Split an HTML cell into trimmed text lines (on <br> and block elements)."""
    if fragment is None:
        return []
    soup = BeautifulSoup(str(fragment), "html.parser")
    for tag in soup.find_all(["script", "style"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    text = soup.get_text("\n")
    return [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]


def _links(fragment: Any, base_url: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(str(fragment or ""), "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("javascript:", "#")):
            continue
        url = urljoin(base_url + "/", href)
        if not url.startswith(("http://", "https://")):
            continue
        label = re.sub(r"\s+", " ", a.get_text(" ", strip=True)) or "View on court website"
        links.append({"label": label, "url": url})
    return links


_LABEL_RE = {
    "next_date": re.compile(r"next\s*date\s*:?\s*(.*)", re.I),
    "last_date": re.compile(r"last\s*date\s*:?\s*(.*)", re.I),
    "court_number": re.compile(r"court\s*no\.?\s*:?\s*(.*)", re.I),
}
_STATUS_RE = re.compile(r"\[\s*([A-Za-z][A-Za-z .-]*?)\s*\]")
_EMPTY_VALUES = {"", "na", "n/a", "-", "--"}


def _clean(value: str) -> str:
    return "" if value.strip().lower() in _EMPTY_VALUES else value.strip()


def parse_case_row(row: dict[str, Any], base_url: str) -> dict[str, Any]:
    """Normalise one DataTables row from the portal into our case shape."""
    ctype_lines = _html_lines(row.get("ctype"))
    status = ""
    case_lines = []
    for line in ctype_lines:
        m = _STATUS_RE.search(line)
        if m and not status:
            status = m.group(1).upper()
            rest = _STATUS_RE.sub("", line).strip()
            if rest:
                case_lines.append(rest)
        else:
            case_lines.append(line)

    party_text = " ".join(_html_lines(row.get("pet")))
    parts = re.split(r"\s+v(?:s|ersus)?\.?\s+", party_text, maxsplit=1, flags=re.I)
    petitioner = _clean(parts[0]) if parts else ""
    respondent = _clean(parts[1]) if len(parts) > 1 else ""

    dates: dict[str, str] = {"next_date": "", "last_date": "", "court_number": ""}
    date_lines = _html_lines(row.get("orderdate"))
    for line in date_lines:
        for key, pattern in _LABEL_RE.items():
            m = pattern.match(line)
            if m and not dates[key]:
                dates[key] = _clean(m.group(1))

    links = _links(row.get("ctype"), base_url) + _links(row.get("pet"), base_url)
    link_labels = {link["label"] for link in links}
    case_lines = [line for line in case_lines if line not in link_labels]

    return {
        "case_number": case_lines[0] if case_lines else "",
        "status": status,
        "petitioner": petitioner,
        "respondent": respondent,
        "next_date": dates["next_date"],
        "last_date": dates["last_date"],
        "court_number": dates["court_number"],
        "links": links,
        "details": [line for line in date_lines if not any(p.match(line) for p in _LABEL_RE.values())],
    }


def parse_search_response(payload: Any, base_url: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise PortalError("Unexpected search response from the court website")
    return [parse_case_row(row, base_url) for row in payload["data"] if isinstance(row, dict)]


# ------------------------------------------------------------------------------------------
# HTTP client
# ------------------------------------------------------------------------------------------


def _cookie_dict(session: requests.Session) -> dict[str, str]:
    return {k: v for k, v in session.cookies.get_dict().items() if v is not None}


class DelhiHighCourtPortal:
    name = SOURCE_NAME

    def __init__(
        self,
        base_url: str = "https://delhihighcourt.nic.in",
        timeout_seconds: float = 15.0,
        user_agent: str = "CourtDataFetcher/1.2",
        case_types_ttl_seconds: float = 6 * 3600,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout_seconds
        self.user_agent = user_agent
        self.case_types_ttl = case_types_ttl_seconds
        self._form_cache: tuple[float, FormPage] | None = None
        self._lock = threading.Lock()

    @property
    def search_url(self) -> str:
        return self.base_url + SEARCH_PATH

    def _session(self, cookies: dict[str, str] | None = None) -> requests.Session:
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": self.user_agent,
                "Accept-Language": "en-IN,en;q=0.9",
            }
        )
        if cookies:
            session.cookies.update(cookies)
        return session

    def _request(self, session: requests.Session, method: str, url: str, **kwargs: Any) -> requests.Response:
        try:
            response = session.request(method, url, timeout=self.timeout, **kwargs)
        except requests.RequestException as exc:
            logger.warning("Court portal request failed: %s %s: %s", method, url, exc)
            raise PortalUnavailable("The court website could not be reached. Try again shortly.") from exc
        if response.status_code >= 500:
            logger.warning("Court portal returned %s for %s %s", response.status_code, method, url)
            raise PortalUnavailable(f"The court website returned an error (HTTP {response.status_code}).")
        return response

    def _load_form(self, session: requests.Session) -> FormPage:
        response = self._request(session, "GET", self.search_url, headers={"Accept": "text/html"})
        if response.status_code != 200:
            raise PortalError(f"The court's search page returned HTTP {response.status_code}")
        form = parse_form_page(response.text)
        form.cookies = _cookie_dict(session)
        return form

    # Case types -----------------------------------------------------------------------
    def get_case_types(self) -> list[str]:
        with self._lock:
            if self._form_cache and time.monotonic() - self._form_cache[0] < self.case_types_ttl:
                return self._form_cache[1].case_types
        form = self._load_form(self._session())
        if not form.case_types:
            raise PortalError("The court's search page listed no case types")
        with self._lock:
            self._form_cache = (time.monotonic(), form)
        return form.case_types

    def get_years(self) -> list[str]:
        self.get_case_types()
        assert self._form_cache is not None
        return self._form_cache[1].years

    # Search ---------------------------------------------------------------------------
    def start_session(self) -> PortalSession:
        session = self._session()
        form = self._load_form(session)
        with self._lock:
            self._form_cache = (time.monotonic(), form)

        captcha = form.captcha
        if captcha is None:
            # Image CAPTCHA variant: fetch it with the same session so it matches.
            image = self._request(session, "GET", self.base_url + CAPTCHA_IMAGE_PATH)
            ctype = image.headers.get("Content-Type", "")
            if image.status_code != 200 or not ctype.startswith("image/"):
                raise PortalError("Could not load the CAPTCHA from the court website")
            data = base64.b64encode(image.content).decode("ascii")
            captcha = Captcha("image", f"data:{ctype.split(';')[0]};base64,{data}")

        return PortalSession(token=form.token, cookies=_cookie_dict(session), captcha=captcha)

    def search(self, state: PortalSession, query: CaseQuery, captcha_answer: str) -> list[dict[str, Any]]:
        session = self._session(state.cookies)
        ajax_headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": self.search_url,
        }

        check = self._request(
            session,
            "POST",
            self.base_url + VALIDATE_CAPTCHA_PATH,
            data={"_token": state.token, "captchaInput": captcha_answer},
            headers=ajax_headers,
        )
        if check.status_code == 419:
            raise CaptchaRejected("The court website session expired. Please enter the new CAPTCHA.")
        try:
            verdict = check.json()
        except ValueError as exc:
            raise PortalError("Unexpected CAPTCHA response from the court website") from exc
        if not (isinstance(verdict, dict) and verdict.get("success") is True):
            raise CaptchaRejected("The CAPTCHA was incorrect. Please try the new one.")

        params = {
            "draw": "1",
            "start": "0",
            "length": "50",
            "search[value]": "",
            "search[regex]": "false",
            "case_type": query.case_type,
            "case_number": query.case_number,
            "case_year": query.filing_year,
        }
        for i, col in enumerate(["DT_RowIndex", "ctype", "pet", "orderdate"]):
            params[f"columns[{i}][data]"] = col
            params[f"columns[{i}][name]"] = col
            params[f"columns[{i}][searchable]"] = "true"
            params[f"columns[{i}][orderable]"] = "false" if i == 0 else "true"
        result = self._request(session, "GET", self.search_url, params=params, headers=ajax_headers)
        if result.status_code != 200:
            raise PortalError(f"The court's search returned HTTP {result.status_code}")
        try:
            payload = result.json()
        except ValueError as exc:
            raise PortalError("The court's search did not return data; the portal may have changed") from exc
        return parse_search_response(payload, self.base_url)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
