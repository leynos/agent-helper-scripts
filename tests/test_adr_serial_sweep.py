"""Unit tests for the ADR serial namespace sweep's pure logic.

The tests exercise canonical path parsing and title extraction from
`adr_serial_sweep_model`, and the introduction evidence and tie-break in
`adr_serial_sweep_order`, through the in-memory `GitReader` fixtures in
`adr_serial_sweep_fake_support`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import pytest

from adr_serial_sweep_fake_support import (
    FakeReader,
    commit_info,
    make_fake_reader,
    sweep,
)
from adr_serial_sweep_model import TieBreakReasonDetail


class SameCommitCase(Protocol):
    """Builder returned by the same-commit fixture."""

    def __call__(
        self,
        first_heading: str,
        second_heading: str,
        *,
        first_name: str = ...,
        second_name: str = ...,
        omit_first_file: bool = ...,
        omit_second_file: bool = ...,
    ) -> tuple[FakeReader, str, str]:
        """Build a reader and the two canonical ADR paths."""
        ...


def _reason_codes(
    reasons: tuple[TieBreakReasonDetail, ...],
) -> tuple[sweep.TieBreakReason, ...]:
    """Return the structured codes carried by a tie-break result."""
    return tuple(reason.code for reason in reasons)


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
    "docs/adrs/adr-0001-example.md\n",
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
        ("# ADR 0084: **Zulu**", "Zulu"),
        ("# ADR 0084: `Alpha`", "Alpha"),
        ("# ADR 0084: **Zulu** and more", "Zulu and more"),
        ("# ADR 0084: Zulu **Beta**", "Zulu Beta"),
        ("# ADR 0084: `code` and **bold**", "code and bold"),
        ("# ADR 0084: `**Zulu**` and more", "**Zulu** and more"),
        ("# `ADR 0084:` Zulu", "Zulu"),
        ("# `ADR 0084: Zulu`", "Zulu"),
        ("# **`ADR 0084:`** Zulu", "Zulu"),
        ("# ADR 0084: snake_case_title", "snake_case_title"),
        (
            "# **Architectural decision record (ADR) 0084: Zulu**",
            "Zulu",
        ),
        ("# ADR 0084: __Zulu__", "Zulu"),
        ("# ADR 0084: Zulu*_`", "Zulu"),
        ("# ADR 0084: Zulu * Beta", "Zulu * Beta"),
        ("# *_ADR 0084:_* Zulu", "Zulu"),
        ("# ADR 0084:", "fallback"),
        ("# ADR 0084: ###", "fallback"),
    ),
)
def test_headings_expose_a_title_or_fall_back(
    heading: str, expected: str
) -> None:
    """Markdown decoration is removed and an absent title uses the fallback."""
    assert (
        sweep.extract_adr_title(heading + "\n", fallback="fallback") == expected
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
    assert report.status is sweep.SweepStatus.CLEAN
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
    assert report.status is sweep.SweepStatus.CLEAN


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
    failing_ancestry_for: tuple[str, str] | None = None,
) -> FakeReader:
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
        fail_ancestry_for=failing_ancestry_for,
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
    assert report.status is sweep.SweepStatus.COLLISION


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
    assert sweep.TieBreakReason.ANCESTOR_ORDER in _reason_codes(
        collision.tie_break.reasons
    )


def test_incomparable_histories_are_unresolved(tmp_path: Path) -> None:
    """Incomparable histories need PR or stack evidence, so they stay unresolved."""
    report = sweep.sweep(_collision_reader(tmp_path, ancestry=()))

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert sweep.TieBreakReason.INCOMPARABLE_COMMITS in _reason_codes(
        collision.tie_break.reasons
    )


def test_mutual_ancestry_is_unresolved(tmp_path: Path) -> None:
    """Two distinct commits cannot each be the other's ancestor."""
    first_commit = "1111111111111111111111111111111111111111"
    second_commit = "2222222222222222222222222222222222222222"
    reader = _collision_reader(
        tmp_path,
        ancestry=(
            (first_commit, second_commit),
            (second_commit, first_commit),
        ),
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert sweep.TieBreakReason.MUTUAL_ANCESTRY in _reason_codes(
        collision.tie_break.reasons
    )
    rendered = sweep.format_report(report)
    assert (
        "each introduction commit is an ancestor of the other" in rendered
    )
    assert report.status is sweep.SweepStatus.COLLISION


def test_ancestry_lookup_failure_is_recorded_as_incomplete(
    tmp_path: Path,
) -> None:
    """A failed ancestry probe is diagnosed, not treated as incomparable."""
    first_commit = "1111111111111111111111111111111111111111"
    second_commit = "2222222222222222222222222222222222222222"
    reader = _collision_reader(
        tmp_path,
        failing_ancestry_for=(first_commit, second_commit),
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert sweep.TieBreakReason.COMPARISON_ERROR in _reason_codes(
        collision.tie_break.reasons
    )
    failure = (
        "git merge-base --is-ancestor "
        f"{first_commit} {second_commit} failed with status 128"
    )
    assert failure in report.errors
    assert report.status is sweep.SweepStatus.INCOMPLETE
    rendered = sweep.format_report(report)
    assert "cannot compare introduction commits" in rendered
    assert failure in rendered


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
    assert sweep.TieBreakReason.INCOMPARABLE_COMMITS in _reason_codes(
        collision.tie_break.reasons
    )
    assert report.status is sweep.SweepStatus.COLLISION
    assert "tie-break: unresolved" in sweep.format_report(report)


@pytest.fixture
def same_commit_case(tmp_path: Path) -> SameCommitCase:
    """Return a builder for a two-path same-commit collision."""

    def build(
        first_heading: str,
        second_heading: str,
        *,
        first_name: str = "alpha",
        second_name: str = "beta",
        omit_first_file: bool = False,
        omit_second_file: bool = False,
    ) -> tuple[FakeReader, str, str]:
        """Build a reader and the two canonical ADR paths.

        Parameters
        ----------
        first_heading
            Level-one heading for the first path.
        second_heading
            Level-one heading for the second path.
        first_name
            Slug used for the first path.
        second_name
            Slug used for the second path.
        omit_first_file
            Leave the first path out of the file mapping.
        omit_second_file
            Leave the second path out of the file mapping.

        Returns
        -------
        tuple
            The reader, first path, and second path.
        """
        commit = "3" * 40
        intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
        first_path = f"docs/adrs/adr-0084-{first_name}.md"
        second_path = f"docs/adrs/adr-0084-{second_name}.md"
        files = {}
        if not omit_first_file:
            files[(commit, first_path)] = first_heading + "\n"
        if not omit_second_file:
            files[(commit, second_path)] = second_heading + "\n"
        reader = make_fake_reader(
            tmp_path,
            refs={"refs/heads/main": commit},
            trees={commit: (first_path, second_path)},
            introductions={
                (commit, first_path): (intro,),
                (commit, second_path): (intro,),
            },
            files=files,
        )
        return reader, first_path, second_path

    return build


@pytest.mark.parametrize(
    (
        "first_name",
        "first_heading",
        "second_name",
        "second_heading",
        "retain_second",
    ),
    (
        ("alpha", "# ADR 0084: Zebra", "beta", "# ADR 0084: Apple", True),
        (
            "alpha",
            "# ADR 0084: Alpha",
            "zulu",
            "# **Architectural decision record (ADR) 0084:** **Zulu**",
            False,
        ),
        (
            "alpha",
            "# ADR 0084: Zulu Beta",
            "zulu",
            "# ADR 0084: **Zulu** and more",
            True,
        ),
        (
            "alpha",
            "# ADR 0084: Alpha",
            "zulu",
            "# ADR 0084: `**Zulu**` and more",
            True,
        ),
        (
            "beta",
            "# ADR 0084: Beta",
            "zulu",
            "# `ADR 0084:` Zulu",
            False,
        ),
        (
            "beta",
            "# ADR 0084: Beta",
            "zulu",
            "# `ADR 0084: Zulu`",
            False,
        ),
        (
            "beta",
            "# ADR 0084: Beta",
            "zulu",
            "# **`ADR 0084:`** Zulu",
            False,
        ),
    ),
    ids=(
        "alphabetical",
        "prefix-emphasis",
        "inline-emphasis",
        "code-span-title",
        "code-formatted-prefix",
        "complete-code-span",
        "emphasis-wrapped-code-prefix",
    ),
)
def test_same_commit_titles_order(
    same_commit_case: SameCommitCase,
    first_name: str,
    first_heading: str,
    second_name: str,
    second_heading: str,
    retain_second: bool,
) -> None:
    """Same-commit titles use the rendered heading text for ordering."""
    reader, first_path, second_path = same_commit_case(
        first_heading,
        second_heading,
        first_name=first_name,
        second_name=second_name,
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    if retain_second:
        assert collision.tie_break.retain == second_path
        assert collision.tie_break.renumber == (first_path,)
    else:
        assert collision.tie_break.retain == first_path
        assert collision.tie_break.renumber == (second_path,)
    order_reason = next(
        reason
        for reason in collision.tie_break.reasons
        if reason.code is sweep.TieBreakReason.SAME_COMMIT_TITLE_ORDER
    )
    assert (
        f"both paths were introduced in {order_reason.commits[0]}; "
        f"title {order_reason.titles[0]!r} sorts before "
        f"{order_reason.titles[1]!r}"
    ) in sweep.format_report(report)


def test_same_commit_empty_title_is_ambiguous(
    same_commit_case: SameCommitCase,
) -> None:
    """An ADR prefix with an empty title cannot win a same-commit tie-break."""
    reader, _first_path, _second_path = same_commit_case(
        "# ADR 0084:", "# ADR 0084: Beta"
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert report.status is sweep.SweepStatus.COLLISION


def test_same_commit_closing_hashes_leave_the_tie_unresolved(
    same_commit_case: SameCommitCase,
) -> None:
    """A closing hash sequence does not make one identical title sort first."""
    reader, _first_path, _second_path = same_commit_case(
        "# ADR 0084: Alpha ###", "# ADR 0084: Alpha"
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None


def test_same_commit_missing_heading_is_ambiguous(
    same_commit_case: SameCommitCase,
) -> None:
    """One path without a level-one heading cannot win a title tie-break."""
    reader, _first_path, _second_path = same_commit_case(
        "# ADR 0084: Alpha", "No heading."
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert sweep.TieBreakReason.SAME_COMMIT_TITLE_MISSING in _reason_codes(
        collision.tie_break.reasons
    )
    assert report.status is sweep.SweepStatus.COLLISION
    assert (
        "one or both paths have no level-one title heading; "
        "the title tie-break cannot order them"
    ) in sweep.format_report(report)


def test_same_commit_equal_titles_are_ambiguous(
    same_commit_case: SameCommitCase,
) -> None:
    """Equal same-commit titles cannot be ordered by the title tie-break."""
    reader, _first_path, _second_path = same_commit_case(
        "# ADR 0084: Same title", "# ADR 0084: Same title"
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert sweep.TieBreakReason.SAME_COMMIT_TITLE_DUPLICATE in _reason_codes(
        collision.tie_break.reasons
    )
    assert report.status is sweep.SweepStatus.COLLISION
    duplicate_reason = next(
        reason
        for reason in collision.tie_break.reasons
        if reason.code is sweep.TieBreakReason.SAME_COMMIT_TITLE_DUPLICATE
    )
    assert (
        f"both paths were introduced in {duplicate_reason.commits[0]} "
        f"with the same title {duplicate_reason.titles[0]!r}; the title "
        "tie-break cannot order them"
    ) in sweep.format_report(report)


@pytest.mark.parametrize(
    ("omit_first", "omit_second", "failing_index"),
    (
        (True, False, 0),
        (False, True, 1),
    ),
    ids=("first-path", "second-path"),
)
def test_same_commit_title_read_failure_names_the_failing_path(
    same_commit_case: SameCommitCase,
    omit_first: bool,
    omit_second: bool,
    failing_index: int,
) -> None:
    """A same-commit title read failure identifies the unreadable path."""
    reader, first_path, second_path = same_commit_case(
        "# ADR 0084: Alpha",
        "# ADR 0084: Beta",
        omit_first_file=omit_first,
        omit_second_file=omit_second,
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    errors = [
        reason
        for reason in collision.tie_break.reasons
        if reason.code is sweep.TieBreakReason.SAME_COMMIT_TITLE_ERROR
    ]
    assert len(errors) == 1
    failing_path = (first_path, second_path)[failing_index]
    assert errors[0].paths == (failing_path,)
    assert errors[0].failure is not None
    assert failing_path in errors[0].failure.detail
    assert "git show" in errors[0].failure.detail
    assert report.status is sweep.SweepStatus.INCOMPLETE
    assert report.errors
    rendered = sweep.format_report(report)
    title_line = next(
        line for line in rendered.splitlines() if "title: unavailable" in line
    )
    assert failing_path in title_line
    assert (
        f"cannot read the title of {failing_path}: "
        f"{errors[0].failure.detail}"
    ) in rendered


def test_three_or_more_paths_are_unresolved(tmp_path: Path) -> None:
    """Three claimants require the maintainers to choose the retained document."""
    titled_paths = (
        ("docs/adrs/adr-0084-alpha.md", "Alpha"),
        ("docs/adrs/adr-0084-beta.md", "Beta"),
        ("docs/adrs/adr-0084-gamma.md", "Gamma"),
    )
    paths = tuple(path for path, _title in titled_paths)
    commit = "3333333333333333333333333333333333333333"
    intro = commit_info(commit, "2026-11-20T00:00:00+00:00")
    reader = make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": commit},
        trees={commit: paths},
        introductions={(commit, path): (intro,) for path in paths},
        files={
            (commit, path): f"# ADR 0084: {title}\n"
            for path, title in titled_paths
        },
    )
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert collision.tie_break.retain is None
    assert (
        sweep.TieBreakReason.MAINTAINER_CHOICE
        in _reason_codes(collision.tie_break.reasons)
    )
    assert (
        "three or more ADR paths share this serial; the naming "
        "convention requires maintainers to choose the retained document"
    ) in sweep.format_report(report)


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

    codes = _reason_codes(report.collisions[0].tie_break.reasons)
    assert sweep.TieBreakReason.MULTIPLE_INTRODUCTIONS in codes
    assert sweep.TieBreakReason.MAINTAINER_CHOICE in codes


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
    assert sweep.TieBreakReason.MULTIPLE_INTRODUCTIONS in _reason_codes(
        collision.tie_break.reasons
    )
    assert report.status is sweep.SweepStatus.COLLISION


def test_missing_introduction_is_ambiguous(tmp_path: Path) -> None:
    """A path with no visible addition is reported rather than guessed."""
    reader = _collision_reader(tmp_path, first_introductions=())
    report = sweep.sweep(reader)

    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert sweep.TieBreakReason.NO_INTRODUCTION in _reason_codes(
        collision.tie_break.reasons
    )
    assert report.status is sweep.SweepStatus.COLLISION


def test_shallow_history_reports_unresolved_tie_break(tmp_path: Path) -> None:
    """A shallow clone still inventories serials but does not guess their order."""
    report = sweep.sweep(_collision_reader(tmp_path, shallow=True))

    assert report.shallow is True
    assert sweep.SweepWarning.SHALLOW_HISTORY in report.warnings
    collision = report.collisions[0]
    assert collision.tie_break.ambiguous is True
    assert sweep.TieBreakReason.SHALLOW_HISTORY in _reason_codes(
        collision.tie_break.reasons
    )
    assert report.status is sweep.SweepStatus.COLLISION
    rendered = sweep.format_report(report)
    warnings_section, _, collision_section = rendered.partition("collisions:")
    assert (
        "history is shallow; introduction evidence may be incomplete"
        in warnings_section
    )
    assert "the repository has a shallow history" in collision_section
    assert "history: shallow" in rendered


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
    assert report.status is sweep.SweepStatus.INCOMPLETE
    assert "errors:" in sweep.format_report(report)
    failing = next(
        evidence
        for evidence in report.collisions[0].paths
        if evidence.adr.path.endswith("beta.md")
    )
    assert isinstance(failing.error, sweep.SweepFailure)
    assert failing.error.operation is sweep.SweepOperation.INTRODUCTIONS
    reason = next(
        reason
        for reason in report.collisions[0].tie_break.reasons
        if reason.code is sweep.TieBreakReason.INTRODUCTION_ERROR
    )
    assert isinstance(reason.failure, sweep.SweepFailure)
