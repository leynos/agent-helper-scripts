"""Find the lines of a TOML document that stand outside any string or array.

``tomlkit`` does not say which comments belong to which table, and a file that
repeats a table cannot be parsed at all, yet the installer must find headers in
both cases. Only strings, comments and brackets need to be told apart for that;
each candidate header is then read by ``tomllib``, so every spelling of a table
name compares equal.

``codex_config.py`` is the only caller.
"""

from __future__ import annotations

import collections
import collections.abc as cabc
import dataclasses
import re
import tomllib

_TOKEN = re.compile(
    r'"""(?:\\[\s\S]|(?!""")[\s\S])*"""(?:"{0,2})'  # multi-line basic
    r"|'''[\s\S]*?'''(?:'{0,2})"  # multi-line literal
    r'|"(?:\\.|[^"\\\n])*"'  # basic
    r"|'[^'\n]*'"  # literal
    r"|#[^\n]*"
    r"|[\[\]{}\n]"
)
_DEPTH = {"[": 1, "{": 1, "]": -1, "}": -1}


@dataclasses.dataclass(frozen=True, slots=True)
class Header:
    """A table or array-of-tables header.

    ``key`` identifies it across two versions of a document: the parsed path,
    whether it opens an array element, and how many like it came before.
    """

    start: int
    path: tuple[str, ...]
    key: tuple[tuple[str, ...], bool, int]
    comment: str


def _line_ends(text: str) -> cabc.Iterator[int]:
    """Yield the offset after each newline outside a string or array."""
    depth = 0
    for match in _TOKEN.finditer(text):
        token = match[0]
        depth += _DEPTH.get(token, 0)
        if token == "\n" and depth <= 0:
            yield match.end()


def lines(text: str) -> cabc.Iterator[tuple[int, str]]:
    """Yield the offset and text of each line that starts at the top level.

    Parameters
    ----------
    text : str
        A TOML document, which need not be valid.

    Yields
    ------
    tuple[int, str]
        The line's offset, and the line without its ending. Lines inside a
        multi-line string or array are left out.
    """
    for start in (0, *_line_ends(text)):
        if start < len(text):
            yield start, text[start:].partition("\n")[0].removesuffix("\r")


def comments(text: str) -> collections.Counter[str]:
    """Count the comments of ``text``, ignoring any written inside strings.

    Parameters
    ----------
    text : str
        A TOML document.

    Returns
    -------
    collections.Counter[str]
        How often each comment occurs.
    """
    return collections.Counter(
        token.rstrip() for token in _TOKEN.findall(text) if token.startswith("#")
    )


def _table(line: str) -> tuple[tuple[str, ...], bool] | None:
    """Return the path a header line names, and whether it opens an array."""
    if not line.lstrip().startswith("["):
        return None
    try:
        node: object = tomllib.loads(line)
    except tomllib.TOMLDecodeError:
        return None
    path: list[str] = []
    while isinstance(node, dict) and node:
        ((name, node),) = node.items()
        path.append(name)
    return tuple(path), isinstance(node, list)


def headers(text: str) -> list[Header]:
    """Return the headers of ``text`` in order.

    Parameters
    ----------
    text : str
        A TOML document, which may repeat a table.

    Returns
    -------
    list[Header]
        One entry per header line.
    """
    found: list[Header] = []
    seen: collections.Counter[tuple[tuple[str, ...], bool]] = collections.Counter()
    for start, line in lines(text):
        if table := _table(line):
            comment = next(iter(comments(line)), "")
            found.append(Header(start, table[0], (*table, seen[table]), comment))
            seen[table] += 1
    return found


def sections(text: str) -> list[str]:
    """Split ``text`` before each header; the first part precedes them all."""
    starts = [0, *(header.start for header in headers(text)), len(text)]
    return [text[a:b] for a, b in zip(starts, starts[1:], strict=False)]
