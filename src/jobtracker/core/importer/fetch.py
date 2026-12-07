"""Download a posting page and turn it into an :class:`ImportResult`.

:func:`fetch_posting` blocks; the editor (Step 8) runs it in a background
thread. It never raises for network or page problems: those come back as a
result whose :attr:`ImportResult.needs_paste` tells the UI to offer the paste
fallback (network error or timeout, non-2xx status, or no description text,
which covers blocked and expired postings).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

import httpx

from jobtracker.core.importer.extract import extract_posting
from jobtracker.core.models import Record, is_valid_url

TIMEOUT_SECONDS = 15.0
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# Record fields an import fills in. The posting URL is the user's input and
# is never changed by an import.
IMPORTED_FIELDS: tuple[str, ...] = ("company", "role", "location", "req_id", "posting_text")


class ImportStatus(enum.Enum):
    OK = "ok"
    INVALID_URL = "invalid_url"  # not fetched; the UI validates first
    NETWORK_ERROR = "network_error"  # connection failure or timeout
    HTTP_ERROR = "http_error"  # non-2xx response
    NO_DESCRIPTION = "no_description"  # page fetched, no description text
    EXPIRED = "expired"  # redirected up to the job board: posting is gone


_PASTE_STATUSES = frozenset({
    ImportStatus.NETWORK_ERROR, ImportStatus.HTTP_ERROR, ImportStatus.NO_DESCRIPTION,
    ImportStatus.EXPIRED,
})


def _path_parts(url: httpx.URL) -> list[str]:
    return [p for p in url.path.split("/") if p]


_ERROR_FLAG_VALUES = frozenset({"true", "1", "yes"})


class RedirectSignal(enum.Enum):
    """How strongly the redirect chain says the posting is gone."""

    NONE = "none"
    # A page above the posting anywhere in the chain (/acme/jobs/123 ->
    # /acme). That is how boards answer an expired posting, but some pass
    # through or end on such a URL for a live one, so a final page that
    # reads as a job posting overrides it.
    WEAK = "weak"
    # An explicit error flag on any hop (Greenhouse's ?error=true).
    STRONG = "strong"


def _is_parent(asked: list[str], url: httpx.URL) -> bool:
    """``url`` is a page *above* the posting: ``/acme/jobs/123`` ->
    ``/acme`` or ``/``. Not when the query carries the part of the path
    that was dropped (``/jobs/42`` -> ``/jobs?gh_jid=42``): that still
    addresses the posting."""
    hop = _path_parts(url)
    if not (len(hop) < len(asked) and asked[: len(hop)] == hop):
        return False
    dropped = set(asked[len(hop):])
    return not any(value in dropped for value in url.params.values())


def _has_error_flag(url: httpx.URL) -> bool:
    return url.params.get("error", "").strip().lower() in _ERROR_FLAG_VALUES


def redirect_signal(requested: str, response: httpx.Response) -> RedirectSignal:
    """What the redirects followed say about the posting. Job boards answer
    an expired posting with a redirect to the board (often a 200 listing
    page instead of a 404), and the board may redirect again, e.g. to the
    employer's careers homepage, so every hop is checked, not just the final
    URL. Redirects that stay on the posting (another host, a trailing slash,
    added query parameters) are no signal."""
    if not response.history:
        return RedirectSignal.NONE
    asked = _path_parts(httpx.URL(requested))
    # history[0] is the request for ``requested`` itself; every later
    # response is an intermediate redirect target.
    targets = [r.url for r in response.history[1:]] + [response.url]
    if any(_has_error_flag(url) for url in targets):
        return RedirectSignal.STRONG
    if any(_is_parent(asked, url) for url in targets):
        return RedirectSignal.WEAK
    return RedirectSignal.NONE


@dataclass(frozen=True)
class ImportResult:
    """Outcome of an import. Field values are blank when unknown or
    uncertain. On ``NO_DESCRIPTION`` any fields that structured data did
    provide are still filled. ``message`` is user-facing for failures."""

    status: ImportStatus
    company: str = ""
    role: str = ""
    location: str = ""
    req_id: str = ""
    posting_text: str = ""
    source: str = ""  # where the description came from: json-ld or html
    message: str = ""
    http_status: int | None = None

    @property
    def ok(self) -> bool:
        return self.status is ImportStatus.OK

    @property
    def needs_paste(self) -> bool:
        """True when the UI should offer the paste fallback."""
        return self.status in _PASTE_STATUSES

    def fields(self) -> dict[str, str]:
        """Imported values keyed by :class:`Record` attribute name."""
        return {name: getattr(self, name) for name in IMPORTED_FIELDS}

    def apply_to(self, record: Record) -> Record:
        """A copy of ``record`` with the imported fields set (blank where
        the import found nothing). Other fields, including the posting URL,
        are unchanged."""
        return record.copy(**self.fields())


def fetch_posting(url: str, *, transport: httpx.BaseTransport | None = None) -> ImportResult:
    """GET ``url`` and extract the posting.

    Uses a normal browser User-Agent, a 15 second timeout and follows
    redirects. ``transport`` is for tests (e.g. ``httpx.MockTransport``).
    """
    if not is_valid_url(url):
        return ImportResult(
            ImportStatus.INVALID_URL,
            message="Posting URL must be an http:// or https:// address with a host.",
        )

    try:
        with httpx.Client(
            headers=REQUEST_HEADERS,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=True,
            transport=transport,
        ) as client:
            response = client.get(url)
    except httpx.TimeoutException:
        return ImportResult(
            ImportStatus.NETWORK_ERROR,
            message=f"The posting did not respond within {TIMEOUT_SECONDS:g} seconds.",
        )
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        return ImportResult(
            ImportStatus.NETWORK_ERROR, message=f"Could not download the posting: {exc}"
        )

    if not response.is_success:
        return ImportResult(
            ImportStatus.HTTP_ERROR,
            message=(
                f"The site answered with HTTP {response.status_code}; the posting "
                "may be blocked or expired."
            ),
            http_status=response.status_code,
        )

    expired = ImportResult(
        ImportStatus.EXPIRED,
        message=(
            f"The posting link redirected to {response.url}; the posting "
            "has probably expired or been removed."
        ),
        http_status=response.status_code,
    )
    signal = redirect_signal(url, response)
    if signal is RedirectSignal.STRONG:
        return expired

    try:
        data = extract_posting(response.text)
    except RecursionError:
        # Pathologically nested markup; treat as a page without a description.
        if signal is RedirectSignal.WEAK:
            return expired
        return ImportResult(
            ImportStatus.NO_DESCRIPTION,
            message="No job description was found on the page.",
            http_status=response.status_code,
        )

    # A weak signal stands unless the final page reads as a job posting:
    # structured JobPosting data, or visible text with role headings.
    # Visible text alone is not enough, since a board listing or careers
    # homepage has plenty of it.
    if signal is RedirectSignal.WEAK and not (data.is_posting and data.posting_text):
        return expired

    status = ImportStatus.OK if data.posting_text else ImportStatus.NO_DESCRIPTION
    return ImportResult(
        status,
        company=data.company,
        role=data.role,
        location=data.location,
        req_id=data.req_id,
        posting_text=data.posting_text,
        source=data.source,
        message="" if data.posting_text else "No job description was found on the page.",
        http_status=response.status_code,
    )
