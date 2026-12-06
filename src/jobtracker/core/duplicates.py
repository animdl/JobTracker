"""Duplicate detection for application records.

Normalization is used for comparison only; stored values are never changed.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from jobtracker.core.models import Record

# Tracking parameters ignored when comparing URLs (names compared case-insensitively).
_IGNORED_PARAMS = frozenset({"gh_src", "source", "ref"})
_IGNORED_PREFIX = "utm_"


@dataclass(frozen=True)
class DuplicateMatch:
    """An existing row that matches the candidate record."""

    position: int  # 0-based index of the data row in the CSV (header excluded)
    record: Record
    by_url: bool
    by_company_req: bool


def _is_ignored_param(segment: str) -> bool:
    name = unquote_plus(segment.partition("=")[0]).lower()
    return name in _IGNORED_PARAMS or name.startswith(_IGNORED_PREFIX)


def normalize_url(url: str) -> str:
    """Comparison key for a posting URL.

    Lowercases scheme and host, strips trailing ``/`` from the path, and drops
    ``utm_*``, ``gh_src``, ``source`` and ``ref`` query parameters. User info,
    port, other query parameters (in their original order and encoding) and
    the fragment are kept as-is. Returns ``""`` for a blank URL.
    """
    url = url.strip()
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    userinfo, at, hostport = parts.netloc.rpartition("@")
    netloc = f"{userinfo}{at}{hostport.lower()}"
    path = parts.path.rstrip("/")
    query = "&".join(
        seg for seg in parts.query.split("&") if seg and not _is_ignored_param(seg)
    )
    return urlunsplit((parts.scheme.lower(), netloc, path, query, parts.fragment))


def normalize_company(company: str) -> str:
    """Casefold and collapse surrounding/repeated whitespace."""
    return " ".join(company.casefold().split())


def _company_req_key(record: Record) -> tuple[str, str] | None:
    company = normalize_company(record.company)
    if not company or not record.req_id.strip():
        return None
    return company, record.req_id


def find_duplicates(
    candidate: Record,
    existing: Sequence[Record] | Iterable[Record],
    exclude_position: int | None = None,
) -> list[DuplicateMatch]:
    """Return every existing row that duplicates ``candidate``.

    A row matches when its normalized posting URL equals the candidate's, or
    when normalized company and requisition ID both match (both requisition
    IDs non-blank and exactly equal as strings). ``exclude_position`` skips
    the row being edited. Results are in CSV order.
    """
    cand_url = normalize_url(candidate.posting_url)
    cand_key = _company_req_key(candidate)

    matches: list[DuplicateMatch] = []
    for position, row in enumerate(existing):
        if position == exclude_position:
            continue
        by_url = bool(cand_url) and normalize_url(row.posting_url) == cand_url
        by_key = cand_key is not None and _company_req_key(row) == cand_key
        if by_url or by_key:
            matches.append(DuplicateMatch(position, row, by_url, by_key))
    return matches
