"""Save, delete, and recovery flows behind the editor dialog (Tk-free)."""

import os

import pytest

from jobtracker.core import csv_store, recovery
from jobtracker.core.csv_store import WriteStatus, append, open_or_create, read_snapshot
from jobtracker.core.editing import (
    EditorSession,
    RecoveryStatus,
    check_current,
    store_recovery_draft,
)
from jobtracker.core.models import Record
from jobtracker.core.recovery import load_draft, save_draft


def rec(n=1, **kw):
    base = dict(
        posting_url=f"https://example.com/jobs/{n}",
        applied_on="2026-01-0" + str(n % 9 + 1),
        company=f"Company {n}",
    )
    base.update(kw)
    return Record(**base)


@pytest.fixture
def dirs(tmp_path):
    install, target = tmp_path / "install", tmp_path / "target"
    install.mkdir()
    target.mkdir()
    return install, target


@pytest.fixture
def three(dirs):
    """A CSV with three rows; returns (install, target, snapshot)."""
    install, target = dirs
    snap = open_or_create(target)
    for n in (1, 2, 3):
        snap = append(snap, rec(n)).snapshot
    return install, target, snap


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(csv_store, "_sleep", lambda _s: None)


def external_append(target, n=9):
    """Simulate another program changing the CSV."""
    append(read_snapshot(target), rec(n))


def lock_csv(monkeypatch):
    """Every replace of applications.csv fails, as if Excel held it open."""

    def locked(_src, _dst):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(csv_store, "_replace", locked)


def fail_draft_writes(monkeypatch):
    def broken_write(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(recovery, "_rename_noreplace", broken_write)
    monkeypatch.setattr(recovery, "_replace", broken_write)


def never_asked():
    raise AssertionError("should not ask to replace the draft")


# --- Opening -------------------------------------------------------------------

def test_check_current_detects_stale_display(three):
    _, target, snap = three
    assert check_current(snap).stale is False
    external_append(target)
    check = check_current(snap)
    assert check.stale is True
    assert len(check.snapshot.rows) == 4


def test_check_current_missing_file_raises(three):
    _, target, snap = three
    (target / "applications.csv").unlink()
    with pytest.raises(csv_store.CsvOpenError):
        check_current(snap)


def test_for_row_binds_original_position(three):
    install, _, snap = three
    session = EditorSession.for_row(install, snap, 1)
    assert not session.is_new
    assert session.original == rec(2)
    with pytest.raises(IndexError):
        EditorSession.for_row(install, snap, 3)


# --- Validation and duplicates ---------------------------------------------------

def test_validation_uses_shared_rules_and_allows_future_dates(three):
    install, _, snap = three
    session = EditorSession.new(install, snap)
    assert set(session.validate(Record(applied_on=""))) == {"posting_url", "applied_on"}
    assert session.validate(rec(5, applied_on="2099-12-31")) == {}


def test_new_form_reports_every_duplicate(three):
    install, _, snap = three
    snap = append(snap, rec(4, company="Acme", req_id="0042")).snapshot
    session = EditorSession.new(install, snap)
    # Matches row 0 by URL and row 3 by company + req ID.
    candidate = rec(
        5,
        posting_url="HTTPS://EXAMPLE.com/jobs/1/?utm_source=x",
        company=" acme ",
        req_id="0042",
    )
    matches = session.duplicates(candidate)
    assert [(m.position, m.by_url, m.by_company_req) for m in matches] == [
        (0, True, False),
        (3, False, True),
    ]


def test_edit_excludes_its_own_row(three):
    install, _, snap = three
    session = EditorSession.for_row(install, snap, 1)
    assert session.duplicates(rec(2, notes="changed")) == []
    # ...but still reports other rows.
    assert [m.position for m in session.duplicates(rec(1))] == [0]


def test_override_still_conflict_checks_against_form_snapshot(three):
    install, target, snap = three
    session = EditorSession.new(install, snap)
    candidate = rec(1)  # duplicate of row 0; user picks Save anyway
    assert session.duplicates(candidate)
    external_append(target)
    before = (target / "applications.csv").read_bytes()
    result = session.write(candidate)
    assert result.status is WriteStatus.CONFLICT
    assert (target / "applications.csv").read_bytes() == before


# --- Successful saves -------------------------------------------------------------

def test_new_save_appends_and_override_writes_duplicate(three):
    install, target, snap = three
    session = EditorSession.new(install, snap)
    result = session.write(rec(1, notes="line 1\nline 2"))
    assert result.ok
    rows = read_snapshot(target).rows
    assert len(rows) == 4 and rows[3].notes == "line 1\nline 2"


def test_edit_save_replaces_bound_row(three):
    install, target, snap = three
    session = EditorSession.for_row(install, snap, 2)
    assert session.write(rec(3, status="offer")).ok
    rows = read_snapshot(target).rows
    assert [r.status for r in rows] == ["applied", "applied", "offer"]


def test_recovered_form_clears_its_draft_after_save(three):
    install, _, snap = three
    draft = save_draft(install, rec(7)).draft
    session = EditorSession.new(install, snap, draft=draft)
    assert session.write(draft.record).ok
    assert session.clear_associated_draft() is None
    assert load_draft(install) is None


def test_successful_save_keeps_unrelated_draft(three):
    install, _, snap = three
    other = save_draft(install, rec(7)).draft
    session = EditorSession.new(install, snap)
    assert session.write(rec(5)).ok
    assert session.clear_associated_draft() is None
    assert load_draft(install) == other


def test_clear_failure_is_reported_not_raised(three, monkeypatch):
    install, _, snap = three
    draft = save_draft(install, rec(7)).draft
    session = EditorSession.new(install, snap, draft=draft)
    assert session.write(draft.record).ok

    def fail(_path):
        raise recovery.DraftError("locked")

    monkeypatch.setattr(recovery, "_unlink", fail)
    assert session.clear_associated_draft() == "locked"


# --- New application failures and recovery -------------------------------------

@pytest.mark.parametrize("failure", ["conflict", "locked"])
def test_new_failure_stores_draft_and_keeps_csv(three, monkeypatch, failure):
    install, target, snap = three
    session = EditorSession.new(install, snap)
    if failure == "conflict":
        external_append(target)
    else:
        lock_csv(monkeypatch)
    before = (target / "applications.csv").read_bytes()

    result = session.write(rec(5))
    assert result.status is (
        WriteStatus.CONFLICT if failure == "conflict" else WriteStatus.FAILED
    )
    assert not session.saving_disabled  # new forms keep Save enabled
    assert (target / "applications.csv").read_bytes() == before

    outcome = store_recovery_draft(session, rec(5), confirm_replace=never_asked)
    assert outcome.status is RecoveryStatus.STORED
    stored = load_draft(install)
    assert stored.record == rec(5)
    assert session.draft == stored


def test_second_failure_asks_before_replacing_other_draft(three, monkeypatch):
    install, _, snap = three
    old = save_draft(install, rec(7)).draft
    lock_csv(monkeypatch)
    session = EditorSession.new(install, snap)
    assert not session.write(rec(5)).ok

    asked = []
    outcome = store_recovery_draft(
        session, rec(5), confirm_replace=lambda: asked.append(1) or False
    )
    assert asked == [1]
    assert outcome.status is RecoveryStatus.DECLINED
    assert load_draft(install) == old
    assert session.draft is None

    outcome = store_recovery_draft(session, rec(5), confirm_replace=lambda: True)
    assert outcome.status is RecoveryStatus.STORED
    assert load_draft(install).record == rec(5)


def test_unreadable_draft_counts_as_another_draft(three):
    install, _, snap = three
    recovery.draft_path(install).write_text("not json", encoding="utf-8")
    session = EditorSession.new(install, snap)
    asked = []
    outcome = store_recovery_draft(
        session, rec(5), confirm_replace=lambda: asked.append(1) or False
    )
    assert asked == [1] and outcome.status is RecoveryStatus.DECLINED
    assert recovery.draft_path(install).read_text(encoding="utf-8") == "not json"


def test_recovered_form_replaces_its_own_draft_without_asking(three, monkeypatch):
    install, _, snap = three
    draft = save_draft(install, rec(7)).draft
    lock_csv(monkeypatch)
    session = EditorSession.new(install, snap, draft=draft)
    edited = draft.record.copy(notes="edited after reopening")
    assert not session.write(edited).ok

    outcome = store_recovery_draft(session, edited, confirm_replace=never_asked)
    assert outcome.status is RecoveryStatus.STORED
    stored = load_draft(install)
    assert stored.record == edited
    assert session.draft == stored


def test_draft_write_failure_keeps_old_draft(three, monkeypatch):
    install, _, snap = three
    old = save_draft(install, rec(7)).draft
    lock_csv(monkeypatch)
    fail_draft_writes(monkeypatch)
    session = EditorSession.new(install, snap)
    assert not session.write(rec(5)).ok
    outcome = store_recovery_draft(session, rec(5), confirm_replace=lambda: True)
    assert outcome.status is RecoveryStatus.FAILED
    assert "disk full" in outcome.message
    assert load_draft(install) == old


def test_draft_write_failure_with_no_draft(three, monkeypatch):
    install, _, snap = three
    fail_draft_writes(monkeypatch)
    session = EditorSession.new(install, snap)
    outcome = store_recovery_draft(session, rec(5), confirm_replace=never_asked)
    assert outcome.status is RecoveryStatus.FAILED
    assert not recovery.has_draft(install)


# --- Edit failures ----------------------------------------------------------------

def test_edit_write_failure_keeps_saving_enabled_then_succeeds(three, monkeypatch):
    install, target, snap = three
    session = EditorSession.for_row(install, snap, 0)
    lock_csv(monkeypatch)
    result = session.write(rec(1, notes="mine"))
    assert result.status is WriteStatus.FAILED
    assert not session.saving_disabled

    monkeypatch.setattr(csv_store, "_replace", os.replace)  # file is free again
    assert session.write(rec(1, notes="mine")).ok
    assert read_snapshot(target).rows[0].notes == "mine"
    assert not recovery.has_draft(install)


def test_edit_conflict_disables_saving_and_writes_no_draft(three):
    install, target, snap = three
    session = EditorSession.for_row(install, snap, 0)
    external_append(target)
    result = session.write(rec(1, notes="mine"))
    assert result.status is WriteStatus.CONFLICT
    assert session.saving_disabled
    with pytest.raises(RuntimeError):
        session.write(rec(1))
    with pytest.raises(RuntimeError):
        session.delete()
    with pytest.raises(RuntimeError):
        store_recovery_draft(session, rec(1), confirm_replace=never_asked)
    assert not recovery.has_draft(install)


# --- Delete ---------------------------------------------------------------------

def test_delete_removes_bound_row(three):
    install, target, snap = three
    session = EditorSession.for_row(install, snap, 1)
    assert session.delete().ok
    assert [r.company for r in read_snapshot(target).rows] == ["Company 1", "Company 3"]


def test_new_form_cannot_delete(three):
    install, _, snap = three
    with pytest.raises(RuntimeError):
        EditorSession.new(install, snap).delete()


@pytest.mark.parametrize("failure", ["conflict", "locked"])
def test_failed_delete_leaves_csv_and_unrelated_draft(three, monkeypatch, failure):
    install, target, snap = three
    other = save_draft(install, rec(7)).draft
    session = EditorSession.for_row(install, snap, 1)
    if failure == "conflict":
        external_append(target)
    else:
        lock_csv(monkeypatch)
    before = (target / "applications.csv").read_bytes()

    result = session.delete()
    assert not result.ok
    assert (target / "applications.csv").read_bytes() == before
    assert load_draft(install) == other
    assert session.saving_disabled is (failure == "conflict")
