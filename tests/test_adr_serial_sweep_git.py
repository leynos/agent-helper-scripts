"""Integration tests for the ADR serial namespace sweep against real Git."""

from __future__ import annotations

from pathlib import Path

import pytest

from adr_serial_sweep_test_support import (
    commit_adr,
    commit_all,
    create_bare_remote,
    detach,
    fetch_all,
    git,
    init_repository,
    install_launcher,
    oid,
    pytest_git_isolation,
    push_branch,
    run_cli,
    run_launcher,
    snapshot,
    switch,
    write_adr,
)


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate the pytest process from ambient Git configuration."""
    pytest_git_isolation(monkeypatch)


def test_no_adrs_reports_an_empty_namespace(tmp_path: Path) -> None:
    """A repository with no canonical ADR paths scans cleanly and emptily."""
    repository = init_repository(tmp_path / "repo")
    result = run_cli(repository)

    assert result.returncode == 0, result.stderr
    assert "(empty namespace)" in result.stdout, result.stdout
    assert "highest visible serial: none (empty namespace)" in result.stdout


def test_one_inherited_adr_is_listed_once_across_refs(tmp_path: Path) -> None:
    """A single ADR on local and remote-tracking refs is not a collision."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    switch(repository, "feature", create=True)
    (repository / "feature.txt").write_text("feature work\n")
    commit_all(repository, "feature work")
    create_bare_remote(repository, tmp_path / "origin.git", "origin")
    git(repository, "fetch", "--quiet", "origin")
    switch(repository, "main")

    result = run_cli(repository)

    assert result.returncode == 0, result.stderr
    assert "docs/adrs/adr-0001-example.md" in result.stdout
    assert "refs/remotes/origin/HEAD" not in result.stdout
    assert "collisions:\n  none" in result.stdout


def test_serials_are_ordered_numerically_with_leading_zeroes(
    tmp_path: Path,
) -> None:
    """The report orders nine, ten, and one hundred by numeric serial."""
    repository = init_repository(tmp_path / "repo")
    for path, title in (
        ("docs/adrs/adr-0100-hundred.md", "Hundred"),
        ("docs/adrs/adr-0009-nine.md", "Nine"),
        ("docs/adrs/adr-0010-ten.md", "Ten"),
    ):
        commit_adr(repository, path, title)

    result = run_cli(repository)

    assert result.returncode == 0, result.stderr
    assert result.stdout.index("0009") < result.stdout.index("0010")
    assert result.stdout.index("0010") < result.stdout.index("0100")


def test_a_genuine_collision_on_divergent_branches_is_reported(
    tmp_path: Path,
) -> None:
    """Divergent branches with distinct paths sharing a serial collide."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-20T19:06:00+01:00",
    )
    git(repository, "switch", "--quiet", "--create", "beta", "main~1")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T02:24:00+01:00",
    )
    switch(repository, "main")

    result = run_cli(repository)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "docs/adrs/adr-0084-alpha.md" in result.stdout
    assert "docs/adrs/adr-0084-beta.md" in result.stdout
    assert "tie-break: docs/adrs/adr-0084-alpha.md is earlier" in result.stdout
    assert "incomparable" in result.stdout


def test_ancestor_order_overrides_author_dates_in_real_git(
    tmp_path: Path,
) -> None:
    """A real merge-base ancestry check wins over a later author date."""
    repository = init_repository(tmp_path / "repo")
    git(repository, "switch", "--quiet", "--create", "first")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-25T00:00:00+00:00",
    )
    git(repository, "switch", "--quiet", "--create", "second")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-20T00:00:00+00:00",
    )
    switch(repository, "first")

    result = run_cli(repository)

    combined = result.stdout
    assert result.returncode == 1, (combined, result.stderr)
    assert "is an ancestor of" in combined
    assert "tie-break: docs/adrs/adr-0084-alpha.md is earlier" in combined


def test_same_commit_collision_uses_title_order(tmp_path: Path) -> None:
    """Two ADRs introduced in one commit are ordered by their titles."""
    repository = init_repository(tmp_path / "repo")
    write_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Zebra",
    )
    write_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Apple",
    )
    commit_all(repository, "add both ADRs")

    result = run_cli(repository)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "tie-break: docs/adrs/adr-0084-beta.md is earlier" in result.stdout
    assert "sorts before" in result.stdout


def test_collision_visible_only_under_a_non_origin_remote(
    tmp_path: Path,
) -> None:
    """Every configured remote contributes refs to the inventory."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-20T00:00:00+00:00",
    )
    create_bare_remote(repository, tmp_path / "origin.git", "origin")
    git(repository, "switch", "--quiet", "--create", "reservation", "main~1")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T00:00:00+00:00",
    )
    create_bare_remote(
        repository,
        tmp_path / "reservation.git",
        "reservation",
        branch="reservation",
    )
    switch(repository, "main")

    result = run_cli(repository)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "refs/remotes/reservation/reservation" in result.stdout
    assert "docs/adrs/adr-0084-beta.md" in result.stdout


def test_a_local_only_candidate_is_visible(tmp_path: Path) -> None:
    """An unpushed local branch participates in the namespace."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-20T00:00:00+00:00",
    )
    git(repository, "switch", "--quiet", "--create", "local-only", "main~1")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T00:00:00+00:00",
    )
    switch(repository, "main")

    result = run_cli(repository)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "refs/heads/local-only" in result.stdout


def test_a_detached_head_candidate_is_included(tmp_path: Path) -> None:
    """A detached HEAD's ADR is visible even after its branch is deleted."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-alpha.md",
        "Alpha",
        author_date="2026-11-20T00:00:00+00:00",
    )
    git(repository, "switch", "--quiet", "--create", "temporary", "main")
    commit_adr(
        repository,
        "docs/adrs/adr-0084-beta.md",
        "Beta",
        author_date="2026-11-24T00:00:00+00:00",
    )
    detach(repository, "HEAD")
    git(repository, "branch", "--delete", "--force", "temporary")

    result = run_cli(repository)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "detached HEAD: yes" in result.stdout
    assert "refs: HEAD" in result.stdout


def test_symbolic_and_malformed_paths_are_excluded(tmp_path: Path) -> None:
    """Remote symbolic refs and non-canonical filenames do not participate."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0001-valid.md",
        "Valid",
    )
    for path in (
        "docs/adr-0083-old.md",
        "docs/adrs/notes.md",
        "docs/adrs/adr-00001-bad.md",
        "docs/adrs/adr-0086-Bad.md",
        "docs/adrs/adr-0087.md",
        "docs/adrs/adr-0088-valid.markdown",
    ):
        destination = repository / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text("# ignored\n")
    commit_all(repository, "malformed decoys")
    create_bare_remote(repository, tmp_path / "origin.git", "origin")
    git(repository, "fetch", "--quiet", "origin")

    result = run_cli(repository)

    assert result.returncode == 0, result.stderr
    for path in (
        "docs/adr-0083-old.md",
        "docs/adrs/adr-00001-bad.md",
        "docs/adrs/adr-0086-Bad.md",
        "docs/adrs/adr-0087.md",
        "docs/adrs/adr-0088-valid.markdown",
    ):
        assert path not in result.stdout, path
    assert "refs/remotes/origin/HEAD" not in result.stdout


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


def test_a_non_repository_exits_with_the_error_status(tmp_path: Path) -> None:
    """A directory that is not a Git repository is an incomplete scan."""
    directory = tmp_path / "not-a-repository"
    directory.mkdir()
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
    assert "git fetch --unshallow" in result.stdout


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