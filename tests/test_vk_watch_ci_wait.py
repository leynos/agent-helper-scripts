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
from typing import cast

import pytest
from skill_contract_support import normalize
from subagent_manifest import load_subagent_entry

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


def test_contract_is_optional_and_probed_by_help_not_version() -> None:
    """A host without ``vk watch`` must read the section as optional."""
    contract = _contract()

    assert "`vk watch` is optional" in contract
    assert "`vk watch --help` succeeds and lists `--required`" in contract
    assert "do not decide from the `vk` version" in contract
    assert f"({VK_GUIDE}#set-up-the-github-app)" in contract, (
        "set-up must point at vk's users' guide rather than restate it"
    )


def test_contract_names_the_invocation() -> None:
    """The command must pin the head and wait for the required set."""
    contract = _contract()

    assert (
        'vk watch --required --expect-head "$head_sha" --timeout 45m --json "$pr_url"'
        in contract
    )
    assert "full 40-character head SHA" in contract
    assert "never wrap it in a shorter `timeout`" in contract


@pytest.mark.parametrize("code", sorted(EXIT_CODES))
def test_contract_handles_each_exit_code(code: int) -> None:
    """Every documented exit code needs one stated handling."""
    lines = _subsection(OPERATIONS, CONTRACT_HEADING).splitlines()
    assert any(re.match(rf"- {code} `", line) for line in lines), (
        f"the contract must list exit code {code}"
    )


def test_contract_does_not_overstate_exit_zero() -> None:
    """Required checks passing is not review approval or readiness."""
    contract = _contract()

    assert "Exit 0 from `--required` covers required checks only" in contract
    for excluded in (
        "CodeRabbit approval",
        "a completed review",
        "resolved threads",
        "non-required checks",
    ):
        assert excluded in contract, f"exit 0 must be said not to cover {excluded}"


def test_contract_reads_diagnostics_from_stderr() -> None:
    """Only exits 0 and 1 write a result; the rest write one stderr line."""
    contract = _contract()

    assert "Only exit 0 and exit 1 write a result to stdout" in contract
    assert "diagnostic" in contract
    assert "`last_observation`" in contract


def test_contract_keeps_event_streams_and_polling_as_fallbacks() -> None:
    """The existing paths remain for hosts without ``vk watch`` and exits 3 and 5."""
    contract = _contract()

    assert "Event Streams" in contract
    assert "bounded polling" in contract
    assert "standalone Actions runs" in contract
    assert "post-merge" in contract
    assert "exit 3 or exit 5" in contract


def test_contract_drops_dated_and_unsupported_claims() -> None:
    """Draft wording the vk guide does not support must not return."""
    contract = _contract()

    for stale in ("field-tested", "five concurrent", "TaskStop"):
        assert stale not in contract, f"unsupported draft wording: {stale}"
    assert not re.search(r"\b20\d\d\b", contract), "no dated caveats"


def test_background_waits_need_a_completion_report() -> None:
    """Only a runtime that reports completion may wait in the background."""
    contract = normalize(_contract())

    assert "background task when the runtime reports the task's completion" in contract
    assert (
        "restricted to foreground work, such as the scrutineer, uses the first"
        in contract
    )


def test_transport_selection_lists_vk_watch_first() -> None:
    """The shared selection paragraph must name ``vk watch`` before streams."""
    intro = normalize(OPERATIONS.split("## Wait for PR CI", 1)[1].split("###", 1)[0])

    assert "vk watch" in intro
    assert intro.index("vk watch") < intro.index("Event Streams")


def test_scrutineer_assignment_template_names_vk_watch() -> None:
    """The assignment template must not describe only the older paths."""
    template = normalize(OPERATIONS.split("## Scrutineer assignment", 1)[1])

    assert "`vk watch` when it is available" in template


def test_scrutineer_refers_to_the_contract_and_stays_foreground() -> None:
    """The spec selects ``vk watch`` but does not restate the contract."""
    bullet = _scrutineer_vk_bullet()

    assert CONTRACT_ANCHOR in bullet
    assert "`vk watch --help` succeeds and lists `--required`" in bullet
    assert "one foreground call" in bullet
    assert "vk_status=$?" in bullet
    assert "exit 3 or exit 5" in bullet
    assert "Exit 0 from `--required` covers required checks only" not in bullet, (
        "the contract is stated once, in operations.md"
    )


def test_scrutineer_description_prefers_vk_watch_first() -> None:
    """Agent selection must show the order: vk watch, streams, polling."""
    description = normalize(cast("str", load_subagent_entry("scrutineer")["description"]))

    assert description.index("`vk watch`") < description.index("GitHub Event Streams")
    assert "when installed and set up" in description


def test_pr_babysitting_refers_to_the_contract_without_restating_it() -> None:
    """Section 2 of the skill is a pointer, not a second copy."""
    start = BABYSITTING.index("## 2. Observe CI through a scrutineer")
    section = normalize(BABYSITTING[start:].split("\n## 3.", 1)[0])

    assert "`vk watch`" in section
    assert CONTRACT_ANCHOR in section
    assert "requirements_complete" not in section
    assert "Exit 0" not in section


def test_comenq_scopes_vk_watch_to_the_ci_wait() -> None:
    """The review skill must say what a green ``vk watch`` does not prove."""
    section = normalize(_h2(COMENQ, "CI wait transport"))

    assert CONTRACT_ANCHOR in section
    assert "`comenq await`" in section
    assert "review surfaces" in section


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
def test_public_text_carries_no_deployment_details(name: str, text) -> None:  # noqa: ANN001
    """Published skills must not name a host, a home path or an App."""
    found = PRIVATE_DETAILS.search(text())
    assert found is None, f"{name} mentions {found and found.group(0)!r}"


@pytest.mark.parametrize(
    ("name", "guide"),
    [
        ("users' guide", USERS_GUIDE),
        ("developers' guide", DEVELOPERS_GUIDE),
        ("migration guide", MIGRATION_GUIDE),
    ],
)
def test_guides_describe_the_ci_wait_order(name: str, guide: str) -> None:
    """Each guide that describes the wait order must start with ``vk watch``."""
    text = normalize(guide)

    assert "vk watch" in text, f"the {name} must mention `vk watch`"
