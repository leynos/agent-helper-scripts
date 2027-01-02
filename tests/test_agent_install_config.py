"""Unit tests for how the installer edits Codex's ``config.toml``.

The file belongs to the user, so these guard their settings and comments while
the managed ``[agents.<slug>]`` tables and missing defaults are applied. They
exercise ``scripts/agent_install/codex_config.py``, the header matching in
``toml_headers.py``, and the locked read, edit and write in ``install.py``. The
block earlier releases appended is in ``fixtures/legacy_codex_block.toml``.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import fcntl
from pathlib import Path
import tomllib

import pytest

from test_agent_install import agent, run

from agent_install import codex_config, install, manifest, toml_headers

WYVERN_SCRIBE = {
    name: {"description": "d", "config_file": f"agents/{name}.toml"}
    for name in ("wyvern", "scribe")
}
#: The block earlier releases appended, without any sentinel, byte for byte.
LEGACY = (Path(__file__).parent / "fixtures/legacy_codex_block.toml").read_text()
USERS_FEATURES = "[features]\nuser_feature = true\n\n"


@pytest.mark.parametrize(
    ("line", "after"),
    [
        ("user_feature = true", "multi_agent = true"),
        ("user_limit = 3", "max_depth = 1"),
    ],
    ids=["in-features", "in-agents"],
)
def test_lines_added_inside_a_complete_old_block_are_kept(
    line: str, after: str
) -> None:
    """A valid file is edited in place, so nothing in it is dropped."""
    text = LEGACY.replace(after, f"{after}\n{line}")

    updated = codex_config.updated_config(text, WYVERN_SCRIBE)

    assert line in updated.splitlines()


@pytest.mark.parametrize(
    "block",
    [
        LEGACY.replace("multi_agent = true", "multi_agent = true\nextra = true"),
        LEGACY.replace("max_depth = 1", "max_depth = 1\nextra = true"),
        LEGACY.replace("memories = true", "memories = false"),
        f"{LEGACY}extra = true\n",
    ],
    ids=["extra-feature", "extra-limit", "edited-value", "extra-after-block"],
)
def test_an_edited_old_block_that_breaks_the_file_is_not_removed(block: str) -> None:
    """Removing it would lose the user's lines, so the file is refused."""
    with pytest.raises(codex_config.CodexConfigError, match="not valid TOML"):
        codex_config.updated_config(USERS_FEATURES + block, {})


@pytest.mark.parametrize(
    ("written", "edited"),
    [
        ('description = "Fast', 'description = "My fast'),
        ('  "Cyvern",\n', '  "Cyvern",\n  "Mine",\n'),
        ('  "Adso",\n', ""),
        ("max_depth = 1", "max_depth = 1  # my reason"),
        ('  "Cyvern",', '  "Cyvern",  # my favourite'),
        ("memories = true", "memories = 1"),
        ("max_threads = 6", "max_threads = 6.0"),
    ],
    ids=[
        "description",
        "added-nickname",
        "removed-nickname",
        "comment",
        "in-list",
        "boolean-to-integer",
        "integer-to-float",
    ],
)
def test_an_old_block_holding_the_users_text_is_not_removed(
    written: str, edited: str
) -> None:
    """Any edit or inline comment is theirs, so the file is left to them."""
    assert written in LEGACY, "the case must change the block"
    text = USERS_FEATURES + LEGACY.replace(written, edited, 1)

    with pytest.raises(codex_config.CodexConfigError, match="by hand"):
        codex_config.updated_config(text, {})


def test_an_old_block_that_breaks_the_file_is_removed_but_not_its_comments() -> None:
    """The untouched block goes; comments and later tables stay."""
    block = LEGACY.replace("[agents]\n", "# my note\n[agents]\n")
    text = f"{USERS_FEATURES}{block}\n# about profiles\n[profiles.p]\nx = 1\n"

    updated = codex_config.updated_config(text, {})

    config = tomllib.loads(updated)
    assert config["features"]["user_feature"] is True
    assert config["profiles"]["p"] == {"x": 1}
    assert "wyvern" not in config["agents"]
    assert "# my note" in updated
    assert "# about profiles" in updated


def test_the_old_managed_block_is_replaced_by_valid_toml() -> None:
    """A block that repeated a user's table is removed, then merged in."""
    text = (
        "[features]\nmine = true\n"
        "### BEGIN agent-helper-scripts sub-agent config\n"
        "[features]\nsqlite = true\n"
        "### END agent-helper-scripts sub-agent config\n"
    )

    updated = codex_config.updated_config(text, {})

    assert tomllib.loads(updated)["features"]["mine"] is True
    assert "### BEGIN" not in updated
    assert codex_config.updated_config(updated, {}) == updated


def test_a_fresh_config_is_stable_once_entries_are_registered() -> None:
    """The legacy-block cleanup must not mistake our own output for the block."""
    entries = {
        name: {"description": "d", "config_file": f"agents/{name}.toml"}
        for name in ("wyvern", "scribe")
    }
    once = codex_config.updated_config("", entries)

    assert codex_config.updated_config(once, entries) == once


@pytest.mark.parametrize(
    "text",
    [
        "[features]\na = true\n[features]\nb = true\n",
        "### BEGIN agent-helper-scripts sub-agent config\n",
    ],
)
def test_an_unusable_config_is_refused(text: str) -> None:
    """Invalid TOML and damaged sentinels are reported, not rewritten."""
    with pytest.raises(codex_config.CodexConfigError):
        codex_config.updated_config(text, {})


@pytest.mark.parametrize(
    "text",
    [
        "suppress_unstable_features_warning = false\n[features]\nmemories = false\n"
        "[agents]\nmax_threads = 12\n",
        "suppress_unstable_features_warning = false\nfeatures.memories = false\n"
        "agents = {max_threads = 12}\n",
    ],
    ids=["tables", "dotted-and-inline"],
)
def test_the_users_own_settings_win(text: str) -> None:
    """Values the user chose survive two runs and the missing keys are added."""
    once = codex_config.updated_config(text, {})

    config = tomllib.loads(once)
    assert config["suppress_unstable_features_warning"] is False
    assert config["features"] == {
        "child_agents_md": True,
        "sqlite": True,
        "memories": False,
        "js_repl": True,
        "multi_agent": True,
    }
    assert config["agents"] == {"max_threads": 12, "max_depth": 1}
    assert codex_config.updated_config(once, {}) == once


@pytest.mark.parametrize(
    "text",
    [
        "suppressXunstable_features_warning = false\n",
        "[features]\nsuppress_unstable_features_warning = false\n\n"
        '[profiles.default]\nmodel = "x"\n',
    ],
    ids=["look-alike-key", "key-inside-a-table"],
)
def test_only_the_exact_top_level_key_counts_as_set(text: str) -> None:
    """A similar name, or the same name in a table, leaves the setting missing."""
    before = tomllib.loads(text)

    config = tomllib.loads(codex_config.updated_config(text, {}))

    assert config["suppress_unstable_features_warning"] is True
    if "features" in before:
        assert config["features"]["suppress_unstable_features_warning"] is False
    else:
        assert config["suppressXunstable_features_warning"] is False


def test_concurrent_installs_leave_one_valid_config(tmp_path: Path) -> None:
    """Parallel runs neither fail nor repeat a key."""
    document = {"agent_tools_subagents": [agent()]}

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(lambda _: run(document, tmp_path), range(8)))

    text = (tmp_path / ".codex/config.toml").read_text()
    assert text.count("suppress_unstable_features_warning") == 1
    assert tomllib.loads(text)["agents"]["helper"]


def test_a_write_waits_for_the_config_lock_and_keeps_the_other_change(
    tmp_path: Path,
) -> None:
    """The file is re-read under the lock the playbook's writers also take."""
    config = tmp_path / ".codex/config.toml"
    config.parent.mkdir()
    config.write_text('model = "old"\n')
    plan = install.plan_installation(
        manifest.parse_manifest({"agent_tools_subagents": [agent()]}),
        tmp_path / "no-scripts",
        tmp_path,
    )

    with ThreadPoolExecutor(max_workers=1) as executor:
        with config.with_name("config.toml.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            pending = executor.submit(install.apply_plan, plan)
            with pytest.raises(TimeoutError):
                pending.result(timeout=0.5)
            config.write_text('model = "new"\n')
        pending.result(timeout=30)

    assert tomllib.loads(config.read_text())["model"] == "new"


@pytest.mark.parametrize(
    "entry",
    [{"description": "new", "config_file": "agents/helper.toml"}, None],
    ids=["rewritten", "removed"],
)
@pytest.mark.parametrize(
    "header", ["[features]", "[[rows]]", "[profiles.p]  # mine", None]
)
def test_a_comment_after_a_managed_table_is_kept(
    entry: dict[str, object] | None, header: str | None
) -> None:
    """To tomlkit the comment above the next table belongs to the managed one."""
    following = f"{header}\nx = 1\n" if header else ""
    text = f'[agents.helper]\ndescription = "old"\n\n# about the next\n{following}'

    updated = codex_config.updated_config(text, {"helper": entry})

    assert updated.count("# about the next\n") == 1
    if header:
        assert f"# about the next\n{header}\n" in updated
    assert codex_config.updated_config(updated, {"helper": entry}) == updated


@pytest.mark.parametrize(
    "header",
    [
        '[agents."helper"]',
        "[agents . helper]",
        "[ agents.'helper' ]",
        '["agents"."help\\u0065r"]',
    ],
    ids=["quoted", "spaced", "literal", "escaped"],
)
@pytest.mark.parametrize("entry", [None, {"description": "new"}], ids=["drop", "set"])
def test_comments_survive_however_a_managed_header_is_spelled(
    header: str, entry: dict[str, object] | None
) -> None:
    """Headers are compared by the table they name, not by their text."""
    text = (
        f'{header}  # on the header\ndescription = "old"\n\n'
        "# about the next\n[profiles . 'p']  # its own\nx = 1\n"
    )

    updated = codex_config.updated_config(text, {"helper": entry})

    for comment in ("# on the header", "# about the next", "# its own"):
        assert updated.count(comment) == 1, f"{comment}: {updated}"
    assert "# about the next\n[profiles . 'p']  # its own\n" in updated, updated
    assert codex_config.updated_config(updated, {"helper": entry}) == updated, updated


@pytest.mark.parametrize("header", ["[agents.helper.sub]", "[[agents.helper.sub]]"])
@pytest.mark.parametrize("entry", [None, {"description": "new"}], ids=["drop", "set"])
def test_comments_in_tables_under_a_managed_one_are_kept(
    header: str, entry: dict[str, object] | None
) -> None:
    """A subtable goes with its parent, so what follows it must be rescued."""
    text = (
        '[agents.helper]\ndescription = "old"\n'
        f"{header} # on the sub\nx = 1\n\n# about the next\n[[list]]\ny = 1\n"
    )

    updated = codex_config.updated_config(text, {"helper": entry})

    for comment in ("# on the sub", "# about the next"):
        assert updated.count(comment) == 1, f"{comment}: {updated}"
    assert "# about the next\n[[list]]\n" in updated, updated


def test_text_inside_a_multi_line_string_is_not_a_header_or_sentinel() -> None:
    """Lines of a string belong to the string, whatever they look like."""
    quoted = (
        "[agents.helper]\n# not a comment\n"
        "### BEGIN agent-helper-scripts sub-agent config\nmine = 1\n"
        "### END agent-helper-scripts sub-agent config\n"
    )
    text = f"note = \"\"\"\n{quoted}\"\"\"\nother = '''\n{quoted}'''\n"

    updated = codex_config.updated_config(text, {"helper": None})

    config = tomllib.loads(updated)
    assert config["note"] == config["other"] == quoted, updated
    assert updated.count("# not a comment") == 2, updated


@pytest.mark.parametrize(
    "header", ["[profiles . p]", "[profiles.p] # mine", "  [[profiles]]"]
)
def test_an_old_block_ends_at_any_spelling_of_the_next_header(header: str) -> None:
    """The user's table after the block is not part of it."""
    text = f"{USERS_FEATURES}{LEGACY}{header}\nx = 1\n"

    updated = codex_config.updated_config(text, {})

    assert "wyvern" not in updated, updated
    assert f"{header}\nx = 1\n" in updated, updated


@pytest.mark.parametrize(
    "content", [b"[a]\n[a]\n", b"\xff"], ids=["invalid-toml", "not-utf-8"]
)
def test_a_config_failure_has_its_own_error(tmp_path: Path, content: bytes) -> None:
    """It names the file, and is not reported as a manifest failure."""
    path = tmp_path / ".codex/config.toml"
    path.parent.mkdir()
    path.write_bytes(content)

    with pytest.raises(codex_config.CodexConfigError, match="cannot update"):
        run({"agent_tools_subagents": [agent()]}, tmp_path)

    assert not (tmp_path / ".claude").exists(), "nothing may be installed"


@pytest.mark.parametrize(
    ("document", "comment"),
    (
        ('a = """x \\\\" y""" # after', "# after"),
        ('a = """x \\\\\\\\""" # after', "# after"),
        ('a = """# no \\t # no""" # after', "# after"),
        ('a = """x \\\n  # no\n""""" # after', "# after"),
        ('a = """x""" # after', "# after"),
    ),
)
def test_comments_are_found_after_a_multi_line_string(
    document: str, comment: str
) -> None:
    """Escapes inside a multi-line basic string do not move its end."""
    tomllib.loads(document)
    assert list(toml_headers.comments(document)) == [comment]
