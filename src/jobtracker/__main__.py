"""Entry point for ``python -m jobtracker`` and the PyInstaller build.

PyInstaller runs this file as a top-level script, so it must use absolute
imports only.
"""

from jobtracker.ui.app import run


def main() -> None:
    run()


if __name__ == "__main__":
    main()
