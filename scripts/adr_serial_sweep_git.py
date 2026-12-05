"""Cuprum-backed, read-only Git adapter for the ADR serial namespace sweep."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
import os
from pathlib import Path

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
        if key not in _REPOSITORY_SELECTORS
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

    @property
    def root(self) -> Path:
        """Return the resolved repository root or bare Git directory."""
        return self._root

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
        top_level_path = top_level.stdout.rstrip("\n")
        if top_level.ok and top_level_path:
            return self._resolved_path(top_level_path)
        git_directory = self._run_command(
            self._requested,
            "rev-parse",
            "--absolute-git-dir",
            allow_failure=True,
        )
        git_directory_path = git_directory.stdout.rstrip("\n")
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
        result = self._run(
            "for-each-ref",
            "--format=%(refname)%09%(objectname)%09%(symref)",
            "refs/heads",
            "refs/remotes",
        )
        tips: list[RefTip] = []
        local_count = 0
        remote_count = 0
        remote_names: set[str] = set()
        for line in result.stdout.splitlines():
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
            detached_head=self._detached_head(),
            local_count=local_count,
            remote_count=remote_count,
            remote_names=tuple(sorted(remote_names)),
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
        if head.ok and head.stdout.strip():
            return head.stdout.strip()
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
            "--name-only",
            "--full-tree",
            commit,
            "--",
            ADR_DIRECTORY,
        )
        return tuple(line for line in result.stdout.splitlines() if line)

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
        for line in output.splitlines():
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