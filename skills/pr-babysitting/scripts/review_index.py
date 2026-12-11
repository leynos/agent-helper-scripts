#!/usr/bin/env python3
"""Locate, recover and reconcile the published pull-request review index.

The ``pr-babysitting`` skill keeps one maintained issue comment as the
published review index and a local scratch ledger for coordination. This
entry point performs the mechanical part an agent would otherwise re-derive:
locate the one index comment across paginated GitHub comment pages, decide
whether to create, update or coordinate, rebuild a lost ledger from the index
table, and report whether a confirmation still covers the candidate under
assessment.

Input uses the JSON shapes GitHub's issue-comment API returns, so this adds no
new serialization. The helper never posts or edits anything. Feed it the
output of ``gh api --paginate --slurp .../issues/<n>/comments`` and apply the
result through the documented comment routes.

The command accepts a full-ledger handoff as the ``--github-findings`` input:
its ``findings`` list is reconciled and its ``conflicts`` list is carried as
prior conflict messages. A separate ``--prior-conflicts`` input accepts either a bare list of messages or an
object whose ``conflicts`` field is such a list. The other modules own parsing, recovery,
policy, rendering and JSON conversion.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
from pathlib import Path
import sys

from review_index_confirmation import confirmation_state
from review_index_github import find_index
from review_index_parser import parse_index_table
from review_index_payloads import ledger_payload, lookup_payload
from review_index_records import (
    NO_GITHUB_FINDINGS,
    NO_PRIOR_CONFLICTS,
    combine_prior_conflicts,
    comment_pages,
    drafts_from_payload,
    evidence_from_payload,
    findings_from_payload,
)
from review_index_recovery import rebuild_ledger
from review_index_types import FOUND, Candidate


def _read_json(source: str) -> object:
    """Read one JSON document from a path, or from standard input for ``-``."""
    if source == "-":
        return json.load(sys.stdin)
    return json.loads(Path(source).read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    """Run one lookup, recovery or confirmation command and print its JSON."""
    parser = argparse.ArgumentParser(
        prog="review_index.py",
        description="Locate or recover the published PR review index.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    find = commands.add_parser("find", help="Locate the maintained index.")
    find.add_argument("--pr", type=int, required=True)
    find.add_argument("--agreed-id", type=int)
    find.add_argument("--no-edit", action="store_true")
    find.add_argument("pages", nargs="?", default="-")

    rebuild = commands.add_parser("rebuild", help="Rebuild a lost local ledger.")
    rebuild.add_argument("--pr", type=int, required=True)
    rebuild.add_argument("--agreed-id", type=int)
    rebuild.add_argument("--drafts")
    rebuild.add_argument("--evidence")
    rebuild.add_argument("--github-findings")
    rebuild.add_argument("--prior-conflicts")
    rebuild.add_argument("--no-edit", action="store_true")
    rebuild.add_argument("pages", nargs="?", default="-")

    confirm = commands.add_parser(
        "confirmation", help="Report confirmation state for recovered findings."
    )
    confirm.add_argument("--base", required=True)
    confirm.add_argument("--head", required=True)
    confirm.add_argument("findings", nargs="?", default="-")

    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "confirmation":
            candidate = Candidate(arguments.base, arguments.head)
            states = [
                {
                    "source": finding.source,
                    "label": finding.label,
                    "state": confirmation_state(finding, candidate),
                }
                for finding in findings_from_payload(_read_json(arguments.findings))
            ]
            print(json.dumps(states, indent=2, sort_keys=True))
            return 0
        pages = comment_pages(_read_json(arguments.pages))
        if arguments.command == "find":
            lookup = find_index(
                pages,
                arguments.pr,
                agreed_comment_id=arguments.agreed_id,
                can_edit=not arguments.no_edit,
            )
            print(json.dumps(lookup_payload(lookup), indent=2, sort_keys=True))
            return 0
        lookup = find_index(
            pages,
            arguments.pr,
            agreed_comment_id=arguments.agreed_id,
            can_edit=not arguments.no_edit,
        )
        drafts = (
            drafts_from_payload(_read_json(arguments.drafts)) if arguments.drafts else ()
        )
        evidence = (
            evidence_from_payload(_read_json(arguments.evidence))
            if arguments.evidence
            else ()
        )
        github_payload = (
            _read_json(arguments.github_findings)
            if arguments.github_findings
            else NO_GITHUB_FINDINGS
        )
        github_findings = (
            findings_from_payload(github_payload)
            if github_payload is not NO_GITHUB_FINDINGS
            else ()
        )
        prior_payload = (
            _read_json(arguments.prior_conflicts)
            if arguments.prior_conflicts
            else NO_PRIOR_CONFLICTS
        )
        prior_conflicts = combine_prior_conflicts(
            github_payload, prior_payload
        )
        index_findings = (
            parse_index_table(lookup.comment.body)
            if lookup.state == FOUND and lookup.comment is not None
            else ()
        )
        ledger = rebuild_ledger(
            lookup.state,
            lookup.action,
            drafts,
            evidence,
            github_findings,
            prior_conflicts,
            index_findings=index_findings,
        )
        payload = ledger_payload(ledger)
        payload["lookup"] = lookup_payload(lookup)
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    except (ValueError, OSError) as error:
        print(f"review_index: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())