"""What ``install-sub-agents`` does with a Codex ``config.toml`` it finds."""

from __future__ import annotations

from pathlib import Path
from random import Random
import shutil
import tomllib

from install_sub_agents_support import REPO_ROOT, install_sub_agents, simulated_host
import pytest

_COMPLETE_FEATURES = """[features]
child_agents_md = true
sqlite = true
memories = true
js_repl = true
multi_agent = true
"""
_AGENTS_HEAD = f"""{_COMPLETE_FEATURES}
[agents]
max_threads = 6
max_depth = 1
"""


def _agent_table(name: str, *nicknames: str, closed: bool = True) -> str:
    """Return one agent table of the unmarked legacy block."""
    table = f'\n[agents.{name}]\nconfig_file = "agents/{name}.toml"\n'
    if nicknames:
        listed = "".join(f'  "{nickname}",\n' for nickname in nicknames)
        table += f"nickname_candidates = [\n{listed}" + ("]\n" if closed else "")
    return table


def _legacy(*, closed: bool = True) -> str:
    """Return the legacy block, optionally cut off inside its last list."""
    wyvern = _agent_table("wyvern", "LegacyWyvernNick")
    scribe = _agent_table("scribe", "LegacyScribeNick", closed=closed)
    return f"{_AGENTS_HEAD}{wyvern}{scribe}"


def _partial_candidates() -> str:
    """Return interleaved sections that only resemble the legacy block."""
    sections = [
        "[features]\nchild_agents_m = true\nsqlite = true\n",
        "[features]\nchild_agents_md = true\nuser_owned = true\n",
        "[agents]\nmax_threads = 6\nuser_line = true\n",
        '[agents.wyvern]\nconfig_file = "agents/not-wyvern.toml"\n',
        '[agents.scribe]\nconfig_file = "agents/not-scribe.toml"\n',
        '[profiles.interleaved]\nmodel = "gpt-5.5"\n',
    ]
    Random(20260426).shuffle(sections)
    return "\n".join(sections)


_UNUSABLE = {
    "unclosed-legacy-block": _legacy(closed=False),
    "second-legacy-block-unclosed": f"{_legacy()}\n{_legacy(closed=False)}",
    "partial-candidates": _partial_candidates(),
    "duplicate-features": f"""{_COMPLETE_FEATURES}
[features]
sqlite = true
user_owned = true

[profiles.default]
model = "gpt-5.5"
""",
}


@pytest.fixture
def host(tmp_path: Path) -> dict[str, object]:
    """Describe a host installing the two-agent fixture manifest."""
    described = simulated_host(tmp_path)
    checkout = Path(str(described["checkout"]))
    checkout.mkdir()
    shutil.copy2(
        REPO_ROOT / "tests/fixtures/install_sub_agents.yml",
        checkout / "subagents.yml",
    )
    (Path(str(described["home"])) / ".codex").mkdir(parents=True)
    return described


def _config(host: dict[str, object]) -> Path:
    """Return the host's Codex configuration file."""
    return Path(str(host["home"])) / ".codex/config.toml"


@pytest.mark.parametrize("original", _UNUSABLE.values(), ids=_UNUSABLE.keys())
def test_an_unusable_config_is_left_untouched(
    host: dict[str, object], original: str
) -> None:
    """Invalid TOML stops the run before anything is installed."""
    _config(host).write_text(original)

    result = install_sub_agents(host)

    assert result.returncode != 0, result.stdout
    assert "not valid TOML" in result.stderr, result.stderr
    assert _config(host).read_text() == original
    assert not _config(host).with_name("agents").exists()
    assert "gpt-5.5" not in result.stdout + result.stderr


def test_a_valid_legacy_block_is_merged_in_place(host: dict[str, object]) -> None:
    """A lone block parses, so it is edited rather than removed."""
    _config(host).write_text(
        _AGENTS_HEAD + _agent_table("wyvern") + _agent_table("scribe")
    )

    result = install_sub_agents(host)

    assert result.returncode == 0, result.stderr
    agents = tomllib.loads(_config(host).read_text())["agents"]
    assert agents["wyvern"]["description"] == "Wyvern fixture."


def test_user_config_survives_the_removal_of_a_legacy_block(
    host: dict[str, object], snapshot: object
) -> None:
    """The user's tables stay around a block that repeated one of them."""
    _config(host).write_text(f"""[features]
user_feature = true

[profiles.default]
model = "gpt-5.5"

[agents.custom]
config_file = "agents/custom.toml"

{_legacy()}
[profiles.after]
approval_policy = "never"
""")

    result = install_sub_agents(host)

    assert result.returncode == 0, result.stderr
    assert _config(host).read_text() == snapshot
    assert "gpt-5.5" not in result.stdout
    assert "Updated Codex sub-agent config at" in result.stdout
    for name in ("wyvern", "scribe"):
        path = _config(host).with_name("agents") / f"{name}.toml"
        assert tomllib.loads(path.read_text())["model"] == "fixture-model"
