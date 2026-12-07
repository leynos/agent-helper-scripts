"""Shared Git fixtures for the ADR serial namespace integration tests.

The autouse `isolated_git` fixture removes ambient Git configuration from the
pytest process, and `set_remote_head` creates the symbolic remote `HEAD` that
the sweep must exclude. `tests/test_adr_serial_sweep_git.py` and
`tests/test_adr_serial_sweep_delivery.py` import them alongside the repository
helpers in `adr_serial_sweep_test_support`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from adr_serial_sweep_test_support import git, pytest_git_isolation


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate the pytest process from ambient Git configuration."""
    pytest_git_isolation(monkeypatch)


def set_remote_head(repository: Path, remote: str = "origin") -> None:
    """Point the remote's symbolic HEAD at its main branch."""
    git(
        repository,
        "symbolic-ref",
        f"refs/remotes/{remote}/HEAD",
        f"refs/remotes/{remote}/main",
    )