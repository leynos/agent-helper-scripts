"""Snapshot tests for the ADR serial namespace sweep's text report.

The report has several stable variants: an empty namespace, an inherited ADR,
a resolved collision, an unresolved collision, and an incomplete scan. The
snapshots pin the whole rendering, while the semantic tests beside this file
pin the decisions behind it.
"""

from __future__ import annotations

from pathlib import Path

from adr_serial_sweep_fake_support import (
    commit_info,
    make_fake_reader,
    sweep,
)

ROOT = Path("/repo")
FIRST_PATH = "docs/adrs/adr-0084-alpha.md"
SECOND_PATH = "docs/adrs/adr-0084-beta.md"
FIRST_COMMIT = "1111111111111111111111111111111111111111"
SECOND_COMMIT = "2222222222222222222222222222222222222222"


def _render(report: sweep.SweepReport) -> str:
    """Render one report for comparison with a snapshot."""
    return sweep.format_report(report)


def test_empty_namespace_report(snapshot: object) -> None:
    """An empty namespace renders its explicit empty-namespace lines."""
    report = sweep.sweep(make_fake_reader(ROOT, refs={}, trees={}))

    assert _render(report) == snapshot


def test_inherited_adr_report(snapshot: object) -> None:
    """One ADR held by several refs renders as inheritance, not a collision."""
    path = "docs/adrs/adr-0001-example.md"
    report = sweep.sweep(
        make_fake_reader(
            ROOT,
            refs={
                "refs/heads/main": "c1",
                "refs/remotes/origin/main": "c1",
                "refs/heads/feature": "c1",
            },
            trees={"c1": (path,)},
        )
    )

    assert _render(report) == snapshot


def test_resolved_collision_report(snapshot: object) -> None:
    """A collision resolved by author date renders its tie-break evidence."""
    report = sweep.sweep(
        make_fake_reader(
            ROOT,
            refs={
                "refs/heads/first": "a1",
                "refs/heads/second": "b1",
            },
            trees={"a1": (FIRST_PATH,), "b1": (SECOND_PATH,)},
            introductions={
                ("a1", FIRST_PATH): (
                    commit_info(FIRST_COMMIT, "2026-11-20T19:06:00+01:00"),
                ),
                ("b1", SECOND_PATH): (
                    commit_info(SECOND_COMMIT, "2026-11-24T02:24:00+01:00"),
                ),
            },
            ancestry={(FIRST_COMMIT, SECOND_COMMIT)},
            files={
                (FIRST_COMMIT, FIRST_PATH): "# ADR 0084: Alpha\n",
                (SECOND_COMMIT, SECOND_PATH): "# ADR 0084: Beta\n",
            },
        )
    )

    assert _render(report) == snapshot


def test_unresolved_collision_report(snapshot: object) -> None:
    """Equal author dates on incomparable histories render as unresolved."""
    same_date = "2026-11-20T00:00:00+00:00"
    report = sweep.sweep(
        make_fake_reader(
            ROOT,
            refs={
                "refs/heads/first": "a1",
                "refs/heads/second": "b1",
            },
            trees={"a1": (FIRST_PATH,), "b1": (SECOND_PATH,)},
            introductions={
                ("a1", FIRST_PATH): (commit_info(FIRST_COMMIT, same_date),),
                ("b1", SECOND_PATH): (commit_info(SECOND_COMMIT, same_date),),
            },
            files={
                (FIRST_COMMIT, FIRST_PATH): "# ADR 0084: Alpha\n",
                (SECOND_COMMIT, SECOND_PATH): "# ADR 0084: Beta\n",
            },
        )
    )

    assert _render(report) == snapshot


def test_incomplete_scan_report(snapshot: object) -> None:
    """A failed evidence command renders the incomplete-scan errors section."""
    report = sweep.sweep(
        make_fake_reader(
            ROOT,
            refs={
                "refs/heads/first": "a1",
                "refs/heads/second": "b1",
            },
            trees={"a1": (FIRST_PATH,), "b1": (SECOND_PATH,)},
            introductions={
                ("a1", FIRST_PATH): (
                    commit_info(FIRST_COMMIT, "2026-11-20T00:00:00+00:00"),
                ),
            },
            files={
                (FIRST_COMMIT, FIRST_PATH): "# ADR 0084: Alpha\n",
                ("b1", SECOND_PATH): "# ADR 0084: Beta\n",
            },
            fail_introductions_for=SECOND_PATH,
        )
    )

    assert _render(report) == snapshot