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
REQUEST = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-request"
ROW = "| {source} | {disposition} | {evidence} | {confirmation} |"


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
    source: str = SOURCE,
    label: str = "",
) -> str:
    """Render one index table row."""
    finding = f"{source} {label}".strip()
    return ROW.format(
        source=finding,
        disposition=disposition,
        evidence=evidence,
        confirmation=confirmation,
    )


def _found(index: object) -> object:
    """Return the found lookup for one index comment."""
    lookup = review_index.find_index(((index,),), 326)
    assert lookup.state == review_index.FOUND
    return lookup


@pytest.mark.parametrize(
    ("pages", "state", "action"),
    [
        ((), review_index.ABSENT, review_index.CREATE),
        (
            ([_comment(1, "an ordinary comment")],),
            review_index.ABSENT,
            review_index.CREATE,
        ),
        (([], [_index(7)]), review_index.FOUND, review_index.UPDATE),
        (([_index(7), _index(8)],), review_index.COMPETING, review_index.COORDINATE),
        (([_index(7)], [_index(8)]), review_index.COMPETING, review_index.COORDINATE),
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


def test_index_identity_uses_only_its_own_metadata() -> None:
    """A row link to another PR cannot identify the index as that PR's."""
    assert review_index.find_index(((_index(7, 999),),), 326).state == (
        review_index.ABSENT
    )
    prefix = _comment(8, "<!-- pr-review-index -->\n\nPR: #3260\n")
    assert review_index.find_index(((prefix,),), 326).state == review_index.ABSENT
    conflicting = _comment(
        9,
        "<!-- pr-review-index -->\n\nPR: #3260\n\n"
        f"| Finding | Disposition | Evidence | Confirmation |\n"
        f"| --- | --- | --- | --- |\n| {SOURCE} | fixed | e | pending |\n",
    )
    assert review_index.find_index(((conflicting,),), 326).state == (
        review_index.ABSENT
    )
    cross_link = _index(
        10,
        rows=(_row(source="https://github.com/o/r/pull/3260#issuecomment-5"),),
    )
    assert review_index.find_index(((cross_link,),), 326).state == (
        review_index.FOUND
    )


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
            _row(
                disposition="",
                confirmation="unavailable",
                source=f"{SOURCE}-2",
            ),
            _row(
                source=f"[Finding]({SOURCE}-3)",
                disposition="rejected",
            ),
        ),
    ).body
    findings = review_index.parse_index_table(body)
    assert [finding.disposition for finding in findings] == [
        "fixed",
        "unknown",
        "rejected",
    ]
    assert findings[0].evidence == "commit abc123"
    assert findings[0].confirmation == review_index.PENDING
    assert findings[2].source == f"{SOURCE}-3"


def test_parse_index_table_keeps_distinct_findings_from_one_source() -> None:
    """Several findings from one banner stay distinct by their labels."""
    labels = ("(Testing (Overall))", "(Testing (Unit))", "(Docs)")
    body = _index(7, rows=tuple(_row(label=label) for label in labels)).body
    findings = review_index.parse_index_table(body)
    assert [finding.label for finding in findings] == list(labels)
    assert len({finding.key for finding in findings}) == 3


def test_parse_index_table_rejects_a_repeated_identity() -> None:
    """The same source and label twice is a malformed identity, not two rows."""
    body = _index(7, rows=(_row(label="(Same)"), _row(label="(Same)"))).body
    with pytest.raises(ValueError, match="repeats finding identity"):
        review_index.parse_index_table(body)


def test_parse_index_table_accepts_rows_without_a_trailing_pipe() -> None:
    """Markdown's optional trailing pipe does not hide a finding."""
    body = (
        "<!-- pr-review-index -->\nPR: #326\n"
        "| Finding | Disposition | Evidence or follow-up | Confirmation |\n"
        "| --- | --- | --- | --- |\n"
        f"| {SOURCE} (first) | fixed | one | pending\n"
        f"| {SOURCE} (second) | rejected | two | unavailable\n"
    )
    findings = review_index.parse_index_table(body)
    assert [finding.label for finding in findings] == ["(first)", "(second)"]
    assert [finding.disposition for finding in findings] == ["fixed", "rejected"]


def test_parse_index_table_accepts_a_table_without_leading_pipes() -> None:
    """A Markdown table may omit the leading pipe on every row."""
    body = (
        "<!-- pr-review-index -->\nPR: #326\n\n"
        "Finding | Disposition | Evidence or follow-up | Confirmation\n"
        "--- | --- | --- | ---\n"
        f"{SOURCE} (first) | fixed | one | pending\n"
        f"{SOURCE} (second) | rejected | two | unavailable\n"
    )
    findings = review_index.parse_index_table(body)
    assert [finding.label for finding in findings] == ["(first)", "(second)"]
    assert [finding.disposition for finding in findings] == ["fixed", "rejected"]


def test_parse_index_table_accepts_a_labelled_markdown_link() -> None:
    """A Markdown source link may carry a label after the closing bracket."""
    finding = review_index.parse_index_table(
        _index(7, rows=(f"| [Finding]({SOURCE}) (Check) | fixed | e | pending |",)).body
    )[0]
    assert finding.source == SOURCE
    assert finding.label == "(Check)"


def test_markdown_linked_pending_request_is_preserved() -> None:
    """A pending cell keeps a Markdown-linked request URL."""
    cell = f"pending: [request]({CONFIRMATION}) for {BASE}..{HEAD}"
    finding = review_index.parse_index_table(
        _index(7, rows=(_row(confirmation=cell),)).body
    )[0]
    assert finding.confirmation == review_index.PENDING
    assert finding.request == CONFIRMATION


def test_pending_autolink_request_drops_the_angle_bracket() -> None:
    """A Markdown autolink request recovers the exact URL."""
    cell = f"pending: <{CONFIRMATION}> for {BASE}..{HEAD}"
    finding = review_index.parse_index_table(
        _index(7, rows=(_row(confirmation=cell),)).body
    )[0]
    assert finding.request == CONFIRMATION


def test_parse_index_table_preserves_unrelated_backslashes() -> None:
    """Only table escapes are decoded; Windows paths survive unchanged."""
    finding = review_index.parse_index_table(
        _index(7, rows=(_row(evidence=r"C:\temp\gates.json"),)).body
    )[0]
    assert finding.evidence == r"C:\temp\gates.json"


def test_link_caption_is_not_the_finding_label() -> None:
    """A link caption is not an explicit label, so it cannot split identity."""
    rows = (
        f"| [Finding]({SOURCE}) | fixed | e | pending |",
        f"| {SOURCE} | fixed | e | pending |",
    )
    with pytest.raises(ValueError, match="repeats finding identity"):
        review_index.parse_index_table(_index(7, rows=rows).body)


def test_unrecognized_confirmation_becomes_unavailable_with_a_note(
    tmp_path: Path,
) -> None:
    """Unrecognized confirmation text is canonicalized and retained as a note."""
    body = _index(
        7,
        rows=(
            _row(confirmation=f"confirmed: {CONFIRMATION} for {BASE}..{HEAD}"),
        ),
    ).body
    finding = review_index.parse_index_table(body)[0]
    assert finding.confirmation == review_index.UNAVAILABLE
    assert finding.confirmation_notes[0].startswith("confirmed:")
    pages_path = _write(
        tmp_path, "pages.json", [[{"id": 7, "body": body}]]
    )
    rebuilt = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert rebuilt.returncode == 0, rebuilt.stderr
    result = json.loads(rebuilt.stdout)
    assert result["findings"][0]["confirmation"] == review_index.UNAVAILABLE
    assert result["findings"][0]["confirmation_notes"][0].startswith("confirmed:")
    confirmation = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        stdin=rebuilt.stdout,
    )
    assert confirmation.returncode == 0, confirmation.stderr
    assert json.loads(confirmation.stdout)[0]["state"] == (
        review_index.UNAVAILABLE
    )


def test_fenced_index_examples_are_ignored() -> None:
    """A quoted template inside a fence is not a competing index."""
    fenced = _comment(
        1,
        "```text\n<!-- pr-review-index -->\nPR: #326\n```\n",
    )
    real = _index(7)
    lookup = review_index.find_index(((fenced, real),), 326)
    assert lookup.state == review_index.FOUND
    assert lookup.comment is not None and lookup.comment.id == 7


def test_parse_index_table_ignores_fenced_rows() -> None:
    """A table quoted inside a fence is not recovered as findings."""
    body = _index(7, rows=(_row(),)).body + (
        "\n```text\n| " + SOURCE + " | fixed | e | pending |\n```\n"
    )
    assert len(review_index.parse_index_table(body)) == 1


@pytest.mark.parametrize(
    "fenced_body",
    [
        "~~~text\n<!-- pr-review-index -->\nPR: #326\n~~~\n",
        "   ```text\n   <!-- pr-review-index -->\n   PR: #326\n   ```\n",
        "````text\n<!-- pr-review-index -->\nPR: #326\n```\n````\n",
        "~~~text\n<!-- pr-review-index -->\nPR: #326\n```\n~~~\n",
        "```text\n<!-- pr-review-index -->\nPR: #326\n",
    ],
    ids=["tilde", "indented", "long-backtick", "tilde-with-backtick", "unclosed"],
)
def test_other_fence_forms_are_ignored(fenced_body: str) -> None:
    """Tilde and indented fences do not create a competing index."""
    fenced = _comment(1, fenced_body)
    lookup = review_index.find_index(((fenced, _index(7)),), 326)
    assert lookup.state == review_index.FOUND
    assert lookup.comment is not None and lookup.comment.id == 7
    body = _index(7, rows=(_row(),)).body + fenced_body
    assert len(review_index.parse_index_table(body)) == 1


def test_fence_removal_preserves_the_table_boundary() -> None:
    """A removed fence separates the index table from a later table."""
    for separator in ("", "\n"):
        body = _index(7, rows=(_row(),)).body + (
            "```text\n"
            f"| {SOURCE}-fenced | fixed | e | pending |\n"
            "```\n"
            f"{separator}"
            "| alpha | beta |\n"
            "| --- | --- |\n"
            "| one | two |\n"
        )
        findings = review_index.parse_index_table(body)
        assert len(findings) == 1
        assert findings[0].source == SOURCE


def test_empty_index_boundary_returns_an_empty_index() -> None:
    """An empty index followed by a fence and another table stays empty."""
    body = _index(7).body + (
        "```text\n| x | y |\n```\n"
        "| alpha | beta |\n"
        "| --- | --- |\n"
        "| one | two |\n"
    )
    assert review_index.parse_index_table(body) == ()


def test_confirmation_note_preserves_literal_pipes() -> None:
    """A literal pipe in a note is not a note separator."""
    index = _index(7, rows=(_row(confirmation="one \\|\\| one"),))
    finding = review_index.parse_index_table(index.body)[0]
    assert finding.confirmation_notes == ("one || one",)
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=review_index.UNAVAILABLE,
            confirmation_notes=("handoff note",),
        ),
    )
    first = review_index.rebuild_ledger(_found(index), (), (), github)
    notes = first.findings[0].confirmation_notes
    assert "one || one" in notes
    assert "handoff note" in notes
    second = review_index.rebuild_ledger(
        _found(index),
        (),
        (),
        (review_index.Finding(
            SOURCE,
            confirmation=review_index.UNAVAILABLE,
            confirmation_notes=notes,
        ),),
    )
    assert second.findings[0].confirmation_notes == notes


def test_legacy_confirmation_note_is_read(tmp_path: Path) -> None:
    """A note from the earlier handoff format is retained, not dropped."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation="pending"),)
        ).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": review_index.UNAVAILABLE,
                "confirmation_note": "legacy note",
            }
        ],
    )
    done = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["findings"][0]["confirmation_notes"] == [
        "legacy note"
    ]


def test_fence_content_after_an_inner_delimiter_is_ignored() -> None:
    """A marker and table after an inner delimiter stay inside the fence."""
    fenced = (
        "````text\n```\n<!-- pr-review-index -->\nPR: #326\n"
        f"| {SOURCE} | fixed | e | pending |\n````\n"
    )
    lookup = review_index.find_index(
        ((_comment(1, fenced), _index(7)),), 326
    )
    assert lookup.state == review_index.FOUND
    body = _index(7, rows=(_row(),)).body + fenced
    assert len(review_index.parse_index_table(body)) == 1


def test_differing_notes_are_stable_across_handoffs(tmp_path: Path) -> None:
    """Repeated handoffs keep the note union and do not duplicate conflicts."""
    index_body = _index(
        7,
        rows=(
            _row(confirmation=f"confirmed: {CONFIRMATION} for {BASE}..{HEAD}"),
        ),
    ).body
    pages_path = _write(
        tmp_path, "pages.json", [[{"id": 7, "body": index_body}]]
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": review_index.UNAVAILABLE,
                "confirmation_notes": ["handoff note"],
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert "handoff note" in result["findings"][0]["confirmation_notes"]
    handoff = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    third = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(_write(tmp_path, "handoff2.json", json.loads(second.stdout))),
        str(pages_path),
    )
    assert third.returncode == 0, third.stderr
    assert json.loads(second.stdout) == result
    assert json.loads(third.stdout) == result


def test_differing_confirmation_notes_are_preserved() -> None:
    """Two different retained notes are both kept and reported."""
    index = _index(
        7,
        rows=(
            _row(confirmation=f"confirmed: {CONFIRMATION} for {BASE}..{HEAD}"),
        ),
    )
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=review_index.UNAVAILABLE,
            confirmation_notes=("handoff note",),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert any("confirmed:" in note for note in finding.confirmation_notes)
    assert "handoff note" in finding.confirmation_notes
    assert any(
        "differing confirmation notes" in conflict
        for conflict in ledger.conflicts
    )


def test_confirmation_note_survives_an_index_change(tmp_path: Path) -> None:
    """A retained confirmation note is not dropped when the index changes."""
    first_body = _index(
        7,
        rows=(
            _row(confirmation=f"confirmed: {CONFIRMATION} for {BASE}..{HEAD}"),
        ),
    ).body
    first_pages = _write(
        tmp_path, "first.json", [[{"id": 7, "body": first_body}]]
    )
    first = _run_helper("rebuild", "--pr", "326", str(first_pages))
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    notes = result["findings"][0]["confirmation_notes"]
    assert notes[0].startswith("confirmed:")
    handoff = _write(tmp_path, "handoff.json", result)
    changed_pages = _write(
        tmp_path,
        "changed.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation="pending"),)
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(changed_pages),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout)["findings"][0]["confirmation_notes"] == notes


def test_parse_index_table_preserves_escaped_pipes() -> None:
    """An escaped pipe stays in its cell rather than shifting the columns."""
    body = _index(
        7, rows=(_row(evidence="one \\| two", disposition="fixed"),)
    ).body
    finding = review_index.parse_index_table(body)[0]
    assert finding.evidence == "one | two"
    assert finding.disposition == "fixed"


@pytest.mark.parametrize(
    "row",
    [
        f"| {SOURCE} | fixed |",
        "| not a permalink | fixed | evidence | pending |",
    ],
    ids=["too-few-columns", "no-source-permalink"],
)
def test_parse_index_table_rejects_malformed_rows(row: str) -> None:
    """A malformed row is reported rather than silently dropped."""
    with pytest.raises(ValueError, match="index row"):
        review_index.parse_index_table(_index(7, rows=(row,)).body)


def test_pending_request_link_is_not_a_confirmation() -> None:
    """A pending cell keeps its URL but cannot report a bound confirmation."""
    cell = f"pending: {CONFIRMATION} for {BASE}..{HEAD}"
    finding = review_index.parse_index_table(
        _index(7, rows=(_row(confirmation=cell),)).body
    )[0]
    assert finding.confirmation == review_index.PENDING
    assert finding.request == CONFIRMATION
    assert finding.confirmed_candidate is None
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.PENDING
    )


def test_only_the_documented_confirmation_form_binds_a_candidate() -> None:
    """A bare URL or non-standard prefix is unbound, not a confirmation."""
    for cell in (
        CONFIRMATION,
        f"confirmed: {CONFIRMATION} for {BASE}..{HEAD}",
    ):
        finding = review_index.parse_index_table(
            _index(7, rows=(_row(confirmation=cell),)).body
        )[0]
        assert finding.confirmed_candidate is None
        assert (
            review_index.confirmation_state(
                finding, review_index.Candidate(BASE, HEAD)
            )
            == review_index.UNAVAILABLE
        )


def test_confirmation_cell_binds_the_base_and_head() -> None:
    """A confirmation cell carries the candidate pair it covered."""
    finding = review_index.parse_index_table(
        _index(
            7, rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),)
        ).body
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


def test_confirmed_cell_retains_the_request_link() -> None:
    """A confirmed cell carries the response, candidate and request links."""
    cell = f"{CONFIRMATION} for {BASE}..{HEAD}; request: {REQUEST}"
    finding = review_index.parse_index_table(
        _index(7, rows=(_row(confirmation=cell),)).body
    )[0]
    assert finding.confirmation == CONFIRMATION
    assert finding.confirmed_candidate == review_index.Candidate(BASE, HEAD)
    assert finding.request == REQUEST
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFIRMED
    )


def test_merge_fills_a_request_on_a_known_disposition() -> None:
    """A GitHub finding supplies a missing request link without changing state."""
    index = _index(7, rows=(_row(disposition="fixed"),))
    github = (
        review_index.Finding(SOURCE, disposition="fixed", request=REQUEST),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert ledger.findings[0].disposition == "fixed"
    assert ledger.findings[0].request == REQUEST


def test_parse_index_table_rejects_an_unrecognized_header() -> None:
    """A renamed table header fails recovery rather than hiding every row."""
    body = (
        "<!-- pr-review-index -->\nPR: #326\n\n"
        "| Item | State | Notes | Result |\n"
        "| --- | --- | --- | --- |\n"
        f"| {SOURCE} | fixed | evidence | pending |\n"
    )
    with pytest.raises(ValueError, match="header not recognized"):
        review_index.parse_index_table(body)


def test_parse_index_table_accepts_a_recognized_empty_table() -> None:
    """A recognized header with no rows is an empty index, not a failure."""
    assert review_index.parse_index_table(_index(7).body) == ()


def test_find_reports_a_missing_agreed_id() -> None:
    """An agreed ID that is absent requires coordination, not a fallback."""
    lookup = review_index.find_index(
        ((_index(7),),), 326, agreed_comment_id=99
    )
    assert (lookup.state, lookup.action) == (
        review_index.AGREED_MISSING,
        review_index.COORDINATE,
    )


def test_rebuild_preserves_unknown_findings_and_pending_drafts() -> None:
    """Recovery keeps unresolved findings, pending drafts and revision evidence."""
    index = _index(
        7,
        rows=(
            _row(disposition="", source=f"{SOURCE}-unknown"),
            _row(disposition="fixed", source=f"{SOURCE}-fixed"),
        ),
    )
    drafts = (
        review_index.Draft("unposted acknowledgement"),
        review_index.Draft("published reply", published_url=CONFIRMATION),
    )
    evidence = (
        review_index.LocalEvidence(revision=BASE, summary="gates passed"),
        review_index.LocalEvidence(revision=HEAD, summary="spelling failed"),
    )
    ledger = review_index.rebuild_ledger(_found(index), drafts, evidence)
    assert [finding.disposition for finding in ledger.findings] == [
        review_index.UNKNOWN,
        "fixed",
    ]
    assert [draft.body for draft in ledger.pending_drafts] == [
        "unposted acknowledgement"
    ]
    assert [draft.body for draft in ledger.posted_drafts] == [
        "published reply"
    ]
    assert ledger.posted_drafts[0].published_url == CONFIRMATION
    assert [item.revision for item in ledger.evidence] == [BASE, HEAD]


def test_rebuild_without_an_index_keeps_pending_drafts() -> None:
    """A lost or unpublished index does not discard local coordination."""
    ledger = review_index.rebuild_ledger(
        review_index.find_index((), 326),
        (review_index.Draft("unposted"),),
        (review_index.LocalEvidence(BASE, "gates"),),
    )
    assert ledger.findings == ()
    assert [draft.body for draft in ledger.pending_drafts] == ["unposted"]
    assert [item.revision for item in ledger.evidence] == [BASE]


def test_rebuild_refuses_a_competing_index() -> None:
    """Recovery does not return an empty ledger when the index is ambiguous."""
    lookup = review_index.find_index(((_index(7), _index(8)),), 326)
    with pytest.raises(ValueError, match="competing"):
        review_index.rebuild_ledger(lookup, (), ())


def test_rebuild_reads_an_edited_banner_in_place() -> None:
    """A changed index body replaces the earlier rows rather than merging them."""
    first = _index(7, rows=(_row(disposition="fixed"),))
    edited = _index(7, rows=(_row(disposition="rejected", evidence="evidence"),))
    before = review_index.rebuild_ledger(_found(first), (), ())
    after = review_index.rebuild_ledger(_found(edited), (), ())
    assert before.findings[0].disposition == "fixed"
    assert after.findings[0].disposition == "rejected"
    assert after.findings[0].evidence == "evidence"


def test_rebuild_preserves_a_github_finding_missing_from_the_index() -> None:
    """Recovery keeps an unresolved GitHub finding the index does not name."""
    index = _index(7, rows=(_row(disposition="fixed"),))
    github = (review_index.Finding(f"{SOURCE}-2"),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert [finding.source for finding in ledger.findings] == [
        f"{SOURCE}-2",
        SOURCE,
    ]
    assert ledger.findings[0].disposition == review_index.UNKNOWN


def test_rebuild_prefers_the_published_disposition_and_fills_unknown() -> None:
    """The index owns a known disposition; an edited finding fills a gap."""
    index = _index(
        7,
        rows=(
            _row(disposition="fixed"),
            _row(disposition="", evidence="", source=f"{SOURCE}-2"),
        ),
    )
    github = (
        review_index.Finding(SOURCE, disposition="rejected", evidence="new"),
        review_index.Finding(f"{SOURCE}-2", evidence="edited"),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    by_source = {finding.source: finding for finding in ledger.findings}
    assert by_source[SOURCE].disposition == "fixed"
    assert by_source[f"{SOURCE}-2"].disposition == review_index.UNKNOWN
    assert by_source[f"{SOURCE}-2"].evidence == "edited"


def test_merge_does_not_promote_a_pending_row_to_confirmed() -> None:
    """A GitHub finding cannot attach a candidate to a pending index row."""
    index = _index(7, rows=(_row(disposition="", confirmation="pending"),))
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.confirmation == review_index.PENDING
    assert finding.confirmed_candidate is None
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.PENDING
    )
    assert finding.github_confirmation == CONFIRMATION
    assert finding.github_confirmed_candidate == review_index.Candidate(BASE, HEAD)


def test_merge_preserves_a_later_response_beside_a_known_disposition() -> None:
    """A supplied response and evidence are kept beside the published state."""
    index = _index(7, rows=(_row(evidence="index evidence"),))
    github = (
        review_index.Finding(
            SOURCE,
            evidence="later evidence",
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    finding = review_index.rebuild_ledger(
        _found(index), (), (), github
    ).findings[0]
    assert finding.disposition == "fixed"
    assert finding.evidence == "index evidence"
    assert finding.github_evidence == ("later evidence",)
    assert finding.github_confirmation == CONFIRMATION
    assert finding.github_confirmed_candidate == review_index.Candidate(BASE, HEAD)
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.PENDING
    )


def test_confirmation_state_pending_wins_over_a_stray_candidate() -> None:
    """A contradictory pending state never reports confirmed."""
    for confirmation, expected in (
        (review_index.PENDING, review_index.PENDING),
        (f"pending: {REQUEST}", review_index.PENDING),
        ("", review_index.UNAVAILABLE),
        (f"{CONFIRMATION} (not confirmed)", review_index.UNAVAILABLE),
        ("http-not-a-url", review_index.UNAVAILABLE),
    ):
        finding = review_index.Finding(
            SOURCE,
            confirmation=confirmation,
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        )
        assert (
            review_index.confirmation_state(
                finding, review_index.Candidate(BASE, HEAD)
            )
            == expected
        )


def test_merge_does_not_adopt_a_contradictory_pending_response() -> None:
    """A pending response with a candidate is not adopted as a confirmation."""
    index = _index(7, rows=(_row(disposition="", confirmation="unavailable"),))
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=f"pending: {REQUEST}",
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    finding = review_index.rebuild_ledger(
        _found(index), (), (), github
    ).findings[0]
    assert finding.confirmation == review_index.UNAVAILABLE
    assert finding.confirmed_candidate is None
    assert finding.github_confirmation == ""


def test_merge_tracks_an_edited_source_banner() -> None:
    """Repeated recovery picks up the banner's edited evidence and response."""
    index = _index(7, rows=(_row(evidence="index evidence"),))
    first = review_index.Finding(
        SOURCE,
        evidence="first banner",
        confirmation=f"{CONFIRMATION}-first",
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
    )
    edited = review_index.Finding(
        SOURCE,
        evidence="edited banner",
        confirmation=f"{CONFIRMATION}-edited",
        confirmed_candidate=review_index.Candidate(OTHER_BASE, HEAD),
    )
    before = review_index.rebuild_ledger(_found(index), (), (), (first,))
    after = review_index.rebuild_ledger(_found(index), (), (), (edited,))
    assert before.findings[0].github_evidence == ("first banner",)
    assert after.findings[0].github_evidence == ("edited banner",)
    assert after.findings[0].github_confirmation == f"{CONFIRMATION}-edited"
    assert after.findings[0].github_confirmed_candidate == (
        review_index.Candidate(OTHER_BASE, HEAD)
    )
    assert after.findings[0].disposition == "fixed"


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


def _write(tmp_path: Path, name: str, payload: object) -> Path:
    """Write one JSON fixture and return its path."""
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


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


def test_cli_find_passes_the_agreed_id_and_no_edit() -> None:
    """The find command forwards both selection options to the lookup."""
    pages = [[{"id": 7, "body": _index(7).body}, {"id": 8, "body": _index(8).body}]]
    agreed = _run_helper(
        "find", "--pr", "326", "--agreed-id", "8", stdin=json.dumps(pages)
    )
    assert agreed.returncode == 0, agreed.stderr
    assert json.loads(agreed.stdout)["comment_id"] == 8
    uneditable = _run_helper(
        "find", "--pr", "326", "--no-edit", stdin=json.dumps([[{"id": 7, "body": _index(7).body}]])
    )
    assert json.loads(uneditable.stdout)["action"] == review_index.COORDINATE


def test_cli_rebuild_reports_pending_drafts(tmp_path: Path) -> None:
    """The helper's rebuild command keeps unsent drafts pending."""
    pages = [[{"id": 7, "body": _index(7, rows=(_row(disposition=""),)).body}]]
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps(pages), encoding="utf-8")
    drafts_path = tmp_path / "drafts.json"
    drafts_path.write_text(
        json.dumps(
            [{"body": "unposted"}, {"body": "posted", "published_url": CONFIRMATION}]
        ),
        encoding="utf-8",
    )
    done = _run_helper(
        "rebuild", "--pr", "326", "--drafts", str(drafts_path), str(pages_path)
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["findings"][0]["disposition"] == review_index.UNKNOWN
    assert result["pending_drafts"] == [{"body": "unposted"}]
    assert result["lookup"]["state"] == review_index.FOUND


def test_cli_rebuild_passes_the_evidence_file(tmp_path: Path) -> None:
    """The rebuild command forwards retained evidence without inventing any."""
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(
        json.dumps([[{"id": 7, "body": _index(7, rows=(_row(),)).body}]]),
        encoding="utf-8",
    )
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(
        json.dumps([{"revision": BASE, "summary": "gates passed"}]),
        encoding="utf-8",
    )
    done = _run_helper(
        "rebuild", "--pr", "326", "--evidence", str(evidence_path), str(pages_path)
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["evidence"] == [
        {"revision": BASE, "summary": "gates passed"}
    ]


def test_cli_rebuild_uses_the_agreed_id_and_reports_competing(tmp_path: Path) -> None:
    """Competing recovery fails unless the agreed index is supplied."""
    pages = [[{"id": 7, "body": _index(7).body}, {"id": 8, "body": _index(8).body}]]
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps(pages), encoding="utf-8")
    conflict = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert conflict.returncode == 2
    assert "competing" in conflict.stderr
    agreed = _run_helper(
        "rebuild", "--pr", "326", "--agreed-id", "8", str(pages_path)
    )
    assert agreed.returncode == 0, agreed.stderr
    assert json.loads(agreed.stdout)["lookup"]["comment_id"] == 8
    missing = _run_helper(
        "find", "--pr", "326", "--agreed-id", "99", str(pages_path)
    )
    assert json.loads(missing.stdout)["state"] == review_index.AGREED_MISSING
    missing_rebuild = _run_helper(
        "rebuild", "--pr", "326", "--agreed-id", "99", str(pages_path)
    )
    assert missing_rebuild.returncode == 2
    assert "agreed index ID" in missing_rebuild.stderr


def test_cli_confirmation_reports_each_state(tmp_path: Path) -> None:
    """The confirmation command evaluates recovered findings for one candidate."""
    pages = [[{"id": 7, "body": _index(7, rows=(
        _row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),
        _row(source=f"{SOURCE}-2", confirmation="pending"),
    )).body}]]
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps(pages), encoding="utf-8")
    rebuilt = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert rebuilt.returncode == 0, rebuilt.stderr
    confirmed = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, stdin=rebuilt.stdout
    )
    assert confirmed.returncode == 0, confirmed.stderr
    assert [item["state"] for item in json.loads(confirmed.stdout)] == [
        review_index.CONFIRMED,
        review_index.PENDING,
    ]
    retargeted = _run_helper(
        "confirmation", "--base", OTHER_BASE, "--head", HEAD, stdin=rebuilt.stdout
    )
    assert json.loads(retargeted.stdout)[0]["state"] == review_index.STALE


def test_cli_confirmation_reports_a_conflict(tmp_path: Path) -> None:
    """The confirmation command surfaces a differing auxiliary pair."""
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
                "github_confirmation": CONFIRMATION,
                "github_confirmed_candidate": {
                    "base": OTHER_BASE,
                    "head": HEAD,
                },
            }
        ],
    )
    done = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        str(findings_path),
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)[0]["state"] == review_index.CONFLICTED


def test_cli_confirmation_outputs_the_label(tmp_path: Path) -> None:
    """Findings sharing a source remain distinguishable in the CLI output."""
    rows = (
        _row(label="(alpha)", confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),
        _row(label="(beta)", confirmation="pending"),
    )
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=rows).body}]],
    )
    rebuilt = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert rebuilt.returncode == 0, rebuilt.stderr
    confirmed = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, stdin=rebuilt.stdout
    )
    assert confirmed.returncode == 0, confirmed.stderr
    assert json.loads(confirmed.stdout) == [
        {
            "source": SOURCE,
            "label": "(alpha)",
            "state": review_index.CONFIRMED,
        },
        {
            "source": SOURCE,
            "label": "(beta)",
            "state": review_index.PENDING,
        },
    ]


@pytest.mark.parametrize(
    ("arguments", "payload", "message"),
    [
        (("find", "--pr", "326"), "{}", "expected a JSON list of comments"),
        (("find", "--pr", "326"), '[{"id": 1}, []]', "comment pages or a flat"),
        (("find", "--pr", "326"), '[[{"body": "x"}]]', "missing a numeric id"),
        (("rebuild", "--pr", "326"), "{}", "expected a JSON list of comments"),
        (("find",), "[]", "required"),
    ],
    ids=["non-list", "mixed-shapes", "missing-id", "rebuild-non-list", "missing-pr"],
)
def test_cli_rejects_malformed_input(
    arguments: tuple[str, ...], payload: str, message: str
) -> None:
    """Malformed input exits non-zero with a bounded diagnostic."""
    done = _run_helper(*arguments, stdin=payload)
    assert done.returncode != 0
    assert message in done.stderr


def test_cli_rebuild_accepts_github_findings_and_round_trips(tmp_path: Path) -> None:
    """A handoff rebuild reproduces findings and pending drafts exactly."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(),)).body}]],
    )
    drafts_path = _write(tmp_path, "drafts.json", [{"body": "unposted"}])
    findings_path = _write(
        tmp_path, "github-findings.json", [{"source": f"{SOURCE}-2"}]
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--drafts",
        str(drafts_path),
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    handoff_path = _write(tmp_path, "handoff.json", json.loads(first.stdout))
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--drafts",
        str(drafts_path),
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == json.loads(first.stdout)


def test_handoff_round_trip_preserves_auxiliary_evidence(
    tmp_path: Path,
) -> None:
    """A second recovery through the handoff keeps the supplied records."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(evidence="index evidence"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "github-findings.json",
        [
            {
                "source": SOURCE,
                "evidence": "later evidence",
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    handoff_path = _write(tmp_path, "handoff.json", json.loads(first.stdout))
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == json.loads(first.stdout)


def test_handoff_preserves_earlier_evidence_when_the_index_changes(
    tmp_path: Path,
) -> None:
    """Changing the index between recoveries keeps the earlier evidence."""
    first_pages = _write(
        tmp_path,
        "first.json",
        [[{"id": 7, "body": _index(7, rows=(_row(evidence="index A"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "github.json",
        [
            {
                "source": SOURCE,
                "evidence": "banner B",
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(first_pages),
    )
    assert first.returncode == 0, first.stderr
    handoff_path = _write(tmp_path, "handoff.json", json.loads(first.stdout))
    changed_pages = _write(
        tmp_path,
        "changed.json",
        [[{"id": 7, "body": _index(7, rows=(_row(evidence="index C"),)).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(changed_pages),
    )
    assert second.returncode == 0, second.stderr
    finding = json.loads(second.stdout)["findings"][0]
    assert finding["evidence"] == "index C"
    assert finding["github_evidence"] == ["index A", "banner B"]
    assert finding["github_confirmation"] == CONFIRMATION


def test_repeated_recovery_keeps_evidence_entries_stable() -> None:
    """Replaying a handoff deduplicates complete evidence observations."""
    index = _index(7, rows=(_row(evidence=""),))
    supplied = (
        review_index.Finding(
            SOURCE,
            evidence="one; two",
            github_evidence=("banner",),
        ),
    )
    first = review_index.rebuild_ledger(_found(index), (), (), supplied)
    second = review_index.rebuild_ledger(
        _found(index), (), (), first.findings
    )
    third = review_index.rebuild_ledger(
        _found(index), (), (), second.findings
    )
    assert second.findings[0].github_evidence == ("one; two", "banner")
    assert third.findings[0].github_evidence == ("one; two", "banner")


def test_cli_keeps_list_only_evidence_conflicted(tmp_path: Path) -> None:
    """A pair held only in github_confirmations still needs reconciliation."""
    unavailable = _write(
        tmp_path,
        "unavailable.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(
                    disposition="fixed",
                    evidence="",
                    confirmation="unavailable",
                ),
            ),
        ).body}]],
    )
    findings = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "disposition": "fixed",
                "confirmation": "unavailable",
                "github_confirmations": [
                    {
                        "url": CONFIRMATION,
                        "candidate": {"base": BASE, "head": HEAD},
                    }
                ],
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings),
        str(unavailable),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert any(
        "supplied auxiliary" in conflict for conflict in result["conflicts"]
    )
    assert result["findings"][0]["conflicted"] is True
    handoff = _write(tmp_path, "handoff.json", result)
    matching = _write(
        tmp_path,
        "matching.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(
                    disposition="fixed",
                    evidence="",
                    confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}",
                ),
            ),
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(matching),
    )
    assert second.returncode == 0, second.stderr
    ledger_path = _write(tmp_path, "ledger.json", json.loads(second.stdout))
    state = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(ledger_path)
    )
    assert state.returncode == 0, state.stderr
    assert json.loads(state.stdout)[0]["state"] == review_index.CONFLICTED


def test_cli_round_trips_an_auxiliary_state(tmp_path: Path) -> None:
    """An auxiliary state such as pending is not encoded as a pair URL."""
    pages = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(
                    disposition="fixed",
                    evidence="",
                    confirmation="pending",
                ),
            ),
        ).body}]],
    )
    findings = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "disposition": "fixed",
                "confirmation": "pending",
                "github_confirmation": "pending",
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings),
        str(pages),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert result["findings"][0]["github_confirmations"] == []
    handoff = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(pages),
    )
    assert second.returncode == 0, second.stderr
    assert (
        json.loads(second.stdout)["findings"][0]["github_confirmation"]
        == "pending"
    )


@pytest.mark.parametrize(
    "confirmation",
    [f"{CONFIRMATION} (not confirmed)", "http-not-a-url"],
    ids=["suffixed", "malformed"],
)
def test_cli_rejects_an_unsupported_response_url(
    tmp_path: Path, confirmation: str
) -> None:
    """A confirmation that is not a response URL is rejected."""
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": confirmation,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    done = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        str(findings_path),
    )
    assert done.returncode == 2
    assert "not a supported response URL" in done.stderr


def test_unindexed_finding_reports_conflicted() -> None:
    """A supplied finding with no index row never reports confirmed."""
    index = _index(7)
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.conflicted is True
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFLICTED
    )


def test_retained_auxiliary_conflict_is_persisted() -> None:
    """A bound auxiliary pair differing from the published pair is flagged."""
    index = _index(
        7, rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),)
    )
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=review_index.PENDING,
            github_confirmation=CONFIRMATION,
            github_confirmed_candidate=review_index.Candidate(OTHER_BASE, HEAD),
        ),
    )
    finding = review_index.rebuild_ledger(
        _found(index), (), (), github
    ).findings[0]
    assert finding.conflicted is True
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFLICTED
    )


def test_merge_rejects_duplicate_supplied_identities() -> None:
    """A repeated supplied identity fails before a lossy merge."""
    index = _index(7, rows=(_row(),))
    github = (
        review_index.Finding(SOURCE, evidence="one"),
        review_index.Finding(SOURCE, evidence="two"),
    )
    with pytest.raises(ValueError, match="duplicate supplied finding identity"):
        review_index.rebuild_ledger(_found(index), (), (), github)


def test_cli_rejects_duplicate_supplied_identities(tmp_path: Path) -> None:
    """The CLI refuses a duplicate handoff record with a bounded diagnostic."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(),)).body}]],
    )
    handoff_path = _write(
        tmp_path,
        "handoff.json",
        {
            "findings": [
                {"source": SOURCE, "evidence": "one"},
                {"source": SOURCE, "evidence": "two"},
            ]
        },
    )
    done = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert done.returncode == 2
    assert "duplicate supplied finding identity" in done.stderr


def test_confirmation_state_reports_a_conflict() -> None:
    """A differing auxiliary pair reports conflicted, never confirmed."""
    published = review_index.Candidate(BASE, HEAD)
    for supplied, supplied_candidate in (
        (CONFIRMATION, review_index.Candidate(OTHER_BASE, HEAD)),
        (CONFIRMATION, None),
    ):
        finding = review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=published,
            github_confirmation=supplied,
            github_confirmed_candidate=supplied_candidate,
        )
        assert (
            review_index.confirmation_state(finding, published)
            == review_index.CONFLICTED
        )
    plain = review_index.Finding(
        SOURCE, confirmation=CONFIRMATION, confirmed_candidate=published
    )
    assert (
        review_index.confirmation_state(plain, published)
        == review_index.CONFIRMED
    )


def test_confirmation_state_reports_conflict_before_state() -> None:
    """A persisted conflict is reported before pending or unavailable."""
    for confirmation in (review_index.PENDING, review_index.UNAVAILABLE):
        finding = review_index.Finding(
            SOURCE, confirmation=confirmation, conflicted=True
        )
        assert (
            review_index.confirmation_state(
                finding, review_index.Candidate(BASE, HEAD)
            )
            == review_index.CONFLICTED
        )


def test_unavailable_index_does_not_restore_an_old_confirmation(
    tmp_path: Path,
) -> None:
    """An old handoff cannot restore a confirmation over `unavailable`."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation="unavailable"),)
        ).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    rebuilt = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert rebuilt.returncode == 0, rebuilt.stderr
    result = json.loads(rebuilt.stdout)
    finding = result["findings"][0]
    assert finding["confirmation"] == review_index.UNAVAILABLE
    assert finding["github_confirmation"] == CONFIRMATION
    assert finding["conflicted"] is True
    confirmation = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        stdin=rebuilt.stdout,
    )
    assert confirmation.returncode == 0, confirmation.stderr
    assert json.loads(confirmation.stdout)[0]["state"] == (
        review_index.CONFLICTED
    )


def test_auxiliary_conflict_survives_an_index_update(tmp_path: Path) -> None:
    """A bound auxiliary observation against unavailable stays conflicted."""
    first_pages = _write(
        tmp_path,
        "first.json",
        [[{"id": 7, "body": _index(7, rows=(_row(confirmation="pending"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(first_pages),
    )
    assert first.returncode == 0, first.stderr
    result1 = json.loads(first.stdout)
    assert result1["findings"][0]["github_confirmation"] == CONFIRMATION
    handoff1 = _write(tmp_path, "handoff1.json", result1)
    unavailable_pages = _write(
        tmp_path,
        "unavailable.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation="unavailable"),)
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff1),
        str(unavailable_pages),
    )
    assert second.returncode == 0, second.stderr
    result2 = json.loads(second.stdout)
    assert result2["findings"][0]["confirmation"] == review_index.UNAVAILABLE
    assert result2["findings"][0]["conflicted"] is True
    assert any(
        "supplied auxiliary" in conflict for conflict in result2["conflicts"]
    )
    handoff2 = _write(tmp_path, "handoff2.json", result2)
    confirmed_pages = _write(
        tmp_path,
        "confirmed.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),),
        ).body}]],
    )
    third = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff2),
        str(confirmed_pages),
    )
    assert third.returncode == 0, third.stderr
    assert json.loads(third.stdout)["findings"][0]["conflicted"] is True
    confirmation = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        stdin=third.stdout,
    )
    assert confirmation.returncode == 0, confirmation.stderr
    assert json.loads(confirmation.stdout)[0]["state"] == (
        review_index.CONFLICTED
    )


def test_confirmation_state_honours_a_persisted_conflict() -> None:
    """A conflict flag keeps the state conflicted even when pairs now match."""
    finding = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
        github_confirmation=CONFIRMATION,
        github_confirmed_candidate=review_index.Candidate(BASE, HEAD),
        conflicted=True,
    )
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.CONFLICTED
    )


def test_confirmation_conflict_survives_an_index_update(tmp_path: Path) -> None:
    """An unresolved conflict remains effective after the index catches up."""
    first_pages = _write(
        tmp_path,
        "first.json",
        [[{"id": 7, "body": _index(7, rows=(_row(confirmation="pending"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": CONFIRMATION,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
                "github_confirmation": CONFIRMATION,
                "github_confirmed_candidate": {
                    "base": OTHER_BASE,
                    "head": HEAD,
                },
            }
        ],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(first_pages),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert result["findings"][0]["conflicted"] is True
    handoff_path = _write(tmp_path, "handoff.json", result)
    changed_pages = _write(
        tmp_path,
        "changed.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),),
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(changed_pages),
    )
    assert second.returncode == 0, second.stderr
    confirmation = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        stdin=second.stdout,
    )
    assert confirmation.returncode == 0, confirmation.stderr
    assert json.loads(confirmation.stdout)[0]["state"] == (
        review_index.CONFLICTED
    )


def test_merge_keeps_an_unbound_response_unpaired() -> None:
    """An unbound primary response does not acquire an auxiliary candidate."""
    index = _index(7, rows=(_row(confirmation="pending"),))
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=f"{CONFIRMATION}-primary",
            github_confirmation=CONFIRMATION,
            github_confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.github_confirmation == f"{CONFIRMATION}-primary"
    assert finding.github_confirmed_candidate is None
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "competing supplied confirmations" in conflict
    )
    assert CONFIRMATION in conflict
    assert BASE in conflict


def test_merge_reports_a_differing_supplied_disposition() -> None:
    """A supplied disposition that differs from the index is reported."""
    index = _index(7, rows=(_row(disposition="fixed"),))
    github = (review_index.Finding(SOURCE, disposition="rejected"),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert ledger.findings[0].disposition == "fixed"
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "supplied disposition" in conflict
    )
    assert "rejected" in conflict
    assert "fixed" in conflict


def test_merge_reports_and_retains_an_unknown_row_supplied_disposition() -> None:
    """A supplied disposition on an unknown row is reported and retained."""
    index = _index(7, rows=(_row(disposition="", evidence="", confirmation=""),))
    github = (review_index.Finding(SOURCE, disposition="fixed"),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.disposition == review_index.UNKNOWN
    assert finding.github_dispositions == ("fixed",)
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "supplied disposition" in conflict
    )
    assert "fixed" in conflict
    assert "unknown" in conflict


def test_handoff_keeps_a_retained_supplied_disposition() -> None:
    """Replaying a handoff keeps the auxiliary disposition stable."""
    index = _index(7, rows=(_row(disposition="", evidence="", confirmation=""),))
    supplied = (review_index.Finding(SOURCE, disposition="fixed"),)
    first = review_index.rebuild_ledger(_found(index), (), (), supplied)
    second = review_index.rebuild_ledger(
        _found(index), (), (), first.findings
    )
    assert second.findings[0].disposition == review_index.UNKNOWN
    assert second.findings[0].github_dispositions == ("fixed",)


def test_handoff_preserves_conflicting_dispositions_across_an_index_change() -> None:
    """Changing the index does not overwrite an earlier supplied disposition."""
    fixed = _index(7, rows=(_row(disposition="fixed"),))
    unknown = _index(
        7, rows=(_row(disposition="", evidence="", confirmation=""),)
    )
    supplied = (review_index.Finding(SOURCE, disposition="rejected"),)
    first = review_index.rebuild_ledger(_found(fixed), (), (), supplied)
    assert first.findings[0].disposition == "fixed"
    assert first.findings[0].github_dispositions == ("rejected",)
    same = review_index.rebuild_ledger(_found(fixed), (), (), first.findings)
    assert same.findings[0].github_dispositions == ("rejected",)
    assert any(
        "supplied disposition" in conflict for conflict in same.conflicts
    )
    second = review_index.rebuild_ledger(
        _found(unknown), (), (), first.findings
    )
    assert second.findings[0].disposition == review_index.UNKNOWN
    assert second.findings[0].github_dispositions == ("rejected", "fixed")
    assert any(
        "supplied disposition" in conflict for conflict in second.conflicts
    )
    third = review_index.rebuild_ledger(
        _found(unknown), (), (), second.findings
    )
    assert third.findings[0].github_dispositions == ("rejected", "fixed")
    assert any(
        "supplied disposition" in conflict for conflict in third.conflicts
    )


def test_handoff_preserves_competing_request_links() -> None:
    """A findings-list handoff keeps the competing supplied request link."""
    row = _index(7, rows=(_row(confirmation=f"pending: {REQUEST}"),))
    supplied = (review_index.Finding(SOURCE, request=f"{REQUEST}-2"),)
    first = review_index.rebuild_ledger(_found(row), (), (), supplied)
    assert first.findings[0].request == REQUEST
    assert first.findings[0].github_requests == (f"{REQUEST}-2",)
    second = review_index.rebuild_ledger(_found(row), (), (), first.findings)
    assert second.findings[0].github_requests == (f"{REQUEST}-2",)
    assert any(
        "competing request links" in conflict
        for conflict in second.conflicts
    )
    changed = _index(
        7, rows=(_row(confirmation=f"pending: {REQUEST}-3"),)
    )
    third = review_index.rebuild_ledger(
        _found(changed), (), (), second.findings
    )
    assert third.findings[0].request == f"{REQUEST}-3"
    assert third.findings[0].github_requests == (f"{REQUEST}-2", REQUEST)


def test_handoff_preserves_competing_confirmation_pairs() -> None:
    """A findings-list handoff keeps both competing supplied pairs."""
    row = _index(7, rows=(_row(confirmation="pending"),))
    primary = review_index.Candidate(BASE, HEAD)
    auxiliary = review_index.Candidate(OTHER_BASE, HEAD)
    supplied = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=primary,
            github_confirmation=f"{CONFIRMATION}-aux",
            github_confirmed_candidate=auxiliary,
        ),
    )
    first = review_index.rebuild_ledger(_found(row), (), (), supplied)
    pairs = {
        pair.url: pair.candidate
        for pair in first.findings[0].github_confirmations
    }
    assert pairs[CONFIRMATION] == primary
    assert pairs[f"{CONFIRMATION}-aux"] == auxiliary
    second = review_index.rebuild_ledger(
        _found(row), (), (), first.findings
    )
    assert {
        pair.url: pair.candidate
        for pair in second.findings[0].github_confirmations
    } == pairs


def test_merge_confirmation_retains_a_supplied_pair() -> None:
    """The confirmation unit reports and retains a supplied bound pair."""
    row = review_index.Finding(SOURCE)
    finding = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
    )
    outcome = review_index._merge_confirmation(row, finding)
    assert outcome.supplied_confirmation == CONFIRMATION
    assert outcome.supplied_candidate == review_index.Candidate(BASE, HEAD)
    assert outcome.aux_confirmation == CONFIRMATION
    assert outcome.conflicts[0].kind == "unavailable"
    assert "published confirmation unavailable" in (
        review_index._format_conflict(outcome.conflicts[0])
    )


def test_merge_disposition_keeps_the_published_state() -> None:
    """The disposition unit reports a difference without adopting it."""
    row = review_index.Finding(SOURCE, disposition="fixed")
    finding = review_index.Finding(SOURCE, disposition="rejected")
    conflicts, retained = review_index._merge_disposition(row, finding)
    assert retained == ("rejected",)
    assert conflicts[0].kind == "disposition"
    message = review_index._format_conflict(conflicts[0])
    assert "rejected" in message
    assert "fixed" in message


def test_merge_evidence_deduplicates_complete_entries() -> None:
    """The evidence unit deduplicates entries without splitting semicolons."""
    row = review_index.Finding(SOURCE, evidence="")
    finding = review_index.Finding(
        SOURCE,
        evidence="one; two",
        github_evidence=("one; two", "later"),
    )
    assert review_index._merge_evidence(row, finding) == (
        "one; two",
        "later",
    )


def test_merge_notes_unions_and_reports_differing_notes() -> None:
    """The notes unit keeps both observations and reports the difference."""
    row = review_index.Finding(SOURCE, confirmation_notes=("first",))
    finding = review_index.Finding(SOURCE, confirmation_notes=("second",))
    conflicts, notes = review_index._merge_notes(row, finding)
    assert notes == ("first", "second")
    assert "differing confirmation notes" in (
        review_index._format_conflict(conflicts[0])
    )


def test_merge_request_reports_competing_links() -> None:
    """The request unit reports both competing request links."""
    row = review_index.Finding(SOURCE, request=REQUEST)
    finding = review_index.Finding(SOURCE, request=f"{REQUEST}-2")
    conflicts, retained = review_index._merge_request(row, finding)
    assert retained == (f"{REQUEST}-2",)
    message = review_index._format_conflict(conflicts[0])
    assert REQUEST in message
    assert f"{REQUEST}-2" in message


def test_unavailable_conflict_reports_a_bound_supplied_pair() -> None:
    """An unavailable row reports the supplied bound confirmation."""
    row = review_index.Finding(SOURCE)
    finding = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
    )
    conflicts = review_index._unavailable_conflict(row, finding)
    assert "published confirmation unavailable" in (
        review_index._format_conflict(conflicts[0])
    )


def test_unavailable_conflict_reports_an_auxiliary_pair() -> None:
    """An unavailable row reports an auxiliary pair without a supplied one."""
    row = review_index.Finding(SOURCE)
    finding = review_index.Finding(
        SOURCE,
        github_confirmation=CONFIRMATION,
        github_confirmed_candidate=review_index.Candidate(BASE, HEAD),
    )
    conflicts = review_index._unavailable_conflict(row, finding)
    assert "supplied auxiliary" in review_index._format_conflict(conflicts[0])


def test_differing_conflict_requires_two_bound_pairs() -> None:
    """The differing-confirmation rule ignores unbound or equal pairs."""
    row = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
    )
    other = review_index.Finding(
        SOURCE,
        confirmation=f"{CONFIRMATION}-2",
        confirmed_candidate=review_index.Candidate(OTHER_BASE, HEAD),
    )
    assert review_index._differing_conflict(row, row) == ()
    assert "differs from published" in (
        review_index._format_conflict(
            review_index._differing_conflict(row, other)[0]
        )
    )


def test_supplied_pair_retains_an_unbound_http_response() -> None:
    """An unbound response URL is retained without a candidate."""
    row = review_index.Finding(SOURCE, confirmation=review_index.PENDING)
    finding = review_index.Finding(SOURCE, confirmation=CONFIRMATION)
    assert review_index._supplied_pair(row, finding) == (CONFIRMATION, None)


def test_competing_supplied_conflict_reports_two_pairs() -> None:
    """Two distinct supplied pairs are both named in the conflict."""
    finding = review_index.Finding(
        SOURCE,
        github_confirmation=f"{CONFIRMATION}-aux",
        github_confirmed_candidate=review_index.Candidate(BASE, HEAD),
    )
    conflicts = review_index._competing_supplied_conflict(
        finding,
        CONFIRMATION,
        review_index.Candidate(BASE, HEAD),
    )
    message = review_index._format_conflict(conflicts[0])
    assert "competing supplied confirmations" in message
    assert f"{CONFIRMATION}-aux" in message


def test_retained_aux_conflict_reports_a_differing_published_pair() -> None:
    """A retained auxiliary pair that differs from the published one is flagged."""
    row = review_index.Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=review_index.Candidate(BASE, HEAD),
    )
    finding = review_index.Finding(
        SOURCE,
        github_confirmation=f"{CONFIRMATION}-2",
        github_confirmed_candidate=review_index.Candidate(BASE, HEAD),
    )
    conflicts = review_index._retained_aux_conflict(row, finding, "")
    assert "retained auxiliary confirmation" in (
        review_index._format_conflict(conflicts[0])
    )


def test_merge_pair_keeps_the_published_row() -> None:
    """The pair orchestrator returns the row and its conflict records."""
    row = review_index.Finding(SOURCE, disposition="fixed")
    finding = review_index.Finding(SOURCE, disposition="rejected")
    merged, conflicts = review_index._merge_pair(row, finding)
    assert merged.disposition == "fixed"
    assert any("supplied disposition" in conflict for conflict in conflicts)


def test_row_finding_reads_one_table_row() -> None:
    """One table row becomes a finding with its published fields."""
    cells = review_index._cells(_row())
    assert cells is not None
    finding = review_index._row_finding(cells, set(), _row())
    assert finding.source == SOURCE
    assert finding.disposition == "fixed"
    assert finding.confirmation == review_index.PENDING


def test_notes_field_accepts_a_legacy_single_note() -> None:
    """The earlier single-note field becomes one observation."""
    assert review_index._notes_field({"confirmation_note": "note"}) == ("note",)


def test_candidate_field_rejects_a_missing_head() -> None:
    """A candidate mapping without both commits is rejected."""
    with pytest.raises(ValueError, match="missing base or head"):
        review_index._candidate_field(
            {"confirmed_candidate": {"base": BASE}},
            "confirmed_candidate",
        )


def test_finding_record_accepts_legacy_joined_evidence() -> None:
    """The earlier joined evidence string is retained as one observation."""
    finding = review_index._findings(
        [{"source": SOURCE, "github_evidence": "one; two"}]
    )[0]
    assert finding.github_evidence == ("one; two",)


def test_finding_record_reads_evidence_entries() -> None:
    """A recovered ledger's evidence list round-trips as separate entries."""
    finding = review_index._findings(
        [{"source": SOURCE, "github_evidence": ["one; two", "later"]}]
    )[0]
    assert finding.github_evidence == ("one; two", "later")


def test_finding_record_rejects_malformed_evidence() -> None:
    """A non-string evidence entry is rejected rather than coerced."""
    with pytest.raises(ValueError, match="github_evidence"):
        review_index._findings([{"source": SOURCE, "github_evidence": [1]}])


def test_finding_record_accepts_legacy_auxiliary_disposition() -> None:
    """The earlier single auxiliary disposition becomes one observation."""
    finding = review_index._findings(
        [{"source": SOURCE, "github_disposition": "fixed"}]
    )[0]
    assert finding.github_dispositions == ("fixed",)


def test_finding_record_reads_auxiliary_lists() -> None:
    """A recovered ledger round-trips dispositions, requests and pairs."""
    finding = review_index._findings(
        [
            {
                "source": SOURCE,
                "github_dispositions": ["rejected", "fixed"],
                "github_requests": [REQUEST],
                "github_confirmations": [
                    {
                        "url": CONFIRMATION,
                        "candidate": {"base": BASE, "head": HEAD},
                    }
                ],
            }
        ]
    )[0]
    assert finding.github_dispositions == ("rejected", "fixed")
    assert finding.github_requests == (REQUEST,)
    assert finding.github_confirmations == (
        review_index.ConfirmationPair(
            CONFIRMATION, review_index.Candidate(BASE, HEAD)
        ),
    )


def test_finding_record_rejects_a_malformed_confirmation_pair() -> None:
    """A retained pair must carry a supported response URL."""
    with pytest.raises(ValueError, match="github_confirmations"):
        review_index._findings(
            [{"source": SOURCE, "github_confirmations": [{"url": "nope"}]}]
        )


def test_conflict_records_render_separately_from_policy() -> None:
    """Policy returns conflict records and one formatter renders them."""
    row = review_index.Finding(SOURCE, disposition="fixed", request=REQUEST)
    finding = review_index.Finding(
        SOURCE, disposition="rejected", request=f"{REQUEST}-2"
    )
    disposition_records, _ = review_index._merge_disposition(row, finding)
    assert disposition_records[0].kind == "disposition"
    message = review_index._format_conflict(disposition_records[0])
    assert "rejected" in message
    assert "fixed" in message
    request_records, _ = review_index._merge_request(row, finding)
    assert request_records[0].kind == "request"
    message = review_index._format_conflict(request_records[0])
    assert REQUEST in message
    assert f"{REQUEST}-2" in message


def test_merge_reports_an_edited_response_candidate() -> None:
    """An edited response candidate is reported against the published pair."""
    index = _index(
        7, rows=(_row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),)
    )
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(OTHER_BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert ledger.findings[0].confirmed_candidate == (
        review_index.Candidate(BASE, HEAD)
    )
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "supplied confirmation" in conflict
    )
    assert BASE in conflict
    assert OTHER_BASE in conflict


def test_merge_retains_an_unbound_response() -> None:
    """A response URL without a candidate is retained but stays unconfirmed."""
    index = _index(7, rows=(_row(confirmation="pending"),))
    github = (review_index.Finding(SOURCE, confirmation=CONFIRMATION),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    finding = ledger.findings[0]
    assert finding.confirmation == review_index.PENDING
    assert finding.github_confirmation == CONFIRMATION
    assert finding.github_confirmed_candidate is None
    assert (
        review_index.confirmation_state(
            finding, review_index.Candidate(BASE, HEAD)
        )
        == review_index.PENDING
    )


def test_merge_reports_competing_request_links() -> None:
    """Distinct index and supplied requests are both reported."""
    index = _index(7, rows=(_row(confirmation=f"pending: {REQUEST}"),))
    github = (review_index.Finding(SOURCE, request=f"{REQUEST}-2"),)
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    assert ledger.findings[0].request == REQUEST
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "competing request links" in conflict
    )
    assert REQUEST in conflict
    assert f"{REQUEST}-2" in conflict


def test_handoff_preserves_competing_request_conflicts(tmp_path: Path) -> None:
    """A competing request conflict survives another rebuild."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation=f"pending: {REQUEST}"),)
        ).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [{"source": SOURCE, "request": f"{REQUEST}-2"}],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert any(
        "competing request links" in conflict
        for conflict in result["conflicts"]
    )
    handoff_path = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == result


def test_handoff_retains_an_unbound_response(tmp_path: Path) -> None:
    """An unbound response URL survives a handoff without confirming."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(confirmation="pending"),)).body}]],
    )
    findings_path = _write(
        tmp_path,
        "findings.json",
        [{"source": SOURCE, "confirmation": CONFIRMATION}],
    )
    first = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    finding = result["findings"][0]
    assert finding["confirmation"] == review_index.PENDING
    assert finding["github_confirmation"] == CONFIRMATION
    assert finding["github_confirmed_candidate"] is None
    handoff_path = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == result


def test_merge_reports_the_same_response_with_different_candidates() -> None:
    """A changed candidate for one response URL is a conflict, not a silent edit."""
    index = _index(7, rows=(_row(),))
    github = (
        review_index.Finding(
            SOURCE,
            confirmation=CONFIRMATION,
            confirmed_candidate=review_index.Candidate(OTHER_BASE, HEAD),
            github_confirmation=CONFIRMATION,
            github_confirmed_candidate=review_index.Candidate(BASE, HEAD),
        ),
    )
    ledger = review_index.rebuild_ledger(_found(index), (), (), github)
    conflict = next(
        conflict
        for conflict in ledger.conflicts
        if "competing supplied confirmations" in conflict
    )
    assert BASE in conflict
    assert OTHER_BASE in conflict


def test_handoff_reports_competing_supplied_confirmations(
    tmp_path: Path,
) -> None:
    """Conflicting supplied responses are preserved and reported, not dropped."""
    pages_path = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(7, rows=(_row(),)).body}]],
    )
    handoff_path = _write(
        tmp_path,
        "handoff.json",
        [
            {
                "source": SOURCE,
                "confirmation": f"{CONFIRMATION}-new",
                "confirmed_candidate": {"base": OTHER_BASE, "head": HEAD},
                "github_confirmation": f"{CONFIRMATION}-old",
                "github_confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    done = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    finding = result["findings"][0]
    assert finding["github_confirmation"] == f"{CONFIRMATION}-new"
    conflict = next(
        conflict
        for conflict in result["conflicts"]
        if "competing supplied confirmations" in conflict
    )
    assert BASE in conflict
    assert OTHER_BASE in conflict
    handoff_path = _write(tmp_path, "handoff.json", result)
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff_path),
        str(pages_path),
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == result


@pytest.mark.parametrize(
    "confirmation",
    ["", review_index.PENDING, f"pending: {REQUEST}"],
    ids=["empty", "pending", "pending-with-request"],
)
def test_cli_rejects_a_contradictory_confirmation(
    tmp_path: Path, confirmation: str
) -> None:
    """A state or empty response with a candidate is rejected, not confirmed."""
    findings_path = _write(
        tmp_path,
        "findings.json",
        [
            {
                "source": SOURCE,
                "confirmation": confirmation,
                "confirmed_candidate": {"base": BASE, "head": HEAD},
            }
        ],
    )
    done = _run_helper(
        "confirmation",
        "--base",
        BASE,
        "--head",
        HEAD,
        str(findings_path),
    )
    assert done.returncode == 2
    assert "contradictory" in done.stderr


def test_cli_rejects_a_non_object_draft_record(tmp_path: Path) -> None:
    """A non-object draft is reported rather than silently dropped."""
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps([]), encoding="utf-8")
    drafts_path = tmp_path / "drafts.json"
    drafts_path.write_text(json.dumps(["junk"]), encoding="utf-8")
    done = _run_helper(
        "rebuild", "--pr", "326", "--drafts", str(drafts_path), str(pages_path)
    )
    assert done.returncode == 2
    assert "draft record" in done.stderr


def test_cli_rejects_a_non_list_drafts_file(tmp_path: Path) -> None:
    """A drafts document that is not a list is reported, not ignored."""
    pages_path = tmp_path / "pages.json"
    pages_path.write_text(json.dumps([]), encoding="utf-8")
    drafts_path = tmp_path / "drafts.json"
    drafts_path.write_text(json.dumps({}), encoding="utf-8")
    done = _run_helper(
        "rebuild", "--pr", "326", "--drafts", str(drafts_path), str(pages_path)
    )
    assert done.returncode == 2
    assert "expected a JSON list of drafts" in done.stderr