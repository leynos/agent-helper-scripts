"""End-to-end tests for the review-index helper over recorded `gh` output.

The tests invoke a recorded `gh` stand-in as a subprocess, parse the paginated
JSON it prints exactly as `gh api --paginate --slurp` would, and pass that
output to the shipped helper. The stand-in records every invocation, so a test
that passes proves the helper read a real command boundary rather than a local
fixture object.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from review_index_test_support import review_index


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "review-index-gh"
SHIM = FIXTURE / "gh"
ROUTE = "repos/leynos/agent-helper-scripts/issues/326/comments"
BASE = "a" * 40
HEAD = "b" * 40
OTHER_BASE = "c" * 40
SOURCE = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-1"
CONFIRMATION = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-2"


def _index_body(rows: tuple[str, ...] = ()) -> str:
    """Render an index comment body with the documented table header."""
    table = (
        "| Finding | Disposition | Evidence or follow-up | Confirmation |\n"
        "| --- | --- | --- | --- |\n"
    )
    return (
        "<!-- pr-review-index -->\n\nPR: #326\n"
        "Repository: leynos/agent-helper-scripts\n"
        f"Base: {BASE}\nHead: {HEAD}\n\n{table}"
        + "".join(f"{row}\n" for row in rows)
    )


def _serve(tmp_path: Path, pages: list[list[dict[str, object]]]) -> list[list[dict]]:
    """Serve the pages through the stand-in and return its parsed answer."""
    shim = tmp_path / "gh"
    shutil.copy2(SHIM, shim)
    shim.chmod(0o755)
    (tmp_path / "comments.json").write_text(json.dumps(pages), encoding="utf-8")
    done = subprocess.run(
        [str(shim), "api", "--paginate", "--slurp", ROUTE],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "trace.jsonl").exists(), "the stand-in must record the read"
    return json.loads(done.stdout)


def _comments(pages: list[list[dict]]) -> tuple[tuple[object, ...], ...]:
    """Convert the stand-in's JSON pages into helper comments."""
    return tuple(
        tuple(
            review_index.Comment(id=item["id"], body=item["body"]) for item in page
        )
        for page in pages
    )


@pytest.mark.parametrize(
    ("pages", "expected_state", "expected_action"),
    [
        ([], review_index.ABSENT, review_index.CREATE),
        ([[], [{"id": 1, "body": "an ordinary comment"}]], review_index.ABSENT, review_index.CREATE),
        ([[], [{"id": 7, "body": _index_body()}]], review_index.FOUND, review_index.UPDATE),
        (
            [[{"id": 7, "body": _index_body()}, {"id": 8, "body": _index_body()}]],
            review_index.COMPETING,
            review_index.COORDINATE,
        ),
    ],
    ids=["no-comments", "no-index", "index-on-a-later-page", "competing-indexes"],
)
def test_paginated_lookup_through_gh(
    tmp_path: Path,
    pages: list[list[dict[str, object]]],
    expected_state: str,
    expected_action: str,
) -> None:
    """The helper reads a real paginated `gh` answer before deciding."""
    served = _serve(tmp_path, pages)
    lookup = review_index.find_index(_comments(served), 326)
    assert (lookup.state, lookup.action) == (expected_state, expected_action)


def test_agreed_id_and_uneditable_index_through_gh(tmp_path: Path) -> None:
    """An agreed ID selects the index, and an uneditable one is coordinated."""
    served = _serve(
        tmp_path,
        [[{"id": 7, "body": _index_body()}, {"id": 8, "body": _index_body()}]],
    )
    comments = _comments(served)
    agreed = review_index.find_index(comments, 326, agreed_comment_id=8)
    assert agreed.comment is not None
    assert agreed.comment.id == 8
    uneditable = review_index.find_index(comments, 326, can_edit=False)
    assert uneditable.action == review_index.COORDINATE


def test_lost_ledger_recovery_through_gh(tmp_path: Path) -> None:
    """Recovery from a served index keeps unknown findings and pending drafts."""
    served = _serve(
        tmp_path,
        [
            [],
            [
                {
                    "id": 7,
                    "body": _index_body(
                        (
                            f"| {SOURCE} |  | evidence | pending |",
                            f"| {CONFIRMATION} | fixed | commit abc | pending |",
                        )
                    ),
                }
            ],
        ],
    )
    lookup = review_index.find_index(_comments(served), 326)
    drafts = (
        review_index.Draft("unposted"),
        review_index.Draft("posted", published_url=CONFIRMATION),
    )
    evidence = (review_index.LocalEvidence(revision=BASE, summary="gates"),)
    ledger = review_index.rebuild_ledger(lookup.comment, drafts, evidence)
    assert [finding.disposition for finding in ledger.findings] == [
        review_index.UNKNOWN,
        "fixed",
    ]
    assert [draft.body for draft in ledger.pending_drafts] == ["unposted"]
    assert [item.revision for item in ledger.evidence] == [BASE]


def test_candidate_bound_confirmation_through_gh(tmp_path: Path) -> None:
    """A served confirmation is stale after a retarget that changes the base."""
    served = _serve(
        tmp_path,
        [
            [
                {
                    "id": 7,
                    "body": _index_body(
                        (
                            f"| {SOURCE} | fixed | commit abc |"
                            f" {CONFIRMATION} for {BASE}..{HEAD} |",
                        )
                    ),
                }
            ]
        ],
    )
    lookup = review_index.find_index(_comments(served), 326)
    ledger = review_index.rebuild_ledger(lookup.comment, (), ())
    finding = ledger.findings[0]
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFIRMED
    )
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(OTHER_BASE, HEAD)
        )
        == review_index.STALE
    )