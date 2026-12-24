"""Compose the shell lines that run the shipped `scrutineer-*` scripts.

The `scrutineer` entry in `agents/subagents.yml` tells the agent to run the
scripts under `agents/scripts`. The tests run those same files, so they stay the
single authoritative copy of each procedure.
"""

from __future__ import annotations

import shlex
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "agents" / "scripts"

# The harness binds the assignment as shell variables. Each option of a script
# is bound to the variable of the same meaning; optional ones are passed only
# when a test sets that variable.
_STATE_DIR = '"${status_state_dir:-${assignment_bundle_dir:-$bundle_dir}}"'
_REQUIRED = {
    "repo": '"$repo"',
    "pr": '"$pr_number"',
    "run-id": '"$run_id"',
    "attempt": '"$attempt"',
    "expected-sha": '"$expected_sha"',
    "expected-head": '"$expected_head"',
    "expected-base": '"$expected_base"',
    "bundle-dir": '"$bundle_dir"',
    "state-dir": _STATE_DIR,
    "deadline": '"$deadline_epoch"',
}
_OPTIONAL = {
    "pr": "pr_number",
    "expected-head": "expected_head",
    "expected-base": "expected_base",
    "deadline": "deadline_epoch",
    "allowance": "execution_allowance_seconds",
    "checkpoint": "status_checkpoint_seconds",
    "reconcile-timeout": "reconcile_timeout_seconds",
    "expected-checks": "expected_checks_file",
}
_WAIT_REQUIRED = (
    "repo", "pr", "bundle-dir", "state-dir", "deadline",
    "expected-head", "expected-base",
)
_WAIT_OPTIONAL = ("allowance", "checkpoint", "reconcile-timeout", "expected-checks")
#: Script name to the options the harness passes: (required, optional).
SCRIPT_OPTIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "scrutineer-stream-wait": (_WAIT_REQUIRED, _WAIT_OPTIONAL),
    "scrutineer-status-wait": (_WAIT_REQUIRED, _WAIT_OPTIONAL),
    "scrutineer-resolve-pr-runs": (
        ("repo", "pr", "bundle-dir", "state-dir"), ("reconcile-timeout",),
    ),
    "scrutineer-resolve-commit-runs": (
        ("repo", "expected-sha", "bundle-dir", "state-dir"), ("reconcile-timeout",),
    ),
    "scrutineer-verify-run": (
        ("repo", "run-id", "expected-sha", "bundle-dir", "state-dir"),
        ("pr", "expected-base", "reconcile-timeout"),
    ),
    "scrutineer-watch-run": (
        ("repo", "run-id", "bundle-dir", "state-dir", "deadline"),
        ("pr", "allowance", "checkpoint", "reconcile-timeout"),
    ),
    "scrutineer-snapshot-attempt": (
        ("repo", "run-id", "attempt", "bundle-dir", "state-dir"),
        ("deadline", "reconcile-timeout"),
    ),
    "scrutineer-recheck-attempt": (
        ("repo", "run-id", "attempt", "bundle-dir", "state-dir"),
        ("pr", "expected-head", "expected-base", "deadline", "reconcile-timeout"),
    ),
    "scrutineer-failed-log": (
        ("repo", "run-id", "attempt", "bundle-dir", "state-dir"), (),
    ),
}


def script_step(name: str, *, scripts_dir: Path = SCRIPTS_DIR) -> str:
    """Return the shell line that runs one scrutineer script for the assignment.

    Parameters
    ----------
    name : str
        Script name, a key of ``SCRIPT_OPTIONS``.
    scripts_dir : Path, default ``SCRIPTS_DIR``
        Directory that holds the script.

    Returns
    -------
    str
        One shell line, ending in a newline, that runs the script. Required options
        are bound to the shell variables in ``_REQUIRED``. Optional ones are passed
        only when their variable is set.

    Raises
    ------
    KeyError
        If ``name`` is not a key of ``SCRIPT_OPTIONS``.
    """
    required, optional = SCRIPT_OPTIONS[name]
    words = [shlex.quote(str(scripts_dir / name))]
    words += [f"--{option} {_REQUIRED[option]}" for option in required]
    for option in optional:
        variable = _OPTIONAL[option]
        words.append(f'${{{variable}:+--{option} "${variable}"}}')
    return " ".join(words) + "\n"


def shared_libraries() -> str:
    """Return the lines that load the shared rate-limit and check libraries.

    Returns
    -------
    str
        Shell ``.`` lines that source ``scrutineer-common``, ``scrutineer-rate-limit``
        and ``scrutineer-checks`` from ``SCRIPTS_DIR``, each path shell-quoted.
    """
    return "".join(
        f". {shlex.quote(str(SCRIPTS_DIR / name))}\n"
        for name in (
            "scrutineer-common",
            "scrutineer-rate-limit",
            "scrutineer-checks",
        )
    )
