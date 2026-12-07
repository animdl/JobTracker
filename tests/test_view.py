import pytest

from jobtracker.core.models import Record
from jobtracker.core.view import (
    ARROW_DOWN,
    ARROW_UP,
    SORTABLE_COLUMNS,
    ViewState,
    build_view,
    heading_text,
    matches_query,
)


def rec(**kw: str) -> Record:
    kw.setdefault("posting_url", "https://example.com/job")
    kw.setdefault("applied_on", "2026-01-01")
    return Record(**kw)


def positions(records, state=ViewState()):
    return [r.position for r in build_view(records, state)]


def companies(records, state):
    return [r.record.company for r in build_view(records, state)]


# --- Default order -------------------------------------------------------------

def test_default_order_is_oldest_first_with_file_order_ties():
    rows = [
        rec(company="c0", applied_on="2026-03-01"),
        rec(company="c1", applied_on="2026-01-15"),
        rec(company="c2", applied_on="2026-03-01"),
        rec(company="c3", applied_on="2026-01-15"),
    ]
    assert positions(rows) == [1, 3, 0, 2]
    # The default order shows no arrow on any heading.
    for column in SORTABLE_COLUMNS:
        text = heading_text(column, ViewState())
        assert ARROW_UP not in text and ARROW_DOWN not in text


def test_empty_input():
    assert build_view([], ViewState()) == []


# --- Sort toggling and arrows ------------------------------------------------------

def test_toggle_sort_first_click_ascending_then_flips():
    s = ViewState().toggle_sort("company")
    assert (s.sort_column, s.ascending) == ("company", True)
    s = s.toggle_sort("company")
    assert (s.sort_column, s.ascending) == ("company", False)
    s = s.toggle_sort("company")
    assert s.ascending is True
    # A different column starts ascending again.
    s = s.toggle_sort("company").toggle_sort("status")
    assert (s.sort_column, s.ascending) == ("status", True)


def test_toggle_sort_keeps_search_and_filters():
    s = ViewState(query="x", resume="SE", status="offer").toggle_sort("location")
    assert (s.query, s.resume, s.status) == ("x", "SE", "offer")


def test_toggle_sort_rejects_unsortable_column():
    with pytest.raises(ValueError):
        ViewState().toggle_sort("role")


def test_heading_arrows():
    s = ViewState(sort_column="company", ascending=True)
    assert heading_text("company", s) == f"Company {ARROW_UP}"
    assert heading_text("status", s) == "Status"
    s = ViewState(sort_column="applied_on", ascending=False)
    assert heading_text("applied_on", s) == f"Applied Date {ARROW_DOWN}"
    assert heading_text("company", s) == "Company"


# --- Text sorting ------------------------------------------------------------------

@pytest.mark.parametrize("column", ["company", "location"])
def test_text_sort_case_insensitive_blanks_last_both_directions(column):
    values = ["beta", "", "Alpha", "  ", "alpha", "Gamma", "BETA"]
    rows = [rec(**{column: v}) for v in values]

    asc = build_view(rows, ViewState(sort_column=column, ascending=True))
    assert [r.position for r in asc] == [2, 4, 0, 6, 5, 1, 3]

    desc = build_view(rows, ViewState(sort_column=column, ascending=False))
    # Ties keep file order in descending too; blanks stay last in file order.
    assert [r.position for r in desc] == [5, 0, 6, 2, 4, 1, 3]


def test_applied_date_sort_both_directions_with_ties():
    rows = [
        rec(applied_on="2026-02-01"),
        rec(applied_on="2025-12-31"),
        rec(applied_on="2026-02-01"),
        rec(applied_on="2026-10-05"),
    ]
    assert positions(rows, ViewState(sort_column="applied_on")) == [1, 0, 2, 3]
    assert positions(
        rows, ViewState(sort_column="applied_on", ascending=False)
    ) == [3, 0, 2, 1]


# --- Status sorting ----------------------------------------------------------------

def test_status_sort_uses_pipeline_order():
    statuses = ["rejected", "offer", "applied", "in progress", "applied", "rejected"]
    rows = [rec(status=s) for s in statuses]
    asc = build_view(rows, ViewState(sort_column="status"))
    assert [r.record.status for r in asc] == [
        "applied", "applied", "in progress", "offer", "rejected", "rejected",
    ]
    assert [r.position for r in asc] == [2, 4, 3, 1, 0, 5]

    desc = build_view(rows, ViewState(sort_column="status", ascending=False))
    assert [r.position for r in desc] == [0, 5, 1, 3, 2, 4]


def test_status_blank_sorts_last_both_directions():
    # Not valid in a saved CSV, but the view must still keep blanks last.
    rows = [rec(status=""), rec(status="offer"), rec(status="applied")]
    assert positions(rows, ViewState(sort_column="status")) == [2, 1, 0]
    assert positions(rows, ViewState(sort_column="status", ascending=False)) == [1, 2, 0]


# --- Search ------------------------------------------------------------------------

@pytest.mark.parametrize(
    "field", ["company", "role", "location", "req_id", "notes"]
)
def test_search_covers_fields_case_insensitively(field):
    r = rec(**{field: "Senior SecOps Engineer"})
    assert matches_query(r, "secops")
    assert matches_query(r, "  SECOPS ")
    assert not matches_query(r, "frontend")


def test_search_excludes_posting_text_and_url():
    r = rec(posting_text="kubernetes", posting_url="https://kubernetes.example/x")
    assert not matches_query(r, "kubernetes")


def test_blank_search_matches_everything():
    assert matches_query(rec(), "")
    assert matches_query(rec(), "   ")


def test_search_req_id_with_leading_zeros():
    rows = [rec(req_id="0042"), rec(req_id="42")]
    assert positions(rows, ViewState(query="0042")) == [0]


# --- Filters and combinations ----------------------------------------------------

def _mixed_rows():
    return [
        rec(company="Acme", resume="Cyber", status="applied", applied_on="2026-03-01"),
        rec(company="Beta", resume="SE", status="offer", applied_on="2026-01-01"),
        rec(company="acme labs", resume="", status="applied", applied_on="2026-02-01"),
        rec(company="Delta", resume="Cyber", status="rejected", applied_on="2026-01-01"),
        rec(company="Echo", resume="", status="in progress", notes="acme referral",
            applied_on="2026-04-01"),
    ]


def test_resume_filter_values():
    rows = _mixed_rows()
    assert positions(rows, ViewState(resume=None)) == [1, 3, 2, 0, 4]
    assert positions(rows, ViewState(resume="Cyber")) == [3, 0]
    assert positions(rows, ViewState(resume="SE")) == [1]
    assert positions(rows, ViewState(resume="")) == [2, 4]


def test_status_filter_values():
    rows = _mixed_rows()
    assert positions(rows, ViewState(status="applied")) == [2, 0]
    assert positions(rows, ViewState(status="in progress")) == [4]
    assert positions(rows, ViewState(status="offer")) == [1]
    assert positions(rows, ViewState(status="rejected")) == [3]


def test_search_and_filters_combine():
    rows = _mixed_rows()
    assert positions(rows, ViewState(query="acme")) == [2, 0, 4]
    assert positions(rows, ViewState(query="acme", resume="")) == [2, 4]
    assert positions(rows, ViewState(query="acme", status="applied")) == [2, 0]
    assert positions(rows, ViewState(query="acme", resume="", status="applied")) == [2]
    assert positions(rows, ViewState(query="acme", resume="SE")) == []


def test_filtered_and_sorted_rows_keep_csv_positions():
    rows = _mixed_rows()
    state = ViewState(query="acme", sort_column="company", ascending=False)
    view = build_view(rows, state)
    assert [(v.position, v.record.company) for v in view] == [
        (4, "Echo"), (2, "acme labs"), (0, "Acme"),
    ]
    for v in view:
        assert rows[v.position] is v.record


def test_positions_follow_view_changes():
    rows = _mixed_rows()
    state = ViewState()
    for change in (
        lambda s: s.toggle_sort("status"),
        lambda s: s.toggle_sort("status"),
        lambda s: ViewState(query="a", sort_column=s.sort_column, ascending=s.ascending),
        lambda s: s.toggle_sort("location"),
    ):
        state = change(state)
        for v in build_view(rows, state):
            assert rows[v.position] is v.record


def test_build_view_does_not_mutate_input():
    rows = _mixed_rows()
    before = list(rows)
    build_view(rows, ViewState(sort_column="company", ascending=False))
    assert rows == before
