"""Main application window (packaging spike: a themed hello-world)."""

import customtkinter as ctk

from jobtracker import __version__


class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("JobTracker")
        self.geometry("480x280")
        self.minsize(360, 220)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        frame = ctk.CTkFrame(self)
        frame.grid(row=0, column=0, padx=20, pady=20, sticky="nsew")
        frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            frame,
            text="Hello from JobTracker",
            font=ctk.CTkFont(size=22, weight="bold"),
        ).grid(row=0, column=0, padx=16, pady=(20, 4))

        ctk.CTkLabel(
            frame,
            text=f"Version {__version__} · CustomTkinter {ctk.__version__}",
            font=ctk.CTkFont(size=13),
        ).grid(row=1, column=0, padx=16, pady=(0, 12))

        self._appearance = ctk.CTkSegmentedButton(
            frame,
            values=["Light", "Dark", "System"],
            command=lambda mode: ctk.set_appearance_mode(mode),
        )
        self._appearance.set("System")
        self._appearance.grid(row=2, column=0, padx=16, pady=6)

        ctk.CTkButton(frame, text="Close", command=self.destroy).grid(
            row=3, column=0, padx=16, pady=(6, 20)
        )


def run() -> None:
    ctk.set_appearance_mode("System")
    ctk.set_default_color_theme("blue")
    App().mainloop()
