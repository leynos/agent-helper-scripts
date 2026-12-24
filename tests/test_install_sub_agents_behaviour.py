"""Behaviour of ``install-sub-agents`` run as a whole on a clean host.

These check what a user sees from the entry point: the files of all four CLIs,
the manifest's scripts and ``context_pack``, and the refusals. The scenarios are
in ``features/install_sub_agents.feature``, and the simulated host comes from
``install_sub_agents_support.py``: only the download tools are stubbed, and the
home directory is temporary. The entry point runs
``scripts/install_sub_agents_cli.py``.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tomllib

from install_sub_agents_support import install_sub_agents, simulated_host
import pytest
from pytest_bdd import given, scenarios, then, when

scenarios("features/install_sub_agents.feature")

_MANIFEST = """\
agent_tools_subagents:
  - name: helper
    description: Help.
    instructions: Do the work.
    providers:
      claude: {enabled: true}
      codex: {enabled: true}
agent_tools_subagent_scripts:
  - name: helper-script
"""
_AGENT_FILES = (
    ".claude/agents/helper.md",
    ".codex/agents/helper.toml",
    ".factory/droids/helper.md",
    ".gemini/config/agents/helper.md",
)


@pytest.fixture
def host(tmp_path: Path) -> dict[str, object]:
    """Describe the simulated host."""
    return simulated_host(tmp_path)


@given("a clean home directory")
def clean_home(host: dict[str, object]) -> None:
    """Create an empty home."""
    Path(str(host["home"])).mkdir()


@given("a manifest declaring one subagent and one script")
def fixture_manifest(host: dict[str, object]) -> None:
    """Write the fixture manifest and its script source."""
    checkout = Path(str(host["checkout"]))
    (checkout / "scripts").mkdir(parents=True)
    (checkout / "subagents.yml").write_text(_MANIFEST)
    (checkout / "scripts/helper-script").write_text("#!/bin/sh\n")


@given("the script source is missing from the checkout")
def remove_source(host: dict[str, object]) -> None:
    """Delete the declared script."""
    shutil.rmtree(Path(str(host["checkout"])) / "scripts")


@given("a subagent file of the user's own for each CLI")
def user_files(host: dict[str, object]) -> None:
    """Add unmanaged neighbours of the managed files."""
    home = Path(str(host["home"]))
    for relative in _AGENT_FILES:
        mine = home / Path(relative).with_stem("mine")
        mine.parent.mkdir(parents=True, exist_ok=True)
        mine.write_text("mine\n")
    host["before"] = _files(home)


def _files(home: Path) -> dict[str, tuple[bytes, int]]:
    """Record the content and modification time of every file."""
    return {
        str(path.relative_to(home)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in home.rglob("*")
        if path.is_file()
    }


@given("install-sub-agents has run")
def already_run(host: dict[str, object]) -> None:
    """Install once and record the result."""
    result = install_sub_agents(host)
    assert result.returncode == 0, result.stderr
    host["before"] = _files(Path(str(host["home"])))


@when("install-sub-agents runs")
def runs(host: dict[str, object]) -> None:
    """Run the installer."""
    host["result"] = install_sub_agents(host)


def _succeeded(host: dict[str, object]) -> Path:
    """Assert success and return the home directory."""
    result = host["result"]
    assert result.returncode == 0, result.stderr  # type: ignore[attr-defined]
    return Path(str(host["home"]))


@then("all four CLIs have the subagent")
def four_clis(host: dict[str, object]) -> None:
    """Each CLI's definition exists."""
    home = _succeeded(host)
    missing = [name for name in _AGENT_FILES if not (home / name).is_file()]
    assert not missing, f"files were not installed: {missing}"


@then("the script is installed as an executable")
def script_installed(host: dict[str, object]) -> None:
    """The declared script is runnable."""
    assert os.access(_succeeded(host) / ".local/bin/helper-script", os.X_OK), (
        "the helper script should be executable"
    )


@then("context_pack is installed")
def context_pack_installed(host: dict[str, object]) -> None:
    """The context_pack binary is in place."""
    assert (_succeeded(host) / ".local/bin/mcp-context-pack").is_file(), (
        "mcp-context-pack was not installed"
    )


@then("no file changed in content or modification time")
def nothing_changed(host: dict[str, object]) -> None:
    """A repeat run leaves the whole home as it was."""
    assert _files(_succeeded(host)) == host["before"], "a second run changed a file"


@then("the user's files are unchanged")
def user_files_unchanged(host: dict[str, object]) -> None:
    """Unmanaged files keep their content and timestamps."""
    after = _files(_succeeded(host))
    before = host["before"]
    assert {name: after.get(name) for name in before} == before, (
        "a file of the user's own changed"
    )  # type: ignore[attr-defined,union-attr]


@then("it fails naming the script")
def fails_naming_script(host: dict[str, object]) -> None:
    """The diagnostic identifies the missing script."""
    result = host["result"]
    assert result.returncode != 0, "the run should fail"  # type: ignore[attr-defined]
    assert "helper-script" in result.stderr, result.stderr  # type: ignore[attr-defined]


@then("the home directory is still empty")
def home_is_empty(host: dict[str, object]) -> None:
    """Validation failed before any write."""
    assert not list(Path(str(host["home"])).iterdir()), "nothing should be written"


@given("Codex settings the user has chosen")
def chosen_settings(host: dict[str, object]) -> None:
    """Write settings that differ from the installer's defaults."""
    config = Path(str(host["home"])) / ".codex/config.toml"
    config.parent.mkdir()
    config.write_text(
        "suppress_unstable_features_warning = false\n\n"
        "[features]\nmemories = false\n\n[agents]\nmax_threads = 12\n"
    )


def _config(host: dict[str, object]) -> dict[str, object]:
    """Parse the installed Codex configuration."""
    return tomllib.loads((_succeeded(host) / ".codex/config.toml").read_text())


@then("the chosen settings are unchanged")
def chosen_unchanged(host: dict[str, object]) -> None:
    """Neither run reversed a choice."""
    config = _config(host)
    assert config["suppress_unstable_features_warning"] is False, (
        "the warning setting changed"
    )
    assert config["features"]["memories"] is False, "the memories setting changed"  # type: ignore[index]
    assert config["agents"]["max_threads"] == 12, "the thread limit changed"  # type: ignore[index]


@then("the missing settings are filled in")
def missing_filled(host: dict[str, object]) -> None:
    """Keys the user had not set have the defaults."""
    config = _config(host)
    assert config["features"]["sqlite"] is True, "a missing feature was not added"  # type: ignore[index]
    assert config["agents"]["max_depth"] == 1, "a missing limit was not added"  # type: ignore[index]
