"""Property tests for the ADR serial namespace sweep's ordering rules.

The example tests beside this file pin the published cases. These properties
state the invariants for generated histories and namespaces: the tie-break
returns a total order or an explicit ambiguity independently of input order,
ancestry overrides author dates, serials parse and report numerically, and
only distinct paths sharing a serial count as collisions.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from adr_serial_sweep_fake_support import FakeReader, sweep
from adr_serial_sweep_order import decide_tie_break

#: The fake reader performs no I/O, so the root only labels the report.
ROOT = Path("/tmp/adr-serial-sweep-properties")

SETTINGS = settings(
    deadline=None,
    max_examples=50,
    suppress_health_check=(HealthCheck.too_slow,),
)

BASE_DATE = datetime(2026, 1, 1)
SERIAL = st.integers(min_value=0, max_value=9999)
SLUG = st.from_regex(r"[a-z0-9]+(?:-[a-z0-9]+)*", fullmatch=True)


def _path(serial: int, slug: str) -> str:
    """Return the canonical path for a serial and slug."""
    return f"docs/adrs/adr-{serial:04d}-{slug}.md"


def _evidence(
    index: int,
    serial: int,
    slug: str,
    title: str,
    date_offset: int,
) -> sweep.PathEvidence:
    """Build one path's evidence for a generated tie-break case."""
    commit = f"{index:040x}"
    ref = f"refs/heads/b{index}"
    moment = BASE_DATE + timedelta(days=date_offset)
    return sweep.PathEvidence(
        adr=sweep.AdrPath(serial=serial, path=_path(serial, slug), slug=slug),
        refs=(ref,),
        introductions=(
            sweep.IntroductionEvidence(
                commit=commit,
                author_datetime=moment,
                committer_datetime=moment,
                refs=(ref,),
            ),
        ),
        title=title,
    )


def _outcome(tie_break: sweep.TieBreak) -> tuple[bool, str | None, frozenset[str]]:
    """Reduce a tie-break to the order-independent result shape."""
    return (
        tie_break.ambiguous,
        tie_break.retain,
        frozenset(tie_break.renumber),
    )


@SETTINGS
@given(
    slugs=st.lists(SLUG, min_size=2, max_size=4, unique=True),
    ranks=st.lists(
        st.integers(min_value=0, max_value=100),
        min_size=2,
        max_size=4,
        unique=True,
    ),
    dates=st.lists(
        st.integers(min_value=0, max_value=20),
        min_size=2,
        max_size=4,
    ),
    titles=st.lists(
        st.text(min_size=1, max_size=12),
        min_size=2,
        max_size=4,
    ),
)
def test_ancestry_chain_yields_the_same_total_order_in_any_input_order(
    slugs: list[str],
    ranks: list[int],
    dates: list[int],
    titles: list[str],
) -> None:
    """A total ancestry chain retains the earliest rank regardless of input order."""
    count = min(len(slugs), len(ranks), len(dates), len(titles))
    if count < 2:
        return
    paths = slugs[:count]
    evidence = tuple(
        _evidence(index, 84, paths[index], titles[index], dates[index])
        for index in range(count)
    )
    commits = [item.introductions[0].commit for item in evidence]
    ancestry = {
        (commits[first], commits[second])
        for first in range(count)
        for second in range(count)
        if ranks[first] < ranks[second]
    }
    reader = FakeReader(ROOT, ancestry=ancestry)

    first, first_errors = decide_tie_break(reader, evidence, shallow=False)
    reversed_result, reversed_errors = decide_tie_break(
        reader, tuple(reversed(evidence)), shallow=False
    )

    assert not first_errors
    assert not reversed_errors
    assert first.ambiguous is False
    expected = evidence[min(range(count), key=lambda index: ranks[index])]
    assert first.retain == expected.adr.path
    assert set(first.renumber) == {
        item.adr.path for item in evidence if item.adr.path != expected.adr.path
    }
    assert _outcome(first) == _outcome(reversed_result)


@SETTINGS
@given(
    slugs=st.lists(SLUG, min_size=2, max_size=4, unique=True),
    dates=st.lists(
        st.integers(min_value=0, max_value=5),
        min_size=2,
        max_size=4,
    ),
    titles=st.lists(
        st.text(min_size=1, max_size=12),
        min_size=2,
        max_size=4,
    ),
)
def test_incomparable_histories_are_totally_ordered_or_ambiguous(
    slugs: list[str],
    dates: list[int],
    titles: list[str],
) -> None:
    """Without ancestry, the result is either a total order or unresolved."""
    count = min(len(slugs), len(dates), len(titles))
    if count < 2:
        return
    evidence = tuple(
        _evidence(index, 84, slugs[index], titles[index], dates[index])
        for index in range(count)
    )
    reader = FakeReader(ROOT)

    first, errors = decide_tie_break(reader, evidence, shallow=False)
    reversed_result, reversed_errors = decide_tie_break(
        reader, tuple(reversed(evidence)), shallow=False
    )

    assert not errors
    assert not reversed_errors
    if first.ambiguous:
        assert first.retain is None
        assert set(first.renumber) == {item.adr.path for item in evidence}
    else:
        assert first.retain is not None
        assert set(first.renumber) == {
            item.adr.path
            for item in evidence
            if item.adr.path != first.retain
        }
    assert _outcome(first) == _outcome(reversed_result)


@SETTINGS
@given(
    entries=st.lists(
        st.tuples(SERIAL, SLUG),
        min_size=0,
        max_size=6,
    )
)
def test_serials_parse_and_report_in_numeric_order(
    entries: list[tuple[int, str]],
) -> None:
    """Generated serials parse to their integers and report numerically."""
    by_serial: dict[int, str] = {}
    for serial, slug in entries:
        by_serial.setdefault(serial, slug)
    paths = tuple(_path(serial, slug) for serial, slug in by_serial.items())
    reader = FakeReader(
        ROOT,
        tips=(("refs/heads/main", "c0"),),
        trees={"c0": paths},
    )

    report = sweep.sweep(reader)

    assert [entry.serial for entry in report.serials] == sorted(by_serial)
    for path in paths:
        parsed = sweep.parse_adr_path(path)
        assert parsed is not None
        assert parsed.serial == int(path.split("-")[1])
    rendered = sweep.format_report(report)
    positions = [
        rendered.index(f"  {serial:04d}  {_path(serial, by_serial[serial])}")
        for serial in sorted(by_serial)
    ]
    assert positions == sorted(positions)


@SETTINGS
@given(slugs=st.lists(SLUG, min_size=1, max_size=3, unique=True))
def test_collisions_join_only_distinct_paths(slugs: list[str]) -> None:
    """Inheritance by several refs never turns one path into a collision."""
    if not slugs:
        return
    paths = tuple(_path(84, slug) for slug in slugs)
    refs: dict[str, str] = {
        f"refs/heads/b{index}": f"{index:040x}"
        for index in range(len(paths))
    }
    refs["refs/heads/inherited"] = f"{0:040x}"
    trees = {
        f"{index:040x}": (path,) for index, path in enumerate(paths)
    }
    introductions = {}
    files = {}
    for index, path in enumerate(paths):
        moment = BASE_DATE + timedelta(days=index)
        introductions[(f"{index:040x}", path)] = (
            sweep.CommitInfo(
                commit=f"{index:040x}",
                author_datetime=moment,
                committer_datetime=moment,
            ),
        )
        files[(f"{index:040x}", path)] = f"# ADR 0084: {slugs[index]}\n"
    reader = FakeReader(
        ROOT,
        tips=tuple(refs.items()),
        trees=trees,
        introductions=introductions,
        files=files,
    )

    report = sweep.sweep(reader)

    assert len(report.serials) == 1
    entry = report.serials[0]
    assert entry.is_collision is (len(paths) > 1)
    assert len(entry.holders) == len(paths)
    inherited_holder = next(
        holder
        for holder in entry.holders
        if "refs/heads/inherited" in holder.refs
    )
    assert inherited_holder.refs == (
        "refs/heads/b0",
        "refs/heads/inherited",
    )
    expected = sweep.EXIT_COLLISION if len(paths) > 1 else sweep.EXIT_CLEAN
    assert report.exit_code == expected