"""Pure parsers and policy decisions for the ADR serial namespace sweep.

The functions here turn fixed Git command output into model values and decide
whether a partial clone may be scanned safely. They perform no I/O, so the
Git adapter in `adr_serial_sweep_git` can compose them with a command runner
and the parser tests can exercise them without a repository.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re

from adr_serial_sweep_model import (
    CommitInfo,
    RefTip,
    SweepError,
)

#: First Git release that honours ``GIT_NO_LAZY_FETCH``. Earlier releases
#: ignore the variable and may start a promisor fetch for a missing object.
LAZY_FETCH_GUARD_VERSION = (2, 45, 0)

#: Matches the version line printed by ``git version``.
_GIT_VERSION_PATTERN = re.compile(
    r"^git version (?P<major>[0-9]+)\.(?P<minor>[0-9]+)"
    r"(?:\.(?P<patch>[0-9]+))?"
)


@dataclass(frozen=True, slots=True)
class RefListing:
    """The parsed result of one ``for-each-ref`` invocation."""

    tips: tuple[RefTip, ...]
    local_count: int
    remote_count: int
    remote_names: tuple[str, ...]


def strip_record_terminator(output: str) -> str:
    """Remove exactly one trailing record terminator from Git output.

    ``rev-parse`` paths are printed verbatim followed by one newline, so the
    final newline is the terminator. A path that itself ends in a newline
    prints two, and only the last one is removed.
    """
    return output[:-1] if output.endswith("\n") else output


def parse_git_version(output: str) -> tuple[int, int, int] | None:
    """Parse the version tuple from a ``git version`` line."""
    match = _GIT_VERSION_PATTERN.match(output.strip())
    if match is None:
        return None
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch") or "0"),
    )


def lazy_fetch_guard_error(version_output: str) -> str | None:
    """Return why a partial clone cannot be scanned safely, if it cannot.

    A partial clone may be missing the ADR blobs the report reads for title
    evidence. Git releases before 2.45 ignore ``GIT_NO_LAZY_FETCH`` and would
    fetch such a blob from the promisor remote, writing objects into the
    checkout.
    """
    version = parse_git_version(version_output)
    if version is None:
        return f"unexpected git version output: {version_output.strip()!r}"
    if version < LAZY_FETCH_GUARD_VERSION:
        return (
            "this is a partial clone, and the installed Git "
            f"({version_output.strip()}) does not support GIT_NO_LAZY_FETCH; "
            "upgrade to Git 2.45 or newer, or scan a full clone, so the "
            "sweep cannot fetch missing objects"
        )
    return None


def parse_git_date(value: str, path: str) -> datetime:
    """Parse one ISO 8601 date emitted by ``git log``.

    Raises
    ------
    SweepError
        If the value is outside Python's supported date range or otherwise
        unparsable, so the scan reports an incomplete status instead of
        surfacing a traceback.
    """
    try:
        return datetime.fromisoformat(value)
    except ValueError as error:
        raise SweepError(
            f"unsupported git date for {path!r}: {value!r}"
        ) from error


def parse_for_each_ref(output: str) -> RefListing:
    """Parse ``for-each-ref`` records delimited by LF and tabs.

    Symbolic refs are skipped, so a remote's ``HEAD`` does not count as a
    second holder of the same commit.
    """
    tips: list[RefTip] = []
    local_count = 0
    remote_count = 0
    remote_names: set[str] = set()
    for line in output.split("\n"):
        if not line:
            continue
        fields = line.split("\t")
        if len(fields) != 3:
            raise SweepError(f"unexpected git for-each-ref output: {line!r}")
        ref, commit, symref = fields
        if symref:
            continue
        tips.append(RefTip(ref=ref, commit=commit))
        if ref.startswith("refs/heads/"):
            local_count += 1
        elif ref.startswith("refs/remotes/"):
            remote_count += 1
            remainder = ref[len("refs/remotes/") :]
            if "/" in remainder:
                remote_names.add(remainder.split("/", 1)[0])
    tips.sort(key=lambda tip: tip.ref)
    return RefListing(
        tips=tuple(tips),
        local_count=local_count,
        remote_count=remote_count,
        remote_names=tuple(sorted(remote_names)),
    )


def parse_ls_tree_paths(output: str) -> tuple[str, ...]:
    """Parse NUL-delimited ``ls-tree -z --name-only`` output."""
    return tuple(path for path in output.split("\0") if path)


def parse_log_records(output: str, path: str) -> tuple[CommitInfo, ...]:
    """Parse ``git log`` format output into commit records."""
    introductions: list[CommitInfo] = []
    for line in output.split("\n"):
        if not line:
            continue
        fields = line.split("\t")
        if len(fields) != 3:
            raise SweepError(
                f"unexpected git log output for {path!r}: {line!r}"
            )
        commit, author_date, committer_date = fields
        introductions.append(
            CommitInfo(
                commit=commit,
                author_datetime=parse_git_date(author_date, path),
                committer_datetime=parse_git_date(committer_date, path),
            )
        )
    return tuple(introductions)


def parse_promisor_config(output: str) -> bool:
    """Return whether ``config --bool --get-regexp`` found a true promisor."""
    for line in output.split("\n"):
        _name, separator, value = line.partition(" ")
        if separator and value.strip() == "true":
            return True
    return False