import codecs
import csv
import hashlib
import io

import pytest

from jobtracker.core import csv_store
from jobtracker.core.csv_store import (
    CSV_FILENAME,
    CsvOpenError,
    WriteStatus,
    activate_folder,
    append,
    delete,
    edit,
    open_or_create,
    read_snapshot,
)
from jobtracker.core.models import HEADERS, MAX_FIELD_CHARS, Record
from jobtracker.core.settings import load_settings, settings_path

BOM = codecs.BOM_UTF8
HEADER_LINE = ",".join(f'"{h}"' for h in HEADERS) + "\r\n"


def rec(n=1, **kw):
    base = dict(
        posting_url=f"https://example.com/jobs/{n}",
        applied_on="2026-01-0" + str(n % 9 + 1),
        company=f"Company {n}",
    )
    base.update(kw)
    return Record(**base)


def csv_bytes(rows, *, bom=True, header=HEADERS, quote=csv.QUOTE_ALL):
    buf = io.StringIO(newline="")
    w = csv.writer(buf, quoting=quote)
    w.writerow(header)
    for r in rows:
        w.writerow(r.to_row() if isinstance(r, Record) else r)
    data = buf.getvalue().encode("utf-8")
    return (BOM + data) if bom else data


def files_in(folder):
    return sorted(p.name for p in folder.iterdir())


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    sleeps = []
    monkeypatch.setattr(csv_store, "_sleep", sleeps.append)
    return sleeps


# --- First use and opening ---------------------------------------------------

def test_first_use_creates_header_only_bom_csv(tmp_path):
    snap = open_or_create(tmp_path)
    data = (tmp_path / CSV_FILENAME).read_bytes()
    assert data == BOM + HEADER_LINE.encode("utf-8")
    assert snap.rows == ()
    assert snap.path == tmp_path / CSV_FILENAME
    assert snap.sha256 == hashlib.sha256(data).hexdigest()
    assert files_in(tmp_path) == [CSV_FILENAME]


def test_open_missing_folder_errors(tmp_path):
    with pytest.raises(CsvOpenError, match="does not exist"):
        open_or_create(tmp_path / "missing")


def test_read_snapshot_does_not_create(tmp_path):
    with pytest.raises(CsvOpenError):
        read_snapshot(tmp_path)
    assert files_in(tmp_path) == []


@pytest.mark.parametrize("bom", [True, False])
def test_open_existing_does_not_rewrite(tmp_path, bom):
    # Minimal quoting and no BOM differ from what we'd write: must stay as-is.
    data = csv_bytes([rec(1), rec(2)], bom=bom, quote=csv.QUOTE_MINIMAL)
    path = tmp_path / CSV_FILENAME
    path.write_bytes(data)
    mtime = path.stat().st_mtime_ns
    snap = open_or_create(tmp_path)
    assert snap.rows == (rec(1), rec(2))
    assert snap.sha256 == hashlib.sha256(data).hexdigest()
    assert path.read_bytes() == data
    assert path.stat().st_mtime_ns == mtime
    assert files_in(tmp_path) == [CSV_FILENAME]


def test_activate_folder_persists_after_success(tmp_path):
    install, target = tmp_path / "install", tmp_path / "target"
    install.mkdir()
    target.mkdir()
    snap = activate_folder(install, target)
    assert snap.rows == ()
    assert load_settings(install).target_folder == target.resolve()


def test_activate_folder_invalid_candidate_keeps_settings(tmp_path):
    install, good, bad = tmp_path / "install", tmp_path / "good", tmp_path / "bad"
    for d in (install, good, bad):
        d.mkdir()
    activate_folder(install, good)
    before = settings_path(install).read_bytes()
    bad_data = csv_bytes([], header=("wrong",) * len(HEADERS))
    (bad / CSV_FILENAME).write_bytes(bad_data)
    with pytest.raises(CsvOpenError):
        activate_folder(install, bad)
    assert settings_path(install).read_bytes() == before
    assert (bad / CSV_FILENAME).read_bytes() == bad_data


# --- Refusal and byte preservation ----------------------------------------

def _assert_refused(tmp_path, data, match):
    path = tmp_path / CSV_FILENAME
    path.write_bytes(data)
    with pytest.raises(CsvOpenError, match=match):
        open_or_create(tmp_path)
    assert path.read_bytes() == data
    assert files_in(tmp_path) == [CSV_FILENAME]


@pytest.mark.parametrize(
    "header",
    [
        HEADERS[::-1],  # wrong order
        HEADERS[:-1],  # missing column
        (*HEADERS, "extra"),
        tuple(h.title() for h in HEADERS),  # wrong case
    ],
)
def test_wrong_header_refused(tmp_path, header):
    _assert_refused(tmp_path, csv_bytes([], header=header), "unexpected header")


def test_empty_file_refused(tmp_path):
    _assert_refused(tmp_path, b"", "empty")
    _assert_refused(tmp_path, BOM, "empty")


@pytest.mark.parametrize(
    "row", [rec(1).to_row()[:-1], [*rec(1).to_row(), "extra"], []]
)
def test_wrong_field_count_refused(tmp_path, row):
    _assert_refused(tmp_path, csv_bytes([rec(2), row]), "record 2.*fields")


def test_malformed_quoting_refused(tmp_path):
    good = csv_bytes([rec(1)])
    bad_line = b'"0042","Acme"x,"r","l","2026-01-01","","applied","https://a.b","",""\r\n'
    _assert_refused(tmp_path, good + bad_line, "well-formed")


def test_unterminated_quote_refused(tmp_path):
    good = csv_bytes([rec(1)])
    _assert_refused(tmp_path, good + b'"0042,"Acme\r\n', "well-formed")


def test_unknown_status_refused(tmp_path):
    _assert_refused(
        tmp_path, csv_bytes([rec(1), rec(2, status="ghosted")]), "record 2.*status"
    )


@pytest.mark.parametrize(
    "bad",
    [
        dict(resume="Other"),
        dict(posting_url=""),
        dict(posting_url="ftp://example.com"),
        dict(applied_on="2026-2-30"),
        dict(applied_on=""),
    ],
)
def test_invalid_required_fields_and_choices_refused(tmp_path, bad):
    _assert_refused(tmp_path, csv_bytes([rec(1, **bad)]), "record 1 .*invalid")


def test_invalid_utf8_refused(tmp_path):
    _assert_refused(tmp_path, csv_bytes([rec(1)]) + b"\xff\xfe", "UTF-8")


# --- Encoding round trips -------------------------------------------------

def tricky():
    return rec(
        1,
        req_id="0042",
        company="Zürich Ämter — 東京 🚀",
        role='Engineer, "Senior"',
        location="Remote; Montréal, QC",
        resume="Cyber",
        status="in progress",
        posting_text="Line one\r\nLine two\n\n- bullet, with comma\n",
        notes="multi\nline \"quoted\" note",
    )


def test_written_file_is_bom_and_fully_quoted(tmp_path):
    snap = open_or_create(tmp_path)
    r = rec(1, req_id="007")
    result = append(snap, r)
    assert result.ok
    data = (tmp_path / CSV_FILENAME).read_bytes()
    assert data.startswith(BOM) and not data.startswith(BOM + BOM)
    lines = data[len(BOM):].decode("utf-8").split("\r\n")
    assert lines[0] == HEADER_LINE.rstrip("\r\n")
    assert lines[1] == ",".join(f'"{v}"' for v in r.to_row())
    assert result.snapshot.sha256 == hashlib.sha256(data).hexdigest()


def test_round_trip_multiline_unicode_leading_zeros(tmp_path):
    snap = open_or_create(tmp_path)
    r = tricky()
    result = append(snap, r)
    assert result.ok
    reread = read_snapshot(tmp_path)
    assert reread.rows == (r,)
    assert reread.rows[0].req_id == "0042"
    assert reread == result.snapshot


@pytest.mark.parametrize("bom", [True, False])
def test_read_bom_and_plain_utf8(tmp_path, bom):
    (tmp_path / CSV_FILENAME).write_bytes(csv_bytes([tricky()], bom=bom))
    assert read_snapshot(tmp_path).rows == (tricky(),)


def test_rewrite_of_plain_utf8_file_adds_bom(tmp_path):
    (tmp_path / CSV_FILENAME).write_bytes(csv_bytes([rec(1)], bom=False))
    snap = read_snapshot(tmp_path)
    assert append(snap, rec(2)).ok
    data = (tmp_path / CSV_FILENAME).read_bytes()
    assert data.startswith(BOM)
    assert read_snapshot(tmp_path).rows == (rec(1), rec(2))


# --- Append / edit / delete ----------------------------------------------

@pytest.fixture
def three(tmp_path):
    snap = open_or_create(tmp_path)
    for n in (1, 2, 3):
        snap = append(snap, rec(n)).snapshot
    return snap


def test_append(three, tmp_path):
    result = append(three, rec(4))
    assert result.status is WriteStatus.OK
    assert read_snapshot(tmp_path).rows == (rec(1), rec(2), rec(3), rec(4))
    assert files_in(tmp_path) == [CSV_FILENAME]


def test_edit_by_original_position(three, tmp_path):
    changed = rec(2, notes="edited", status="offer")
    result = edit(three, 1, changed)
    assert result.ok
    assert read_snapshot(tmp_path).rows == (rec(1), changed, rec(3))
    assert result.snapshot.rows == (rec(1), changed, rec(3))


def test_delete_by_original_position(three, tmp_path):
    result = delete(three, 0)
    assert result.ok
    assert read_snapshot(tmp_path).rows == (rec(2), rec(3))


def test_positions_are_csv_order_not_view_order(three, tmp_path):
    # A view sorted descending shows rec(3) first, but it is CSV position 2.
    view = sorted(enumerate(three.rows), key=lambda p: p[1].company, reverse=True)
    position, shown = view[0]
    assert shown == rec(3) and position == 2
    assert delete(three, position).ok
    assert read_snapshot(tmp_path).rows == (rec(1), rec(2))


def test_bad_position_and_invalid_record_rejected(three, tmp_path):
    before = (tmp_path / CSV_FILENAME).read_bytes()
    with pytest.raises(IndexError):
        edit(three, 3, rec(9))
    with pytest.raises(IndexError):
        delete(three, -1)
    with pytest.raises(ValueError):
        append(three, rec(9, status="ghosted"))
    assert (tmp_path / CSV_FILENAME).read_bytes() == before


# --- Conflicts -------------------------------------------------------------

def _external_change(tmp_path):
    path = tmp_path / CSV_FILENAME
    path.write_bytes(path.read_bytes() + b'"x"\r\n')  # any byte change
    return path.read_bytes()


@pytest.mark.parametrize(
    "op",
    [
        lambda s: append(s, rec(9)),
        lambda s: edit(s, 0, rec(9)),
        lambda s: delete(s, 0),
    ],
    ids=["append", "edit", "delete"],
)
def test_change_after_snapshot_is_conflict(three, tmp_path, op):
    changed = _external_change(tmp_path)
    result = op(three)
    assert result.status is WriteStatus.CONFLICT
    assert result.snapshot is None and result.message
    assert (tmp_path / CSV_FILENAME).read_bytes() == changed
    assert files_in(tmp_path) == [CSV_FILENAME]


def test_missing_file_is_conflict(three, tmp_path):
    (tmp_path / CSV_FILENAME).unlink()
    result = append(three, rec(9))
    assert result.status is WriteStatus.CONFLICT
    assert files_in(tmp_path) == []


def test_stale_snapshot_after_own_write_is_conflict(three):
    assert append(three, rec(4)).ok
    assert append(three, rec(5)).status is WriteStatus.CONFLICT


# --- Replacement failures and retry ---------------------------------------

class FlakyReplace:
    """Fails the first ``failures`` calls with ``exc``, then really replaces."""

    def __init__(self, failures, exc=PermissionError(13, "in use"), on_fail=None):
        self.failures = failures
        self.exc = exc
        self.on_fail = on_fail
        self.calls = 0

    def __call__(self, src, dst):
        self.calls += 1
        if self.calls <= self.failures:
            if self.on_fail:
                self.on_fail()
            raise self.exc
        csv_store.os.replace(src, dst)


def test_retry_succeeds_after_one_permission_error(three, tmp_path, monkeypatch, no_sleep):
    flaky = FlakyReplace(1)
    monkeypatch.setattr(csv_store, "_replace", flaky)
    result = append(three, rec(4))
    assert result.ok
    assert flaky.calls == 2
    assert no_sleep == [0.5]
    assert read_snapshot(tmp_path).rows == (*three.rows, rec(4))
    assert files_in(tmp_path) == [CSV_FILENAME]


@pytest.mark.parametrize(
    "op",
    [
        lambda s: append(s, rec(9)),
        lambda s: edit(s, 1, rec(9)),
        lambda s: delete(s, 1),
    ],
    ids=["append", "edit", "delete"],
)
def test_exhausted_retry_is_write_failure(three, tmp_path, monkeypatch, no_sleep, op):
    before = (tmp_path / CSV_FILENAME).read_bytes()
    flaky = FlakyReplace(2)
    monkeypatch.setattr(csv_store, "_replace", flaky)
    result = op(three)
    assert result.status is WriteStatus.FAILED
    assert result.message and result.snapshot is None
    assert flaky.calls == 2 and no_sleep == [0.5]
    assert (tmp_path / CSV_FILENAME).read_bytes() == before
    assert files_in(tmp_path) == [CSV_FILENAME]  # staging file removed


def test_non_permission_error_fails_without_retry(three, tmp_path, monkeypatch, no_sleep):
    before = (tmp_path / CSV_FILENAME).read_bytes()
    flaky = FlakyReplace(1, exc=OSError(5, "I/O error"))
    monkeypatch.setattr(csv_store, "_replace", flaky)
    result = append(three, rec(9))
    assert result.status is WriteStatus.FAILED
    assert flaky.calls == 1 and no_sleep == []
    assert (tmp_path / CSV_FILENAME).read_bytes() == before
    assert files_in(tmp_path) == [CSV_FILENAME]


def test_change_during_retry_delay_prevents_replacement(three, tmp_path, monkeypatch):
    changed = {}

    def edit_during_wait(_seconds):
        changed["bytes"] = _external_change(tmp_path)

    monkeypatch.setattr(csv_store, "_sleep", edit_during_wait)
    flaky = FlakyReplace(1)
    monkeypatch.setattr(csv_store, "_replace", flaky)
    result = append(three, rec(9))
    assert result.status is WriteStatus.CONFLICT
    assert flaky.calls == 1  # no second replace attempted
    assert (tmp_path / CSV_FILENAME).read_bytes() == changed["bytes"]
    assert files_in(tmp_path) == [CSV_FILENAME]


def test_change_during_staging_prevents_replacement(three, tmp_path, monkeypatch):
    changed = {}
    real_fsync = csv_store.os.fsync

    def edit_during_fsync(fd):
        real_fsync(fd)
        changed["bytes"] = _external_change(tmp_path)

    monkeypatch.setattr(csv_store.os, "fsync", edit_during_fsync)
    replace_calls = []
    monkeypatch.setattr(csv_store, "_replace", lambda *a: replace_calls.append(a))
    result = append(three, rec(9))
    monkeypatch.setattr(csv_store.os, "fsync", real_fsync)
    assert result.status is WriteStatus.CONFLICT
    assert replace_calls == []
    assert (tmp_path / CSV_FILENAME).read_bytes() == changed["bytes"]
    assert files_in(tmp_path) == [CSV_FILENAME]


def test_field_over_default_csv_limit_round_trips(tmp_path):
    big = "x" * (131_072 + 1)  # one past the csv module's default cap
    snap = open_or_create(tmp_path)
    assert append(snap, rec(1, posting_text=big)).ok
    assert read_snapshot(tmp_path).rows[0].posting_text == big


def test_reading_survives_a_lowered_csv_limit(tmp_path):
    big = "x" * 200_000
    assert append(open_or_create(tmp_path), rec(1, posting_text=big)).ok
    old = csv.field_size_limit(1000)
    try:
        assert read_snapshot(tmp_path).rows[0].posting_text == big
    finally:
        csv.field_size_limit(old)


def test_oversized_field_is_rejected_before_writing(three, tmp_path):
    before = (tmp_path / CSV_FILENAME).read_bytes()
    with pytest.raises(ValueError):
        append(three, rec(9, notes="x" * (MAX_FIELD_CHARS + 1)))
    assert (tmp_path / CSV_FILENAME).read_bytes() == before


def test_staging_failure_is_write_failure(three, tmp_path, monkeypatch):
    before = (tmp_path / CSV_FILENAME).read_bytes()
    real_fsync = csv_store.os.fsync

    def bad_fsync(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(csv_store.os, "fsync", bad_fsync)
    result = append(three, rec(9))
    monkeypatch.setattr(csv_store.os, "fsync", real_fsync)
    assert result.status is WriteStatus.FAILED
    assert (tmp_path / CSV_FILENAME).read_bytes() == before
    assert files_in(tmp_path) == [CSV_FILENAME]


def test_staging_file_name_and_location(three, tmp_path, monkeypatch):
    seen = []

    def spy(src, dst):
        seen.append((src, dst))
        csv_store.os.replace(src, dst)

    monkeypatch.setattr(csv_store, "_replace", spy)
    assert append(three, rec(4)).ok
    (src, dst), = seen
    assert src.parent == tmp_path
    assert src.name.startswith("applications.csv.tmp-") and len(src.name) > 21
    assert dst == tmp_path / CSV_FILENAME
