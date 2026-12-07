"""Applications table: a ``ttk.Treeview`` styled to match CustomTkinter.

The table only renders rows computed by :mod:`jobtracker.core.view` and
forwards heading clicks and row double-clicks. Each item's iid is the row's
original CSV position, so the position survives filtering and sorting.
"""

from __future__ import annotations

import tkinter.font as tkfont
from collections.abc import Callable, Sequence
from tkinter import ttk

import customtkinter as ctk

from jobtracker.core.view import COLUMNS, SORTABLE_COLUMNS, ViewRow, ViewState, heading_text

_STYLE = "JobTracker.Treeview"
_COLUMN_WIDTHS = {
    "company": 180,
    "role": 240,
    "location": 160,
    "applied_on": 110,
    "resume": 80,
    "status": 100,
}


def _one_line(value: str) -> str:
    return " ".join(value.split())


class ApplicationsTable(ctk.CTkFrame):
    def __init__(
        self,
        master,
        *,
        on_sort: Callable[[str], None],
        on_open: Callable[[int], None],
        **kwargs,
    ) -> None:
        super().__init__(master, **kwargs)
        self._on_sort = on_sort
        self._on_open = on_open

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._style = ttk.Style(self)
        # "clam" honours background/heading colours on Windows; the native
        # "vista" theme ignores most of them.
        self._style.theme_use("clam")

        columns = [key for key, _ in COLUMNS]
        self.tree = ttk.Treeview(
            self, columns=columns, show="headings", selectmode="browse", style=_STYLE
        )
        for key, label in COLUMNS:
            if key in SORTABLE_COLUMNS:
                self.tree.heading(key, text=label, command=lambda k=key: self._on_sort(k))
            else:
                self.tree.heading(key, text=label)
            self.tree.column(key, width=_COLUMN_WIDTHS[key], minwidth=60, stretch=True)

        self._scroll = ctk.CTkScrollbar(self, command=self.tree.yview)
        self.tree.configure(yscrollcommand=self._scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        self._scroll.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)

        self.tree.bind("<Double-1>", self._handle_double_click)
        self.tree.bind("<Return>", self._handle_return)

        self._apply_style()

    # --- Rendering -----------------------------------------------------------

    def render(self, rows: Sequence[ViewRow], state: ViewState) -> None:
        """Replace the table contents, keeping the selection if that CSV row
        is still shown."""
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for row in rows:
            values = [_one_line(getattr(row.record, key)) for key, _ in COLUMNS]
            self.tree.insert("", "end", iid=str(row.position), values=values)
        for key, _ in COLUMNS:
            self.tree.heading(key, text=heading_text(key, state))
        keep = [iid for iid in selected if self.tree.exists(iid)]
        if keep:
            self.tree.selection_set(keep)
            self.tree.see(keep[0])

    def displayed_positions(self) -> list[int]:
        """CSV positions in display order (used by smoke checks)."""
        return [int(iid) for iid in self.tree.get_children()]

    # --- Events -------------------------------------------------------------

    def _handle_double_click(self, event) -> None:
        if self.tree.identify_region(event.x, event.y) != "cell":
            return  # ignore headings, separators, and empty space
        iid = self.tree.identify_row(event.y)
        if iid:
            self._on_open(int(iid))

    def _handle_return(self, _event) -> None:
        focus = self.tree.focus()
        if focus:
            self._on_open(int(focus))

    # --- Theme --------------------------------------------------------------

    def _set_appearance_mode(self, mode_string) -> None:
        super()._set_appearance_mode(mode_string)
        self._apply_style()

    def _apply_style(self) -> None:
        theme = ctk.ThemeManager.theme
        pick = self._apply_appearance_mode
        background = pick(theme["CTkEntry"]["fg_color"])
        text = pick(theme["CTkLabel"]["text_color"])
        heading_bg = pick(theme["CTkFrame"]["top_fg_color"])
        heading_active = pick(theme["CTkFrame"]["border_color"])
        selected = pick(theme["CTkButton"]["fg_color"])
        selected_text = pick(theme["CTkButton"]["text_color"])

        font = tkfont.nametofont("TkDefaultFont")
        row_height = font.metrics("linespace") + 10

        self._style.configure(
            _STYLE,
            background=background,
            fieldbackground=background,
            foreground=text,
            rowheight=row_height,
            borderwidth=0,
        )
        self._style.map(
            _STYLE,
            background=[("selected", selected)],
            foreground=[("selected", selected_text)],
        )
        self._style.configure(
            f"{_STYLE}.Heading",
            background=heading_bg,
            foreground=text,
            relief="flat",
            padding=(6, 4),
        )
        self._style.map(f"{_STYLE}.Heading", background=[("active", heading_active)])
        self._style.layout(_STYLE, [("Treeview.treearea", {"sticky": "nsew"})])
