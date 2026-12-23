"""Maintain the parts of Codex's ``config.toml`` this installer owns.

It owns the ``[agents.<slug>]`` entry of each managed subagent, and supplies a
default for a few settings the user has not chosen. Everything else in the file
is preserved.

Earlier releases appended a text block that could repeat tables the user already
had, leaving invalid TOML. The sentinel-marked block is removed whole. The
older unmarked one is removed only if the file does not parse, and only if it
still holds exactly what was written, so that no line of the user's is lost.
"""

from __future__ import annotations

import collections.abc as cabc
import re
import tomllib

import tomlkit

_BEGIN = "### BEGIN agent-helper-scripts sub-agent config"
_END = "### END agent-helper-scripts sub-agent config"
_DEFAULTS: dict[str, dict[str, object]] = {
    "features": dict.fromkeys(
        ("child_agents_md", "sqlite", "memories", "js_repl", "multi_agent"), True
    ),
    "agents": {"max_threads": 6, "max_depth": 1},
}
# The unmarked block wrote these sections, in this order, with the values that
# are now the defaults.
_LEGACY_HEADERS = ["[features]", "[agents]", "[agents.wyvern]", "[agents.scribe]"]
_LEGACY_ENTRY_KEYS = frozenset({"description", "config_file", "nickname_candidates"})
_TABLE_HEADER = re.compile(r"(?m)^(?=\[[^\[\]\n]+\]\r?$)")
_SENTINEL_BLOCK = re.compile(
    rf"(?ms)^{re.escape(_BEGIN)}\r?$.*?^{re.escape(_END)}\r?(?:\n|\Z)"
)


class CodexConfigError(ValueError):
    """Report a ``config.toml`` that cannot be edited safely."""


def _strip_managed_block(text: str) -> str:
    """Remove the sentinel-delimited block written by earlier releases."""
    counts = [
        len(re.findall(rf"(?m)^{re.escape(sentinel)}\r?$", text))
        for sentinel in (_BEGIN, _END)
    ]
    stripped, removed = _SENTINEL_BLOCK.subn("", text)
    if removed > 1 or counts != [removed, removed]:
        msg = "the managed sub-agent block has unbalanced or repeated sentinels"
        raise CodexConfigError(msg)
    return stripped


def _parses(text: str) -> bool:
    """Return whether ``text`` is valid TOML."""
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return False
    return True


def _is_original_entry(slug: str, entry: cabc.Mapping[str, object]) -> bool:
    """Return whether a legacy agent table holds only what was written."""
    if not set(entry) <= _LEGACY_ENTRY_KEYS:
        return False
    return entry.get("config_file") == f"agents/{slug}.toml"


def _is_legacy_block(sections: cabc.Sequence[str]) -> bool:
    """Return whether four sections are the unmarked block, unedited."""
    headers = [section.partition("\n")[0].rstrip() for section in sections]
    block = "".join(sections)
    if headers != _LEGACY_HEADERS or not _parses(block):
        return False
    tables = tomllib.loads(block)
    agents = tables["agents"]
    entries = {slug: agents.pop(slug) for slug in ("wyvern", "scribe")}
    if tables != _DEFAULTS:
        return False
    return all(_is_original_entry(slug, entry) for slug, entry in entries.items())


def _comments(sections: cabc.Sequence[str]) -> str:
    """Return the comment lines of some sections."""
    lines = "".join(sections).splitlines(keepends=True)
    return "".join(line for line in lines if line.lstrip().startswith("#"))


def _strip_legacy_blocks(text: str) -> str:
    """Remove unedited unmarked blocks, keeping their comments."""
    sections = _TABLE_HEADER.split(text)
    index = 0
    while index < len(sections):
        window = slice(index, index + len(_LEGACY_HEADERS))
        if _is_legacy_block(sections[window]):
            sections[window] = [_comments(sections[window])]
        index += 1
    return "".join(sections)


def _fill_defaults(document: tomlkit.TOMLDocument) -> None:
    """Add each default setting whose key is missing."""
    if "suppress_unstable_features_warning" not in document:
        document["suppress_unstable_features_warning"] = True
    for table, defaults in _DEFAULTS.items():
        if table not in document:
            document[table] = tomlkit.table()
        root = document[table]
        if not isinstance(root, cabc.MutableMapping):
            msg = f"expected {table!r} to be a table"
            raise CodexConfigError(msg)
        root.update({k: v for k, v in defaults.items() if k not in root})


def _register(
    agents: cabc.MutableMapping[str, object],
    entries: cabc.Mapping[str, cabc.Mapping[str, object] | None],
) -> None:
    """Make the registry tables of managed agents match the manifest."""
    for slug, entry in entries.items():
        if entry is None:
            agents.pop(slug, None)
        elif agents.get(slug) != entry:
            agents[slug] = dict(entry)


def updated_config(
    text: str, entries: cabc.Mapping[str, cabc.Mapping[str, object] | None]
) -> str:
    """Return ``config.toml`` with defaults filled in and entries applied.

    Parameters
    ----------
    text : str
        The current file, or an empty string if there is none.
    entries : Mapping[str, Mapping[str, object] or None]
        Registry table per slug; ``None`` removes the entry.

    Returns
    -------
    str
        The new content. It equals ``text`` when nothing has to change.

    Raises
    ------
    CodexConfigError
        If the file is not valid TOML once old blocks are removed, or an
        earlier block is damaged.
    """
    cleaned = _strip_managed_block(text)
    if not _parses(cleaned):
        cleaned = _strip_legacy_blocks(cleaned)
    try:
        document = tomlkit.parse(cleaned)
        _fill_defaults(document)
        _register(document["agents"], entries)  # type: ignore[arg-type]
        result = tomlkit.dumps(document)
        tomllib.loads(result)
    except (tomlkit.exceptions.TOMLKitError, tomllib.TOMLDecodeError) as error:
        msg = f"it is not valid TOML: {error}"
        raise CodexConfigError(msg) from error
    return result
