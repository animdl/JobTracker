"""Application editor dialog for new, recovered, and existing applications.

The save/delete/recovery rules live in :mod:`jobtracker.core.editing`; this
window gathers field values, asks the user where those rules need a decision,
and reports outcomes. Each dialog owns one :class:`EditorSession`, bound to
the CSV snapshot captured when it opened (and, for an edit, the row's original
CSV position).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from tkinter import messagebox

import customtkinter as ctk

from jobtracker.core.csv_store import WriteStatus
from jobtracker.core.editing import EditorSession, RecoveryStatus, store_recovery_draft
from jobtracker.core.importer import (
    IMPORTED_FIELDS,
    ImportJob,
    ImportResult,
    apply_import,
    apply_paste,
    fetch_posting,
)
from jobtracker.core.importer.job import Fetcher
from jobtracker.core.models import RESUME_CHOICES, STATUS_VALUES, Record, is_valid_url
from jobtracker.ui.dialogs import ask_paste, confirm_duplicates

# How often the Tk thread checks a running import for its result.
_IMPORT_POLL_MS = 100

_BLANK_RESUME = "(blank)"
_RESUME_LABELS = tuple(_BLANK_RESUME if r == "" else r for r in RESUME_CHOICES)

# Single-line fields in form order: (record attribute, label, hint).
_ENTRY_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("posting_url", "Posting URL", ""),
    ("company", "Company", ""),
    ("role", "Role", ""),
    ("location", "Location", ""),
    ("req_id", "Requisition ID", ""),
    ("applied_on", "Applied on", "YYYY-MM-DD"),
)
# Fields whose surrounding whitespace is trimmed before validation, so a
# pasted URL or date with a stray space is not rejected.
_TRIMMED_FIELDS = ("posting_url", "applied_on")

_FIELD_LABELS = {attr: label for attr, label, _ in _ENTRY_FIELDS} | {
    "resume": "Resume",
    "status": "Status",
    "posting_text": "Posting text",
    "notes": "Notes",
}


@dataclass(frozen=True)
class EditorCallbacks:
    """How a dialog talks back to the main window."""

    refresh_from_disk: Callable[[], None]  # reload the table from the CSV
    closed: Callable[[EditorDialog], None]  # the dialog was destroyed


class EditorDialog(ctk.CTkToplevel):
    def __init__(
        self,
        master,
        session: EditorSession,
        record: Record,
        callbacks: EditorCallbacks,
        *,
        title: str,
        fetch: Fetcher = fetch_posting,
    ) -> None:
        super().__init__(master)
        self.session = session
        self._callbacks = callbacks
        self._busy = False
        self._closed = False
        self._fetch = fetch
        self._import_job: ImportJob | None = None
        self.import_button = None
        self._spinner = None

        self.title(title)
        self.geometry("760x760")
        self.minsize(560, 560)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._notice = ctk.CTkLabel(
            self, text="", anchor="w", justify="left", wraplength=700,
            text_color=("#9a3412", "#fdba74"),
        )
        self._notice.grid(row=0, column=0, sticky="ew", padx=16, pady=(10, 0))
        self._notice.grid_remove()

        self._build_fields()
        self._build_buttons()
        self.set_record(record)

        self.protocol("WM_DELETE_WINDOW", self.close)
        # CTkToplevel can open behind the main window on Windows.
        self.after(50, self._raise)

    # --- Layout -----------------------------------------------------------------

    def _build_fields(self) -> None:
        form = ctk.CTkFrame(self, fg_color="transparent")
        form.grid(row=1, column=0, sticky="nsew", padx=16, pady=10)
        form.grid_columnconfigure(1, weight=1)
        self.inputs: dict[str, ctk.CTkBaseClass] = {}
        self._default_border = None

        row = 0
        for attr, label, hint in _ENTRY_FIELDS:
            ctk.CTkLabel(form, text=label, anchor="w").grid(
                row=row, column=0, sticky="w", padx=(0, 10), pady=3
            )
            entry = ctk.CTkEntry(form)
            entry.grid(row=row, column=1, sticky="ew", pady=3)
            if self._default_border is None:
                self._default_border = entry.cget("border_color")
            self.inputs[attr] = entry
            if attr == "posting_url":
                # The posting import action sits beside the URL it imports
                # from. Only new applications import; edit forms leave this
                # frame empty (and zero-sized).
                self.import_frame = ctk.CTkFrame(
                    form, fg_color="transparent", width=0, height=0
                )
                self.import_frame.grid(row=row, column=2, sticky="e", padx=(8, 0))
                if self.session.is_new:
                    self._build_import_controls()
            elif hint:
                ctk.CTkLabel(form, text=hint, text_color="gray").grid(
                    row=row, column=2, sticky="w", padx=(8, 0)
                )
            row += 1

        ctk.CTkLabel(form, text="Resume", anchor="w").grid(
            row=row, column=0, sticky="w", padx=(0, 10), pady=3
        )
        self.inputs["resume"] = ctk.CTkOptionMenu(form, values=list(_RESUME_LABELS), width=140)
        self.inputs["resume"].grid(row=row, column=1, sticky="w", pady=3)
        row += 1

        ctk.CTkLabel(form, text="Status", anchor="w").grid(
            row=row, column=0, sticky="w", padx=(0, 10), pady=3
        )
        self.inputs["status"] = ctk.CTkOptionMenu(form, values=list(STATUS_VALUES), width=140)
        self.inputs["status"].grid(row=row, column=1, sticky="w", pady=3)
        row += 1

        for attr, weight, height in (("posting_text", 3, 200), ("notes", 1, 90)):
            ctk.CTkLabel(form, text=_FIELD_LABELS[attr], anchor="nw").grid(
                row=row, column=0, sticky="nw", padx=(0, 10), pady=(8, 3)
            )
            box = ctk.CTkTextbox(form, height=height, wrap="word", undo=True)
            box.grid(row=row, column=1, columnspan=2, sticky="nsew", pady=(8, 3))
            form.grid_rowconfigure(row, weight=weight)
            self.inputs[attr] = box
            row += 1

        self._errors = ctk.CTkLabel(
            form, text="", anchor="w", justify="left", text_color=("#b91c1c", "#f87171")
        )
        self._errors.grid(row=row, column=1, columnspan=2, sticky="ew", pady=(6, 0))

    def _build_import_controls(self) -> None:
        self.import_button = ctk.CTkButton(
            self.import_frame, text="Import", width=90, command=self.start_import
        )
        self.import_button.grid(row=0, column=1)
        # Indeterminate spinner, shown only while an import runs.
        self._spinner = ctk.CTkProgressBar(
            self.import_frame, mode="indeterminate", width=70, height=8
        )
        self._spinner.grid(row=0, column=0, padx=(0, 8))
        self._spinner.grid_remove()
        self.inputs["posting_url"].bind("<Return>", lambda _e: self.start_import())

    def _build_buttons(self) -> None:
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))
        bar.grid_columnconfigure(1, weight=1)

        self.delete_button = None
        if not self.session.is_new:
            self.delete_button = ctk.CTkButton(
                bar, text="Delete", width=100, command=self.delete,
                fg_color=("#b91c1c", "#991b1b"), hover_color=("#991b1b", "#7f1d1d"),
            )
            self.delete_button.grid(row=0, column=0, sticky="w")

        self.cancel_button = ctk.CTkButton(
            bar, text="Cancel", width=100, command=self.close,
            fg_color="transparent", border_width=1,
            text_color=("gray10", "gray90"),
        )
        self.cancel_button.grid(row=0, column=2, padx=(0, 8))
        self.save_button = ctk.CTkButton(bar, text="Save", width=100, command=self.save)
        self.save_button.grid(row=0, column=3)

    def _raise(self) -> None:
        if self._closed:
            return
        self.lift()
        self.focus_force()
        self.inputs["posting_url"].focus_set()

    # --- Values -----------------------------------------------------------------

    def get_record(self) -> Record:
        values: dict[str, str] = {}
        for attr, _, _ in _ENTRY_FIELDS:
            value = self.inputs[attr].get()
            values[attr] = value.strip() if attr in _TRIMMED_FIELDS else value
        resume = self.inputs["resume"].get()
        values["resume"] = "" if resume == _BLANK_RESUME else resume
        values["status"] = self.inputs["status"].get()
        for attr in ("posting_text", "notes"):
            values[attr] = self.inputs[attr].get("1.0", "end-1c")
        return Record(**values)

    def set_record(self, record: Record) -> None:
        """Fill every field from ``record`` (also how Step 8 applies an
        import)."""
        for attr, _, _ in _ENTRY_FIELDS:
            entry = self.inputs[attr]
            entry.delete(0, "end")
            entry.insert(0, getattr(record, attr))
        self.inputs["resume"].set(_BLANK_RESUME if record.resume == "" else record.resume)
        self.inputs["status"].set(record.status)
        for attr in ("posting_text", "notes"):
            box = self.inputs[attr]
            box.delete("1.0", "end")
            box.insert("1.0", getattr(record, attr))

    def _show_errors(self, errors: dict[str, str]) -> None:
        for attr, _, _ in _ENTRY_FIELDS:
            color = ("#b91c1c", "#f87171") if attr in errors else self._default_border
            self.inputs[attr].configure(border_color=color)
        self._errors.configure(text="\n".join(errors.values()))
        for attr, _, _ in _ENTRY_FIELDS:
            if attr in errors:
                self.inputs[attr].focus_set()
                break

    def _set_notice(self, text: str) -> None:
        self._notice.configure(text=text)
        if text:
            self._notice.grid()
        else:
            self._notice.grid_remove()

    # --- Import -------------------------------------------------------------------

    @property
    def importing(self) -> bool:
        return self._import_job is not None

    def start_import(self) -> None:
        """Validate the posting URL, then import it in a background thread.
        The form's CSV snapshot was captured when it opened, before this."""
        if (
            self._closed or self._busy or self.importing
            or not self.session.is_new or self.session.saving_disabled
        ):
            return
        entry = self.inputs["posting_url"]
        url = entry.get().strip()
        if not is_valid_url(url):
            self._show_errors({
                "posting_url": "Enter an http:// or https:// posting URL to import."
                if not url
                else "Posting URL must be an http:// or https:// address with a host."
            })
            return
        self._show_errors({})
        entry.delete(0, "end")
        entry.insert(0, url)
        self._set_notice("")
        self._set_importing(True)
        self._import_job = ImportJob(url, self._fetch).start()
        self.after(_IMPORT_POLL_MS, self._poll_import)

    def _poll_import(self) -> None:
        job = self._import_job
        if self._closed or job is None:
            return  # form closed: the job was canceled, its result dropped
        result = job.poll()
        if result is None:
            self.after(_IMPORT_POLL_MS, self._poll_import)
            return
        self._import_job = None
        # Re-enable the fields before applying: a disabled Tk widget ignores
        # programmatic inserts too.
        self._set_importing(False)
        self._finish_import(result, job.url)

    def _set_importing(self, running: bool) -> None:
        state = "disabled" if running else "normal"
        # The URL is locked too, so the imported fields always belong to the
        # URL the record is saved with.
        for attr in ("posting_url", *IMPORTED_FIELDS):
            self.inputs[attr].configure(state=state)
        if self.import_button is not None:
            self.import_button.configure(state=state)
        if not self.session.saving_disabled:
            self.save_button.configure(state=state)
        if self._spinner is not None:
            if running:
                self._spinner.grid()
                self._spinner.start()
            else:
                self._spinner.stop()
                self._spinner.grid_remove()

    def _finish_import(self, result: ImportResult, url: str) -> None:
        # Apply to the URL that was fetched, not whatever the box holds now.
        current = self.get_record().copy(posting_url=url)
        if result.ok:
            self.set_record(apply_import(current, result))
            self._set_notice(
                "Imported from the posting. Review and edit every field before "
                "saving; fields the posting did not clearly give are blank."
            )
        elif result.needs_paste:
            self._offer_paste(result, url)
        else:
            self._show_errors({"posting_url": result.message})

    def _offer_paste(self, result: ImportResult, url: str) -> None:
        text = ask_paste(
            self,
            title="Paste the posting",
            message=f"{result.message}\n\nOpen the posting in your browser, copy "
            "the job description, and paste it below. It is cleaned up the same "
            "way as an import, and you can edit everything before saving.",
        )
        if self._closed:
            return
        if text is None or not text.strip():
            self._set_notice(
                "The posting could not be imported. Fill in the fields by hand, "
                "or click Import to try again."
            )
            return
        record = self.get_record().copy(posting_url=url)
        self.set_record(apply_paste(record, result, text))
        self._set_notice(
            "Posting text was taken from your paste. Review and edit every field "
            "before saving; fields that could not be identified are blank."
        )

    # --- Save ---------------------------------------------------------------------

    def save(self) -> None:
        if self._busy or self.importing or self.session.saving_disabled:
            return
        self._busy = True
        try:
            self._save()
        finally:
            self._busy = False

    def _save(self) -> None:
        record = self.get_record()
        errors = self.session.validate(record)
        self._show_errors(errors)
        if errors:
            return

        matches = self.session.duplicates(record)
        if matches and not confirm_duplicates(self, matches):
            return  # canceled: keep the form as it is

        result = self.session.write(record)
        if result.ok:
            warning = self.session.clear_associated_draft()
            self._callbacks.refresh_from_disk()
            if warning:
                messagebox.showwarning(
                    "Recovery draft not removed",
                    f"The application was saved, but the recovery draft could "
                    f"not be removed:\n\n{warning}",
                    parent=self,
                )
            self.close()
            return

        if self.session.is_new:
            self._recover_new(record, result.status, result.message)
        elif result.status is WriteStatus.CONFLICT:
            self._edit_conflict(result.message)
        else:
            self._set_notice("Not saved. Your changes are still in this form.")
            messagebox.showerror(
                "Could not save",
                f"{result.message}\n\nYour changes are still in this form. "
                "Close the program that is using the file, then click Save again.",
                parent=self,
            )

    def _recover_new(self, record: Record, status: WriteStatus, message: str) -> None:
        if status is WriteStatus.CONFLICT:
            self._callbacks.refresh_from_disk()
            heading = "applications.csv changed"
        else:
            heading = "Could not save"
        messagebox.showerror(
            heading,
            f"{message}\n\nThe existing applications.csv was not changed. "
            "Next, this application will be kept as a recovery draft.",
            parent=self,
        )

        outcome = store_recovery_draft(
            self.session,
            record,
            confirm_replace=lambda: messagebox.askyesno(
                "Replace recovery draft?",
                "Another unsaved application is already stored as the "
                "recovery draft. Replace it with this one?\n\n"
                "Choose No to keep the stored draft; this form stays open "
                "with your values.",
                icon=messagebox.WARNING,
                default=messagebox.NO,
                parent=self,
            ),
        )
        if outcome.status is RecoveryStatus.STORED:
            messagebox.showinfo(
                "Saved as recovery draft",
                "This application was saved as a recovery draft. You will be "
                "offered to reopen it the next time JobTracker starts.",
                parent=self,
            )
            self.close()
        elif outcome.status is RecoveryStatus.DECLINED:
            self._set_notice(
                "Not saved, and the stored recovery draft was kept. Your values "
                "are still in this form."
            )
        else:
            self._set_notice("Not saved. Your values are still in this form.")
            messagebox.showerror(
                "Could not save recovery draft",
                f"{outcome.message}\n\nYour values are still in this form.",
                parent=self,
            )

    def _edit_conflict(self, message: str) -> None:
        self._callbacks.refresh_from_disk()
        self._disable_saving()
        messagebox.showwarning(
            "applications.csv changed",
            f"{message}\n\nThe table has been refreshed. Saving this form is "
            "disabled because the row may have moved or changed. Copy any "
            "changes you need, close this form, and reopen the row from the "
            "table.",
            parent=self,
        )

    def _disable_saving(self) -> None:
        self.save_button.configure(state="disabled")
        if self.delete_button is not None:
            self.delete_button.configure(state="disabled")
        self.cancel_button.configure(text="Close")
        self._set_notice(
            "applications.csv changed since this form opened. Saving is "
            "disabled; copy your changes, close this form, and reopen the row."
        )

    # --- Delete -------------------------------------------------------------------

    def delete(self) -> None:
        if self._busy or self.session.saving_disabled or self.session.is_new:
            return
        self._busy = True
        try:
            self._delete()
        finally:
            self._busy = False

    def _delete(self) -> None:
        original = self.session.original
        name = " - ".join(v for v in (original.company, original.role) if v) or "this application"
        if not messagebox.askyesno(
            "Delete application?",
            f"Delete {name} (applied {original.applied_on})?\n\n"
            "This removes the row from applications.csv and cannot be undone.",
            icon=messagebox.WARNING,
            default=messagebox.NO,
            parent=self,
        ):
            return
        result = self.session.delete()
        if result.ok:
            self._callbacks.refresh_from_disk()
            self.close()
        elif result.status is WriteStatus.CONFLICT:
            self._edit_conflict(result.message)
        else:
            messagebox.showerror(
                "Could not delete",
                f"{result.message}\n\napplications.csv was not changed.",
                parent=self,
            )

    # --- Closing ------------------------------------------------------------------

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._import_job is not None:
            # Drop a pending import result; other forms have their own jobs.
            self._import_job.cancel()
            self._import_job = None
        self.destroy()
        self._callbacks.closed(self)
