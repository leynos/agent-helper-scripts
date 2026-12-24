"""Contract tests for the optional ``vk watch`` pull-request CI wait.

``skills/pr-babysitting/references/operations.md`` states the whole ``vk
watch`` contract once, under ``Wait for PR CI``. The scrutineer definition,
the ``pr-babysitting`` skill, the ``comenq-coderabbit`` skill and the guides
refer to it. These tests pin that division so the places cannot drift, and keep
the public text free of details that belong to one deployment.

They read prose only: no ``vk``, GitHub or network access is involved.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from skill_contract_support import normalize
from subagent_manifest import load_subagent_entry

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = (ROOT / "skills/pr-babysitting/references/operations.md").read_text(
    encoding="utf-8"
)
BABYSITTING = (ROOT / "skills/pr-babysitting/SKILL.md").read_text(encoding="utf-8")
COMENQ = (ROOT / "skills/comenq-coderabbit/SKILL.md").read_text(encoding="utf-8")
USERS_GUIDE = (ROOT / "docs/users-guide.md").read_text(encoding="utf-8")
DEVELOPERS_GUIDE = (ROOT / "docs/developers-guide.md").read_text(encoding="utf-8")
MIGRATION_GUIDE = (ROOT / "docs/v0-3-0-migration-guide.md").read_text(
    encoding="utf-8"
)

VK_GUIDE = "https://github.com/leynos/vk/blob/main/docs/users-guide.md"
VK_SCRIPT = (ROOT / "agents/scripts/scrutineer-vk-watch").read_text(encoding="utf-8")
PREFER_VK_WATCH_URL = (
    "https://github.com/leynos/agent-helper-scripts/blob/main/"
    "skills/pr-babysitting/references/operations.md#prefer-vk-watch"
)
CONTRACT_HEADING = "Prefer `vk watch`"
CONTRACT_ANCHOR = "operations.md#prefer-vk-watch"
EXIT_CODES = {0, 1, 2, 3, 4, 5, 8, 130}

#: Text that identifies one deployment and has no place in a public skill.
PRIVATE_DETAILS = re.compile(
    r"/home/|/data/|~/\.config|watch-host\.toml|github-app\.pem|"
    r"app_id|App ID",
)


def _subsection(markdown: str, heading: str) -> str:
    """Return one unique level-3 section body, wrapping preserved."""
    matches = re.findall(
        r"^### " + re.escape(heading) + r"[ \t]*\n(.*?)(?=^##+ |\Z)",
        markdown,
        re.M | re.S,
    )
    assert len(matches) == 1, f"expected one section: {heading}"
    return matches[0]


def _contract() -> str:
    """Return the normalized canonical contract."""
    return normalize(_subsection(OPERATIONS, CONTRACT_HEADING))


def _scrutineer_vk_bullet() -> str:
    """Return the normalized scrutineer bullet that selects ``vk watch``."""
    instructions = cast("str", load_subagent_entry("scrutineer")["instructions"])
    matches = re.findall(
        r"^- (Prefer `vk watch`.*?)(?=^- )",
        instructions,
        re.M | re.S,
    )
    assert len(matches) == 1, "scrutineer needs one `vk watch` selection bullet"
    return normalize(matches[0])

def _bullet(code: int) -> str:
    """Return the normalized exit-code bullet for ``code`` in the contract."""
    body = _subsection(OPERATIONS, CONTRACT_HEADING)
    matches = re.findall(
        rf"^- {code} `.*?(?=^- \d|^\S)", body, re.M | re.S
    )
    assert len(matches) == 1, f"the contract needs one bullet for exit {code}"
    return normalize(matches[0])


def _paragraph(text: str, start: str) -> str:
    """Return the normalized paragraph of ``text`` that begins with ``start``."""
    matches = [
        normalize(block)
        for block in re.split(r"\n\s*\n", text)
        if block.lstrip().startswith(start)
    ]
    assert len(matches) == 1, f"expected one paragraph starting {start!r}"
    return matches[0]


def _window(guide: str) -> str:
    """Return the normalized guide text that follows its first ``vk watch``."""
    text = normalize(guide)
    return text[text.index("`vk watch`") :][:2200]


def test_contract_is_optional_and_probed_by_help_not_version() -> None:
    """A host without ``vk watch`` must read the section as optional."""
    contract = _contract()

    assert "`vk watch` is optional" in contract, (
        "the contract must say vk watch is optional"
    )
    assert "`vk watch --help` succeeds and lists `--required`" in contract, (
        "the contract must probe with `vk watch --help` and `--required`"
    )
    assert "do not decide from the `vk` version" in contract, (
        "the contract must not let the vk version decide availability"
    )
    assert f"({VK_GUIDE}#set-up-the-github-app)" in contract, (
        "set-up must point at vk's users' guide rather than restate it"
    )


def test_contract_names_the_invocation() -> None:
    """The section must run the script, which pins the head and the required set."""
    contract = _contract()

    assert (
        'scrutineer-vk-watch" --pr-url "$pr_url" \\ --expected-head "$head_sha" '
        '--expected-base "$base_sha" \\ --bundle-dir "$evidence_dir" '
        '--deadline "$vk_deadline"'
    ) in contract, "the section must publish the script's invocation"
    assert "vk_watch --required" in VK_SCRIPT, (
        "the script must start with the required-set watch"
    )
    assert (
        '--expect-head "$expected_head" --timeout "${vk_left}s" --json "$pr_url"'
        in VK_SCRIPT
    ), "the script must pin the head, ask for JSON and set the timeout from the budget"
    assert "full 40-character head and base SHAs" in contract, (
        "the contract must demand the full head and base SHAs"
    )
    assert "never wrap it in a shorter `timeout`" in contract, (
        "the contract must forbid a shorter outer timeout"
    )


def test_contract_takes_the_deadline_from_its_caller() -> None:
    """The timeout comes from the caller's deadline, not from a fixed number."""
    contract = _contract()

    for phrase in (
        "`vk_deadline`",
        "works out the time left before every invocation, including the rerun",
        "never more than 24 hours",
        "`no-budget` means no time was left",
        "exits 2 on a usage error, which includes a missing or malformed "
        "`--deadline` or `--expected-base`",
        "exits 0 whenever it reported an outcome",
        "reads the live head and base once after a pass",
        "reports `superseded` if either differs from `head_sha` or `base_sha`",
    ):
        assert phrase in contract, f"the contract must state: {phrase}"
    assert "--timeout 45m" not in VK_SCRIPT, "the script must not hard-code a timeout"


def test_the_scrutineer_passes_its_deadline_and_reports_missing_budget() -> None:
    """The scrutineer rule must match the script: deadline in, no watch without time."""
    bullet = _scrutineer_vk_bullet()

    for phrase in (
        "`vk_deadline`",
        "remaining observation budget",
        "starts no watch when no time is left",
        "`no-budget` is reported as incomplete CI evidence",
        "with the assigned head and base",
        "reports `superseded` if either differs from the assignment",
        "a usage error (exit 2, such as a malformed base or deadline) is "
        "corrected once",
    ):
        assert phrase in bullet, f"the scrutineer rule must state: {phrase}"


#: What each exit-code bullet must say, so inverting its handling fails.
EXIT_HANDLING = {
    0: (
        "unless `evidence_complete` is false",
        "an absent field is not false",
        "read the live check set",
    ),
    1: ("a verdict", "failure logs"),
    2: (
        "`host_config_missing`",
        "use the fallbacks at once",
        "do not create or edit credentials or configuration",
        "correct the invocation once",
    ),
    3: ("Use the fallbacks", "record the code"),
    4: ("superseded", "full SHA as `--expect-head`"),
    5: (
        "`no_required_checks`",
        "run once more without `--required`",
        "before the fallbacks",
        "Otherwise use the fallbacks",
    ),
    8: ("not a verdict", "`last_observation`", "as incomplete"),
    130: ("report it", "not a verdict"),
}


@pytest.mark.parametrize("code", sorted(EXIT_CODES))
def test_contract_handles_each_exit_code(code: int) -> None:
    """Each exit code's own bullet must state its handling."""
    bullet = _bullet(code)

    for phrase in EXIT_HANDLING[code]:
        assert phrase in bullet, f"the exit {code} bullet must say {phrase!r}"


def test_exit_codes_table_covers_every_code() -> None:
    """The handling table must not drift from the codes the contract lists."""
    assert set(EXIT_HANDLING) == EXIT_CODES, "every exit code needs handling text"


def test_contract_does_not_overstate_exit_zero() -> None:
    """Required checks passing is not review approval or readiness."""
    paragraph = _paragraph(
        _subsection(OPERATIONS, CONTRACT_HEADING), "Exit 0 from `--required`"
    )

    assert paragraph.startswith(
        "Exit 0 from `--required` covers required checks only"
    ), "the exit 0 scope paragraph must open with the required-checks-only rule"
    for excluded in (
        "CodeRabbit approval",
        "a completed review",
        "resolved threads",
        "non-required checks",
    ):
        assert excluded in paragraph, (
            f"the exit 0 scope paragraph must say it is not {excluded}"
        )


def test_completeness_rule_does_not_read_a_missing_field_as_false() -> None:
    """``requirements_complete`` appears only with ``--required``."""
    bullet = _bullet(0)

    assert "`requirements_complete`" in bullet, "exit 0 must name the field"
    assert "only with `--required`" in bullet, (
        "the rule must say the field is present only with --required"
    )
    assert "an absent field is not false" in bullet, (
        "an absent completeness field must not be read as false"
    )


def test_contract_reads_diagnostics_from_stderr() -> None:
    """Only exits 0 and 1 write a result; the rest write one stderr line."""
    contract = _contract()

    assert "Only exit 0 and exit 1 write a result to stdout" in contract, (
        "the contract must say which exits write a result"
    )
    assert "one diagnostic JSON line to stderr" in contract, (
        "the contract must say diagnostics go to stderr"
    )
    assert "`last_observation`" in contract, (
        "the contract must name the timeout diagnostic field"
    )
    assert "one set of files for every invocation" in contract, (
        "each invocation needs its own evidence files"
    )


def test_contract_keeps_event_streams_and_polling_as_fallbacks() -> None:
    """The existing paths remain for hosts without ``vk watch`` and exits 3 and 5."""
    closing = _paragraph(
        _subsection(OPERATIONS, CONTRACT_HEADING), "Use the Event Streams"
    )

    for phrase in (
        "Event Streams and bounded polling paths below, in that order",
        "`vk watch` is not available",
        "exit 3 or exit 5",
        "exit 2 with a host configuration code",
        "standalone Actions runs",
        "post-merge",
    ):
        assert phrase in closing, f"the fallback paragraph must say {phrase!r}"


def test_contract_drops_dated_and_unsupported_claims() -> None:
    """Draft wording the vk guide does not support must not return."""
    contract = _contract()

    for stale in ("field-tested", "five concurrent", "TaskStop", "you started"):
        assert stale not in contract, f"unsupported draft wording: {stale}"
    assert not re.search(r"\b20\d\d\b", contract), "no dated caveats"


def test_contract_uses_no_second_person() -> None:
    """The contract is written without second-person pronouns."""
    found = re.search(r"\byou(r|rs)?\b", _contract(), re.I)

    assert found is None, f"second person in the contract: {found and found.group(0)!r}"


def test_transport_selection_lists_vk_watch_first() -> None:
    """The shared selection paragraph must name ``vk watch`` before streams."""
    intro = normalize(OPERATIONS.split("## Wait for PR CI", 1)[1].split("###", 1)[0])

    assert intro.startswith("Use one transport-selection procedure"), (
        "the selection paragraph must open the section"
    )
    assert re.search(
        r"Prefer \[`vk watch`\]\(#prefer-vk-watch\) when it is installed and set up"
        r".*?prefer GitHub Event Streams",
        intro,
    ), "the selection sentence must put vk watch before Event Streams"


def test_scrutineer_assignment_template_names_vk_watch() -> None:
    """The assignment template must not describe only the older paths."""
    template = normalize(OPERATIONS.split("## Scrutineer assignment", 1)[1])

    assert re.search(
        r"prefer `vk watch` when it is available, then the Event Streams path "
        r"when eligible, and use the bounded polling fallback otherwise",
        template,
    ), "the template must order vk watch, Event Streams, then polling"


def test_scrutineer_refers_to_the_contract_and_stays_foreground() -> None:
    """The spec selects ``vk watch`` but does not restate the contract."""
    bullet = _scrutineer_vk_bullet()

    assert CONTRACT_ANCHOR in bullet, "the bullet must refer to the contract"
    assert "`vk watch --help` succeeds and lists `--required`" in bullet, (
        "the bullet must probe with `vk watch --help`"
    )
    assert "one foreground call" in bullet, "the scrutineer must stay foreground"
    assert "Exit 0 from `--required` covers required checks only" not in bullet, (
        "the contract is stated once, in operations.md"
    )


def test_scrutineer_runs_the_script_and_names_its_files() -> None:
    """The bullet runs the script and says where its files go."""
    bullet = _scrutineer_vk_bullet()

    for phrase in (
        'scrutineer-vk-watch --pr-url "$pr_url"',
        '--bundle-dir "$bundle_dir"',
        "vk-watch-N.json",
        "vk-watch-N.err",
        "vk-watch-N.status",
        "`vk_outcome`",
    ):
        assert phrase in bullet, f"the bullet must say {phrase!r}"
    assert "vk_status=$?" not in bullet, (
        "the capture steps live in the script, not in the bullet"
    )


def test_scrutineer_falls_back_without_creating_credentials() -> None:
    """Exit 2 with a host configuration code goes straight to the fallbacks."""
    bullet = _scrutineer_vk_bullet()

    for phrase in (
        "exit 2 with a host configuration code",
        "`host_config_missing`",
        "exit 3 or exit 5",
        "`no_required_checks`",
        "without `--required`",
        "never create credentials or configuration",
    ):
        assert phrase in bullet, f"the fallback list must say {phrase!r}"


def test_scrutineer_description_prefers_vk_watch_first() -> None:
    """Agent selection must show the order: vk watch, streams, polling."""
    description = normalize(
        cast("str", load_subagent_entry("scrutineer")["description"])
    )

    assert (
        "preferring `vk watch` when installed and set up for pull-request CI"
        " waits, then GitHub Event Streams" in description
    ), "the description must order vk watch before Event Streams"


def test_pr_babysitting_refers_to_the_contract_without_restating_it() -> None:
    """Section 2 of the skill is a pointer, not a second copy."""
    start = BABYSITTING.index("## 2. Observe CI through a scrutineer")
    section = normalize(BABYSITTING[start:].split("\n## 3.", 1)[0])

    assert "`vk watch`" in section, "section 2 must name vk watch"
    assert CONTRACT_ANCHOR in section, "section 2 must link the contract"
    assert "requirements_complete" not in section, "no second copy of the fields"
    assert "Exit 0" not in section, "no second copy of the exit codes"


def test_comenq_scopes_vk_watch_to_the_ci_wait() -> None:
    """The review skill must say what a green ``vk watch`` does not prove."""
    section = normalize(_h2(COMENQ, "CI wait transport"))

    assert f"({PREFER_VK_WATCH_URL})" in section, (
        "the skill must link the contract with the canonical absolute path"
    )
    assert re.search(
        r"A passing `vk watch` covers CI only: it does not replace "
        r"`comenq await` or reading the review surfaces",
        section,
    ), "the skill must scope a passing vk watch to CI"


def _h2(markdown: str, heading: str) -> str:
    """Return one unique level-2 body."""
    matches = re.findall(
        r"^## " + re.escape(heading) + r"[ \t]*\n(.*?)(?=^## |\Z)",
        markdown,
        re.M | re.S,
    )
    assert len(matches) == 1, f"expected one section: {heading}"
    return matches[0]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("contract", lambda: _subsection(OPERATIONS, CONTRACT_HEADING)),
        ("scrutineer bullet", _scrutineer_vk_bullet),
        ("pr-babysitting skill", lambda: BABYSITTING),
        ("comenq-coderabbit skill", lambda: COMENQ),
    ],
)
def test_public_text_carries_no_deployment_details(
    name: str, text: Callable[[], str]
) -> None:
    """Published skills must not name a host, a home path or an App."""
    found = PRIVATE_DETAILS.search(text())
    assert found is None, f"{name} mentions {found and found.group(0)!r}"


GUIDE_RULES = (
    (
        r"exit 5 with `no_required_checks`[^.]*rerun[^.]*without `--required`"
        r"[^.]*before any fallback",
        "no_required_checks must be rerun without --required before any fallback",
    ),
    (
        r"exit 2 with `host_config_missing`[^.]*exit 3 or 5[^.]*fallbacks"
        r"[^.]*never creates credentials",
        "host_config_missing, exit 3 and exit 5 must go to the fallbacks without "
        "creating credentials",
    ),
    (
        r"exit 0 is a verdict unless `evidence_complete` is false or, when "
        r"present, `requirements_complete` is false",
        "exit 0 must be qualified by the completeness fields",
    ),
)


@pytest.mark.parametrize(
    ("name", "guide"),
    [
        ("users' guide", USERS_GUIDE),
        ("developers' guide", DEVELOPERS_GUIDE),
        ("migration guide", MIGRATION_GUIDE),
    ],
)
def test_guides_describe_the_ci_wait_order_and_fallbacks(
    name: str, guide: str
) -> None:
    """Each guide puts ``vk watch`` first, as optional, and ties each rule."""
    window = _window(guide)

    assert "optional" in window, f"the {name} must call vk watch optional"
    assert window.index("optional") < window.index("Event Streams"), (
        f"the {name} must introduce vk watch before Event Streams"
    )
    for pattern, message in GUIDE_RULES:
        assert re.search(pattern, window, re.I), f"the {name}: {message}"
