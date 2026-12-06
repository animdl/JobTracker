"""Posting import: extraction, cleanup and fetch, all offline.

Fixtures in ``tests/fixtures/importer`` are hand-built pages modelled on
Greenhouse, Lever and a plain careers page; HTTP is simulated with
``httpx.MockTransport``.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from jobtracker.core.importer import (
    IMPORTED_FIELDS,
    TIMEOUT_SECONDS,
    USER_AGENT,
    ImportResult,
    ImportStatus,
    clean_description_html,
    clean_pasted_text,
    extract_posting,
    fetch_posting,
)
from jobtracker.core.models import Record

FIXTURES = Path(__file__).parent / "fixtures" / "importer"
URL = "https://jobs.example.com/postings/123"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def jsonld_page(*objects: object, body: str = "") -> str:
    scripts = "".join(
        f'<script type="application/ld+json">{json.dumps(o)}</script>' for o in objects
    )
    return f"<html><head>{scripts}</head><body>{body}</body></html>"


def posting(**fields: object) -> dict:
    base = {"@type": "JobPosting", "description": "<p>Build things.</p>"}
    base.update(fields)
    return base


# --- Fixtures: structured data ----------------------------------------------

GREENHOUSE_TEXT = """\
Northwind Labs builds tools that keep hospital networks running.

About the role

You will join a small team that owns detection and response for our cloud estate. You'll work closely with platform engineers.

What you'll do

- Triage alerts and lead incident response, end to end.
- Write detections in Sigma and KQL.

Qualifications

- 3+ years in security operations
- Comfortable with Python; Go is a plus"""


def test_greenhouse_maps_structured_fields():
    data = extract_posting(fixture("greenhouse.html"))
    assert data.company == "Northwind Labs"
    assert data.role == "Security Engineer & Incident Responder"
    assert data.location == "Zürich, ZH"
    assert data.req_id == "0042"  # string ID kept as given, leading zeros intact
    assert data.source == "json-ld"


def test_greenhouse_description_strips_sections_and_keeps_wording():
    data = extract_posting(fixture("greenhouse.html"))
    assert data.posting_text == GREENHOUSE_TEXT
    for removed in ("pay range", "CHF", "Unlimited PTO", "Gym", "equal opportunity"):
        assert removed.lower() not in data.posting_text.lower()


LEVER_TEXT = """\
The opportunity

We're hiring a backend engineer to own our payments ledger.

You'll report to the Director of Engineering.

What you'll do:

- Design and ship services in Go and Postgres
- Improve reliability (on-call one week in six)
  - Write runbooks

What we're looking for:

- 4+ years building backend systems"""


def test_lever_remote_and_multiple_locations():
    data = extract_posting(fixture("lever.html"))
    assert data.company == "Fabrikam"  # from hiringOrganization, not the Organization node
    assert data.role == "Backend Software Engineer"
    assert data.location == "Remote; Austin, TX; Toronto, ON"
    assert data.req_id == ""  # no identifier and no labelled ID: left blank
    assert data.source == "json-ld"


def test_lever_description_strips_sections_and_keeps_wording():
    data = extract_posting(fixture("lever.html"))
    assert data.posting_text == LEVER_TEXT
    for removed in ("Who we are", "200-person", "Home-office", "Learning stipend", "Privacy"):
        assert removed not in data.posting_text


# --- Fixtures: visible HTML --------------------------------------------------

NO_JSONLD_TEXT = """\
Firmware Engineer II

Location

Pittsburgh, PA

Job ID

R-00731

The Role

As a Firmware Engineer II you will bring up new motor-control boards
and keep our fleet safe.

Responsibilities

- Write embedded C for ARM Cortex-M parts.
- Review schematics with the hardware team.

Requirements

- BS in EE, CE or CS.
- Experience with RTOS scheduling."""


def test_page_without_jsonld_uses_main_and_leaves_uncertain_fields_blank():
    data = extract_posting(fixture("no_jsonld.html"))
    assert data.source == "html"
    assert (data.company, data.role, data.location) == ("", "", "")
    assert data.req_id == "R-00731"  # explicit "Job ID" label
    assert data.posting_text == NO_JSONLD_TEXT
    for removed in ("2011", "Hidden pay band", "$110,000", "401(k)", "help applying",
                    "Apply now", "All jobs", "Breadcrumbs", "©"):
        assert removed not in data.posting_text


UNUSABLE_TEXT = """\
Data Analyst

Overview: Tailspin Toys is looking for an analyst to own weekly sales reporting.

You will:

- Build dashboards for the retail team.
- Answer ad-hoc questions with SQL."""


def test_unusable_structured_data_falls_back_to_article():
    data = extract_posting(fixture("unusable_jsonld.html"))
    # Invalid JSON script ignored; the @graph posting gives certain fields...
    assert data.company == "Tailspin Toys"
    assert data.role == "Data Analyst"
    # ...country only is not a city/region, so location stays blank.
    assert data.location == ""
    # Non-string, non-integer identifier is uncertain: the labelled visible ID
    # is used instead.
    assert data.req_id == "77-104"
    assert data.source == "html"
    assert data.posting_text == UNUSABLE_TEXT


# --- JSON-LD mapping details -------------------------------------------------

def test_posting_in_graph_and_list():
    graph = {"@graph": [{"@type": "Organization"}, posting(title="In graph")]}
    assert extract_posting(jsonld_page(graph)).role == "In graph"
    listed = [{"@type": "WebPage"}, posting(title="In list")]
    assert extract_posting(jsonld_page(listed)).role == "In list"


def test_first_posting_with_description_wins():
    page = jsonld_page([posting(title="Empty", description=""), posting(title="Full")])
    data = extract_posting(page)
    assert data.role == "Full"
    assert data.posting_text == "Build things."


def test_telecommute_only_is_remote():
    page = jsonld_page(posting(jobLocationType=["TELECOMMUTE"]))
    assert extract_posting(page).location == "Remote"


def test_location_city_or_region_alone_and_duplicates():
    page = jsonld_page(posting(jobLocation=[
        {"address": {"addressLocality": "Berlin"}},
        {"address": {"addressRegion": "Bavaria"}},
        {"address": {"addressLocality": "Berlin"}},
    ]))
    assert extract_posting(page).location == "Berlin; Bavaria"


@pytest.mark.parametrize(
    ("identifier", "expected"),
    [
        ({"value": "  00731 "}, "00731"),
        ({"value": "REQ-0042"}, "REQ-0042"),
        ({"value": 4567}, "4567"),
        ({"value": 12.5}, ""),
        ({"value": True}, ""),
        ("plain-string-123", ""),
        ([{"value": "A1"}, {"value": "A1"}], "A1"),
        ([{"value": "A1"}, {"value": "B2"}], ""),
        ({"name": "no value"}, ""),
    ],
)
def test_identifier_value(identifier, expected):
    assert extract_posting(jsonld_page(posting(identifier=identifier))).req_id == expected


def test_missing_structured_fields_are_blank():
    data = extract_posting(jsonld_page(posting()))
    assert (data.company, data.role, data.location, data.req_id) == ("", "", "", "")
    assert data.posting_text == "Build things."


def test_plain_text_jsonld_description_keeps_line_breaks():
    page = jsonld_page(posting(description="Line one\nLine two\n\nBenefits:\nFree lunch"))
    assert extract_posting(page).posting_text == "Line one\nLine two"


def test_jsonld_without_description_and_no_visible_content():
    data = extract_posting(jsonld_page(posting(title="Ghost", description=None)))
    assert data.role == "Ghost"
    assert data.posting_text == ""
    assert data.source == ""


def test_title_only_main_is_not_a_description():
    page = "<html><body><main><h1>Senior Engineer</h1><form>Apply</form></main></body></html>"
    assert extract_posting(page).posting_text == ""


def test_visible_description_skips_hidden_containers_and_ancestors():
    page = (
        "<main hidden><p>Hidden placeholder.</p></main>"
        "<div aria-hidden='true'><article><p>Also hidden.</p></article></div>"
        "<article><p>Maintain the deployment platform.</p></article>"
    )
    assert extract_posting(page).posting_text == "Maintain the deployment platform."


RECRUITING_COPY = (
    "🌟 Join Our Talent Community here! Stay connected with the company: "
    "Get the latest news and find out about new roles. Career Site · Life Blog"
)


def test_recruiting_copy_in_jsonld_falls_back_to_visible_description():
    page = jsonld_page(
        posting(description=RECRUITING_COPY, identifier={"value": "JR-42"}),
        body="<main><p>Improve the metrics platform.</p></main>",
    )
    result = extract_posting(page)
    assert result.source == "html"
    assert result.posting_text == "Improve the metrics platform."
    assert result.req_id == "JR-42"


def test_recruiting_copy_alongside_role_does_not_trigger_fallback():
    page = jsonld_page(posting(
        description=f"<p>{RECRUITING_COPY}</p><h2>Responsibilities</h2><p>Build tools.</p>"
    ))
    result = extract_posting(page)
    assert result.source == "json-ld"
    assert "Build tools." in result.posting_text


# --- Visible requisition IDs -------------------------------------------------

@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("<p>Req ID: 12345</p>", "12345"),
        ("<p>Req. ID 0042</p>", "0042"),
        ("<p><strong>Job ID:</strong> JR-2026-118</p>", "JR-2026-118"),
        ("<p>Requisition #R0099.</p>", "R0099"),
        ("<p>Requisition Number: 55120</p>", "55120"),
        ("<div>Requisition ID</div><div>A-7</div>", "A-7"),
        ("<span>Requisition ID</span> <span>A-8</span>", "A-8"),
        ("<p>Job ID: 111</p><footer>Job ID: 111</footer>", "111"),
        # Not explicit labels, or not an ID:
        ("<p>Reference: 99881</p>", ""),
        ("<p>Job code 4411</p>", ""),
        ("<p>Requisition process takes 2 weeks</p>", ""),
        # Two different labelled IDs: uncertain.
        ("<p>Job ID: 111</p><p>Job ID: 222</p>", ""),
        # Hidden or script content is not visible.
        ('<p hidden>Job ID: 333</p><script>var x = "Job ID: 444"</script>', ""),
    ],
)
def test_visible_req_id(body, expected):
    page = f"<html><body><main><p>Do the work.</p>{body}</main></body></html>"
    assert extract_posting(page).req_id == expected


def test_structured_id_beats_visible_label():
    page = jsonld_page(posting(identifier={"value": "S-1"}), body="<p>Job ID: V-2</p>")
    assert extract_posting(page).req_id == "S-1"


# --- HTML cleanup ------------------------------------------------------------

def test_cleanup_heading_kinds_and_drop_keywords():
    markup = (
        "<p>Intro stays.</p>"
        "<h1>Salary</h1><p>s</p>"
        "<h2>Role overview</h2><p>Kept 1.</p>"
        "<p><b>Perks</b></p><p>p</p>"
        "<p>Responsibilities:</p><ul><li>Kept 2.</li></ul>"
        "<p><span style='font-weight:700'>Who We Are</span></p><p>w</p>"
        "<h4>Qualifications</h4><p>Kept 3.</p>"
        "<p>Our mission:</p><p>m</p>"
        "<h3>EEO Statement</h3><p>e</p>"
        "<h3>Legal</h3><p>l</p>"
        "<h3>Reasonable Accommodation</h3><p>a</p>"
        "<h3>About Us</h3><p>u</p>"
        "<h3>Equal Employment Opportunity</h3><p>o</p>"
        "<h3>Compensation and Pay Range</h3><p>c</p>"
        "<h2>Nice to have</h2><p>Kept 4.</p>"
    )
    assert clean_description_html(markup) == (
        "Intro stays.\n\nRole overview\n\nKept 1.\n\nResponsibilities:\n\n- Kept 2.\n\n"
        "Qualifications\n\nKept 3.\n\nNice to have\n\nKept 4."
    )


def test_cleanup_long_lines_are_not_headings():
    long_colon = "Here is a long sentence about the benefits you get that ends with a colon:"
    markup = f"<p>Intro.</p><p>{long_colon}</p><p>Still kept.</p>"
    assert clean_description_html(markup) == f"Intro.\n\n{long_colon}\n\nStill kept."


def test_cleanup_bold_inline_is_not_a_heading():
    markup = "<p><b>Note</b> benefits apply.</p><p>Next.</p>"
    assert clean_description_html(markup) == "Note benefits apply.\n\nNext."


def test_cleanup_br_line_headings_inside_paragraph():
    markup = "<p><strong>Benefits</strong><br>Dental<br>Vision</p><p><strong>Skills</strong><br>Rust</p>"
    assert clean_description_html(markup) == "Skills\n\nRust"


def test_cleanup_keeps_entities_unicode_and_punctuation():
    markup = "<p>Café &amp; “quotes” — 100% ✓</p><ul><li>C++/C#</li></ul>"
    assert clean_description_html(markup) == "Café & “quotes” — 100% ✓\n\n- C++/C#"


def test_cleanup_empty_input():
    assert clean_description_html("") == ""
    assert clean_description_html("   ") == ""


def test_cleanup_removes_navigation_disclosures_and_explicit_policy_lines():
    markup = (
        "<a>Back to jobs</a><h2>Legal Counsel Responsibilities</h2>"
        "<p>Review contracts.</p><p>Example is proud to be an equal opportunity employer.</p>"
        "<p>Example provides reasonable accommodations to qualified individuals.</p>"
        "<h3>Disclosures</h3><p>Read our privacy policy.</p><h2>Apply for this job</h2>"
    )
    assert clean_description_html(markup) == "Legal Counsel Responsibilities\n\nReview contracts."


# --- Pasted text -------------------------------------------------------------

PASTED = """\
Senior QA Engineer\r
Acme Corp is hiring.\r
\r
## About Us\r
We make anvils.\r
\r
**What you'll do:**\r
• Test the anvils\r
* Report   bugs\r
– Automate checks\r
\r
Requirements:\r
- 5 years QA\r
\r
Compensation:\r
$90k - $120k\r
\r
Benefits\r
Paid leave\r
\r
__Equal Opportunity__\r
We welcome everyone.\r
\r
# How to apply\r
Send a cover letter.
"""


def test_pasted_text_keeps_and_removes_sections():
    assert clean_pasted_text(PASTED) == (
        "Senior QA Engineer\nAcme Corp is hiring.\n\n"
        "What you'll do:\n\n- Test the anvils\n- Report   bugs\n- Automate checks\n\n"
        "Requirements:\n\n- 5 years QA\n\n"
        "How to apply\n\nSend a cover letter."
    )


def test_pasted_text_without_headings_is_unchanged_but_trimmed():
    text = "  Line one  \nLine two\n\n\n\nLine three"
    assert clean_pasted_text(text) == "Line one\nLine two\n\nLine three"


def test_pasted_text_all_removed():
    assert clean_pasted_text("Benefits:\n- lunch\nPrivacy:\nwe log") == ""


@pytest.mark.parametrize("heading", [
    "Equity", "Benefits", "Pay Range Transparency", "Compensation",
    "What we offer", "How We’ll Take Care of You",
])
def test_cleanup_recognizes_boilerplate_and_role_headings_without_punctuation(heading):
    expected = "Legal Counsel Responsibilities\n\n- Review contracts."
    plain = f"{heading}\nA boilerplate paragraph.\n\nLegal Counsel Responsibilities\n• Review contracts."
    markup = (
        f"<h3>{heading}</h3><p>A boilerplate paragraph.</p>"
        "<h3>Legal Counsel Responsibilities</h3><ul><li>Review contracts.</li></ul>"
    )
    assert clean_pasted_text(plain) == expected
    assert clean_description_html(markup) == expected


# --- Fetch (simulated HTTP) --------------------------------------------------

class Recorder:
    def __init__(self, respond):
        self.requests: list[httpx.Request] = []
        self._respond = respond

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._respond(request)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def html_response(text: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, text=text, headers={"Content-Type": "text/html; charset=utf-8"})


@pytest.mark.parametrize("description, body", [
    (RECRUITING_COPY, "<main><h1>Careers</h1><button>Apply now</button></main>"),
    (None, "<main><h1>Job unavailable</h1><p>This job is no longer accepting applications.</p></main>"),
])
def test_http_200_without_role_content_needs_paste(description, body):
    page = jsonld_page(posting(description=description, identifier={"value": "JR-42"}), body=body)
    result = fetch_posting(URL, transport=Recorder(lambda _: html_response(page)).transport())
    assert result.status is ImportStatus.NO_DESCRIPTION
    assert result.needs_paste and not result.posting_text
    assert result.req_id == "JR-42"


def test_fetch_get_configuration_and_success():
    rec = Recorder(lambda r: html_response(fixture("greenhouse.html")))
    result = fetch_posting(URL, transport=rec.transport())

    assert len(rec.requests) == 1
    request = rec.requests[0]
    assert request.method == "GET"
    assert str(request.url) == URL
    assert request.headers["User-Agent"] == USER_AGENT
    assert USER_AGENT.startswith("Mozilla/5.0") and "python" not in USER_AGENT.lower()
    assert "text/html" in request.headers["Accept"]
    assert TIMEOUT_SECONDS == 15.0
    assert request.extensions["timeout"] == {
        "connect": 15.0, "read": 15.0, "write": 15.0, "pool": 15.0,
    }

    assert result.ok and not result.needs_paste
    assert result.status is ImportStatus.OK
    assert result.http_status == 200
    assert result.company == "Northwind Labs"
    assert result.req_id == "0042"
    assert result.posting_text == GREENHOUSE_TEXT


def test_fetch_follows_redirects():
    def respond(request):
        if request.url.path == "/old":
            return httpx.Response(301, headers={"Location": "https://jobs.example.com/new"})
        return html_response(fixture("lever.html"))

    rec = Recorder(respond)
    result = fetch_posting("https://jobs.example.com/old", transport=rec.transport())
    assert result.ok
    assert [r.url.path for r in rec.requests] == ["/old", "/new"]


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("connection refused"),
        httpx.ConnectTimeout("connect timed out"),
        httpx.ReadTimeout("read timed out"),
        httpx.RemoteProtocolError("server disconnected"),
    ],
)
def test_fetch_network_failures_need_paste(error):
    def respond(request):
        raise error

    result = fetch_posting(URL, transport=httpx.MockTransport(respond))
    assert result.status is ImportStatus.NETWORK_ERROR
    assert result.needs_paste and not result.ok
    assert result.message
    assert result.fields() == {name: "" for name in IMPORTED_FIELDS}


def test_fetch_timeout_message_mentions_limit():
    def respond(request):
        raise httpx.ReadTimeout("slow")

    result = fetch_posting(URL, transport=httpx.MockTransport(respond))
    assert "15 seconds" in result.message


@pytest.mark.parametrize("status", [301, 403, 404, 410, 429, 500, 503])
def test_fetch_non_2xx_needs_paste(status):
    # A 3xx without Location cannot be followed and is not a success either.
    rec = Recorder(lambda r: html_response(fixture("greenhouse.html"), status))
    result = fetch_posting(URL, transport=rec.transport())
    assert result.status is ImportStatus.HTTP_ERROR
    assert result.needs_paste
    assert result.http_status == status
    assert str(status) in result.message
    assert result.posting_text == "" and result.company == ""


def test_fetch_missing_description_needs_paste():
    page = "<html><body><div id='app'>Loading…</div></body></html>"
    rec = Recorder(lambda r: html_response(page))
    result = fetch_posting(URL, transport=rec.transport())
    assert result.status is ImportStatus.NO_DESCRIPTION
    assert result.needs_paste
    assert result.posting_text == ""


def test_fetch_missing_description_keeps_structured_fields():
    page = jsonld_page(posting(title="Analyst", hiringOrganization={"name": "Tailspin"},
                               description=None))
    rec = Recorder(lambda r: html_response(page))
    result = fetch_posting(URL, transport=rec.transport())
    assert result.status is ImportStatus.NO_DESCRIPTION
    assert result.needs_paste
    assert (result.company, result.role) == ("Tailspin", "Analyst")


def test_fetch_non_html_content_needs_paste():
    rec = Recorder(lambda r: httpx.Response(200, content=b"%PDF-1.7\x00\x01",
                                            headers={"Content-Type": "application/pdf"}))
    result = fetch_posting(URL, transport=rec.transport())
    assert result.status is ImportStatus.NO_DESCRIPTION


@pytest.mark.parametrize("url", ["", "ftp://example.com/job", "not a url", "https://"])
def test_fetch_invalid_url_is_not_requested(url):
    rec = Recorder(lambda r: html_response("<main><p>x</p></main>"))
    result = fetch_posting(url, transport=rec.transport())
    assert result.status is ImportStatus.INVALID_URL
    assert not result.needs_paste
    assert rec.requests == []


def test_apply_to_keeps_url_and_other_fields():
    record = Record(posting_url=URL, applied_on="2026-12-05", notes="mine", company="Typed")
    result = ImportResult(ImportStatus.OK, role="Analyst", posting_text="Text")
    applied = result.apply_to(record)
    assert applied.posting_url == URL
    assert applied.applied_on == "2026-12-05"
    assert applied.notes == "mine"
    assert applied.company == ""  # import found no company: blank, not a guess
    assert (applied.role, applied.posting_text) == ("Analyst", "Text")
    assert record.company == "Typed"  # original untouched
