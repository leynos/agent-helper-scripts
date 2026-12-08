"""Run the Weave skill's documented review commands against real repositories.

The `changed_lines` helper and the gated-rebase procedure are extracted from
`SKILL.md`, so the tests exercise exactly what an operator would paste. Every
command runs from a minimal environment, as on a CI runner, so a documented
step cannot lean on state that only the author's shell provides.
"""

from __future__ import annotations

import dataclasses
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

GIT = shutil.which("git")
BASH = shutil.which("bash")
SKILL_PATH = (
    Path(__file__).resolve().parents[1] / "skills" / "weave-git-merge" / "SKILL.md"
)
REVIEW_STOP = "review stop:"
# A two- or three-commit fixture needs one start and a few continuations; the
# bound makes a procedure that never finishes fail fast instead of looping.
MAX_PROCEDURE_STEPS = 8

if GIT is None or BASH is None:  # pragma: no cover - repository prerequisites.
    raise RuntimeError("git and bash are required to run the review-command tests")


def documented_helper() -> str:
    """Extract the `changed_lines` function definition from the skill."""
    text = SKILL_PATH.read_text(encoding="utf-8")
    match = re.search(r"^changed_lines\(\) \{\n.*?^\}\n", text, re.M | re.S)
    assert match, "the skill must define the changed_lines helper in a bash block"
    return match.group(0)


def documented_block(marker: str) -> str:
    """Return the one bash block anywhere in the skill that contains `marker`."""
    text = SKILL_PATH.read_text(encoding="utf-8")
    blocks = [b for b in re.findall(r"```bash\n(.*?)```", text, re.S) if marker in b]
    assert len(blocks) == 1, f"the skill must have one block containing {marker!r}"
    return blocks[0]


def _gated_rebase_block(marker: str) -> str:
    """Return the one gated-rebase code block that contains `marker`."""
    text = SKILL_PATH.read_text(encoding="utf-8")
    section = text.partition("### Gate a rebase before the branch moves")[2]
    section = section.partition("\n## ")[0]
    blocks = [b for b in re.findall(r"```bash\n(.*?)```", section, re.S) if marker in b]
    assert len(blocks) == 1, f"the procedure must have one block containing {marker!r}"
    return blocks[0]


def minimal_env() -> dict[str, str]:
    """Return a minimal environment, as on a CI runner, free of Git configuration.

    Starting from nothing but `PATH` and `HOME` keeps an exported shell
    function, or any other ambient state, from satisfying a documented step
    that should be self-contained.
    """
    return {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", os.devnull),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }


def git(repository: Path, *args: str) -> str:
    """Run Git in `repository` and return its standard output."""
    return subprocess.run(  # noqa: S603 - absolute executable, controlled arguments.
        [GIT, *args],
        cwd=repository,
        env=minimal_env(),
        text=True,
        capture_output=True,
        check=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
    ).stdout.strip()


def commit(repository: Path, message: str) -> str:
    """Commit everything and return the new commit id."""
    git(repository, "add", "-A")
    git(repository, "commit", "-q", "-m", message)
    return git(repository, "rev-parse", "HEAD")


def init_repository(root: Path) -> Path:
    """Create a repository at `root` with two files and a base commit."""
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "a.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (root / "b.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    commit(root, "base")
    return root


def run_bash(
    repository: Path, script: str, env: dict[str, str], *args: str
) -> subprocess.CompletedProcess[str]:
    """Run `script` with Bash in `repository`, bounded by a timeout."""
    return subprocess.run(  # noqa: S603 - fixed interpreter, documented script.
        [BASH, "-c", script, "bash", *args],
        cwd=repository,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )


def changed_lines(repository: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the documented helper with `args` inside `repository`."""
    script = f'set -u\n{documented_helper()}\nchanged_lines "$@"\n'
    return run_bash(repository, script, minimal_env(), *args)


def _function_free_bash(directory: Path) -> Path:
    """Write a `bash` shim that drops exported shell functions; return its directory.

    Git runs each `--exec` step through `/bin/sh`. Where that is dash, as on
    Debian and Ubuntu runners, the `BASH_FUNC_*` variables `export -f` creates
    are discarded, so a `bash` started by the step sees no caller function.
    Where `/bin/sh` is bash they survive, which hid the defect locally. Putting
    this shim first on `PATH` reproduces the dash behaviour on every host.
    """
    shim_directory = directory / "function-free-bin"
    shim_directory.mkdir(exist_ok=True)
    shim = shim_directory / "bash"
    shim.write_text(
        f"#!{sys.executable} -I\n"
        "import os, sys\n"
        "env = {k: v for k, v in os.environ.items() if not k.startswith('BASH_FUNC_')}\n"
        f"os.execve({BASH!r}, ['bash', *sys.argv[1:]], env)\n",
        encoding="utf-8",
    )
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    return shim_directory


@dataclasses.dataclass(frozen=True)
class GatedRebaseRun:
    """The outcome of driving the documented gated rebase to its end."""

    steps: tuple[subprocess.CompletedProcess[str], ...]
    finish: subprocess.CompletedProcess[str]

    @property
    def stop_messages(self) -> tuple[str, ...]:
        """Return the standard error of every rebase invocation, in order."""
        return tuple(step.stderr for step in self.steps)

    @property
    def review_stop_messages(self) -> tuple[str, ...]:
        """Return the standard error of the invocations that ended at a review stop."""
        return tuple(m for m in self.stop_messages if REVIEW_STOP in m)

    @property
    def review_stops(self) -> int:
        """Count the rebase invocations that ended at a review stop."""
        return len(self.review_stop_messages)


def _rebase_in_progress(repository: Path) -> bool:
    """Report whether a merge-backend rebase is still in progress."""
    return (repository / ".git" / "rebase-merge").exists()


def run_gated_rebase(
    repository: Path,
    gate: str,
    inputs: dict[str, str],
    *,
    continue_past_gate_failures: bool = False,
    tmpdir: Path | None = None,
    recovery: str | None = None,
) -> GatedRebaseRun:
    """Drive the documented gated rebase as an operator would, then finish it.

    The start block runs once. While the rebase is in progress, the documented
    continuation runs after each review stop, and, only when
    `continue_past_gate_failures` is set, after a gate failure too, which models
    an operator who ignores the procedure. The finish block then runs whatever
    state the rebase is in, so its own refusals are exercised. `tmpdir`, when
    given, replaces the temporary directory, so a path needing quoting is tried.
    `recovery`, when given, is the operator's bash run at a gate failure, with
    the procedure's variables restored, before the rebase continues.
    """
    state = repository.parent / "procedure-state.sh"
    env = (
        minimal_env()
        | {
            "GATE": gate,
            "GIT_EDITOR": "true",
            "STATE": str(state),
            "TMPDIR": str(tmpdir or repository.parent),
        }
        | inputs
    )
    env["PATH"] = f"{_function_free_bash(repository.parent)}{os.pathsep}{env['PATH']}"
    start = (
        f"{documented_helper()}\n{_gated_rebase_block('--detach')}\n"
        'declare -p BRANCH OLD_HEAD LEDGER REPLAY_STEP > "$STATE"\n'
    )
    resume = 'source "$STATE"\n'
    steps = [run_bash(repository, start, env)]
    while _rebase_in_progress(repository) and len(steps) < MAX_PROCEDURE_STEPS:
        if REVIEW_STOP not in steps[-1].stderr and recovery is not None:
            steps.append(run_bash(repository, resume + recovery, env))
            continue
        if REVIEW_STOP not in steps[-1].stderr and not continue_past_gate_failures:
            break
        continuation = _gated_rebase_block("# At a review stop")
        steps.append(run_bash(repository, resume + continuation, env))
    finish = run_bash(repository, resume + _gated_rebase_block("git update-ref"), env)
    return GatedRebaseRun(steps=tuple(steps), finish=finish)
