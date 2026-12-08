"""Run the published ADR serial namespace sweep examples.

The tests extract the marked shell fences from the shipped documentation style
guide and v0.3.0 migration guide with `load_marked_example`, execute them from
a consumer checkout, and prove that a failed refresh stops the sweep.
"""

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
from tested_example_test_support import load_marked_example

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_GUIDE_PATH = REPOSITORY_ROOT / "docs" / "v0-3-0-migration-guide.md"


def _run_example(
    body: str,
    consumer: Path,
    bin_directory: Path,
    *,
    errexit: bool,
) -> subprocess.CompletedProcess[str]:
    """Run a published example in a consumer checkout with an isolated launcher."""
    environment = isolated_git_environment()
    environment.pop("BASH_ENV", None)
    environment["HELPER_TOOLS_REPO_DIR"] = str(REPOSITORY_ROOT)
    environment["PATH"] = os.pathsep.join(
        [str(bin_directory), environment.get("PATH", os.defpath)]
    )
    shell_flags = "-euo" if errexit else "-uo"
    return subprocess.run(  # noqa: S603 - fixed bash argv, published example.
        ["bash", shell_flags, "pipefail", "-c", body],
        cwd=consumer,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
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

    result = _run_example(body, consumer, bin_directory, errexit=True)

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

    result = _run_example(body, consumer, bin_directory, errexit=False)

    assert result.returncode == 128, (result.stdout, result.stderr)
    assert "nonexistent" in result.stderr, result.stderr
    assert "ADR serial namespace sweep" not in result.stdout


@pytest.mark.slow
def test_the_published_migration_example_runs_from_a_consumer_checkout(
    tmp_path: Path,
) -> None:
    """The migration guide's marked example works from a consumer checkout."""
    example = load_marked_example(
        MIGRATION_GUIDE_PATH, "adr-serial-sweep-migration"
    )
    consumer = init_repository(tmp_path / "consumer")
    commit_adr(
        consumer,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    create_bare_remote(consumer, tmp_path / "origin.git", "origin")
    bin_directory = tmp_path / "bin"
    install_launcher(bin_directory / "adr-serial-sweep")

    result = _run_example(example.body, consumer, bin_directory, errexit=True)

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "docs/adrs/adr-0001-example.md" in result.stdout
    assert "highest visible serial: 0001" in result.stdout