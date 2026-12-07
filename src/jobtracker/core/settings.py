"""Install directory resolution and ``settings.json`` persistence.

The install directory holds ``settings.json`` (and, from Step 4, the
recovery draft). During development it is the project root; in the frozen
PyInstaller build it is the folder containing ``JobTracker.exe``. Callers and
tests may pass an explicit directory instead.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path

SETTINGS_FILENAME = "settings.json"
_TARGET_KEY = "target_folder"

# src/jobtracker/core/settings.py -> parents[3] is the project root.
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def resolve_install_dir(
    override: str | os.PathLike[str] | None = None,
    *,
    frozen: bool | None = None,
    executable: str | os.PathLike[str] | None = None,
) -> Path:
    """Return the install directory.

    ``override`` wins when given. Otherwise a frozen build uses the folder of
    the executable and a development run uses the project root. ``frozen`` and
    ``executable`` default to ``sys.frozen`` / ``sys.executable`` and exist so
    tests can simulate a frozen build.
    """
    if override is not None:
        return Path(override).resolve()
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        exe = Path(executable if executable is not None else sys.executable)
        return exe.resolve().parent
    return _PROJECT_ROOT


def check_install_dir_writable(install_dir: str | os.PathLike[str]) -> str | None:
    """Return ``None`` if files can be created in ``install_dir``, else an
    error message suitable for showing to the user before exiting."""
    directory = Path(install_dir)
    if not directory.is_dir():
        return f"The install folder does not exist: {directory}"
    probe = directory / f".jobtracker-write-test-{secrets.token_hex(8)}"
    try:
        with open(probe, "xb") as fh:
            fh.write(b"ok")
    except OSError as exc:
        return (
            f"The install folder is not writable: {directory}\n"
            f"({exc.strerror or exc}). Move JobTracker to a folder you can write to."
        )
    finally:
        try:
            probe.unlink()
        except OSError:
            pass
    return None


class SettingsError(Exception):
    """``settings.json`` could not be written."""


@dataclass(frozen=True)
class Settings:
    target_folder: Path | None = None


def settings_path(install_dir: str | os.PathLike[str]) -> Path:
    return Path(install_dir) / SETTINGS_FILENAME


def load_settings(install_dir: str | os.PathLike[str]) -> Settings:
    """Read ``settings.json``. A missing, unreadable, or malformed file (or a
    blank/non-string folder value) yields no saved folder, so the UI asks the
    user to pick one again."""
    try:
        data = json.loads(settings_path(install_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    if not isinstance(data, dict):
        return Settings()
    folder = data.get(_TARGET_KEY)
    if not isinstance(folder, str) or not folder:
        return Settings()
    return Settings(target_folder=Path(folder))


def save_settings(install_dir: str | os.PathLike[str], settings: Settings) -> None:
    """Write ``settings.json`` atomically (temp file + ``os.replace``).

    Raises ``SettingsError`` on failure; any existing file is left intact.
    """
    path = settings_path(install_dir)
    data = {
        _TARGET_KEY: str(settings.target_folder) if settings.target_folder else None
    }
    payload = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    tmp = path.with_name(f"{path.name}.tmp-{secrets.token_hex(8)}")
    try:
        with open(tmp, "xb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        raise SettingsError(f"Could not save settings to {path}: {exc}") from exc
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
