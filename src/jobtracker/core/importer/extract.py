"""Extract posting fields from a downloaded HTML page.

Order: JSON-LD ``JobPosting`` (top level, in lists, or in ``@graph``) for
company, role, location, requisition ID and description; then visible
``main``/``article`` content for the description if structured data is
missing, unusable or has no description. A visible requisition ID is used
only when structured data gives none and an explicit ``Req ID``, ``Job ID``
or ``Requisition`` label identifies exactly one value. Anything uncertain is
left blank.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from bs4 import BeautifulSoup

from jobtracker.core.importer.cleanup import (
    Unit,
    clean_html_units,
    clean_pasted_units,
    filter_sections,
    has_body,
    has_role_heading,
    html_units,
    is_hidden,
    parse_html,
    render,
)

SOURCE_JSON_LD = "json-ld"
SOURCE_HTML = "html"

# Not part of a posting's description, even inside main/article.
_DESCRIPTION_EXCLUDE = frozenset({"nav", "header", "footer", "form", "aside"})

_ID_LABEL = r"(?:req(?:uisition)?\.?\s*id|job\s*id|requisition(?:\s*(?:number|no\.?|#))?)"
_ID_TOKEN = r"[A-Za-z0-9][A-Za-z0-9_./-]*"
_INLINE_ID_RE = re.compile(rf"\b{_ID_LABEL}\b\s*[:#-]?\s*(?P<id>{_ID_TOKEN})", re.I)
_LABEL_ONLY_RE = re.compile(rf"{_ID_LABEL}\s*[:#]?", re.I)
_TOKEN_ONLY_RE = re.compile(_ID_TOKEN)
_HAS_TAG_RE = re.compile(r"<[A-Za-z/!]")
_WS_RE = re.compile(r"\s+")
_RECRUITING_INTRO_RE = re.compile(
    r"^\W*(?:join (?:our|the) talent community|stay connected with)\b", re.I
)
_RECRUITING_LINKS_RE = re.compile(
    r"get the latest news\b.*(?:new roles|never miss an opportunity)|career site\b.*life blog",
    re.I,
)
_UNAVAILABLE_RE = re.compile(
    r"^(?:(?:this|the) (?:job|position|posting)(?: is)? "
    r"(?:no longer (?:available|accepting applications)|has (?:expired|been filled))"
    r"|(?:job|position) (?:unavailable|not found))\b",
    re.I,
)


@dataclass(frozen=True)
class PostingData:
    """Fields found on a page. ``source`` names where the description came
    from (``json-ld`` or ``html``); blank when none was found."""

    company: str = ""
    role: str = ""
    location: str = ""
    req_id: str = ""
    posting_text: str = ""
    source: str = ""
    # The description reads as a job posting: it came from structured
    # JobPosting data, or the visible text has role headings such as
    # Responsibilities. A board listing or careers homepage has neither.
    is_posting: bool = False


# --- JSON-LD -----------------------------------------------------------------

def _is_jsonld_script(type_attr: str | None) -> bool:
    return bool(type_attr) and type_attr.split(";")[0].strip().lower() == "application/ld+json"


def _is_job_posting(obj: dict[str, Any]) -> bool:
    types = obj.get("@type")
    if isinstance(types, str):
        types = [types]
    if not isinstance(types, list):
        return False
    return any(
        isinstance(t, str) and re.split(r"[/:#]", t)[-1].lower() == "jobposting"
        for t in types
    )


def _walk_postings(data: Any) -> Iterator[dict[str, Any]]:
    if isinstance(data, list):
        for item in data:
            yield from _walk_postings(item)
    elif isinstance(data, dict):
        if _is_job_posting(data):
            yield data
        if "@graph" in data:
            yield from _walk_postings(data["@graph"])


def jsonld_postings(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """Every ``JobPosting`` object in the page's JSON-LD scripts. Scripts
    that are not valid JSON are skipped."""
    postings: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": _is_jsonld_script}):
        raw = script.string if script.string is not None else script.get_text()
        try:
            data = json.loads(raw, strict=False)
        except ValueError:
            continue
        postings.extend(_walk_postings(data))
    return postings


def _text(value: Any) -> str:
    """A JSON string as display text: entities decoded, whitespace collapsed."""
    if not isinstance(value, str):
        return ""
    return _WS_RE.sub(" ", html.unescape(value)).strip()


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _company(posting: dict[str, Any]) -> str:
    for org in _as_list(posting.get("hiringOrganization")):
        if isinstance(org, dict):
            name = _text(org.get("name"))
        else:
            name = _text(org)
        if name:
            return name
    return ""


def _address_text(address: Any) -> str:
    if isinstance(address, dict):
        parts = (_text(address.get("addressLocality")), _text(address.get("addressRegion")))
        return ", ".join(p for p in parts if p)
    return _text(address)


def _location(posting: dict[str, Any]) -> str:
    locations: list[str] = []

    def add(value: str) -> None:
        if value and value.casefold() not in (v.casefold() for v in locations):
            locations.append(value)

    location_types = _as_list(posting.get("jobLocationType"))
    if any(isinstance(t, str) and t.strip().upper() == "TELECOMMUTE" for t in location_types):
        add("Remote")
    for place in _as_list(posting.get("jobLocation")):
        if isinstance(place, dict):
            for address in _as_list(place.get("address")):
                add(_address_text(address))
        else:
            add(_text(place))
    return "; ".join(locations)


def _req_id(posting: dict[str, Any]) -> str:
    """``identifier.value``. String IDs are kept as given (only surrounding
    whitespace removed); integers are converted; anything else, or several
    different values, is uncertain and gives blank."""
    values: list[str] = []
    for ident in _as_list(posting.get("identifier")):
        if not isinstance(ident, dict):
            continue
        value = ident.get("value")
        if isinstance(value, str):
            text = value.strip()
        elif isinstance(value, int) and not isinstance(value, bool):
            text = str(value)
        else:
            text = ""
        if text and text not in values:
            values.append(text)
    return values[0] if len(values) == 1 else ""


def _description_units(description: Any) -> list[Unit]:
    if not isinstance(description, str) or not description.strip():
        return []
    # Some boards store the HTML entity-escaped (&lt;p&gt;...).
    if not _HAS_TAG_RE.search(description) and "&lt;" in description:
        description = html.unescape(description)
    if _HAS_TAG_RE.search(description):
        return clean_html_units(description)
    return clean_pasted_units(html.unescape(description))


def _is_placeholder(posting: dict[str, Any]) -> bool:
    """A JobPosting whose description is not the job's: its title and
    employer are present but blank. Workday serves such shells for jobs it
    no longer shows, with the site's generic careers blurb as description.
    Omitted fields are not a signal. Matching the page's meta description
    is not one either: Workday copies the full real description there."""
    org = posting.get("hiringOrganization")
    blank_org = isinstance(org, dict) and "name" in org and not _text(org.get("name"))
    return "title" in posting and not _text(posting.get("title")) and blank_org


def _has_description(units: list[Unit]) -> bool:
    if not has_body(units):
        return False
    if any(_UNAVAILABLE_RE.match(unit.text) for unit in units):
        return False
    body = [unit.text for unit in units if unit.kind != "heading"]
    # Some pages put a flattened recruiting footer in JobPosting.description.
    # Only reject this signature when there is no separate description block.
    if len(body) == 1:
        text = _WS_RE.sub(" ", body[0])
        if _RECRUITING_INTRO_RE.match(text) and _RECRUITING_LINKS_RE.search(text):
            return False
    return True


# --- Visible HTML ------------------------------------------------------------

def _visible_description(soup: BeautifulSoup) -> list[Unit]:
    for container in soup.find_all(["main", "article"]):
        if is_hidden(container) or any(is_hidden(parent) for parent in container.parents):
            continue
        units = filter_sections(html_units(container, exclude=_DESCRIPTION_EXCLUDE))
        if _has_description(units):
            return units
    return []


def _ids_in_lines(lines: list[str]) -> list[str]:
    found: list[str] = []

    def add(value: str) -> None:
        value = value.rstrip(".-/")
        if any(ch.isdigit() for ch in value) and value not in found:
            found.append(value)

    for i, line in enumerate(lines):
        if _LABEL_ONLY_RE.fullmatch(line):
            # Label on its own line (e.g. <dt>Job ID</dt><dd>123</dd>).
            if i + 1 < len(lines) and _TOKEN_ONLY_RE.fullmatch(lines[i + 1]):
                add(lines[i + 1])
            continue
        for m in _INLINE_ID_RE.finditer(line):
            add(m["id"])
    return found


def visible_req_id(soup: BeautifulSoup) -> str:
    """A requisition ID shown on the page next to an explicit label; blank
    if there is none or the labels disagree."""
    body = soup.body or soup
    lines = [
        line.strip()
        for unit in html_units(body, exclude=frozenset({"form"}))
        for line in unit.text.split("\n")
        if line.strip()
    ]
    ids = _ids_in_lines(lines)
    return ids[0] if len(ids) == 1 else ""


# --- Entry point -------------------------------------------------------------

def extract_posting(page: str) -> PostingData:
    """Fields and cleaned description from a posting page's HTML."""
    soup = parse_html(page)
    fields = {"company": "", "role": "", "location": "", "req_id": ""}
    units: list[Unit] = []
    source = ""

    postings = jsonld_postings(soup)
    if postings:
        chosen = postings[0]
        for posting in postings:
            candidate = _description_units(posting.get("description"))
            # Role headings (Responsibilities, Qualifications) mark a real
            # description, whatever the metadata around it looks like.
            if not has_role_heading(candidate) and _is_placeholder(posting):
                continue
            if _has_description(candidate):
                chosen, units, source = posting, candidate, SOURCE_JSON_LD
                break
        fields = {
            "company": _company(chosen),
            "role": _text(chosen.get("title")),
            "location": _location(chosen),
            "req_id": _req_id(chosen),
        }

    if not units:
        units = _visible_description(soup)
        source = SOURCE_HTML if units else ""

    if not fields["req_id"]:
        fields["req_id"] = visible_req_id(soup)

    is_posting = source == SOURCE_JSON_LD or (bool(units) and has_role_heading(units))
    return PostingData(
        posting_text=render(units), source=source, is_posting=is_posting, **fields
    )
