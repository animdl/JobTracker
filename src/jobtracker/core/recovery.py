"""Recovery draft for a new application whose save failed.

One ``recovery-draft.json`` lives in the install directory. It holds the
``record`` the user tried to save plus a random ``id`` that ties the draft to
the form that wrote or reopened it. Drafts are for new applications only;
failed edits and deletes never write one.

This module never prompts. The UI (Step 7) asks the user and then calls:

* :func:`has_draft` - is a draft stored?
* :func:`save_draft` - store a draft only when none exists.
* :func:`replace_draft` - overwrite the stored draft (only after the user
  approved replacing it).
* :func:`load_draft` - read the stored draft. Loading does not remove it.
* :func:`discard_draft` - delete the stored draft unconditionally.
* :func:`clear_draft` - delete the stored draft only if it is still the one a
  given form saved or reopened; used after that form saves successfully.

A stored draft always reopens as a *new* application: the UI takes a fresh
CSV snapshot when the form opens (``csv_store.read_snapshot``), so later
external changes still cause a conflict and the normal duplicate check runs on
save.

New and replacement drafts are written atomically (temp file in the install
directory, flush, fsync, then rename into place), so a failed write leaves any
existing draft intact.
"""

from __future__ import annotations

import enum
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from jobtracker.core.models import HEADERS, Record

DRAFT_FILENAME = "recovery-draft.json"
TEMP_PREFIX = DRAFT_FILENAME + ".tmp-"
_FORMAT_VERSION = 1

# Indirections so tests can inject failures.
_replace = os.replace


def _rename_noreplace(src: Path, dst: Path) -> None:
    """Move ``src`` to ``dst``; raise ``FileExistsError`` if ``dst`` exists.

    On Windows ``os.rename`` already refuses to overwrite, atomically. On
    other platforms ``os.link`` gives the same guarantee; the temp file is
    removed by the caller.
    """
    if os.name == "nt":
        os.rename(src, dst)
    else:
        os.link(src, dst)


class DraftError(Exception):
    """A draft could not be read or removed. ``str(exc)`` is user-facing."""


class DraftLoadError(DraftError):
    """The stored draft is unreadable or malformed. It is left on disk so the
    user can still discard it."""


@dataclass(frozen=True)
class Draft:
    """A stored draft. ``draft_id`` identifies this particular draft so only
    the form associated with it can clear it."""

    draft_id: str
    record: Record


class DraftStatus(enum.Enum):
    SAVED = "saved"
    EXISTS = "exists"  # save_draft refused: another draft is already stored
    FAILED = "failed"  # the draft could not be written; any old draft is kept


@dataclass(frozen=True)
class DraftResult:
    status: DraftStatus
    message: str = ""
    draft: Draft | None = None  # the stored draft when status is SAVED

    @property
    def ok(self) -> bool:
        return self.status is DraftStatus.SAVED


# --- Paths and encoding ------------------------------------------------------

def draft_path(install_dir: str | os.PathLike[str]) -> Path:
    return Path(install_dir) / DRAFT_FILENAME


def _encode(draft: Draft) -> bytes:
    data = {
        "version": _FORMAT_VERSION,
        "id": draft.draft_id,
        "record": draft.record.to_dict(),
    }
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _decode(data: bytes, path: Path) -> Draft:
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DraftLoadError(f"The recovery draft {path} is not valid JSON.") from exc
    if not isinstance(obj, dict):
        raise DraftLoadError(f"The recovery draft {path} is malformed.")
    draft_id = obj.get("id")
    record = obj.get("record")
    if (
        obj.get("version") != _FORMAT_VERSION
        or not isinstance(draft_id, str)
        or not draft_id
        or not isinstance(record, dict)
        or set(record) != set(HEADERS)
        or not all(isinstance(v, str) for v in record.values())
    ):
        raise DraftLoadError(f"The recovery draft {path} is malformed.")
    return Draft(draft_id=draft_id, record=Record.from_dict(record))


# --- Queries -----------------------------------------------------------------

def has_draft(install_dir: str | os.PathLike[str]) -> bool:
    """True if a draft file is stored (even one that fails to load)."""
    return draft_path(install_dir).is_file()


def load_draft(install_dir: str | os.PathLike[str]) -> Draft | None:
    """Return the stored draft, or ``None`` if there is none. The file stays
    on disk. Raises ``DraftLoadError`` if it cannot be read or parsed."""
    path = draft_path(install_dir)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise DraftLoadError(f"Could not read the recovery draft {path}: {exc}") from exc
    return _decode(data, path)


# --- Writing -----------------------------------------------------------------

def _write(install_dir: str | os.PathLike[str], record: Record, *, overwrite: bool) -> DraftResult:
    path = draft_path(install_dir)
    if not overwrite and path.exists():
        return DraftResult(DraftStatus.EXISTS, "A recovery draft is already stored.")

    draft = Draft(draft_id=secrets.token_hex(16), record=record.copy())
    tmp = path.with_name(f"{TEMP_PREFIX}{secrets.token_hex(8)}")
    try:
        with open(tmp, "xb") as fh:
            fh.write(_encode(draft))
            fh.flush()
            os.fsync(fh.fileno())
        if overwrite:
            _replace(tmp, path)
        else:
            _rename_noreplace(tmp, path)
    except FileExistsError:
        if not overwrite:
            # Another draft appeared after the check above; it is kept.
            return DraftResult(DraftStatus.EXISTS, "A recovery draft is already stored.")
        return DraftResult(
            DraftStatus.FAILED, f"Could not save the recovery draft to {path}."
        )
    except OSError as exc:
        return DraftResult(
            DraftStatus.FAILED, f"Could not save the recovery draft to {path}: {exc}"
        )
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return DraftResult(DraftStatus.SAVED, draft=draft)


def save_draft(install_dir: str | os.PathLike[str], record: Record) -> DraftResult:
    """Store ``record`` as the draft only if no draft exists.

    Returns ``EXISTS`` (nothing written) when a draft is already stored, so
    the UI can ask whether to replace it, or ``FAILED`` when writing failed.
    """
    return _write(install_dir, record, overwrite=False)


def replace_draft(install_dir: str | os.PathLike[str], record: Record) -> DraftResult:
    """Store ``record`` as the draft, replacing any stored draft. Call only
    after the user approved the replacement. On ``FAILED`` the previous draft
    is left unchanged."""
    return _write(install_dir, record, overwrite=True)


# --- Removing ----------------------------------------------------------------

def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise DraftError(f"Could not remove the recovery draft {path}: {exc}") from exc


def discard_draft(install_dir: str | os.PathLike[str]) -> None:
    """Delete the stored draft, if any (including a malformed one). Raises
    ``DraftError`` if it exists but cannot be removed."""
    _unlink(draft_path(install_dir))


def clear_draft(install_dir: str | os.PathLike[str], draft: Draft | None) -> bool:
    """Delete the stored draft only if it is ``draft`` (same ``draft_id``).

    Call after the form that saved or reopened ``draft`` saves successfully.
    Forms with no associated draft pass ``None`` and nothing is removed. A
    different, newer draft (or a malformed one) is kept. Returns whether a
    draft was removed. Raises ``DraftError`` if removal fails.
    """
    if draft is None:
        return False
    try:
        stored = load_draft(install_dir)
    except DraftLoadError:
        return False
    if stored is None or stored.draft_id != draft.draft_id:
        return False
    _unlink(draft_path(install_dir))
    return True
