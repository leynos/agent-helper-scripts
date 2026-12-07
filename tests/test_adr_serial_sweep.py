"""Unit tests for the ADR serial namespace sweep's pure logic.

The tests exercise canonical path parsing and title extraction from
`adr_serial_sweep_model`, and the introduction evidence and tie-break in
`adr_serial_sweep_order`, through the in-memory `GitReader` fixtures in
`adr_serial_sweep_fake_support`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from adr_serial_sweep_fake_support import (
    commit_info,
    make_fake_reader,
    sweep,
)

CANONICAL_PATHS = (
    ("docs/adrs/adr-0001-example.md", 1, "example"),
    ("docs/adrs/adr-0100-two-part-slug.md", 100, "two-part-slug"),
    ("docs/adrs/adr-9999-z9.md", 9999, "z9"),
)

NON_CANONICAL_PATHS = (
    "docs/adr-0001-example.md",
    "docs/adrs/adr-0001.md",
    "docs/adrs/adr-00001-example.md",
    "docs/adrs/adr-0001-Example.md",
    "docs/adrs/adr-0001-example.markdown",
    "docs/adrs/adr-0001-.md",
    "docs/adrs/adr-0001--example.md",
    "docs/adrs/subdirectory/adr-0001-example.md",
    "docs/adrs/notes.md",
    "docs/adrs/adr-0001-example.md.bak",
)


@pytest.mark.parametrize(
    ("path", "serial", "slug"),
    CANONICAL_PATHS,
    ids=[path for path, _, _ in CANONICAL_PATHS],
)
def test_canonical_adr_paths_are_parsed(
    path: str, serial: int, slug: str
) -> None:
    """Canonical ADR paths expose their numeric serial and title slug."""
    parsed = sweep.parse_adr_path(path)
    assert parsed is not None, path
    assert parsed.serial == serial, parsed
    assert parsed.slug == slug, parsed


@pytest.mark.parametrize("path", NON_CANONICAL_PATHS)
def test_non_canonical_paths_are_ignored(path: str) -> None:
    """Legacy, malformed, and unrelated paths do not count as ADRs."""
    assert sweep.parse_adr_path(path) is None, path


def test_a_trailing_newline_is_not_a_canonical_path() -> None:
    """A newline after the canonical filename is rejected, not parsed."""
    assert sweep.parse_adr_path("docs/adrs/adr-0001-example.md\n") is None


def test_a_title_strips_edge_markdown_emphasis() -> None:
    """Edge emphasis and code markers are removed before title comparison."""
    assert (
        sweep.extract_adr_title("# ADR 0084: **Zulu**\n", fallback="slug")
        == "Zulu"
    )
    assert (
        sweep.extract_adr_title("# ADR 0084: `Alpha`\n", fallback="slug")
        == "Alpha"
    )


def test_an_adr_prefix_with_an_empty_title_has_no_title() -> None:
    """A recognized ADR prefix with nothing after it is not a title."""
    assert (
        sweep.extract_adr_title("# ADR 0084:\n", fallback="slug") == "slug"
    )


def test_an_emphasized_adr_prefix_is_recognized() -> None:
    """Heading-edge emphasis is removed before the ADR prefix is matched."""
    assert (
        sweep.extract_adr_title(
            "# **Architectural decision record (ADR) 0084: Zulu**\n",
            fallback="slug",
        )
        == "Zulu"
    )


@pytest.mark.parametrize(
    ("heading", "expected"),
    (
        ("# ADR 0084: Alpha ###", "Alpha"),
        ("# ADR 0084: C#", "C#"),
        ("# ADR 0084: C# #", "C#"),
        (
            "# **Architectural decision record (ADR) 0084:** **Zulu**",
            "Zulu",
        ),
        ("# **ADR 0084:** **Zulu**", "Zulu"),
        ("# ADR 0084: **Zulu** and more", "Zulu and more"),
        ("# ADR 0084: Zulu **Beta**", "Zulu Beta"),
        ("# ADR 0084: `code` and **bold**", "code and bold"),
        ("# ADR 0084: `**Zulu**` and more", "**Zulu** and more"),
        ("# `ADR 0084:` Zulu", "Zulu"),
        ("# ADR 0084: snake_case_title", "snake_case_title"),
    ),
)
def test_closing_hashes_and_independent_emphasis_do_not_affect_titles(
    heading: str, expected: str
) -> None:
    """Markdown closing hashes and prefix/title emphasis are removed."""
    assert (
        sweep.extract_adr_title(heading + "\n", fallback="fallback") == expected
    )


def test_a_closing_hash_sequence_leaves_an_empty_title() -> None:
    """A recognized ADR prefix followed only by closing hashes has no title."""
    assert (
        sweep.extract_adr_title("# ADR 0084: ###\n", fallback="slug") == "slug"
    )


@pytest.mark.parametrize(
    ("heading", "expected"),
    (
        (
            "# Architectural decision record (ADR) 0001: Canonical title",
            "Canonical title",
        ),
        ("# ADR 0001 — Em dash title", "Em dash title"),
        ("# ADR 0001 – En dash title", "En dash title"),
        ("# ADR 0001 - Hyphen title", "Hyphen title"),
        ("# 0001. Numeric title", "Numeric title"),
        ("# Untagged heading", "Untagged heading"),
    ),
)
def test_titles_are_extracted_from_common_heading_forms(
    heading: str, expected: str
) -> None:
    """Common ADR heading forms expose the title used for the tie-break."""
    assert sweep.extract_adr_title(heading + "\n", fallback="fallback") == expected


def test_a_document_without_a_level_one_heading_uses_the_slug() -> None:
    """A file with no H1 falls back to its title slug."""
    assert sweep.extract_adr_title("No heading here.\n", fallback="slug") == "slug"


def test_empty_repository_has_an_explicit_empty_namespace(
    tmp_path: Path,
) -> None:
    """A repository with no refs reports an explicit empty namespace."""
    reader = make_fake_reader(tmp_path, refs={}, trees={})
    report = sweep.sweep(reader)

    assert report.serials == ()
    assert report.collisions == ()
    assert report.highest_serial is None
    assert report.exit_code == sweep.EXIT_CLEAN
    rendered = sweep.format_report(report)
    assert "serials:\n  (empty namespace)" in rendered
    assert "highest visible serial: none (empty namespace)" in rendered


def test_one_adr_inherited_across_many_refs_is_not_a_collision(
    tmp_path: Path,
) -> None:
    """A single ADR held by several refs is inheritance, not a collision."""
    path = "docs/adrs/adr-0001-shared.md"
    reader = make_fake_reader(
        tmp_path,
        refs={
            "refs/heads/main": "c1",
            "refs/remotes/origin/main": "c1",
            "refs/heads/feature": "c2",
        },
        trees={"c1": (path,), "c2": (path,)},
    )
    report = sweep.sweep(reader)

    assert len(report.serials) == 1
    holder = report.serials[0].holders[0]
    assert holder.adr.path == path
    assert holder.refs == (
        "refs/heads/feature",
        "refs/heads/main",
        "refs/remotes/origin/main",
    )
    assert report.collisions == ()
    assert report.exit_code == sweep.EXIT_CLEAN


def test_serials_are_reported_in_numeric_order(tmp_path: Path) -> None:
    """Serials order numerically, not lexicographically, including zeroes."""
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": "c1"},
        trees={
            "c1": (
                "docs/adrs/adr-0100-hundred.md",
                "docs/adrs/adr-0009-nine.md",
                "docs/adrs/adr-0010-ten.md",
            )
        },
    )
    report = sweep.sweep(reader)

    assert [entry.serial for entry in report.serials] == [9, 10, 100]
    rendered = sweep.format_report(report)
    assert rendered.index("0009") < rendered.index("0010") < rendered.index("0100")


def _collision_reader(
    root: Path,
    *,
    first_author_date: str = "2026-11-20T19:06:00+01:00",
    second_author_date: str = "2026-11-24T02:24:00+01:00",
    ancestry: tuple[tuple[str, str], ...] | None = None,
    shallow: bool = False,
    first_introductions: tuple[sweep.CommitInfo, ...] | None = None,
    second_introductions: tuple[sweep.CommitInfo, ...] | None = None,
    extra_files: dict[tuple[str, str], str] | None = None,
    failing_introductions_for: str | None = None,
):
    """Build a two-path collision reader with configurable evidence."""
    first_path = "docs/adrs/adr-0084-alpha.md"
    second_path = "docs/adrs/adr-0084-beta.md"
    first_commit = "1111111111111111111111111111111111111111"
    second_commit = "2222222222222222222222222222222222222222"
    first_intro = commit_info(first_commit, first_author_date)
    second_intro = commit_info(second_commit, second_author_date)
    if ancestry is None:
        ancestry = ((first_commit, second_commit),)
    first_values = (
        (first_intro,) if first_introductions is None else first_introductions
    )
    second_values = (
        (second_intro,)
        if second_introductions is None
        else second_introductions
    )
    files = {
        ("a1", first_path): "# ADR 0084: Alpha\n",
        (first_commit, first_path): "# ADR 0084: Alpha\n",
        (second_commit, second_path): "# ADR 0084: Beta\n",
    }
    files.update(extra_files or {})
    return make_fake_reader(
        root,
        refs={
            "refs/heads/first": "a1",
            "refs/heads/second": "b1",
        },
        trees={"a1": (first_path,), "b1": (second_path,)},
        introductions={
            ("a1", first_path): first_values,
            ("b1", second_path): second_values,
        },
        ancestry=ancestry,
        shallow=shallow,
        files=files,
        fail_introductions_for=failing_introductions_for,
    )


def test_distinct_paths_sharing_a_serial_are_a_collision(
    tmp_path: Path,
) -> None:
    """Two distinct ADR paths on one serial collide and name a later claimant."""
    report = sweep.sweep(_collision_reader(tmp_path))

    assert len(report.collisions) == 1
    collision = report.collisions[0]
    assert collision.serial == 84
    assert [evidence.adr.path for evidence in collision.paths] == [
        "docs/adrs/adr-0084-alpha.md",
        "docs/adrs/adr-0084-beta.md",
    ]
    assert collision.tie_break.retain == "docs/adrs/adr-0084-alpha.md"
    assert collision.tie_break.renumber == (
        "docs/adrs/adr-0084-beta.md",
    )
    assert report.exit_code == sweep.EXIT_COLLISION


def test_ancestor_order_overrides_author_dates(tmp_path: Path) -> None:
    """An ancestor introduction commit wins even with a later author date."""
    reader = _collision_reader(
        tmp_path,
        first_author_date="2026-11-25T00:00:00+00:00",
        second_author_date="2026-11-20T00:00:00+00:00",
        ancestry=(
            (
                "1111111111111111111111111111111111111111",
                "2222222222222222222222222222222222222222",
            ),
        ),
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.retain == "docs/adrs/adr-0084-alpha.md"
    assert "is an ancestor of" in " ".join(collision.tie_break.reasons)


def test_incomparable_histories_are_unresolved(tmp_path: Path) -> None:
    """Incomparable histories need PR or stack evidence, so they stay unresolved."""
    report = sweep.sweep(_collision_reader(tmp_path, ancestry=()))

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    reasons = " ".join(collision.tie_break.reasons)
    assert "incomparable" in reasons
    assert "PR" in reasons or "stack" in reasons


def test_equal_author_dates_do_not_decide_incomparable_histories(
    tmp_path: Path,
) -> None:
    """Equal timestamps are evidence only, not a tie-break decision."""
    reader = _collision_reader(
        tmp_path,
        first_author_date="2026-11-20T00:00:00+00:00",
        second_author_date="2026-11-20T00:00:00+00:00",
        ancestry=(),
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert "incomparable" in " ".join(collision.tie_break.reasons)
    assert report.exit_code == sweep.EXIT_COLLISION
    assert "tie-break: unresolved" in sweep.format_report(report)


def test_same_introduction_commit_uses_alphabetical_title_order(
    tmp_path: Path,
) -> None:
    """ADRs introduced together are ordered by title, not path order."""
    first_path = "docs/adrs/adr-0084-alpha.md"
    second_path = "docs/adrs/adr-0084-beta.md"
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: (first_path, second_path)},
        introductions={
            (commit, first_path): (intro,),
            (commit, second_path): (intro,),
        },
        files={
            (commit, first_path): "# ADR 0084: Zebra\n",
            (commit, second_path): "# ADR 0084: Apple\n",
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.retain == second_path
    assert collision.tie_break.renumber == (first_path,)
    assert "sorts before" in " ".join(collision.tie_break.reasons)


def test_same_commit_empty_title_is_ambiguous(tmp_path: Path) -> None:
    """An ADR prefix with an empty title cannot win a same-commit tie-break."""
    first_path = "docs/adrs/adr-0084-alpha.md"
    second_path = "docs/adrs/adr-0084-beta.md"
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: (first_path, second_path)},
        introductions={
            (commit, first_path): (intro,),
            (commit, second_path): (intro,),
        },
        files={
            (commit, first_path): "# ADR 0084:\n",
            (commit, second_path): "# ADR 0084: Beta\n",
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert report.exit_code == sweep.EXIT_COLLISION


def test_same_commit_closing_hashes_leave_the_tie_unresolved(
    tmp_path: Path,
) -> None:
    """A closing hash sequence does not make one identical title sort first."""
    first_path = "docs/adrs/adr-0084-alpha.md"
    second_path = "docs/adrs/adr-0084-beta.md"
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: (first_path, second_path)},
        introductions={
            (commit, first_path): (intro,),
            (commit, second_path): (intro,),
        },
        files={
            (commit, first_path): "# ADR 0084: Alpha ###\n",
            (commit, second_path): "# ADR 0084: Alpha\n",
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None


def test_same_commit_prefix_emphasis_still_orders_titles(
    tmp_path: Path,
) -> None:
    """Emphasis around the prefix and title does not sort the title first."""
    alpha_path = "docs/adrs/adr-0084-alpha.md"
    zulu_path = "docs/adrs/adr-0084-zulu.md"
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: (alpha_path, zulu_path)},
        introductions={
            (commit, alpha_path): (intro,),
            (commit, zulu_path): (intro,),
        },
        files={
            (commit, alpha_path): "# ADR 0084: Alpha\n",
            (commit, zulu_path): (
                "# **Architectural decision record (ADR) 0084:** **Zulu**\n"
            ),
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.retain == alpha_path
    assert collision.tie_break.renumber == (zulu_path,)


def test_same_commit_inline_emphasis_orders_by_the_rendered_title(
    tmp_path: Path,
) -> None:
    """An inline emphasis span does not change where its title sorts."""
    alpha_path = "docs/adrs/adr-0084-alpha.md"
    zulu_path = "docs/adrs/adr-0084-zulu.md"
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: (alpha_path, zulu_path)},
        introductions={
            (commit, alpha_path): (intro,),
            (commit, zulu_path): (intro,),
        },
        files={
            (commit, alpha_path): "# ADR 0084: Zulu Beta\n",
            (commit, zulu_path): "# ADR 0084: **Zulu** and more\n",
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.retain == zulu_path
    assert collision.tie_break.renumber == (alpha_path,)


def test_same_commit_code_span_title_keeps_literal_markers(
    tmp_path: Path,
) -> None:
    """Markers inside a code span are comparison text, not decoration."""
    alpha_path = "docs/adrs/adr-0084-alpha.md"
    zulu_path = "docs/adrs/adr-0084-zulu.md"
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: (alpha_path, zulu_path)},
        introductions={
            (commit, alpha_path): (intro,),
            (commit, zulu_path): (intro,),
        },
        files={
            (commit, alpha_path): "# ADR 0084: Alpha\n",
            (commit, zulu_path): "# ADR 0084: `**Zulu**` and more\n",
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.retain == zulu_path
    assert collision.tie_break.renumber == (alpha_path,)


def test_same_commit_code_formatted_prefix_is_recognized(
    tmp_path: Path,
) -> None:
    """A code-formatted ADR prefix leaves the following text as the title."""
    beta_path = "docs/adrs/adr-0084-beta.md"
    zulu_path = "docs/adrs/adr-0084-zulu.md"
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: (beta_path, zulu_path)},
        introductions={
            (commit, beta_path): (intro,),
            (commit, zulu_path): (intro,),
        },
        files={
            (commit, beta_path): "# ADR 0084: Beta\n",
            (commit, zulu_path): "# `ADR 0084:` Zulu\n",
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.retain == beta_path
    assert collision.tie_break.renumber == (zulu_path,)


def test_three_or_more_paths_are_unresolved(tmp_path: Path) -> None:
    """Three claimants require the maintainers to choose the retained document."""
    paths = (
        "docs/adrs/adr-0084-alpha.md",
        "docs/adrs/adr-0084-beta.md",
        "docs/adrs/adr-0084-gamma.md",
    )
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: paths},
        introductions={(commit, path): (intro,) for path in paths},
        files={
            (commit, path): f"# ADR 0084: {path[-9:-3]}\n" for path in paths
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert "three or more" in " ".join(collision.tie_break.reasons)


def test_three_paths_with_an_indeterminate_claimant_explain_both_reasons(
    tmp_path: Path,
) -> None:
    """Evidence gaps do not hide the maintainer choice required for three paths."""
    paths = (
        "docs/adrs/adr-0084-alpha.md",
        "docs/adrs/adr-0084-beta.md",
        "docs/adrs/adr-0084-gamma.md",
    )
    tip = "3" * 40
    first_alpha = "1" * 40
    second_alpha = "2" * 40
    single = commit_info(tip, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": tip},
        trees={tip: paths},
        introductions={
            (tip, paths[0]): (
                commit_info(first_alpha, "2026-11-19T00:00:00+00:00"),
                commit_info(second_alpha, "2026-11-20T00:00:00+00:00"),
            ),
            (tip, paths[1]): (single,),
            (tip, paths[2]): (single,),
        },
    )
    report = sweep.sweep(reader)

    reasons = " ".join(report.collisions[0].tie_break.reasons)
    assert "multiple introduction commits" in reasons
    assert "three or more" in reasons


def test_same_commit_missing_heading_is_ambiguous(tmp_path: Path) -> None:
    """One path without a level-one heading cannot win a title tie-break."""
    first_path = "docs/adrs/adr-0084-alpha.md"
    second_path = "docs/adrs/adr-0084-beta.md"
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: (first_path, second_path)},
        introductions={
            (commit, first_path): (intro,),
            (commit, second_path): (intro,),
        },
        files={
            (commit, first_path): "# ADR 0084: Alpha\n",
            (commit, second_path): "No heading.\n",
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert "no level-one title heading" in " ".join(
        collision.tie_break.reasons
    )
    assert report.exit_code == sweep.EXIT_COLLISION


def test_same_commit_equal_titles_are_ambiguous(tmp_path: Path) -> None:
    """Equal same-commit titles cannot be ordered by the title tie-break."""
    first_path = "docs/adrs/adr-0084-alpha.md"
    second_path = "docs/adrs/adr-0084-beta.md"
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: (first_path, second_path)},
        introductions={
            (commit, first_path): (intro,),
            (commit, second_path): (intro,),
        },
        files={
            (commit, first_path): "# ADR 0084: Same title\n",
            (commit, second_path): "# ADR 0084: Same title\n",
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert "same title" in " ".join(collision.tie_break.reasons)
    assert report.exit_code == sweep.EXIT_COLLISION


def test_multiple_introductions_are_ambiguous(tmp_path: Path) -> None:
    """A path with more than one visible addition cannot be ordered safely."""
    duplicate = commit_info(
        "4444444444444444444444444444444444444444",
        "2026-11-19T00:00:00+00:00",
    )
    first_introductions = (
        commit_info(
            "1111111111111111111111111111111111111111",
            "2026-11-20T00:00:00+00:00",
        ),
        duplicate,
    )
    reader = _collision_reader(
        tmp_path,
        first_introductions=first_introductions,
        extra_files={
            (duplicate.commit, "docs/adrs/adr-0084-alpha.md"): (
                "# ADR 0084: Alpha\n"
            )
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert "multiple introduction commits" in " ".join(
        collision.tie_break.reasons
    )
    assert report.exit_code == sweep.EXIT_COLLISION


def test_missing_introduction_is_ambiguous(tmp_path: Path) -> None:
    """A path with no visible addition is reported rather than guessed."""
    reader = _collision_reader(tmp_path, first_introductions=())
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert "no introduction commit is visible" in " ".join(
        collision.tie_break.reasons
    )
    assert report.exit_code == sweep.EXIT_COLLISION


def test_shallow_history_reports_unresolved_tie_break(tmp_path: Path) -> None:
    """A shallow clone still inventories serials but does not guess their order."""
    report = sweep.sweep(_collision_reader(tmp_path, shallow=True))

    assert report.shallow is True
    assert any("shallow" in warning for warning in report.warnings)
    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert report.exit_code == sweep.EXIT_COLLISION
    assert "history: shallow" in sweep.format_report(report)


def test_detached_head_is_included_in_the_inventory(tmp_path: Path) -> None:
    """A detached HEAD contributes its ADR even when no branch holds it."""
    path = "docs/adrs/adr-0007-detached.md"
    reader = make_fake_reader(
        tmp_path,
        refs={},
        trees={"c1": (path,)},
        detached_head="c1",
    )
    report = sweep.sweep(reader)

    assert len(report.serials) == 1
    assert report.serials[0].holders[0].refs == ("HEAD",)
    assert report.ref_count == 1
    assert "refs scanned: 1" in sweep.format_report(report)
    assert "detached HEAD: yes" in sweep.format_report(report)


def test_evidence_failure_makes_the_report_incomplete(tmp_path: Path) -> None:
    """A failed evidence command is an incomplete scan, not a clean result."""
    reader = _collision_reader(
        tmp_path, failing_introductions_for="docs/adrs/adr-0084-beta.md"
    )
    report = sweep.sweep(reader)

    assert report.errors
    assert report.exit_code == sweep.EXIT_ERROR
    assert "errors:" in sweep.format_report(report)