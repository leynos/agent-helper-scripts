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
    REQUEST_ALT,
    REQUEST_THIRD,
)

from review_index_types import (
    CONFIRMED,
    PENDING,
    Candidate,
    ConfirmationPair,
    Finding,
)

from review_index_domain import (
    confirmation_state,
    merge_confirmation,
    merge_disposition,
    merge_evidence,
    merge_notes,
    merge_request,
    merge_pair,
    unavailable_conflict,
    differing_conflict,
    supplied_pair,
    competing_supplied_conflict,
    retained_aux_conflict,
    merge_findings,
)

from review_index_parser import (
    cells,
    row_finding,
)

from review_index_messages import (
    format_conflict,
)

from review_index_records import (
    drafts_from_payload,
    findings_from_payload,
    candidate_field,
    notes_field,
)


def test_merge_confirmation_retains_a_supplied_pair() -> None:
    """The confirmation unit reports and retains a supplied bound pair."""
    row = Finding(SOURCE)
    finding = Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=Candidate(BASE, HEAD),
    )
    outcome = merge_confirmation(row, finding)
    assert outcome.supplied_confirmation == CONFIRMATION
    assert outcome.supplied_candidate == Candidate(BASE, HEAD)
    assert outcome.aux_confirmation == CONFIRMATION
    assert outcome.conflicts[0].kind == "unavailable"
    assert "published confirmation unavailable" in (
        format_conflict(outcome.conflicts[0])
    )


def test_merge_disposition_keeps_the_published_state() -> None:
    """The disposition unit reports a difference without adopting it."""
    row = Finding(SOURCE, disposition="fixed")
    finding = Finding(SOURCE, disposition="rejected")
    conflicts, retained = merge_disposition(row, finding)
    assert retained == ("rejected",)
    assert conflicts[0].kind == "disposition"
    message = format_conflict(conflicts[0])
    assert "rejected" in message
    assert "fixed" in message


def test_merge_evidence_deduplicates_complete_entries() -> None:
    """The evidence unit deduplicates entries without splitting semicolons."""
    row = Finding(SOURCE, evidence="")
    finding = Finding(
        SOURCE,
        evidence="one; two",
        github_evidence=("one; two", "later"),
    )
    assert merge_evidence(row, finding) == (
        "one; two",
        "later",
    )


def test_merge_notes_unions_and_reports_differing_notes() -> None:
    """The notes unit keeps both observations and reports the difference."""
    row = Finding(SOURCE, confirmation_notes=("first",))
    finding = Finding(SOURCE, confirmation_notes=("second",))
    conflicts, notes = merge_notes(row, finding)
    assert notes == ("first", "second")
    assert "differing confirmation notes" in (
        format_conflict(conflicts[0])
    )


def test_merge_request_reports_competing_links() -> None:
    """The request unit reports both competing request links."""
    row = Finding(SOURCE, request=REQUEST)
    finding = Finding(SOURCE, request=REQUEST_ALT)
    conflicts, retained = merge_request(row, finding)
    assert retained == (REQUEST_ALT,)
    message = format_conflict(conflicts[0])
    assert REQUEST in message
    assert REQUEST_ALT in message


def test_unavailable_conflict_reports_a_bound_supplied_pair() -> None:
    """An unavailable row reports the supplied bound confirmation."""
    row = Finding(SOURCE)
    finding = Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=Candidate(BASE, HEAD),
    )
    conflicts = unavailable_conflict(row, finding)
    assert "published confirmation unavailable" in (
        format_conflict(conflicts[0])
    )


def test_unavailable_conflict_reports_an_auxiliary_pair() -> None:
    """An unavailable row reports an auxiliary pair without a supplied one."""
    row = Finding(SOURCE)
    finding = Finding(
        SOURCE,
        github_confirmation=CONFIRMATION,
        github_confirmed_candidate=Candidate(BASE, HEAD),
    )
    conflicts = unavailable_conflict(row, finding)
    assert "supplied auxiliary" in format_conflict(conflicts[0])


def test_differing_conflict_requires_two_bound_pairs() -> None:
    """The differing-confirmation rule ignores unbound or equal pairs."""
    row = Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=Candidate(BASE, HEAD),
    )
    other = Finding(
        SOURCE,
        confirmation=f"{CONFIRMATION}-2",
        confirmed_candidate=Candidate(OTHER_BASE, HEAD),
    )
    assert differing_conflict(row, row) == ()
    assert "differs from published" in (
        format_conflict(
            differing_conflict(row, other)[0]
        )
    )


def test_supplied_pair_retains_an_unbound_http_response() -> None:
    """An unbound response URL is retained without a candidate."""
    row = Finding(SOURCE, confirmation=PENDING)
    finding = Finding(SOURCE, confirmation=CONFIRMATION)
    assert supplied_pair(row, finding) == (CONFIRMATION, None)


def test_competing_supplied_conflict_reports_two_pairs() -> None:
    """Two distinct supplied pairs are both named in the conflict."""
    finding = Finding(
        SOURCE,
        github_confirmation=f"{CONFIRMATION}-aux",
        github_confirmed_candidate=Candidate(BASE, HEAD),
    )
    conflicts = competing_supplied_conflict(
        finding,
        CONFIRMATION,
        Candidate(BASE, HEAD),
    )
    message = format_conflict(conflicts[0])
    assert "competing supplied confirmations" in message
    assert f"{CONFIRMATION}-aux" in message


def test_retained_aux_conflict_reports_a_differing_published_pair() -> None:
    """A retained auxiliary pair that differs from the published one is flagged."""
    row = Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=Candidate(BASE, HEAD),
    )
    finding = Finding(
        SOURCE,
        github_confirmation=f"{CONFIRMATION}-2",
        github_confirmed_candidate=Candidate(BASE, HEAD),
    )
    conflicts = retained_aux_conflict(row, finding, "")
    assert "retained auxiliary confirmation" in (
        format_conflict(conflicts[0])
    )


def test_merge_pair_keeps_the_published_row() -> None:
    """The pair orchestrator returns the row and its conflict records."""
    row = Finding(SOURCE, disposition="fixed")
    finding = Finding(SOURCE, disposition="rejected")
    merged, conflicts = merge_pair(row, finding)
    assert merged.disposition == "fixed"
    assert any(
        "supplied disposition" in format_conflict(conflict)
        for conflict in conflicts
    )


def test_row_finding_reads_one_table_row() -> None:
    """One table row becomes a finding with its published fields."""
    row_cells = cells(_row())
    assert row_cells is not None
    finding = row_finding(row_cells, set(), _row())
    assert finding.source == SOURCE
    assert finding.disposition == "fixed"
    assert finding.confirmation == PENDING


def test_notes_field_accepts_a_legacy_single_note() -> None:
    """The earlier single-note field becomes one observation."""
    assert notes_field({"confirmation_note": "note"}) == ("note",)


def test_candidate_field_rejects_a_missing_head() -> None:
    """A candidate mapping without both commits is rejected."""
    with pytest.raises(ValueError, match="missing base or head"):
        candidate_field(
            {"confirmed_candidate": {"base": BASE}},
            "confirmed_candidate",
        )


def test_finding_record_accepts_legacy_joined_evidence() -> None:
    """The earlier joined evidence string is retained as one observation."""
    finding = findings_from_payload(
        [{"source": SOURCE, "github_evidence": "one; two"}]
    )[0]
    assert finding.github_evidence == ("one; two",)


def test_finding_record_reads_evidence_entries() -> None:
    """A recovered ledger's evidence list round-trips as separate entries."""
    finding = findings_from_payload(
        [{"source": SOURCE, "github_evidence": ["one; two", "later"]}]
    )[0]
    assert finding.github_evidence == ("one; two", "later")


def test_finding_record_rejects_malformed_evidence() -> None:
    """A non-string evidence entry is rejected rather than coerced."""
    with pytest.raises(ValueError, match="github_evidence"):
        findings_from_payload([{"source": SOURCE, "github_evidence": [1]}])


def test_finding_record_accepts_legacy_auxiliary_disposition() -> None:
    """The earlier single auxiliary disposition becomes one observation."""
    finding = findings_from_payload(
        [{"source": SOURCE, "github_disposition": "fixed"}]
    )[0]
    assert finding.github_dispositions == ("fixed",)


def test_finding_record_rejects_a_non_string_legacy_disposition() -> None:
    """A malformed legacy auxiliary disposition is rejected."""
    with pytest.raises(ValueError, match="github_disposition"):
        findings_from_payload([{"source": SOURCE, "github_disposition": 5}])


def test_finding_record_reads_auxiliary_lists() -> None:
    """A recovered ledger round-trips dispositions, requests and pairs."""
    finding = findings_from_payload(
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
        ConfirmationPair(
            CONFIRMATION, Candidate(BASE, HEAD)
        ),
    )


def test_finding_record_rejects_a_malformed_confirmation_pair() -> None:
    """A retained pair must carry a supported response URL."""
    with pytest.raises(ValueError, match="github_confirmations"):
        findings_from_payload(
            [{"source": SOURCE, "github_confirmations": [{"url": "nope"}]}]
        )


def test_conflict_records_render_separately_from_policy() -> None:
    """Policy returns conflict records and one formatter renders them."""
    row = Finding(SOURCE, disposition="fixed", request=REQUEST)
    finding = Finding(
        SOURCE, disposition="rejected", request=REQUEST_ALT
    )
    disposition_records, _ = merge_disposition(row, finding)
    assert disposition_records[0].kind == "disposition"
    message = format_conflict(disposition_records[0])
    assert "rejected" in message
    assert "fixed" in message
    request_records, _ = merge_request(row, finding)
    assert request_records[0].kind == "request"
    message = format_conflict(request_records[0])
    assert REQUEST in message
    assert REQUEST_ALT in message


def test_finding_record_rejects_a_non_string_request() -> None:
    """A JSON object request is a field error, not a merge crash."""
    with pytest.raises(ValueError, match="request"):
        findings_from_payload([{"source": SOURCE, "request": {}}])


def test_finding_record_rejects_a_non_string_disposition() -> None:
    """A JSON null disposition is not converted to the text None."""
    with pytest.raises(ValueError, match="disposition"):
        findings_from_payload([{"source": SOURCE, "disposition": None}])


def test_finding_record_rejects_non_string_evidence() -> None:
    """A JSON null evidence value is not converted to the text None."""
    with pytest.raises(ValueError, match="evidence"):
        findings_from_payload([{"source": SOURCE, "evidence": None}])


def test_finding_record_requires_a_json_boolean_conflict() -> None:
    """A string such as false must not set the conflict flag."""
    with pytest.raises(ValueError, match="conflicted"):
        findings_from_payload([{"source": SOURCE, "conflicted": "false"}])


def test_draft_parser_normalizes_an_empty_permalink() -> None:
    """An empty permalink leaves the draft pending."""
    drafts = drafts_from_payload([{"body": "x", "published_url": ""}])
    assert drafts[0].published_url is None


def test_draft_parser_rejects_a_non_string_permalink() -> None:
    """A non-string permalink is a field error."""
    with pytest.raises(ValueError, match="published_url"):
        drafts_from_payload([{"body": "x", "published_url": 5}])


def test_pending_auxiliary_state_does_not_compete_with_a_bound_response() -> None:
    """An auxiliary pending state is not a second response pair."""
    finding = Finding(
        SOURCE,
        confirmation=CONFIRMATION,
        confirmed_candidate=Candidate(BASE, HEAD),
        github_confirmation=PENDING,
    )
    assert (
        confirmation_state(finding, Candidate(BASE, HEAD)) == CONFIRMED
    )


def test_merge_findings_returns_structured_conflicts() -> None:
    """The merge policy returns records, not rendered messages."""
    row = Finding(SOURCE, disposition="fixed")
    supplied = Finding(SOURCE, disposition="rejected")
    merged, conflicts = merge_findings((row,), (supplied,))
    assert merged[0].disposition == "fixed"
    assert conflicts[0].kind == "disposition"
