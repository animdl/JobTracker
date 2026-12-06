"""Search, filtering, and sorting for the applications table.

Tk-free so it can be tested on its own: the UI builds a :class:`ViewState`
from its controls, calls :func:`build_view`, and renders the resulting
:class:`ViewRow` list. Each row keeps its original 0-based CSV position
(header excluded), which is how ``csv_store.edit`` / ``delete`` address it.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from jobtracker.core.models import STATUS_VALUES, Record

# Visible table columns: (record attribute, heading label).
COLUMNS: tuple[tuple[str, str], ...] = (
    ("company", "Company"),
    ("role", "Role"),
    ("location", "Location"),
    ("applied_on", "Applied Date"),
    ("resume", "Resume"),
    ("status", "Status"),
)
COLUMN_LABELS: dict[str, str] = dict(COLUMNS)

SORTABLE_COLUMNS: tuple[str, ...] = ("company", "location", "applied_on", "status")

# Fields searched by the search box. Posting text is deliberately excluded.
SEARCH_FIELDS: tuple[str, ...] = ("company", "role", "location", "req_id", "notes")

DEFAULT_SORT_COLUMN = "applied_on"

ARROW_UP = "▲"  # ▲
ARROW_DOWN = "▼"  # ▼

_STATUS_RANK: dict[str, int] = {s: i for i, s in enumerate(STATUS_VALUES)}


@dataclass(frozen=True)
class ViewState:
    """What the user asked to see.

    ``resume`` / ``status`` filters: ``None`` means All; for ``resume`` the
    empty string selects rows with a blank resume. ``sort_column`` ``None``
    means the default order (applied date ascending, no heading arrow).
    """

    query: str = ""
    resume: str | None = None
    status: str | None = None
    sort_column: str | None = None
    ascending: bool = True

    def toggle_sort(self, column: str) -> ViewState:
        """State after clicking ``column``'s heading: a new column starts
        ascending; clicking the active column flips the direction."""
        if column not in SORTABLE_COLUMNS:
            raise ValueError(f"column {column!r} is not sortable")
        if column == self.sort_column:
            return dataclasses.replace(self, ascending=not self.ascending)
        return dataclasses.replace(self, sort_column=column, ascending=True)


@dataclass(frozen=True)
class ViewRow:
    position: int  # original 0-based row position in the CSV
    record: Record


# --- Search and filters ------------------------------------------------------

def matches_query(record: Record, query: str) -> bool:
    """Case-insensitive substring match over :data:`SEARCH_FIELDS`.
    A blank query matches everything."""
    needle = query.strip().casefold()
    if not needle:
        return True
    return any(needle in getattr(record, f).casefold() for f in SEARCH_FIELDS)


def matches_filters(record: Record, state: ViewState) -> bool:
    if state.resume is not None and record.resume != state.resume:
        return False
    if state.status is not None and record.status != state.status:
        return False
    return True


# --- Sorting -----------------------------------------------------------------

def _is_blank(value: str) -> bool:
    return not value.strip()


def _sort_key(column: str) -> Callable[[ViewRow], object]:
    if column == "status":
        # Unknown statuses cannot reach here (the CSV is validated on open),
        # but rank them after the pipeline values rather than failing.
        return lambda row: (
            _STATUS_RANK.get(row.record.status, len(_STATUS_RANK)),
            row.record.status.casefold(),
        )
    return lambda row: getattr(row.record, column).casefold()


def sort_rows(rows: Sequence[ViewRow], column: str, ascending: bool) -> list[ViewRow]:
    """Sort by ``column``. Blanks go last in both directions, and rows that
    compare equal keep their incoming (file) order in both directions."""
    filled = [r for r in rows if not _is_blank(getattr(r.record, column))]
    blanks = [r for r in rows if _is_blank(getattr(r.record, column))]
    # list.sort is stable, including with reverse=True.
    filled.sort(key=_sort_key(column), reverse=not ascending)
    return filled + blanks


# --- Public entry points -----------------------------------------------------

def build_view(records: Sequence[Record], state: ViewState) -> list[ViewRow]:
    """Rows to display, in display order, each with its CSV position."""
    rows = [
        ViewRow(position=i, record=rec)
        for i, rec in enumerate(records)
        if matches_filters(rec, state) and matches_query(rec, state.query)
    ]
    if state.sort_column is None:
        return sort_rows(rows, DEFAULT_SORT_COLUMN, ascending=True)
    return sort_rows(rows, state.sort_column, state.ascending)


def heading_text(column: str, state: ViewState) -> str:
    """Heading label, with ▲/▼ on the actively sorted column."""
    label = COLUMN_LABELS[column]
    if column == state.sort_column:
        return f"{label} {ARROW_UP if state.ascending else ARROW_DOWN}"
    return label
