"""Lookup and Markdown parsing tests for the review-index helper."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from review_index_test_support import (
    BASE,
    CONFIRMATION,
    HEAD,
    OTHER_BASE,
    REQUEST,
    ROW,
    SOURCE,
    _comment,
    _found,
    _index,
    _row,
    _run_helper,
    _write,
    review_index,
)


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
