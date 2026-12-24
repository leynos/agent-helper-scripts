"""The parity gate: ``install-sub-agents`` writes what the pinned playbook writes.

``make parity-check`` runs this to catch the installer drifting from
df12-ansible. Each manifest, the published ``agents/subagents.yml`` and the
every-field ``fixture.yml``, is provisioned into one home by the playbook and
into another by ``scripts/agent_install/``, and the files and the Codex registry
are compared. ``conftest.py`` supplies the ``playbook`` and ``role_tasks``
fixtures, which run the role's own tasks from the checkout at the commit named
in ``pin.toml``.
"""

from __future__ import annotations

import collections.abc as cabc
from pathlib import Path
import stat
import subprocess
import tomllib

import pytest

from agent_install import install, manifest, manifest_yaml

Playbook = cabc.Callable[..., subprocess.CompletedProcess[str]]
REPO_ROOT = Path(__file__).resolve().parents[2]
_FIXTURE = Path(__file__).with_name("fixture.yml")
_AGENT_DIRECTORIES = (".claude/agents", ".codex/agents", ".factory/droids")
_STALE_SLUGS = ("retired", "retired-while-disabled")


def _seed(home: Path) -> None:
    """Give a home the files of an earlier deployment and some of its own."""
    for directory in _AGENT_DIRECTORIES:
        (home / directory).mkdir(parents=True)
        suffix = ".toml" if directory.startswith(".codex") else ".md"
        for slug in (*_STALE_SLUGS, "users-own"):
            (home / directory / f"{slug}{suffix}").write_text(f"{slug}\n")
    bin_directory = home / ".local/bin"
    bin_directory.mkdir(parents=True)
    for name in ("fixture-tool", "fixture-retired", "users-own"):
        (bin_directory / name).write_text(f"{name}\n")
        (bin_directory / name).chmod(0o600)
    (home / ".codex/config.toml").write_text(
        '# the user\'s own\nmodel = "mine"\n\n'
        '[agents.users-own]\nconfig_file = "agents/users-own.toml"\n\n'
        '[agents.retired]\nconfig_file = "agents/retired.toml"\n'
    )


def _install(manifest_path: Path, home: Path) -> list[Path]:
    """Run the installer's plan against ``home``."""
    plan = install.plan_installation(
        manifest_yaml.load_manifest(manifest_path),
        manifest_path.parent / "scripts",
        home,
    )
    return install.apply_plan(plan)


def _agent_files(home: Path) -> dict[str, str]:
    """Return the text of every agent file the playbook manages."""
    return {
        str(path.relative_to(home)): path.read_bytes().decode()
        for directory in _AGENT_DIRECTORIES
        for path in sorted((home / directory).glob("*"))
    }


def _bin_files(home: Path) -> dict[str, tuple[bytes, int]]:
    """Return the content and mode of every file in ``~/.local/bin``."""
    return {
        path.name: (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
        for path in sorted((home / ".local/bin").iterdir())
    }


def _registry(home: Path) -> dict[str, object]:
    """Return Codex's registry tables, without the installer's own settings."""
    agents = tomllib.loads((home / ".codex/config.toml").read_text())["agents"]
    return {key: value for key, value in agents.items() if isinstance(value, dict)}


@pytest.fixture(autouse=True)
def _installer_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Expand ``~`` in the installer as it would for the provisioned user."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.mark.parametrize(
    "manifest_path",
    [REPO_ROOT / "agents/subagents.yml", _FIXTURE],
    ids=["published", "every-field"],
)
def test_installer_matches_the_playbook(
    manifest_path: Path, playbook: Playbook, tmp_path: Path
) -> None:
    """Both produce the same files and registry, and do not disturb each other."""
    home = tmp_path / "home"
    _seed(home)
    result = playbook(
        manifest_path.read_text(encoding="utf-8"),
        home,
        manifest_path.parent / "scripts",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    expected, expected_registry = _agent_files(home), _registry(home)
    expected_bin = _bin_files(home)
    assert "users-own" in expected_bin, "the playbook removed the user's file"
    home.rename(tmp_path / "playbook")

    _seed(home)
    _install(manifest_path, home)

    actual = _agent_files(home)
    assert actual.keys() == expected.keys(), (
        f"files differ: {sorted(actual.keys() ^ expected.keys())}"
    )
    for name, text in expected.items():
        assert actual[name] == text, name
    actual_bin = _bin_files(home)
    assert actual_bin.keys() == expected_bin.keys(), (
        f"scripts differ: {sorted(actual_bin.keys() ^ expected_bin.keys())}"
    )
    for name, content_and_mode in expected_bin.items():
        assert actual_bin[name] == content_and_mode, name
    assert _registry(home) == expected_registry, (
        "the Codex registry differs from the playbook's"
    )
    assert "# the user's own" in (home / ".codex/config.toml").read_text(), (
        "the user's comment was lost"
    )


def test_installer_leaves_a_playbook_host_alone(
    playbook: Playbook, tmp_path: Path
) -> None:
    """On a provisioned host only the installer's extras are added."""
    home = tmp_path / "home"
    home.mkdir()
    result = playbook(_FIXTURE.read_text(encoding="utf-8"), home)
    assert result.returncode == 0, result.stdout + result.stderr

    changed = _install(_FIXTURE, home)

    for path in changed:
        relative = path.relative_to(home.resolve())
        assert (
            relative.parts[0] == ".gemini" or str(relative) == ".codex/config.toml"
        ), f"an unexpected path differs: {relative}"


_ENTRY = """\
agent_tools_subagents:
  - name: {name}
    description: {description}
    instructions: Work.
    providers:
      {provider}
"""


def _entry(provider: str, name: str = "ok", description: str = "x") -> str:
    """Return a one-entry manifest."""
    return _ENTRY.format(name=name, description=description, provider=provider)


def _scripts(name: str, state: str) -> str:
    """Return a manifest that declares one script."""
    return (
        "agent_tools_subagents: []\n"
        "agent_tools_subagent_scripts:\n"
        f"  - name: {name}\n    state: {state}\n"
    )


def test_the_installer_reserves_the_names_the_role_reserves(
    role_names: dict[str, object],
) -> None:
    """The installer's list is the role's, so the two cannot drift."""
    expected = {
        *role_names["agent_tools_helper_executables"],
        *role_names["agent_tools_reserved_executables"],
        Path(role_names["agent_tools_codegraph_launcher_path"]).name,
        Path(role_names["agent_tools_playwright_wrapper_path"]).name,
    }

    assert manifest.RESERVED_SCRIPT_NAMES == expected, (
        f"installer reserved names {manifest.RESERVED_SCRIPT_NAMES!r} must match the "
        f"role's {expected!r}"
    )


@pytest.mark.parametrize(
    "text",
    [
        _entry("claude: {enabled: true}", name="Bad_Name"),
        _entry("claude: {enabled: true}", description="' '"),
        _entry("claude: {enabled: true, extra_frontmatter: {model: a}}"),
        _entry("claude: {enabled: true, scope: project}"),
        _entry("codex: {enabled: true, model: ' '}"),
        _entry("codex: {enabled: true, mcp_servers: [unknown]}"),
        _scripts("get-pr", "present"),
        _scripts("codex", "absent"),
    ],
    ids=[
        "name", "description", "managed-key", "scope", "blank-model", "mcp-server",
        "helper-name", "retired-reserved-name",
    ],
)
def test_both_refuse_the_same_entries(
    text: str, playbook: Playbook, tmp_path: Path
) -> None:
    """A manifest the playbook rejects is rejected here as well."""
    home = tmp_path / "home"
    home.mkdir()

    result = playbook(text, home)

    assert result.returncode != 0, f"the playbook accepted it: {result.stdout}"
    path = tmp_path / "subagents.yml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(manifest.ManifestError):
        _install(path, home)
