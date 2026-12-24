"""Property-based checks for the installer's text and path invariants.

Generated inputs cover what no table enumerates: slugs (``model.py``), the YAML
and TOML writers (``render.py``), the ``config.toml`` edit
(``codex_config.py`` with ``toml_headers.py``) and the containment of script
sources (``install.py``), all in ``scripts/agent_install/``. The example tests
in ``test_agent_install.py`` and ``test_agent_install_config.py`` stay the
readable contract.
"""

from __future__ import annotations

import collections
from datetime import date
import os
from pathlib import Path
import re
import sys
import tempfile
import tomllib

from hypothesis import given, settings
from hypothesis import strategies as st
import pytest
import tomlkit
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from agent_install import codex_config, install, manifest, render

SETTINGS = settings(deadline=None, max_examples=100)

#: Any text, weighted towards the characters that quoting tends to get wrong.
TEXT = st.text(
    st.one_of(
        st.characters(exclude_categories=("Cs",)),
        st.sampled_from("\x00\x1f\x7f\x85\x9f\u2028\u2029\ufeff\uffff\"'\\\n\r\t#:"),
    ),
    max_size=20,
)


@SETTINGS
@given(name=TEXT)
def test_a_slug_is_a_safe_file_stem(name: str) -> None:
    """Every name yields a non-empty stem with no doubled or edge separators."""
    slug = manifest.slugify(name)

    assert re.fullmatch(r"[a-z0-9._-]+", slug), slug
    assert "--" not in slug, slug
    assert slug[0] not in "-._", slug
    assert slug[-1] not in "-._", slug
    assert manifest.slugify(slug) == slug, "a slug is already a slug"


@SETTINGS
@given(value=st.one_of(TEXT, st.booleans(), st.none(), st.integers()))
def test_a_front_matter_scalar_reads_back(value: object) -> None:
    """YAML parses a rendered scalar to the value it came from."""
    loaded = yaml.safe_load(f"key: {render._yaml_scalar(value)}\n")

    assert loaded == {"key": value}


TOML_SCALARS = st.one_of(
    TEXT,
    st.booleans(),
    st.integers(min_value=-(2**63), max_value=2**63 - 1),
    st.floats(allow_nan=False),
    st.dates(min_value=date(1, 1, 1)),
)


@SETTINGS
@given(value=st.one_of(TOML_SCALARS, st.lists(TOML_SCALARS, max_size=3)))
def test_a_toml_value_reads_back(value: object) -> None:
    """TOML parses a rendered value to the value it came from."""
    loaded = tomllib.loads(f"key = {render._toml_value(value)}\n")

    assert loaded == {"key": value}


@SETTINGS
@given(key=TEXT)
def test_a_toml_key_reads_back(key: str) -> None:
    """A key is quoted whenever it cannot stand bare."""
    assert tomllib.loads(f"{render._toml_key(key)} = 1\n") == {key: 1}


#: Key names, none of which is also the name of a generated subtable.
KEYS = st.one_of(TEXT, st.sampled_from(["true", "null", "1", "a: b", "- x", "?", ""]))


def _containers(children: st.SearchStrategy) -> st.SearchStrategy:
    """Return lists and mappings of ``children``."""
    return st.one_of(
        st.lists(children, max_size=3),
        st.dictionaries(KEYS, children, max_size=3),
    )


YAML_SCALARS = st.one_of(TEXT, st.booleans(), st.none(), st.integers())


FRONT_MATTER = st.dictionaries(
    KEYS, st.recursive(YAML_SCALARS, _containers, max_leaves=8), max_size=4
)


@SETTINGS
@given(mapping=FRONT_MATTER.filter(bool))
def test_front_matter_reads_back(mapping: dict[str, object]) -> None:
    """Keys and nested values survive the block writer."""
    assert yaml.safe_load(render._yaml_dump(mapping)) == mapping, "changed"


@SETTINGS
@given(
    document=st.dictionaries(
        KEYS,
        st.recursive(TOML_SCALARS, _containers, max_leaves=8),
        max_size=4,
    )
)
def test_a_toml_document_reads_back(document: dict[str, object]) -> None:
    """Tables, arrays of tables and whatever nests in them survive the writer."""
    assert tomllib.loads(render.dump_toml(document)) == document, "changed"


@SETTINGS
@given(
    lines=st.lists(
        st.sampled_from(
            [
                "### BEGIN agent-helper-scripts sub-agent config",
                "### END agent-helper-scripts sub-agent config",
                "# note",
                "",
            ]
        ),
        max_size=6,
    ).filter(
        lambda lines: sum("BEGIN" in x for x in lines) != sum("END" in x for x in lines)
    )
)
def test_unbalanced_sentinels_are_refused(lines: list[str]) -> None:
    """Without a matching pair there is no telling what to remove."""
    with pytest.raises(codex_config.CodexConfigError, match="sentinels"):
        codex_config.updated_config("\n".join(lines) + "\n", {})


WORDS = st.sampled_from(["model", "note", "sqlite", "memories", "max_depth", "x-y"])
VALUES = st.one_of(
    st.booleans(),
    st.integers(min_value=0, max_value=9),
    st.text(alphabet="ab #[]\n\"'", max_size=6),
    st.lists(st.integers(min_value=0, max_value=9), max_size=2),
)
TABLES = st.dictionaries(WORDS, VALUES, max_size=3)
#: Tables a user may hold, written in any order.
HEADERS = st.lists(
    st.sampled_from(
        [
            "features",
            "agents",
            "agents.mine",
            "agents.helper",
            "agents.gone",
            "agents.gone.sub",
            "profiles.p",
            "other",
        ]
    ),
    unique=True,
)
ENTRIES = {
    "helper": {"description": "Help.", "config_file": "agents/helper.toml"},
    "gone": None,
}
#: A string whose lines look like headers, sentinels and comments.
LOOKALIKE = (
    '''text = """\n[agents.gone]\n# no comment\n'''
    '''### BEGIN agent-helper-scripts sub-agent config\n"""\n'''
)


@st.composite
def headers(draw: st.DrawFn, name: str) -> str:
    """Return one of the spellings of the header of table ``name``."""
    parts = [
        draw(st.sampled_from([part, f'"{part}"', f"'{part}'"]))
        for part in name.split(".")
    ]
    path = draw(st.sampled_from([".", " . "])).join(parts)
    path = f" {path} " if draw(st.booleans()) else path
    comment = f"  # on {name}" if draw(st.booleans()) else ""
    return f"[{path}]{comment}"


@st.composite
def user_configs(draw: st.DrawFn) -> str:
    """Return a valid ``config.toml`` with its tables in an arbitrary order."""
    sections = [tomlkit.dumps(draw(TABLES))]
    for name in draw(HEADERS):
        body = tomlkit.dumps(draw(TABLES))
        if "text" not in body and draw(st.booleans()):
            body += LOOKALIKE
        sections.append(f"# about {name}\n{draw(headers(name))}\n{body}")
    return "\n".join(sections)


def _leaves(table: dict[str, object], path: tuple[str, ...] = ()) -> dict:
    """Flatten a document to the values the user can see."""
    found: dict[tuple[str, ...], object] = {}
    for key, value in table.items():
        if isinstance(value, dict):
            found.update(_leaves(value, (*path, key)))
        else:
            found[(*path, key)] = value
    return found


def _assert_values_kept(before: str, after: str) -> None:
    """Assert that no value outside the managed agent tables moved."""
    found = _leaves(tomllib.loads(after))
    managed = {("agents", slug) for slug in ENTRIES}
    for path, value in _leaves(tomllib.loads(before)).items():
        if path[:2] not in managed:
            assert found[path] == value, path


def _assert_comments_kept(before: str, after: str) -> None:
    """Assert that every comment, own-line or on a header, appears once still."""
    comments = re.compile(r"# (?:about|on) [a-z.]+")
    expected = collections.Counter(comments.findall(before))
    assert collections.Counter(comments.findall(after)) == expected, after


@SETTINGS
@given(text=user_configs())
def test_the_config_edit_is_idempotent_and_keeps_user_text(text: str) -> None:
    """A second edit changes nothing, and unmanaged values and comments stay."""
    once = codex_config.updated_config(text, ENTRIES)

    assert codex_config.updated_config(once, ENTRIES) == once
    _assert_values_kept(text, once)
    _assert_comments_kept(text, once)


#: Places a script link may lead, relative to a directory holding the checkout.
DESTINATIONS = {
    "checkout/real": True,
    "checkout/agents/scripts/real": True,
    "checkout/deep/er/real": True,
    "real": False,
    "checkout-other/real": False,
    "elsewhere/checkout/real": False,
}


@settings(deadline=None, max_examples=50)
@given(
    destination=st.sampled_from(sorted(DESTINATIONS)),
    hop=st.sampled_from([None, "checkout/hop", "elsewhere/hop"]),
    relative=st.booleans(),
)
def test_a_script_source_is_accepted_only_inside_its_checkout(
    destination: str, hop: str | None, relative: bool
) -> None:
    """Only where a chain of links ends up decides, however it gets there."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        scripts = root / "checkout/agents/scripts"
        scripts.mkdir(parents=True)
        end = root / destination
        end.parent.mkdir(parents=True, exist_ok=True)
        end.write_text("content\n")
        chain = [scripts / "tool", *([root / hop] if hop else []), end]
        for link, target in zip(chain, chain[1:], strict=False):
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(
                os.path.relpath(target, link.parent) if relative else target
            )
        declared = manifest.parse_manifest(
            {
                "agent_tools_subagents": [],
                "agent_tools_subagent_scripts": [{"name": "tool"}],
            }
        )

        if DESTINATIONS[destination]:
            plan = install.plan_installation(declared, scripts, root / "home")
            assert plan.install_scripts[0].content == b"content\n"
        else:
            with pytest.raises(manifest.ManifestError, match="outside"):
                install.plan_installation(declared, scripts, root / "home")
