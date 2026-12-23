"""Plan and apply one installation under a home directory.

Planning reads and validates everything; only :func:`apply_plan` writes. A
file whose content already matches is left alone, so a second run changes
neither contents nor modification times.
"""

from __future__ import annotations

import collections.abc as cabc
import contextlib
import dataclasses
import fcntl
import functools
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
    """One file to write, or to remove when ``content`` is ``None``.

    A file that others also edit carries ``edit`` instead: its content is
    worked out from what is there, while ``lock`` is held.
    """

    path: Path
    content: bytes | None
    mode: int = _PRIVATE_MODE
    enforce_mode: bool = False
    edit: cabc.Callable[[Path], bytes] | None = None
    lock: Path | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class Plan:
    """The changes of one run, in the order they must be applied."""

    install_scripts: tuple[Change, ...]
    agents: tuple[Change, ...]
    remove_scripts: tuple[Change, ...]


def _script_path(home: Path, name: str) -> Path:
    """Return where a script is installed, refusing a directory there."""
    target = home / ".local/bin" / name
    if target.is_dir() and not target.is_symlink():
        msg = f"{target} is a directory; move it and run again"
        raise ManifestError(msg)
    return target


def _script_changes(manifest: Manifest, source: Path, home: Path) -> list[Change]:
    """Read every present script, failing if a source file is missing."""
    changes = []
    for script in manifest.scripts:
        target = _script_path(home, script.name)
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
    """Refuse a droid file that is a link to another file.

    The playbook writes droid files through links, so a link would have the
    installer overwrite or delete the file it points to.
    """
    if path.is_symlink():
        msg = (
            f"{path} is a symlink to {path.resolve()}; replace the link with a "
            "file, or remove it, and run again"
        )
        raise ManifestError(msg)
    return path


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
            content = renderer(agent, home).encode()
        changes.append(Change(path, content))
    return changes


def _edited_config(
    path: Path, entries: cabc.Mapping[str, dict[str, object] | None]
) -> bytes:
    """Return what ``config.toml`` should now hold."""
    try:
        current = path.read_bytes().decode() if path.exists() else ""
        return codex_config.updated_config(current, entries).encode()
    except (UnicodeDecodeError, codex_config.CodexConfigError) as error:
        msg = f"cannot update {path}: {error}"
        raise ManifestError(msg) from error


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
    # Write through a symlinked config so a dotfiles link survives. The lock
    # is the sibling file the playbook's writers take.
    path = (home / ".codex/config.toml").resolve()
    edit = functools.partial(_edited_config, entries=entries)
    edit(path)
    return Change(path, None, edit=edit, lock=home / ".codex/config.toml.lock")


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
        If a script source is missing, a directory is in a script's place, or an
        existing file cannot be edited.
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


@contextlib.contextmanager
def _locked(lock: Path | None) -> cabc.Iterator[None]:
    """Hold an exclusive advisory lock on ``lock``, if one is named."""
    if lock is None:
        yield
        return
    lock.parent.mkdir(parents=True, exist_ok=True)
    # Appending neither truncates the file nor moves its modification time.
    descriptor = os.open(lock, os.O_WRONLY | os.O_APPEND | os.O_CREAT, _PRIVATE_MODE)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def _apply(change: Change) -> bool:
    """Make one change, returning whether anything was altered."""
    with _locked(change.lock):
        if change.edit is not None:
            content = change.edit(change.path)
            change = dataclasses.replace(change, content=content, edit=None)
        return _replace(change)


def _remove(path: Path) -> bool:
    """Remove a file or link if there is one."""
    if not path.exists() and not path.is_symlink():
        return False
    path.unlink()
    return True


def _holds(change: Change) -> bool:
    """Return whether the file already has the wanted content."""
    path = change.path
    # A mode fix must not reach through a link, so such a link is replaced.
    if change.enforce_mode and path.is_symlink():
        return False
    return path.is_file() and path.read_bytes() == change.content


def _set_mode(path: Path, mode: int) -> bool:
    """Correct a file's mode if it differs."""
    if stat.S_IMODE(path.stat().st_mode) == mode:
        return False
    path.chmod(mode)
    return True


def _replace(change: Change) -> bool:
    """Write or remove one file unless it is already as wanted."""
    if change.content is None:
        return _remove(change.path)
    if not _holds(change):
        _write(change.path, change.content, change.mode)
        return True
    return change.enforce_mode and _set_mode(change.path, change.mode)


def apply_plan(plan: Plan) -> list[Path]:
    """Apply a plan and return the paths that changed.

    Scripts are installed before the agents that name them, and retired
    scripts are removed after those agents have been replaced.
    """
    ordered = (*plan.install_scripts, *plan.agents, *plan.remove_scripts)
    return [change.path for change in ordered if _apply(change)]
