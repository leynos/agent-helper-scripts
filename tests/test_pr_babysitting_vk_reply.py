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
import tempfile

from hypothesis import given, settings, strategies as st
import pytest

from skill_contract_support import normalize, raw_section


ROOT = Path(__file__).resolve().parents[1]
COMMENTS = ROOT / "skills/pr-babysitting/references/comments.md"
SKILL = ROOT / "skills/pr-babysitting/SKILL.md"
HEADING = "Replies with `vk reply`"
TARGET = "7#issuecomment-456"

# With `VK_DIAGNOSTIC` set, refuse as `vk reply` does: one line on standard
# error and exit status 2.
VK_DOUBLE = """import json, os, sys
with open(os.environ["CALLS"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if os.environ.get("VK_DIAGNOSTIC"):
    print(os.environ["VK_DIAGNOSTIC"], file=sys.stderr)
    raise SystemExit(2)
"""
# Take the record named by `PICK`, so the test controls what `shuf` chose. Like
# `shuf`, split records on newlines only and print nothing when there are none.
SHUF_DOUBLE = """import os, sys
assert sys.argv[1:] == ["-n", "1"], "select exactly one credential name"
records = sys.stdin.buffer.read().split(b"\\n")[:-1]
if records:
    sys.stdout.buffer.write(records[int(os.environ["PICK"]) % len(records)] + b"\\n")
"""


def reply_fence() -> str:
    """Return the only shell fence in the reply section.

    Returns
    -------
    str
        Body of the fenced `bash` block, without the fence lines.

    Raises
    ------
    AssertionError
        Raised when the section ships no fence, or more than one.
    """
    fences = re.findall(
        r"^```bash\n(.*?)^```$", raw_section(COMMENTS.read_text(), HEADING), re.M | re.S
    )
    assert len(fences) == 1, "the reply section must ship one runnable command"
    return fences[0]


def run_fence(
    root: Path, config: str | None, *, pick: int = 0, diagnostic: str = "",
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """Run the documented command under `-euo pipefail` with offline doubles.

    Parameters
    ----------
    root : Path
        Empty directory used as the private home and working directory.
    config : str or None
        Text of the vk configuration file, or None to leave it absent.
    pick : int, optional
        Index of the record that the `shuf` double chooses.
    diagnostic : str, optional
        When set, the `vk` double writes this line to standard error and exits
        with status 2.

    Returns
    -------
    tuple[subprocess.CompletedProcess[str], list[list[str]]]
        The finished shell, and the arguments of each `vk` call.
    """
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
        "PICK": str(pick), "VK_DIAGNOSTIC": diagnostic,
    }
    result = subprocess.run(
        ["/bin/bash", "-euo", "pipefail", "-c", reply_fence()],
        env=env, cwd=root, text=True, capture_output=True, check=False, timeout=30,
    )
    recorded = calls.read_text().splitlines() if calls.exists() else []
    return result, [json.loads(line) for line in recorded]


BASE_ARGS = ["reply", TARGET, "--repo", "example-owner/example",
             "--body-file", "body.md", "--json"]


POOL = '[reply]\ngithub_token_files = ["~/a/first", "~/b/second", "~/c/third"]\n'


@pytest.mark.parametrize(("pick", "name"), list(enumerate(["first", "second", "third"])))
def test_documented_command_passes_the_name_shuf_chose(
    tmp_path: Path, pick: int, name: str,
) -> None:
    """Whichever file name `shuf` returns is the one vk receives."""
    result, calls = run_fence(tmp_path, POOL, pick=pick)
    assert result.returncode == 0, result.stderr
    assert calls == [BASE_ARGS + [f"--posting-credential={name}"]], "pass the chosen name, once"


@pytest.mark.parametrize(
    ("files", "selector"),
    [
        ('["~/a/-x"]', ["--posting-credential=-x"]),
        ('["~/a/two\\nlines"]', []),
        ('["~/a/nul\\u0000byte"]', []),
    ],
    ids=["leading-dash", "newline-in-name", "nul-in-name"],
)
def test_awkward_credential_names_cannot_become_another_argument(
    tmp_path: Path, files: str, selector: list[str],
) -> None:
    """A dash stays a value, and a name the shell would alter is never offered."""
    result, calls = run_fence(tmp_path, f"[reply]\ngithub_token_files = {files}\n")
    assert result.returncode == 0, result.stderr
    assert result.stderr == "", "the lookup adds nothing to standard error"
    assert calls == [BASE_ARGS + selector], "pass a whole configured name or none"


@pytest.mark.parametrize(
    "config",
    [
        '[reply]\ngithub_token_file = "~/a/only"\n',
        "[other]\nvalue = 1\n",
        None,
        "[reply]\ngithub_token_files = []\n",
        '[reply]\ngithub_token_files = ["~/a/first",\n',
        "reply = 5\n",
        "[reply]\ngithub_token_files = 7\n",
        '[reply]\ngithub_token_files = "~/a/only"\n',
        '[reply]\ngithub_token_files = ["~/a/first", 7]\n',
    ],
    ids=[
        "single-file", "no-reply-table", "no-config", "empty-list",
        "unterminated-array", "reply-not-a-table", "files-a-number",
        "files-a-string", "files-mixed-types",
    ],
)
def test_documented_command_reaches_vk_without_a_selector(
    tmp_path: Path, config: str | None,
) -> None:
    """With no usable pool, vk still runs, and gets no selector, not an empty one."""
    result, calls = run_fence(tmp_path, config)
    assert result.returncode == 0, result.stderr
    assert calls == [BASE_ARGS], "call vk once, without --posting-credential"


@pytest.mark.parametrize(
    "config",
    ['[reply]\ngithub_token_files = ["~/a/first",\n', "reply = 5\n"],
    ids=["unterminated-array", "reply-not-a-table"],
)
def test_malformed_configuration_is_reported_by_vk_alone(
    tmp_path: Path, config: str,
) -> None:
    """vk's diagnostic and status reach the caller with nothing mixed in."""
    diagnostic = '{"code": "invalid_configuration", "write_state": "not_posted"}'
    result, calls = run_fence(tmp_path, config, diagnostic=diagnostic)
    assert calls == [BASE_ARGS], "vk must run so that it can report the fault"
    assert result.returncode == 2, "vk's exit status reaches the caller"
    assert result.stderr == diagnostic + "\n", "standard error holds vk's diagnostic only"


def toml_string(value: str) -> str:
    """Write a TOML basic string.

    Parameters
    ----------
    value : str
        Text without surrogate code points.

    Returns
    -------
    str
        The quoted and escaped TOML form of the text.
    """
    # JSON's escapes are TOML's too, except that JSON leaves DEL bare.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


BASENAMES = st.one_of(
    st.sampled_from(["plain", "with space", "-x", "--json", 'q"uote', "it's", "naïve", "$(x)", "*"]),
    st.text(
        st.characters(exclude_categories=["Cs"], exclude_characters="/"),
        min_size=1, max_size=12,
    ).filter(lambda name: name not in {".", ".."}),
)
# Each entry is (TOML text, basename), with None for a value that is no string.
PATH_ENTRIES = BASENAMES.map(lambda name: (toml_string(f"~/tokens/{name}"), name))
OTHER_ENTRIES = st.sampled_from(["7", "true", "[]", "{}"]).map(lambda text: (text, None))


def pool_config(entries: list[tuple[str, str | None]]) -> tuple[str, frozenset[str]]:
    """Build a `github_token_files` array and the names that may be selected.

    Parameters
    ----------
    entries : list[tuple[str, str or None]]
        TOML text of each array member, with its basename when it is a string.

    Returns
    -------
    tuple[str, frozenset[str]]
        The configuration text, and the basenames vk could be given. The set is
        empty when any member is not a string. A name holding a newline or NUL
        cannot pass through the shell whole, so it is never selectable.
    """
    text = f"[reply]\ngithub_token_files = [{', '.join(text for text, _ in entries)}]\n"
    names = [name for _, name in entries]
    if None in names:
        return text, frozenset()
    return text, frozenset(n for n in names if n and "\n" not in n and "\0" not in n)


CONFIGS = st.one_of(
    st.lists(PATH_ENTRIES, max_size=4).map(pool_config),
    st.lists(st.one_of(PATH_ENTRIES, OTHER_ENTRIES), min_size=1, max_size=4).map(pool_config),
    st.one_of(st.integers().map(str), BASENAMES.map(toml_string)).flatmap(
        lambda value: st.sampled_from([
            (f"reply = {value}\n", frozenset()),
            (f"[reply]\ngithub_token_files = {value}\n", frozenset()),
        ])
    ),
    st.lists(PATH_ENTRIES, max_size=3).map(
        lambda entries: (pool_config(entries)[0].removesuffix("]\n") + ",\n", frozenset())
    ),
    st.text(st.characters(exclude_categories=["Cs"]), max_size=60)
    .filter(lambda text: "github_token_files" not in text)
    .map(lambda text: (text, frozenset())),
)


# Each example starts a shell and three Python doubles; 60 take about 4 s, so the
# count is bounded and Hypothesis's per-example deadline is off.
@settings(max_examples=60, deadline=None)
@given(config=CONFIGS, pick=st.integers(min_value=0, max_value=3), refuses=st.booleans())
def test_any_configuration_reaches_vk_once_with_a_configured_name_or_none(
    config: tuple[str, frozenset[str]], pick: int, refuses: bool,
) -> None:
    """Whatever the file holds, vk runs once and alone answers the caller."""
    text, names = config
    diagnostic = '{"code": "fixture"}' if refuses else ""
    with tempfile.TemporaryDirectory() as root:
        result, calls = run_fence(Path(root), text, pick=pick, diagnostic=diagnostic)
    assert len(calls) == 1, f"vk must run exactly once: {result.stderr}"
    assert result.returncode == (2 if refuses else 0), "vk's exit status reaches the caller"
    assert result.stderr == (f"{diagnostic}\n" if refuses else ""), (
        "only vk writes to standard error"
    )
    assert calls[0][: len(BASE_ARGS)] == BASE_ARGS, "the reply arguments never change"
    selector = calls[0][len(BASE_ARGS):]
    allowed = [[f"--posting-credential={name}"] for name in sorted(names)] or [[]]
    assert selector in allowed, "the selector is a configured basename, or absent"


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
    section = normalize(raw_section(COMMENTS.read_text(), HEADING))
    assert clause in section, f"reply section is missing the clause: {clause}"


def test_exit_code_table_lists_every_vk_reply_status() -> None:
    """The table carries each status vk assigns, once."""
    section = raw_section(COMMENTS.read_text(), HEADING)
    codes = [int(code) for code in re.findall(r"^\| (\d+) +\|", section, re.M)]
    assert codes == [0, 1, 2, 3, 4, 5, 6, 7, 8, 130], "list each vk status once, in order"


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
        ("Exit 2, `invalid_configuration`, `write_state` `not_posted`", "Post through the helper"),
        ("Exit 3: authentication or permission", "Stop and report; do not post"),
        ("Exit 6: rate limit", "Stop and report; do not post"),
        ("Any other failure", "Stop and report; do not post"),
    ], "only the first two outcomes may reach the helper"


def test_route_table_rows_are_complete() -> None:
    """GitHub renders each line as a row, so no row may continue another."""
    text = COMMENTS.read_text()
    table = text[text.index("| What is being posted"):text.index("`vk reply` answers a comment")]
    rows = [line for line in table.splitlines() if line.startswith("|")][2:]
    assert len(rows) == 3, "one row for each kind of post"
    assert all(cell.strip() for row in rows for cell in row.strip("|").split("|")), (
        "every route row needs both cells on its own line"
    )


def test_skill_routes_replies_to_vk_and_new_comments_to_the_helper() -> None:
    """The entrypoint names both routes, the body forms and the retry check."""
    skill = normalize(SKILL.read_text())
    for clause in (
        "[`vk reply`](references/comments.md#replies-with-vk-reply)",
        "Do not start a conversation reply with `@coderabbitai`",
        "do start an inline thread reply with it",
        "Check `write_state` before any retry",
        "Post new top-level comments with the shipped helper",
        "the host has no usable reply configuration (exit 2, `invalid_configuration`, nothing posted)",
        "also report a configuration that is malformed",
        "Every other failure, including exit 3 and exit 6, stops",
    ):
        assert clause in skill, f"missing reply routing contract: {clause}"
