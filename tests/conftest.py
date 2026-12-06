from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]

_RUNTIME_PATTERNS = (
    "settings.json",
    "settings.json.tmp-*",
    "recovery-draft.json",
    "recovery-draft.json.tmp-*",
    "applications.csv",
    "applications.csv.tmp-*",
)


def _root_runtime_files() -> dict[str, float]:
    found = {}
    for pattern in _RUNTIME_PATTERNS:
        for p in PROJECT_ROOT.glob(pattern):
            found[p.name] = p.stat().st_mtime_ns
    return found


@pytest.fixture(autouse=True, scope="session")
def _project_root_untouched():
    """Fail the run if any test creates or modifies runtime files in the
    project root; tests must use temporary install and target folders."""
    before = _root_runtime_files()
    yield
    after = _root_runtime_files()
    assert after == before, f"tests wrote runtime files to {PROJECT_ROOT}"
