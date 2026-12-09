"""A minimal stand-in for the Delhi High Court portal, served over real HTTP in tests.

It mirrors the behaviour verified against the live site: session cookie + CSRF token in the
page's JavaScript, a text CAPTCHA, POST /app/validateCaptcha, then a DataTables JSON search.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from flask import Flask, jsonify, make_response, request
from werkzeug.serving import make_server

CASES = {
    ("W.P.(C)", "1234", "2023"): [
        {
            "DT_RowIndex": 1,
            "ctype": (
                "W.P.(C) - 1234 / 2023<br><font color='green'>[DISPOSED]</font><br>"
                "<a href='/app/case-type-status-details/abc'>Orders</a>"
            ),
            "pet": "ACME INDUSTRIES LTD<br>VS.<br>UNION OF INDIA &amp; ORS.",
            "orderdate": "NEXT DATE: NA<br>Last Date: 14/11/2026<br>COURT NO: 31",
        }
    ],
    ("CRL.A.", "7", "2025"): [
        {
            "DT_RowIndex": 1,
            "ctype": "CRL.A. - 7 / 2025<br>[PENDING]",
            "pet": "STATE<br>Vs.<br>RAM KUMAR",
            "orderdate": "NEXT DATE: 20/01/2027<br>Last Date: 02/12/2026<br>COURT NO: 5",
        }
    ],
}

FORM_HTML = """<!DOCTYPE html><html><head><title>Case Status</title></head><body>
<select name="case_type" id="case_type"><option value="">Select</option>
<option value="CRL.A.">CRL.A.</option><option value="W.P.(C)">W.P.(C)</option>
<option value="ARB. A. (COMM.)">ARB. A. (COMM.)</option></select>
<input type="text" name="case_number" id="case_number">
<select name="case_year" id="case_year"><option value="">Select</option>
<option value="2026">2026</option><option value="2025">2025</option>
<option value="2023">2023</option></select>
<label id="cap"><span id="captcha-code" class="captcha-code">{code}</span></label>
<input type="hidden" name="randomid" id="randomid" value="{code}">
<input type="text" name="captchaInput" id="captchaInput">
<script>$.ajax({{url: '/app/validateCaptcha', data: {{ "_token": "{token}", "captchaInput": x }} }});</script>
</body></html>"""


class FakeCourt:
    def __init__(self) -> None:
        self.sessions: dict[str, dict] = {}
        self.search_calls = 0
        self.fail_with: int | None = None
        app = Flask("fake_court")

        @app.get("/app/get-case-type-status")
        def page():
            if self.fail_with:
                return "down", self.fail_with
            sid = request.cookies.get("hc_application_session")
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                state = self.sessions.get(sid or "")
                if not state or not state["validated"]:
                    return jsonify({"draw": 1, "recordsTotal": 0, "recordsFiltered": 0, "data": []})
                state["validated"] = False  # one search per CAPTCHA
                self.search_calls += 1
                key = (request.args["case_type"], request.args["case_number"], request.args["case_year"])
                rows = CASES.get(key, [])
                return jsonify(
                    {"draw": 1, "recordsTotal": len(rows), "recordsFiltered": len(rows), "data": rows}
                )
            sid = secrets.token_hex(8)
            state = {
                "code": str(secrets.randbelow(9000) + 1000),
                "token": secrets.token_hex(10),
                "validated": False,
            }
            self.sessions[sid] = state
            resp = make_response(FORM_HTML.format(code=state["code"], token=state["token"]))
            resp.set_cookie("hc_application_session", sid, httponly=True)
            return resp

        @app.post("/app/validateCaptcha")
        def validate():
            state = self.sessions.get(request.cookies.get("hc_application_session", ""))
            if not state or request.form.get("_token") != state["token"]:
                return "CSRF token mismatch", 419
            ok = request.form.get("captchaInput") == state["code"]
            state["validated"] = ok
            return jsonify({"success": ok})

        self.app = app

    def code_for_last_session(self) -> str:
        return list(self.sessions.values())[-1]["code"]


@contextmanager
def running_fake_court() -> Iterator[tuple[FakeCourt, str]]:
    court = FakeCourt()
    server = make_server("127.0.0.1", 0, court.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield court, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
