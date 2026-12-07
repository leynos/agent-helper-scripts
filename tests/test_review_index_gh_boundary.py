"""End-to-end tests for the review-index helper over recorded `gh` output.

The tests invoke a recorded `gh` stand-in as a subprocess, parse the paginated
JSON it prints exactly as `gh api --paginate --slurp` would, and feed that
output to the shipped helper's command line. The stand-in records every
invocation, so a passing test proves the helper read a real command boundary
rather than a local fixture object.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from review_index_test_support import HELPER


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "review-index-gh"
SHIM = FIXTURE / "gh"
ROUTE = "repos/leynos/agent-helper-scripts/issues/326/comments"
BASE = "a" * 40
HEAD = "b" * 40
OTHER_BASE = "c" * 40
SOURCE = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-1"
CONFIRMATION = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-2"
SUMMARY = "https://github.com/leynos/agent-helper-scripts/pull/326#issuecomment-7386350880"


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


def _shim(tmp_path: Path) -> Path:
    """Place a runnable stand-in in the test's own directory."""
    shim = tmp_path / "gh"
    shutil.copy2(SHIM, shim)
    shim.chmod(0o755)
    return shim


def _serve(tmp_path: Path, pages: list[list[dict[str, object]]]) -> list[list[dict]]:
    """Serve the pages through the stand-in and return its parsed answer."""
    shim = _shim(tmp_path)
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


def _run_helper(*arguments: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """Run the shipped helper with isolated arguments."""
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


@pytest.mark.parametrize(
    ("pages", "expected_state", "expected_action"),
    [
        ([], "absent", "create"),
        ([[], [{"id": 1, "body": "an ordinary comment"}]], "absent", "create"),
        ([[], [{"id": 7, "body": _index_body()}]], "found", "update"),
        (
            [[{"id": 7, "body": _index_body()}, {"id": 8, "body": _index_body()}]],
            "competing",
            "coordinate",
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
    served_path = _write(tmp_path, "served.json", served)
    done = _run_helper("find", "--pr", "326", str(served_path))
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert (result["state"], result["action"]) == (
        expected_state,
        expected_action,
    )


def test_agreed_id_and_uneditable_index_through_gh(tmp_path: Path) -> None:
    """An agreed ID selects the index, and an uneditable one is coordinated."""
    served = _serve(
        tmp_path,
        [[{"id": 7, "body": _index_body()}, {"id": 8, "body": _index_body()}]],
    )
    served_path = _write(tmp_path, "served.json", served)
    agreed = _run_helper(
        "find", "--pr", "326", "--agreed-id", "8", str(served_path)
    )
    assert agreed.returncode == 0, agreed.stderr
    assert json.loads(agreed.stdout)["comment_id"] == 8
    uneditable = _run_helper(
        "find",
        "--pr",
        "326",
        "--agreed-id",
        "8",
        "--no-edit",
        str(served_path),
    )
    uneditable_result = json.loads(uneditable.stdout)
    assert uneditable_result["state"] == "found"
    assert uneditable_result["comment_id"] == 8
    assert uneditable_result["action"] == "coordinate"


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
    pages_path = _write(tmp_path, "served.json", served)
    drafts_path = _write(
        tmp_path,
        "drafts.json",
        [
            {"body": "unposted"},
            {"body": "posted", "published_url": CONFIRMATION},
        ],
    )
    evidence_path = _write(
        tmp_path, "evidence.json", [{"revision": BASE, "summary": "gates"}]
    )
    done = _run_helper(
        "rebuild",
        "--pr",
        "326",
        "--drafts",
        str(drafts_path),
        "--evidence",
        str(evidence_path),
        str(pages_path),
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert [finding["disposition"] for finding in result["findings"]] == [
        "unknown",
        "fixed",
    ]
    assert result["pending_drafts"] == [{"body": "unposted"}]
    assert result["evidence"] == [{"revision": BASE, "summary": "gates"}]
    assert result["lookup"]["state"] == "found"


def test_recovery_rebuilds_several_findings_from_one_banner(
    tmp_path: Path,
) -> None:
    """An index whose rows share one source banner rebuilds every finding."""
    rows = tuple(
        f"| {SUMMARY} (Check {index}) | fixed | evidence | pending |"
        for index in range(5)
    )
    served = _serve(tmp_path, [[{"id": 7, "body": _index_body(rows)}]])
    pages_path = _write(tmp_path, "served.json", served)
    done = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert done.returncode == 0, done.stderr
    findings = json.loads(done.stdout)["findings"]
    assert len(findings) == 5
    assert {finding["label"] for finding in findings} == {
        f"(Check {index})" for index in range(5)
    }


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
    pages_path = _write(tmp_path, "served.json", served)
    rebuilt = _run_helper("rebuild", "--pr", "326", str(pages_path))
    assert rebuilt.returncode == 0, rebuilt.stderr
    same = _run_helper(
        "confirmation", "--base", BASE, "--head", HEAD, stdin=rebuilt.stdout
    )
    assert same.returncode == 0, same.stderr
    assert [item["state"] for item in json.loads(same.stdout)] == ["confirmed"]
    retargeted = _run_helper(
        "confirmation", "--base", OTHER_BASE, "--head", HEAD, stdin=rebuilt.stdout
    )
    assert [item["state"] for item in json.loads(retargeted.stdout)] == ["stale"]


def test_stand_in_refuses_unsupported_routes(tmp_path: Path) -> None:
    """A regression in the fixture cannot silently answer another route."""
    shim = _shim(tmp_path)
    done = subprocess.run(
        [str(shim), "api", "repos/leynos/agent-helper-scripts/issues/326"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert done.returncode == 2
    assert "unsupported route" in done.stderr


def test_stand_in_refuses_mutation_flags(tmp_path: Path) -> None:
    """The read-only stand-in cannot record a write as a successful read."""
    shim = _shim(tmp_path)
    (tmp_path / "comments.json").write_text("[]", encoding="utf-8")
    for flags in (
        ("-f", "body=x"),
        ("--raw-field=body=x",),
        ("--field=body=x",),
        ("--input=/tmp/x",),
    ):
        done = subprocess.run(
            [str(shim), "api", *flags, ROUTE],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert done.returncode == 2
        assert "serves reads only" in done.stderr


def test_stand_in_refuses_a_write_method_without_a_body(tmp_path: Path) -> None:
    """An explicit POST with no body is still a write and is refused."""
    shim = _shim(tmp_path)
    (tmp_path / "comments.json").write_text("[]", encoding="utf-8")
    for method in (
        "--method POST",
        "-X POST",
        "-XPOST",
        "-X=POST",
        "--method=POST",
    ):
        done = subprocess.run(
            [str(shim), "api", *method.split(), ROUTE],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert done.returncode == 2
        assert "serves reads only" in done.stderr