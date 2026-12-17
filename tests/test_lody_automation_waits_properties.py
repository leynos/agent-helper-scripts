"""Property tests driving the Lody wait predicates under Node.

Hypothesis generates comment pages, seen-revision maps, check sets and heads;
each test batches its examples through one Node process so the shipped
templates, and the `jq` filters inside them, run for every generated case.

The assessment filter keeps `first(...)` unseen bot revision per page, so the
reported set is one revision per page that holds any, not every unseen revision.
The properties state that bound rather than a stronger claim the template does
not make.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from hypothesis import given, settings, strategies as st

from lody_wait_support import (
    ASSESSMENT,
    CI,
    HEAD,
    MISSING_PREREQUISITES,
    head_reply,
    render,
    reply,
    run_cases,
)

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"missing prerequisites: {', '.join(MISSING_PREREQUISITES)}",
)

BOT = "coderabbitai[bot]"
REVISIONS = st.sampled_from(["r1", "r2", "r3", "r4"])
COMMENTS = st.lists(
    st.tuples(st.integers(1, 12), REVISIONS, st.sampled_from([BOT, BOT, "human"])),
    max_size=10,
    unique_by=lambda c: c[0],
)


@st.composite
def assessment_cases(draw: st.DrawFn) -> dict[str, Any]:
    """Draw comments, a page split, an order and a seen map."""
    comments = draw(COMMENTS)
    comments = draw(st.permutations(comments)) if comments else []
    seen = {
        str(cid): draw(REVISIONS)
        for cid, _, _ in comments
        if draw(st.booleans())
    }
    cuts = sorted(draw(st.sets(st.integers(0, len(comments)), max_size=4)))
    bounds = [0, *cuts, len(comments)]
    pages = [
        [
            {"id": cid, "updated_at": rev, "user": {"login": login}}
            for cid, rev, login in comments[lo:hi]
        ]
        for lo, hi in zip(bounds, bounds[1:])
    ]
    return {"pages": pages, "seen": seen}


def unseen(page: list[dict[str, Any]], seen: dict[str, str]) -> list[dict[str, Any]]:
    """Return the page's bot comments whose revision is not in `seen`."""
    return [
        c
        for c in page
        if c["user"]["login"] == BOT and seen.get(str(c["id"])) != c["updated_at"]
    ]


@settings(max_examples=40, deadline=None)
@given(st.lists(assessment_cases(), min_size=1, max_size=15))
def test_assessment_reports_only_unseen_bot_revisions_once_per_page(
    drawn: list[dict[str, Any]],
) -> None:
    """Reports are unseen bot revisions, one per page that holds any."""
    outcomes = run_cases(
        [
            (
                render(ASSESSMENT, case["seen"]),
                {"comments": {"exitCode": 0, "pages": case["pages"]}},
            )
            for case in drawn
        ]
    )
    for case, out in zip(drawn, outcomes):
        assert out.threw is None
        candidates = [unseen(page, case["seen"]) for page in case["pages"]]
        if not any(candidates):
            assert out.waits
            continue
        reported = out.result["payload"]["revisions"]
        keys = [(r["id"], r["updated_at"]) for r in reported]
        assert len(keys) == len(set(keys)), "a revision was reported twice"
        # One report per page holding an unseen revision, and it is one of them.
        assert len(reported) == sum(1 for page in candidates if page)
        for page in candidates:
            if page:
                assert any(
                    (c["id"], c["updated_at"]) in keys for c in page
                ), "a page with an unseen revision went unreported"
        for cid, rev in keys:
            assert case["seen"].get(str(cid)) != rev, "a seen revision was reported"


@settings(max_examples=40, deadline=None)
@given(st.lists(st.tuples(st.integers(1, 9), REVISIONS, REVISIONS), min_size=1, max_size=15))
def test_assessment_sole_unseen_revision_on_its_page_is_always_found(
    drawn: list[tuple[int, str, str]],
) -> None:
    """With one comment per page, a changed `updated_at` is reported again."""
    cases = []
    for cid, was, now in drawn:
        page = [{"id": cid, "updated_at": now, "user": {"login": BOT}}]
        cases.append(
            (
                render(ASSESSMENT, {str(cid): was}),
                {"comments": {"exitCode": 0, "pages": [page]}},
            )
        )
    for (cid, was, now), out in zip(drawn, run_cases(cases)):
        if was == now:
            assert out.waits
        else:
            assert out.result["payload"]["revisions"] == [
                {"id": cid, "updated_at": now}
            ]


BUCKETS = st.sampled_from(["pass", "fail", "pending", "skipping", "cancel"])
CHECKS = st.lists(
    st.tuples(st.text("abcdefgh", min_size=1, max_size=4), BUCKETS),
    max_size=8,
    unique_by=lambda c: c[0],
)


def gh_exit_code(buckets: set[str]) -> int:
    """Return `gh pr checks`'s exit code for a set of buckets."""
    if "pending" in buckets:
        return 8
    return 1 if buckets - {"pass", "skipping"} else 0


@settings(max_examples=40, deadline=None)
@given(st.lists(st.tuples(CHECKS, st.booleans()), min_size=1, max_size=20))
def test_ci_waits_only_while_a_check_is_missing_or_pending(
    drawn: list[tuple[list[tuple[str, str]], bool]],
) -> None:
    """Pending while no check exists or one is pending; else it resumes."""
    cases = []
    for checks, moved in drawn:
        buckets = {b for _, b in checks}
        rows = [{"name": n, "bucket": b} for n, b in checks]
        stderr = "no checks reported" if not checks else ""
        code = 1 if not checks else gh_exit_code(buckets)
        cases.append(
            (
                render(CI),
                {
                    "head": head_reply("f" * 40 if moved else HEAD),
                    "checks": reply(code, json.dumps(rows) if checks else "", stderr),
                },
            )
        )
    for (checks, moved), out in zip(drawn, run_cases(cases)):
        assert out.threw is None
        if moved:
            # A changed headRefOid always supersedes, whatever the checks say.
            assert out.resumes and "superseded" in out.text
            assert not any(call[:3] == ["gh", "pr", "checks"] for call in out.calls)
        elif not checks or any(b == "pending" for _, b in checks):
            assert out.waits
        else:
            failed = [n for n, b in checks if b not in ("pass", "skipping")]
            assert out.resumes
            assert out.result["payload"] == {"failed": failed}
