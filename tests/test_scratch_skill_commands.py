"""Run the scratch skill's documented ``git scratch`` commands.

The commands come from ``SKILL.md`` and the handwritten manifest from
``references/layout.md``. They run in a temporary home, from a linked worktree
under a path with a space. The tests skip only when ``git scratch`` is not
installed, or where process inspection held a step; ``REQUIRE_GIT_SCRATCH=1``,
which CI sets, turns either into a failure.

``update --to``, ``migrate`` and ``clean`` depend on which processes this
machine lets the command inspect, so each may also refuse for that reason and
no other. Promotion, migration and removal pass ``--reviewed-pid`` for the
user's systemd processes alone, and must succeed where the command is
required. ``update --hours`` may be refused too,
but only with a command older than the one the layout contract calls current.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tomllib

from hypothesis import example, given, settings, strategies as st
import pytest

from scratch_skill_support import (
    Process,
    clean_environment,
    inline_commands,
    make_linked_worktree,
    manifest_example_text,
    review_processes,
    root_assignment,
    shell_commands,
)


UNINSPECTED = re.compile(r"Process inspection incomplete for PID [0-9]+")
DOCUMENTED = {"create", "update", "audit", "inventory", "migrate", "clean"}
#: How ``clean --confirm`` opens a refusal; reasons follow, separated by ``: ``.
UNCONFIRMED = "Blocked or changed candidate"
#: The same, when the recheck during removal finds the reason and restores.
WITHDRAWN = "Task changed during withdrawal"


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
    required : bool
        Whether ``REQUIRE_GIT_SCRATCH`` demands that nothing stays blocked.
    """

    main: Path
    linked: Path
    env: dict[str, str]
    current: bool
    required: bool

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

    def renew(self, command: str, reviewed: set[int]) -> list[str]:
        """Run a manifest-only update, which a current command cannot refuse.

        Parameters
        ----------
        command : str
            An ``update`` command without ``--to``.
        reviewed : set of int
            Processes passed as reviewed, which an older command may need.

        Returns
        -------
        list of str
            What held an older command; empty when the manifest was replaced.

        Raises
        ------
        AssertionError
            If a current command refuses, or an older one does so for another
            reason than process inspection.
        """
        if self.current:
            self.succeed(command)
            return []
        return _exercise(self, command, reviewed)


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
    required = os.environ.get("REQUIRE_GIT_SCRATCH") == "1"
    if shutil.which("git-scratch") is None:
        reason = "git scratch is not installed: no git-scratch on PATH"
        if required:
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
    if required:
        assert current, "the pinned git scratch must be current"
    return Checkout(main, linked, env, current, required)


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


#: How often to look again when a process that blocked a command has gone.
ATTEMPTS = 5


def _snapshot(directory: Path) -> dict[str, tuple[str, bytes]]:
    """Record each path below ``directory`` with its type and contents."""
    snapshot = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            entry = ("link", os.fsencode(os.readlink(path)))
        elif path.is_dir():
            entry = ("directory", b"")
        elif path.is_file():
            entry = ("file", path.read_bytes())
        else:
            entry = ("other", b"")
        snapshot[str(path.relative_to(directory))] = entry
    return snapshot


def _read_only[T](directory: Path, query: Callable[[], T]) -> T:
    """Run a query and require that it leaves ``directory`` as it was."""
    before = _snapshot(directory)
    assert before, f"{directory} must hold something for a query to change"
    result = query()
    assert _snapshot(directory) == before, f"a query must not change {directory}"
    return result


def _read_process(pid: int) -> Process | None:
    """Read one process from ``/proc``, or ``None`` if it has gone."""
    process = Path("/proc") / str(pid)
    try:
        uid = process.stat().st_uid
        state = (process / "stat").read_text().rpartition(")")[2].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return None
    try:
        cmdline = (process / "cmdline").read_bytes()
    except OSError:
        cmdline = None
    return Process(uid, state, cmdline)


def _flags(reviewed: set[int]) -> str:
    """Spell the reviewed processes as each command takes them."""
    return "".join(f" --reviewed-pid {pid}" for pid in sorted(reviewed))


def _obstacles(command: str, result: subprocess.CompletedProcess[str]) -> list[str]:
    """List what stopped a command: a refusal's reasons or a preview's blockers."""
    if result.returncode == 0:
        return json.loads(result.stdout).get("blockers", [])
    return _inspection_reasons(command, result)


def _retry_reviewed(
    run: Callable[[str], subprocess.CompletedProcess[str]],
    read: Callable[[int], Process | None],
    user: int,
    command: str,
    reviewed: set[int],
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run a command, reviewing what may be, until inspection stops nothing.

    The user's systemd processes cannot be inspected, so they are added to
    ``reviewed`` and passed to the command, as the skill says. It is run again
    while only processes that have gone stand in the way, and returns its last
    result with the reasons it is still blocked, if any.
    """
    blockers: list[str] = []
    for _ in range(ATTEMPTS):
        shown = command + _flags(reviewed)
        result = run(shown)
        blockers = _obstacles(shown, result)
        if not blockers:
            return result, []
        for blocker in blockers:
            assert UNINSPECTED.fullmatch(blocker), (
                f"only process inspection may block {shown}: {blockers}"
            )
        pids = [int(blocker.rsplit(" ", 1)[-1]) for blocker in blockers]
        added, held = review_processes(
            {pid: read(pid) for pid in pids}, user, frozenset(reviewed)
        )
        reviewed |= added
        if held:
            return result, held
    return result, [f"still changing after {ATTEMPTS} attempts: {blockers}"]


def _run_reviewed(
    checkout: Checkout, command: str, reviewed: set[int]
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run a reviewed command here; a required run must not stay blocked."""
    result, held = _retry_reviewed(
        checkout.run, _read_process, os.getuid(), command, reviewed
    )
    if held and checkout.required:
        pytest.fail(
            f"REQUIRE_GIT_SCRATCH is set but {command} is blocked:\n" + "\n".join(held)
        )
    return result, held


def _exercise(checkout: Checkout, command: str, reviewed: set[int]) -> list[str]:
    """Run a step that must succeed unless a process holds it, and say which."""
    result, held = _run_reviewed(checkout, command, reviewed)
    if not held:
        assert result.returncode == 0, f"{command} must succeed\n{result.stderr}"
    return held


def _skip_if_held(held: list[str]) -> None:
    """Report a test that could not exercise a step as skipped, not passed."""
    if held:
        reasons = "; ".join(dict.fromkeys(held))
        pytest.skip(f"process inspection held a step: {reasons}")


def _refusal_for(pid: int, command: str) -> subprocess.CompletedProcess[str]:
    """Stand in for a command refused over one uninspected process."""
    refusal = {
        "error": f"Process inspection incomplete for PID {pid}",
        "error_kind": "refusal",
    }
    return subprocess.CompletedProcess(command, 1, "", json.dumps(refusal))


def test_a_process_that_has_gone_leads_to_another_run() -> None:
    """Nothing is left to review, so the command is simply run again."""
    shown: list[str] = []

    def run(command: str) -> subprocess.CompletedProcess[str]:
        """Refuse the first run over one process, then succeed."""
        shown.append(command)
        if len(shown) == 1:
            return _refusal_for(7, command)
        return subprocess.CompletedProcess(command, 0, "{}", "")

    result, held = _retry_reviewed(run, lambda _: None, 1000, "probe", set())

    assert (result.returncode, held) == (0, []), "the second run must be accepted"
    assert shown == ["probe", "probe"], "it must run again, reviewing nothing"


def test_a_held_process_stops_at_once() -> None:
    """Another user's process cannot be reviewed away by trying again."""
    shown: list[str] = []

    def run(command: str) -> subprocess.CompletedProcess[str]:
        """Refuse every run over the same process."""
        shown.append(command)
        return _refusal_for(7, command)

    stranger = Process(1001, "S", b"(sd-pam)\0")
    _, held = _retry_reviewed(run, lambda _: stranger, 1000, "probe", set())

    assert shown == ["probe"], "a held process must end the attempts"
    assert held == ["PID 7: uid 1001, command '(sd-pam)'"], "it must be named"


def test_the_attempts_are_bounded() -> None:
    """A new departed process every time ends after ``ATTEMPTS`` runs."""
    shown: list[str] = []

    def run(command: str) -> subprocess.CompletedProcess[str]:
        """Refuse every run over a process not named before."""
        shown.append(command)
        return _refusal_for(len(shown), command)

    _, held = _retry_reviewed(run, lambda _: None, 1000, "probe", set())

    assert len(shown) == ATTEMPTS, "the command must not be run without limit"
    assert held[0].startswith(f"still changing after {ATTEMPTS} attempts"), (
        "an exhausted run must say why it stayed blocked"
    )


def _promotion() -> str:
    """Return the skill's one promotion command, which must name ``evidence``."""
    promotions = [line for line in shell_commands() if " --to " in line]
    assert len(promotions) == 1, "the skill must show one promotion command"
    words = shlex.split(promotions[0])
    assert words[words.index("--to") + 1] == "evidence", (
        "the documented promotion must be to evidence"
    )
    return promotions[0]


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

    promotion = _promotion()
    reviewed: set[int] = set()
    unexercised: list[str] = []
    promoted = False
    for command in (line for line in shell_commands() if line.startswith("git ")):
        if command == promotion:
            held = _exercise(checkout, command, reviewed)
            unexercised += held
            promoted = not held
        elif command.startswith("git scratch update "):
            unexercised += checkout.renew(command, reviewed)
        elif command.startswith("git scratch audit "):
            _read_only(checkout.sidecar, lambda: checkout.succeed(command))
        else:
            checkout.succeed(command)

    category, retention = (
        ("evidence", "evidence") if promoted else ("experiments", "experiment")
    )
    manifest = checkout.sidecar / category / "issue-42-probe" / "scratch.toml"
    assert manifest.is_file(), f"the probe must end up under {category}"
    recorded = tomllib.loads(manifest.read_text(encoding="utf-8"))
    assert recorded["retention"] == retention, "the manifest must match its place"
    assert recorded["purpose"] == "Reproduce issue 42", "the move must keep it"
    assert not Path(f"{checkout.linked}.scratch").exists(), (
        "no command may create a sidecar beside the linked worktree"
    )

    source = checkout.main.parent / "old notes"
    source.mkdir()
    (source / "note.txt").write_text("kept\n", encoding="utf-8")
    inventory = _documented("inventory", DIRECTORY=str(source))
    _read_only(source, lambda: checkout.succeed(inventory))
    migration = _documented(
        "migrate",
        CATEGORY="experiments",
        TASK="old-notes",
        SOURCE=str(source),
        TEXT="Keep old notes",
    )
    held = _exercise(checkout, migration, reviewed)
    unexercised += held
    migrated = not held
    assert source.exists() != migrated, "only a successful migrate moves SOURCE"
    if migrated:
        task = checkout.sidecar / "experiments" / "old-notes"
        kept = task / source.name / "note.txt"
        assert kept.read_text(encoding="utf-8") == "kept\n", (
            "the moved files must be in the task"
        )
        moved = tomllib.loads((task / "scratch.toml").read_text(encoding="utf-8"))
        assert (moved["retention"], moved["purpose"]) == (
            "experiment",
            "Keep old notes",
        ), "the moved task must have its manifest"

    clean = _documented("clean", CATEGORY="cache", TASK="issue-42-deps")
    preview = _read_only(checkout.sidecar, lambda: checkout.succeed(clean))
    _assert_only_unexpired_or_uninspected(preview)
    _skip_if_held(unexercised)


def test_a_handwritten_manifest_is_audited_renewed_and_previewed(
    checkout: Checkout,
) -> None:
    """The fallback manifest is one the command accepts once it is installed."""
    manifest_text = manifest_example_text().replace(
        "2026-10-04T12:00:00Z", "2999-01-01T00:00:00Z"
    )
    task = _write_by_hand(checkout, "recovery", "pr-123-rebase", manifest_text)
    before = tomllib.loads((task / "scratch.toml").read_text(encoding="utf-8"))

    report = _read_only(
        checkout.sidecar,
        lambda: checkout.succeed('git scratch audit --root "$root"'),
    )
    assert report["unclassified"] == [], "the handwritten task must be classified"
    assert [(item["category"], item["reason"]) for item in report["tasks"]] == [
        ("recovery", "unexpired")
    ], "audit must list the one handwritten recovery task as unexpired"

    held = checkout.renew(
        'git scratch update recovery pr-123-rebase --root "$root" --hours 72', set()
    )
    after = tomllib.loads((task / "scratch.toml").read_text(encoding="utf-8"))
    moved = after.pop("expires_at") != before.pop("expires_at")
    assert moved is (not held), "the expiry must change exactly when update succeeds"
    assert after == before, "renewal must leave the other fields alone"

    clean = _documented("clean", CATEGORY="recovery", TASK="pr-123-rebase")
    preview = _read_only(checkout.sidecar, lambda: checkout.succeed(clean))
    _assert_only_unexpired_or_uninspected(preview)
    _skip_if_held(held)


def _previewed_expired_task(
    checkout: Checkout,
) -> tuple[Path, str, str | None, set[int], list[str]]:
    """Write an expired experiment by hand and preview its removal.

    Returns the task, the documented command, the token issued, the processes
    passed as reviewed and what still held the preview.
    """
    manifest_text = (
        manifest_example_text()
        .replace('retention = "recovery"', 'retention = "experiment"')
        .replace("2026-10-04T12:00:00Z", "2026-09-21T12:00:00Z")
    )
    task = _write_by_hand(checkout, "experiments", "old-probe", manifest_text)
    clean = _documented("clean", CATEGORY="experiments", TASK="old-probe")

    reviewed: set[int] = set()
    result, held = _read_only(
        checkout.sidecar, lambda: _run_reviewed(checkout, clean, reviewed)
    )
    preview = json.loads(result.stdout)
    token = preview["token"]
    assert (token is None) is bool(preview["blockers"]), (
        "a token must be issued exactly when nothing blocks"
    )
    assert token is not None or held, "only a held preview may lack a token"
    return task, clean, token, reviewed, held


def test_an_expired_handwritten_task_is_removed_only_with_its_token(
    checkout: Checkout,
) -> None:
    """A wrong or absent token keeps the task; the preview's token removes it.

    The user's systemd processes cannot be inspected, so they are passed as
    reviewed, to the preview and to every confirmation, as the skill says. Where
    something else holds a step the test is skipped, after every step that can
    run; with ``REQUIRE_GIT_SCRATCH``, as in CI, it fails instead.
    """
    task, clean, token, reviewed, unexercised = _previewed_expired_task(checkout)
    manifest = (task / "scratch.toml").read_text(encoding="utf-8")

    for wrong in ("0" * 64, ""):
        confirm = f"{clean} --confirm {shlex.quote(wrong)}"
        result, held = _run_reviewed(checkout, confirm, set(reviewed))
        unexercised += held
        assert result.returncode == 1, f"the token {wrong!r} must be refused"
        assert task.is_dir(), f"the token {wrong!r} must not remove the task"
        if not held:
            error = json.loads(result.stderr)["error"]
            assert error == UNCONFIRMED, (
                f"the token {wrong!r} must be the only reason for the refusal: {error}"
            )
    bare = checkout.run(f"{clean}{_flags(reviewed)} --confirm")
    assert bare.returncode != 0, "--confirm without a token must fail"
    assert "requires an argument" in bare.stdout + bare.stderr, (
        "--confirm without a token must be refused as incomplete"
    )
    assert (task / "scratch.toml").read_text(encoding="utf-8") == manifest, (
        "refused removals must leave the task as it was"
    )

    if token is not None:
        confirm = f"{clean} --confirm {shlex.quote(token)}"
        held = _exercise(checkout, confirm, set(reviewed))
        unexercised += held
        if held:
            assert task.is_dir(), "a refused confirmation must keep the task"
        else:
            assert not task.exists(), "the preview's token must remove the task"
    _skip_if_held(unexercised)


def test_no_other_token_removes_the_task(checkout: Checkout) -> None:
    """Arbitrary text and near misses of the issued token are all refused."""
    task, clean, token, reviewed, unexercised = _previewed_expired_task(checkout)
    if token is None:
        _skip_if_held(unexercised)
    manifest = (task / "scratch.toml").read_bytes()
    changed = ("0" if token[0] != "0" else "1") + token[1:]
    near_misses = [token[:-1], changed, token.upper(), f" {token}", f"{token} "]

    @settings(max_examples=10, deadline=None, database=None)
    @given(
        wrong=st.text(
            st.characters(exclude_characters="\0", exclude_categories=["Cs"]),
            max_size=80,
        ).filter(lambda text: text != token)
    )
    def refused(wrong: str) -> None:
        """Require one token to be refused and to change nothing."""
        # The ``=`` form keeps a value that starts with ``-`` a value.
        command = f"{clean} --confirm={shlex.quote(wrong)}"
        result, held = _run_reviewed(checkout, command, set(reviewed))
        unexercised.extend(held)
        assert result.returncode == 1, f"the token {wrong!r} must be refused"
        assert task.is_dir(), f"the token {wrong!r} must not remove the task"
        assert (task / "scratch.toml").read_bytes() == manifest, (
            f"the token {wrong!r} must leave the manifest as it was"
        )

    for near_miss in near_misses:
        assert near_miss != token, "a near miss must differ from the issued token"
        refused = example(wrong=near_miss)(refused)
    refused()
    _skip_if_held(unexercised)
