"""Small modal dialogs with custom button labels (Tk's messagebox only offers
Yes/No/OK/Cancel)."""

from __future__ import annotations

from collections.abc import Sequence

import customtkinter as ctk

from jobtracker.core.duplicates import DuplicateMatch


class ChoiceDialog(ctk.CTkToplevel):
    """Modal message with one button per choice.

    :meth:`ask` returns the chosen value, or ``None`` if the window was closed
    without choosing.
    """

    def __init__(
        self,
        parent,
        *,
        title: str,
        message: str,
        choices: Sequence[tuple[str, str]],
        details: str = "",
        default: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.result: str | None = None
        self.title(title)
        self.resizable(True, bool(details))
        self.transient(parent.winfo_toplevel())
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self, text=message, justify="left", anchor="w", wraplength=480
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))

        row = 1
        if details:
            box = ctk.CTkTextbox(self, width=520, height=180, wrap="word")
            box.insert("1.0", details)
            box.configure(state="disabled")
            box.grid(row=row, column=0, sticky="nsew", padx=16, pady=(0, 8))
            self.grid_rowconfigure(row, weight=1)
            row += 1

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=row, column=0, sticky="e", padx=16, pady=(4, 16))
        focus_button = None
        for i, (label, value) in enumerate(choices):
            button = ctk.CTkButton(
                buttons, text=label, width=110, command=lambda v=value: self._choose(v)
            )
            button.grid(row=0, column=i, padx=(8 if i else 0, 0))
            if value == default:
                focus_button = button

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())
        self._focus_button = focus_button

    def _choose(self, value: str) -> None:
        self.result = value
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()

    def ask(self) -> str | None:
        # CTkToplevel can open behind its parent on Windows; raise it first.
        self.lift()
        self.after(50, self._take_focus)
        self.wait_visibility()
        self.grab_set()
        self.wait_window()
        return self.result

    def _take_focus(self) -> None:
        if not self.winfo_exists():
            return
        self.lift()
        self.focus_force()
        if self._focus_button is not None:
            self._focus_button.focus_set()


def ask_choice(parent, **kwargs) -> str | None:
    return ChoiceDialog(parent, **kwargs).ask()


class PasteDialog(ctk.CTkToplevel):
    """Modal paste box for the import fallback.

    :meth:`ask` returns the pasted text, or ``None`` if the user canceled or
    closed the window.
    """

    def __init__(self, parent, *, title: str, message: str) -> None:
        super().__init__(parent)
        self.result: str | None = None
        self.title(title)
        self.geometry("640x520")
        self.minsize(420, 320)
        self.transient(parent.winfo_toplevel())
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            self, text=message, justify="left", anchor="w", wraplength=600
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))

        self.box = ctk.CTkTextbox(self, wrap="word", undo=True)
        self.box.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 8))

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=2, column=0, sticky="e", padx=16, pady=(4, 16))
        ctk.CTkButton(
            buttons, text="Cancel", width=110, command=self._cancel,
            fg_color="transparent", border_width=1, text_color=("gray10", "gray90"),
        ).grid(row=0, column=0, padx=(0, 8))
        ctk.CTkButton(
            buttons, text="Use pasted text", width=130, command=self._accept
        ).grid(row=0, column=1)

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())

    def _accept(self) -> None:
        self.result = self.box.get("1.0", "end-1c")
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()

    def ask(self) -> str | None:
        self.lift()
        self.after(50, self._take_focus)
        self.wait_visibility()
        self.grab_set()
        self.wait_window()
        return self.result

    def _take_focus(self) -> None:
        if not self.winfo_exists():
            return
        self.lift()
        self.focus_force()
        self.box.focus_set()


def ask_paste(parent, **kwargs) -> str | None:
    return PasteDialog(parent, **kwargs).ask()


def describe_duplicates(matches: Sequence[DuplicateMatch]) -> str:
    """One block per matching row, in CSV order."""
    blocks = []
    for match in matches:
        rec = match.record
        reasons = []
        if match.by_url:
            reasons.append("same posting URL")
        if match.by_company_req:
            reasons.append("same company and requisition ID")
        blocks.append(
            "\n".join(
                [
                    f"CSV row {match.position + 1}: "
                    f"{rec.company or '(no company)'} - {rec.role or '(no role)'}",
                    f"  Applied on {rec.applied_on}, status {rec.status}"
                    + (f", req ID {rec.req_id}" if rec.req_id else ""),
                    f"  {rec.posting_url}",
                    f"  Matches by: {', '.join(reasons)}",
                ]
            )
        )
    return "\n\n".join(blocks)


def confirm_duplicates(parent, matches: Sequence[DuplicateMatch]) -> bool:
    """Show every matching row; true only for **Save anyway**."""
    count = len(matches)
    noun = "application matches" if count == 1 else "applications match"
    choice = ask_choice(
        parent,
        title="Possible duplicate",
        message=f"{count} existing {noun} this one. Save it anyway?",
        details=describe_duplicates(matches),
        choices=(("Save anyway", "save"), ("Cancel", "cancel")),
        default="cancel",
    )
    return choice == "save"
