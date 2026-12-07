"""Cuprum-backed, read-only Git adapter for the ADR serial namespace sweep.

`CuprumGitReader` implements the `GitReader` port defined in
`adr_serial_sweep_model`, which the orchestrator in `adr_serial_sweep`
consumes. It runs fixed Git plumbing commands through cuprum, each in a
replacement environment that blocks inherited repository selectors, pathspec
modes, and lazy fetching. Git failures, timeouts, and partial clones whose Git
cannot disable lazy fetching raise `SweepError`, so the caller reports an
incomplete scan instead of a clean one.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
import os
from pathlib import Path
import re

from cuprum import (
    GIT,
    CommandResult,
    ExecutionContext,
    ProgramCatalogue,
    RunOutputOptions,
    scoped,
    sh,
)
from cuprum.context import EnvMode

from adr_serial_sweep_model import (
    ADR_DIRECTORY,
    CommitInfo,
    RefInventory,
    RefTip,
    SweepError,
)

#: Wall-clock limit for one Git command, in seconds.
COMMAND_TIMEOUT_SECONDS = 120.0

#: First Git release that honours ``GIT_NO_LAZY_FETCH``. Earlier releases
#: ignore the variable and may start a promisor fetch for a missing object.
LAZY_FETCH_GUARD_VERSION = (2, 45, 0)

#: Matches the version line printed by ``git version``.
_GIT_VERSION_PATTERN = re.compile(
    r"^git version (?P<major>[0-9]+)\.(?P<minor>[0-9]+)"
    r"(?:\.(?P<patch>[0-9]+))?"
)

#: ``for-each-ref`` reports a ref it skipped with this warning prefix while
#: still exiting zero, so the warning must be treated as an incomplete scan.
_SKIPPED_REF_WARNING = "warning: ignoring broken ref"

#: Local-config key pattern for a remote that promises missing objects.
_PROMISOR_REMOTE_PATTERN = r"^remote\..*\.promisor$"

#: Environment variables that select a different repository, index, object
#: store, or Git command set. They must not leak from a hook that invokes the
#: sweep against another checkout, because they would redirect every read back
#: to the caller's tree or substitute a wrapped Git subcommand.
_REPOSITORY_SELECTORS = frozenset(
    {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_NAMESPACE",
        "GIT_CEILING_DIRECTORIES",
        "GIT_DISCOVERY_ACROSS_FILESYSTEM",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
        "GIT_EXEC_PATH",
        "GIT_SHALLOW_FILE",
        "GIT_GRAFT_FILE",
    }
)

#: Prefixes for Git's ambient `-c` injection mechanism.
_REPOSITORY_SELECTOR_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")

#: Environment variables that change how Git interprets a pathspec. The
#: adapter passes fixed repository paths, so an inherited mode would make Git
#: reject or misread them.
_PATHSPEC_MODE_VARIABLES = frozenset(
    {"GIT_GLOB_PATHSPECS", "GIT_ICASE_PATHSPECS"}
)

#: Every inherited variable the adapter removes before invoking Git.
_DISCARDED_VARIABLES = _REPOSITORY_SELECTORS | _PATHSPEC_MODE_VARIABLES


def _strip_record_terminator(output: str) -> str:
    """Remove exactly one trailing record terminator from Git output.

    ``rev-parse`` paths are printed verbatim followed by one newline, so the
    final newline is the terminator. A path that itself ends in a newline
    prints two, and only the last one is removed.
    """
    return output[:-1] if output.endswith("\n") else output


def _parse_git_version(output: str) -> tuple[int, int, int] | None:
    """Parse the version tuple from a ``git version`` line."""
    match = _GIT_VERSION_PATTERN.match(output.strip())
    if match is None:
        return None
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch") or "0"),
    )


def _lazy_fetch_guard_error(version_output: str) -> str | None:
    """Return why a partial clone cannot be scanned safely, if it cannot.

    A partial clone may be missing the ADR blobs the report reads for title
    evidence. Git releases before 2.45 ignore ``GIT_NO_LAZY_FETCH`` and would
    fetch such a blob from the promisor remote, writing objects into the
    checkout.
    """
    version = _parse_git_version(version_output)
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


def _parse_git_date(value: str, path: str) -> datetime:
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


def git_environment() -> dict[str, str]:
    """Return a complete, non-inheriting environment for one Git command."""
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in _DISCARDED_VARIABLES
        and not key.startswith(_REPOSITORY_SELECTOR_PREFIXES)
    }
    environment.update(
        {
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_PAGER": "cat",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "LC_ALL": "C",
        }
    )
    return environment


class CuprumGitReader:
    """Read Git objects through cuprum without checking out a branch."""

    def __init__(self, repository: Path) -> None:
        """Resolve ``repository`` to a Git root and build the Git catalogue."""
        try:
            expanded = repository.expanduser()
        except RuntimeError as error:
            raise SweepError(
                f"cannot expand repository path {repository}: {error}"
            ) from error
        try:
            requested = expanded.resolve()
        except (OSError, RuntimeError) as error:
            raise SweepError(
                f"cannot resolve repository path {repository}: {error}"
            ) from error
        self._requested = requested
        self._catalogue = ProgramCatalogue.from_programs(
            GIT, name="adr-serial-sweep"
        )
        self._make = sh.make(GIT, catalogue=self._catalogue)
        self._root = self._resolve_root()
        self._ensure_partial_clone_is_read_only()

    @property
    def root(self) -> Path:
        """Return the resolved repository root or bare Git directory."""
        return self._root

    def _ensure_partial_clone_is_read_only(self) -> None:
        """Refuse a partial clone whose Git cannot disable lazy fetching.

        Full clones are unaffected by the guard, so an ordinary scan keeps
        working on an older Git.
        """
        if not self._is_partial_clone():
            return
        version_result = self._run("version")
        message = _lazy_fetch_guard_error(version_result.stdout)
        if message is not None:
            raise SweepError(message)

    def _is_partial_clone(self) -> bool:
        """Return whether the repository has a promisor remote.

        A clone made with ``--filter`` records ``remote.<name>.promisor``.
        ``extensions.partialClone`` covers repositories configured through
        the older extension spelling.
        """
        extension = self._run(
            "config",
            "--local",
            "--get",
            "extensions.partialClone",
            allow_failure=True,
        )
        if extension.exit_code not in (0, 1):
            raise SweepError(
                self._failure(
                    ("config", "--local", "--get", "extensions.partialClone"),
                    extension,
                )
            )
        if extension.exit_code == 0 and extension.stdout.strip():
            return True

        promisor = self._run(
            "config",
            "--local",
            "--bool",
            "--get-regexp",
            _PROMISOR_REMOTE_PATTERN,
            allow_failure=True,
        )
        if promisor.exit_code not in (0, 1):
            raise SweepError(
                self._failure(
                    (
                        "config",
                        "--local",
                        "--bool",
                        "--get-regexp",
                        _PROMISOR_REMOTE_PATTERN,
                    ),
                    promisor,
                )
            )
        if promisor.exit_code == 1:
            return False
        for line in promisor.stdout.split("\n"):
            _name, separator, value = line.partition(" ")
            if separator and value.strip() == "true":
                return True
        return False

    def _resolve_root(self) -> Path:
        """Return the work-tree root, falling back to a bare repository path."""
        try:
            exists = self._requested.exists()
        except OSError as error:
            raise SweepError(
                f"cannot inspect repository path {self._requested}: {error}"
            ) from error
        if not exists:
            raise SweepError(
                f"repository path does not exist: {self._requested}"
            )
        top_level = self._run_command(
            self._requested,
            "rev-parse",
            "--show-toplevel",
            allow_failure=True,
        )
        top_level_path = _strip_record_terminator(top_level.stdout)
        if top_level.ok and top_level_path:
            return self._resolved_path(top_level_path)
        git_directory = self._run_command(
            self._requested,
            "rev-parse",
            "--absolute-git-dir",
            allow_failure=True,
        )
        git_directory_path = _strip_record_terminator(git_directory.stdout)
        if git_directory.ok and git_directory_path:
            return self._resolved_path(git_directory_path)
        detail = (top_level.stderr or git_directory.stderr or "").strip()
        suffix = f" ({detail})" if detail else ""
        raise SweepError(f"not a Git repository: {self._requested}{suffix}")

    @staticmethod
    def _resolved_path(value: str) -> Path:
        """Resolve a Git-reported path, translating filesystem failures."""
        try:
            return Path(value).resolve()
        except (OSError, RuntimeError) as error:
            raise SweepError(
                f"cannot resolve repository path {value}: {error}"
            ) from error

    def _run_command(
        self,
        cwd: Path,
        *args: str,
        allow_failure: bool = False,
    ) -> CommandResult:
        """Run one read-only Git command and capture its output.

        Parameters
        ----------
        cwd
            Directory in which Git runs.
        *args
            Git subcommand and arguments.
        allow_failure
            Return a non-zero result instead of raising. Callers that inspect a
            documented non-zero status, such as ``merge-base --is-ancestor``,
            set this.

        Returns
        -------
        CommandResult
            The captured process result.

        Raises
        ------
        SweepError
            If Git cannot be started, times out, or exits non-zero while
            ``allow_failure`` is false.
        """
        command = self._make(*args)
        try:
            with scoped(catalogue=self._catalogue):
                result = command.run_sync(
                    context=ExecutionContext(
                        cwd=cwd,
                        env=git_environment(),
                        env_mode=EnvMode.REPLACE,
                        timeout=COMMAND_TIMEOUT_SECONDS,
                    ),
                    output=RunOutputOptions(capture=True),
                )
        except FileNotFoundError as error:
            raise SweepError(
                "git is required, but was not found on PATH"
            ) from error
        except OSError as error:
            raise SweepError(f"cannot run git: {error}") from error

        if getattr(result, "timed_out", False):
            raise SweepError(
                f"git {' '.join(args)} timed out after "
                f"{COMMAND_TIMEOUT_SECONDS:g}s"
            )
        if not allow_failure and not result.ok:
            raise SweepError(self._failure(args, result))
        return result

    def _run(
        self, *args: str, allow_failure: bool = False
    ) -> CommandResult:
        """Run a read-only Git command in the resolved repository root."""
        return self._run_command(self._root, *args, allow_failure=allow_failure)

    @staticmethod
    def _failure(args: Iterable[str], result: CommandResult) -> str:
        """Return one deterministic diagnostic for a failed Git command."""
        detail = (result.stderr or "").strip()
        command = " ".join(args)
        if detail:
            return (
                f"git {command} failed with status {result.exit_code}: {detail}"
            )
        return f"git {command} failed with status {result.exit_code}"

    def inventory(self) -> RefInventory:
        """Return every non-symbolic branch and remote-tracking ref."""
        # Read HEAD before listing refs. A branch created from a detached HEAD
        # between the two reads is then still visible in the ref listing.
        detached_head = self._detached_head()
        result = self._run(
            "for-each-ref",
            "--format=%(refname)%09%(objectname)%09%(symref)",
            "refs/heads",
            "refs/remotes",
        )
        self._reject_skipped_refs(result)
        tips: list[RefTip] = []
        local_count = 0
        remote_count = 0
        remote_names: set[str] = set()
        for line in result.stdout.split("\n"):
            if not line:
                continue
            fields = line.split("\t")
            if len(fields) != 3:
                raise SweepError(
                    f"unexpected git for-each-ref output: {line!r}"
                )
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
        return RefInventory(
            tips=tuple(tips),
            detached_head=detached_head,
            local_count=local_count,
            remote_count=remote_count,
            remote_names=tuple(sorted(remote_names)),
        )

    @staticmethod
    def _reject_skipped_refs(result: CommandResult) -> None:
        """Raise when ``for-each-ref`` reported a ref it skipped.

        Git warns about an unreadable ref on standard error and still exits
        zero, so a clean result from the remaining refs must not be reported
        as a clean scan of the whole namespace.
        """
        for line in result.stderr.split("\n"):
            if _SKIPPED_REF_WARNING in line:
                raise SweepError(
                    "git for-each-ref did not inventory every ref: "
                    f"{line.strip()}"
                )

    def _detached_head(self) -> str | None:
        """Return the detached ``HEAD`` commit, or ``None`` when attached."""
        symbolic = self._run(
            "symbolic-ref", "--quiet", "HEAD", allow_failure=True
        )
        if symbolic.ok:
            return None
        if symbolic.exit_code != 1:
            raise SweepError(
                self._failure(("symbolic-ref", "--quiet", "HEAD"), symbolic)
            )
        head = self._run(
            "rev-parse",
            "--verify",
            "--quiet",
            "HEAD",
            allow_failure=True,
        )
        head_commit = _strip_record_terminator(head.stdout)
        if head.ok and head_commit:
            return head_commit
        if head.exit_code == 1:
            return None
        raise SweepError(
            self._failure(("rev-parse", "--verify", "--quiet", "HEAD"), head)
        )

    def adr_paths_at(self, commit: str) -> tuple[str, ...]:
        """Return every tree path under :data:`ADR_DIRECTORY` at ``commit``."""
        result = self._run(
            "ls-tree",
            "-r",
            "-z",
            "--name-only",
            "--full-tree",
            commit,
            "--",
            ADR_DIRECTORY,
        )
        return tuple(path for path in result.stdout.split("\0") if path)

    def introductions(self, revision: str, path: str) -> tuple[CommitInfo, ...]:
        """Return every addition of ``path`` reachable from ``revision``.

        Ordinary additions come from a path-limited, full-history log. A merge
        resolution can add a path that is absent from every parent; that merge
        is not shown by the default path-limited log, so the ``-m`` pass
        supplies candidates and a parent check keeps only genuine additions.
        """
        found = self._parse_introductions(
            self._run(
                "log",
                "--no-follow",
                "--diff-filter=A",
                "--no-renames",
                "--full-history",
                "--root",
                "--no-show-signature",
                "--format=%H%x09%aI%x09%cI",
                revision,
                "--",
                path,
            ).stdout,
            path,
        )
        merge_candidates = self._parse_introductions(
            self._run(
                "log",
                "--no-follow",
                "-m",
                "--diff-filter=A",
                "--no-renames",
                "--full-history",
                "--root",
                "--no-show-signature",
                "--format=%H%x09%aI%x09%cI",
                revision,
                "--",
                path,
            ).stdout,
            path,
        )
        by_commit = {introduction.commit: introduction for introduction in found}
        for candidate in merge_candidates:
            if candidate.commit in by_commit:
                continue
            if self._merge_adds_path(candidate.commit, path):
                by_commit[candidate.commit] = candidate
        return tuple(by_commit.values())

    @staticmethod
    def _parse_introductions(
        output: str, path: str
    ) -> tuple[CommitInfo, ...]:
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
                    author_datetime=_parse_git_date(author_date, path),
                    committer_datetime=_parse_git_date(committer_date, path),
                )
            )
        return tuple(introductions)

    def _merge_adds_path(self, commit: str, path: str) -> bool:
        """Return whether a merge commit adds ``path`` relative to every parent."""
        parents = self._run(
            "rev-list", "--parents", "-n", "1", commit
        ).stdout.split()
        if len(parents) < 3:
            return False
        for parent in parents[1:]:
            exists = self._run(
                "cat-file",
                "-e",
                f"{parent}:{path}",
                allow_failure=True,
            )
            if exists.exit_code == 0:
                return False
            if exists.exit_code != 128:
                raise SweepError(
                    self._failure(
                        ("cat-file", "-e", f"{parent}:{path}"), exists
                    )
                )
        return True

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        """Return whether ``ancestor`` is an ancestor of ``descendant``."""
        result = self._run(
            "merge-base",
            "--is-ancestor",
            ancestor,
            descendant,
            allow_failure=True,
        )
        if result.exit_code == 0:
            return True
        if result.exit_code == 1:
            return False
        raise SweepError(
            self._failure(
                ("merge-base", "--is-ancestor", ancestor, descendant), result
            )
        )

    def is_shallow(self) -> bool:
        """Return whether the repository has a shallow history."""
        result = self._run("rev-parse", "--is-shallow-repository")
        value = result.stdout.strip()
        if value == "true":
            return True
        if value == "false":
            return False
        raise SweepError(
            f"unexpected git rev-parse --is-shallow-repository output: "
            f"{value!r}"
        )

    def file_text(self, revision: str, path: str) -> str:
        """Return the committed contents of ``path`` at ``revision``."""
        result = self._run("show", f"{revision}:{path}")
        return result.stdout