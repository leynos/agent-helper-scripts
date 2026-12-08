"""Focused unit tests for review-index reconciliation rules."""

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


def test_finding_record_rejects_a_non_string_legacy_disposition() -> None:
    """A malformed legacy auxiliary disposition is rejected."""
    with pytest.raises(ValueError, match="github_disposition"):
        review_index._findings([{"source": SOURCE, "github_disposition": 5}])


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
