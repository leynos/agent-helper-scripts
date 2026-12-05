"""Property tests for the ADR serial namespace sweep's ordering rules.

The example tests beside this file pin the published cases. These properties
state the invariants for generated histories and namespaces: the tie-break
returns a total order or an explicit ambiguity independently of input order,
ancestry overrides author dates, serials parse and report numerically, and
only distinct paths sharing a serial count as collisions.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import itertools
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


def _outcome(
    tie_break: sweep.TieBreak,
) -> tuple[bool, str | None, tuple[str, ...]]:
    """Reduce a tie-break to its comparable result shape.

    A resolved result keeps the complete renumber order, so an incorrect order
    among the remaining claimants fails the comparison. An ambiguous result
    keeps the actual retain value and a sorted claimant tuple, so naming a
    claimant or duplicating one cannot hide behind set equality.
    """
    if tie_break.ambiguous:
        return (
            True,
            tie_break.retain,
            tuple(sorted(tie_break.renumber)),
        )
    return (False, tie_break.retain, tuple(tie_break.renumber))


def _transitive_closure(
    count: int, edges: set[tuple[int, int]]
) -> dict[int, set[int]]:
    """Return the transitive closure of a generated acyclic edge set."""
    reach = {index: set() for index in range(count)}
    for first, second in edges:
        reach[first].add(second)
    changed = True
    while changed:
        changed = False
        for first in range(count):
            for second in list(reach[first]):
                for third in reach[second]:
                    if third not in reach[first]:
                        reach[first].add(third)
                        changed = True
    return reach


def _pairwise_outcome(
    evidence: tuple[sweep.PathEvidence, ...],
    ancestry: set[tuple[str, str]],
) -> tuple[bool, str | None, tuple[str, ...]]:
    """Return the expected tie-break from an independent pairwise oracle."""
    paths = [item.adr.path for item in evidence]
    wins = {path: 0 for path in paths}
    for first in range(len(evidence)):
        for second in range(first + 1, len(evidence)):
            left = evidence[first]
            right = evidence[second]
            left_intro = left.introductions[0]
            right_intro = right.introductions[0]
            if (left_intro.commit, right_intro.commit) in ancestry:
                winner = left
            elif (right_intro.commit, left_intro.commit) in ancestry:
                winner = right
            elif left_intro.author_datetime < right_intro.author_datetime:
                winner = left
            elif right_intro.author_datetime < left_intro.author_datetime:
                winner = right
            else:
                return (True, None, tuple(sorted(paths)))
            wins[winner.adr.path] += 1
    counts = sorted(wins.values(), reverse=True)
    if counts != list(range(len(evidence) - 1, -1, -1)):
        return (True, None, tuple(sorted(paths)))
    order = sorted(paths, key=lambda path: wins[path], reverse=True)
    return (False, order[0], tuple(order[1:]))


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


def test_a_mixed_ancestry_cycle_is_ambiguous() -> None:
    """Ancestry and author-date decisions that form a cycle stay unresolved."""
    evidence = (
        _evidence(0, 84, "alpha", "Alpha", 3),
        _evidence(1, 84, "beta", "Beta", 1),
        _evidence(2, 84, "gamma", "Gamma", 2),
    )
    commits = [item.introductions[0].commit for item in evidence]
    reader = FakeReader(ROOT, ancestry={(commits[0], commits[1])})

    tie_break, errors = decide_tie_break(reader, evidence, shallow=False)

    assert not errors
    assert tie_break.ambiguous is True
    assert tie_break.retain is None


@SETTINGS
@given(data=st.data())
def test_mixed_ancestry_graphs_match_the_pairwise_oracle(
    data: st.DataObject,
) -> None:
    """Generated acyclic graphs agree with an independent pairwise oracle."""
    count = data.draw(st.integers(min_value=2, max_value=4), label="count")
    order = data.draw(st.permutations(range(count)), label="rank order")
    rank = {node: index for index, node in enumerate(order)}
    valid_pairs = [
        (first, second)
        for first in range(count)
        for second in range(count)
        if rank[first] < rank[second]
    ]
    selected = data.draw(
        st.lists(
            st.booleans(),
            min_size=len(valid_pairs),
            max_size=len(valid_pairs),
        ),
        label="edges",
    )
    edges = {
        pair for pair, chosen in zip(valid_pairs, selected, strict=True) if chosen
    }
    reach = _transitive_closure(count, edges)
    commits = [f"{index:040x}" for index in range(count)]
    ancestry = {
        (commits[first], commits[second])
        for first in range(count)
        for second in reach[first]
    }
    dates = data.draw(
        st.lists(
            st.integers(min_value=0, max_value=5),
            min_size=count,
            max_size=count,
        ),
        label="dates",
    )
    titles = data.draw(
        st.lists(
            st.text(min_size=1, max_size=8),
            min_size=count,
            max_size=count,
        ),
        label="titles",
    )
    evidence = tuple(
        _evidence(index, 84, f"slug-{index}", titles[index], dates[index])
        for index in range(count)
    )
    reader = FakeReader(ROOT, ancestry=ancestry)
    expected = _pairwise_outcome(evidence, ancestry)

    for permutation in itertools.permutations(evidence):
        tie_break, errors = decide_tie_break(
            reader, permutation, shallow=False
        )
        assert not errors
        assert _outcome(tie_break) == expected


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