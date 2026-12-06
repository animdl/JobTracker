import json

import pytest

from jobtracker.core import csv_store, recovery
from jobtracker.core.csv_store import (
    CSV_FILENAME,
    WriteStatus,
    append,
    open_or_create,
    read_snapshot,
)
from jobtracker.core.duplicates import find_duplicates
from jobtracker.core.models import Record
from jobtracker.core.recovery import (
    DRAFT_FILENAME,
    DraftError,
    DraftLoadError,
    DraftStatus,
    clear_draft,
    discard_draft,
    draft_path,
    has_draft,
    load_draft,
    replace_draft,
    save_draft,
)


def rec(n=1, **kw):
    base = dict(
        posting_url=f"https://example.com/jobs/{n}",
        applied_on="2026-01-0" + str(n % 9 + 1),
        company=f"Company {n}",
    )
    base.update(kw)
    return Record(**base)


def tricky():
    return rec(
        7,
        req_id="0042",
        company="Zürich Ämter — 東京 🚀",
        role='Engineer, "Senior"',
        location="Remote; Montréal, QC",
        resume="SE",
        status="in progress",
        posting_text="Line one\r\nLine two\n\n- bullet, with comma\n",
        notes="multi\nline note",
    )


def files_in(folder):
    return sorted(p.name for p in folder.iterdir())


@pytest.fixture
def dirs(tmp_path):
    install, target = tmp_path / "install", tmp_path / "target"
    install.mkdir()
    target.mkdir()
    return install, target


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(csv_store, "_sleep", lambda _s: None)


# --- Basic operations -------------------------------------------------------

def test_no_draft_initially(dirs):
    install, _ = dirs
    assert not has_draft(install)
    assert load_draft(install) is None
    assert clear_draft(install, None) is False
    discard_draft(install)  # missing draft is fine
    assert files_in(install) == []


def test_save_and_load_round_trip(dirs):
    install, _ = dirs
    result = save_draft(install, tricky())
    assert result.status is DraftStatus.SAVED and result.ok
    assert has_draft(install)
    assert files_in(install) == [DRAFT_FILENAME]  # temp file removed
    loaded = load_draft(install)
    assert loaded == result.draft
    assert loaded.record == tricky()
    # Loading does not remove the draft.
    assert has_draft(install)
    stored = json.loads(draft_path(install).read_text(encoding="utf-8"))
    assert stored["record"]["req id"] == "0042"


def test_save_refuses_to_overwrite(dirs):
    install, _ = dirs
    first = save_draft(install, rec(1))
    before = draft_path(install).read_bytes()
    second = save_draft(install, rec(2))
    assert second.status is DraftStatus.EXISTS
    assert second.draft is None and second.message
    assert draft_path(install).read_bytes() == before
    assert load_draft(install) == first.draft
    assert files_in(install) == [DRAFT_FILENAME]


def test_save_refuses_when_draft_appears_after_check(dirs, monkeypatch):
    install, _ = dirs
    real = recovery._rename_noreplace

    def race(src, dst):
        dst.write_bytes(b"other")
        real(src, dst)

    monkeypatch.setattr(recovery, "_rename_noreplace", race)
    result = save_draft(install, rec(1))
    assert result.status is DraftStatus.EXISTS
    assert draft_path(install).read_bytes() == b"other"
    assert files_in(install) == [DRAFT_FILENAME]


def test_replace_overwrites(dirs):
    install, _ = dirs
    first = save_draft(install, rec(1)).draft
    result = replace_draft(install, rec(2))
    assert result.ok
    assert result.draft.draft_id != first.draft_id
    assert load_draft(install) == result.draft
    assert load_draft(install).record == rec(2)
    assert files_in(install) == [DRAFT_FILENAME]


def test_replace_without_existing_draft_saves(dirs):
    install, _ = dirs
    result = replace_draft(install, rec(3))
    assert result.ok and load_draft(install).record == rec(3)


def test_failed_replace_keeps_old_draft(dirs, monkeypatch):
    install, _ = dirs
    first = save_draft(install, rec(1)).draft
    before = draft_path(install).read_bytes()

    def fail(src, dst):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(recovery, "_replace", fail)
    result = replace_draft(install, rec(2))
    assert result.status is DraftStatus.FAILED and result.message
    assert result.draft is None
    assert draft_path(install).read_bytes() == before
    assert load_draft(install) == first
    assert files_in(install) == [DRAFT_FILENAME]


def test_failed_staging_keeps_old_draft(dirs, monkeypatch):
    install, _ = dirs
    save_draft(install, rec(1))
    before = draft_path(install).read_bytes()

    def bad_fsync(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(recovery.os, "fsync", bad_fsync)
    result = replace_draft(install, rec(2))
    monkeypatch.undo()
    assert result.status is DraftStatus.FAILED
    assert draft_path(install).read_bytes() == before
    assert files_in(install) == [DRAFT_FILENAME]


def test_failed_save_without_existing_draft_writes_nothing(dirs, monkeypatch):
    install, _ = dirs

    def fail(src, dst):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(recovery, "_rename_noreplace", fail)
    result = save_draft(install, rec(1))
    assert result.status is DraftStatus.FAILED
    assert not has_draft(install)
    assert files_in(install) == []


def test_missing_install_dir_reports_failure(tmp_path):
    result = save_draft(tmp_path / "missing", rec(1))
    assert result.status is DraftStatus.FAILED and result.message


def test_discard(dirs):
    install, _ = dirs
    save_draft(install, rec(1))
    discard_draft(install)
    assert not has_draft(install)
    assert load_draft(install) is None
    assert files_in(install) == []


def test_discard_failure_raises(dirs, monkeypatch):
    install, _ = dirs
    save_draft(install, rec(1))

    def fail(self, missing_ok=False):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(recovery.Path, "unlink", fail)
    with pytest.raises(DraftError):
        discard_draft(install)
    monkeypatch.undo()
    assert has_draft(install)


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b"\xff\xfe",
        b"[]",
        json.dumps({"version": 1, "id": "x", "record": {"company": "A"}}).encode(),
        json.dumps({"version": 2, "id": "x", "record": rec(1).to_dict()}).encode(),
        json.dumps({"version": 1, "record": rec(1).to_dict()}).encode(),
        json.dumps(
            {"version": 1, "id": "x", "record": {**rec(1).to_dict(), "notes": 5}}
        ).encode(),
    ],
)
def test_malformed_draft_is_reported_and_discardable(dirs, payload):
    install, _ = dirs
    draft_path(install).write_bytes(payload)
    assert has_draft(install)
    with pytest.raises(DraftLoadError):
        load_draft(install)
    # Save refuses, clear leaves it, discard removes it.
    assert save_draft(install, rec(1)).status is DraftStatus.EXISTS
    assert draft_path(install).read_bytes() == payload
    discard_draft(install)
    assert not has_draft(install)


# --- Clearing only the associated draft --------------------------------------

def test_clear_removes_associated_draft(dirs):
    install, _ = dirs
    draft = save_draft(install, rec(1)).draft
    assert clear_draft(install, draft) is True
    assert not has_draft(install)


def test_unrelated_form_save_keeps_draft(dirs):
    install, _ = dirs
    save_draft(install, rec(1))
    before = draft_path(install).read_bytes()
    assert clear_draft(install, None) is False  # form with no draft
    assert draft_path(install).read_bytes() == before


def test_clear_keeps_newer_replacement_draft(dirs):
    install, _ = dirs
    old = save_draft(install, rec(1)).draft
    reopened = load_draft(install)
    assert reopened == old
    new = replace_draft(install, rec(2)).draft
    # The form that reopened the old draft saves successfully later.
    assert clear_draft(install, reopened) is False
    assert load_draft(install) == new


# --- End to end at the core boundary ----------------------------------------

def _seeded_target(target):
    snap = open_or_create(target)
    for n in (1, 2):
        snap = append(snap, rec(n)).snapshot
    return snap


def _fail_replace(src, dst):
    raise PermissionError(13, "locked by Excel")


def test_failed_csv_replace_then_draft_recovery(dirs, monkeypatch):
    install, target = dirs
    snap = _seeded_target(target)
    csv_before = (target / CSV_FILENAME).read_bytes()

    # A new application's form fails to save because the CSV is locked.
    submitted = tricky()
    monkeypatch.setattr(csv_store, "_replace", _fail_replace)
    result = append(snap, submitted)
    assert result.status is WriteStatus.FAILED
    assert (target / CSV_FILENAME).read_bytes() == csv_before
    assert files_in(target) == [CSV_FILENAME]

    saved = save_draft(install, submitted)
    assert saved.ok
    monkeypatch.undo()
    monkeypatch.setattr(csv_store, "_sleep", lambda _s: None)

    # Relaunch: the draft is recovered from disk with every submitted value.
    assert has_draft(install)
    draft = load_draft(install)
    assert draft.record == submitted
    assert (target / CSV_FILENAME).read_bytes() == csv_before

    # Reopen as a new application with a fresh snapshot, then save.
    fresh = read_snapshot(target)
    assert find_duplicates(draft.record, fresh.rows) == []
    ok = append(fresh, draft.record)
    assert ok.ok
    assert read_snapshot(target).rows == (rec(1), rec(2), submitted)
    assert clear_draft(install, draft) is True
    assert not has_draft(install)


def test_conflict_on_append_then_draft_recovery(dirs):
    install, target = dirs
    snap = _seeded_target(target)

    # Someone edits the CSV externally while the new-application form is open.
    path = target / CSV_FILENAME
    external = read_snapshot(target)
    assert append(external, rec(3)).ok
    csv_after_external = path.read_bytes()

    submitted = tricky()
    result = append(snap, submitted)
    assert result.status is WriteStatus.CONFLICT
    assert path.read_bytes() == csv_after_external

    assert save_draft(install, submitted).ok
    draft = load_draft(install)
    assert draft.record == submitted

    # The reopened form's fresh snapshot still detects later external changes.
    fresh = read_snapshot(target)
    path.write_bytes(path.read_bytes() + b'"x"\r\n')
    changed = path.read_bytes()
    assert append(fresh, draft.record).status is WriteStatus.CONFLICT
    assert path.read_bytes() == changed
    # The draft survives the failed reopen attempt.
    assert load_draft(install) == draft


def test_reopened_draft_runs_duplicate_check_against_fresh_snapshot(dirs):
    install, target = dirs
    snap = _seeded_target(target)
    submitted = rec(9, req_id="R1")
    assert save_draft(install, submitted).ok

    # After the draft was stored, a matching row was added elsewhere.
    assert append(snap, rec(10, posting_url=submitted.posting_url)).ok
    draft = load_draft(install)
    fresh = read_snapshot(target)
    matches = find_duplicates(draft.record, fresh.rows)
    assert [m.position for m in matches] == [2]


def test_second_failure_with_existing_draft_needs_replace(dirs, monkeypatch):
    install, target = dirs
    snap = _seeded_target(target)
    monkeypatch.setattr(csv_store, "_replace", _fail_replace)

    assert append(snap, rec(5)).status is WriteStatus.FAILED
    first = save_draft(install, rec(5)).draft
    assert append(snap, rec(6)).status is WriteStatus.FAILED
    # Save refuses; the UI asks, and on approval calls replace.
    assert save_draft(install, rec(6)).status is DraftStatus.EXISTS
    assert load_draft(install) == first
    replaced = replace_draft(install, rec(6))
    assert replaced.ok and load_draft(install).record == rec(6)


def test_unrelated_successful_save_keeps_draft(dirs):
    install, target = dirs
    snap = _seeded_target(target)
    draft = save_draft(install, rec(5)).draft
    # A different new application (not reopened from the draft) saves fine.
    assert append(snap, rec(6)).ok
    assert clear_draft(install, None) is False
    assert load_draft(install) == draft
