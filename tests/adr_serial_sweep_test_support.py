"""Shared fixtures and helpers for ADR serial namespace sweep tests.

The module builds isolated repositories and bare remotes, writes and commits
canonical ADRs, runs the real CLI and launcher, and snapshots a repository's
refs, status, diff, and index digest. `adr_serial_sweep_git_support`,
`tests/test_adr_serial_sweep_git.py`, `tests/test_adr_serial_sweep_delivery.py`,
and `tests/test_adr_serial_sweep_example.py` consume these helpers.
"""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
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

GitResult = subprocess.CompletedProcess[str]


def isolated_git_environment() -> dict[str, str]:
    """Return a copy of the environment with ambient Git configuration removed.

    The returned mapping keeps the caller's ``PATH`` so the real ``git`` and
    ``uv`` executables remain available, but removes every ambient ``GIT_*``
    setting and disables system and global configuration. Repository-local
    configuration remains visible.

    Returns
    -------
    dict of str to str
        A fresh environment mapping for child Git processes.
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
    """Return the full object ID of ``revision`` in ``repository``.

    Parameters
    ----------
    repository
        Git repository to query.
    revision
        Revision to resolve. Defaults to ``HEAD``.

    Returns
    -------
    str
        The full object ID.
    """
    return git(repository, "rev-parse", revision).stdout.strip()


def init_repository(path: Path, branch: str = "main") -> Path:
    """Create a Git repository with one base commit.

    Parameters
    ----------
    path
        Directory to create. It must not already exist.
    branch
        Initial branch name. Defaults to ``main``.

    Returns
    -------
    pathlib.Path
        The repository path.
    """
    path.mkdir(parents=True, exist_ok=False)
    git(path, "init", "--quiet", "--initial-branch", branch)
    (path / "README.md").write_text("# Example\n")
    git(path, "add", "README.md")
    git(path, "commit", "--quiet", "--no-gpg-sign", "-m", "base")
    return path


def adr_document(path: str, title: str, serial: int | None = None) -> str:
    """Return canonical ADR contents for the serial encoded in ``path``.

    Parameters
    ----------
    path
        Canonical ADR path whose leading serial is used when ``serial`` is
        omitted.
    title
        Heading title.
    serial
        Four-digit serial. When omitted, it is read from ``path``.

    Returns
    -------
    str
        A complete ADR document.
    """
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
    """Write a canonical ADR file inside ``repository`` without committing it.

    Parameters
    ----------
    repository
        Repository to mutate.
    relative_path
        Canonical ADR path relative to ``repository``.
    title
        Heading title.
    serial
        Four-digit serial. When omitted, it is read from ``relative_path``.
    """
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
    """Stage every change and create one commit.

    Parameters
    ----------
    repository
        Repository to mutate.
    message
        Commit message.
    author_date
        Optional ISO-8601 author date.
    committer_date
        Optional ISO-8601 committer date.

    Returns
    -------
    str
        The new commit's object ID.
    """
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
    """Write and commit one canonical ADR.

    Parameters
    ----------
    repository
        Repository to mutate.
    relative_path
        Canonical ADR path relative to ``repository``.
    title
        Heading title.
    message
        Optional commit message.
    author_date
        Optional ISO-8601 author date.
    committer_date
        Optional ISO-8601 committer date.

    Returns
    -------
    str
        The new commit's object ID.
    """
    write_adr(repository, relative_path, title)
    return commit_all(
        repository,
        message or f"Add {Path(relative_path).name}",
        author_date=author_date,
        committer_date=committer_date,
    )


def switch(repository: Path, branch: str, *, create: bool = False) -> None:
    """Switch to ``branch``.

    Parameters
    ----------
    repository
        Repository to mutate.
    branch
        Branch to check out.
    create
        Create the branch first when true.
    """
    arguments = ["switch", "--quiet"]
    if create:
        arguments.append("--create")
    git(repository, *arguments, branch)


def detach(repository: Path, revision: str) -> None:
    """Detach HEAD at ``revision``.

    Parameters
    ----------
    repository
        Repository to mutate.
    revision
        Revision to detach at.
    """
    git(repository, "switch", "--quiet", "--detach", revision)


def create_bare_remote(
    repository: Path,
    remote_path: Path,
    remote_name: str,
    *,
    branch: str = "main",
) -> None:
    """Create a local bare remote and publish ``branch`` to it.

    Parameters
    ----------
    repository
        Repository that gains the remote.
    remote_path
        Directory for the new bare repository.
    remote_name
        Remote name to add.
    branch
        Branch to push and fetch. Defaults to ``main``.
    """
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
    """Push ``branch`` to ``remote_name`` without setting an upstream.

    Parameters
    ----------
    repository
        Repository to read.
    remote_name
        Remote to push to.
    branch
        Branch to push.
    """
    git(repository, "push", "--quiet", remote_name, f"{branch}:{branch}")


def fetch_all(repository: Path) -> None:
    """Fetch every configured remote and prune deleted branches.

    Parameters
    ----------
    repository
        Repository to update.
    """
    git(repository, "fetch", "--all", "--prune", "--quiet")


#: Environment for the snapshot's own Git reads. ``GIT_OPTIONAL_LOCKS=0``
#: keeps ``git status`` from refreshing and rewriting a stale index, which
#: would let the before snapshot erase the state the sweep must preserve.
_READ_ONLY_GIT_ENVIRONMENT = {"GIT_OPTIONAL_LOCKS": "0"}


def snapshot(repository: Path) -> tuple[str, str, str, str]:
    """Capture read-only repository state.

    Parameters
    ----------
    repository
        Repository to inspect. The helper takes no locks and writes nothing.

    Returns
    -------
    tuple of str
        Refs, porcelain status, binary diff, and the index SHA-256 digest.
    """
    read_only = _READ_ONLY_GIT_ENVIRONMENT
    refs = git(repository, "for-each-ref", extra_env=read_only).stdout
    status = git(
        repository, "status", "--porcelain", extra_env=read_only
    ).stdout
    diff = git(
        repository,
        "-c",
        "diff.autoRefreshIndex=false",
        "diff",
        "--binary",
        extra_env=read_only,
    ).stdout
    index_path = Path(
        git(
            repository,
            "rev-parse",
            "--git-path",
            "index",
            extra_env=read_only,
        ).stdout.strip()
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
    """Run the published CLI with the current interpreter.

    Parameters
    ----------
    repository
        Repository passed to ``--repository``.
    *extra_args
        Additional CLI arguments.
    environment
        Optional environment overrides applied after isolation.

    Returns
    -------
    subprocess.CompletedProcess[str]
        Captured output and exit status. A non-zero status is returned, not
        raised.
    """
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
    """Copy the published launcher into ``destination``.

    Parameters
    ----------
    destination
        File path for the copied launcher.

    Returns
    -------
    pathlib.Path
        The executable destination.
    """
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
    """Run an installed launcher from an unrelated consumer checkout.

    Parameters
    ----------
    launcher
        Installed launcher path.
    consumer
        Consumer repository used as the working directory.
    helper_repository
        Managed helper checkout supplied through the environment.
    environment
        Optional environment overrides applied after isolation.

    Returns
    -------
    subprocess.CompletedProcess[str]
        Captured output and exit status.
    """
    process_env = isolated_git_environment()
    process_env["HELPER_TOOLS_REPO_DIR"] = str(helper_repository)
    if environment:
        process_env.update(environment)
    # The launcher is a Bash script, so an inherited BASH_ENV would run a
    # developer's startup file before the launcher body and could change PATH.
    process_env.pop("BASH_ENV", None)
    return subprocess.run(  # noqa: S603 - fixed launcher path, no shell.
        [str(launcher), "--repository", "."],
        cwd=consumer,
        env=process_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )


def find_adr_example_body(identifier: str) -> str:
    """Return one marked, executable example body from the style guide.

    Parameters
    ----------
    identifier
        Stable tested-example identifier.

    Returns
    -------
    str
        The fenced example body.

    Raises
    ------
    AssertionError
        When the style guide has no example with ``identifier``.
    """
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


if typ.TYPE_CHECKING:
    import pytest


def pytest_git_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Apply isolated Git configuration to the current test process.

    Parameters
    ----------
    monkeypatch
        Pytest fixture used to remove and set environment variables.
    """
    for name in tuple(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name, raising=False)
    for name, value in isolated_git_environment().items():
        if name.startswith("GIT_") or name == "LC_ALL":
            monkeypatch.setenv(name, value)