"""Plan and apply one installation under a home directory.

Planning reads and validates everything; only :func:`apply_plan` writes. A
file whose content already matches is left alone, so a second run changes
neither contents nor modification times.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
import stat
import tempfile

from . import codex_config, render
from .manifest import Agent, Manifest, ManifestError, file_slug, slugify

_EXECUTABLE_MODE = 0o755
_LIBRARY_MODE = 0o644
# The playbook's writers replace a file through a private temporary file.
_PRIVATE_MODE = 0o600

_AGENT_PATHS = {
    "claude": (".claude/agents", ".md", render.claude),
    "codex": (".codex/agents", ".toml", render.codex),
    "droid": (".factory/droids", ".md", render.droid),
    "agy": (".gemini/config/agents", ".md", render.agy),
}


@dataclasses.dataclass(frozen=True, slots=True)
class Change:
    """One file to write, or to remove when ``content`` is ``None``."""

    path: Path
    content: bytes | None
    mode: int = _PRIVATE_MODE
    enforce_mode: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class Plan:
    """The changes of one run, in the order they must be applied."""

    install_scripts: tuple[Change, ...]
    agents: tuple[Change, ...]
    remove_scripts: tuple[Change, ...]


def _script_changes(manifest: Manifest, source: Path, home: Path) -> list[Change]:
    """Read every present script, failing if a source file is missing."""
    changes = []
    for script in manifest.scripts:
        target = home / ".local/bin" / script.name
        if script.state == "absent":
            changes.append(Change(target, None))
            continue
        origin = source / script.name
        if not origin.is_file():
            msg = f"script {script.name!r} is missing from the checkout: {origin}"
            raise ManifestError(msg)
        mode = _LIBRARY_MODE if script.kind == "library" else _EXECUTABLE_MODE
        changes.append(Change(target, origin.read_bytes(), mode, enforce_mode=True))
    return changes


def _droid_path(path: Path) -> Path:
    """Refuse a droid file that resolves outside its managed directory."""
    resolved = path.resolve()
    if resolved.parent != path.parent.resolve():
        msg = f"{path} resolves outside the Factory Droid directory"
        raise ManifestError(msg)
    return resolved


def _agent_changes(agent: Agent, home: Path) -> list[Change]:
    """Return the file change of each CLI that manages ``agent``."""
    changes = []
    for provider, (directory, suffix, renderer) in _AGENT_PATHS.items():
        if provider != "droid" and provider not in agent.providers:
            continue
        path = home / directory / f"{file_slug(agent)}{suffix}"
        if provider == "droid":
            path = _droid_path(path)
        content = None
        if agent.state == "present":
            content = renderer(agent).encode()
        changes.append(Change(path, content))
    return changes


def _codex_config_change(manifest: Manifest, home: Path) -> Change:
    """Plan the Codex registry and settings update."""
    entries: dict[str, dict[str, object] | None] = {}
    for agent in manifest.agents:
        if "codex" not in agent.providers:
            continue
        slug = agent.slug or slugify(file_slug(agent))
        entries[slug] = (
            render.codex_registry_entry(agent, f"agents/{file_slug(agent)}.toml")
            if agent.state == "present"
            else None
        )
    # Write through a symlinked config so a dotfiles link survives.
    path = (home / ".codex/config.toml").resolve()
    try:
        current = path.read_bytes().decode() if path.exists() else ""
        updated = codex_config.updated_config(current, entries)
    except (UnicodeDecodeError, codex_config.CodexConfigError) as error:
        msg = f"cannot update {path}: {error}"
        raise ManifestError(msg) from error
    return Change(path, updated.encode())


def plan_installation(manifest: Manifest, script_source: Path, home: Path) -> Plan:
    """Work out every change without writing anything.

    Parameters
    ----------
    manifest : Manifest
        The validated manifest.
    script_source : Path
        The checkout's ``agents/scripts`` directory.
    home : Path
        The home directory to install into.

    Returns
    -------
    Plan
        The changes to apply.

    Raises
    ------
    ManifestError
        If a script source is missing or an existing file cannot be edited.
    """
    scripts = _script_changes(manifest, script_source, home)
    agents = [
        change for agent in manifest.agents for change in _agent_changes(agent, home)
    ]
    agents.append(_codex_config_change(manifest, home))
    return Plan(
        install_scripts=tuple(c for c in scripts if c.content is not None),
        agents=tuple(agents),
        remove_scripts=tuple(c for c in scripts if c.content is None),
    )


def _write(path: Path, content: bytes, mode: int) -> None:
    """Replace ``path`` atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".install-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as sink:
            sink.write(content)
        Path(temporary).chmod(mode)
        Path(temporary).replace(path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _apply(change: Change) -> bool:
    """Make one change, returning whether anything was altered."""
    path = change.path
    if change.content is None:
        if not path.exists() and not path.is_symlink():
            return False
        path.unlink()
        return True
    if path.is_file() and path.read_bytes() == change.content:
        if change.enforce_mode and stat.S_IMODE(path.stat().st_mode) != change.mode:
            path.chmod(change.mode)
            return True
        return False
    _write(path, change.content, change.mode)
    return True


def apply_plan(plan: Plan) -> list[Path]:
    """Apply a plan and return the paths that changed.

    Scripts are installed before the agents that name them, and retired
    scripts are removed after those agents have been replaced.
    """
    ordered = (*plan.install_scripts, *plan.agents, *plan.remove_scripts)
    return [change.path for change in ordered if _apply(change)]
