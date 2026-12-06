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


# --- Real-world heading shapes (from live postings) ---------------------------

@pytest.mark.parametrize("heading", [
    "Annual Base Salary Range:",
    "United States Salary Range",
    "Benefits and Growth:",
    "Health & Welfare Benefits",
    "Benefits available to all full-time Acme employees (Global)",
    "Equal Opportunity at Acme:",
    "Equal Opportunity & Accommodations",
    "Privacy and AI Guidelines:",
    "Base Salary",
    "About Acme",
    "About Acme Labs:",
])
def test_heading_mentioning_a_keyword_drops_its_section(heading):
    markup = (
        "<h2>What you'll do</h2><ul><li>Ship detections.</li></ul>"
        f"<h2>{heading}</h2><p>Boilerplate text.</p>"
    )
    assert clean_description_html(markup) == "What you'll do\n\n- Ship detections."


@pytest.mark.parametrize("heading", [
    "Privacy Engineer",
    "Benefits Analyst",
    "Compensation Partner, EMEA",
    "Experience with privacy regulations:",
    "About the Role",
    "About this team",
    "About you",
])
def test_role_titles_and_role_content_mentioning_keywords_are_kept(heading):
    markup = f"<h2>{heading}</h2><p>Kept wording.</p>"
    assert clean_description_html(markup) == f"{heading}\n\nKept wording."


def test_dropped_section_runs_through_its_subheadings():
    markup = (
        "<h2>About Acme</h2><p>We build things.</p>"
        "<h2>About the Role</h2><p>Own the cloud.</p>"
        "<h3>Nice-to-Haves</h3><ul><li>Go</li></ul>"
        "<h2>Benefits available to all employees</h2><ul><li>Lunch</li></ul>"
        "<h3>United States</h3><ul><li>401(k)</li></ul>"
        "<h3>Canada</h3><ul><li>RRSP</li></ul>"
        "<h3>Referral Instructions</h3><p>Ask a friend.</p>"
        "<h2>Example projects</h2><p>Rebuild the IAM stack.</p>"
    )
    assert clean_description_html(markup) == (
        "About the Role\n\nOwn the cloud.\n\nNice-to-Haves\n\n- Go\n\n"
        "Example projects\n\nRebuild the IAM stack."
    )


def test_unformatted_salary_label_and_range_sentence_are_removed():
    markup = (
        "<p><strong>About the team</strong></p><p>We own Orbit.</p>"
        "<p>The base salary range for this role's listed level is for US residents.</p>"
        "<div><p>United States Salary Range</p><p>$115,200 - $162,000 USD</p></div>"
        "<p><strong>How Acme Supports Employees</strong></p><ul><li>Parental leave</li></ul>"
        "<h2>Apply for this job</h2><p>*</p><p>indicates a required field</p>"
    )
    assert clean_description_html(markup) == "About the team\n\nWe own Orbit."


def test_body_sentence_mentioning_benefits_is_not_a_heading():
    text = "What you'll do\nImprove benefits enrollment for customers.\nShip it."
    assert clean_pasted_text(text) == (
        "What you'll do\n\nImprove benefits enrollment for customers.\nShip it."
    )


def test_pasted_about_company_and_salary_label_sections_removed():
    text = (
        "About Acme\nWe build things.\n\nAbout the role\nOwn the cloud.\n\n"
        "Annual Base Salary Range\n$100,000 - $120,000\n\nWhy Acme?\nSnacks."
    )
    assert clean_pasted_text(text) == "About the role\n\nOwn the cloud."


# --- Expired postings that redirect to the board ------------------------------

@pytest.mark.parametrize("final_path", ["/acme", "/acme/jobs", "/"])
def test_redirect_up_to_the_board_is_expired(final_path):
    def respond(request):
        if request.url.path == "/acme/jobs/1":
            return httpx.Response(302, headers={"Location": f"https://jobs.example.com{final_path}?error=true"})
        return html_response("<main><h1>Current openings at Acme</h1><p>231 jobs</p><ul><li>Engineer</li></ul></main>")

    result = fetch_posting("https://jobs.example.com/acme/jobs/1", transport=Recorder(respond).transport())
    assert result.status is ImportStatus.EXPIRED
    assert result.needs_paste and not result.posting_text
    assert "expired" in result.message


def test_redirect_to_the_same_posting_on_another_host_is_not_expired():
    def respond(request):
        if request.url.host == "boards.example.com":
            return httpx.Response(301, headers={"Location": "https://job-boards.example.com/acme/jobs/7/?gh_jid=7"})
        return html_response(fixture("lever.html"))

    result = fetch_posting("https://boards.example.com/acme/jobs/7?gh_jid=7", transport=Recorder(respond).transport())
    assert result.ok


# --- Missing-posting signals anywhere in the redirect chain -------------------

def _chain(hops, final_page):
    """Respond along ``hops`` ({url: next url}) and serve ``final_page``."""
    def respond(request):
        nxt = hops.get(str(request.url))
        if nxt:
            return httpx.Response(302, headers={"Location": nxt})
        return html_response(final_page)
    return Recorder(respond).transport()


CAREERS_HOME = (
    "<main><h1>Careers at Acme</h1><p>Help build a better Internet. We are hiring "
    "across engineering, sales and more.</p><ul><li>See open roles</li></ul></main>"
)


def test_board_error_hop_then_careers_homepage_is_expired():
    # Shape seen live: posting -> board?error=true -> employer careers homepage.
    url = "https://boards.example.com/acme/jobs/123?gh_jid=123"
    transport = _chain({
        url: "https://job-boards.example.com/acme?error=true",
        "https://job-boards.example.com/acme?error=true": "https://www.acme.example/careers/",
    }, CAREERS_HOME)
    result = fetch_posting(url, transport=transport)
    assert result.status is ImportStatus.EXPIRED
    assert result.needs_paste and not result.posting_text


def test_error_flag_on_unrelated_path_is_expired():
    url = "https://jobs.example.com/acme/jobs/1"
    transport = _chain({
        url: "https://other.example.com/listing?error=true",
        "https://other.example.com/listing?error=true": "https://www.acme.example/home",
    }, CAREERS_HOME)
    assert fetch_posting(url, transport=transport).status is ImportStatus.EXPIRED


def test_multi_hop_redirect_to_the_same_posting_is_not_expired():
    url = "http://boards.example.com/acme/jobs/7"
    transport = _chain({
        url: "https://boards.example.com/acme/jobs/7",
        "https://boards.example.com/acme/jobs/7": "https://job-boards.example.com/acme/jobs/7/?gh_jid=7",
    }, fixture("lever.html"))
    assert fetch_posting(url, transport=transport).ok


def test_error_param_without_a_true_value_is_not_a_signal():
    url = "https://jobs.example.com/acme/jobs/7"
    transport = _chain({url: "https://jobs.example.com/acme/jobs/7/?error=false"}, fixture("lever.html"))
    assert fetch_posting(url, transport=transport).ok


# --- Boilerplate drops end at unrecognized sections ---------------------------

def test_sibling_heading_after_about_us_is_kept():
    markup = (
        "<h2>About Us</h2><p>We build things.</p>"
        "<h2>The Challenge</h2><p>Fix the network.</p>"
    )
    assert clean_description_html(markup) == "The Challenge\n\nFix the network."


def test_stated_subheadings_of_boilerplate_are_dropped_until_a_sibling():
    markup = (
        "<h2>Benefits</h2><p>Lunch.</p><h3>Medical</h3><p>PPO.</p>"
        "<h2>The Challenge</h2><p>Fix the network.</p>"
    )
    assert clean_description_html(markup) == "The Challenge\n\nFix the network."


def test_bold_label_after_boilerplate_heading_is_kept():
    markup = (
        "<h3>About Us</h3><p>We build things.</p>"
        "<h3><strong>Available Location: London</strong></h3>"
        "<p><strong>Application Deadline:</strong></p><p>January 17, 2027</p>"
    )
    # The deadline label and its date are removed; the location is kept.
    assert clean_description_html(markup) == "Available Location: London"


def test_boilerplate_section_ends_with_its_container():
    # Shape seen live: the about-us intro sits in its own div; the location
    # that follows is a plain paragraph, not a heading.
    markup = (
        '<div class="content-intro"><h3>About Us</h3><p>We build things.</p></div>'
        "<p><strong>Available Location: </strong>Dubai, UAE</p>"
        "<p>You will own the pipeline.</p>"
    )
    assert clean_description_html(markup) == (
        "Available Location: Dubai, UAE\n\nYou will own the pipeline."
    )


def test_heading_alone_in_a_wrapper_still_drops_following_content():
    markup = (
        "<h2>What you'll do</h2><p>Ship it.</p>"
        "<div><h2>Benefits</h2></div><div><p>401(k) match.</p></div>"
    )
    assert clean_description_html(markup) == "What you'll do\n\nShip it."


def test_region_subheadings_continue_a_pseudo_heading_drop():
    markup = (
        "<p><strong>What you'll do</strong></p><p>Ship it.</p>"
        "<p><strong>Benefits</strong></p><p>Lunch.</p>"
        "<p><strong>United States</strong></p><p>401(k).</p>"
        "<p><strong>For EMEA employees</strong></p><p>Pension.</p>"
        "<p><strong>Available Locations:</strong></p><p>Austin</p>"
    )
    assert clean_description_html(markup) == (
        "What you'll do\n\nShip it.\n\nAvailable Locations:\n\nAustin"
    )


def test_deadline_line_inside_a_dropped_section_is_removed():
    markup = (
        "<p><strong>What you'll do</strong></p><p>Ship it.</p>"
        "<p><strong>Compensation</strong></p><p>$100,000 - $120,000</p>"
        "<p>CO ONLY <b>Application Deadline:</b> January 17, 2027</p>"
    )
    assert clean_description_html(markup) == "What you'll do\n\nShip it."


def test_deadline_heading_does_not_start_or_end_a_section():
    markup = (
        "<h2>What you'll do</h2><p>Ship it.</p>"
        "<p><strong>Application Deadline: December 1, 2026</strong></p>"
        "<p>You will also mentor two engineers.</p>"
        "<p><strong>Compensation</strong></p><p>$100,000</p>"
        "<p><strong>Apply by:</strong></p><p>Jan 5, 2027</p><p>Salary detail.</p>"
    )
    assert clean_description_html(markup) == (
        "What you'll do\n\nShip it.\n\nYou will also mentor two engineers."
    )


@pytest.mark.parametrize("heading", [
    "What Makes Acme Special?", "Why Join Acme?", "Life at Acme", "How Acme Supports Employees",
])
def test_company_pitch_headings_are_dropped(heading):
    markup = f"<h2>What you'll do</h2><p>Ship it.</p><h2>{heading}</h2><p>Pitch.</p>"
    assert clean_description_html(markup) == "What you'll do\n\nShip it."


@pytest.mark.parametrize("text", [
    "About Us\nWe build things.\n\nThe Challenge\nFix the network.",
    "About Us\nWe build things.\n\nThe Challenge:\nFix the network.",
    "## About Us\nWe build things.\n\n## The Challenge\nFix the network.",
])
def test_pasted_section_after_about_us_is_kept(text):
    out = clean_pasted_text(text)
    assert "We build things." not in out
    assert out.startswith("The Challenge") and out.endswith("Fix the network.")


def test_pasted_markdown_subsections_of_boilerplate_are_dropped():
    text = "## Benefits\nLunch.\n\n### Medical\nPPO.\n\n## The Challenge\nFix the network."
    assert clean_pasted_text(text) == "The Challenge\n\nFix the network."


def test_pasted_region_lines_continue_a_drop():
    text = "What you'll do:\nShip it.\n\nBenefits\nLunch.\n\nUnited States\n401(k).\n\nCanada\nRRSP."
    assert clean_pasted_text(text) == "What you'll do:\n\nShip it."


# --- Redirect signal strength --------------------------------------------------

JOB_PAGE = jsonld_page(posting(title="Engineer", description="<p>Build the network.</p>"))


def test_parent_page_mid_chain_then_real_posting_is_ok():
    url = "https://jobs.example.com/jobs/42"
    transport = _chain({
        url: "https://jobs.example.com/jobs?gh_jid=42",
        "https://jobs.example.com/jobs?gh_jid=42": "https://jobs.example.com/openings/42",
    }, JOB_PAGE)
    result = fetch_posting(url, transport=transport)
    assert result.ok and result.posting_text == "Build the network."


def test_parent_page_mid_chain_then_page_without_structured_posting_is_expired():
    url = "https://jobs.example.com/jobs/42"
    transport = _chain({
        url: "https://jobs.example.com/jobs",
        "https://jobs.example.com/jobs": "https://www.acme.example/careers/",
    }, CAREERS_HOME)
    assert fetch_posting(url, transport=transport).status is ImportStatus.EXPIRED


def test_error_flag_overrides_a_real_posting_at_the_end():
    url = "https://jobs.example.com/acme/jobs/1"
    transport = _chain({
        url: "https://jobs.example.com/acme?error=true",
        "https://jobs.example.com/acme?error=true": "https://jobs.example.com/acme/jobs/2",
    }, JOB_PAGE)
    assert fetch_posting(url, transport=transport).status is ImportStatus.EXPIRED


# --- Sections inside paragraphs and nested labels -----------------------------

def test_benefits_list_after_heading_paragraph_stays_dropped():
    # Shape seen live: heading and intro share one <p>, lists follow, salary
    # lines are bold, and the deadline is its own bold line.
    markup = (
        "<div><h2>What you'll do</h2><ul><li>Ship it.</li></ul>"
        "<p><strong>Compensation</strong></p>"
        "<p><strong>Compensation may be adjusted depending on work location.</strong></p>"
        "<p><strong>For Denver based hires: Estimated annual salary of $168,000 - $231,000.</strong></p>"
        "<p><strong>Application Deadline: December 1, 2026</strong></p>"
        "<p><strong>Equity</strong><br>This role is eligible for the equity plan.</p>"
        "<p><strong>Benefits</strong><br>A complete package of benefits.</p>"
        "<ul><li>Medical/Rx Insurance</li><li>Dental Insurance</li></ul>"
        "<p><strong>Financial Benefits</strong></p><ul><li>401(k)</li></ul>"
        "<p><strong>Time Off</strong></p><ul><li>Flexible paid time off</li></ul>"
        "<h2>The Challenge</h2><p>Fix the network.</p></div>"
    )
    assert clean_description_html(markup) == (
        "What you'll do\n\n- Ship it.\n\nThe Challenge\n\nFix the network."
    )


def test_location_list_under_a_dropped_section_is_kept():
    markup = (
        "<h2>Benefits</h2><p>Lunch.</p>"
        "<h3>Available Locations</h3><ul><li>Atlanta</li><li>Austin</li></ul>"
    )
    assert clean_description_html(markup) == "Available Locations\n\n- Atlanta\n- Austin"


def test_html_paragraphs_are_not_title_case_headings():
    # Title Case inference is for pasted text only; HTML marks its headings.
    markup = "<h2>Benefits</h2><p>Medical And Dental\nFor you and family.</p>"
    assert clean_description_html(markup) == ""


# --- Placeholder structured data -------------------------------------------------

def test_workday_shell_posting_keeps_req_id_and_offers_paste():
    # Shape seen live: blank title and employer, description = site blurb.
    blurb = ("Acme's official careers website. Find your next job and take on projects "
             "that shape tomorrow's technology. Benefits Internships Life at Acme Locations")
    shell = posting(title="", hiringOrganization={"name": "", "@type": "Organization"},
                    identifier={"value": "JR0286151"}, description=blurb,
                    jobLocation={"address": {"addressLocality": "IND - Bangalore"}})
    page = jsonld_page(shell).replace(
        "<head>", f'<head><meta name="description" content="{blurb}">'
    )
    result = fetch_posting(URL, transport=Recorder(lambda _: html_response(page)).transport())
    assert result.status is ImportStatus.NO_DESCRIPTION and result.needs_paste
    assert (result.req_id, result.location, result.posting_text) == ("JR0286151", "IND - Bangalore", "")


def test_description_equal_to_meta_description_is_imported():
    # Shape seen live: Workday copies the whole real description into the
    # meta description, so matching it is no sign of a placeholder.
    text = "Job Details: Job Description: Build GPU validation suites for new silicon."
    page = jsonld_page(posting(title="GPU Validation Engineer", description=text)).replace(
        "<head>", f'<head><meta name="description" content="{text}">'
    )
    assert extract_posting(page).posting_text == text


def test_blank_title_and_employer_with_role_headings_is_imported():
    page = jsonld_page(posting(
        title="", hiringOrganization={"name": ""},
        description="<p>Join us.</p><h2>Responsibilities</h2><ul><li>Build it.</li></ul>",
    ))
    assert "Responsibilities" in extract_posting(page).posting_text


def test_blank_title_alone_is_not_a_placeholder():
    page = jsonld_page(posting(title="", description="<p>Build the network.</p>"))
    assert extract_posting(page).posting_text == "Build the network."


# --- Stated peer headings end a drop --------------------------------------------

@pytest.mark.parametrize("heading", ["Medical Imaging", "Financial Modeling", "Time Off Tracking"])
def test_stated_peer_heading_resembling_a_benefit_topic_ends_the_drop(heading):
    markup = f"<h2>Benefits</h2><p>Lunch.</p><h2>{heading}</h2><p>You will build models.</p>"
    assert clean_description_html(markup) == f"{heading}\n\nYou will build models."


def test_stated_region_peer_still_continues_the_drop():
    markup = (
        "<h2>Benefits</h2><p>Lunch.</p><h2>United States</h2><p>401(k).</p>"
        "<h2>The Challenge</h2><p>Fix it.</p>"
    )
    assert clean_description_html(markup) == "The Challenge\n\nFix it."


# --- A shorter path gives way to a page that reads as a posting -----------------

VISIBLE_POSTING = (
    "<main><h1>Engineer</h1><h2>Responsibilities</h2><ul><li>Build the network.</li></ul></main>"
)


def test_ending_on_parent_path_with_job_id_query_and_structured_posting_is_ok():
    url = "https://jobs.example.com/jobs/42"
    assert fetch_posting(url, transport=_chain(
        {url: "https://jobs.example.com/jobs?gh_jid=42"}, JOB_PAGE)).ok


def test_ending_on_bare_parent_with_structured_posting_is_ok():
    url = "https://jobs.example.com/acme/jobs/42"
    assert fetch_posting(url, transport=_chain(
        {url: "https://jobs.example.com/acme"}, JOB_PAGE)).ok


@pytest.mark.parametrize("middle", ["https://jobs.example.com/jobs?gh_jid=42", "https://jobs.example.com/jobs"])
def test_parent_mid_chain_then_visible_posting_is_ok(middle):
    url = "https://jobs.example.com/jobs/42"
    transport = _chain({url: middle, middle: "https://jobs.example.com/openings/42"}, VISIBLE_POSTING)
    result = fetch_posting(url, transport=transport)
    assert result.ok and "Build the network." in result.posting_text


def test_ending_on_board_listing_without_error_flag_is_expired():
    url = "https://jobs.example.com/acme/jobs/1"
    listing = "<main><h1>Current openings at Acme</h1><p>231 jobs</p><ul><li>Engineer</li></ul></main>"
    assert fetch_posting(url, transport=_chain(
        {url: "https://jobs.example.com/acme"}, listing)).status is ImportStatus.EXPIRED

def test_stated_peer_that_is_wholly_a_benefits_label_continues_the_drop():
    markup = (
        "<h3>Benefits</h3><p>A complete package.</p>"
        "<h3>Financial Benefits</h3><ul><li>401(k)</li></ul>"
        "<h3>Time Off</h3><ul><li>Flexible paid time off</li></ul>"
        "<h3>Parental Leave</h3><p>16 weeks.</p>"
        "<h3>Medical Imaging</h3><p>You will build models.</p>"
    )
    assert clean_description_html(markup) == "Medical Imaging\n\nYou will build models."


# --- Meta previews and deadline dates --------------------------------------------

PREVIEW = "Healx is looking for a Machine Learning Engineer to join our drug discovery team in Cambridge."
FULL_DESCRIPTION = (
    f"<p>{PREVIEW} You will work closely with scientists.</p>"
    "<h2>Responsibilities</h2><ul><li>Train models.</li></ul>"
    "<h2>Qualifications</h2><ul><li>Python.</li></ul>"
)


@pytest.mark.parametrize("meta", [PREVIEW, PREVIEW[:70] + "…", PREVIEW[:70] + "..."])
def test_description_opening_with_its_meta_preview_is_imported(meta):
    page = jsonld_page(posting(title="ML Engineer", description=FULL_DESCRIPTION)).replace(
        "<head>", f'<head><meta name="description" content="{meta}">'
    )
    data = extract_posting(page)
    assert data.source == "json-ld"
    assert "Responsibilities" in data.posting_text and "Python." in data.posting_text


@pytest.mark.parametrize("label, after, kept", [
    ("Application Deadline: January 17, 2027", "Build 3 REST APIs.", True),
    ("Application Deadline:", "Build 3 REST APIs.", True),
    ("Application Deadline:", "January 17, 2027", False),
    ("Apply by", "Fri, 17 Jan 2027", False),
    ("Closing date:", "2027-01-17", False),
    ("Closing date:", "01/17/2027", False),
])
def test_only_a_date_only_paragraph_goes_with_a_dateless_deadline_label(label, after, kept):
    markup = f"<h2>What you'll do</h2><p>Ship it.</p><p><strong>{label}</strong></p><p>{after}</p>"
    expected = "What you'll do\n\nShip it." + (f"\n\n{after}" if kept else "")
    assert clean_description_html(markup) == expected
