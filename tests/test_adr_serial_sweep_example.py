"""Run the style guide's published ADR serial namespace sweep example."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

from adr_serial_sweep_test_support import (
    commit_adr,
    create_bare_remote,
    find_adr_example_body,
    git,
    init_repository,
    install_launcher,
    isolated_git_environment,
)


@pytest.mark.slow
def test_the_published_adr_sweep_example_runs_from_a_consumer_checkout(
    tmp_path: Path,
) -> None:
    """The style guide's marked shell example works from an unrelated checkout."""
    body = find_adr_example_body("adr-serial-namespace-sweep")
    consumer = init_repository(tmp_path / "consumer")
    commit_adr(
        consumer,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    create_bare_remote(consumer, tmp_path / "origin.git", "origin")
    bin_directory = tmp_path / "bin"
    install_launcher(bin_directory / "adr-serial-sweep")
    environment = isolated_git_environment()
    environment["HELPER_TOOLS_REPO_DIR"] = str(Path(__file__).resolve().parents[1])
    environment["PATH"] = os.pathsep.join(
        [str(bin_directory), environment.get("PATH", os.defpath)]
    )

    result = subprocess.run(  # noqa: S603 - fixed bash argv, published example.
        ["bash", "-euo", "pipefail", "-c", body],
        cwd=consumer,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "docs/adrs/adr-0001-example.md" in result.stdout
    assert "highest visible serial: 0001" in result.stdout
    assert "collisions:\n  none" in result.stdout


def test_the_published_example_stops_when_the_refresh_fails(
    tmp_path: Path,
) -> None:
    """A failed fetch prevents the sweep because the example uses `&&`."""
    body = find_adr_example_body("adr-serial-namespace-sweep")
    consumer = init_repository(tmp_path / "consumer")
    commit_adr(
        consumer,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    git(
        consumer,
        "remote",
        "add",
        "origin",
        "file:///nonexistent/adr-serial-sweep.git",
    )
    bin_directory = tmp_path / "bin"
    install_launcher(bin_directory / "adr-serial-sweep")
    environment = isolated_git_environment()
    environment["HELPER_TOOLS_REPO_DIR"] = str(
        Path(__file__).resolve().parents[1]
    )
    environment["PATH"] = os.pathsep.join(
        [str(bin_directory), environment.get("PATH", os.defpath)]
    )

    result = subprocess.run(  # noqa: S603 - fixed bash argv, published example.
        ["bash", "-uo", "pipefail", "-c", body],
        cwd=consumer,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )

    assert result.returncode != 0, (result.stdout, result.stderr)
    assert "ADR serial namespace sweep" not in result.stdout