import json
import os
from pathlib import Path

import pytest

from jobtracker.core import settings as settings_mod
from jobtracker.core.settings import (
    Settings,
    SettingsError,
    check_install_dir_writable,
    load_settings,
    resolve_install_dir,
    save_settings,
    settings_path,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


# --- Install directory resolution ------------------------------------------

def test_dev_install_dir_is_project_root():
    assert resolve_install_dir(frozen=False) == PROJECT_ROOT
    assert (resolve_install_dir(frozen=False) / "pyproject.toml").is_file()


def test_default_is_dev_when_not_frozen(monkeypatch):
    monkeypatch.delattr("sys.frozen", raising=False)
    assert resolve_install_dir() == PROJECT_ROOT


def test_frozen_install_dir_is_executable_parent(tmp_path):
    exe = tmp_path / "portable" / "JobTracker.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    assert resolve_install_dir(frozen=True, executable=exe) == exe.parent.resolve()


def test_frozen_detected_from_sys(monkeypatch, tmp_path):
    exe = tmp_path / "JobTracker.exe"
    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys.executable", str(exe))
    assert resolve_install_dir() == tmp_path.resolve()


def test_override_wins(tmp_path):
    assert resolve_install_dir(tmp_path, frozen=True, executable="C:/x/y.exe") == (
        tmp_path.resolve()
    )


# --- Writability check -----------------------------------------------------

def test_writable_install_dir(tmp_path):
    assert check_install_dir_writable(tmp_path) is None
    assert list(tmp_path.iterdir()) == []  # probe file cleaned up


def test_missing_install_dir_reported(tmp_path):
    msg = check_install_dir_writable(tmp_path / "nope")
    assert msg and "does not exist" in msg


def test_unwritable_install_dir_reported(tmp_path, monkeypatch):
    real_open = open

    def deny(path, mode="r", *a, **kw):
        if "x" in mode or "w" in mode:
            raise PermissionError(13, "Access is denied")
        return real_open(path, mode, *a, **kw)

    monkeypatch.setattr("builtins.open", deny)
    msg = check_install_dir_writable(tmp_path)
    assert msg and "not writable" in msg


# --- settings.json ---------------------------------------------------------

def test_missing_settings_means_no_folder(tmp_path):
    assert load_settings(tmp_path) == Settings()


def test_settings_round_trip(tmp_path):
    target = tmp_path / "Jobs – Ünïcode"
    save_settings(tmp_path, Settings(target_folder=target))
    assert load_settings(tmp_path).target_folder == target
    data = json.loads(settings_path(tmp_path).read_text(encoding="utf-8"))
    assert data == {"target_folder": str(target)}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["settings.json"]


@pytest.mark.parametrize(
    "content", ["not json", "[]", '{"target_folder": 5}', '{"target_folder": ""}']
)
def test_malformed_settings_means_no_folder(tmp_path, content):
    settings_path(tmp_path).write_text(content, encoding="utf-8")
    assert load_settings(tmp_path) == Settings()


def test_failed_settings_save_keeps_old_file(tmp_path, monkeypatch):
    save_settings(tmp_path, Settings(target_folder=tmp_path / "old"))
    before = settings_path(tmp_path).read_bytes()

    def boom(src, dst):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(settings_mod.os, "replace", boom)
    with pytest.raises(SettingsError):
        save_settings(tmp_path, Settings(target_folder=tmp_path / "new"))
    assert settings_path(tmp_path).read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["settings.json"]
