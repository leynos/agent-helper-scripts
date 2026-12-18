"""Behavioural tests for the Lody wait predicate templates.

Each test extracts a `js` fence from
`skills/pr-babysitting/references/lody-automation-waits.md`, fills its
placeholders with literals, and evaluates it under Node against a scripted
`ctx.exec`. The `--jq` filters inside the templates run through the real `jq`.
The module also pins the wait contract in `skills/comenq-coderabbit/SKILL.md`
and the `lody-wait-proposed` handoff in `agents/subagents.yml`.

Node and `jq` are required; the module skips at collection when either is
missing, as the Scrutineer procedure tests do.
"""

from __future__ import annotations

import json

import pytest

from lody_wait_support import (
    ASSESSMENT,
    CI,
    CODERABBIT,
    HEAD,
    ISDONE,
    LIST,
    MISSING_PREREQUISITES,
    Outcome,
    ROOT,
    WAITS,
    comment,
    head_reply,
    render,
    reply,
    run,
)
from skill_contract_support import normalize, section
from subagent_manifest import load_subagent_entry

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"missing prerequisites: {', '.join(MISSING_PREREQUISITES)}",
)


# --- comenq -----------------------------------------------------------------

SOCKET = "/run/user/1000/comenq/comenq.sock"


def test_isdone_exit_zero_resumes_with_the_outcome() -> None:
    """Exit 0 means the request left the queue; the outcome is reported."""
    out = run(render(ISDONE), {"isdone": reply(0, "posted\n")})
    assert out.resumes, f"exit 0 must resume, got {out}"
    assert "q-42 has left the queue: posted" in out.text, (
        f"resume text must carry the isdone outcome, got {out.text!r}"
    )
    assert out.calls == [["comenq", "isdone", "q-42", "--socket", SOCKET]], (
        f"expected one `comenq isdone q-42 --socket` call, got {out.calls}"
    )


def test_isdone_exit_one_keeps_waiting() -> None:
    """Exit 1 means the request is still queued."""
    out = run(render(ISDONE), {"isdone": reply(1)})
    assert out.waits, f"exit 1 must return false, got {out}"


@pytest.mark.parametrize("code", [2, 3, 127])
def test_isdone_other_exit_codes_throw(code: int) -> None:
    """A command that cannot tell must fail the check, never satisfy it."""
    out = run(render(ISDONE), {"isdone": reply(code, "", "daemon unreachable")})
    assert out.threw is not None, f"exit {code} must throw, got {out}"
    assert "daemon unreachable" in out.threw, (
        f"the error must carry stderr, got {out.threw!r}"
    )


LIST_OUTPUT = "ID  STATE\nq-421  queued\nq-42  queued\n"


def test_list_fallback_uses_list_and_waits_while_the_id_is_queued() -> None:
    """The list template calls `comenq list` and matches the identifier."""
    out = run(render(LIST), {"list": reply(0, LIST_OUTPUT)})
    assert out.waits, f"a queued ID must return false, got {out}"
    assert out.calls == [["comenq", "list", "--socket", SOCKET]], (
        f"expected one `comenq list --socket` call, got {out.calls}"
    )


def test_list_fallback_does_not_match_a_longer_identifier() -> None:
    """`q-421` queued does not mean `q-42` is queued; matching is exact."""
    out = run(render(LIST), {"list": reply(0, "ID  STATE\nq-421  queued\n")})
    assert out.resumes, f"only q-421 is queued, so q-42 must resume, got {out}"
    assert "no longer queued" in out.text, (
        f"resume text must say the request left the queue, got {out.text!r}"
    )


def test_list_fallback_resumes_when_the_id_is_missing() -> None:
    """An absent identifier means the request has left the queue."""
    out = run(render(LIST), {"list": reply(0, "ID  STATE\n")})
    assert out.resumes, f"a missing ID must resume, got {out}"


def test_list_fallback_throws_when_the_command_fails() -> None:
    """A failed `comenq list` must not read as an empty queue."""
    out = run(render(LIST), {"list": reply(2, "", "no socket")})
    assert out.threw is not None, f"a failed list must throw, got {out}"
    assert "no socket" in out.threw, (
        f"the error must carry stderr, got {out.threw!r}"
    )


def test_comenq_prose_makes_the_agent_select_the_template_by_isdone_help() -> None:
    """The agent runs `isdone --help` and picks the template; no auto-fallback."""
    text = normalize(WAITS.read_text(encoding="utf-8"))
    for required in (
        "Run `comenq isdone --help` before registering",
        "the predicate does not check for support",
        "When `comenq isdone --help` fails, register this template instead",
    ):
        assert required in text, f"the wait reference must retain {required!r}"


# --- CI ---------------------------------------------------------------------


def checks(*buckets: tuple[str, str], code: int | None = None) -> dict[str, object]:
    """Script a `gh pr checks --json name,bucket` response.

    Parameters
    ----------
    *buckets : tuple[str, str]
        One `(name, bucket)` pair per check, where the bucket is one of
        `pass`, `fail`, `pending`, `skipping` or `cancel`.
    code : int | None
        Exit code to script. When omitted it follows `gh`: 8 if any check is
        pending, else 1 if any is neither passed nor skipped, else 0.

    Returns
    -------
    dict[str, object]
        A response with `exitCode`, `stdout` (the JSON rows) and `stderr`.
    """
    rows = [{"name": name, "bucket": bucket} for name, bucket in buckets]
    if code is None:
        values = {bucket for _, bucket in buckets}
        code = 8 if "pending" in values else 1 if values - {"pass", "skipping"} else 0
    return reply(code, json.dumps(rows))


def ci(scenario_checks: dict[str, object], oid: str = HEAD) -> Outcome:
    """Run the CI template against a head and a checks response.

    Parameters
    ----------
    scenario_checks : dict[str, object]
        Scripted `gh pr checks` response, as built by `checks` or `reply`.
    oid : str
        `headRefOid` that the scripted `gh pr view` reports; the template
        expects `HEAD`.

    Returns
    -------
    Outcome
        The predicate's return value or thrown error, and its recorded calls.
    """
    return run(render(CI), {"head": head_reply(oid), "checks": scenario_checks})


def test_ci_pending_check_keeps_waiting() -> None:
    """Any pending check means the wait continues."""
    out = ci(checks(("build", "pass"), ("lint", "pending")))
    assert out.waits, f"a pending check must return false, got {out}"


def test_ci_no_checks_reported_keeps_waiting() -> None:
    """Exit 1, empty output and `no checks reported` means not yet."""
    out = ci(reply(1, "", "no checks reported on the 'x' branch"))
    assert out.waits, f"`no checks reported` must return false, got {out}"


def test_ci_empty_check_list_keeps_waiting() -> None:
    """An empty list is also not yet."""
    out = ci(reply(0, "[]"))
    assert out.waits, f"an empty check list must return false, got {out}"


def test_ci_failed_check_resumes_naming_it() -> None:
    """A failed check resumes with its name in the text and payload."""
    out = ci(checks(("build", "pass"), ("lint", "fail"), ("docs", "skipping")))
    assert out.resumes, f"a finished set must resume, got {out}"
    assert "not passing: lint" in out.text, (
        f"resume text must name the failed check, got {out.text!r}"
    )
    assert out.result["payload"] == {"failed": ["lint"]}, (
        f"payload must list only `lint`, got {out.result['payload']}"
    )


def test_ci_all_passed_resumes() -> None:
    """Passed and skipped checks resume as a pass."""
    out = ci(checks(("build", "pass"), ("docs", "skipping")))
    assert out.resumes, f"all-passed must resume, got {out}"
    assert "passed" in out.text, f"resume text must say passed, got {out.text!r}"
    assert out.result["payload"] == {"failed": []}, (
        f"payload must list no failures, got {out.result['payload']}"
    )


def test_ci_moved_head_resumes_as_superseded_without_reading_checks() -> None:
    """A new head ends the wait before the check set is read."""
    out = ci(checks(("build", "pending")), oid="b" * 40)
    assert out.resumes, f"a moved head must resume, got {out}"
    assert "superseded" in out.text, (
        f"resume text must say superseded, got {out.text!r}"
    )
    assert not any(call[:3] == ["gh", "pr", "checks"] for call in out.calls), (
        f"checks must not be read after a head change, calls were {out.calls}"
    )


def test_ci_unexpected_exit_code_throws() -> None:
    """A `gh` failure other than 0, 1 or 8 fails the check."""
    out = ci(reply(4, "", "HTTP 502"))
    assert out.threw is not None, f"exit 4 must throw, got {out}"
    assert "HTTP 502" in out.threw, f"the error must carry stderr, got {out.threw!r}"


def test_ci_head_read_failure_throws() -> None:
    """A failed head read must not be taken for a matching head."""
    out = run(render(CI), {"head": reply(1, "", "boom"), "checks": checks()})
    assert out.threw is not None, f"a failed head read must throw, got {out}"


# --- CodeRabbit status ------------------------------------------------------


def status_body(*entries: tuple[str, str, str]) -> dict[str, object]:
    """Build a commit-status REST response.

    Parameters
    ----------
    *entries : tuple[str, str, str]
        One `(context, state, description)` triple per status.

    Returns
    -------
    dict[str, object]
        An object with a `statuses` list of `context`, `state` and
        `description` objects, which the template's `--jq` filter reads.
    """
    return {
        "statuses": [
            {"context": c, "state": s, "description": d} for c, s, d in entries
        ]
    }


def rabbit(body: dict[str, object], oid: str = HEAD) -> Outcome:
    """Run the CodeRabbit template against a head and a status body.

    Parameters
    ----------
    body : dict[str, object]
        The REST status response, as built by `status_body`; the harness runs
        the template's `--jq` filter over it.
    oid : str
        `headRefOid` that the scripted `gh pr view` reports; the template
        expects `HEAD`.

    Returns
    -------
    Outcome
        The predicate's return value or thrown error, and its recorded calls.
    """
    return run(
        render(CODERABBIT),
        {"head": head_reply(oid), "status": {"exitCode": 0, "body": body}},
    )


def test_coderabbit_absent_status_keeps_waiting() -> None:
    """No CodeRabbit status yet, even with other contexts, means wait."""
    other = rabbit(status_body(("ci/other", "success", "Review completed")))
    assert other.waits, f"another context must not satisfy the wait, got {other}"
    empty = rabbit(status_body())
    assert empty.waits, f"no statuses must return false, got {empty}"


def test_coderabbit_pending_state_keeps_waiting() -> None:
    """A pending state waits whatever its description says."""
    out = rabbit(status_body(("CodeRabbit", "pending", "Review completed")))
    assert out.waits, f"a pending state must return false, got {out}"


@pytest.mark.parametrize(
    "description",
    [
        "Review completed",
        "Review completed: 3 comments",
        "Review rate limited",
        "Review paused",
        "Review skipped",
        "Approve command performed",
    ],
)
def test_coderabbit_terminal_prefix_resumes(description: str) -> None:
    """Every terminal description prefix resumes with the description."""
    out = rabbit(status_body(("CodeRabbit", "success", description)))
    assert out.resumes, f"{description!r} is terminal and must resume, got {out}"
    assert out.result["payload"] == {"description": description}, (
        f"payload must carry {description!r}, got {out.result['payload']}"
    )


def test_coderabbit_non_terminal_description_keeps_waiting() -> None:
    """A non-terminal description under a non-pending state still waits."""
    out = rabbit(status_body(("CodeRabbit", "success", "Review in progress")))
    assert out.waits, f"a non-terminal description must return false, got {out}"


def test_coderabbit_moved_head_resumes_as_superseded() -> None:
    """A new head supersedes the wait even while the status is pending."""
    out = rabbit(status_body(("CodeRabbit", "pending", "x")), oid="c" * 40)
    assert out.resumes, f"a moved head must resume, got {out}"
    assert "superseded" in out.text, (
        f"resume text must say superseded, got {out.text!r}"
    )


def test_coderabbit_status_read_failure_throws() -> None:
    """A failed status read fails the check."""
    out = run(
        render(CODERABBIT),
        {"head": head_reply(), "status": {"exitCode": 1, "stderr": "nope"}},
    )
    assert out.threw is not None, f"a failed status read must throw, got {out}"


# --- Assessment reply -------------------------------------------------------


def replies(seen: dict[str, str], *pages: list[dict[str, object]]) -> Outcome:
    """Run the assessment template over paginated comment pages.

    Parameters
    ----------
    seen : dict[str, str]
        Value substituted for `SEEN`: comment ID (as a string) to the
        `updated_at` revision already processed.
    *pages : list[dict[str, object]]
        One list of comment objects per API page, as built by `comment`; the
        harness runs the template's `--jq` filter over each page.

    Returns
    -------
    Outcome
        The predicate's return value or thrown error, and its recorded calls.
    """
    return run(
        render(ASSESSMENT, seen),
        {"comments": {"exitCode": 0, "pages": list(pages)}},
    )


def test_assessment_waits_when_every_revision_is_seen() -> None:
    """A processed revision never wakes the session."""
    out = replies({"1": "t1"}, [comment(1, "t1")])
    assert out.waits, f"a seen revision must return false, got {out}"


def test_assessment_ignores_other_authors() -> None:
    """Only CodeRabbit's comments count."""
    out = replies({}, [comment(1, "t1", "someone-else")])
    assert out.waits, f"a non-bot comment must return false, got {out}"


def test_assessment_new_revision_resumes() -> None:
    """An unseen comment resumes with its revision as the payload."""
    out = replies({"1": "t1"}, [comment(1, "t1"), comment(2, "t2")])
    assert out.resumes, f"an unseen comment must resume, got {out}"
    assert out.result["payload"] == {"revisions": [{"id": 2, "updated_at": "t2"}]}, (
        f"payload must hold only comment 2, got {out.result['payload']}"
    )


def test_assessment_edited_comment_is_a_new_revision() -> None:
    """A changed `updated_at` is reported again."""
    out = replies({"1": "t1"}, [comment(1, "t1b")])
    assert out.resumes, f"an edited comment must resume, got {out}"
    assert out.result["payload"]["revisions"] == [{"id": 1, "updated_at": "t1b"}], (
        f"payload must hold the new revision t1b, got {out.result['payload']}"
    )


def test_assessment_reads_every_page() -> None:
    """A reply on a later page is found, one revision per page."""
    out = replies(
        {"1": "t1"},
        [comment(1, "t1")],
        [comment(2, "t2"), comment(3, "t3")],
        [comment(4, "t4")],
    )
    assert out.resumes, f"unseen comments on later pages must resume, got {out}"
    assert out.result["payload"]["revisions"] == [
        {"id": 2, "updated_at": "t2"},
        {"id": 4, "updated_at": "t4"},
    ], f"expected the first unseen comment of pages 2 and 3, got {out.result}"


def test_assessment_seeded_seen_suppresses_a_known_acknowledgement() -> None:
    """Seeding `SEEN` stops an already-observed acknowledgement matching."""
    ack = [comment(9, "ack")]
    seeded = replies({"9": "ack"}, ack)
    assert seeded.waits, f"a seeded acknowledgement must return false, got {seeded}"
    unseeded = replies({}, ack)
    assert unseeded.resumes, (
        f"without seeding the acknowledgement must resume, got {unseeded}"
    )


def test_assessment_read_failure_throws() -> None:
    """A failed comment read fails the check."""
    out = run(
        render(ASSESSMENT),
        {"comments": {"exitCode": 1, "stderr": "rate limited"}},
    )
    assert out.threw is not None, f"a failed read must throw, got {out}"
    assert "rate limited" in out.threw, (
        f"the error must carry stderr, got {out.threw!r}"
    )


def test_assessment_prose_tells_the_agent_to_seed_seen() -> None:
    """The document tells the agent to supply processed revisions as `SEEN`."""
    text = normalize(
        WAITS.read_text(encoding="utf-8").split(
            "### A reply to an assessment question", 1
        )[1]
    )
    assert "Seed it from that foreground read" in text, (
        "the assessment section must tell the agent to seed SEEN"
    )
    assert "it starts as `{}`" not in text, (
        "the assessment section must not say SEEN simply starts empty"
    )


# --- Contracts --------------------------------------------------------------


def test_wait_counts_as_monitoring_only_after_an_id_is_returned() -> None:
    """A wait counts as scheduled monitoring only once it has a wait ID."""
    waits = normalize(WAITS.read_text(encoding="utf-8"))
    assert (
        "it counts as such only once registration has returned a wait ID" in waits
    ), "the wait reference must make the wait ID the start of monitoring"
    skill = (ROOT / "skills/comenq-coderabbit/SKILL.md").read_text(encoding="utf-8")
    routing = section(skill, "Connection and routing")
    assert (
        "A registered Lody wait is a scheduled check: name its wait ID in the handoff"
        in routing
    ), "comenq-coderabbit must tie a scheduled check to its wait ID"
    assert "A pending handoff must say it is pending" in routing, (
        "comenq-coderabbit must keep pending handoffs labelled pending"
    )


def test_comenq_skill_prefers_a_lody_wait_over_a_long_await() -> None:
    """The comenq skill prefers a Lody wait, with `isdone` and a socket."""
    skill = (ROOT / "skills/comenq-coderabbit/SKILL.md").read_text(encoding="utf-8")
    routing = section(skill, "Connection and routing")
    for required in (
        "prefer a Lody automation wait to a long `comenq await`",
        "lody-automation-waits.md#a-queued-comenq-request-has-left-the-queue",
        "Run `comenq isdone --help` first",
        "register the `comenq list` template instead",
        "the predicate does not fall back by itself",
        "pass the daemon socket with `--socket`",
        "keep the foreground `comenq await` over the SSH route",
    ):
        assert required in routing, f"comenq skill must retain {required!r}"


def test_subagent_manifest_gates_the_lody_handoff_on_the_session_variable() -> None:
    """The scrutineer proposes a wait only under `LODY_SESSION_ID`."""
    entry = load_subagent_entry("scrutineer")
    instructions = normalize(str(entry["instructions"]))
    handoff = instructions[instructions.index("Lody handoff") :]
    handoff = handoff[: handoff.index("Before dispatching either GitHub PR")]
    for required in (
        "`LODY_SESSION_ID` is set in your environment",
        "the status `lody-wait-proposed`",
        "ready-to-register `lody_automation` `register` command",
        "keep the hard rule when `LODY_SESSION_ID` is unset",
    ):
        assert required in handoff, f"Lody handoff must retain {required!r}"


def test_every_template_renders_to_a_predicate_function() -> None:
    """Every shipped template is an `async ({ ctx })` function expression."""
    for which in (ISDONE, LIST, CI, CODERABBIT, ASSESSMENT):
        program = render(which)
        assert program.lstrip().startswith("async ({ ctx }) =>"), (
            f"{which[0]!r} must be an async ({{ ctx }}) function, got {program[:40]!r}"
        )


def test_lody_wait_follows_the_vk_watch_foreground_round() -> None:
    """The long wait follows one foreground round in the `vk watch` order."""
    waits = normalize(WAITS.read_text(encoding="utf-8"))
    for required in (
        "A Lody wait follows one complete foreground round and does not replace it",
                "which is [`vk watch`](operations.md#prefer-vk-watch) when it is installed "
        "and set up, then GitHub Event Streams, then bounded polling",
        "does not depend on `vk watch`",
    ):
        assert required in waits, f"the wait reference must retain {required!r}"
    operations = normalize(
        (ROOT / "skills/pr-babysitting/references/operations.md").read_text(
            encoding="utf-8"
        )
    )
    assert "[Lody wait](lody-automation-waits.md)" in operations, (
        "the vk watch timeout exit must point at the Lody wait"
    )
