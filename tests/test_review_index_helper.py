"""Unit tests for the shipped review-index helper.

The helper is the executable half of the documented workflow: it locates one
published index across paginated comments, refuses to duplicate a competing
one, rebuilds a lost ledger without promoting drafts, and binds confirmations
to a base/head pair. These tests exercise its functions and its command-line
results directly; `test_review_index_gh_boundary.py` drives the same helper
through recorded `gh` output, and `test_pr_review_index_contract.py` checks
the prose that governs it.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from review_index_test_support import HELPER, review_index


BASE = "a" * 40
HEAD = "b" * 40
OTHER_BASE = "c" * 40
SOURCE = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-1"
CONFIRMATION = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-2"


def _comment(comment_id: int, body: str) -> object:
    """Build one discussion comment."""
    return review_index.Comment(id=comment_id, body=body)


def _index(
    comment_id: int,
    pr_number: int = 326,
    rows: tuple[str, ...] = (),
) -> object:
    """Build a published index comment with the documented metadata block."""
    table = (
        "| Finding | Disposition | Evidence or follow-up | Confirmation |\n"
        "| --- | --- | --- | --- |\n"
    )
    body = (
        f"<!-- pr-review-index -->\n\nPR: #{pr_number}\n"
        "Repository: leynos/agent-helper-scripts\n"
        f"Base: {BASE}\nHead: {HEAD}\n\n{table}"
        + "".join(f"{row}\n" for row in rows)
    )
    return _comment(comment_id, body)


def _row(
    disposition: str = "fixed",
    evidence: str = "commit abc123",
    confirmation: str = "pending",
) -> str:
    """Render one index table row."""
    return f"| {SOURCE} | {disposition} | {evidence} | {confirmation} |"


@pytest.mark.parametrize(
    ("pages", "state", "action"),
    [
        ((), review_index.ABSENT, review_index.CREATE),
        (([_comment(1, "an ordinary comment")],), review_index.ABSENT, review_index.CREATE),
        (([], [_index(7)]), review_index.FOUND, review_index.UPDATE),
        (([_index(7), _index(8)],), review_index.COMPETING, review_index.COORDINATE),
        (([], [_index(7), _index(8)]), review_index.COMPETING, review_index.COORDINATE),
    ],
    ids=[
        "no-pages",
        "no-index-marker",
        "index-on-a-later-page",
        "two-indexes-on-one-page",
        "two-indexes-across-pages",
    ],
)
def test_find_index_across_paginated_pages(
    pages: tuple[tuple[object, ...], ...], state: str, action: str
) -> None:
    """Zero, one and multiple markers behave the same on any page."""
    lookup = review_index.find_index(pages, 326)
    assert (lookup.state, lookup.action) == (state, action)


def test_index_for_another_pr_is_not_adopted() -> None:
    """A marker is not reused when it names another PR or a prefix."""
    assert review_index.find_index(((_index(7, 999),),), 326).state == (
        review_index.ABSENT
    )
    prefix = _comment(8, "<!-- pr-review-index -->\n\nPR: #3260\n")
    assert review_index.find_index(((prefix,),), 326).state == review_index.ABSENT
    url_prefix = _comment(
        9, "<!-- pr-review-index -->\n\nhttps://github.com/o/r/pull/3260\n"
    )
    assert review_index.find_index(((url_prefix,),), 326).state == review_index.ABSENT


def test_agreed_comment_id_resolves_competing_markers() -> None:
    """The agreed ID selects the maintained index instead of duplicating it."""
    lookup = review_index.find_index(
        ((_index(7), _index(8)),), 326, agreed_comment_id=8
    )
    assert (lookup.state, lookup.action) == (review_index.FOUND, review_index.UPDATE)
    assert lookup.comment is not None
    assert lookup.comment.id == 8


def test_uneditable_index_is_coordinated_not_duplicated() -> None:
    """An identity that cannot edit the index must not create a rival one."""
    lookup = review_index.find_index(((_index(7),),), 326, can_edit=False)
    assert (lookup.state, lookup.action) == (
        review_index.FOUND,
        review_index.COORDINATE,
    )


def test_parse_index_table_reads_dispositions_and_confirmations() -> None:
    """Table rows become findings, with an empty disposition left unknown."""
    body = _index(
        7,
        rows=(
            _row(disposition="fixed", confirmation="pending"),
            _row(disposition="", confirmation="unavailable"),
            f"| not a permalink | rejected | reason | pending |",
        ),
    ).body
    findings = review_index.parse_index_table(body)
    assert [finding.disposition for finding in findings] == ["fixed", "unknown"]
    assert findings[0].evidence == "commit abc123"
    assert findings[0].confirmation == review_index.PENDING


def test_confirmation_cell_binds_the_base_and_head() -> None:
    """A confirmation cell carries the candidate pair it covered."""
    cell = f"{CONFIRMATION} for {BASE}..{HEAD}"
    finding = review_index.parse_index_table(
        _index(7, rows=(_row(confirmation=cell),)).body
    )[0]
    assert finding.confirmation == CONFIRMATION
    assert finding.confirmed_candidate == review_index.Candidate(BASE, HEAD)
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


def test_rebuild_preserves_unknown_findings_and_pending_drafts() -> None:
    """Recovery keeps unresolved findings, pending drafts and revision evidence."""
    index = _index(7, rows=(_row(disposition=""), _row(disposition="fixed")))
    drafts = (
        review_index.Draft("unposted acknowledgement"),
        review_index.Draft("published reply", published_url=CONFIRMATION),
    )
    evidence = (
        review_index.LocalEvidence(revision=BASE, summary="gates passed"),
        review_index.LocalEvidence(revision=HEAD, summary="spelling failed"),
    )
    ledger = review_index.rebuild_ledger(index, drafts, evidence)
    assert [finding.disposition for finding in ledger.findings] == [
        review_index.UNKNOWN,
        "fixed",
    ]
    assert [draft.body for draft in ledger.pending_drafts] == [
        "unposted acknowledgement"
    ]
    assert [item.revision for item in ledger.evidence] == [BASE, HEAD]


def test_rebuild_reads_an_edited_banner_in_place() -> None:
    """A changed index body replaces the earlier rows rather than merging them."""
    first = _index(7, rows=(_row(disposition="fixed"),))
    edited = _index(7, rows=(_row(disposition="rejected", evidence="evidence"),))
    before = review_index.rebuild_ledger(first, (), ())
    after = review_index.rebuild_ledger(edited, (), ())
    assert before.findings[0].disposition == "fixed"
    assert after.findings[0].disposition == "rejected"
    assert after.findings[0].evidence == "evidence"


def test_confirmation_states_cover_pending_and_unavailable() -> None:
    """A finding without a bound confirmation never reports confirmed."""
    candidate = review_index.Candidate(BASE, HEAD)
    pending = review_index.Finding(SOURCE, confirmation=review_index.PENDING)
    unavailable = review_index.Finding(SOURCE)
    unbound_url = review_index.Finding(SOURCE, confirmation=CONFIRMATION)
    for finding in (pending, unavailable, unbound_url):
        assert review_index.confirmation_state(finding, candidate) != (
            review_index.CONFIRMED
        )
    assert review_index.confirmation_state(pending, candidate) == review_index.PENDING
    assert (
        review_index.confirmation_state(unavailable, candidate)
        == review_index.UNAVAILABLE
    )


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://github.com/o/r/issues/1#issuecomment-2", "issue-comment"),
        ("https://github.com/o/r/pull/1#pullrequestreview-2", "review"),
        ("https://github.com/o/r/pull/1#discussion_r2", "inline-comment"),
        ("https://github.com/o/r/pull/1", "other"),
    ],
)
def test_permalink_kind_matches_the_github_object(url: str, kind: str) -> None:
    """A response keeps the exact URL type of the object it answers."""
    assert review_index.permalink_kind(url) == kind


def test_standalone_header_omits_a_source_for_a_new_question() -> None:
    """New questions carry no invented antecedent."""
    assert review_index.source_header([]) == ()
    assert review_index.source_header([SOURCE, CONFIRMATION]) == (
        f"In response to: {SOURCE}",
        f"In response to: {CONFIRMATION}",
    )


def _run_helper(*arguments: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """Run the shipped helper as an agent would, with isolated arguments."""
    return subprocess.run(
        [sys.executable, str(HELPER), *arguments],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_cli_find_reports_the_paginated_lookup() -> None:
    """The helper's find command speaks the documented JSON decision."""
    pages = [[], [{"id": 7, "body": _index(7).body}]]
    done = _run_helper("find", "--pr", "326", stdin=json.dumps(pages))
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result == {
        "action": review_index.UPDATE,
        "comment_id": 7,
        "matches": [7],
        "state": review_index.FOUND,
    }


def test_cli_rebuild_reports_pending_drafts(tmp_path: Path) -> None:
    """The helper's rebuild command keeps unsent drafts pending."""
    pages = [[{"id": 7, "body": _index(7, rows=(_row(disposition=""),)).body}]]
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps(pages), encoding="utf-8")
    drafts_path = tmp_path / "drafts.json"
    drafts_path.write_text(
        json.dumps([{"body": "unposted"}, {"body": "posted", "published_url": CONFIRMATION}]),
        encoding="utf-8",
    )
    done = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--drafts",
        str(drafts_path),
        str(pages_path),
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["findings"][0]["disposition"] == review_index.UNKNOWN
    assert result["pending_drafts"] == [{"body": "unposted"}]