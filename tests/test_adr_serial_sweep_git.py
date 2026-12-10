"""Integration tests for the ADR serial namespace sweep against real Git.

The tests drive `CuprumGitReader` through the published CLI in temporary
repositories and local bare remotes. They cover ref inventory, numeric serial
order, ancestry and title ordering, detached HEAD, non-origin remotes,
rename-following, and malformed or delimiter-bearing ref and path names.
"""

from __future__ import annotations

from pathlib import Path

from adr_serial_sweep_git_support import isolated_git, set_remote_head
from adr_serial_sweep_test_support import (
    commit_adr,
    commit_all,
    create_bare_remote,
    detach,
    git,
    init_repository,
    run_cli,
    switch,
    write_adr,
)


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
    set_remote_head(repository)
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
    assert "tie-break: unresolved" in result.stdout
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
    git(repository, "branch", "--delete", "--force", "reservation")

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
    assert "refs scanned: 2" in result.stdout
    assert "detached HEAD: yes" in result.stdout
    assert "refs: HEAD" in result.stdout


def test_log_follow_does_not_rewrite_introduction_history(
    tmp_path: Path,
) -> None:
    """A configured log.follow cannot make a rename hide the real introduction."""
    repository = init_repository(tmp_path / "repo")
    old_alpha = "docs/adrs/adr-0083-alpha.md"
    alpha = "docs/adrs/adr-0084-alpha.md"
    beta = "docs/adrs/adr-0084-beta.md"
    commit_adr(
        repository,
        old_alpha,
        "Alpha",
        author_date="2026-11-19T00:00:00+00:00",
    )
    commit_adr(
        repository,
        beta,
        "Beta",
        author_date="2026-11-20T00:00:00+00:00",
    )
    git(repository, "mv", old_alpha, alpha)
    commit_all(
        repository,
        "renumber alpha to 0084",
        author_date="2026-11-21T00:00:00+00:00",
    )
    git(repository, "config", "log.follow", "true")

    result = run_cli(repository)

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert f"tie-break: {beta} is earlier" in result.stdout, result.stdout


def test_a_broken_ref_is_an_incomplete_inventory(tmp_path: Path) -> None:
    """Git's ignored-broken-ref warning is not a clean scan of the namespace."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    (repository / ".git" / "refs" / "heads" / "broken").write_text(
        "deadbeef\n"
    )

    result = run_cli(repository)

    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "ignoring broken ref" in result.stderr, result.stderr


def test_a_checkout_name_ending_in_a_newline_is_read_exactly(
    tmp_path: Path,
) -> None:
    """Only the record terminator is removed from a Git-reported root path."""
    plain = init_repository(tmp_path / "repo")
    commit_adr(
        plain,
        "docs/adrs/adr-0001-plain.md",
        "Plain",
    )
    newline = init_repository(Path(str(tmp_path / "repo") + "\n"))
    commit_adr(
        newline,
        "docs/adrs/adr-0002-newline.md",
        "Newline",
    )

    result = run_cli(newline)

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "docs/adrs/adr-0002-newline.md" in result.stdout
    assert "docs/adrs/adr-0001-plain.md" not in result.stdout


def test_a_file_name_with_a_line_separator_is_not_a_canonical_adr(
    tmp_path: Path,
) -> None:
    """Only LF and NUL delimit Git records, so U+2028 stays inside one path."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    decoy = repository / "docs" / "adrs" / "adr-9999-fake.md\u2028draft"
    decoy.write_text("# fake\n")
    commit_all(repository, "add decoy")
    git(repository, "config", "core.quotePath", "false")

    result = run_cli(repository)

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "9999" not in result.stdout, result.stdout


def test_a_ref_name_with_a_line_separator_is_one_record(
    tmp_path: Path,
) -> None:
    """A ref containing U+2028 is inventoried as a single ref."""
    repository = init_repository(tmp_path / "repo")
    commit_adr(
        repository,
        "docs/adrs/adr-0001-example.md",
        "Example",
    )
    ref = "feature\u2028separator"
    git(repository, "branch", ref)

    result = run_cli(repository)

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert f"refs/heads/{ref}" in result.stdout, result.stdout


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
    set_remote_head(repository)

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
