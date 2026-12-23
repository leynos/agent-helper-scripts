"""Maintain the parts of Codex's ``config.toml`` this installer owns.

It owns the ``[agents.<slug>]`` entry of each managed subagent, and supplies a
default for a few settings the user has not chosen. Everything else in the file
is preserved.

Earlier releases appended a text block that could repeat tables the user already
had, leaving invalid TOML. The sentinel-marked block is removed whole. The
older unmarked one is removed only if the file does not parse, and only if its
values are those written and it has no inline comment, so that no text of the
user's is lost. Whole-line comments are kept.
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


def _legacy_entry(slug: str, description: str, nicknames: str) -> dict[str, object]:
    """Return an agent table as the unmarked block wrote it."""
    return {
        "description": description,
        "config_file": f"agents/{slug}.toml",
        "nickname_candidates": nicknames.split(","),
    }


# The tables of the unmarked block. Every release that appended it wrote the
# same text, with the values that are now the defaults.
_LEGACY_TABLES: dict[str, object] = {
    "features": _DEFAULTS["features"],
    "agents": {
        **_DEFAULTS["agents"],
        "wyvern": _legacy_entry(
            "wyvern",
            "Fast reconnaissance sub-agent for read-heavy exploration, file "
            "triage, and concise summaries. Use when speed matters more than "
            "deep reasoning or code edits.",
            "Cyvern,Ashwing,Grothkelm,Vesperax,Cindermaw,Thalweg,Quartzskein,"
            "Brondwythe,Sablerift,Noctule,Harroway,Scoriath",
        ),
        "scribe": _legacy_entry(
            "scribe",
            "Documentation-focused sub-agent for targeted changes to READMEs, "
            "ADRs, design docs, comments, and other prose-heavy project "
            "materials. Use when the task is primarily explanatory, editorial, "
            "or structural rather than behavioural.",
            "KilgoreTrout,RichardCastle,JessicaFletcher,ElleryQueen,AlanWake,"
            "LemonySnicket,PaulSheldon,BeedleBard,Adso,JoMarch,VickyVale,"
            "CarrieBradshaw,FordPrefect,JohnWatson,SidneyPrescott,Lemuel Gulliver",
        ),
    },
}
_LEGACY_SECTIONS = 4
_TABLE_HEADER = re.compile(r"(?m)^(?=\[[^\[\]\n]+\]\r?$)")
_SENTINEL_BLOCK = re.compile(
    rf"(?ms)^{re.escape(_BEGIN)}\r?$.*?^{re.escape(_END)}\r?(?:\n|\Z)"
)


# Any line that opens a table or an array of tables.
_ANY_HEADER = re.compile(r"(?m)^(?=\[\[?[^\[\]\n]+\]\]?[ \t]*(?:#.*)?\r?$)")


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


def _is_comment(line: str) -> bool:
    """Return whether a line holds only a comment."""
    return line.lstrip().startswith("#")


def _is_legacy_block(sections: cabc.Sequence[str]) -> bool:
    """Return whether some sections are the unmarked block and nothing more."""
    block = "".join(sections)
    # No original value holds a "#", so one outside a whole-line comment is the
    # user's inline comment, which removing the block would lose.
    if any("#" in line and not _is_comment(line) for line in block.splitlines()):
        return False
    if not _parses(block):
        return False
    # ``==`` takes 1 for true and 6.0 for 6, so an edited type would pass. The
    # representation also holds types and key order.
    return repr(tomllib.loads(block)) == repr(_LEGACY_TABLES)


def _comments(sections: cabc.Sequence[str]) -> str:
    """Return the comment lines of some sections."""
    lines = "".join(sections).splitlines(keepends=True)
    return "".join(line for line in lines if _is_comment(line))


def _strip_legacy_blocks(text: str) -> str:
    """Remove unedited unmarked blocks, keeping their comments."""
    sections = _TABLE_HEADER.split(text)
    index = 0
    while index < len(sections):
        window = slice(index, index + _LEGACY_SECTIONS)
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


def _is_trivia(line: str) -> bool:
    """Return whether a line is blank or holds only a comment."""
    return not line.strip() or _is_comment(line)


def _trailing_comments(section: str) -> str:
    """Return the blank and comment lines ending a section that has comments."""
    lines = section.splitlines(keepends=True)
    start = len(lines)
    while start and _is_trivia(lines[start - 1]):
        start -= 1
    tail = lines[start:]
    return "".join(tail) if any(map(_is_comment, tail)) else ""


def _insert_above(text: str, following: cabc.Sequence[str], comments: str) -> str:
    """Insert ``comments`` above the first following table still present."""
    for section in following:
        header = section.partition("\n")[0]
        if match := re.search(rf"(?m)^{re.escape(header)}$", text):
            return f"{text[: match.start()]}{comments}{text[match.start() :]}"
    return f"{text}{comments}"


def _restore_comments(before: str, after: str, slugs: cabc.Iterable[str]) -> str:
    """Put back comments that went with a rewritten or removed managed table.

    To tomlkit, a comment above a table belongs to the table before it.
    """
    managed = {f"[agents.{slug}]" for slug in slugs}
    sections = _ANY_HEADER.split(before)
    for index, section in enumerate(sections):
        comments = _trailing_comments(section)
        header = section.partition("\n")[0].partition("#")[0].rstrip()
        if header in managed and after.count(comments) < before.count(comments):
            after = _insert_above(after, sections[index + 1 :], comments)
    return after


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
        result = _restore_comments(cleaned, tomlkit.dumps(document), entries)
        tomllib.loads(result)
    except (tomlkit.exceptions.TOMLKitError, tomllib.TOMLDecodeError) as error:
        msg = (
            f"it is not valid TOML: {error}. A settings block that an earlier "
            "release appended is removed only if unchanged; if you edited it or "
            "added comments to it, merge or delete it by hand"
        )
        raise CodexConfigError(msg) from error
    return result
