#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = ["cyclopts>=5.5.3,<6", "cuprum==0.2.0b2"]
# ///
"""Check every visible Git ref for shared ADR serial collisions.

The sweep is read-only and works offline. In a partial clone it refuses to run
unless the installed Git honours ``GIT_NO_LAZY_FETCH`` (Git 2.45 or newer), so
a missing ADR blob cannot be fetched into the checkout; a full clone works with
older Git. Run it from a repository after a ``git fetch --all --prune`` so the
refs it sees are current:

    adr-serial-sweep --repository .

In a ``--single-branch`` clone, ``git fetch --all --prune`` updates only the
configured branches. Add fetch refspecs for every relevant branch, or use a
clone that tracks them, before treating a clean result as estate-wide. A remote
with ``remote.<name>.skipFetchAll=true`` is skipped by ``git fetch --all``;
fetch it explicitly. The sweep reads ``refs/heads/`` and ``refs/remotes/``; a
remote whose fetch refspec writes to another namespace is not visible.

The installed ``adr-serial-sweep`` launcher uses the managed helper checkout.
A contributor without the helper bootstrap can run this file directly from an
``agent-helper-scripts`` checkout:

    uv run --script scripts/adr_serial_sweep_cli.py --repository /path/to/repo

Exit status ``0`` means the visible namespace is clean, ``1`` means at least one
serial is held by two or more distinct ADR paths, and ``2`` means the scan was
incomplete or a Git command failed. Status ``2`` takes precedence over ``1``.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import sys
from typing import Annotated

import cyclopts
from cyclopts import App, Parameter

# A symlinked launcher must still import the modules beside the real script.
_SCRIPT_DIRECTORY = Path(__file__).resolve().parent
if str(_SCRIPT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIRECTORY))

import adr_serial_sweep
from adr_serial_sweep_git import open_git_reader
from adr_serial_sweep_model import GitReader, SweepStatus

#: Environment-variable prefix for command parameters.
ENVIRONMENT_PREFIX = "ADR_SERIAL_SWEEP_"

#: Process exit status for a clean visible namespace.
EXIT_CLEAN = 0

#: Process exit status for at least one serial collision.
EXIT_COLLISION = 1

#: Process exit status for an incomplete scan.
EXIT_ERROR = 2

#: Map the domain outcome onto the documented process exit contract.
_STATUS_TO_EXIT = {
    SweepStatus.CLEAN: EXIT_CLEAN,
    SweepStatus.COLLISION: EXIT_COLLISION,
    SweepStatus.INCOMPLETE: EXIT_ERROR,
}

#: A callable that resolves a repository into a `GitReader`.
ReaderFactory = Callable[[Path], GitReader]


def execute(
    repository: Path,
    reader_factory: ReaderFactory = open_git_reader,
) -> int:
    """Scan ``repository`` and print the report, returning its exit status.

    Parameters
    ----------
    repository
        Git repository to inspect.
    reader_factory
        Resolves the repository into a reader. The default opens the real
        cuprum adapter; tests can inject a fake to cover the status mapping.

    Returns
    -------
    int
        The documented scan status: ``0`` for clean, ``1`` for collisions, or
        ``2`` for an incomplete scan.
    """
    try:
        reader = reader_factory(repository)
        report = adr_serial_sweep.sweep(reader)
    except adr_serial_sweep.SweepError as error:
        print(f"adr-serial-sweep: error: {error}", file=sys.stderr)
        return EXIT_ERROR
    print(adr_serial_sweep.format_report(report))
    return _STATUS_TO_EXIT[report.status]


def run_command(
    *,
    repository: Annotated[
        Path,
        Parameter(
            help="Git repository to scan; defaults to the current directory.",
        ),
    ] = Path("."),
) -> int:
    """Scan one repository and print the serial namespace report.

    Parameters
    ----------
    repository
        Git repository to inspect. Relative paths resolve from the current
        working directory.

    Returns
    -------
    int
        The documented scan status: ``0`` for clean, ``1`` for collisions, or
        ``2`` for an incomplete scan.
    """
    return execute(repository)


def build_app() -> App:
    """Build the Cyclopts application for the sweep command.

    Returns
    -------
    App
        An application whose default command is `run_command`.
    """
    app = App(
        name="adr-serial-sweep",
        config=cyclopts.config.Env(ENVIRONMENT_PREFIX, command=False),
        help="Check every visible Git ref for shared ADR serial collisions.",
    )
    app.default(run_command)
    return app


def cli() -> None:
    """Run the command-line interface and exit with the documented status."""
    raise SystemExit(build_app()(result_action="return_value"))


if __name__ == "__main__":
    cli()