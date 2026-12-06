"""Main application window: CSV folder selection, search/filter bar, table.

View logic (search, filters, sorting, CSV positions) lives in
:mod:`jobtracker.core.view`; this module only gathers the user's choices
into a :class:`ViewState`, renders the result, and forwards row opens.
"""

from __future__ import annotations

import os
import sys
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from jobtracker.core import recovery
from jobtracker.core.csv_store import (
    CsvOpenError,
    Snapshot,
    activate_folder,
    read_snapshot,
)
from jobtracker.core.editing import EditorSession, check_current
from jobtracker.core.models import STATUS_VALUES, Record, new_record
from jobtracker.core.settings import (
    SettingsError,
    check_install_dir_writable,
    load_settings,
    resolve_install_dir,
)
from jobtracker.core.view import ViewRow, ViewState, build_view
from jobtracker.ui.dialogs import ask_choice
from jobtracker.ui.editor import EditorCallbacks, EditorDialog
from jobtracker.ui.table import ApplicationsTable

APP_TITLE = "JobTracker"

_ALL = "All"
_BLANK_RESUME = "(blank)"
_RESUME_OPTIONS = (_ALL, "Cyber", "SE", _BLANK_RESUME)
_STATUS_OPTIONS = (_ALL, *STATUS_VALUES)

# Called with the original CSV position of a double-clicked row and the
# snapshot the table was rendered from. Defaults to opening the editor.
RowOpenHandler = Callable[[int, Snapshot], None]


class App(ctk.CTk):
    def __init__(
        self,
        install_dir: str | os.PathLike[str],
        *,
        on_open_row: RowOpenHandler | None = None,
        start: bool = True,
    ) -> None:
        super().__init__()
        self.install_dir = Path(install_dir)
        self.on_open_row = on_open_row if on_open_row is not None else self.open_row_editor
        self._snapshot: Snapshot | None = None
        self._editors: set[EditorDialog] = set()
        self._state = ViewState()
        self._rows: list[ViewRow] = []

        self.title(APP_TITLE)
        self.geometry("1000x600")
        self.minsize(720, 400)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_toolbar()
        self.table = ApplicationsTable(
            self, on_sort=self.toggle_sort, on_open=self._open_row
        )
        self.table.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 6))
        self._build_status_bar()
        self._update_folder_label()

        if start:
            # Let the window appear before any folder dialog opens over it.
            self.after(100, self.startup)

    # --- Layout -------------------------------------------------------------

    def _build_toolbar(self) -> None:
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=12, pady=12)
        bar.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(bar, text="Search").grid(row=0, column=0, padx=(0, 6))
        self.search_var = tk.StringVar(master=self)
        self.search_entry = ctk.CTkEntry(
            bar,
            textvariable=self.search_var,
            placeholder_text="Company, role, location, req ID, notes",
        )
        self.search_entry.grid(row=0, column=1, sticky="ew", padx=(0, 12))
        self.search_var.trace_add("write", lambda *_: self._on_controls_changed())

        ctk.CTkLabel(bar, text="Resume").grid(row=0, column=2, padx=(0, 6))
        self.resume_menu = ctk.CTkOptionMenu(
            bar,
            values=list(_RESUME_OPTIONS),
            width=110,
            command=lambda _v: self._on_controls_changed(),
        )
        self.resume_menu.set(_ALL)
        self.resume_menu.grid(row=0, column=3, padx=(0, 12))

        ctk.CTkLabel(bar, text="Status").grid(row=0, column=4, padx=(0, 6))
        self.status_menu = ctk.CTkOptionMenu(
            bar,
            values=list(_STATUS_OPTIONS),
            width=120,
            command=lambda _v: self._on_controls_changed(),
        )
        self.status_menu.set(_ALL)
        self.status_menu.grid(row=0, column=5, padx=(0, 12))

        self.change_folder_button = ctk.CTkButton(
            bar, text="Change CSV Folder", command=self.change_folder
        )
        self.change_folder_button.grid(row=0, column=6, padx=(0, 8))

        self.new_button = ctk.CTkButton(
            bar,
            text="New Application",
            command=self.new_application,
            state="disabled",  # enabled once a folder is active
        )
        self.new_button.grid(row=0, column=7)

    def _build_status_bar(self) -> None:
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 10))
        bar.grid_columnconfigure(0, weight=1)
        self.folder_label = ctk.CTkLabel(bar, text="", anchor="w")
        self.folder_label.grid(row=0, column=0, sticky="ew")
        self.count_label = ctk.CTkLabel(bar, text="", anchor="e")
        self.count_label.grid(row=0, column=1, sticky="e")

    # --- Folder handling ----------------------------------------------------

    @property
    def snapshot(self) -> Snapshot | None:
        """The CSV snapshot the table is showing, or ``None``."""
        return self._snapshot

    def startup(self) -> None:
        """Reopen the saved folder, or ask for one on first use."""
        folder = load_settings(self.install_dir).target_folder
        if folder is None:
            messagebox.showinfo(
                APP_TITLE,
                "Choose the folder that holds (or will hold) applications.csv.\n\n"
                "If the folder has no applications.csv yet, an empty one is "
                "created there.",
                parent=self,
            )
            self.change_folder()
        else:
            try:
                # Reopen only: a missing CSV in the saved folder is reported
                # rather than silently re-created empty.
                snapshot = read_snapshot(folder)
            except CsvOpenError as exc:
                self._show_error(
                    "Could not open the saved CSV folder",
                    f"{exc}\n\nUse Change CSV Folder to choose a folder.",
                )
                return
            self.set_snapshot(snapshot)
        if self._snapshot is not None:
            self.offer_recovery_draft()

    def offer_recovery_draft(self) -> None:
        """Offer **Reopen** / **Discard** for a stored recovery draft. Closing
        the prompt keeps the draft for the next launch."""
        try:
            draft = recovery.load_draft(self.install_dir)
        except recovery.DraftLoadError as exc:
            if messagebox.askyesno(
                "Recovery draft unreadable",
                f"{exc}\n\nDiscard it? Choose No to keep the file for now.",
                icon=messagebox.WARNING,
                default=messagebox.NO,
                parent=self,
            ):
                self._discard_draft()
            return
        if draft is None:
            return

        rec = draft.record
        summary = "\n".join(
            f"{label}: {value}"
            for label, value in (
                ("Company", rec.company),
                ("Role", rec.role),
                ("Applied on", rec.applied_on),
                ("Posting URL", rec.posting_url),
            )
            if value
        )
        choice = ask_choice(
            self,
            title="Unsaved application",
            message="An application that could not be saved earlier was kept "
            "as a recovery draft.\n\n" + summary + "\n\nReopen it as a new "
            "application, or discard it?",
            choices=(("Reopen", "reopen"), ("Discard", "discard")),
            default="reopen",
        )
        if choice == "reopen":
            self.new_application(record=draft.record, draft=draft)
        elif choice == "discard":
            self._discard_draft()

    def _discard_draft(self) -> None:
        try:
            recovery.discard_draft(self.install_dir)
        except recovery.DraftError as exc:
            self._show_error("Could not discard the recovery draft", str(exc))

    def change_folder(self) -> None:
        """Pick a folder; switch only if its CSV opens and settings save."""
        if self._editors:
            return  # forms are bound to the active CSV (button is disabled)
        initial = self._snapshot.path.parent if self._snapshot else None
        chosen = filedialog.askdirectory(
            parent=self,
            title="Choose CSV folder",
            mustexist=True,
            initialdir=str(initial) if initial else None,
        )
        if not chosen:
            return  # canceled: keep the current folder and rows
        self.open_folder(chosen)

    def open_folder(self, candidate: str | os.PathLike[str]) -> bool:
        """Open or initialize ``candidate`` and make it active. On failure the
        current folder, rows, and settings are kept and an error is shown."""
        try:
            snapshot = activate_folder(self.install_dir, candidate)
        except (CsvOpenError, SettingsError) as exc:
            self._show_error("Could not use that folder", str(exc))
            return False
        self.set_snapshot(snapshot)
        return True

    def set_snapshot(self, snapshot: Snapshot) -> None:
        """Show ``snapshot``'s rows (also how later steps refresh the table)."""
        self._snapshot = snapshot
        self.new_button.configure(state="normal")
        self._update_folder_label()
        self.refresh_view()

    def refresh_from_disk(self) -> bool:
        """Reload the active CSV into the table. On failure the current rows
        stay and an error is shown."""
        if self._snapshot is None:
            return False
        try:
            snapshot = read_snapshot(self._snapshot.path.parent)
        except CsvOpenError as exc:
            self._show_error("Could not reload applications.csv", str(exc))
            return False
        self.set_snapshot(snapshot)
        return True

    def _update_folder_label(self) -> None:
        if self._snapshot is None:
            self.folder_label.configure(
                text="No CSV folder selected. Use Change CSV Folder to choose one."
            )
        else:
            self.folder_label.configure(text=f"CSV: {self._snapshot.path}")

    # --- View ---------------------------------------------------------------

    def _read_controls(self) -> ViewState:
        resume = self.resume_menu.get()
        status = self.status_menu.get()
        return ViewState(
            query=self.search_var.get(),
            resume=None if resume == _ALL else ("" if resume == _BLANK_RESUME else resume),
            status=None if status == _ALL else status,
            sort_column=self._state.sort_column,
            ascending=self._state.ascending,
        )

    def _on_controls_changed(self) -> None:
        self._state = self._read_controls()
        self.refresh_view()

    def toggle_sort(self, column: str) -> None:
        self._state = self._state.toggle_sort(column)
        self.refresh_view()

    @property
    def view_state(self) -> ViewState:
        return self._state

    def refresh_view(self) -> None:
        records = self._snapshot.rows if self._snapshot else ()
        self._rows = build_view(records, self._state)
        self.table.render(self._rows, self._state)
        if self._snapshot is None:
            self.count_label.configure(text="")
        else:
            self.count_label.configure(
                text=f"Showing {len(self._rows)} of {len(records)} applications"
            )

    # --- Editors ----------------------------------------------------------------

    def _open_row(self, position: int) -> None:
        if self._snapshot is None:
            return
        self.on_open_row(position, self._snapshot)

    def _current_for_form(self) -> Snapshot | None:
        """Snapshot for a form opening now, re-read from disk. Refreshes the
        table if the file changed. ``None`` (with an error shown) if the CSV
        cannot be read."""
        if self._snapshot is None:
            return None
        try:
            check = check_current(self._snapshot)
        except CsvOpenError as exc:
            self._show_error("Could not open applications.csv", str(exc))
            return None
        if check.stale:
            self.set_snapshot(check.snapshot)
        return check.snapshot

    def new_application(
        self, record: Record | None = None, draft: recovery.Draft | None = None
    ) -> EditorDialog | None:
        """Open a new-application form (``draft`` when reopening a recovery
        draft). The form's snapshot is captured now."""
        snapshot = self._current_for_form()
        if snapshot is None:
            return None
        session = EditorSession.new(self.install_dir, snapshot, draft=draft)
        title = "Recovered Application" if draft is not None else "New Application"
        return self._open_editor(session, record or new_record(), title)

    def open_row_editor(self, position: int, displayed: Snapshot) -> EditorDialog | None:
        """Open the edit form for the row at original CSV ``position`` of the
        ``displayed`` snapshot. If the file changed since the table was
        drawn, refresh the table and ask the user to select the row again
        rather than risk opening a different row at that position."""
        try:
            check = check_current(displayed)
        except CsvOpenError as exc:
            self._show_error("Could not open applications.csv", str(exc))
            return None
        if check.stale:
            self.set_snapshot(check.snapshot)
            messagebox.showinfo(
                "applications.csv changed",
                "applications.csv changed since the table was loaded. The "
                "table has been refreshed; select the application again.",
                parent=self,
            )
            return None
        session = EditorSession.for_row(self.install_dir, check.snapshot, position)
        record = session.original
        name = record.company or record.role or f"row {position + 1}"
        return self._open_editor(session, record, f"Edit Application - {name}")

    def _open_editor(self, session: EditorSession, record: Record, title: str) -> EditorDialog:
        dialog = EditorDialog(
            self,
            session,
            record,
            EditorCallbacks(
                refresh_from_disk=self.refresh_from_disk,
                closed=self._editor_closed,
            ),
            title=title,
        )
        self._editors.add(dialog)
        self._update_editor_controls()
        return dialog

    def _editor_closed(self, dialog: EditorDialog) -> None:
        self._editors.discard(dialog)
        self._update_editor_controls()

    @property
    def open_editors(self) -> frozenset[EditorDialog]:
        return frozenset(self._editors)

    def _update_editor_controls(self) -> None:
        # Every open form is bound to the active CSV; switching folders
        # underneath one would let it write to a file it never read.
        state = "disabled" if self._editors else "normal"
        self.change_folder_button.configure(state=state)

    # --- Helpers --------------------------------------------------------------

    def _show_error(self, title: str, message: str) -> None:
        messagebox.showerror(title, message, parent=self)


def _fatal(message: str) -> None:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(APP_TITLE, message, parent=root)
    root.destroy()


def run(install_dir: str | os.PathLike[str] | None = None) -> None:
    install = resolve_install_dir(install_dir)
    error = check_install_dir_writable(install)
    if error:
        _fatal(error)
        sys.exit(1)
    ctk.set_appearance_mode("System")
    ctk.set_default_color_theme("blue")
    App(install).mainloop()
