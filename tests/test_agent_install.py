"""Unit tests for the Ansible-free subagent installer."""

from __future__ import annotations

from pathlib import Path
import re
import stat
import sys
import tomllib

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from agent_install import install, manifest  # noqa: E402


def agent(name: str = "helper", **fields: object) -> dict[str, object]:
    """Return a manifest entry with every provider enabled."""
    return {
        "name": name,
        "description": "Help.",
        "instructions": "Do the work.\n",
        "providers": {"claude": {"enabled": True}, "codex": {"enabled": True}},
        **fields,
    }


def run(
    document: dict[str, object], home: Path, source: Path | None = None
) -> list[Path]:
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


@pytest.mark.parametrize("declared", [{}, {"agent_tools_subagent_scripts": []}])
def test_a_manifest_need_not_declare_scripts(declared: dict[str, object]) -> None:
    """A missing or empty list means there is nothing to install."""
    document = {"agent_tools_subagents": [], **declared}

    assert manifest.parse_manifest(document).scripts == ()


def test_a_null_scripts_list_is_refused() -> None:
    """A key with no value is a mistake, as it is to the playbook."""
    document = {"agent_tools_subagents": [], "agent_tools_subagent_scripts": None}

    with pytest.raises(manifest.ManifestError, match="must be a list"):
        manifest.parse_manifest(document)


@pytest.mark.parametrize("state", ["present", "absent"])
def test_a_directory_at_a_script_path_stops_before_any_write(
    tmp_path: Path, state: str
) -> None:
    """A directory is neither overwritten nor removed."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "tool").write_text("new\n")
    home = tmp_path / "home"
    directory = home / ".local/bin/tool"
    directory.mkdir(parents=True)
    document = {
        "agent_tools_subagents": [agent()],
        "agent_tools_subagent_scripts": [{"name": "tool", "state": state}],
    }

    with pytest.raises(
        manifest.ManifestError, match=r"\.local/bin/tool is a directory"
    ):
        run(document, home, source)

    assert directory.is_dir()
    assert not (home / ".claude").exists(), "nothing may be written first"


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


def test_the_sparse_checkout_includes_every_installer_module() -> None:
    """A bootstrapped checkout must hold the whole installer."""
    listed = set(
        re.findall(
            r"^  (scripts/\S+)$", (REPO_ROOT / "bootstrap-common").read_text(), re.M
        )
    )
    modules = [
        *(REPO_ROOT / "scripts/agent_install").glob("*.py"),
        REPO_ROOT / "scripts/install_sub_agents_cli.py",
    ]

    assert {str(path.relative_to(REPO_ROOT)) for path in modules} <= listed


@pytest.mark.parametrize("state", ["present", "absent"])
def test_a_droid_file_that_links_to_another_is_refused(
    tmp_path: Path, state: str
) -> None:
    """Writing or removing through the link would harm the user's own file."""
    droids = tmp_path / ".factory/droids"
    droids.mkdir(parents=True)
    (droids / "mine.md").write_text("mine\n")
    (droids / "helper.md").symlink_to("mine.md")

    with pytest.raises(
        manifest.ManifestError, match=r"helper\.md is a symlink to .*mine\.md"
    ):
        run({"agent_tools_subagents": [agent(state=state)]}, tmp_path)

    assert (droids / "mine.md").read_text() == "mine\n"
    assert (droids / "helper.md").is_symlink()
    assert not (tmp_path / ".claude").exists(), "nothing may be written first"


@pytest.mark.parametrize("state", ["present", "absent"])
@pytest.mark.parametrize(
    "relative",
    [
        ".claude/agents/helper.md",
        ".codex/agents/helper.toml",
        ".gemini/config/agents/helper.md",
    ],
)
def test_other_clis_replace_the_link_and_spare_its_target(
    tmp_path: Path, relative: str, state: str
) -> None:
    """For these CLIs the link itself is replaced or removed."""
    link = tmp_path / relative
    link.parent.mkdir(parents=True)
    target = link.with_name("mine")
    target.write_text("mine\n")
    link.symlink_to(target.name)

    run({"agent_tools_subagents": [agent(state=state)]}, tmp_path)

    assert target.read_text() == "mine\n"
    assert not link.is_symlink()
    assert link.exists() is (state == "present")


def test_a_linked_script_is_replaced_without_changing_its_target(
    tmp_path: Path,
) -> None:
    """A mode fix must not reach through a link to someone else's file."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "tool").write_text("same\n")
    home = tmp_path / "home"
    link = home / ".local/bin/tool"
    link.parent.mkdir(parents=True)
    target = tmp_path / "theirs"
    target.write_text("same\n")
    target.chmod(0o600)
    link.symlink_to(target)

    run(
        {
            "agent_tools_subagents": [],
            "agent_tools_subagent_scripts": [{"name": "tool"}],
        },
        home,
        source,
    )

    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert not link.is_symlink()


def test_codex_server_paths_follow_the_target_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``~`` means the home being installed into, not the caller's."""
    monkeypatch.setenv("HOME", str(tmp_path / "callers"))
    home = tmp_path / "target"
    providers = {"codex": {"enabled": True, "mcp_servers": ["context_pack"]}}

    run({"agent_tools_subagents": [agent(providers=providers)]}, home)

    definition = tomllib.loads((home / ".codex/agents/helper.toml").read_text())
    root = definition["mcp_servers"]["context_pack"]["env"]["CONTEXT_PACK_ROOT"]
    assert root == str(home / ".local/state/context-pack")


@pytest.mark.parametrize("state", ["present", "absent"])
def test_a_link_to_a_directory_at_a_script_path(tmp_path: Path, state: str) -> None:
    """A present script is refused there; retirement removes only the link."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "tool").write_text("new\n")
    home = tmp_path / "home"
    target = tmp_path / "theirs"
    target.mkdir()
    link = home / ".local/bin/tool"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    document = {
        "agent_tools_subagents": [agent()],
        "agent_tools_subagent_scripts": [{"name": "tool", "state": state}],
    }

    if state == "present":
        with pytest.raises(manifest.ManifestError, match=r"tool is a directory"):
            run(document, home, source)
        assert not (home / ".claude").exists(), "nothing may be written first"
    else:
        run(document, home, source)

    assert link.is_symlink() is (state == "present")
    assert target.is_dir()


def _checkout(root: Path) -> Path:
    """Stage a checkout with one script and return its scripts directory."""
    source = root / "agents/scripts"
    source.mkdir(parents=True)
    (source / "tool").write_text("new\n")
    return source


_SCRIPT_ONLY = {
    "agent_tools_subagents": [],
    "agent_tools_subagent_scripts": [{"name": "tool"}],
}


@pytest.mark.parametrize("linked", ["agents/scripts/tool", "agents/scripts", "agents"])
def test_a_script_source_outside_the_checkout_is_refused(
    tmp_path: Path, linked: str
) -> None:
    """A link, at any level, may not publish a file from elsewhere."""
    source = _checkout(tmp_path / "checkout")
    outside = _checkout(tmp_path / "outside")
    moved = tmp_path / "checkout" / linked
    moved.rename(tmp_path / "unused")
    moved.symlink_to(outside.parents[1] / linked)
    home = tmp_path / "home"

    with pytest.raises(manifest.ManifestError, match=r"tool.*outside.*checkout"):
        run(_SCRIPT_ONLY, home, source)

    assert not home.exists(), "nothing may be written first"


def test_a_script_source_linked_within_a_linked_checkout_is_installed(
    tmp_path: Path,
) -> None:
    """Links are fine while every one of them stays inside the checkout."""
    source = _checkout(tmp_path / "moved")
    (source / "tool").rename(tmp_path / "moved/real-tool")
    (source / "tool").symlink_to("../../real-tool")
    (tmp_path / "checkout").symlink_to(tmp_path / "moved")

    run(_SCRIPT_ONLY, tmp_path / "home", tmp_path / "checkout/agents/scripts")

    assert (tmp_path / "home/.local/bin/tool").read_text() == "new\n"


def test_a_manifest_outside_agents_confines_scripts_to_its_directory(
    tmp_path: Path,
) -> None:
    """A custom manifest location does not widen what may be read."""
    source = tmp_path / "custom/scripts"
    source.mkdir(parents=True)
    (tmp_path / "secret").write_text("secret\n")
    (source / "tool").symlink_to(tmp_path / "secret")

    with pytest.raises(manifest.ManifestError, match=r"outside"):
        run(_SCRIPT_ONLY, tmp_path / "home", source)


@pytest.mark.parametrize(
    "relative",
    [
        ".claude/agents/helper.md",
        ".codex/agents/helper.toml",
        ".gemini/config/agents/helper.md",
    ],
)
def test_a_linked_agent_file_is_replaced_even_when_it_matches(
    tmp_path: Path, relative: str
) -> None:
    """A link left in place would let later edits of its target change the agent."""
    document = {"agent_tools_subagents": [agent()]}
    home = tmp_path / "home"
    run(document, home)
    link = home / relative
    target = tmp_path / "theirs"
    link.rename(target)
    link.symlink_to(target)
    before = (target.read_bytes(), target.stat().st_mtime_ns)

    assert run(document, home) == [link]

    assert not link.is_symlink()
    assert link.read_bytes() == before[0]
    assert (target.read_bytes(), target.stat().st_mtime_ns) == before
    assert run(document, home) == []


def test_a_linked_codex_config_is_edited_through_the_link(tmp_path: Path) -> None:
    """``config.toml`` is the user's file, often kept in a dotfiles repository."""
    target = tmp_path / "dotfiles.toml"
    target.write_text('model = "mine"\n')
    home = tmp_path / "home"
    link = home / ".codex/config.toml"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)

    run({"agent_tools_subagents": [agent()]}, home)

    assert link.is_symlink()
    config = tomllib.loads(target.read_text())
    assert config["model"] == "mine"
    assert "helper" in config["agents"]
    assert run({"agent_tools_subagents": [agent()]}, home) == []


@pytest.mark.parametrize(
    "character", ["\x7f", "\x85", "\x9f", "\u2028", "\u2029", "\ufffe"]
)
def test_characters_that_json_leaves_raw_are_escaped(
    tmp_path: Path, character: str
) -> None:
    """YAML and TOML reject or fold some characters that JSON does not escape."""
    text = f"a{character}b"

    run({"agent_tools_subagents": [agent(description=text)]}, tmp_path)

    definition = tomllib.loads((tmp_path / ".codex/agents/helper.toml").read_text())
    assert definition["description"] == text
    assert front_matter(tmp_path / ".claude/agents/helper.md")["description"] == text
