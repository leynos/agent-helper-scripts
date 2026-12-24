"""Say what a script did, for the message of a failed assertion."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import subprocess
    from pathlib import Path

#: Enough of one file to read a diagnostic without burying the failure.
_SHOWN = 600
_FILES = 40
#: The doubles and the temporary home are not evidence.
_NOT_EVIDENCE = frozenset({"bin", "home"})


def outcome(
    tmp_path: Path,
    completed: subprocess.CompletedProcess[str] | None,
    message: object = "",
) -> str:
    """Format a script's output and the files it left.

    Parameters
    ----------
    tmp_path : Path
        The test's directory, holding the evidence and the call log.
    completed : subprocess.CompletedProcess[str] or None
        The finished run, or ``None`` when the test holds no such result.
    message : object, default ""
        What the assertion says failed.

    Returns
    -------
    str
        The message followed by the exit status, standard output, standard
        error, and each file below ``tmp_path`` with its path, the ``gh`` call log
        among them.
    """
    parts = [str(message)]
    if completed is not None:
        parts += [
            f"exit status: {completed.returncode}",
            f"stdout:\n{completed.stdout}",
            f"stderr:\n{completed.stderr}",
        ]
    # Every file the test or the script left, wherever the evidence went.
    found = [
        path
        for path in sorted(tmp_path.rglob("*"))
        if path.is_file() and path.relative_to(tmp_path).parts[0] not in _NOT_EVIDENCE
    ]
    parts += [
        f"{path}:\n{path.read_text(encoding='utf-8', errors='replace')[:_SHOWN]}"
        for path in found[:_FILES]
    ]
    return "\n".join(parts)
