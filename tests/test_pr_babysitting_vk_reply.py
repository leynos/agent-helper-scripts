"""Check the `vk reply` route documented for replies to existing comments.

The module runs the shell fence in the reply section of `comments.md` against
offline `vk` and `shuf` doubles, and guards the routing, body, retry and
fallback clauses in the skill. The helper's own behaviour is covered by
`test_pr_babysitting_comment_identity`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from skill_contract_support import normalize, raw_section


ROOT = Path(__file__).resolve().parents[1]
COMMENTS = ROOT / "skills/pr-babysitting/references/comments.md"
SKILL = ROOT / "skills/pr-babysitting/SKILL.md"
HEADING = "Replies with `vk reply`"
TARGET = "7#issuecomment-456"

VK_DOUBLE = """import json, os, sys
with open(os.environ["CALLS"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
"""
# Take the last record, so the choice is visibly the one `shuf` made. Like
# `shuf`, print nothing when there is no record.
SHUF_DOUBLE = """import sys
assert sys.argv[1:] == ["-n", "1"], "select exactly one credential name"
for name in sys.stdin.read().splitlines()[-1:]:
    print(name)
"""


def reply_fence() -> str:
    """Return the only shell fence in the reply section."""
    fences = re.findall(
        r"^```bash\n(.*?)^```$", raw_section(COMMENTS.read_text(), HEADING), re.M | re.S
    )
    assert len(fences) == 1, "the reply section must ship one runnable command"
    return fences[0]


def run_fence(root: Path, config: str | None) -> list[str]:
    """Run the documented command and return the arguments `vk` received."""
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for name, source in (("vk", VK_DOUBLE), ("shuf", SHUF_DOUBLE)):
        executable = bin_dir / name
        executable.write_text(f"#!{sys.executable}\n{source}")
        executable.chmod(0o755)
    (bin_dir / "python3").symlink_to(sys.executable)
    if config is not None:
        path = root / "config/vk/config.toml"
        path.parent.mkdir(parents=True)
        path.write_text(config)
    calls = root / "calls.jsonl"
    env = {
        "HOME": str(root), "XDG_CONFIG_HOME": str(root / "config"), "CALLS": str(calls),
        "PATH": f"{bin_dir}:{os.environ['PATH']}", "target": TARGET,
        "repo": "example-owner/example", "body_file": "body.md",
    }
    result = subprocess.run(
        ["/bin/bash", "-euo", "pipefail", "-c", reply_fence()],
        env=env, cwd=root, text=True, capture_output=True, check=False, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(calls.read_text())


BASE_ARGS = ["reply", TARGET, "--repo", "example-owner/example",
             "--body-file", "body.md", "--json"]


@pytest.mark.parametrize(
    ("config", "selector"),
    [
        ('[reply]\ngithub_token_files = ["~/a/first", "~/b/second"]\n',
         ["--posting-credential", "second"]),
        ('[reply]\ngithub_token_file = "~/a/only"\n', []),
        ("[other]\nvalue = 1\n", []),
        (None, []),
    ],
    ids=["pool", "single-file", "no-reply-table", "no-config"],
)
def test_documented_command_selects_a_configured_name(
    tmp_path: Path, config: str | None, selector: list[str],
) -> None:
    """A pool passes one file name to vk; other shapes pass no selector."""
    assert run_fence(tmp_path, config) == BASE_ARGS + selector


@pytest.mark.parametrize(
    "clause",
    [
        "do **not** start the body with `@coderabbitai`",
        "**do** start the body with `@coderabbitai`",
        "leave `--mention` off",
        "Check `write_state` in the `vk.reply.diagnostic` on standard error before any retry or fallback",
        "`posted`: a comment exists. Do not post again",
        "`unknown`: inspect the discussion first",
        "use the helper and also report the broken configuration",
        "do not try the helper or another account",
        "Where `write_state` is not `not_posted`, read the thread back before anything is retried",
    ],
)
def test_reply_section_states_the_contract(clause: str) -> None:
    """Body form, retry safety and fallback limits stay in the reply section."""
    assert clause in normalize(raw_section(COMMENTS.read_text(), HEADING))


def test_exit_code_table_lists_every_vk_reply_status() -> None:
    """The table carries each status vk assigns, once."""
    section = raw_section(COMMENTS.read_text(), HEADING)
    codes = [int(code) for code in re.findall(r"^\| (\d+) +\|", section, re.M)]
    assert codes == [0, 1, 2, 3, 4, 5, 6, 7, 8, 130]


def test_helper_fallback_table_allows_only_hosts_without_vk_reply() -> None:
    """Only a missing command or missing configuration reaches the helper."""
    section = raw_section(COMMENTS.read_text(), HEADING)
    table = section[section.index("### When to use the helper instead"):]
    rows = [
        tuple(cell.strip() for cell in line.strip("|").split("|"))
        for line in table.splitlines()
        if line.startswith("|")
    ][2:]
    assert rows == [
        ("`vk reply --help` fails: no such command", "Post through the helper"),
        ("Exit 2, `invalid_configuration`, and", "Post through the helper"),
        ("`write_state` `not_posted`", ""),
        ("Exit 3: authentication or permission", "Stop and report; do not post"),
        ("Exit 6: rate limit", "Stop and report; do not post"),
        ("Any other failure", "Stop and report; do not post"),
    ]


def test_skill_routes_replies_to_vk_and_new_comments_to_the_helper() -> None:
    """The entrypoint names both routes, the body forms and the retry check."""
    skill = normalize(SKILL.read_text())
    for clause in (
        "[`vk reply`](references/comments.md#replies-with-vk-reply)",
        "Do not start a conversation reply with `@coderabbitai`",
        "do start an inline thread reply with it",
        "Check `write_state` before any retry",
        "Post new top-level comments with the shipped helper",
        "the host has no reply configuration (exit 2, `invalid_configuration`, nothing posted)",
        "Every other failure, including exit 3 and exit 6, stops",
    ):
        assert clause in skill, f"missing reply routing contract: {clause}"
