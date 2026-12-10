"""Delivery and failure tests for the ADR serial namespace sweep.

The tests run the published CLI and launcher against isolated real Git
repositories and bare remotes. They cover refresh-before-scan, read-only
operation, inherited environment isolation, shallow and blobless clones, merge
history, failure statuses, and symlinked or missing-helper delivery.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
from unittest.mock import Mock

from cuprum import GIT, CommandResult
import pytest

from adr_serial_sweep_git_support import isolated_git
from adr_serial_sweep_test_support import (
    CLI_PATH,
    REPOSITORY_ROOT,
    commit_adr,
    commit_all,
    create_bare_remote,
    fetch_all,
    git,
    init_repository,
    install_launcher,
    isolated_git_environment,
    oid,
    push_branch,
    run_cli,
    run_launcher,
    snapshot,
    switch,
    write_adr,
)

import adr_serial_sweep_cli
import adr_serial_sweep_git
import adr_serial_sweep_parse


def test_refreshing_exposes_a_collision_introduced_after_a_clean_scan(
    tmp_path: Path,
) -> None:
    """A stale clean scan stays clean until a fetch makes the new branch visible."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-20T00:00:00+00:00",
    )
    remote = tmp_path / "origin.git"
    create_bare_remote(repository, remote, "origin")

    first = run_cli(repository)
    assert first.returncode == 0, (first.stdout, first.stderr)

    other = tmp_path / "other"
    git(tmp_path, "clone", "--quiet", str(remote), str(other))
    git(other, "switch", "--quiet", "--create", "beta", "origin/main~1")
    write_adr(
        other,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
    )
    commit_all(
        other,
        "add beta",
        author_date="2026-11-24T00:00:00+00:00",
    )
    push_branch(other, "origin", "beta")

    stale = run_cli(repository)
    assert stale.returncode == 0, (stale.stdout, stale.stderr)

    fetch_all(repository)
    refreshed = run_cli(repository)
    assert refreshed.returncode == 1, (refreshed.stdout, refreshed.stderr)
    assert "docs/adrs/adr-0084-beta.md" in refreshed.stdout


def test_scanning_is_read_only(tmp_path: Path) -> None:
    """The sweep leaves refs, status, diff, and the index untouched."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    (repository / "untracked.txt").write_text("scratch\n")
    before = snapshot(repository)

    result = run_cli(repository)

    after = snapshot(repository)
    assert result.returncode == 0, result.stderr
    assert after == before


def _index_digest(repository: Path) -> str:
    """Return the digest of a repository's index file."""
    index_path = Path(
        git(repository, "rev-parse", "--git-path", "index").stdout.strip()
    )
    if not index_path.is_absolute():
        index_path = repository / index_path
    return hashlib.sha256(index_path.read_bytes()).hexdigest()


def test_the_snapshot_does_not_refresh_a_stale_index(tmp_path: Path) -> None:
    """Taking the before snapshot preserves a stale index byte for byte."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    tracked = repository / "README.md"
    os.utime(tracked, (os.path.getmtime(tracked) + 3600,) * 2)
    before = _index_digest(repository)

    snapshot(repository)

    assert _index_digest(repository) == before


def test_the_git_environment_removes_repository_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inherited selectors and lazy fetching are removed from child Git."""
    seeded = (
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
        "GIT_GLOB_PATHSPECS",
        "GIT_ICASE_PATHSPECS",
        "GIT_CONFIG_KEY_0",
        "GIT_CONFIG_VALUE_0",
    )
    for name in seeded:
        monkeypatch.setenv(name, "/tmp/redirect")

    environment = adr_serial_sweep_git.git_environment()

    for name in seeded:
        assert name not in environment, name
    assert environment["GIT_OPTIONAL_LOCKS"] == "0"
    assert environment["GIT_NO_LAZY_FETCH"] == "1"


def test_inherited_git_repository_selectors_do_not_redirect_the_scan(
    tmp_path: Path,
) -> None:
    """GIT_DIR and GIT_WORK_TREE from a caller cannot redirect the scan."""
    consumer = init_repository(tmp_path / "consumer")
    commit_adr(
        consumer,
        "docs/adrs/adr-0001-consumer.md",
        "Consumer",
    )
    other = init_repository(tmp_path / "other")
    commit_adr(
        other,
        "docs/adrs/adr-0002-other.md",
        "Other",
    )
    environment = isolated_git_environment()
    environment["GIT_DIR"] = str(other / ".git")
    environment["GIT_WORK_TREE"] = str(other)

    result = run_cli(consumer, environment=environment)

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "docs/adrs/adr-0001-consumer.md" in result.stdout
    assert "docs/adrs/adr-0002-other.md" not in result.stdout


def test_a_root_addition_is_visible_with_show_root_disabled(
    tmp_path: Path,
) -> None:
    """A root-commit ADR remains evidence when log.showRoot is false."""
    repository = tmp_path / "repo"
    repository.mkdir()
    git(repository, "init", "--quiet", "--initial-branch=main")
    write_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
    )
    root = commit_all(repository, "root")
    git(repository, "config", "log.showRoot", "false")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T00:00:00+00:00",
    )

    result = run_cli(repository)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert f"introduction: {root}" in result.stdout


def test_a_repository_path_with_trailing_space_is_preserved(
    tmp_path: Path,
) -> None:
    """A trailing space in the repository path is not stripped."""
    repository = init_repository(tmp_path / "repo ")
    commit_adr(
        repository,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )

    result = run_cli(repository)

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "docs/adrs/adr-0001-example.md" in result.stdout


def test_open_git_reader_returns_an_immediately_usable_reader(
    tmp_path: Path,
) -> None:
    """The factory resolves the root, so every read API is usable at once."""
    repository = init_repository(tmp_path / "repo")

    reader = adr_serial_sweep_git.open_git_reader(repository)

    assert reader.root == str(repository.resolve())
    assert reader.inventory().tips


def test_an_unsupported_git_date_is_a_sweep_error() -> None:
    """An out-of-range commit date is an incomplete scan, not a traceback."""
    with pytest.raises(adr_serial_sweep_git.SweepError, match="git date"):
        adr_serial_sweep_parse.parse_git_date(
            "10000-01-01T00:00:00Z",
            "docs/adrs/adr-0001-example.md",
        )


def test_an_unsupported_date_reaches_the_introduction_error_path(
    tmp_path: Path,
) -> None:
    """An out-of-range date from git log raises through the production call site."""
    repository = init_repository(tmp_path / "repo")
    reader = adr_serial_sweep_git.open_git_reader(repository)
    response = CommandResult(
        program=GIT,
        argv=("git", "log"),
        exit_code=0,
        pid=0,
        stdout="abc\t10000-01-01T00:00:00Z\t10000-01-01T00:00:00Z\n",
        stderr="",
    )
    reader._runner.run = Mock(return_value=response)

    with pytest.raises(adr_serial_sweep_git.SweepError, match="git date"):
        reader.introductions(
            "HEAD", "docs/adrs/adr-0001-example.md"
        )


def test_an_unresolvable_home_path_uses_the_error_status() -> None:
    """A bad `~user` path is reported as an incomplete scan, not a traceback."""
    result = run_cli(Path("~definitely-missing-account-311/repo"))

    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "cannot expand repository path" in result.stderr


def test_a_non_repository_exits_with_the_error_status(tmp_path: Path) -> None:
    """A directory that is not a Git repository is an incomplete scan."""
    directory = tmp_path / "not-a-repository"
    directory.mkdir()
    (directory / ".git").write_text("gitdir: /nonexistent/adr-sweep\n")
    result = run_cli(directory)

    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "not a Git repository" in result.stderr


def test_a_failed_git_command_is_an_error_not_a_clean_scan(
    tmp_path: Path,
) -> None:
    """A ref whose commit object is missing makes the scan incomplete."""
    repository = init_repository(tmp_path / "repo")
    tree = git(repository, "rev-parse", "HEAD^{tree}").stdout.strip()
    orphan = git(
        repository,
        "commit-tree",
        tree,
        "-m",
        "orphan",
    ).stdout.strip()
    git(repository, "update-ref", "refs/heads/broken", orphan)
    object_path = (
        repository
        / ".git"
        / "objects"
        / orphan[:2]
        / orphan[2:]
    )
    object_path.unlink()

    result = run_cli(repository)

    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "failed with status" in result.stderr
    assert "highest visible serial" not in result.stdout


class _AncestryFailingRunner:
    """Delegate Git reads to the real runner but fail every ancestry probe."""

    def __init__(self) -> None:
        """Build the real runner used for every other Git command."""
        self._real = adr_serial_sweep_git.GitCommandRunner()

    def run(
        self,
        cwd: Path,
        *args: str,
        allow_failure: bool = False,
    ) -> CommandResult:
        """Return a fatal merge-base result; delegate every other command.

        Parameters
        ----------
        cwd
            Repository root the command runs in.
        *args
            Git arguments.
        allow_failure
            Whether the real runner may return a non-zero exit code.

        Returns
        -------
        CommandResult
            A fatal result for ``merge-base --is-ancestor``, otherwise the
            real command result.
        """
        if args[:2] == ("merge-base", "--is-ancestor"):
            return CommandResult(
                program=GIT,
                argv=("git", *args),
                exit_code=128,
                pid=0,
                stdout="",
                stderr="fatal: injected ancestry failure",
            )
        return self._real.run(cwd, *args, allow_failure=allow_failure)


def test_a_failed_ancestry_probe_exits_with_the_error_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fatal merge-base makes the collision scan incomplete, not clean."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-20T00:00:00+00:00",
    )
    git(repository, "switch", "--quiet", "--create", "beta", "main~1")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T00:00:00+00:00",
    )
    switch(repository, "main")
    reader = adr_serial_sweep_git.CuprumGitReader(
        repository, runner=_AncestryFailingRunner()
    )

    status = adr_serial_sweep_cli.execute(
        repository, reader_factory=lambda _path: reader
    )

    captured = capsys.readouterr()
    assert status == adr_serial_sweep_cli.EXIT_ERROR
    assert "cannot compare introduction commits" in captured.out
    assert "injected ancestry failure" in captured.out


def test_a_shallow_clone_reports_incomplete_evidence(tmp_path: Path) -> None:
    """A shallow clone still inventories serials but cannot resolve the order."""
    source = init_repository(tmp_path / "source")
    commit_adr(
        source,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-20T00:00:00+00:00",
    )
    git(source, "switch", "--quiet", "--create", "beta", "main~1")
    commit_adr(
        source,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T00:00:00+00:00",
    )
    remote = tmp_path / "origin.git"
    create_bare_remote(source, remote, "origin")
    push_branch(source, "origin", "beta")
    shallow = tmp_path / "shallow"
    git(
        tmp_path,
        "clone",
        "--quiet",
        "--depth",
        "1",
        "--no-single-branch",
        remote.as_uri(),
        str(shallow),
    )

    result = run_cli(shallow)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "history: shallow" in result.stdout
    assert "tie-break: unresolved" in result.stdout
    warnings_section, collision_section = result.stdout.split(
        "\ncollisions:\n", 1
    )
    assert "git fetch --unshallow" in warnings_section
    assert "git fetch --unshallow" in collision_section


def _git_supports_no_lazy_fetch() -> bool:
    """Return whether the installed Git can disable promisor fetches."""
    result = subprocess.run(  # noqa: S603 - fixed git argv, no shell.
        ["git", "--version"],
        env=isolated_git_environment(),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    version = adr_serial_sweep_parse.parse_git_version(result.stdout)
    return (
        version is not None
        and version >= adr_serial_sweep_parse.LAZY_FETCH_GUARD_VERSION
    )


def _blobless_clone(
    tmp_path: Path,
    source: Path,
    remote_name: str,
    *,
    all_branches: bool = False,
    extra_branches: tuple[str, ...] = (),
) -> Path:
    """Clone ``source``'s bare remote without checkouts or local blobs."""
    remote = tmp_path / f"{remote_name}.git"
    create_bare_remote(source, remote, remote_name)
    for branch in extra_branches:
        push_branch(source, remote_name, branch)
    git(remote, "config", "uploadpack.allowFilter", "true")
    arguments = ["clone", "--quiet", "--filter=blob:none", "--no-checkout"]
    if all_branches:
        arguments.append("--no-single-branch")
    clone = tmp_path / f"{remote_name}-partial"
    git(
        tmp_path,
        *arguments,
        "--no-local",
        remote.as_uri(),
        str(clone),
    )
    return clone


def test_a_blobless_clone_is_scanned_without_fetching_lazily(
    tmp_path: Path,
) -> None:
    """A clean blobless clone stays offline and reports its namespace."""
    source = init_repository(tmp_path / "source")
    commit_adr(
        source,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    clone = _blobless_clone(tmp_path, source, "origin")

    result = run_cli(clone)

    if _git_supports_no_lazy_fetch():
        assert result.returncode == 0, (result.stdout, result.stderr)
        assert "docs/adrs/adr-0001-example.md" in result.stdout
    else:
        assert result.returncode == 2, (result.stdout, result.stderr)
        assert "GIT_NO_LAZY_FETCH" in result.stderr, result.stderr


def test_a_blobless_clone_collision_never_lazy_fetches(
    tmp_path: Path,
) -> None:
    """A missing ADR blob makes the scan incomplete instead of fetching it."""
    source = init_repository(tmp_path / "source")
    commit_adr(
        source,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-20T00:00:00+00:00",
    )
    git(source, "switch", "--quiet", "--create", "beta", "main~1")
    commit_adr(
        source,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T00:00:00+00:00",
    )
    switch(source, "main")
    clone = _blobless_clone(
        tmp_path,
        source,
        "origin",
        all_branches=True,
        extra_branches=("beta",),
    )

    result = run_cli(clone)

    assert result.returncode == 2, (result.stdout, result.stderr)
    if _git_supports_no_lazy_fetch():
        assert "errors:" in result.stdout, result.stdout
        assert "highest visible serial" in result.stdout
    else:
        assert "GIT_NO_LAZY_FETCH" in result.stderr, result.stderr


def test_diagnostics_are_deterministic(tmp_path: Path) -> None:
    """Repeating a scan produces byte-identical standard output."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-20T00:00:00+00:00",
    )
    git(repository, "switch", "--quiet", "--create", "beta", "main~1")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T00:00:00+00:00",
    )

    first = run_cli(repository)
    second = run_cli(repository)

    assert first.stdout == second.stdout
    assert first.stderr == second.stderr
    assert first.returncode == second.returncode == 1


def test_merge_history_exposes_both_independent_additions(
    tmp_path: Path,
) -> None:
    """Full-history traversal keeps both adds after the branches are deleted."""
    repository = init_repository(tmp_path / "repo")
    base = oid(repository)
    alpha = "docs/adrs/adr-0084-alpha.md"
    beta = "docs/adrs/adr-0084-beta.md"
    git(repository, "switch", "--quiet", "--create", "one", base)
    commit_adr(
        repository,
        alpha,
        "Alpha",
        author_date="2026-11-20T00:00:00+00:00",
    )
    git(repository, "switch", "--quiet", "--create", "two", base)
    write_adr(repository, alpha, "Alpha")
    commit_all(
        repository,
        "independent alpha",
        author_date="2026-11-21T00:00:00+00:00",
    )
    git(repository, "switch", "--quiet", "--create", "beta", base)
    commit_adr(
        repository,
        beta,
        "Beta",
        author_date="2026-11-22T00:00:00+00:00",
    )
    git(repository, "switch", "--quiet", "main")
    for name in ("one", "two", "beta"):
        git(
            repository,
            "merge",
            "--no-ff",
            "--no-edit",
            "-m",
            f"merge {name}",
            name,
        )
    git(repository, "branch", "--delete", "--force", "one", "two", "beta")

    result = run_cli(repository)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "multiple additions visible; evidence is ambiguous" in result.stdout
    assert "docs/adrs/adr-0084-alpha.md" in result.stdout
    assert "docs/adrs/adr-0084-beta.md" in result.stdout


def test_a_merge_resolution_that_adds_an_adr_is_visible(tmp_path: Path) -> None:
    """A merge resolution that adds a path is reported as its introduction."""
    repository = init_repository(tmp_path / "repo")
    base = oid(repository)
    git(repository, "switch", "--quiet", "--create", "one", base)
    (repository / "one.txt").write_text("one\n")
    commit_all(repository, "one")
    git(repository, "switch", "--quiet", "--create", "two", base)
    (repository / "two.txt").write_text("two\n")
    commit_all(repository, "two")
    git(repository, "switch", "--quiet", "main")
    git(repository, "merge", "--no-ff", "--no-edit", "one")
    git(repository, "merge", "--no-ff", "--no-commit", "two")
    write_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
    )
    commit_all(repository, "merge two with alpha")
    merge_commit = oid(repository)
    commit_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T00:00:00+00:00",
    )
    git(repository, "branch", "--delete", "--force", "one", "two")

    result = run_cli(repository)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert f"introduction: {merge_commit}" in result.stdout
    assert "tie-break: docs/adrs/adr-0084-alpha.md is earlier" in result.stdout


def test_a_symlinked_launcher_resolves_its_checkout_without_the_environment(
    tmp_path: Path,
) -> None:
    """A bootstrap-style symlink keeps using the checkout it points into."""
    consumer = init_repository(tmp_path / "consumer")
    commit_adr(
        consumer,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    launcher = bin_directory / "adr-serial-sweep"
    launcher.symlink_to(REPOSITORY_ROOT / "adr-serial-sweep")
    environment = isolated_git_environment()
    environment.pop("HELPER_TOOLS_REPO_DIR", None)
    environment.pop("BASH_ENV", None)

    result = subprocess.run(  # noqa: S603 - fixed launcher path, no shell.
        [str(launcher), "--repository", "."],
        cwd=consumer,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "docs/adrs/adr-0001-example.md" in result.stdout


def test_the_bootstrap_launcher_runs_from_an_unrelated_checkout(
    tmp_path: Path,
) -> None:
    """An installed launcher works from a consumer repository outside the helper tree."""
    consumer = init_repository(tmp_path / "consumer")
    commit_adr(
        consumer,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    launcher = install_launcher(tmp_path / "bin" / "adr-serial-sweep")

    result = run_launcher(
        launcher,
        consumer,
        helper_repository=Path(__file__).resolve().parents[1],
    )

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "docs/adrs/adr-0001-example.md" in result.stdout
    assert "highest visible serial: 0001" in result.stdout


def test_an_invalid_option_uses_the_usage_status_through_script_metadata(
    tmp_path: Path,
) -> None:
    """The PEP 723 environment rejects an unknown option with status 2."""
    repository = init_repository(tmp_path / "repo")

    result = subprocess.run(  # noqa: S603 - fixed uv argv, no shell.
        [
            "uv",
            "run",
            "--script",
            str(CLI_PATH),
            "--repository",
            str(repository),
            "--bogus",
        ],
        env=isolated_git_environment(),
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )

    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "bogus" in result.stderr.casefold(), result.stderr


def test_the_launcher_runs_offline_after_a_warm_invocation(
    tmp_path: Path,
) -> None:
    """The bootstrap warm-up supports a later offline launcher invocation."""
    consumer = init_repository(tmp_path / "consumer")
    commit_adr(
        consumer,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    launcher = install_launcher(tmp_path / "bin" / "adr-serial-sweep")
    cache = tmp_path / "uv-cache"
    warm_environment = isolated_git_environment()
    warm_environment["UV_CACHE_DIR"] = cache.as_posix()

    warm = subprocess.run(  # noqa: S603 - fixed uv argv, no shell.
        [
            "uv",
            "run",
            "--script",
            str(CLI_PATH),
            "--help",
        ],
        env=warm_environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert warm.returncode == 0, (warm.stdout, warm.stderr)

    offline = run_launcher(
        launcher,
        consumer,
        helper_repository=REPOSITORY_ROOT,
        environment={
            "UV_OFFLINE": "1",
            "UV_CACHE_DIR": cache.as_posix(),
        },
    )

    assert offline.returncode == 0, (offline.stdout, offline.stderr)
    assert "docs/adrs/adr-0001-example.md" in offline.stdout


def test_the_launcher_reports_a_missing_helper_checkout(
    tmp_path: Path,
) -> None:
    """The launcher exits with the error status when its helper is absent."""
    consumer = init_repository(tmp_path / "consumer")
    launcher = install_launcher(tmp_path / "bin" / "adr-serial-sweep")
    missing = tmp_path / "missing-helper"

    result = run_launcher(
        launcher,
        consumer,
        helper_repository=missing,
    )

    assert result.returncode == 2
    assert "cannot find" in result.stderr
    assert str(missing) in result.stderr
