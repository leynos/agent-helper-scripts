"""CLI JSON handoff round-trip tests for the review-index helper.

The module covers findings-list and full-ledger handoffs, persisted conflicts
and restoration through the command line. It exercises the shipped
``review_index.py`` entry point and the recovery, merge and confirmation
modules through the shared subprocess helper.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from review_index_test_support import (
    BASE,
    HEAD,
    OTHER_BASE,
    SOURCE,
    CONFIRMATION,
    REQUEST,
    REQUEST_ALT,
    _index,
    _row,
    _run_helper,
    _write,
)

from review_index_types import (
    CONFIRMED,
    CONFLICTED,
    PENDING,
)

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


@pytest.mark.parametrize(
    ("finding", "message"),
    [
        ({}, "source is missing"),
        ({"source": None}, "source is not a string"),
        ({"source": 5}, "source is not a string"),
        ({"source": "https:///pull/326"}, "not a supported response URL"),
    ],
    ids=["missing", "null", "number", "hostless"],
)
def test_cli_rebuild_rejects_an_unusable_handoff_source(
    tmp_path: Path, finding: dict[str, object], message: str
) -> None:
    """A retained handoff finding without a followable source is rejected."""
    pages_path = _write(
        tmp_path, "pages.json", [[{"id": 7, "body": _index(7).body}]]
    )
    findings_path = _write(
        tmp_path, "github-findings.json", {"findings": [finding]}
    )
    done = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(findings_path),
        str(pages_path),
    )
    assert done.returncode == 2
    assert message in done.stderr
    assert done.stdout == ""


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
    assert json.loads(state.stdout)[0]["state"] == CONFLICTED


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
        [{"source": SOURCE, "request": REQUEST_ALT}],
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
    assert finding["confirmation"] == PENDING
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


def test_cli_serialized_handoff_clears_a_missing_row(
    tmp_path: Path,
) -> None:
    """A clean missing-row finding confirms after the exact row returns."""
    empty = _write(
        tmp_path,
        "empty.json",
        [[{"id": 7, "body": _index(7).body}]],
    )
    findings = _write(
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
        str(findings),
        str(empty),
    )
    assert first.returncode == 0, first.stderr
    first_result = json.loads(first.stdout)
    assert first_result["findings"][0]["missing_index_row"] is True
    handoff = _write(
        tmp_path, "handoff.json", {"findings": first_result["findings"]}
    )
    restored = _write(
        tmp_path,
        "restored.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),
            ),
        ).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(restored),
    )
    assert second.returncode == 0, second.stderr
    second_result = json.loads(second.stdout)
    assert second_result["findings"][0]["missing_index_row"] is False
    assert second_result["findings"][0]["conflicted"] is False
    ledger_path = _write(tmp_path, "ledger.json", second_result)
    state = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(ledger_path)
    )
    assert state.returncode == 0, state.stderr
    assert json.loads(state.stdout)[0]["state"] == CONFIRMED


def test_cli_serialized_handoff_keeps_a_persisted_conflict(
    tmp_path: Path,
) -> None:
    """A persisted conflict survives a missing row and restored exact pair."""
    unavailable = _write(
        tmp_path,
        "unavailable.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(_row(confirmation="unavailable"),),
        ).body}]],
    )
    findings = _write(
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
        str(findings),
        str(unavailable),
    )
    assert first.returncode == 0, first.stderr
    first_result = json.loads(first.stdout)
    assert first_result["findings"][0]["conflicted"] is True
    handoff = _write(
        tmp_path, "handoff.json", {"findings": first_result["findings"]}
    )
    empty = _write(
        tmp_path,
        "empty.json",
        [[{"id": 7, "body": _index(7).body}]],
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(empty),
    )
    assert second.returncode == 0, second.stderr
    second_result = json.loads(second.stdout)
    assert second_result["findings"][0]["missing_index_row"] is True
    assert second_result["findings"][0]["conflicted"] is True
    handoff2 = _write(
        tmp_path, "handoff2.json", {"findings": second_result["findings"]}
    )
    restored = _write(
        tmp_path,
        "restored.json",
        [[{"id": 7, "body": _index(
            7,
            rows=(
                _row(confirmation=f"{CONFIRMATION} for {BASE}..{HEAD}"),
            ),
        ).body}]],
    )
    third = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff2),
        str(restored),
    )
    assert third.returncode == 0, third.stderr
    third_result = json.loads(third.stdout)
    assert third_result["findings"][0]["missing_index_row"] is False
    assert third_result["findings"][0]["conflicted"] is True
    assert third_result["conflicts"] == []
    ledger_path = _write(tmp_path, "ledger.json", third_result)
    state = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, str(ledger_path)
    )
    assert state.returncode == 0, state.stderr
    assert json.loads(state.stdout)[0]["state"] == CONFLICTED


def test_cli_handoff_keeps_a_scalar_only_response_conflicted(
    tmp_path: Path,
) -> None:
    """A scalar-only unbound response stays conflicted across a JSON handoff."""
    pages = _write(
        tmp_path,
        "pages.json",
        [[{"id": 7, "body": _index(
            7, rows=(_row(confirmation="unavailable"),)
        ).body}]],
    )
    findings = _write(
        tmp_path,
        "findings.json",
        [{"source": SOURCE, "github_confirmation": CONFIRMATION}],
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
    assert result["findings"][0]["conflicted"] is True
    assert len(result["conflicts"]) == 1
    handoff = _write(
        tmp_path, "handoff.json", {"findings": result["findings"]}
    )
    second = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--github-findings",
        str(handoff),
        str(pages),
    )
    assert second.returncode == 0, second.stderr
    second_result = json.loads(second.stdout)
    assert second_result["findings"][0]["conflicted"] is True
    assert second_result["conflicts"] == result["conflicts"]
