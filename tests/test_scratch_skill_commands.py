"""Run the scratch skill's documented ``git scratch`` commands.

The commands come from ``SKILL.md`` and the handwritten manifest from
``references/layout.md``. They run in a temporary home, from a linked worktree
under a path with a space. The tests skip only when ``git scratch`` is not
installed; ``REQUIRE_GIT_SCRATCH=1``, which CI sets, turns that into a failure.

``update --to``, ``migrate`` and ``clean`` depend on which processes this
machine lets the command inspect, so each may also refuse for that reason and
no other. The tests never pass ``--reviewed-pid``. So may ``update --hours``,
but only with a command older than the one the layout contract calls current.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tomllib

import pytest

from scratch_skill_support import (
    inline_commands,
    make_linked_worktree,
    manifest_example_text,
    root_assignment,
    shell_commands,
)


UNINSPECTED = re.compile(r"Process inspection incomplete for PID [0-9]+")
DOCUMENTED = {"create", "update", "audit", "inventory", "migrate", "clean"}


@dataclass(frozen=True)
class Checkout:
    """A linked worktree, its main checkout's sidecar and the environment."""

    main: Path
    linked: Path
    env: dict[str, str]
    current: bool

    def renew(self, command: str) -> bool:
        """Run a manifest-only update, which a current command cannot refuse."""
        if self.current:
            self.succeed(command)
            return True
        return self.succeed_unless_uninspected(command)

    @property
    def sidecar(self) -> Path:
        """The sidecar the documented ``--root`` must select."""
        return Path(f"{self.main}.scratch")

    def run(self, command: str) -> subprocess.CompletedProcess[str]:
        """Run one documented command after the documented ``root=`` line."""
        return subprocess.run(
            ["bash", "-c", f"{root_assignment()}\n{command}"],
            cwd=self.linked,
            env=self.env,
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def succeed(self, command: str) -> dict[str, object]:
        """Run a command that must succeed and return its JSON report."""
        result = self.run(command)
        assert result.returncode == 0, f"{command}\n{result.stderr}"
        return json.loads(result.stdout)

    def succeed_unless_uninspected(self, command: str) -> bool:
        """Accept success, or the refusal for uninspectable processes alone."""
        result = self.run(command)
        if result.returncode == 0:
            return True
        refusal = json.loads(result.stderr)
        assert refusal["error_kind"] == "refusal", f"{command}\n{result.stderr}"
        for reason in refusal["error"].split(", "):
            assert UNINSPECTED.fullmatch(reason), f"{command}\n{result.stderr}"
        return False


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    """Provide a linked worktree in a temporary home, or say why not."""
    if shutil.which("git-scratch") is None:
        reason = "git scratch is not installed: no git-scratch on PATH"
        if os.environ.get("REQUIRE_GIT_SCRATCH") == "1":
            pytest.fail(f"REQUIRE_GIT_SCRATCH is set but {reason}")
        pytest.skip(reason)
    home = tmp_path / "home"
    home.mkdir()
    dropped = {"BASH_ENV", "GIT_DIR", "GIT_WORK_TREE"}
    env = {key: value for key, value in os.environ.items() if key not in dropped}
    env |= {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    main = tmp_path / "My Projects" / "Example"
    linked = tmp_path / "My Projects" / "Example.worktrees" / "topic"
    make_linked_worktree(main, linked, env=env)
    usage = subprocess.run(
        ["git", "scratch", "update", "--help"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    ).stdout
    # The layout contract's test for a current command.
    current = "only scratch.toml is read" in " ".join(usage.split())
    if os.environ.get("REQUIRE_GIT_SCRATCH") == "1":
        assert current, "the pinned git scratch must be current"
    return Checkout(main, linked, env, current)


def _documented(subcommand: str, **values: str) -> str:
    """Return the skill's command for ``subcommand`` with placeholders filled."""
    shown = [*shell_commands(), *inline_commands()]
    command = next(
        line for line in shown if line.startswith(f"git scratch {subcommand} ")
    )
    for placeholder, value in values.items():
        command = re.sub(rf"\b{placeholder}\b", lambda _: shlex.quote(value), command)
    return command


def _write_by_hand(checkout: Checkout, category: str, task: str, text: str) -> Path:
    """Write the layout example as one task's manifest, for this repository."""
    directory = checkout.sidecar / category / task
    directory.mkdir(parents=True)
    text = re.sub(
        r"(?m)^source_repository = .*$",
        lambda _: f"source_repository = {json.dumps(str(checkout.main))}",
        text,
    )
    (directory / "scratch.toml").write_text(text, encoding="utf-8")
    return directory


def _assert_only_unexpired_or_uninspected(report: dict[str, object]) -> None:
    """Require a preview blocked by nothing but its expiry and this machine."""
    blockers = report["blockers"]
    assert "unexpired" in blockers
    for blocker in blockers:
        assert blocker == "unexpired" or UNINSPECTED.fullmatch(blocker), blockers
    assert report["token"] is None


def test_every_documented_command_runs_from_a_linked_worktree(
    checkout: Checkout,
) -> None:
    """The shell block and the commands in the prose work as written."""
    shown = [
        line
        for line in [*shell_commands(), *inline_commands()]
        if line.startswith("git scratch ")
    ]
    assert {line.split()[2] for line in shown} == DOCUMENTED, "cover new commands"

    promoted = False
    for command in (line for line in shell_commands() if line.startswith("git ")):
        if " --to " in command:
            promoted = checkout.succeed_unless_uninspected(command)
        elif command.startswith("git scratch update "):
            checkout.renew(command)
        else:
            checkout.succeed(command)

    category = "evidence" if promoted else "experiments"
    assert (checkout.sidecar / category / "issue-42-probe" / "scratch.toml").is_file()
    assert not Path(f"{checkout.linked}.scratch").exists()

    source = checkout.main.parent / "old notes"
    source.mkdir()
    (source / "note.txt").write_text("kept\n", encoding="utf-8")
    checkout.succeed(_documented("inventory", DIRECTORY=str(source)))
    migrated = checkout.succeed_unless_uninspected(
        _documented(
            "migrate",
            CATEGORY="experiments",
            TASK="old-notes",
            SOURCE=str(source),
            TEXT="Keep old notes",
        )
    )
    assert source.exists() is not migrated

    preview = checkout.succeed(
        _documented("clean", CATEGORY="cache", TASK="issue-42-deps")
    )
    _assert_only_unexpired_or_uninspected(preview)


def test_a_handwritten_manifest_is_audited_renewed_and_previewed(
    checkout: Checkout,
) -> None:
    """The fallback manifest is one the command accepts once it is installed."""
    example = manifest_example_text().replace(
        "2026-10-04T12:00:00Z", "2999-01-01T00:00:00Z"
    )
    task = _write_by_hand(checkout, "recovery", "pr-123-rebase", example)
    before = tomllib.loads((task / "scratch.toml").read_text(encoding="utf-8"))

    report = checkout.succeed('git scratch audit --root "$root"')
    assert report["unclassified"] == []
    assert [(item["category"], item["reason"]) for item in report["tasks"]] == [
        ("recovery", "unexpired")
    ]

    renewed = checkout.renew(
        'git scratch update recovery pr-123-rebase --root "$root" --hours 72'
    )
    after = tomllib.loads((task / "scratch.toml").read_text(encoding="utf-8"))
    assert (after.pop("expires_at") != before.pop("expires_at")) is renewed
    assert after == before

    preview = checkout.succeed(
        _documented("clean", CATEGORY="recovery", TASK="pr-123-rebase")
    )
    _assert_only_unexpired_or_uninspected(preview)


def test_an_expired_handwritten_task_is_removed_only_with_its_token(
    checkout: Checkout,
) -> None:
    """Preview then ``--confirm TOKEN`` removes a reviewed, expired experiment."""
    example = (
        manifest_example_text()
        .replace('retention = "recovery"', 'retention = "experiment"')
        .replace("2026-10-04T12:00:00Z", "2026-09-21T12:00:00Z")
    )
    task = _write_by_hand(checkout, "experiments", "old-probe", example)
    clean = _documented("clean", CATEGORY="experiments", TASK="old-probe")

    preview = checkout.succeed(clean)
    assert task.exists(), "a preview must not remove anything"
    token = preview["token"]
    if token is None:
        assert preview["blockers"], "a refused token must say why"
        for blocker in preview["blockers"]:
            assert UNINSPECTED.fullmatch(blocker), preview["blockers"]
        return
    removed = checkout.succeed_unless_uninspected(
        f"{clean} --confirm {shlex.quote(token)}"
    )
    assert task.exists() is not removed
