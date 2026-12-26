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
    check_run,
    head_reply,
    render,
    reply,
    rollup_reply,
    run,
    status_context,
)
from skill_contract_support import normalize, section
from subagent_manifest import load_subagent_entry

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"missing prerequisites: {', '.join(MISSING_PREREQUISITES)}",
)


# --- comenq -----------------------------------------------------------------

SOCKET = "/run/user/1000/comenq/comenq.sock"


@pytest.mark.parametrize(
    "line",
    ["posted", "posted https://github.com/example-owner/example/pull/7#c1"],
)
def test_isdone_posted_resumes_to_observe_the_review(line: str) -> None:
    """A posted comment is done, and is still not a review."""
    out = run(render(ISDONE), {"isdone": reply(0, f"{line}\n")})
    assert out.resumes, f"exit 0 must resume, got {out}"
    assert f"q-42 is done: {line}." in out.text, (
        f"resume text must carry the isdone outcome, got {out.text!r}"
    )
    assert "that is not a review" in out.text, (
        f"resume text must not read a post as a review, got {out.text!r}"
    )
    assert out.calls == [["comenq", "isdone", "q-42", "--socket", SOCKET]], (
        f"expected one `comenq isdone q-42 --socket` call, got {out.calls}"
    )


@pytest.mark.parametrize("line", ["removed", "removed, but it may have been posted"])
def test_isdone_removed_exit_zero_is_not_reported_as_posted(line: str) -> None:
    """A removed request also exits 0, so standard output must be read."""
    out = run(render(ISDONE), {"isdone": reply(0, f"{line}\n")})
    assert out.resumes, f"exit 0 must resume, got {out}"
    assert f"without a confirmed post: {line}." in out.text, (
        f"resume text must say the post is unconfirmed, got {out.text!r}"
    )
    assert "is done" not in out.text, (
        f"a removal must not read as done, got {out.text!r}"
    )


@pytest.mark.parametrize("stdout", ["", "queued (due now)\n", "postedX\n"])
def test_isdone_unrecognized_exit_zero_output_throws(stdout: str) -> None:
    """Exit 0 with output that names no known outcome cannot tell."""
    out = run(render(ISDONE), {"isdone": reply(0, stdout)})
    assert out.threw is not None, f"{stdout!r} must throw, got {out}"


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


def test_comenq_prose_makes_the_agent_select_the_template_by_probing_isdone() -> None:
    """The agent runs `isdone` once and picks the template; no auto-fallback."""
    text = normalize(WAITS.read_text(encoding="utf-8"))
    for required in (
        "run `comenq isdone QUEUE_ID --socket SOCKET_PATH` once before registering",
        "unrecognized subcommand 'isdone'",
        "comenqd is too old for isdone",
        "The `isdone` predicate does not fall back by itself",
        "Exit `2` is neither done nor not done",
        "not that CodeRabbit has reviewed",
        "needs both `comenq` and `comenqd`",
    ):
        assert required in text, f"the wait reference must retain {required!r}"


# --- CI ---------------------------------------------------------------------


def ci(
    *entries: dict[str, object],
    expected: list[str] | None = None,
    oid: str = HEAD,
) -> Outcome:
    """Run the CI template against a scripted `statusCheckRollup`.

    Parameters
    ----------
    *entries : dict[str, object]
        Rollup entries, built by `check_run` and `status_context`.
    expected : list[str] | None
        Check identities substituted for `EXPECTED_CHECKS`: plain names or
        `WORKFLOW::NAME`.
    oid : str
        `headRefOid` that the scripted `gh pr view` reports; the template
        expects `HEAD`.

    Returns
    -------
    Outcome
        The predicate's return value or thrown error, and its recorded calls.
    """
    return run(
        render(CI, expected=expected), {"rollup": rollup_reply(*entries, oid=oid)}
    )


def test_ci_reads_the_complete_rollup_not_the_deduplicated_view() -> None:
    """The template reads `statusCheckRollup`, never `gh pr checks`."""
    out = ci(check_run("build"))
    assert out.calls and out.calls[0][:3] == ["gh", "pr", "view"], (
        f"expected a `gh pr view` call, got {out.calls}"
    )
    assert "headRefOid,statusCheckRollup" in out.calls[0], (
        f"the rollup must be requested with the head, got {out.calls[0]}"
    )
    assert not any(call[:3] == ["gh", "pr", "checks"] for call in out.calls), (
        f"`gh pr checks` deduplicates and must not be used, got {out.calls}"
    )


def test_ci_pending_check_keeps_waiting() -> None:
    """A check run that is not completed means the wait continues."""
    out = ci(check_run("build"), check_run("lint", "IN_PROGRESS", None))
    assert out.waits, f"an in-progress check must return false, got {out}"


@pytest.mark.parametrize("state", ["PENDING", "EXPECTED"])
def test_ci_pending_status_context_keeps_waiting(state: str) -> None:
    """A commit status in `PENDING` or `EXPECTED` means the wait continues."""
    out = ci(check_run("build"), status_context("ci/other", state))
    assert out.waits, f"a {state} status context must return false, got {out}"


@pytest.mark.parametrize("pending_first", [True, False])
def test_ci_hidden_duplicate_pending_leg_keeps_waiting(pending_first: bool) -> None:
    """A pending matrix leg sharing a name with a finished one still waits.

    `gh pr checks` keeps only the later-started of two checks that share job
    name, workflow and event, so it can hide the pending one whichever order
    the rollup lists them in.
    """
    legs = [
        check_run("test", "COMPLETED", "SUCCESS"),
        check_run("test", "IN_PROGRESS", None),
    ]
    out = ci(*(legs[::-1] if pending_first else legs))
    assert out.waits, f"a duplicate pending leg must return false, got {out}"


def test_ci_large_rollup_bounds_output_without_losing_late_decisions() -> None:
    """A large matrix keeps every leg in the decision and bounds the failure sample."""
    name = "x" * 200
    failed = [check_run(name, conclusion="FAILURE") for _ in range(512)]
    pending = ci(*failed, check_run(name, "IN_PROGRESS", None))
    assert pending.waits, f"late pending duplicate must keep waiting, got {pending}"
    missing = ci(*failed, expected=["absent"])
    assert missing.waits, f"missing check must keep waiting, got {missing}"
    finished = ci(*failed, expected=[name])
    assert finished.resumes, f"completed matrix must wake, got {finished}"
    assert "512 failures" in finished.text, "wake omitted the full failure count"
    assert finished.result["payload"]["failed"] == [name[:128]] * 16, (
        "failure sample must bound both name length and row count"
    )


def test_ci_no_checks_keeps_waiting() -> None:
    """An empty rollup is not yet."""
    out = ci()
    assert out.waits, f"an empty rollup must return false, got {out}"


def test_ci_missing_expected_check_keeps_waiting_when_all_visible_are_terminal() -> None:
    """An expected check that has not appeared keeps the wait open."""
    out = ci(check_run("build"), expected=["build", "integration"])
    assert out.waits, f"a missing `integration` must return false, got {out}"


def test_ci_missing_workflow_qualified_check_keeps_waiting() -> None:
    """`WORKFLOW::NAME` requires the check in that workflow."""
    out = ci(check_run("build", workflow="Other"), expected=["CI::build"])
    assert out.waits, f"`CI::build` is absent from workflow CI, got {out}"


def test_ci_expected_set_all_terminal_resumes() -> None:
    """Every expected identity present and terminal resumes as a pass."""
    out = ci(
        check_run("build"),
        check_run("integration", workflow="Nightly"),
        status_context("ci/other"),
        expected=["build", "Nightly::integration", "ci/other"],
    )
    assert out.resumes, f"a complete terminal expected set must resume, got {out}"
    assert "passed" in out.text, f"resume text must say passed, got {out.text!r}"
    assert out.result["payload"] == {"failed": []}, (
        f"payload must list no failures, got {out.result['payload']}"
    )


def test_ci_failed_check_resumes_naming_it() -> None:
    """A failed check or status resumes with its name in text and payload."""
    out = ci(
        check_run("build"),
        check_run("lint", conclusion="FAILURE"),
        check_run("docs", conclusion="SKIPPED"),
        check_run("opt", conclusion="NEUTRAL"),
        status_context("ci/other", "FAILURE"),
    )
    assert out.resumes, f"a finished set must resume, got {out}"
    assert "not passing: lint, ci/other" in out.text, (
        f"resume text must name the failures, got {out.text!r}"
    )
    assert out.result["payload"] == {"failed": ["lint", "ci/other"]}, (
        f"payload must list lint and ci/other, got {out.result['payload']}"
    )


def test_ci_moved_head_resumes_as_superseded() -> None:
    """A new head ends the wait even while checks are pending."""
    out = ci(check_run("build", "IN_PROGRESS", None), oid="b" * 40)
    assert out.resumes, f"a moved head must resume, got {out}"
    assert "superseded" in out.text, (
        f"resume text must say superseded, got {out.text!r}"
    )


def test_ci_read_failure_throws() -> None:
    """A failed `gh pr view` must not be taken for a finished set."""
    out = run(
        render(CI), {"rollup": {"exitCode": 4, "stderr": "HTTP 502", "body": {}}}
    )
    assert out.threw is not None, f"a failed read must throw, got {out}"
    assert "HTTP 502" in out.threw, f"the error must carry stderr, got {out.threw!r}"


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
        "The predicate is `comenq isdone QUEUE_ID`",
        "neither done nor not done",
        "not that CodeRabbit has reviewed",
        "Run `comenq isdone QUEUE_ID` once before registering",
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


def test_ci_template_prose_describes_the_rollup_and_expected_checks() -> None:
    """The reference explains the rollup read and the `EXPECTED_CHECKS` source."""
    text = normalize(WAITS.read_text(encoding="utf-8"))
    for required in (
        "reads the complete `statusCheckRollup` of `gh pr view`",
        "which deduplicates checks that share a job name",
        "the contents of its `expected-checks.txt`",
        "returns `false` while any expected identity is missing",
    ):
        assert required in text, f"the wait reference must retain {required!r}"
