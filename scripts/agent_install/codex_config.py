"""Maintain the parts of Codex's ``config.toml`` this installer owns.

It owns the ``[agents.<slug>]`` entry of each managed subagent, and supplies a
default for a few settings the user has not chosen. Everything else in the file
is preserved. Earlier releases kept these in a text block that could repeat tables the user already had, leaving
invalid TOML; that block and the older unmarked one are removed first.
"""

from __future__ import annotations

import collections.abc as cabc
import tomllib

import tomlkit

MARKER = "# Sub-agent settings here are maintained by install-sub-agents."
_BEGIN = "### BEGIN agent-helper-scripts sub-agent config"
_END = "### END agent-helper-scripts sub-agent config"
_DEFAULTS: dict[str, dict[str, object]] = {
    "features": dict.fromkeys(
        ("child_agents_md", "sqlite", "memories", "js_repl", "multi_agent"), True
    ),
    "agents": {"max_threads": 6, "max_depth": 1},
}
_FEATURE_LINES = tuple(f"{key} = true" for key in _DEFAULTS["features"])


class CodexConfigError(ValueError):
    """Report a ``config.toml`` that cannot be edited safely."""


def _strip_managed_block(text: str) -> str:
    """Remove the sentinel-delimited block written by earlier releases."""
    lines = text.splitlines(keepends=True)
    bare = [line.rstrip("\r\n") for line in lines]
    begins = [index for index, line in enumerate(bare) if line == _BEGIN]
    ends = [index for index, line in enumerate(bare) if line == _END]
    if not begins and not ends:
        return text
    if len(begins) != 1 or len(ends) != 1 or ends[0] < begins[0]:
        msg = "the managed sub-agent block has unbalanced or repeated sentinels"
        raise CodexConfigError(msg)
    return "".join(lines[: begins[0]] + lines[ends[0] + 1 :])


def _is_section(line: str) -> bool:
    """Return whether a line is a plain table header."""
    return len(line) > 2 and line[0] == "[" and line[-1] == "]" and "]" not in line[1:-1]


class _LegacyBlock:
    """Recognize the unmarked block that the first releases appended.

    The block is ``[features]``, ``[agents]``, ``[agents.wyvern]`` and
    ``[agents.scribe]`` in that order with their original values. A candidate
    that departs from that shape is kept as it was.
    """

    def __init__(self) -> None:
        """Start outside any candidate."""
        self.kept: list[str] = []
        self._reset()

    def _reset(self) -> None:
        """Forget the current candidate."""
        self.stage = ""
        self.held: list[str] = []
        self.seen: set[str] = set()

    def _flush(self) -> None:
        """Keep the candidate: it was not the legacy block."""
        self.kept.extend(self.held)
        self._reset()

    def _start(self, line: str) -> None:
        """Begin a candidate at a ``[features]`` header."""
        self.stage, self.held = "features", [line]

    def feed(self, line: str) -> None:
        """Consume one line."""
        if not self.stage:
            if line == "[features]":
                self._start(line)
            else:
                self.kept.append(line)
            return
        getattr(self, f"_in_{self.stage}")(line)

    def _in_features(self, line: str) -> None:
        """Expect the five feature flags and then ``[agents]``."""
        if line == "[features]":
            self._flush()
            self._start(line)
            return
        if line == "[agents]" and self.seen.issuperset(_FEATURE_LINES):
            self.stage = "agents"
        elif _is_section(line):
            self._flush()
            self.kept.append(line)
            return
        self.seen.add(line)
        self.held.append(line)

    def _in_agents(self, line: str) -> None:
        """Expect both limits and then ``[agents.wyvern]``."""
        if line == "[agents.wyvern]":
            if self.seen.issuperset({"max_threads = 6", "max_depth = 1"}):
                self.stage = "wyvern"
                self.held.append(line)
            else:
                self._flush()
                self.kept.append(line)
            return
        self.seen.add(line)
        self.held.append(line)
        if line not in ("max_threads = 6", "max_depth = 1") and _is_section(line):
            self._flush()

    def _in_wyvern(self, line: str) -> None:
        """Expect Wyvern's file and then ``[agents.scribe]``."""
        self.held.append(line)
        if line == 'config_file = "agents/wyvern.toml"':
            self.seen.add("wyvern")
        elif line == "[agents.scribe]":
            if "wyvern" in self.seen:
                self.stage = "scribe"
            else:
                self._flush()
        elif _is_section(line):
            self._flush()

    def _in_scribe(self, line: str) -> None:
        """Expect Scribe's file and the closing bracket of its nicknames."""
        self.held.append(line)
        if line == 'config_file = "agents/scribe.toml"':
            self.seen.add("scribe")
        elif "scribe" in self.seen and line == "]":
            self._reset()

    def finish(self) -> str:
        """Return the surviving text.

        Raises
        ------
        CodexConfigError
            If the file ends inside what is certainly the legacy block.
        """
        if self.stage == "scribe" and "scribe" in self.seen:
            msg = "legacy Codex config block was not closed"
            raise CodexConfigError(msg)
        self._flush()
        return "".join(f"{line}\n" for line in self.kept)


def _strip_legacy_block(text: str) -> str:
    """Remove the unmarked legacy block when its file references are present."""
    references = ('config_file = "agents/wyvern.toml"', 'config_file = "agents/scribe.toml"')
    if not all(reference in text for reference in references):
        return text
    block = _LegacyBlock()
    for line in text.removesuffix("\n").split("\n"):
        block.feed(line)
    return block.finish()


def _apply(
    document: tomlkit.TOMLDocument,
    entries: cabc.Mapping[str, cabc.Mapping[str, object] | None],
) -> None:
    """Fill in missing settings and enforce the registry entries."""
    if "suppress_unstable_features_warning" not in document:
        document["suppress_unstable_features_warning"] = True
    for table, defaults in _DEFAULTS.items():
        if table not in document:
            document[table] = tomlkit.table()
        root = document[table]
        if not isinstance(root, cabc.MutableMapping):
            msg = f"expected {table!r} to be a table"
            raise CodexConfigError(msg)
        for key, value in defaults.items():
            if key not in root:
                root[key] = value
    agents = document["agents"]
    for slug, entry in entries.items():
        if entry is None:
            if slug in agents:  # type: ignore[operator]
                del agents[slug]  # type: ignore[attr-defined]
        elif agents.get(slug) != entry:  # type: ignore[union-attr]
            agents[slug] = dict(entry)  # type: ignore[index]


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
    if MARKER not in text:
        cleaned = _strip_legacy_block(cleaned)
    try:
        document = tomlkit.parse(cleaned)
        _apply(document, entries)
        result = tomlkit.dumps(document)
        tomllib.loads(result)
    except (tomlkit.exceptions.TOMLKitError, tomllib.TOMLDecodeError) as error:
        msg = f"it is not valid TOML: {error}"
        raise CodexConfigError(msg) from error
    return result if MARKER in result else f"{MARKER}\n{result}"
