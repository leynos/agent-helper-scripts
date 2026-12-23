"""Behaviour of ``install-sub-agents`` run as a whole on a clean host.

Only the download tools are stubbed. The home directory is temporary.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tomllib

import pytest
from pytest_bdd import given, scenarios, then, when

REPO_ROOT = Path(__file__).resolve().parents[1]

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
_STUBS = {
    "vendcurl": """
for arg; do dest=$arg; done
case $dest in
  *checksums.sha256) printf 'abc  mcp-context-pack-%s\\n' \\
    x86_64-unknown-linux-gnu.tar.gz aarch64-unknown-linux-gnu.tar.gz \\
    x86_64-apple-darwin.tar.gz aarch64-apple-darwin.tar.gz > "$dest" ;;
  *) : > "$dest" ;;
esac
""",
    "tar": 'echo binary > "$4/mcp-context-pack"\n',
}


def _uv_setting(command: str, directory: str) -> str:
    """Return a uv directory, so a temporary HOME does not empty uv's caches."""
    result = subprocess.run(
        ["uv", command, directory], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


@pytest.fixture
def host(tmp_path: Path) -> dict[str, object]:
    """Describe the simulated host."""
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, body in _STUBS.items():
        (stubs / name).write_text(f"#!/bin/sh\n{body}")
        (stubs / name).chmod(0o755)
    home = tmp_path / "home"
    checkout = tmp_path / "checkout"
    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
        "UV_CACHE_DIR": _uv_setting("cache", "dir"),
        "UV_PYTHON_INSTALL_DIR": _uv_setting("python", "dir"),
        "INSTALL_SUB_AGENTS_MANIFEST": str(checkout / "subagents.yml"),
    }
    # Either would send writes outside the temporary home.
    for variable in ("CONTEXT_PACK_INSTALL_DIR", "INSTALL_SUB_AGENTS_HOME"):
        env.pop(variable, None)
    return {"home": home, "checkout": checkout, "env": env}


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


def _install(host: dict[str, object]) -> subprocess.CompletedProcess[str]:
    """Run the entry point."""
    return subprocess.run(
        [str(REPO_ROOT / "install-sub-agents")],
        env=host["env"],  # type: ignore[arg-type]
        cwd=Path(str(host["home"])),
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )


@given("install-sub-agents has run")
def already_run(host: dict[str, object]) -> None:
    """Install once and record the result."""
    result = _install(host)
    assert result.returncode == 0, result.stderr
    host["before"] = _files(Path(str(host["home"])))


@when("install-sub-agents runs")
def runs(host: dict[str, object]) -> None:
    """Run the installer."""
    host["result"] = _install(host)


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
    assert not missing


@then("the script is installed as an executable")
def script_installed(host: dict[str, object]) -> None:
    """The declared script is runnable."""
    assert os.access(_succeeded(host) / ".local/bin/helper-script", os.X_OK)


@then("context_pack is installed")
def context_pack_installed(host: dict[str, object]) -> None:
    """The context_pack binary is in place."""
    assert (_succeeded(host) / ".local/bin/mcp-context-pack").is_file()


@then("no file changed in content or modification time")
def nothing_changed(host: dict[str, object]) -> None:
    """A repeat run leaves the whole home as it was."""
    assert _files(_succeeded(host)) == host["before"]


@then("the user's files are unchanged")
def user_files_unchanged(host: dict[str, object]) -> None:
    """Unmanaged files keep their content and timestamps."""
    after = _files(_succeeded(host))
    before = host["before"]
    assert {name: after.get(name) for name in before} == before  # type: ignore[attr-defined,union-attr]


@then("it fails naming the script")
def fails_naming_script(host: dict[str, object]) -> None:
    """The diagnostic identifies the missing script."""
    result = host["result"]
    assert result.returncode != 0  # type: ignore[attr-defined]
    assert "helper-script" in result.stderr  # type: ignore[attr-defined]


@then("the home directory is still empty")
def home_is_empty(host: dict[str, object]) -> None:
    """Validation failed before any write."""
    assert not list(Path(str(host["home"])).iterdir())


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
    assert config["suppress_unstable_features_warning"] is False
    assert config["features"]["memories"] is False  # type: ignore[index]
    assert config["agents"]["max_threads"] == 12  # type: ignore[index]


@then("the missing settings are filled in")
def missing_filled(host: dict[str, object]) -> None:
    """Keys the user had not set have the defaults."""
    config = _config(host)
    assert config["features"]["sqlite"] is True  # type: ignore[index]
    assert config["agents"]["max_depth"] == 1  # type: ignore[index]
