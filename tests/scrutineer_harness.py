"""Run a composed Scrutineer procedure in an isolated shell.

Three details of this boundary are easy to get wrong:

- A cmd-mox shim reads its standard input, so the shell runs with
  `stdin=DEVNULL`. Inheriting pytest's stdin wedges the shim and the shell
  waiting on it.
- cmd-mox rewrites `PATH` and `CMOX_IPC_SOCKET` in `os.environ` when replay
  starts, so the child environment must be built *after* `mox.replay()`.
- `BASH_ENV` makes a non-interactive `bash -c` source a startup file, and such a
  file commonly prepends a directory to `PATH`. That silently shadows the shim
  with the operator's real `gh`, which would turn these tests into live GitHub
  calls. It is cleared, and `assert_gh_is_doubled` then refuses to run anything
  unless `gh` still resolves inside the shim directory.

Only `gh` is doubled. `bash`, `jq`, `date`, and `timeout` are the real programs,
because the procedures' behaviour under them is part of what is being tested.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import textwrap
from pathlib import Path

from scrutineer_gh_double import (
    GhContractViolation,
)
from scrutineer_gh_fixtures import (
    Assignment,
)

BASH = shutil.which("bash")
TIMEOUT = shutil.which("timeout")
JQ = shutil.which("jq")
TEE = shutil.which("tee")
MKFIFO = shutil.which("mkfifo")

MISSING_PREREQUISITES = [
    name
    for name, path in (
        ("bash", BASH),
        ("timeout", TIMEOUT),
        ("jq", JQ),
        ("tee", TEE),
        ("mkfifo", MKFIFO),
    )
    if path is None
]


def child_environment(bundle_dir: Path, **extra: str) -> dict[str, str]:
    """Build the child environment cmd-mox's shim needs, and nothing else.

    `BASH_ENV` is dropped deliberately: a startup file that edits `PATH` would
    shadow the shim with a real `gh`.

    Parameters
    ----------
    bundle_dir : Path
        Directory exported to the child as ``BUNDLE_DIR``.
    **extra : str
        Further environment variables. They are merged last, so they override the
        copied ones.

    Returns
    -------
    dict[str, str]
        A copy of ``os.environ`` without ``BASH_FUNC_*`` variables, with
        ``BUNDLE_DIR`` set and ``BASH_ENV`` removed, even when it was given in
        ``extra``.
    """
    base = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("BASH_FUNC_")
    }
    environment = base | {"BUNDLE_DIR": str(bundle_dir)} | extra
    environment.pop("BASH_ENV", None)
    return environment


def assert_gh_is_doubled(environment: dict[str, str], shim_dir: Path) -> None:
    """Fail loudly rather than let a procedure reach the real `gh`.

    Parameters
    ----------
    environment : dict[str, str]
        Environment the procedure will run with.
    shim_dir : Path
        Directory that holds the cmd-mox shim for ``gh``.

    Raises
    ------
    GhContractViolation
        If ``command -v gh`` under ``environment`` does not resolve to a path whose
        parent is ``shim_dir``.
    subprocess.TimeoutExpired
        If the resolution probe runs for longer than 30 seconds.
    """
    resolved = subprocess.run(  # noqa: S603 - absolute path, fixed arguments.
        [BASH, "-c", "command -v gh"],
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
        stdin=subprocess.DEVNULL,
        env=environment,
    ).stdout.strip()

    if Path(resolved).parent != shim_dir:
        message = (
            f"`gh` must resolve to the cmd-mox shim in {shim_dir}, but the shell "
            f"resolved it to {resolved!r}; refusing to run against a real `gh`"
        )
        raise GhContractViolation(message)


def preamble(assignment: Assignment, *, deadline_offset: int = 300) -> str:
    """Bind the assignment's variables that the script steps are given.

    ``set -eu`` is deliberate: an unbound variable or a script that fails is a
    defect, not something the harness should paper over.

    Parameters
    ----------
    assignment : Assignment
        Assignment whose identifiers are bound.
    deadline_offset : int, default 300
        Seconds after the current time at which ``deadline_epoch`` falls.

    Returns
    -------
    str
        Shell text that starts with ``set -eu`` and binds ``repo``, ``pr_number``,
        ``run_id``, ``attempt``, ``expected_sha``, ``expected_head``,
        ``expected_base``, ``bundle_dir`` (from ``$BUNDLE_DIR``) and
        ``deadline_epoch``.
    """
    return textwrap.dedent(
        f"""\
        set -eu
        repo="{assignment.repo}"
        pr_number="{assignment.pr_number}"
        run_id="{assignment.run_id}"
        attempt="{assignment.attempt}"
        expected_sha="{assignment.expected_sha}"
        expected_head="{assignment.expected_sha}"
        expected_base="{assignment.base_oid}"
        bundle_dir="$BUNDLE_DIR"
        deadline_epoch=$(( $(date +%s) + ({deadline_offset}) ))
        """
    )


def run_script(
    script: str, *, bundle_dir: Path, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Execute a composed procedure under Bash with output captured.

    Parameters
    ----------
    script : str
        Shell text passed to ``bash -c``.
    bundle_dir : Path
        Working directory of the child process.
    environment : dict[str, str]
        Environment of the child process.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The finished process, with stdout and stderr captured as text. ``check`` is
        off, so a non-zero exit is returned rather than raised.

    Raises
    ------
    subprocess.TimeoutExpired
        If the script runs for longer than 120 seconds.
    """
    return subprocess.run(  # noqa: S603 - absolute path, fixed arguments.
        [BASH, "-c", script],
        cwd=bundle_dir,
        text=True,
        capture_output=True,
        check=False,
        timeout=120,
        stdin=subprocess.DEVNULL,
        env=environment,
    )
