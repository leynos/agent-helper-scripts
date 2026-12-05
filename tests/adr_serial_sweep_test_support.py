"""Shared fixtures and helpers for ADR serial namespace sweep tests."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
import hashlib
import importlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import typing as typ

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIRECTORY = REPOSITORY_ROOT / "scripts"
CLI_PATH = SCRIPTS_DIRECTORY / "adr_serial_sweep_cli.py"
LAUNCHER_PATH = REPOSITORY_ROOT / "adr-serial-sweep"

if str(SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIRECTORY))

sweep = importlib.import_module("adr_serial_sweep")

GitResult = subprocess.CompletedProcess[str]


def isolated_git_environment() -> dict[str, str]:
    """Return a copy of the environment with ambient Git configuration removed.

    The returned mapping keeps the caller's ``PATH`` so the real ``git`` and
    ``uv`` executables remain available, but removes every ambient ``GIT_*``
    setting and disables system and global configuration. Repository-local
    configuration remains visible.
    """
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_")
    }
    environment.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "ADR sweep test",
            "GIT_AUTHOR_EMAIL": "adr-sweep@example.invalid",
            "GIT_COMMITTER_NAME": "ADR sweep test",
            "GIT_COMMITTER_EMAIL": "adr-sweep@example.invalid",
            "LC_ALL": "C",
        }
    )
    return environment


def git(
    repository: Path,
    *args: str,
    check: bool = True,
    extra_env: Mapping[str, str] | None = None,
) -> GitResult:
    """Run a real Git command in ``repository`` with isolated configuration.

    Parameters
    ----------
    repository
        Working directory for the Git process.
    *args
        Git subcommand and arguments.
    check
        Raise when Git exits non-zero. Tests that assert a status pass ``False``.
    extra_env
        Additional environment entries, usually author or committer dates.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The completed process with captured text output.
    """
    environment = isolated_git_environment()
    if extra_env:
        environment.update(extra_env)
    return subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", *args],
        cwd=repository,
        env=environment,
        capture_output=True,
        text=True,
        check=check,
        timeout=60,
    )


def oid(repository: Path, revision: str = "HEAD") -> str:
    """Return the full object ID of ``revision`` in ``repository``."""
    return git(repository, "rev-parse", revision).stdout.strip()


def init_repository(path: Path, branch: str = "main") -> Path:
    """Create a Git repository with one base commit and return its path."""
    path.mkdir(parents=True, exist_ok=False)
    git(path, "init", "--quiet", "--initial-branch", branch)
    (path / "README.md").write_text("# Example\n")
    git(path, "add", "README.md")
    git(path, "commit", "--quiet", "--no-gpg-sign", "-m", "base")
    return path


def adr_document(path: str, title: str, serial: int | None = None) -> str:
    """Return canonical ADR contents for the serial encoded in ``path``."""
    if serial is None:
        serial = int(Path(path).name.removeprefix("adr-")[:4])
    return (
        f"# Architectural decision record (ADR) {serial:04d}: {title}\n"
        "\n"
        "## Status\n"
        "\n"
        "Proposed.\n"
        "\n"
        "## Date\n"
        "\n"
        "2026-11-20.\n"
        "\n"
        "## Context and problem statement\n"
        "\n"
        "An example decision.\n"
    )


def write_adr(
    repository: Path,
    relative_path: str,
    title: str,
    *,
    serial: int | None = None,
) -> None:
    """Write a canonical ADR file inside ``repository`` without committing it."""
    destination = repository / relative_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(adr_document(relative_path, title, serial))


def commit_all(
    repository: Path,
    message: str,
    *,
    author_date: str | None = None,
    committer_date: str | None = None,
) -> str:
    """Stage every change, commit it, and return the new commit's object ID."""
    git(repository, "add", "--all")
    extra_env: dict[str, str] = {}
    if author_date is not None:
        extra_env["GIT_AUTHOR_DATE"] = author_date
    if committer_date is not None:
        extra_env["GIT_COMMITTER_DATE"] = committer_date
    git(
        repository,
        "commit",
        "--quiet",
        "--no-gpg-sign",
        "-m",
        message,
        extra_env=extra_env or None,
    )
    return oid(repository)


def commit_adr(
    repository: Path,
    relative_path: str,
    title: str,
    *,
    message: str | None = None,
    author_date: str | None = None,
    committer_date: str | None = None,
) -> str:
    """Write and commit one canonical ADR, returning the commit's object ID."""
    write_adr(repository, relative_path, title)
    return commit_all(
        repository,
        message or f"Add {Path(relative_path).name}",
        author_date=author_date,
        committer_date=committer_date,
    )


def switch(repository: Path, branch: str, *, create: bool = False) -> None:
    """Switch to ``branch``, creating it first when ``create`` is true."""
    arguments = ["switch", "--quiet"]
    if create:
        arguments.append("--create")
    git(repository, *arguments, branch)


def detach(repository: Path, revision: str) -> None:
    """Detach HEAD at ``revision`` without changing the working tree."""
    git(repository, "switch", "--quiet", "--detach", revision)


def create_bare_remote(
    repository: Path,
    remote_path: Path,
    remote_name: str,
    *,
    branch: str = "main",
) -> None:
    """Create a local bare remote, add it, push ``branch``, and fetch it."""
    subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "init", "--bare", "--quiet", str(remote_path)],
        env=isolated_git_environment(),
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    git(repository, "remote", "add", remote_name, str(remote_path))
    git(repository, "push", "--quiet", remote_name, f"{branch}:{branch}")
    git(repository, "fetch", "--quiet", remote_name)


def push_branch(
    repository: Path, remote_name: str, branch: str
) -> None:
    """Push ``branch`` to ``remote_name`` without setting an upstream."""
    git(repository, "push", "--quiet", remote_name, f"{branch}:{branch}")


def fetch_all(repository: Path) -> None:
    """Fetch every configured remote and prune deleted branches."""
    git(repository, "fetch", "--all", "--prune", "--quiet")


def snapshot(repository: Path) -> tuple[str, str, str, str]:
    """Return refs, status, diff, and index digest for read-only assertions."""
    refs = git(repository, "for-each-ref").stdout
    status = git(repository, "status", "--porcelain").stdout
    diff = git(repository, "diff", "--binary").stdout
    index_path = Path(
        git(repository, "rev-parse", "--git-path", "index").stdout.strip()
    )
    if not index_path.is_absolute():
        index_path = repository / index_path
    digest = hashlib.sha256(index_path.read_bytes()).hexdigest()
    return refs, status, diff, digest


def run_cli(
    repository: Path,
    *extra_args: str,
    environment: Mapping[str, str] | None = None,
) -> GitResult:
    """Run the published CLI with the current interpreter and captured output."""
    process_env = isolated_git_environment()
    if environment:
        process_env.update(environment)
    return subprocess.run(  # noqa: S603 - fixed interpreter argv, no shell.
        [
            sys.executable,
            str(CLI_PATH),
            "--repository",
            str(repository),
            *extra_args,
        ],
        env=process_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def install_launcher(destination: Path) -> Path:
    """Copy the published launcher into ``destination`` and make it executable."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(LAUNCHER_PATH, destination)
    destination.chmod(0o755)
    return destination


def run_launcher(
    launcher: Path,
    consumer: Path,
    *,
    helper_repository: Path,
    environment: Mapping[str, str] | None = None,
) -> GitResult:
    """Run an installed launcher from an unrelated consumer checkout."""
    process_env = isolated_git_environment()
    process_env["HELPER_TOOLS_REPO_DIR"] = str(helper_repository)
    if environment:
        process_env.update(environment)
    return subprocess.run(  # noqa: S603 - fixed launcher path, no shell.
        [str(launcher), "--repository", "."],
        cwd=consumer,
        env=process_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )


class FakeReader:
    """An in-memory `sweep.GitReader` implementation for ordering tests."""

    def __init__(
        self,
        root: Path,
        *,
        tips: Iterable[tuple[str, str]] = (),
        trees: Mapping[str, Iterable[str]] | None = None,
        introductions: Mapping[
            tuple[str, str], Iterable[sweep.CommitInfo]
        ]
        | None = None,
        ancestry: Iterable[tuple[str, str]] = (),
        shallow: bool = False,
        files: Mapping[tuple[str, str], str] | None = None,
        detached_head: str | None = None,
    ) -> None:
        """Store the fake repository's refs, trees, and evidence."""
        self._root = root
        self._tips = tuple(
            sweep.RefTip(ref=ref, commit=commit) for ref, commit in tips
        )
        self._trees = {
            commit: tuple(paths) for commit, paths in (trees or {}).items()
        }
        self._introductions = {
            key: tuple(value)
            for key, value in (introductions or {}).items()
        }
        self._ancestry = set(ancestry)
        self._shallow = shallow
        self._files = dict(files or {})
        self._detached_head = detached_head

    @property
    def root(self) -> Path:
        """Return the fake repository's root path."""
        return self._root

    def inventory(self) -> sweep.RefInventory:
        """Return the configured refs and counts."""
        local_count = sum(
            1 for tip in self._tips if tip.ref.startswith("refs/heads/")
        )
        remote_count = len(self._tips) - local_count
        remote_names = tuple(
            sorted(
                {
                    tip.ref[len("refs/remotes/") :].split("/", 1)[0]
                    for tip in self._tips
                    if tip.ref.startswith("refs/remotes/")
                    and "/" in tip.ref[len("refs/remotes/") :]
                }
            )
        )
        return sweep.RefInventory(
            tips=self._tips,
            detached_head=self._detached_head,
            local_count=local_count,
            remote_count=remote_count,
            remote_names=remote_names,
        )

    def adr_paths_at(self, commit: str) -> tuple[str, ...]:
        """Return the configured tree for ``commit``."""
        return self._trees.get(commit, ())

    def introductions(
        self, revision: str, path: str
    ) -> tuple[sweep.CommitInfo, ...]:
        """Return the configured introduction commits for a revision and path."""
        return self._introductions.get((revision, path), ())

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        """Return whether the configured ancestry contains this pair."""
        return (ancestor, descendant) in self._ancestry

    def is_shallow(self) -> bool:
        """Return the configured shallow flag."""
        return self._shallow

    def file_text(self, revision: str, path: str) -> str:
        """Return the configured file contents for a revision and path."""
        key = (revision, path)
        if key not in self._files:
            raise sweep.SweepError(
                f"git show {revision}:{path} failed with status 128"
            )
        return self._files[key]


def commit_info(
    commit: str,
    author_date: str,
    committer_date: str | None = None,
) -> sweep.CommitInfo:
    """Build a `CommitInfo` from ISO-8601 date strings."""
    return sweep.CommitInfo(
        commit=commit,
        author_datetime=datetime.fromisoformat(author_date),
        committer_datetime=datetime.fromisoformat(
            committer_date or author_date
        ),
    )


def make_fake_reader(
    root: Path,
    *,
    refs: Mapping[str, str],
    trees: Mapping[str, Iterable[str]],
    introductions: Mapping[tuple[str, str], Iterable[sweep.CommitInfo]]
    | None = None,
    ancestry: Iterable[tuple[str, str]] = (),
    shallow: bool = False,
    files: Mapping[tuple[str, str], str] | None = None,
    detached_head: str | None = None,
) -> FakeReader:
    """Build a `FakeReader` from simple mappings."""
    return FakeReader(
        root,
        tips=tuple(refs.items()),
        trees=trees,
        introductions=introductions,
        ancestry=ancestry,
        shallow=shallow,
        files=files,
        detached_head=detached_head,
    )


def find_adr_example_body(identifier: str) -> str:
    """Return one marked, executable example body from the style guide."""
    from tested_example_test_support import load_tested_examples

    path = (
        REPOSITORY_ROOT
        / "documentation-library"
        / "documentation-style-guide.md"
    )
    for example in load_tested_examples(path):
        if example.identifier == identifier:
            return example.body
    raise AssertionError(
        f"the style guide has no tested example {identifier!r}"
    )


def python_environment_with_uv() -> dict[str, str]:
    """Return an isolated environment whose PATH can find the test interpreter tools."""
    environment = isolated_git_environment()
    environment["PATH"] = os.environ.get("PATH", os.defpath)
    return environment


if typ.TYPE_CHECKING:
    import pytest


def pytest_git_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Apply isolated Git configuration to the current test process."""
    for name in tuple(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name, raising=False)
    for name, value in isolated_git_environment().items():
        if name.startswith("GIT_") or name == "LC_ALL":
            monkeypatch.setenv(name, value)