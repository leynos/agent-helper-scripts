"""Behavioural checks of the ``vidai-mock`` skill against bundled providers.

The server starts once for the module with the flags the scenarios need, and
the scenarios in ``features/vidai_mock_providers.feature`` each restate one of
the skill's claims. See ``conftest.py`` for the shared steps and for why a
missing binary fails the run instead of skipping it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import re
import subprocess
import typing as typ

import pytest
from pytest_bdd import scenarios, then

from vidai_support import MockServer, running_server

if typ.TYPE_CHECKING:
    import vidaimock_pin

SKILL = Path(__file__).resolve().parents[2] / "skills" / "vidai-mock" / "SKILL.md"
TARGET_VERSION = re.compile(r"^Target version: `vidaimock` (\S+?)\.?\s", re.MULTILINE)

scenarios("features/vidai_mock_providers.feature")


@pytest.fixture(scope="module")
def server(pinned_binary: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[MockServer]:
    """Run one binary with `--seen`, `--mode realistic` and a 1 MiB body limit.

    Parameters
    ----------
    pinned_binary : Path
        Digest-verified VidaiMock executable.
    tmp_path_factory : pytest.TempPathFactory
        Factory for this module's isolated server directory.

    Yields
    ------
    MockServer
        Server shared by this module and stopped when the module finishes.
    """
    with running_server(
        pinned_binary,
        tmp_path_factory.mktemp("vidai-providers"),
        ["--seen", "--mode", "realistic", "--max-body-mb", "1"],
    ) as running:
        yield running


@then("the skill's target version is the pinned version")
def _skill_targets_pin(pin: vidaimock_pin.Pin) -> None:
    """A retarget of the skill must move the pin with it, and the reverse."""
    found = TARGET_VERSION.search(SKILL.read_text(encoding="utf-8"))
    assert found, f"{SKILL} has no 'Target version: `vidaimock` X' line"
    assert found.group(1) == pin.version, (
        f"SKILL.md targets {found.group(1)} but tests/vidai_mock/pin.toml pins {pin.version}"
    )


@then("the pinned binary reports that version")
def _binary_version(pinned_binary: Path, pin: vidaimock_pin.Pin) -> None:
    """The verified executable identifies itself as the pinned release."""
    completed = subprocess.run(  # noqa: S603 - the binary is digest-verified.
        [str(pinned_binary), "--version"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert completed.stdout.strip() == f"vidaimock {pin.version}", (
        f"expected vidaimock {pin.version}, got {completed.stdout.strip()!r}"
    )
