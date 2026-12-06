"""``applications.csv`` storage: open/initialize, snapshots, and safe writes.

Reading accepts UTF-8 with or without a BOM. Writing uses ``utf-8-sig`` and
quotes every header and value. Every value stays a string.

Each write starts from a :class:`Snapshot` taken when the form opened. Before
replacing the file the current bytes are hashed and compared with the
snapshot; a changed or missing file is a conflict. Rows are addressed by their
0-based position in the CSV (header excluded), which the hash check makes
safe. The replacement is staged as ``applications.csv.tmp-<random>`` in the
target folder, flushed and fsynced, then moved into place with
``os.replace``. The app assumes one device writes at a time and that any sync
has finished before switching devices.
"""

from __future__ import annotations

import csv
import enum
import hashlib
import io
import os
import secrets
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from jobtracker.core.models import HEADERS, HEADER_FOR_FIELD, Record, validate
from jobtracker.core.settings import Settings, save_settings

CSV_FILENAME = "applications.csv"
TEMP_PREFIX = CSV_FILENAME + ".tmp-"
RETRY_DELAY_SECONDS = 0.5
_WRITE_ENCODING = "utf-8-sig"

_READ_FIELD_LIMIT = 1_000_000

# Indirections so tests can inject replacement failures and skip real sleeps.
_replace = os.replace
_sleep = time.sleep


class CsvOpenError(Exception):
    """The CSV could not be opened or created. ``str(exc)`` is user-facing."""


@dataclass(frozen=True)
class Snapshot:
    """The CSV as parsed at one moment.

    ``sha256`` is the hex digest of exactly the bytes that produced ``rows``.
    """

    path: Path
    rows: tuple[Record, ...]
    sha256: str


class WriteStatus(enum.Enum):
    OK = "ok"
    CONFLICT = "conflict"  # file changed or missing since the snapshot
    FAILED = "failed"  # the replacement could not be written


@dataclass(frozen=True)
class WriteResult:
    status: WriteStatus
    message: str = ""
    snapshot: Snapshot | None = None  # fresh snapshot after a successful write

    @property
    def ok(self) -> bool:
        return self.status is WriteStatus.OK


# --- Paths and hashing -------------------------------------------------------

def csv_path(folder: str | os.PathLike[str]) -> Path:
    return Path(folder) / CSV_FILENAME


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- Encoding / decoding -----------------------------------------------------

def _encode(rows: Sequence[Record]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(HEADERS)
    for record in rows:
        writer.writerow(record.to_row())
    return buf.getvalue().encode(_WRITE_ENCODING)


def _parse(data: bytes, path: Path) -> tuple[Record, ...]:
    """Parse and validate CSV bytes. Raises ``CsvOpenError``."""
    try:
        text = data.decode("utf-8-sig")  # strips a BOM if present
    except UnicodeDecodeError as exc:
        raise CsvOpenError(
            f"{path} is not valid UTF-8 text (byte {exc.start})."
        ) from exc

    csv.field_size_limit(_READ_FIELD_LIMIT)
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(reader, None)
        if header is None:
            raise CsvOpenError(
                f"{path} is empty; expected the header row:\n" + ", ".join(HEADERS)
            )
        if tuple(header) != HEADERS:
            raise CsvOpenError(
                f"{path} has an unexpected header.\n"
                f"Expected: {', '.join(HEADERS)}\n"
                f"Found:    {', '.join(header)}"
            )
        rows: list[Record] = []
        for row in reader:
            # reader.line_num is the physical line where this record ended.
            if len(row) != len(HEADERS):
                raise CsvOpenError(
                    f"{path}, record {len(rows) + 1} (ending on line "
                    f"{reader.line_num}) has {len(row)} fields; expected "
                    f"{len(HEADERS)}."
                )
            record = Record.from_row(row)
            errors = validate(record)
            if errors:
                details = "; ".join(
                    f"{HEADER_FOR_FIELD[field]}: {msg}"
                    for field, msg in errors.items()
                )
                raise CsvOpenError(
                    f"{path}, record {len(rows) + 1} (ending on line "
                    f"{reader.line_num}) is invalid: {details}"
                )
            rows.append(record)
    except csv.Error as exc:
        raise CsvOpenError(
            f"{path} is not a well-formed CSV near line {reader.line_num}: {exc}"
        ) from exc
    return tuple(rows)


# --- Opening -----------------------------------------------------------------

def read_snapshot(folder: str | os.PathLike[str]) -> Snapshot:
    """Read and validate an existing ``applications.csv``. Never writes.

    Raises ``CsvOpenError`` if the file is missing, unreadable, or invalid.
    """
    path = csv_path(folder)
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise CsvOpenError(f"{path} does not exist.") from exc
    except OSError as exc:
        raise CsvOpenError(f"Could not read {path}: {exc}") from exc
    return Snapshot(path=path, rows=_parse(data, path), sha256=_sha256(data))


def open_or_create(folder: str | os.PathLike[str]) -> Snapshot:
    """Open ``applications.csv`` in ``folder``, creating a header-only file if
    it is missing. An existing file is only read, never rewritten, even if it
    fails validation. Raises ``CsvOpenError``.
    """
    directory = Path(folder)
    if not directory.is_dir():
        raise CsvOpenError(f"The folder does not exist: {directory}")
    path = csv_path(directory)
    if not path.exists():
        data = _encode(())
        try:
            # "x" never clobbers a file that appeared in the meantime.
            with open(path, "xb") as fh:
                try:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                except BaseException:
                    fh.close()
                    path.unlink(missing_ok=True)
                    raise
        except FileExistsError:
            pass  # someone else created it; fall through and read theirs
        except OSError as exc:
            raise CsvOpenError(f"Could not create {path}: {exc}") from exc
    return read_snapshot(directory)


def activate_folder(
    install_dir: str | os.PathLike[str], candidate: str | os.PathLike[str]
) -> Snapshot:
    """Open or initialize the candidate folder's CSV, then persist it as the
    selected target folder. Settings are written only after the CSV opens
    successfully. Raises ``CsvOpenError`` or ``SettingsError``.
    """
    snapshot = open_or_create(candidate)
    save_settings(install_dir, Settings(target_folder=Path(candidate).resolve()))
    return snapshot


# --- Writing -----------------------------------------------------------------

def _current_hash(path: Path) -> str | None:
    """Hash of the file now, or ``None`` if it is missing/unreadable."""
    try:
        return _sha256(path.read_bytes())
    except OSError:
        return None


def _conflict(path: Path) -> WriteResult:
    return WriteResult(
        WriteStatus.CONFLICT,
        f"{path.name} was changed or removed since this form was opened. "
        "Reload the table and try again.",
    )


def _write_rows(snapshot: Snapshot, rows: Sequence[Record]) -> WriteResult:
    path = snapshot.path
    if _current_hash(path) != snapshot.sha256:
        return _conflict(path)

    data = _encode(rows)
    tmp = path.with_name(f"{TEMP_PREFIX}{secrets.token_hex(8)}")
    try:
        try:
            with open(tmp, "xb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError as exc:
            return WriteResult(
                WriteStatus.FAILED, f"Could not stage the new {path.name}: {exc}"
            )

        # Check again right before each replace: staging (fsync, especially in
        # a synced folder) and the retry delay both leave time for an external
        # change. A tiny window between check and replace remains; os.replace
        # cannot compare-and-swap.
        if _current_hash(path) != snapshot.sha256:
            return _conflict(path)
        try:
            _replace(tmp, path)
        except PermissionError:
            _sleep(RETRY_DELAY_SECONDS)
            if _current_hash(path) != snapshot.sha256:
                return _conflict(path)
            try:
                _replace(tmp, path)
            except OSError as exc:
                return WriteResult(
                    WriteStatus.FAILED,
                    f"Could not replace {path.name}; it may be open in another "
                    f"program such as Excel. ({exc})",
                )
        except OSError as exc:
            return WriteResult(
                WriteStatus.FAILED, f"Could not replace {path.name}: {exc}"
            )
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass

    return WriteResult(
        WriteStatus.OK,
        snapshot=Snapshot(path=path, rows=tuple(rows), sha256=_sha256(data)),
    )


def _require_valid(record: Record) -> None:
    errors = validate(record)
    if errors:
        raise ValueError(f"record is invalid: {errors}")


def _check_position(snapshot: Snapshot, position: int) -> None:
    if not 0 <= position < len(snapshot.rows):
        raise IndexError(
            f"row position {position} out of range for {len(snapshot.rows)} rows"
        )


def append(snapshot: Snapshot, record: Record) -> WriteResult:
    """Add ``record`` after the snapshot's rows. Raises ``ValueError`` if the
    record fails validation (so the file always stays reopenable)."""
    _require_valid(record)
    return _write_rows(snapshot, (*snapshot.rows, record))


def edit(snapshot: Snapshot, position: int, record: Record) -> WriteResult:
    """Replace the row at original CSV ``position`` with ``record``."""
    _require_valid(record)
    _check_position(snapshot, position)
    rows = list(snapshot.rows)
    rows[position] = record
    return _write_rows(snapshot, rows)


def delete(snapshot: Snapshot, position: int) -> WriteResult:
    """Remove the row at original CSV ``position``. On failure the CSV is
    left unchanged."""
    _check_position(snapshot, position)
    rows = list(snapshot.rows)
    del rows[position]
    return _write_rows(snapshot, rows)
