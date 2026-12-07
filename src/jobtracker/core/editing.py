"""Save, delete, and recovery rules for one open application form.

Tk-free so the flows can be tested without a window. The editor dialog
(:mod:`jobtracker.ui.editor`) owns one :class:`EditorSession` per open form and
only adds prompts around these calls:

1. :meth:`EditorSession.validate` - shared field validation.
2. :meth:`EditorSession.duplicates` - every matching row in the form's
   snapshot, excluding the row being edited. The UI offers *Save anyway* /
   *Cancel*.
3. :meth:`EditorSession.write` - append (new) or edit (row) against the
   snapshot captured when the form opened, so an override still gets the
   conflict check. A conflict on an edit disables further saving.
4. On a failed or conflicting write of a *new* application,
   :func:`store_recovery_draft` runs the recovery flow. Edits and deletes never
   write a draft.
5. After a successful write, :meth:`EditorSession.clear_associated_draft`
   removes the draft this form saved or reopened (and nothing else).
"""

from __future__ import annotations

import enum
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from jobtracker.core import csv_store, recovery
from jobtracker.core.csv_store import Snapshot, WriteResult, WriteStatus
from jobtracker.core.duplicates import DuplicateMatch, find_duplicates
from jobtracker.core.models import Record, validate
from jobtracker.core.recovery import Draft, DraftStatus


# --- Opening -------------------------------------------------------------------

@dataclass(frozen=True)
class OpenCheck:
    """Result of re-reading the CSV before opening a form.

    ``stale`` is true when the file no longer matches the snapshot the table
    was showing, so a row position from that table may now point at a
    different row.
    """

    snapshot: Snapshot
    stale: bool


def check_current(displayed: Snapshot) -> OpenCheck:
    """Re-read the displayed CSV and compare it with ``displayed``.

    Raises ``csv_store.CsvOpenError`` if the file can no longer be opened.
    """
    fresh = csv_store.read_snapshot(displayed.path.parent)
    return OpenCheck(snapshot=fresh, stale=fresh.sha256 != displayed.sha256)


# --- Session -------------------------------------------------------------------

@dataclass
class EditorSession:
    """State of one open form: the snapshot captured when it opened, the CSV
    row it edits (``None`` for a new application), and the recovery draft it
    is associated with, if any."""

    install_dir: Path
    snapshot: Snapshot
    position: int | None = None
    draft: Draft | None = None
    saving_disabled: bool = field(default=False)

    @classmethod
    def new(
        cls,
        install_dir: str | os.PathLike[str],
        snapshot: Snapshot,
        draft: Draft | None = None,
    ) -> EditorSession:
        """A new-application form; ``draft`` when reopened from a draft."""
        return cls(install_dir=Path(install_dir), snapshot=snapshot, draft=draft)

    @classmethod
    def for_row(
        cls,
        install_dir: str | os.PathLike[str],
        snapshot: Snapshot,
        position: int,
    ) -> EditorSession:
        """An edit form bound to original CSV ``position`` in ``snapshot``."""
        if not 0 <= position < len(snapshot.rows):
            raise IndexError(
                f"row position {position} out of range for {len(snapshot.rows)} rows"
            )
        return cls(install_dir=Path(install_dir), snapshot=snapshot, position=position)

    @property
    def is_new(self) -> bool:
        return self.position is None

    @property
    def original(self) -> Record | None:
        """The row as it was when the edit form opened."""
        return None if self.position is None else self.snapshot.rows[self.position]

    # --- Checks ---------------------------------------------------------------

    def validate(self, record: Record) -> dict[str, str]:
        return validate(record)

    def duplicates(self, record: Record) -> list[DuplicateMatch]:
        """Every row of the form's snapshot that duplicates ``record``,
        excluding the row being edited."""
        return find_duplicates(record, self.snapshot.rows, exclude_position=self.position)

    # --- Writes ---------------------------------------------------------------

    def _after_write(self, result: WriteResult) -> WriteResult:
        if result.ok:
            # Bind to the file just written; the form normally closes now.
            self.snapshot = result.snapshot
        elif result.status is WriteStatus.CONFLICT and not self.is_new:
            # Positions in this snapshot can no longer be trusted.
            self.saving_disabled = True
        return result

    def write(self, record: Record) -> WriteResult:
        """Append or edit ``record`` against the form's snapshot.

        The record must already be valid (``ValueError`` otherwise). Raises
        ``RuntimeError`` if saving was disabled by an earlier conflict.
        """
        if self.saving_disabled:
            raise RuntimeError("saving is disabled for this form")
        if self.position is None:
            result = csv_store.append(self.snapshot, record)
        else:
            result = csv_store.edit(self.snapshot, self.position, record)
        return self._after_write(result)

    def delete(self) -> WriteResult:
        """Delete the edited row (same conflict check and atomic write).
        A failure leaves the CSV and any recovery draft untouched."""
        if self.position is None:
            raise RuntimeError("only an existing row can be deleted")
        if self.saving_disabled:
            raise RuntimeError("saving is disabled for this form")
        return self._after_write(csv_store.delete(self.snapshot, self.position))

    def clear_associated_draft(self) -> str | None:
        """After a successful save, remove the draft this form saved or
        reopened, if it is still the stored one. Returns a user-facing
        warning if removal failed, else ``None``."""
        try:
            recovery.clear_draft(self.install_dir, self.draft)
        except recovery.DraftError as exc:
            return str(exc)
        finally:
            self.draft = None
        return None


# --- Recovery flow ---------------------------------------------------------------

class RecoveryStatus(enum.Enum):
    STORED = "stored"  # the record is now the stored draft
    DECLINED = "declined"  # user kept the other stored draft
    FAILED = "failed"  # the draft could not be written; any old draft is kept


@dataclass(frozen=True)
class RecoveryResult:
    status: RecoveryStatus
    message: str = ""


def store_recovery_draft(
    session: EditorSession,
    record: Record,
    confirm_replace: Callable[[], bool],
) -> RecoveryResult:
    """Store ``record`` as the recovery draft for a new application whose
    write failed or conflicted.

    With no stored draft, it is stored directly. If the stored draft is the
    one this form reopened or saved, it is replaced without asking. Any other
    stored draft (including an unreadable one) is replaced only if
    ``confirm_replace()`` returns true. On ``STORED`` the session becomes
    associated with the new draft.
    """
    if not session.is_new:
        raise RuntimeError("edits never write a recovery draft")

    result = recovery.save_draft(session.install_dir, record)
    if result.status is DraftStatus.EXISTS:
        try:
            stored = recovery.load_draft(session.install_dir)
        except recovery.DraftLoadError:
            stored = None
        own = (
            stored is not None
            and session.draft is not None
            and stored.draft_id == session.draft.draft_id
        )
        if not own and not confirm_replace():
            return RecoveryResult(RecoveryStatus.DECLINED)
        result = recovery.replace_draft(session.install_dir, record)

    if result.ok:
        session.draft = result.draft
        return RecoveryResult(RecoveryStatus.STORED)
    return RecoveryResult(RecoveryStatus.FAILED, result.message)
