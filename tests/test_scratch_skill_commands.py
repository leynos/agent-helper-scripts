"""Run the scratch skill's documented ``git scratch`` commands.

The commands come from ``SKILL.md`` and the handwritten manifest from
``references/layout.md``. They run in a temporary home, from a linked worktree
under a path with a space. The tests skip only when ``git scratch`` is not
installed; ``REQUIRE_GIT_SCRATCH=1``, which CI sets, turns that into a failure.

``update --to``, ``migrate`` and ``clean`` depend on which processes this
machine lets the command inspect, so each may also refuse for that reason and
no other. Only the removal test passes ``--reviewed-pid``, and only for the
user's systemd processes. So may ``update --hours``,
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
    clean_environment,
    inline_commands,
    is_reviewable_process,
    make_linked_worktree,
    manifest_example_text,
    root_assignment,
    shell_commands,
)


UNINSPECTED = re.compile(r"Process inspection incomplete for PID [0-9]+")
DOCUMENTED = {"create", "update", "audit", "inventory", "migrate", "clean"}
#: How ``clean --confirm`` opens a refusal; reasons follow, separated by ``: ``.
UNCONFIRMED = "Blocked or changed candidate"
#: The same, when the recheck during removal finds the reason and restores.
WITHDRAWN = "Task changed during withdrawal"


def _required() -> bool:
    """Report whether this run must have a current, unhindered command."""
    return os.environ.get("REQUIRE_GIT_SCRATCH") == "1"


def _inspection_reasons(
    command: str, result: subprocess.CompletedProcess[str]
) -> list[str]:
    """Require a refusal that blames process inspection alone, and list why."""
    assert result.returncode == 1, f"{command} must be refused\n{result.stderr}"
    refusal = json.loads(result.stderr)
    assert refusal["error_kind"] == "refusal", (
        f"{command} must fail as a refusal\n{result.stderr}"
    )
    error = refusal["error"]
    for opening in (UNCONFIRMED, WITHDRAWN):
        if error.startswith(opening):
            reasons = error.removeprefix(opening).split(": ")[1:]
            break
    else:
        reasons = error.split(", ")
    for reason in reasons:
        assert UNINSPECTED.fullmatch(reason), (
            f"{command} may only be refused for process inspection\n{result.stderr}"
        )
    return reasons


@dataclass(frozen=True)
class Checkout:
    """A linked worktree, its main checkout's sidecar and the environment.

    Attributes
    ----------
    main : Path
        The main checkout.
    linked : Path
        The linked worktree the commands run in.
    env : dict of str to str
        The cleaned environment every command receives.
    current : bool
        Whether the installed command passes the layout contract's test.
    """

    main: Path
    linked: Path
    env: dict[str, str]
    current: bool

    @property
    def sidecar(self) -> Path:
        """Locate the sidecar the documented ``--root`` must select.

        Returns
        -------
        Path
            The main checkout's path with ``.scratch`` appended.
        """
        return Path(f"{self.main}.scratch")

    def run(self, command: str) -> subprocess.CompletedProcess[str]:
        """Run one documented command after the documented ``$root`` lines.

        Parameters
        ----------
        command : str
            A shell command that may use ``$root``.

        Returns
        -------
        subprocess.CompletedProcess of str
            The finished command, whatever its status.
        """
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
        """Run a command that must succeed.

        Parameters
        ----------
        command : str
            A shell command that may use ``$root``.

        Returns
        -------
        dict of str to object
            The command's JSON report.

        Raises
        ------
        AssertionError
            If the command fails.
        """
        result = self.run(command)
        assert result.returncode == 0, f"{command} must succeed\n{result.stderr}"
        return json.loads(result.stdout)

    def refuse(self, command: str) -> list[str]:
        """Run a command that must be refused for no unexpected reason.

        Parameters
        ----------
        command : str
            A shell command that may use ``$root``.

        Returns
        -------
        list of str
            The reasons given, each an uninspectable process. A refused
            confirmation may give none.

        Raises
        ------
        AssertionError
            If the command succeeds or is refused for any other reason.
        """
        result = self.run(command)
        assert result.returncode == 1, f"{command} must be refused\n{result.stderr}"
        return _inspection_reasons(command, result)

    def succeed_unless_uninspected(self, command: str) -> bool:
        """Accept success, or the refusal for uninspectable processes alone.

        Parameters
        ----------
        command : str
            A shell command that may use ``$root``.

        Returns
        -------
        bool
            ``True`` if the command succeeded, ``False`` if it was refused.

        Raises
        ------
        AssertionError
            If the command fails in any other way.
        """
        result = self.run(command)
        if result.returncode == 0:
            return True
        _inspection_reasons(command, result)
        return False

    def renew(self, command: str) -> bool:
        """Run a manifest-only update, which a current command cannot refuse.

        Parameters
        ----------
        command : str
            An ``update`` command without ``--to``.

        Returns
        -------
        bool
            Whether the manifest was replaced.

        Raises
        ------
        AssertionError
            If a current command refuses, or an older one does so for another
            reason than process inspection.
        """
        if self.current:
            self.succeed(command)
            return True
        return self.succeed_unless_uninspected(command)


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    """Provide a linked worktree in a temporary home, or say why not.

    Parameters
    ----------
    tmp_path : Path
        Pytest's directory for this test.

    Returns
    -------
    Checkout
        The repository, its linked worktree and the command's capability.

    Raises
    ------
    pytest.skip.Exception
        If ``git scratch`` is not installed and is not required.
    pytest.fail.Exception
        If ``git scratch`` is required but not installed.
    """
    if shutil.which("git-scratch") is None:
        reason = "git scratch is not installed: no git-scratch on PATH"
        if _required():
            pytest.fail(f"REQUIRE_GIT_SCRATCH is set but {reason}")
        pytest.skip(reason)
    home = tmp_path / "home"
    home.mkdir()
    env = clean_environment(home)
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
    if _required():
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
    assert "unexpired" in blockers, "an unexpired task must be blocked as such"
    for blocker in blockers:
        assert blocker == "unexpired" or UNINSPECTED.fullmatch(blocker), blockers
    assert report["token"] is None, "a blocked preview must issue no token"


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
    manifest = checkout.sidecar / category / "issue-42-probe" / "scratch.toml"
    assert manifest.is_file(), f"the probe must end up under {category}"
    assert not Path(f"{checkout.linked}.scratch").exists(), (
        "no command may create a sidecar beside the linked worktree"
    )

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
    assert source.exists() is not migrated, "only a successful migrate moves SOURCE"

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
    assert report["unclassified"] == [], "the handwritten task must be classified"
    assert [(item["category"], item["reason"]) for item in report["tasks"]] == [
        ("recovery", "unexpired")
    ], "audit must list the one handwritten recovery task as unexpired"

    renewed = checkout.renew(
        'git scratch update recovery pr-123-rebase --root "$root" --hours 72'
    )
    after = tomllib.loads((task / "scratch.toml").read_text(encoding="utf-8"))
    moved = after.pop("expires_at") != before.pop("expires_at")
    assert moved is renewed, "the expiry must change exactly when update succeeds"
    assert after == before, "renewal must leave the other fields alone"

    preview = checkout.succeed(
        _documented("clean", CATEGORY="recovery", TASK="pr-123-rebase")
    )
    _assert_only_unexpired_or_uninspected(preview)


#: How often to look again when a process that blocked a command has gone.
ATTEMPTS = 5


def _held(blockers: list[str], reviewed: set[int]) -> list[str]:
    """Review the named processes and describe those that still block.

    Reviewable processes are added to ``reviewed``. A process that has gone, or
    has exited and not yet been reaped, is neither reviewed nor held.
    """
    held = []
    for blocker in blockers:
        assert UNINSPECTED.fullmatch(blocker), (
            f"only process inspection may block this task: {blockers}"
        )
        pid = int(blocker.rsplit(" ", 1)[-1])
        process = Path("/proc") / str(pid)
        try:
            uid = process.stat().st_uid
            state = (process / "stat").read_text().rpartition(")")[2].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            continue
        if state in {"X", "Z"}:
            continue
        try:
            cmdline = (process / "cmdline").read_bytes()
        except OSError:
            cmdline = None
        if is_reviewable_process(uid, cmdline, os.getuid()) and pid not in reviewed:
            reviewed.add(pid)
            continue
        name = (cmdline or b"").replace(b"\0", b" ").decode(errors="replace")
        held.append(f"{blocker}: uid {uid}, command {name.strip()!r}")
    return held


def _blocked(held: list[str]) -> None:
    """Fail a required run that cannot go on; elsewhere the refusal stands."""
    if _required():
        pytest.fail(
            "REQUIRE_GIT_SCRATCH is set but removal is blocked:\n" + "\n".join(held)
        )


def _flags(reviewed: set[int]) -> str:
    """Spell the reviewed processes as the preview and confirmation take them."""
    return "".join(f" --reviewed-pid {pid}" for pid in sorted(reviewed))


def _reviewed_preview(
    checkout: Checkout, clean: str
) -> tuple[str | None, str, set[int]]:
    """Preview, reviewing what may be, and return the token and command used."""
    reviewed: set[int] = set()
    held: list[str] = []
    for _ in range(ATTEMPTS):
        command = clean + _flags(reviewed)
        preview = checkout.succeed(command)
        if not preview["blockers"]:
            return preview["token"], command, reviewed
        assert preview["token"] is None, "a blocked preview must issue no token"
        held = _held(preview["blockers"], reviewed)
        if held:
            break
    _blocked(held or [f"still changing after {ATTEMPTS} previews: {reviewed}"])
    return None, clean + _flags(reviewed), reviewed


def _confirm(checkout: Checkout, command: str, reviewed: set[int]) -> str:
    """Run a confirmation, again while only departed processes block it.

    Returns the refusal's text, or an empty string when the task was removed.
    """
    for _ in range(ATTEMPTS):
        result = checkout.run(command)
        if result.returncode == 0:
            return ""
        reasons = _inspection_reasons(command, result)
        error = json.loads(result.stderr)["error"]
        if not reasons:
            return error
        held = _held(reasons, set(reviewed))
        if held:
            _blocked(held)
            return error
    _blocked([f"still changing after {ATTEMPTS} confirmations: {error}"])
    return error


def test_an_expired_handwritten_task_is_removed_only_with_its_token(
    checkout: Checkout,
) -> None:
    """A wrong or absent token keeps the task; the preview's token removes it.

    The user's systemd processes cannot be inspected, so they are passed as
    reviewed, to the preview and to every confirmation, as the skill says. A
    host where something else blocks issues no token. That is accepted unless
    ``REQUIRE_GIT_SCRATCH`` is set, as in CI, where removal must happen.
    """
    example = (
        manifest_example_text()
        .replace('retention = "recovery"', 'retention = "experiment"')
        .replace("2026-10-04T12:00:00Z", "2026-09-21T12:00:00Z")
    )
    task = _write_by_hand(checkout, "experiments", "old-probe", example)
    manifest = (task / "scratch.toml").read_text(encoding="utf-8")
    clean = _documented("clean", CATEGORY="experiments", TASK="old-probe")

    token, clean, reviewed = _reviewed_preview(checkout, clean)

    for wrong in ("0" * 64, ""):
        error = _confirm(checkout, f"{clean} --confirm {shlex.quote(wrong)}", reviewed)
        assert task.is_dir(), f"the token {wrong!r} must not remove the task"
        if token is not None:
            assert error == UNCONFIRMED or not _required(), (
                f"the token {wrong!r} must be the only reason for the refusal: {error}"
            )
    bare = checkout.run(f"{clean} --confirm")
    assert bare.returncode != 0, "--confirm without a token must fail"
    assert "requires an argument" in bare.stdout + bare.stderr, (
        "--confirm without a token must be refused as incomplete"
    )
    assert (task / "scratch.toml").read_text(encoding="utf-8") == manifest, (
        "refused removals must leave the task as it was"
    )

    if token is None:
        return
    error = _confirm(checkout, f"{clean} --confirm {shlex.quote(token)}", reviewed)
    if error:
        assert not _required(), f"the preview's token must remove the task: {error}"
        assert task.is_dir(), "a refused confirmation must keep the task"
        return
    assert not task.exists(), "the preview's token must remove the task"


@pytest.mark.parametrize(
    "cmdline",
    [
        b"systemd\0--user\0",
        b"/usr/lib/systemd/systemd\0--user\0",
        b"/lib/systemd/systemd\0--user\0",
        b"(sd-pam)\0",
        b"(sd-pam)\0\0\0",
    ],
)
def test_the_users_systemd_processes_are_reviewable(cmdline: bytes) -> None:
    """Both processes of a systemd login qualify, from any directory."""
    assert is_reviewable_process(1000, cmdline, 1000), f"{cmdline!r} must qualify"


@pytest.mark.parametrize(
    ("uid", "cmdline"),
    [
        (0, b"/usr/lib/systemd/systemd\0--user\0"),
        (1001, b"(sd-pam)\0"),
        (1000, b"sleep\0systemd\0--user\0"),
        (1000, b"sh\0-c\0systemd --user\0"),
        (1000, b"/usr/bin/not-systemd\0--user\0"),
        (1000, b"systemd-run\0--user\0"),
        (1000, b"systemd\0--user\0--deserialize=3\0"),
        (1000, b"systemd\0--system\0"),
        (1000, b"(sd-pam-helper)\0"),
        (1000, b""),
        (1000, None),
    ],
)
def test_other_processes_are_not_reviewable(uid: int, cmdline: bytes | None) -> None:
    """Another user's, a mere mention, a similar name or no name all block."""
    assert not is_reviewable_process(uid, cmdline, 1000), (
        f"uid {uid} with {cmdline!r} must not qualify"
    )
