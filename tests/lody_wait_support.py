"""Extract the Lody wait predicate templates and run them under Node.

`skills/pr-babysitting/references/lody-automation-waits.md` fences each
predicate as a `js` block under a level-3 heading. This module pulls those
blocks out, substitutes literal values for the upper-case placeholders the
document tells an agent to replace, and evaluates the result in
`tests/lody_wait_harness.js` against scripted `ctx.exec` doubles. The harness
runs the templates' own `--jq` filters through the real `jq`.

The tests therefore exercise the shipped text: editing a template changes what
runs, and a template that no longer parses fails here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WAITS = ROOT / "skills/pr-babysitting/references/lody-automation-waits.md"
HARNESS = ROOT / "tests/lody_wait_harness.js"
NODE = shutil.which("node")
JQ = shutil.which("jq")
MISSING_PREREQUISITES = tuple(
    name for name, path in (("node", NODE), ("jq", JQ)) if path is None
)

HEAD = "a" * 40
LITERALS = {
    "OWNER/REPO": "example-owner/example",
    "HEAD_SHA": HEAD,
    "QUEUE_ID": "q-42",
    "SOCKET_PATH": "/run/user/1000/comenq/comenq.sock",
    "SINCE": "2026-12-17T10:00:00Z",
    "PR": "7",
}
# Template headings, each holding the listed number of `js` fences.
ISDONE = ("A queued comenq request has left the queue", 0)
LIST = ("A queued comenq request has left the queue", 1)
CI = ("Every CI check is terminal", 0)
CODERABBIT = ("CodeRabbit's formal review reached a terminal status", 0)
ASSESSMENT = ("A reply to an assessment question", 0)


def template(which: tuple[str, int]) -> str:
    """Return one shipped predicate template, placeholders still in place.

    Parameters
    ----------
    which : tuple[str, int]
        The level-3 heading and the index of the `js` fence within it.

    Returns
    -------
    str
        The fence's content.

    Raises
    ------
    AssertionError
        Raised when the heading is missing or lacks that many fences.
    """
    heading, index = which
    text = WAITS.read_text(encoding="utf-8")
    bodies = re.findall(
        r"^### " + re.escape(heading) + r"[ \t]*\n(.*?)(?=^##+ |\Z)",
        text,
        re.M | re.S,
    )
    assert len(bodies) == 1, f"expected unique template heading: {heading}"
    fences = re.findall(r"^```js\n(.*?)^```", bodies[0], re.M | re.S)
    assert len(fences) > index, f"{heading!r} has no js fence {index}"
    return fences[index]


def render(
    which: tuple[str, int],
    seen: dict[str, str] | None = None,
    expected: list[str] | None = None,
) -> str:
    """Substitute literals for a template's placeholders.

    Parameters
    ----------
    which : tuple[str, int]
        Template selector, as for `template`.
    seen : dict[str, str] | None
        Object literal for `SEEN`, mapping comment ID to `updated_at`.
    expected : list[str] | None
        Array literal for `EXPECTED_CHECKS`: the check identities the wait
        requires to be present.

    Returns
    -------
    str
        The predicate program ready to evaluate.
    """
    program = template(which)
    values = {
        **LITERALS,
        "SEEN": json.dumps(seen or {}),
        "EXPECTED_CHECKS": json.dumps(expected or []),
    }
    pattern = "|".join(
        re.escape(key) for key in sorted(values, key=len, reverse=True)
    )
    rendered = re.sub(rf"\b(?:{pattern})\b", lambda m: values[m.group(0)], program)
    leftovers = re.findall(r"\b(?:OWNER|HEAD_SHA|QUEUE_ID|SOCKET_PATH|SINCE|SEEN|EXPECTED_CHECKS)\b", rendered)
    assert not leftovers, f"unsubstituted placeholders: {leftovers}"
    return rendered


@dataclass
class Outcome:
    """One predicate evaluation: its return value or the error it threw."""

    result: Any = None
    threw: str | None = None
    calls: list[list[str]] = field(default_factory=list)

    @property
    def waits(self) -> bool:
        """Report whether the predicate returned `false` (keep waiting).

        Returns
        -------
        bool
            True when nothing was thrown and the result is exactly `False`.
        """
        return self.threw is None and self.result is False

    @property
    def resumes(self) -> bool:
        """Report whether the predicate returned a resume object.

        Returns
        -------
        bool
            True when nothing was thrown and the result is an object, which
            carries `resumeText` and optionally `payload`.
        """
        return self.threw is None and isinstance(self.result, dict)

    @property
    def text(self) -> str:
        """Return the resume text, or an empty string when not resuming.

        Returns
        -------
        str
            The result's `resumeText`, or `""` when the predicate waited or
            threw.
        """
        return self.result["resumeText"] if self.resumes else ""


def run_cases(cases: list[tuple[str, dict[str, Any]]]) -> list[Outcome]:
    """Evaluate predicates against scenarios in one Node process.

    Parameters
    ----------
    cases : list[tuple[str, dict[str, Any]]]
        Pairs of rendered program and scenario for the harness.

    Returns
    -------
    list[Outcome]
        One outcome per case, in order.
    """
    payload = {"cases": [{"program": p, "scenario": s} for p, s in cases]}
    done = subprocess.run(
        [NODE, str(HARNESS)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    return [Outcome(**item) for item in json.loads(done.stdout)]


def run(program: str, scenario: dict[str, Any]) -> Outcome:
    """Evaluate one predicate against one scenario.

    Parameters
    ----------
    program : str
        Rendered predicate program, as returned by `render`.
    scenario : dict[str, Any]
        Scripted responses for the commands the program may issue; see
        `tests/lody_wait_harness.js` for the accepted keys.

    Returns
    -------
    Outcome
        The predicate's return value or thrown error, and its recorded calls.
    """
    return run_cases([(program, scenario)])[0]


def reply(code: int, stdout: str = "", stderr: str = "") -> dict[str, Any]:
    """Build a scripted command response.

    Parameters
    ----------
    code : int
        Exit code the command reports.
    stdout : str
        Standard output the command prints.
    stderr : str
        Standard error the command prints.

    Returns
    -------
    dict[str, Any]
        A response with `exitCode`, `stdout` and `stderr`.
    """
    return {"exitCode": code, "stdout": stdout, "stderr": stderr}


def head_reply(oid: str = HEAD) -> dict[str, Any]:
    """Build the `gh pr view --json headRefOid` response for a head.

    Parameters
    ----------
    oid : str
        Commit SHA the scripted pull request reports as its head.

    Returns
    -------
    dict[str, Any]
        A successful response whose output is `{"headRefOid": oid}` as JSON.
    """
    return reply(0, json.dumps({"headRefOid": oid}))


def comment(cid: int, updated: str, login: str = "coderabbitai[bot]") -> dict[str, Any]:
    """Build the slice of an issue comment the assessment filter reads.

    Parameters
    ----------
    cid : int
        Comment ID.
    updated : str
        The comment's `updated_at` revision.
    login : str
        Author login; the filter keeps only `coderabbitai[bot]`.

    Returns
    -------
    dict[str, Any]
        An object with `id`, `updated_at` and `user.login`.
    """
    return {"id": cid, "updated_at": updated, "user": {"login": login}}


def check_run(
    name: str,
    status: str = "COMPLETED",
    conclusion: str | None = "SUCCESS",
    workflow: str = "CI",
) -> dict[str, Any]:
    """Build a `CheckRun` entry of `statusCheckRollup`.

    Parameters
    ----------
    name : str
        Check name.
    status : str
        Run status, such as `COMPLETED` or `IN_PROGRESS`.
    conclusion : str | None
        Conclusion once completed, such as `SUCCESS` or `FAILURE`.
    workflow : str
        Workflow name.

    Returns
    -------
    dict[str, Any]
        The entry as `gh pr view --json statusCheckRollup` prints it.
    """
    return {
        "__typename": "CheckRun",
        "name": name,
        "workflowName": workflow,
        "status": status,
        "conclusion": conclusion,
    }


def status_context(context: str, state: str = "SUCCESS") -> dict[str, Any]:
    """Build a `StatusContext` entry of `statusCheckRollup`.

    Parameters
    ----------
    context : str
        The commit-status context.
    state : str
        `SUCCESS`, `FAILURE`, `ERROR`, `PENDING` or `EXPECTED`.

    Returns
    -------
    dict[str, Any]
        The entry as `gh pr view --json statusCheckRollup` prints it.
    """
    return {"__typename": "StatusContext", "context": context, "state": state}


def rollup_reply(
    *entries: dict[str, Any], oid: str = HEAD
) -> dict[str, Any]:
    """Script the `gh pr view --json headRefOid,statusCheckRollup` response.

    Parameters
    ----------
    *entries : dict[str, Any]
        Rollup entries, built by `check_run` and `status_context`.
    oid : str
        The pull request's head SHA.

    Returns
    -------
    dict[str, Any]
        A successful `rollup` scenario entry; the harness runs the template's
        `--jq` filter over its body.
    """
    return {
        "exitCode": 0,
        "body": {"headRefOid": oid, "statusCheckRollup": list(entries)},
    }
