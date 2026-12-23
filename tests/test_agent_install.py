"""Unit tests for the Ansible-free subagent installer."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import fcntl
from pathlib import Path
import re
import stat
import sys
import tomllib

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from agent_install import codex_config, install, manifest  # noqa: E402


def agent(name: str = "helper", **fields: object) -> dict[str, object]:
    """Return a manifest entry with every provider enabled."""
    return {
        "name": name,
        "description": "Help.",
        "instructions": "Do the work.\n",
        "providers": {"claude": {"enabled": True}, "codex": {"enabled": True}},
        **fields,
    }


def run(document: dict[str, object], home: Path, source: Path | None = None) -> list[Path]:
    """Install a manifest document under ``home``."""
    plan = install.plan_installation(
        manifest.parse_manifest(document), source or home / "no-scripts", home
    )
    return install.apply_plan(plan)


def snapshot(root: Path) -> dict[str, tuple[bytes, int, int]]:
    """Record each file's content, mode and modification time."""
    return {
        str(path.relative_to(root)): (
            path.read_bytes(),
            stat.S_IMODE(path.stat().st_mode),
            path.stat().st_mtime_ns,
        )
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def front_matter(path: Path) -> dict[str, object]:
    """Parse the YAML front matter of a rendered Markdown file."""
    return yaml.safe_load(path.read_text().split("---\n")[1])


def test_every_cli_receives_each_entry(tmp_path: Path) -> None:
    """One entry is written to all four CLIs' directories."""
    run({"agent_tools_subagents": [agent()]}, tmp_path)

    for relative in (
        ".claude/agents/helper.md",
        ".codex/agents/helper.toml",
        ".factory/droids/helper.md",
        ".gemini/config/agents/helper.md",
    ):
        assert (tmp_path / relative).is_file(), relative
    config = tomllib.loads((tmp_path / ".codex/config.toml").read_text())
    assert config["agents"]["helper"]["config_file"] == "agents/helper.toml"


def test_a_second_run_changes_nothing(tmp_path: Path) -> None:
    """Neither contents, modes nor modification times move on a repeat."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "tool").write_text("#!/bin/sh\n")
    document = {
        "agent_tools_subagents": [agent(), agent("gone", state="absent")],
        "agent_tools_subagent_scripts": [{"name": "tool"}],
    }
    home = tmp_path / "home"
    run(document, home, source)
    before = snapshot(home)

    assert run(document, home, source) == []
    assert snapshot(home) == before


def test_unmanaged_files_are_left_alone(tmp_path: Path) -> None:
    """Files and settings the manifest does not name survive."""
    mine = tmp_path / ".claude/agents/mine.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine\n")
    config = tmp_path / ".codex/config.toml"
    config.parent.mkdir()
    config.write_text('# keep me\nmodel = "x"\n\n[agents.mine]\nconfig_file = "m"\n')

    run({"agent_tools_subagents": [agent()]}, tmp_path)

    assert mine.read_text() == "mine\n"
    assert "# keep me" in config.read_text()
    assert tomllib.loads(config.read_text())["agents"]["mine"] == {"config_file": "m"}


def test_disabled_providers_are_skipped_but_droid_is_not(tmp_path: Path) -> None:
    """claude and codex default to off, agy to on, and droid has no switch."""
    entry = agent(providers={"agy": {"enabled": False}})

    run({"agent_tools_subagents": [entry]}, tmp_path)

    assert (tmp_path / ".factory/droids/helper.md").is_file()
    for directory in (".claude", ".gemini", ".codex/agents"):
        assert not (tmp_path / directory).exists(), directory


def test_absent_entry_removes_its_files_and_registration(tmp_path: Path) -> None:
    """Retiring an entry removes what an earlier run installed."""
    run({"agent_tools_subagents": [agent()]}, tmp_path)

    run({"agent_tools_subagents": [agent(state="absent")]}, tmp_path)

    assert not [p for p in tmp_path.rglob("helper.*")]
    config = tomllib.loads((tmp_path / ".codex/config.toml").read_text())
    assert "helper" not in config["agents"]


@pytest.mark.parametrize("model", [None, "flash"])
def test_agy_definition_names_no_tools(tmp_path: Path, model: str | None) -> None:
    """agy gets its documented fields and never another CLI's tool names."""
    agy = {} if model is None else {"model": model}
    entry = agent(
        providers={"claude": {"enabled": True, "tools": ["Read"]}, "agy": agy}
    )

    run({"agent_tools_subagents": [entry]}, tmp_path)

    fields = front_matter(tmp_path / ".gemini/config/agents/helper.md")
    assert fields == {
        "name": "helper",
        "description": "Help.",
        "mainAgent": False,
        "subagent": True,
        **agy,
    }


def test_scripts_are_installed_with_their_modes_and_retired(tmp_path: Path) -> None:
    """Executables and libraries get their modes; absent scripts are removed."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "run-me").write_text("run\n")
    (source / "lib").write_text("lib\n")
    home = tmp_path / "home"
    old = home / ".local/bin/old"
    old.parent.mkdir(parents=True)
    old.write_text("old\n")

    run(
        {
            "agent_tools_subagents": [],
            "agent_tools_subagent_scripts": [
                {"name": "run-me"},
                {"name": "lib", "kind": "library"},
                {"name": "old", "state": "absent"},
            ],
        },
        home,
        source,
    )

    assert stat.S_IMODE((home / ".local/bin/run-me").stat().st_mode) == 0o755
    assert stat.S_IMODE((home / ".local/bin/lib").stat().st_mode) == 0o644
    assert not old.exists()


def test_a_missing_script_source_stops_before_any_write(tmp_path: Path) -> None:
    """The error names the script and the checkout, and nothing is written."""
    home = tmp_path / "home"
    document = {
        "agent_tools_subagents": [agent()],
        "agent_tools_subagent_scripts": [{"name": "ghost"}],
    }

    with pytest.raises(manifest.ManifestError, match=r"ghost.*checkout"):
        run(document, home, tmp_path / "checkout")

    assert not home.exists()


@pytest.mark.parametrize("scripts", [None, []])
def test_a_manifest_need_not_declare_scripts(scripts: list[object] | None) -> None:
    """A missing or empty list means there is nothing to install."""
    document: dict[str, object] = {"agent_tools_subagents": []}
    if scripts is not None:
        document["agent_tools_subagent_scripts"] = scripts

    assert manifest.parse_manifest(document).scripts == ()


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ({}, "name"),
        ({"name": "Bad_Name"}, "must match"),
        ({"name": "../x"}, "must match"),
        ({"name": "a", "kind": "binary"}, "kind"),
        ({"name": "a", "state": "gone"}, "state"),
        ({"name": "a", "mode": "0755"}, "unknown fields: mode"),
    ],
)
def test_invalid_script_entries_are_refused(
    script: dict[str, object], message: str
) -> None:
    """Every departure from the script schema is an error."""
    document = {"agent_tools_subagents": [], "agent_tools_subagent_scripts": [script]}

    with pytest.raises(manifest.ManifestError, match=message):
        manifest.parse_manifest(document)


def test_duplicate_script_names_are_refused() -> None:
    """A script may be declared once."""
    document = {
        "agent_tools_subagents": [],
        "agent_tools_subagent_scripts": [{"name": "a"}, {"name": "a"}],
    }

    with pytest.raises(manifest.ManifestError, match="duplicate script name: a"):
        manifest.parse_manifest(document)


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (agent("Bad Name"), "lowercase letters and hyphens"),
        (agent(state="gone"), "state"),
        (agent(description=" "), "description is required"),
        (agent(instructions=""), "instructions are required"),
        (agent(providers={"agy": {"model": "opus"}}), "model must be one of"),
        (agent(providers={"agy": {"tools": []}}), "unknown fields: tools"),
        (
            agent(providers={"codex": {"enabled": True, "mcp_servers": ["x"]}}),
            "unsupported Codex subagent MCP server",
        ),
        (
            agent(providers={"codex": {"enabled": True, "model": " "}}),
            "model must not be empty",
        ),
        (
            agent(providers={"claude": {"enabled": True, "scope": "project"}}),
            "scope must be 'user'",
        ),
        (
            agent(
                providers={
                    "claude": {"enabled": True, "extra_frontmatter": {"model": "a"}}
                }
            ),
            "must not override managed keys: model",
        ),
    ],
)
def test_invalid_entries_are_refused(entry: dict[str, object], message: str) -> None:
    """The installer refuses what the playbook's modules would refuse."""
    with pytest.raises(manifest.ManifestError, match=message):
        manifest.parse_manifest({"agent_tools_subagents": [entry]})


def test_the_repository_manifest_is_accepted() -> None:
    """The published manifest passes validation, with flash for haiku agents."""
    loaded = manifest.load_manifest(REPO_ROOT / "agents/subagents.yml")

    for entry in loaded.agents:
        claude_model = entry.providers.get("claude", {}).get("model")
        agy_model = entry.providers["agy"].get("model")
        assert agy_model == ("flash" if claude_model == "haiku" else None), entry.name


def test_the_repository_manifest_installs_on_a_clean_host(tmp_path: Path) -> None:
    """Every published entry reaches all four CLIs, and a repeat is a no-op."""
    path = REPO_ROOT / "agents/subagents.yml"
    loaded = manifest.load_manifest(path)

    plan = install.plan_installation(loaded, path.parent / "scripts", tmp_path)
    install.apply_plan(plan)

    for entry in loaded.agents:
        for relative in (".claude/agents", ".codex/agents", ".factory/droids"):
            assert list((tmp_path / relative).glob(f"{entry.name}.*")), entry.name
        assert (tmp_path / f".gemini/config/agents/{entry.name}.md").is_file()
    again = install.plan_installation(loaded, path.parent / "scripts", tmp_path)
    assert install.apply_plan(again) == []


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


def test_the_sparse_checkout_includes_every_installer_module() -> None:
    """A bootstrapped checkout must hold the whole installer."""
    listed = set(re.findall(r"^  (scripts/\S+)$", (REPO_ROOT / "bootstrap-common").read_text(), re.M))
    modules = [
        *(REPO_ROOT / "scripts/agent_install").glob("*.py"),
        REPO_ROOT / "scripts/install_sub_agents_cli.py",
    ]

    assert {str(path.relative_to(REPO_ROOT)) for path in modules} <= listed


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
