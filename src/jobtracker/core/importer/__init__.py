"""Posting import: download, extract and clean a job posting.

Tk-free; the editor (Step 8) calls :func:`fetch_posting` from a background
thread and, when :attr:`ImportResult.needs_paste` is true, offers a paste
dialog whose text goes through :func:`clean_pasted_text`. Per-site adapters
are not part of v1.
"""

from jobtracker.core.importer.cleanup import clean_description_html, clean_pasted_text
from jobtracker.core.importer.extract import PostingData, extract_posting
from jobtracker.core.importer.fetch import (
    IMPORTED_FIELDS,
    REQUEST_HEADERS,
    TIMEOUT_SECONDS,
    USER_AGENT,
    ImportResult,
    ImportStatus,
    fetch_posting,
)
from jobtracker.core.importer.job import ImportJob, apply_import, apply_paste

__all__ = [
    "IMPORTED_FIELDS",
    "ImportJob",
    "apply_import",
    "apply_paste",
    "REQUEST_HEADERS",
    "TIMEOUT_SECONDS",
    "USER_AGENT",
    "ImportResult",
    "ImportStatus",
    "PostingData",
    "clean_description_html",
    "clean_pasted_text",
    "extract_posting",
    "fetch_posting",
]
