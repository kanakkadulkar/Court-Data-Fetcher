"""
Case data sources for the Delhi High Court.

Two backends are provided:

* ``MockCaseSource`` (default) - generates realistic, *deterministic* demo data per case so the
  app works offline and never hits the court portal.
* ``LiveCaseSource`` (experimental) - drives a headless Chrome via Selenium and attempts to solve
  the CAPTCHA with Tesseract OCR. The court portal changes its markup and CAPTCHA regularly, so
  this backend fails safely (returns ``success: False``) rather than returning fabricated data.
  It requires the optional dependencies in ``requirements-scraper.txt``, Google Chrome and the
  ``tesseract`` binary.
"""

from __future__ import annotations

import hashlib
import logging
import random
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urljoin

from validation import CaseQuery, describe_case_type

logger = logging.getLogger(__name__)

BASE_URL = "https://delhihighcourt.nic.in"
CASE_STATUS_URL = f"{BASE_URL}/case_status.asp"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


class CaseSource(Protocol):
    name: str

    def fetch(self, query: CaseQuery) -> dict[str, Any]: ...


def _result(success: bool, source: str, **kwargs: Any) -> dict[str, Any]:
    return {
        "success": success,
        "source": source,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **kwargs,
    }


# --------------------------------------------------------------------------------------------
# Mock source
# --------------------------------------------------------------------------------------------

PETITIONERS = [
    "Rajesh Kumar Singh",
    "Priya Sharma",
    "Amit Patel",
    "Sunita Gupta",
    "Vikas Agarwal",
    "Neha Verma",
    "Suresh Yadav",
    "Kavita Singh",
]
RESPONDENTS = [
    "State of Delhi",
    "Union of India",
    "Delhi Development Authority",
    "Municipal Corporation of Delhi",
    "Delhi Police",
    "Income Tax Department",
    "Central Bureau of Investigation",
    "Enforcement Directorate",
]
JUDGES = [
    "Hon'ble Mr. Justice A. Sharma",
    "Hon'ble Ms. Justice B. Mehta",
    "Hon'ble Mr. Justice C. Rao",
    "Hon'ble Mr. Justice D. Kapoor",
    "Hon'ble Ms. Justice E. Iyer",
]
STATUSES = [
    "Listed for hearing",
    "Pending for orders",
    "Under consideration",
    "Adjourned",
    "Notice issued",
    "Arguments concluded",
]
ORDER_TYPES = ["Order", "Notice", "Judgment", "Interim Order", "Direction"]
ORDER_OUTCOMES = [
    "Matter adjourned",
    "Notice issued",
    "Arguments heard",
    "Interim relief granted",
    "Status report called",
]
HISTORY_EVENTS = [
    "First hearing scheduled",
    "Notice issued to respondent",
    "Counter affidavit filed",
    "Rejoinder filed",
    "Arguments heard",
    "Reserved for orders",
    "Interim order passed",
]
DATE_FMT = "%d/%m/%Y"


class MockCaseSource:
    """Generates demo data. The same case always yields the same parties, judge and filing date."""

    name = "mock_data"

    def __init__(self, delay_seconds: float = 0.0) -> None:
        self.delay_seconds = delay_seconds

    def fetch(self, query: CaseQuery) -> dict[str, Any]:
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        return _result(True, self.name, data=self.build_case(query))

    @staticmethod
    def _rng(query: CaseQuery) -> random.Random:
        key = f"{query.case_type}|{query.case_number}|{query.filing_year}".encode()
        return random.Random(int.from_bytes(hashlib.sha256(key).digest()[:8], "big"))

    def build_case(self, query: CaseQuery, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now()
        rng = self._rng(query)
        year = int(query.filing_year)

        # Filing date within the filing year, never in the future.
        latest = min(datetime(year, 12, 31), now)
        span = max((latest - datetime(year, 1, 1)).days, 0)
        filing_date = datetime(year, 1, 1) + timedelta(days=rng.randint(0, span))
        next_hearing = now + timedelta(days=rng.randint(7, 60))

        return {
            "case_number": f"{query.case_type} {query.case_number}/{query.filing_year}",
            "parties": {
                "petitioner": rng.choice(PETITIONERS),
                "respondent": f"{rng.choice(RESPONDENTS)} & Ors.",
            },
            "filing_date": filing_date.strftime(DATE_FMT),
            "next_hearing": next_hearing.strftime(DATE_FMT),
            "status": rng.choice(STATUSES),
            "judge": rng.choice(JUDGES),
            "court_number": f"Court No. {rng.randint(1, 15)}",
            "orders": self._orders(rng, query, filing_date, now),
            "case_history": self._history(rng, filing_date, now),
            "case_type_full": describe_case_type(query.case_type),
            "urgency": rng.choice(["Normal", "Urgent", "Very Urgent"]),
            "estimated_duration": f"{rng.randint(15, 120)} minutes",
        }

    @staticmethod
    def _orders(
        rng: random.Random, query: CaseQuery, filing_date: datetime, now: datetime
    ) -> list[dict[str, Any]]:
        orders = []
        window = max((now - filing_date).days, 1)
        for i in range(rng.randint(1, 4)):
            order_date = now - timedelta(days=rng.randint(0, min(window, 365)))
            order_type = rng.choice(ORDER_TYPES)
            slug = order_type.lower().replace(" ", "_")
            orders.append(
                {
                    "date": order_date.strftime(DATE_FMT),
                    "type": order_type,
                    "description": (
                        f"Order dated {order_date.strftime('%d.%m.%Y')} - {rng.choice(ORDER_OUTCOMES)}"
                    ),
                    "pdf_link": f"/download/{slug}_{query.case_number}_{query.filing_year}_{i + 1}.pdf",
                    "pages": rng.randint(1, 15),
                }
            )
        return sorted(orders, key=lambda o: datetime.strptime(o["date"], DATE_FMT), reverse=True)

    @staticmethod
    def _history(rng: random.Random, filing_date: datetime, now: datetime) -> list[dict[str, str]]:
        history = [{"date": filing_date.strftime(DATE_FMT), "event": "Case filed and registered"}]
        current = filing_date
        for event in HISTORY_EVENTS[: rng.randint(2, 6)]:
            current += timedelta(days=rng.randint(15, 45))
            if current > now:
                break
            history.append({"date": current.strftime(DATE_FMT), "event": event})
        return history


# --------------------------------------------------------------------------------------------
# Live source (experimental)
# --------------------------------------------------------------------------------------------


class LiveCaseSource:
    """Best-effort Selenium scraper. Never fabricates data: on any problem it returns an error."""

    name = "live"

    def __init__(self, timeout_seconds: float = 15.0) -> None:
        self.timeout_seconds = timeout_seconds

    def _driver(self) -> Any:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options

        options = Options()
        options.add_argument("--headless=new")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument(f"--user-agent={USER_AGENT}")
        driver = webdriver.Chrome(options=options)
        driver.set_page_load_timeout(self.timeout_seconds)
        return driver

    @staticmethod
    def solve_captcha(image_path: Path) -> str:
        """OCR the CAPTCHA image. Returns "" if it can't be solved."""
        try:
            import pytesseract
            from PIL import Image, ImageOps

            with Image.open(image_path) as image:
                processed = ImageOps.autocontrast(ImageOps.grayscale(image))
                text = pytesseract.image_to_string(
                    processed,
                    config="--psm 8 -c tessedit_char_whitelist=0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                )
            return "".join(text.split())
        except Exception:
            logger.exception("CAPTCHA OCR failed")
            return ""

    def fetch(self, query: CaseQuery) -> dict[str, Any]:
        try:
            from selenium.common.exceptions import TimeoutException, WebDriverException
            from selenium.webdriver.common.by import By
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.webdriver.support.ui import Select, WebDriverWait
        except ImportError:
            return _result(
                False,
                self.name,
                error="Live scraping dependencies are not installed (see requirements-scraper.txt)",
            )

        try:
            driver = self._driver()
        except WebDriverException:
            logger.exception("Failed to start Chrome WebDriver")
            return _result(False, self.name, error="Failed to initialise the web driver")

        try:
            driver.get(CASE_STATUS_URL)
            wait = WebDriverWait(driver, self.timeout_seconds)
            wait.until(EC.presence_of_element_located((By.NAME, "case_type")))

            Select(driver.find_element(By.NAME, "case_type")).select_by_value(query.case_type)
            for field_name, value in (("case_no", query.case_number), ("case_year", query.filing_year)):
                element = driver.find_element(By.NAME, field_name)
                element.clear()
                element.send_keys(value)

            captcha_imgs = [
                img
                for img in driver.find_elements(By.TAG_NAME, "img")
                if "captcha" in (img.get_attribute("src") or "").lower()
            ]
            if captcha_imgs:
                with tempfile.TemporaryDirectory() as tmp:
                    image_path = Path(tmp) / "captcha.png"
                    # Screenshot the element so the CAPTCHA matches the browser session.
                    captcha_imgs[0].screenshot(str(image_path))
                    solution = self.solve_captcha(image_path)
                if not solution:
                    return _result(False, self.name, error="CAPTCHA could not be solved automatically")
                driver.find_element(By.NAME, "captcha").send_keys(solution)

            driver.find_element(By.CSS_SELECTOR, "[type='submit']").click()
            wait.until(EC.presence_of_element_located((By.TAG_NAME, "table")))

            data = parse_case_details(driver.page_source, query, base_url=driver.current_url)
            if data is None:
                return _result(False, self.name, error="No case details found for this query")
            return _result(True, self.name, data=data)

        except TimeoutException:
            return _result(False, self.name, error="Timed out waiting for the court website")
        except Exception:
            logger.exception("Live scrape failed for %s", query)
            return _result(False, self.name, error="Failed to fetch data from the court website")
        finally:
            driver.quit()


def parse_case_details(html: str, query: CaseQuery, base_url: str = BASE_URL) -> dict[str, Any] | None:
    """Extract case details from a results page using label/value table rows.

    Returns None when the page has no recognisable case details.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    fields: dict[str, str] = {}
    for row in soup.select("tr"):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["th", "td"])]
        if len(cells) >= 2 and cells[0]:
            fields[cells[0].rstrip(":").strip().lower()] = cells[1]

    def pick(*labels: str) -> str:
        for label in labels:
            for key, value in fields.items():
                if label in key and value:
                    return value
        return ""

    petitioner = pick("petitioner", "appellant")
    respondent = pick("respondent")
    status = pick("status")
    if not (petitioner or respondent or status):
        return None

    orders = []
    for link in soup.select("a[href]"):
        href = str(link.get("href", ""))
        if href.lower().endswith(".pdf"):
            orders.append(
                {
                    "date": "",
                    "type": "Order",
                    "description": link.get_text(" ", strip=True) or "Order",
                    "pdf_link": urljoin(base_url, href),
                    "pages": None,
                }
            )

    return {
        "case_number": f"{query.case_type} {query.case_number}/{query.filing_year}",
        "parties": {"petitioner": petitioner or "N/A", "respondent": respondent or "N/A"},
        "filing_date": pick("filing date", "date of filing") or "N/A",
        "next_hearing": pick("next date", "next hearing") or "N/A",
        "status": status or "N/A",
        "judge": pick("judge", "coram", "bench") or "N/A",
        "court_number": pick("court no") or "N/A",
        "orders": orders,
        "case_history": [],
        "case_type_full": describe_case_type(query.case_type),
    }


def build_case_source(
    mode: str, mock_delay_seconds: float = 0.0, timeout_seconds: float = 15.0
) -> CaseSource:
    if mode == "live":
        return LiveCaseSource(timeout_seconds=timeout_seconds)
    return MockCaseSource(delay_seconds=mock_delay_seconds)
