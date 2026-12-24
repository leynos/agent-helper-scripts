"""Find the external commands each ``scrutineer-*`` script can run.

A small reading of Bash, enough for these scripts: comments, here-documents,
single-quoted text and case patterns are dropped, arithmetic keeps only its
command substitutions, the rest is cut where a command may begin,
and the first word of each piece is kept when it names a program. A script's
commands are its own and those of every library function it reaches.
"""

from __future__ import annotations

import re
import shutil

from scrutineer_script_steps import SCRIPTS_DIR

#: Programs a test host may not have, which must still be recognized.
_OPTIONAL_HERE = frozenset({"vk"})
#: ``dirname`` finds the libraries, so it runs before anything can be checked.
_BEFORE_ANY_CHECK = frozenset({"dirname"})
_BUILTINS = frozenset(
    "[ cd command echo exit kill local printf read return shift trap wait "
    "true false test type pwd".split()
)
_FUNCTION = re.compile(
    r"^([a-z_]+)\(\) \{(?:[ \t]+([^\n]*?)[ \t]+\}$|\n(.*?)^\}$)", re.M | re.S
)
_CASE_PATTERN = re.compile(r"(?m)^([ \t]*)[^\s()|]+(?:[ \t]*\|[ \t]*[^\s()|]+)*\)(?=\s)")
_STARTS = re.compile(
    r"\$\(|<\(|\n|;|\|\||&&|\||&(?![0-9>])|(?<=\s)\{ |(?<=\s)! "
    r"|\b(?:then|do|else|if|elif|while|until)\b"
)
_WORD = re.compile(r"\s*(?:[A-Za-z_]+=\S*\s+)*([a-z][a-z0-9_-]*)(?=[\s);]|$)")
_WRAPPED = re.compile(
    r"\s*(?:timeout|scrutineer_bounded)\s+(?:\"[^\"]*\"|\S+)\s+([a-z][a-z-]*)"
)


def _clean(text: str) -> str:
    """Drop the parts of a script that hold no commands."""
    text = re.sub(r"<<-?'?(\w+)'?\n.*?\n\1\n", "\n", text, flags=re.S)
    text = re.sub(r"(?m)(^|\s)#.*$", "", text).replace("\\\n", " ")
    text = re.sub(r"'[^']*'", "Q", text)
    return _CASE_PATTERN.sub(r"\1;", _without_arithmetic(text))


def _without_arithmetic(text: str) -> str:
    """Replace each arithmetic span with the command substitutions inside it."""
    while found := re.search(r"\$?\(\(", text):
        depth, end = 0, found.start()
        while end < len(text):
            depth += {"(": 1, ")": -1}.get(text[end], 0)
            end += 1
            if depth == 0 and text[end - 1] == ")":
                break
        span = text[found.end() : end - 2]
        inner = " ".join(re.findall(r"\$\([a-z_][^()]*\)", span))
        text = f"{text[: found.start()]}Q {inner} {text[end:]}"
    return text


def _functions(text: str) -> dict[str, set[str]]:
    """Return each function defined in ``text`` and the words it runs."""
    return {
        name: _words(line or body) for name, line, body in _FUNCTION.findall(text)
    }


def _words(code: str) -> set[str]:
    """Return the words that stand where a command would."""
    words = set()
    for piece in _STARTS.split(_clean(code)):
        if found := _WORD.match(piece):
            words.add(found[1])
            if wrapped := _WRAPPED.match(piece):
                words.add(wrapped[1])
    return words


def _library_functions() -> dict[str, set[str]]:
    """Return each library function and the words it runs."""
    functions = {}
    for library in ("common", "rate-limit", "checks"):
        text = (SCRIPTS_DIR / f"scrutineer-{library}").read_text(encoding="utf-8")
        functions |= _functions(text)
    return functions


def commands_run_by(script: str) -> set[str]:
    """Return the external commands ``script`` can run.

    Parameters
    ----------
    script : str
        Name of a shipped script, relative to ``SCRIPTS_DIR``.

    Returns
    -------
    set[str]
        The external commands the script can run, including those of every library
        function it reaches. A name is kept only if it is in ``_OPTIONAL_HERE`` or
        ``shutil.which`` finds it on the host's ``PATH``. Shell builtins, functions
        the scripts define and ``dirname`` are left out.
    """
    functions = _library_functions()
    text = (SCRIPTS_DIR / script).read_text(encoding="utf-8")
    functions |= _functions(text)
    pending = _words(_FUNCTION.sub("", text))
    # Traps name their handlers as text.
    pending |= {"scrutineer_cleanup"} & functions.keys()
    seen: set[str] = set()
    while pending:
        word = pending.pop()
        seen.add(word)
        pending |= functions.get(word, set()) - seen
    return {
        word
        for word in seen - functions.keys() - _BUILTINS - _BEFORE_ANY_CHECK
        if word in _OPTIONAL_HERE or shutil.which(word)
    }


def commands_required_by(script: str) -> set[str]:
    """Return the commands ``script`` checks for before it starts.

    Parameters
    ----------
    script : str
        Name of a shipped script, relative to ``SCRIPTS_DIR``.

    Returns
    -------
    set[str]
        The words on every ``scrutineer_require_commands`` line of the script, with
        backslash-continued lines joined first. The names are not checked against the
        host.
    """
    text = (SCRIPTS_DIR / script).read_text(encoding="utf-8").replace("\\\n", " ")
    lines = re.findall(r"^\s*scrutineer_require_commands (.+)$", text, re.M)
    return {word for line in lines for word in line.split()}
