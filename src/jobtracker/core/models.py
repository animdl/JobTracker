"""Application record, shared CSV schema, and field validation.

Every field is a plain ``str`` so values such as requisition ID ``0042``,
Unicode text, and multiline posting text/notes survive unchanged.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

# CSV headers, in file order, paired with the record attribute they map to.
_HEADER_FIELDS: tuple[tuple[str, str], ...] = (
    ("req id", "req_id"),
    ("company", "company"),
    ("role", "role"),
    ("location", "location"),
    ("applied on", "applied_on"),
    ("resume", "resume"),
    ("status", "status"),
    ("posting url", "posting_url"),
    ("posting text", "posting_text"),
    ("notes", "notes"),
)

HEADERS: tuple[str, ...] = tuple(header for header, _ in _HEADER_FIELDS)
FIELD_FOR_HEADER: dict[str, str] = dict(_HEADER_FIELDS)
HEADER_FOR_FIELD: dict[str, str] = {f: h for h, f in _HEADER_FIELDS}

RESUME_CHOICES: tuple[str, ...] = ("", "Cyber", "SE")
STATUS_VALUES: tuple[str, ...] = ("applied", "in progress", "offer", "rejected")
DEFAULT_STATUS = "applied"
DEFAULT_RESUME = ""

# Longest value any field may hold, in characters. Every save is checked
# against it, and the CSV reader accepts well beyond it, so anything this app
# writes can be read back.
MAX_FIELD_CHARS = 250_000

DATE_FORMAT = "%Y-%m-%d"
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@dataclass
class Record:
    """One job application. All fields are strings; blank means not set."""

    req_id: str = ""
    company: str = ""
    role: str = ""
    location: str = ""
    applied_on: str = ""
    resume: str = DEFAULT_RESUME
    status: str = DEFAULT_STATUS
    posting_url: str = ""
    posting_text: str = ""
    notes: str = ""

    def to_row(self) -> list[str]:
        """Values in ``HEADERS`` order, ready for ``csv.writer``."""
        return [getattr(self, FIELD_FOR_HEADER[h]) for h in HEADERS]

    def to_dict(self) -> dict[str, str]:
        """Mapping of CSV header to value."""
        return {h: getattr(self, FIELD_FOR_HEADER[h]) for h in HEADERS}

    @classmethod
    def from_row(cls, row: list[str] | tuple[str, ...]) -> Record:
        """Build from values in ``HEADERS`` order. Length must match."""
        if len(row) != len(HEADERS):
            raise ValueError(
                f"expected {len(HEADERS)} values, got {len(row)}"
            )
        return cls(**{FIELD_FOR_HEADER[h]: v for h, v in zip(HEADERS, row)})

    @classmethod
    def from_dict(cls, data: Mapping[str, str]) -> Record:
        """Build from a header-keyed mapping (e.g. ``csv.DictReader``).

        Missing headers become blank strings; unknown keys are rejected.
        """
        unknown = set(data) - set(HEADERS)
        if unknown:
            raise ValueError(f"unknown columns: {sorted(unknown)}")
        return cls(**{FIELD_FOR_HEADER[h]: data.get(h, "") for h in HEADERS})

    def copy(self, **changes: str) -> Record:
        return dataclasses.replace(self, **changes)


def today_str(today: _dt.date | None = None) -> str:
    """Local date as ``YYYY-MM-DD``."""
    return (today or _dt.date.today()).strftime(DATE_FORMAT)


def new_record(today: _dt.date | None = None) -> Record:
    """A blank application dated today, status ``applied``, blank resume."""
    return Record(applied_on=today_str(today))


def is_valid_date(value: str) -> bool:
    """True for a real calendar date in exact ``YYYY-MM-DD`` form."""
    if not _DATE_RE.fullmatch(value):
        return False
    try:
        _dt.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def is_valid_url(value: str) -> bool:
    """True for an ``http``/``https`` URL that has a host.

    Whitespace anywhere in the value makes it invalid.
    """
    if not value or any(ch.isspace() for ch in value):
        return False
    try:
        parts = urlsplit(value)
        parts.port  # raises ValueError for a malformed port
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)


def validate(record: Record) -> dict[str, str]:
    """Check a record; return ``{field name: message}`` (empty when valid).

    Required: ``posting_url`` and ``applied_on``. ``resume`` and ``status``
    must be one of the allowed choices. Other fields may be blank. Future
    dates are allowed. No field may exceed ``MAX_FIELD_CHARS`` characters.
    """
    errors: dict[str, str] = {}

    for header, attr in _HEADER_FIELDS:
        length = len(getattr(record, attr))
        if length > MAX_FIELD_CHARS:
            errors[attr] = (
                f"{header.capitalize()} is {length:,} characters; the limit is "
                f"{MAX_FIELD_CHARS:,}."
            )

    if not record.posting_url:
        errors["posting_url"] = "Posting URL is required."
    elif not is_valid_url(record.posting_url):
        errors["posting_url"] = (
            "Posting URL must be an http:// or https:// address with a host."
        )

    if not record.applied_on:
        errors["applied_on"] = "Applied-on date is required."
    elif not is_valid_date(record.applied_on):
        errors["applied_on"] = "Applied-on date must be a real date as YYYY-MM-DD."

    if record.resume not in RESUME_CHOICES:
        errors["resume"] = "Resume must be blank, Cyber, or SE."

    if record.status not in STATUS_VALUES:
        errors["status"] = (
            "Status must be one of: " + ", ".join(STATUS_VALUES) + "."
        )

    return errors
