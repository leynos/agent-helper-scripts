"""Regression tests for the subagent definitions in agents/subagents.yml.

These tests pin the deployment contracts of each managed subagent —
models, sandbox modes, tool grants, and the load-bearing prose in the
instruction bodies — so an edit that weakens a directive fails here
rather than silently degrading the provisioned agents.
"""

from __future__ import annotations

from typing import cast

import pytest
from subagent_manifest import (
    load_provider,
    load_subagent_entries,
    load_subagent_entry,
)

# Every managed subagent that ships a Claude Code provider block. The shared
# enabled/model contract is asserted once, parametrized over these cases; the
# per-subagent tool grants are pinned by the dedicated tests below.
CLAUDE_SUBAGENT_MODELS = (
    ("wyvern", "haiku", None),
    ("scribe", "haiku", None),
    ("alchemist", "sonnet", None),
    ("scrutineer", "haiku", None),
    ("journeyman", "sonnet", "medium"),
    ("artisan", "haiku", "medium"),
    ("natural-philosopher", "opus", "high"),
)
SUBAGENT_NAMES = tuple(
    cast("str", entry["name"]) for entry in load_subagent_entries()
)


@pytest.mark.parametrize(("name", "model", "effort"), CLAUDE_SUBAGENT_MODELS)
def test_claude_subagent_model_and_effort(
    name: str,
    model: str,
    effort: str | None,
) -> None:
    """Each managed subagent is enabled with its intended Claude settings.

    Codex model selection is independent of the Claude provider; enabling the
    provider is what causes the agent definition to be rendered at all.
    """
    claude = load_provider(name, "claude")

    assert claude["enabled"] is True, f"{name} must be enabled on Claude Code"
    assert claude["model"] == model, (
        f"{name} must use {model} on Claude Code"
    )
    extra = cast("dict[str, object]", claude.get("extra_frontmatter", {}))
    assert extra.get("effort") == effort, (
        f"{name} must use {effort!r} effort on Claude Code"
    )


@pytest.mark.parametrize(
    ("name", "sandbox_mode"),
    [
        ("wyvern", "read-only"),
        ("scribe", "workspace-write"),
    ],
)
def test_codex_subagent_uses_luna_model(
    name: str,
    sandbox_mode: str,
) -> None:
    """Wyvern and Scribe must request Luna with high effort on Codex."""
    codex = load_provider(name, "codex")

    assert codex["model"] == "gpt-6-luna", (
        f"{name} must use the Luna Codex model"
    )
    assert codex["reasoning_effort"] == "high", (
        f"{name} must use high reasoning effort"
    )
    assert codex["sandbox_mode"] == sandbox_mode, (
        f"{name} must retain {sandbox_mode} access"
    )


def test_scribe_claude_subagent_tools_are_exact() -> None:
    """Scribe's Claude tools must be exactly its documentation-editing set.

    Exact-set matching, rather than a subset check, ensures an unexpected
    extra Claude tool (for example ``Bash``) fails the test instead of
    slipping through untested.
    """
    claude = load_provider("scribe", "claude")

    tools = cast("list[str]", claude["tools"])
    assert set(tools) == {
        "Read", "Edit", "Write", "Grep", "Glob", "mcp__codegraph__*"
    }, (
        "Scribe's Claude tools must be exactly Read, Edit, Write, Grep, Glob "
        "plus CodeGraph tools for documentation navigation"
    )


def test_wyvern_claude_subagent_is_read_only() -> None:
    """Wyvern gets read-only built-in tools and its declared MCP tools."""
    claude = load_provider("wyvern", "claude")

    tools = cast("list[str]", claude["tools"])
    assert {"Read", "Grep", "Glob", "mcp__codegraph__*"} == set(tools), (
        "Wyvern must have exactly Read, Grep, Glob "
        "plus CodeGraph tools for reconnaissance"
    )


def test_alchemist_codex_subagent_uses_sol_model() -> None:
    """Alchemist's Codex entry must request Sol for falsification work."""
    codex = load_provider("alchemist", "codex")

    assert codex["model"] == "gpt-6.1-sol", (
        "Alchemist must use the Sol Codex model for falsification work"
    )
    assert codex["reasoning_effort"] == "medium", (
        "Alchemist must keep medium reasoning effort"
    )
    assert codex["sandbox_mode"] == "workspace-write", (
        "Alchemist must retain workspace-write access for instrumentation"
    )
    nicknames = cast("list[str]", codex["nickname_candidates"])
    assert nicknames, "Alchemist must ship an alchemy-themed nickname pool"
    assert "flamel" in nicknames, (
        "Alchemist's nickname pool must draw from the alchemist tradition"
    )


def test_alchemist_claude_subagent_tools_are_exact() -> None:
    """Alchemist's Claude tools must be exactly its instrumentation set.

    Exact-set matching guards against an unexpected extra Claude tool
    slipping through untested, while still confirming Edit and Write are
    present so the subagent can add tests, fixtures, or scratch
    instrumentation.
    """
    claude = load_provider("alchemist", "claude")

    tools = cast("list[str]", claude["tools"])
    assert set(tools) == {
        "Bash", "Read", "Grep", "Glob", "Edit", "Write",
        "mcp__context_pack__*", "mcp__codegraph__*",
    }, (
        "Alchemist's Claude tools must be exactly Bash, Read, Grep, Glob, "
        "Edit, Write plus context-pack and CodeGraph tools"
    )


def test_scrutineer_codex_subagent_contract() -> None:
    """Scrutineer's Codex entry must retain its gate-runner configuration."""
    codex = load_provider("scrutineer", "codex")

    assert codex["model"] == "gpt-6-luna", (
        "Scrutineer must use the Luna Codex model for gate runs"
    )
    assert codex["reasoning_effort"] == "medium", (
        "Scrutineer must use medium reasoning effort"
    )
    assert codex["sandbox_mode"] == "workspace-write", (
        "Scrutineer needs workspace-write so gate caches can be written"
    )
    nicknames = cast("list[str]", codex["nickname_candidates"])
    assert nicknames, "Scrutineer must ship an engineer/scientist nickname pool"
    assert "turing" in nicknames, (
        "Scrutineer's nickname pool must draw from engineers and scientists"
    )


def test_scrutineer_claude_subagent_is_read_only() -> None:
    """Scrutineer's Claude tooling must stay read-only: no Edit or Write."""
    claude = load_provider("scrutineer", "claude")

    tools = cast("list[str]", claude["tools"])
    assert {
        "Bash", "Read", "Grep", "Glob",
        "mcp__context_pack__*", "mcp__codegraph__*",
    } == set(tools), (
        "Scrutineer must have exactly Bash, Read, Grep, Glob plus "
        "context-pack and CodeGraph tools"
    )


@pytest.mark.parametrize(
    ("name", "model", "reasoning_effort"),
    [
        ("journeyman", "gpt-6.1-sol", "medium"),
        ("artisan", "gpt-6-luna", "xhigh"),
    ],
)
def test_delivery_subagent_codex_contract(
    name: str,
    model: str,
    reasoning_effort: str,
) -> None:
    """Delivery agents must retain their requested Codex execution settings."""
    codex = load_provider(name, "codex")

    assert codex["model"] == model, f"{name} must use {model} on Codex"
    assert codex["reasoning_effort"] == reasoning_effort, (
        f"{name} must use {reasoning_effort} reasoning effort on Codex"
    )
    assert codex["sandbox_mode"] == "workspace-write", (
        f"{name} must be able to implement its assigned work"
    )


def test_delivery_subagent_claude_tools_are_bounded() -> None:
    """Only the journeyman may delegate through Claude's Task tool."""
    journeyman = load_provider("journeyman", "claude")
    artisan = load_provider("artisan", "claude")
    editing_tools = {"Bash", "Read", "Grep", "Glob", "Edit", "Write"}

    assert set(cast("list[str]", journeyman["tools"])) == editing_tools | {
        "Task", "mcp__context_pack__*", "mcp__firecrawl__*",
        "mcp__deepwiki__*", "mcp__codegraph__*",
    }, "Journeyman must have editing tools plus Task for bounded delegation"
    assert set(cast("list[str]", artisan["tools"])) == editing_tools | {
        "mcp__context_pack__*", "mcp__codegraph__*",
    }, (
        "Artisan must have editing tools without Task or another delegation grant"
    )


@pytest.mark.parametrize("name", SUBAGENT_NAMES)
def test_codex_subagents_inherit_the_parent_mcp_registry(name: str) -> None:
    """Codex agents must inherit complete, secret-bearing parent MCP configs.

    A custom-agent ``mcp_servers`` table is a complete flattened registry, not
    a list of references to the parent configuration. Omitting it preserves
    access to every globally provisioned server, including CodeGraph for every
    agent and Firecrawl and DeepWiki for the journeyman.
    """
    codex = load_provider(name, "codex")
    assert "mcp_servers" not in codex, (
        f"{name} must inherit the parent Codex MCP registry rather than "
        "replace it with a partial flattened table"
    )


def test_claude_subagent_mcp_access_is_exact() -> None:
    """Claude agents must receive the requested named MCP server access."""
    expected = {
        "wyvern": {"codegraph"},
        "scribe": {"codegraph"},
        "alchemist": {"context_pack", "codegraph"},
        "scrutineer": {"context_pack", "codegraph"},
        "journeyman": {
            "context_pack",
            "firecrawl",
            "deepwiki",
            "codegraph",
        },
        "artisan": {"context_pack", "codegraph"},
        "natural-philosopher": {
            "context_pack", "firecrawl", "deepwiki", "codegraph",
        },
    }

    for name, expected_servers in expected.items():
        claude = load_provider(name, "claude")
        extra = cast("dict[str, object]", claude["extra_frontmatter"])
        actual_servers = cast("list[str]", extra["mcpServers"])
        assert set(actual_servers) == expected_servers, (
            f"{name} must expose exactly its intended Claude MCP allow-list"
        )
        tools = cast("list[str]", claude["tools"])
        patterns = [tool for tool in tools if tool.startswith("mcp__")]
        assert set(patterns) == {
            f"mcp__{server}__*" for server in expected_servers
        }, f"{name} must include exactly its declared MCP servers' tools"
        assert len(patterns) == len(expected_servers), (
            f"{name} must not duplicate MCP tool patterns"
        )


@pytest.mark.parametrize("name", SUBAGENT_NAMES)
def test_goose_subagents_inherit_parent_extensions(name: str) -> None:
    """Goose recipes must inherit provisioned MCP extensions from the parent."""
    goose = load_provider(name, "goose")
    assert "extensions" not in goose, (
        f"{name} must inherit the parent Goose extensions, including "
        "CodeGraph, Firecrawl, and DeepWiki"
    )


@pytest.mark.parametrize("name", ("journeyman", "artisan"))
def test_delivery_subagent_is_present_and_enables_every_provider(name: str) -> None:
    """Each delivery-agent definition must be installed for every provider."""
    entry = load_subagent_entry(name)

    assert entry["state"] == "present", (
        f"{name} must have state present so provisioning installs it"
    )
    providers = cast("dict[str, object]", entry["providers"])
    for provider_name in ("codex", "claude", "goose"):
        provider = cast("dict[str, object]", providers[provider_name])
        assert provider["enabled"] is True, (
            f"{name} must enable its {provider_name} provider definition"
        )


def test_journeyman_codex_nicknames_are_civil_engineers() -> None:
    """Journeyman's nickname pool must name builders of delivered works."""
    nicknames = cast(
        "list[str]", load_provider("journeyman", "codex")["nickname_candidates"]
    )

    assert nicknames, "Journeyman must ship a civil-engineering nickname pool"
    assert "brunel" not in nicknames, (
        "Journeyman's pool must not reuse a name from Scrutineer's pool"
    )
    assert "telford" in nicknames, (
        "Journeyman's nickname pool must draw from the great civil engineers"
    )


def test_artisan_codex_nicknames_are_master_craftspeople() -> None:
    """Artisan's nickname pool must name makers of single bounded works."""
    nicknames = cast(
        "list[str]", load_provider("artisan", "codex")["nickname_candidates"]
    )

    assert nicknames, "Artisan must ship a master-craft nickname pool"
    assert "stradivari" in nicknames, (
        "Artisan's nickname pool must draw from the master craftspeople"
    )


def test_journeyman_owns_delivery_and_bounded_delegation() -> None:
    """Journeyman instructions must preserve accountability and escalation."""
    instructions = _normalized(
        cast("str", load_subagent_entry("journeyman")["instructions"])
    )

    for required in (
        "full approved ExecPlan",
        "Treat approval of an ExecPlan or plateau assignment as authorization",
        "coherent, validated plateau",
        "remain accountable",
        "small, bounded, and independently measurable or testable",
        "exit clauses",
        "pack ID and a short summary",
        "Stop and escalate",
    ):
        assert required in instructions, (
            f"Journeyman instructions must retain the {required!r} contract"
        )


def test_artisan_requires_a_complete_bounded_packet_and_escalates() -> None:
    """Artisan instructions must reject ambiguity and scope expansion."""
    instructions = _normalized(
        cast("str", load_subagent_entry("artisan")["instructions"])
    )

    for required in (
        "exactly one bounded work item or process",
        "success and completion criteria",
        "uncompletable exit clauses",
        "Do not delegate",
        "Any uncertainty is an escalation condition",
        "Never broaden scope",
        "pack ID and a short summary",
    ):
        assert required in instructions, (
            f"Artisan instructions must retain the {required!r} contract"
        )


def _normalized(text: str) -> str:
    """Collapse all whitespace runs in *text* to single spaces.

    Prose contracts must survive re-wrapping of hard-wrapped Markdown and
    YAML blocks, so phrase assertions run against a whitespace-normalized
    view rather than the raw text.
    """
    return " ".join(text.split())


def _scrutineer_instructions() -> str:
    """Return scrutineer's provider-neutral instructions body."""
    entry = load_subagent_entry("scrutineer")
    return cast("str", entry["instructions"])


def test_scrutineer_scopes_docs_only_changes_to_markdown_gates() -> None:
    """Scrutineer must scope docs-only diffs to the Markdown gates.

    Running the code gates on a diff that touches only Markdown wastes
    wall-clock time and planner tokens without changing the verdict, so the
    instructions must carry an explicit docs-only scoping rule with a
    planner override.
    """
    instructions = _normalized(_scrutineer_instructions())

    assert "Docs-only scoping" in instructions, (
        "Scrutineer's gate selection must name a docs-only scoping rule so "
        "documentation diffs do not trigger the full code-gate set"
    )
    assert "every changed path ends in `.md`" in instructions, (
        "The docs-only rule must be triggered only when every changed path "
        "ends in `.md`, so a mixed diff still runs the full gate set"
    )
    assert "`make markdownlint` and `make nixie`" in instructions, (
        "The docs-only rule must still run both documentation gates"
    )
    assert "overrides this scoping" in instructions, (
        "The docs-only rule must state that an explicit planner instruction "
        "overrides the scoping so the planner can always demand a full run"
    )


def test_scrutineer_monitoring_rule_is_global_and_foreground_only() -> None:
    """Every monitoring assignment must remain active in the foreground."""
    instructions = _normalized(_scrutineer_instructions())

    for required in (
        "Hard rule for all monitoring",
        "Never start background or detached monitoring",
        "A listener started as a child of one foreground observer call",
        "stops, and joins before it returns",
        "this rule applies even if an assignment brief suggests otherwise",
        "Do not hand off, return, end the turn, or go idle",
        "report every pending or missing item as incomplete",
        "A background job's later result is never evidence",
        "foreground timeout shorter than eight minutes",
    ):
        assert required in instructions, (
            f"Scrutineer's global monitoring rule must retain {required!r}"
        )


def test_scrutineer_initializes_bundle_before_either_monitoring_flow() -> None:
    """Review-only monitoring must have a private evidence bundle to use."""
    instructions = _normalized(_scrutineer_instructions())
    bundle_setup = instructions.index(
        "Before dispatching either GitHub PR review or GitHub Actions monitoring"
    )

    for flow in (
        "GitHub PR agent review monitoring (when requested):",
        "GitHub Actions monitoring (when requested):",
    ):
        assert bundle_setup < instructions.index(flow), (
            f"Scrutineer must initialize its evidence bundle before {flow}"
        )

    for required in (
        "private, uniquely named evidence bundle",
        "`umask 077`",
        "`mktemp -d`",
        "`bundle_dir`",
    ):
        assert required in instructions, (
            f"Scrutineer's shared monitoring setup must retain {required!r}"
        )


def test_scrutineer_paginates_each_review_thread_comment_connection() -> None:
    """Nested review comments need a cursor independent of reviewThreads."""
    instructions = _normalized(_scrutineer_instructions())

    for required in (
        "`$threadCursor`",
        "pass that response's `reviewThreads.pageInfo.endCursor` as `"
        "$threadCursor` for the next outer page",
        "separate node lookup for that thread using its ID",
        "passing the initial thread result's `comments.pageInfo.endCursor` "
        "as `$commentsCursor` to start the next page",
        "`$commentsCursor`",
        "pass that same thread's returned `comments.pageInfo.endCursor` as `"
        "$commentsCursor` in the next node lookup for that thread",
        "repeating until `comments.pageInfo.hasNextPage` is false",
        "node(id: $threadId)",
        "comments(first: 100, after: $commentsCursor)",
        "Keep the thread ID with every fetched comment page",
    ):
        assert required in instructions, (
            "Scrutineer must retain independent per-thread pagination: "
            f"{required!r}"
        )


def test_scrutineer_rate_limit_wait_respects_observation_deadline() -> None:
    """A rate-limit delay must fit before the monitoring deadline."""
    instructions = _normalized(_scrutineer_instructions())

    for required in (
        "compute the remaining whole minutes before sleeping",
        "If fewer than 15 minutes remain, stop immediately",
        "upper_delay",
        'shuf -i "15-${upper_delay}" -n 1',
        'vsleep "${delay_minutes}m"',
        "Re-check the deadline afterwards",
        "only if the deadline still permits it",
        "do not retry; record the incomplete evidence",
    ):
        assert required in instructions, (
            f"Scrutineer's rate-limit policy must retain {required!r}"
        )


def test_scrutineer_report_marks_logs_as_canonical_evidence() -> None:
    """Scrutineer's report must direct the planner to the captured logs.

    The token saving from delegating gate runs is lost if the planning
    agent re-runs a gate to see its output, so the fixed report structure
    must carry a line telling the planner to read the cited log files
    instead.
    """
    raw = _scrutineer_instructions()
    instructions = _normalized(raw)

    assert "- Gate scope:" in raw, (
        "The Gate Run Report header must record the gate scope so the "
        "planner can see whether a docs-only or planner-directed scoping "
        "was applied"
    )
    assert "- Logs: canonical evidence under `/tmp`" in raw, (
        "The Gate Run Report header must mark the /tmp logs as canonical evidence"
    )
    assert "read the cited files instead of re-running gates" in instructions, (
        "The report must tell the planner to read the cited log files "
        "rather than re-running gates, or the delegation saves nothing"
    )


@pytest.mark.parametrize(
    "capability",
    [
        "deterministic commit gates",
        "CodeRabbit review monitoring",
        "GitHub Actions",
        "GitHub Event Streams",
        "gh run watch",
        "summary bundle",
    ],
)
def test_scrutineer_description_advertises_monitoring(capability: str) -> None:
    """Agent selection must expose gates, review monitoring, and Actions watching."""
    entry = load_subagent_entry("scrutineer")
    description = _normalized(cast("str", entry["description"]))

    assert capability in description, (
        f"Scrutineer's description must advertise {capability!r}"
    )


def test_scrutineer_description_puts_event_streams_before_polling() -> None:
    """The advertised default must be the stream, with polling as fallback."""
    entry = load_subagent_entry("scrutineer")
    description = _normalized(cast("str", entry["description"]))

    stream = description.index("GitHub Event Streams")
    polling = description.index("gh run watch")
    assert stream < polling, (
        "Scrutineer's description must name Event Streams before the fallback "
        "watcher, so polling is not advertised as the default"
    )


@pytest.mark.parametrize(
    "required",
    [
        "gh event listen",
        "--event com.github.pull_request.check_suite.status.changed.v1",
        "--follow",
        "gh --version",
        "2.105.0",
        "Event Streams preview access",
        "joined background observer loop",
        "Listening for events.",
        "Listening for events on a new subscription.",
        "does not replay events",
        "attach race",
        "not proof that all CI passed",
        "status `8`",
        "observation checkpoint",
        "assignment deadline",
        "remaining assignment budget",
        "execution_allowance_seconds",
        "status_checkpoint_seconds",
        "reconcile_timeout_seconds",
        "five-second cleanup margin",
        "expected-checks.txt",
        "call_expected_checks",
        "statusCheckRollup",
        "workflowName",
        "checks_stderr_file",
        "call_start",
        "remaining_assignment",
        "call_seconds",
        'if [ "$call_seconds" -gt 1800 ]; then call_seconds=1800; fi',
        "call_deadline",
        "fallback_start",
        "url_timeout",
        "pr_url_status",
        "view_timeout",
        "checks_timeout",
        "watch-call-",
        "watch-latest",
        "refresh_seconds",
        "status_due_file",
        "status_last_file",
        "status_backoff_file",
        "status_blocked_file",
        "status_tsv",
        "status_error",
        "retry_after",
        "reset_at",
        "x-ratelimit-reset",
        "the later of `x-ratelimit-reset`",
        "backoff_until",
        "call_tag",
        "event-stream.jsonl",
        "event-stream.stderr",
        "event-stream.exit",
        "reconcile-",
        "stream-call-",
        "stop_reason=terminal",
        "observation-error",
        "superseded",
        'wait "$listen_pid" || stream_status=$?',
        "watch.bound",
        "status-check-",
        "assignment_bundle_dir",
        "status_state_dir",
        "stream_paused",
        "expected_checks_error",
        "confirm_head",
        "confirm_status",
        "api graphql",
        "contexts(first:100,after:$after)",
        "provider.json",
        "provider-pages.jsonl",
        "read_provider_rollup",
        "now_epoch",
        "status_gate_active",
        "reconcile_result",
        "status.refresh",
        "verification.incomplete",
        "run-list.failed",
        "feature is not enabled",
        "--hostname",
        "headRefOid,baseRefOid",
        "verification-base.stderr",
        "recheck-base.deferred",
        "detailsUrl // empty",
        "reconcile.deferred",
        "run-base.stderr",
        "run.snapshot.failed",
        "no checks reported",
        '.pull_requests[]?',
        '.base.sha',
        "status.refresh-seconds",
        "reconcile-$checkpoint.start",
        "endCursor",
        ".checkSuite.app.slug",
        "targetUrl",
        "resolution.deferred",
        "verification.deferred",
        "new-runs",
        "reconcile-$checkpoint.rate-limited",
        "status-check.deferred",
        "write_deferral",
        "view.deferred",
        "recheck.deferred",
        "failed-log.deferred",
        "EXPECTED",
        "Status-only pull requests",
        "status_only_deadline",
        "status_only_stop",
        "status-only.new-runs",
        "status_only_stop=bounded-call",
        "status-only.bound",
        "status-only.stop",
        "bounded-call checkpoint",
        "runtimes that cannot run the joined observer loop",
        "Bounded CI polling fallback",
        "30 seconds",
        "60 seconds",
        "Retry-After",
        "transport evidence, not run identity",
        "recorded attempt",
        "latest-attempt recheck",
    ],
)
def test_scrutineer_prefers_event_streams_for_pr_ci(required: str) -> None:
    """The stream path is bounded and reconciled, and polling is the fallback."""
    instructions = _normalized(_scrutineer_instructions())

    assert required in instructions, (
        f"Scrutineer's PR CI wait must retain {required!r}"
    )


def test_scrutineer_actions_wait_is_not_polling_by_default() -> None:
    """A return to default `gh run watch` polling must fail the contract."""
    instructions = _normalized(_scrutineer_instructions())
    actions = instructions.split("GitHub Actions monitoring (when requested):", 1)[1]

    stream = actions.index("gh event listen")
    fallback = actions.index("Bounded CI polling fallback")
    watch = actions.index("gh run watch")
    assert stream < fallback < watch, (
        "the stream procedure must precede the explicitly named fallback, "
        f"which must precede the fallback watcher: {stream}, {fallback}, {watch}"
    )
    assert "In the polling fallback, watch each selected run" in actions, (
        "`gh run watch` must be introduced as the polling fallback, not as the "
        "default PR CI wait"
    )
    assert "Watch each selected run with `gh run watch`" not in actions, (
        "the manifest must not retain the old default-polling instruction"
    )


@pytest.mark.parametrize(
    "required",
    [
        'gh run watch "$run_id" --repo "$repo" --exit-status',
        "--interval 30",
        'timeout "${watch_seconds}s"',
        "remaining_assignment=$(( deadline_epoch - fallback_start ))",
        'gh run view "$run_id" --repo "$repo" --attempt "$attempt"',
        "--json status,conclusion,headSha,attempt,jobs,url",
        "--log-failed",
        'gh run view --job "$job_id" --repo "$repo" --log',
        "watch_status=$?",
        "Never use `&&` to gate failure-log collection",
        'run_status=$(jq -r \'.status // "unknown"\'',
        'if [ "$run_status" = "completed" ]',
        '[ "$run_conclusion" != "success" ]',
        "failed-log.omitted",
        "candidate-runs.txt",
        "non-actions-checks.txt",
        "candidates.missing",
        "candidate-identity.txt",
        "attempt.superseded",
        "pr-head-synthetic-merge",
    ],
)
def test_scrutineer_actions_commands_preserve_failure_evidence(
    required: str,
) -> None:
    """Watching and log collection must retain explicit run and exit identities."""
    instructions = _normalized(_scrutineer_instructions())

    assert required in instructions, (
        f"Scrutineer's Actions instructions must retain {required!r}"
    )


@pytest.mark.parametrize(
    "required",
    [
        "expected commit SHA",
        "run ID and attempt",
        "reports check links, not run identities",
        "Confirm every candidate with `gh run view` before it enters",
        "non-Actions checks",
        "Never substitute the latest run on a branch",
        "synthetic merge of that head into the base",
        "post-merge integration",
        "Only `status=completed` with `conclusion=success`",
        "cancelled, timed_out, skipped, neutral, action_required",
        "watcher exit code alone is not a workflow verdict",
        "`timeout` exits `124` when it stops the watcher",
        "deadline-reached",
        "not as a workflow failure",
        "An empty run list is not success",
        "monitoring-only",
        "Do not rerun, cancel, dispatch, approve, or merge",
        "infrastructure-error",
    ],
)
def test_scrutineer_actions_monitoring_is_candidate_bound_and_read_only(
    required: str,
) -> None:
    """Missing, stale, or non-successful evidence cannot authorize advancement."""
    instructions = _normalized(_scrutineer_instructions())

    assert required in instructions, (
        f"Scrutineer's Actions safety contract must retain {required!r}"
    )


@pytest.mark.parametrize(
    "required",
    [
        "## GitHub Actions",
        "## Summary Bundle",
        "summary.md",
        "run.json",
        "watch.log",
        "failed.log",
        "failed-log.stderr",
        "summoning agent",
        "failed job and step names",
        "missing, expired, or inaccessible logs",
        "`failed.log` and `failed-log.stderr` are conditional",
        "Record in the manifest why each expected artefact is absent",
        "not-requested",
        "Never overwrite an earlier attempt",
    ],
)
def test_scrutineer_actions_handoff_contains_summary_and_captured_logs(
    required: str,
) -> None:
    """The summoner must receive inspectable evidence rather than a bare verdict."""
    instructions = _normalized(_scrutineer_instructions())

    assert required in instructions, (
        f"Scrutineer's Actions summary bundle must retain {required!r}"
    )


def test_scrutineer_retains_local_gates_and_optional_coderabbit_review() -> None:
    """Actions monitoring must not weaken gate ownership or review prerequisites."""
    instructions = _normalized(_scrutineer_instructions())

    for required in (
        "You never edit tracked files",
        "Run gates strictly sequentially",
        "Sequencing applies to this candidate only",
        "Do not wait for unrelated repositories, worktrees, or the host to become idle",
        "Wait outside the queue only for an explicitly identified exclusive resource",
        "`coderabbit review --agent`",
        "requests a review *and* every applicable deterministic gate",
    ):
        assert required in instructions, (
            f"Scrutineer's existing execution contract must retain {required!r}"
        )
