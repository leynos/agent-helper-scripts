"""Contracts of the installed ``scrutineer-*`` scripts.

The behavioural suites (`tests/test_scrutineer_*.py`) exercise the monitoring
procedures. This module covers the surface around them: option handling, exit
statuses, running from an installed copy, stopping children on a signal, and
the agreement between the manifest, the instructions and `agents/scripts`.

Every run uses a temporary home and a fake ``gh``; nothing reaches GitHub.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import time
import typing as typ
from pathlib import Path

import pytest
import yaml
from scrutineer_diagnostics import outcome
from scrutineer_command_scan import commands_required_by, commands_run_by
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from subagent_manifest import load_subagent_entry

sys.path.insert(0, str(SCRIPTS_DIR.parents[1] / "scripts"))

# E402: the import can only follow the insertion of scripts/ into sys.path.
from agent_install.manifest import RESERVED_SCRIPT_NAMES  # noqa: E402

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)

BASH = shutil.which("bash")
MANIFEST_PATH = SCRIPTS_DIR.parent / "subagents.yml"
MANIFEST_SCRIPTS: list[dict[str, str]] = yaml.safe_load(
    MANIFEST_PATH.read_text(encoding="utf-8")
)["agent_tools_subagent_scripts"]
LIBRARIES = sorted(
    entry["name"] for entry in MANIFEST_SCRIPTS if entry.get("kind") == "library"
)
EXECUTABLES = sorted(
    entry["name"]
    for entry in MANIFEST_SCRIPTS
    if entry.get("kind", "executable") == "executable"
)

#: A complete, valid set of options for each script; BUNDLE is substituted.
_IDENTITY = ["--repo", "octo/example", "--bundle-dir", "BUNDLE"]
_STATE = [*_IDENTITY, "--state-dir", "BUNDLE"]
_WAIT = [
    *_STATE,
    "--pr",
    "124",
    "--deadline",
    "4102444800",
    "--expected-head",
    "head1",
    "--expected-base",
    "base1",
]
_ATTEMPT = [*_STATE, "--run-id", "7", "--attempt", "1"]
VALID_OPTIONS: dict[str, list[str]] = {
    "scrutineer-failed-log": _ATTEMPT,
    "scrutineer-recheck-attempt": _ATTEMPT,
    "scrutineer-resolve-commit-runs": [*_STATE, "--expected-sha", "head1"],
    "scrutineer-resolve-pr-runs": [*_STATE, "--pr", "124"],
    "scrutineer-review-threads": [*_IDENTITY, "--pr", "124"],
    "scrutineer-snapshot-attempt": _ATTEMPT,
    "scrutineer-status-wait": _WAIT,
    "scrutineer-stream-wait": _WAIT,
    "scrutineer-verify-run": [*_STATE, "--run-id", "7", "--expected-sha", "head1"],
    "scrutineer-vk-watch": [
        "--pr-url",
        "https://github.com/octo/example/pull/124",
        "--expected-head",
        "head1",
        "--expected-base",
        "0" * 40,
        "--bundle-dir",
        "BUNDLE",
        "--deadline",
        "4102444800",
    ],
    "scrutineer-watch-run": [*_STATE, "--run-id", "7", "--deadline", "4102444800"],
}


def _fake_gh(bin_dir: Path, body: str) -> None:
    """Write a fake ``gh`` that records each call and then runs ``body``."""
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "gh"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\n\' "$*" >> "$FAKE_DIR/invocations.log"\n'
        + textwrap.dedent(body),
        encoding="utf-8",
    )
    fake.chmod(0o755)


def _environment(tmp_path: Path, path: str | None = None) -> dict[str, str]:
    """Return an isolated environment whose ``gh`` is the fake."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    bin_dir = tmp_path / "bin"
    if not (bin_dir / "gh").exists():
        _fake_gh(bin_dir, "exit 0\n")
    return {
        "HOME": str(home),
        "PATH": path or f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_DIR": str(tmp_path),
    }


def _bundle(tmp_path: Path) -> Path:
    """Create and return the evidence bundle."""
    bundle = tmp_path / "bundle"
    bundle.mkdir(exist_ok=True)
    return bundle


def _arguments(name: str, bundle: Path) -> list[str]:
    """Return the valid options for ``name`` against ``bundle``."""
    return [str(bundle) if word == "BUNDLE" else word for word in VALID_OPTIONS[name]]


def _run(
    script: Path,
    arguments: typ.Sequence[str],
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    """Run one script with captured output."""
    return subprocess.run(  # noqa: S603 - fixed test arguments.
        [str(script), *arguments],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )


def _calls(tmp_path: Path) -> list[str]:
    """Return the recorded ``gh`` invocations."""
    log = tmp_path / "invocations.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


# -- manifest, instructions and files ---------------------------------------- #


def test_every_executable_has_a_valid_option_set_here() -> None:
    """A new script must join the option and exit-status tests."""
    assert sorted(VALID_OPTIONS) == EXECUTABLES, (
        f"VALID_OPTIONS must list every executable: {sorted(VALID_OPTIONS)!r}"
    )


def test_the_manifest_declares_exactly_the_shipped_scripts() -> None:
    """Every declared script exists and every shipped script is declared."""
    shipped = sorted(path.name for path in SCRIPTS_DIR.iterdir())

    assert sorted(LIBRARIES + EXECUTABLES) == shipped, (
        "the manifest must declare exactly the shipped scripts, no more and no fewer"
    )


def test_the_manifest_declares_no_reserved_script_name() -> None:
    """A reserved name would stop the role from provisioning the host."""
    declared = {entry["name"] for entry in MANIFEST_SCRIPTS}

    assert sorted(declared & RESERVED_SCRIPT_NAMES) == [], (
        "the manifest must not declare a reserved script name: "
        f"{sorted(declared & RESERVED_SCRIPT_NAMES)!r}"
    )


@pytest.mark.parametrize("name", EXECUTABLES)
def test_executables_are_executable_bash_scripts(name: str) -> None:
    """An executable has a Bash shebang and the executable bit."""
    script = SCRIPTS_DIR / name

    assert script.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash\n"), (
        f"{name} must start with the Bash shebang"
    )
    assert os.access(script, os.X_OK), f"{name} must be executable"
    assert "\nset -euo pipefail\n" in script.read_text(encoding="utf-8"), (
        f"{name} must set -euo pipefail"
    )


@pytest.mark.parametrize("name", LIBRARIES)
def test_libraries_are_sourced_not_run(name: str) -> None:
    """A library has no shebang and sets no shell options."""
    text = (SCRIPTS_DIR / name).read_text(encoding="utf-8")

    assert not text.startswith("#!"), (
        f"{name} is sourced, so it must have no shebang line"
    )
    assert not re.search(r"^set -", text, re.MULTILINE), (
        f"{name} is sourced, so it must not set shell options"
    )


def test_the_instructions_name_only_declared_scripts_and_all_executables() -> None:
    """A script the agent is told to run must be declared and shipped."""
    instructions = str(load_subagent_entry("scrutineer")["instructions"])
    named = set(re.findall(r"\bscrutineer-[a-z][a-z-]*[a-z]", instructions))

    assert named <= set(LIBRARIES + EXECUTABLES), named
    assert set(EXECUTABLES) <= named, set(EXECUTABLES) - named


def test_the_instructions_carry_no_multi_line_shell() -> None:
    """Procedures live in scripts, not in the agent's instructions."""
    instructions = str(load_subagent_entry("scrutineer")["instructions"])

    fences = re.findall(r"^\s*```(\S+)", instructions, re.MULTILINE)
    assert fences == [], f"no fenced code may remain, found {fences}"
    continued = [line for line in instructions.splitlines() if line.endswith("\\")]
    assert continued == [], continued
    prose = re.sub(r"^ *```\n.*?^ *```\n", "", instructions, flags=re.M | re.S)
    for span in re.findall(r"`([^`]+)`", prose):
        if "\n" in span:
            assert not re.search(r"[;|&$]", span), f"shell split over lines: {span!r}"


def test_the_instructions_handle_a_missing_script() -> None:
    """A host without the scripts must not get an improvised procedure."""
    instructions = " ".join(
        str(load_subagent_entry("scrutineer")["instructions"]).split()
    )

    for required in (
        "`infrastructure-error`",
        "name the missing script",
        "`install-sub-agents`",
        "do not improvise the procedure",
    ):
        assert required in instructions, required


def _accepted_options(name: str) -> set[str]:
    """Return the option names one script hands to the parser."""
    text = (SCRIPTS_DIR / name).read_text(encoding="utf-8")
    found = re.search(r'^scrutineer_parse_options "([^"]+)"', text, re.MULTILINE)
    assert found, name
    return set(found[1].split())


def test_the_common_options_are_the_ones_the_scripts_accept() -> None:
    """What the instructions say every script takes, every such script takes."""
    instructions = " ".join(
        str(load_subagent_entry("scrutineer")["instructions"]).split()
    )
    sentences = re.findall(
        r"Every script(?: except ([^.]*?))? takes `--([a-z-]+)", instructions
    )

    assert {option for _, option in sentences} == {"bundle-dir", "repo", "state-dir"}, (
        "the common-option sentences must name exactly bundle-dir, repo and state-dir"
    )
    for excepted, option in sentences:
        named = set(re.findall(r"scrutineer-[a-z-]+[a-z]", excepted))
        lacking = {
            name for name in EXECUTABLES if option not in _accepted_options(name)
        }
        assert lacking == named, option


# -- options and exit statuses ----------------------------------------------- #


@pytest.mark.parametrize("name", EXECUTABLES)
def test_help_lists_every_option_and_exit_status(tmp_path: Path, name: str) -> None:
    """``--help`` succeeds, documents the options and requests nothing."""
    completed = _run(SCRIPTS_DIR / name, ["--help"], _environment(tmp_path))

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert completed.stdout.startswith(f"Usage: {name} "), outcome(
        tmp_path,
        completed,
        f"--help must print a usage line for {name}: {completed.stdout}",
    )
    assert "Exit status:" in completed.stdout, outcome(
        tmp_path,
        completed,
        f"--help must document the exit statuses for {name}: {completed.stdout}",
    )
    for option in VALID_OPTIONS[name][::2]:
        assert f"  {option} " in completed.stdout, outcome(
            tmp_path,
            completed,
            option,
        )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        completed,
        f"--help must not call the doubled gh for {name}",
    )


@pytest.mark.parametrize("name", EXECUTABLES)
def test_each_required_option_is_required(tmp_path: Path, name: str) -> None:
    """Dropping any one option of the minimal set is a usage error."""
    arguments = _arguments(name, _bundle(tmp_path))

    for index in range(0, len(arguments), 2):
        fewer = arguments[:index] + arguments[index + 2 :]
        completed = _run(SCRIPTS_DIR / name, fewer, _environment(tmp_path))

        assert completed.returncode == 2, outcome(
            tmp_path,
            completed,
            (arguments[index], completed.stderr),
        )
        assert f"{arguments[index]} is required" in completed.stderr, outcome(
            tmp_path,
            completed,
            f"dropping {arguments[index]} must be reported as required: "
            f"{completed.stderr}",
        )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        completed,
        f"a missing required option must stop {name} before any gh call",
    )


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--bogus", "1"], "unknown option: --bogus"),
        (["stray"], "unexpected argument: stray"),
        (["--repo"], "--repo needs a value"),
        (["--repo", "not-a-repository"], "--repo must be [HOST/]OWNER/REPO"),
        (["--pr", "12a"], "--pr must be a whole number"),
        (["--deadline", "soon"], "--deadline must be a whole number"),
        (["--expected-head", "a b"], "--expected-head must not contain spaces"),
        (["--bundle-dir", "/nonexistent/bundle"], "--bundle-dir is not a directory"),
    ],
)
def test_invalid_options_are_usage_errors(
    tmp_path: Path,
    extra: list[str],
    message: str,
) -> None:
    """A bad option stops the script with status 2 before any request."""
    arguments = _arguments("scrutineer-stream-wait", _bundle(tmp_path)) + extra
    completed = _run(
        SCRIPTS_DIR / "scrutineer-stream-wait", arguments, _environment(tmp_path)
    )

    assert completed.returncode == 2, outcome(tmp_path, completed)
    assert message in completed.stderr, outcome(
        tmp_path,
        completed,
        f"the usage error must name {message!r}: {completed.stderr}",
    )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        completed,
        "an invalid option must stop the script before any gh call",
    )


@pytest.mark.parametrize(
    "name", ["scrutineer-verify-run", "scrutineer-recheck-attempt"]
)
def test_a_pr_scoped_step_needs_the_expected_base(tmp_path: Path, name: str) -> None:
    """``--pr`` without the assigned identity is a usage error."""
    arguments = [*_arguments(name, _bundle(tmp_path)), "--pr", "124"]
    completed = _run(SCRIPTS_DIR / name, arguments, _environment(tmp_path))

    assert completed.returncode == 2, outcome(tmp_path, completed)
    assert "is required" in completed.stderr, outcome(
        tmp_path,
        completed,
        "a PR-scoped step without its expected base must be refused as required: "
        f"{completed.stderr}",
    )


def test_the_environment_cannot_supply_an_input(tmp_path: Path) -> None:
    """Inputs come from options only, not from variables of the caller."""
    environment = _environment(tmp_path) | {"repo": "octo/example"}
    arguments = _arguments("scrutineer-resolve-pr-runs", _bundle(tmp_path))[2:]
    completed = _run(SCRIPTS_DIR / "scrutineer-resolve-pr-runs", arguments, environment)

    assert completed.returncode == 2, outcome(tmp_path, completed)
    assert "--repo is required" in completed.stderr, outcome(
        tmp_path,
        completed,
        f"--repo must come from an option, not the environment: {completed.stderr}",
    )


@pytest.mark.parametrize("name", EXECUTABLES)
def test_a_missing_library_is_status_three(tmp_path: Path, name: str) -> None:
    """A script without its library names it and the install command."""
    lonely = tmp_path / "lonely"
    lonely.mkdir()
    shutil.copy2(SCRIPTS_DIR / name, lonely / name)
    completed = _run(lonely / name, ["--help"], _environment(tmp_path))

    assert completed.returncode == 3, outcome(tmp_path, completed)
    assert "scrutineer-common" in completed.stderr, outcome(
        tmp_path,
        completed,
        f"a script without its library must name scrutineer-common: {completed.stderr}",
    )
    assert "install-sub-agents" in completed.stderr, outcome(
        tmp_path,
        completed,
        "a script without its library must name the install command: "
        f"{completed.stderr}",
    )


def _sourced(name: str) -> list[str]:
    """Return the libraries one script sources."""
    text = (SCRIPTS_DIR / name).read_text(encoding="utf-8")
    return re.findall(r'^\. "\$script_dir/(scrutineer-[a-z-]+)"$', text, re.MULTILINE)


@pytest.mark.parametrize(
    ("name", "library"),
    [(name, library) for name in EXECUTABLES for library in _sourced(name)],
)
def test_each_sourced_library_is_checked_for(
    tmp_path: Path, name: str, library: str
) -> None:
    """Any one missing library stops the script with status 3 and its name."""
    installed = _install(tmp_path)
    (installed / library).unlink()

    completed = _run(installed / name, ["--help"], _environment(tmp_path))

    assert completed.returncode == 3, outcome(tmp_path, completed)
    assert f"missing library {installed / library};" in completed.stderr, outcome(
        tmp_path,
        completed,
        f"a missing {library} must be named with its path: {completed.stderr}",
    )


def test_a_missing_command_is_status_three(tmp_path: Path) -> None:
    """A host without ``gh`` gets a named prerequisite, not a verdict."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for tool in ("bash", "env", "dirname", "jq", "timeout"):
        found = shutil.which(tool)
        assert found, outcome(
            tmp_path,
            None,
            tool,
        )
        (tools / tool).symlink_to(found)
    completed = _run(
        SCRIPTS_DIR / "scrutineer-resolve-pr-runs",
        _arguments("scrutineer-resolve-pr-runs", _bundle(tmp_path)),
        _environment(tmp_path, path=str(tools)),
    )

    assert completed.returncode == 3, outcome(tmp_path, completed)
    assert "required command not found: gh" in completed.stderr, outcome(
        tmp_path,
        completed,
        f"a host without gh must name gh as a missing command: {completed.stderr}",
    )


# -- installed copies -------------------------------------------------------- #


def _install(tmp_path: Path) -> Path:
    """Copy the declared scripts as the installer does and return the bin."""
    destination = tmp_path / "home" / ".local" / "bin"
    destination.mkdir(parents=True)
    for name in LIBRARIES + EXECUTABLES:
        shutil.copyfile(SCRIPTS_DIR / name, destination / name)
        (destination / name).chmod(0o644 if name in LIBRARIES else 0o755)
    return destination


def test_an_installed_copy_finds_its_libraries_on_the_path(tmp_path: Path) -> None:
    """A script run by name from ``~/.local/bin`` sources its neighbours."""
    installed = _install(tmp_path)
    bundle = _bundle(tmp_path)
    _fake_gh(
        tmp_path / "bin",
        """\
        printf '[{"databaseId": 7}]\\n'
        """,
    )
    environment = _environment(tmp_path)
    environment["PATH"] = f"{installed}:{environment['PATH']}"
    completed = subprocess.run(  # noqa: S603 - fixed test arguments.
        [
            BASH,
            "-c",
            'scrutineer-resolve-commit-runs "$@"',
            "bash",
            *_arguments("scrutineer-resolve-commit-runs", bundle),
        ],
        cwd=tmp_path,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert completed.stdout == "resolution=done\n", outcome(
        tmp_path,
        completed,
        f"an installed copy must resolve its libraries and finish: {completed.stdout}",
    )
    assert (bundle / "candidate-runs.txt").read_text() == "7\n", outcome(
        tmp_path,
        completed,
        "an installed copy must write candidate run 7 to candidate-runs.txt",
    )


@pytest.mark.parametrize("name", EXECUTABLES)
def test_an_installed_copy_shows_help(tmp_path: Path, name: str) -> None:
    """Every installed script loads its libraries."""
    installed = _install(tmp_path)
    completed = _run(installed / name, ["--help"], _environment(tmp_path))

    assert completed.returncode == 0, outcome(tmp_path, completed)


# -- children and signals ---------------------------------------------------- #


def _wait_for(path: Path) -> str:
    """Wait until ``path`` has content and return it."""
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if path.exists() and path.read_text().strip():
            return path.read_text().strip()
        time.sleep(0.05)
    pytest.fail(f"{path.name} never appeared")


def _alive(pid: int) -> bool:
    """Report whether a process still exists and is not a zombie."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return False
    return state != "Z"


_HANGING_VK = """\
#!/usr/bin/env bash
printf '%s\\n' "$$" > "$FAKE_DIR/child.pid"
exec sleep 40
"""

#: The long-running call records its own process ID and then stays there.
_HANG = """\
case "$1 $2" in
  "event listen" | "run watch" | "api graphql")
    printf '%s\\n' "$$" > "$FAKE_DIR/child.pid"
    exec sleep 40
    ;;
  "pr view")
    case "$*" in
      *"--jq .url"*) printf 'https://github.com/octo/example/pull/124\\n' ;;
      *) printf '{"headRefOid":"head1","baseRefOid":"base1","statusCheckRollup":[]}\\n' ;;
    esac
    ;;
esac
"""


@pytest.mark.parametrize(
    ("name", "signum", "status"),
    [
        ("scrutineer-stream-wait", signal.SIGTERM, 143),
        ("scrutineer-stream-wait", signal.SIGHUP, 129),
        ("scrutineer-watch-run", signal.SIGTERM, 143),
        ("scrutineer-watch-run", signal.SIGINT, 130),
        ("scrutineer-vk-watch", signal.SIGTERM, 143),
        ("scrutineer-vk-watch", signal.SIGINT, 130),
        ("scrutineer-review-threads", signal.SIGTERM, 143),
        ("scrutineer-review-threads", signal.SIGINT, 130),
    ],
)
def test_a_signal_stops_and_joins_the_child(
    tmp_path: Path,
    name: str,
    signum: signal.Signals,
    status: int,
) -> None:
    """No listener or watcher survives a script that is told to stop."""
    bundle = _bundle(tmp_path)
    _fake_gh(tmp_path / "bin", _HANG)
    vk = tmp_path / "bin" / "vk"
    vk.write_text(_HANGING_VK, encoding="utf-8")
    vk.chmod(0o755)
    with subprocess.Popen(  # noqa: S603 - fixed test arguments.
        [str(SCRIPTS_DIR / name), *_arguments(name, bundle)],
        env=_environment(tmp_path),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        child = int(_wait_for(tmp_path / "child.pid"))
        started = time.monotonic()
        process.send_signal(signum)
        assert process.wait(timeout=20) == status, outcome(
            tmp_path,
            None,
            f"{name} must exit with status {status} when it is signalled",
        )

    assert time.monotonic() - started < 15, outcome(
        tmp_path,
        None,
        f"{name} must stop within 15 seconds of the signal",
    )
    assert not _alive(child), outcome(
        tmp_path,
        None,
        f"{name} left its child running",
    )


def test_a_signal_interrupts_a_status_wait_backoff(tmp_path: Path) -> None:
    """A long back-off sleep ends with the script, not after it."""
    bundle = _bundle(tmp_path)
    (bundle / "status-check.backoff").write_text(str(int(time.time()) + 600))
    with subprocess.Popen(  # noqa: S603 - fixed test arguments.
        [
            str(SCRIPTS_DIR / "scrutineer-status-wait"),
            *_arguments("scrutineer-status-wait", bundle),
        ],
        env=_environment(tmp_path),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        _wait_for(bundle / "status-check.deferred")
        time.sleep(0.5)
        children = Path(f"/proc/{process.pid}/task/{process.pid}/children")
        sleepers = [int(pid) for pid in children.read_text().split()]
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 143, outcome(
            tmp_path,
            None,
            "a SIGTERM during a status back-off must end the script with status 143",
        )

    assert sleepers, outcome(
        tmp_path,
        None,
        "the wait must have been sleeping",
    )
    assert not any(_alive(pid) for pid in sleepers), outcome(
        tmp_path,
        None,
        "a signal must end the back-off sleep with its script: no sleeper may survive",
    )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        None,
        "a signal during the status back-off must make no gh call",
    )


# -- review threads ---------------------------------------------------------- #


def _comment(identifier: int) -> str:
    """Return one review comment node."""
    return f'{{"databaseId":{identifier},"body":"note {identifier}"}}'


def _thread(name: str, resolved: str, comment: int, cursor: str) -> str:
    """Return one thread node; a cursor means more comments follow."""
    more = "true" if cursor else "false"
    return (
        f'{{"id":"{name}","isResolved":{resolved},"path":"a.py","line":null,'
        f'"originalLine":3,"comments":{{"nodes":[{_comment(comment)}],'
        f'"pageInfo":{{"hasNextPage":{more},"endCursor":"{cursor}"}}}}}}'
    )


def _threads_page(threads: str, cursor: str) -> str:
    """Return one outer page of review threads."""
    more = "true" if cursor else "false"
    return (
        '{"data":{"repository":{"pullRequest":{"reviewThreads":{'
        f'"nodes":[{threads}],'
        f'"pageInfo":{{"hasNextPage":{more},"endCursor":"{cursor}"}}}}}}}}}}}}'
    )


def _comments_page(comment: int, cursor: str) -> str:
    """Return one follow-up page of a thread's comments."""
    more = "true" if cursor else "false"
    return (
        f'{{"data":{{"node":{{"comments":{{"nodes":[{_comment(comment)}],'
        f'"pageInfo":{{"hasNextPage":{more},"endCursor":"{cursor}"}}}}}}}}}}'
    )


def _review_threads(
    tmp_path: Path,
    pages: dict[str, str],
    failure: str = "",
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the collector against canned pages keyed by the cursor asked for."""
    for key, page in pages.items():
        (tmp_path / f"page-{key}.json").write_text(page + "\n")
    _fake_gh(
        tmp_path / "bin",
        failure
        + textwrap.dedent(
            """\
            key=first
            for word in "$@"; do
              case "$word" in
                threadCursor=* | commentsCursor=*) key=${word#*=} ;;
              esac
            done
            cat "$FAKE_DIR/page-$key.json"
            """
        ),
    )
    bundle = _bundle(tmp_path)
    completed = _run(
        SCRIPTS_DIR / "scrutineer-review-threads",
        _arguments("scrutineer-review-threads", bundle),
        _environment(tmp_path),
    )
    return completed, bundle


def _call_dir(bundle: Path) -> Path:
    """Return the directory of the latest collection."""
    return Path((bundle / "review-threads-latest").read_text().strip())


def test_review_threads_page_each_connection_with_its_own_cursor(
    tmp_path: Path,
) -> None:
    """Outer and nested pages are followed, and resolved threads dropped."""
    completed, bundle = _review_threads(
        tmp_path,
        {
            "first": _threads_page(
                _thread("T1", "false", 1, "C1") + "," + _thread("T2", "true", 2, "C9"),
                "OUTER1",
            ),
            "OUTER1": _threads_page(_thread("T3", "false", 3, ""), ""),
            "C1": _comments_page(11, "C2"),
            "C2": _comments_page(12, ""),
        },
    )

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert "collection=complete\nunresolved=2\n" in completed.stdout, outcome(
        tmp_path,
        completed,
        "two unresolved threads must report collection=complete and unresolved=2: "
        f"{completed.stdout}",
    )
    threads = yaml.safe_load(
        (_call_dir(bundle) / "unresolved-threads.json").read_text()
    )
    assert [thread["id"] for thread in threads] == ["T1", "T3"], outcome(
        tmp_path,
        completed,
        "a resolved thread must be dropped and the unresolved threads kept in order",
    )
    assert [c["databaseId"] for c in threads[0]["comments"]["nodes"]] == [1, 11, 12], (
        outcome(
            tmp_path,
            completed,
            "a thread must gather its comments from every page of its connection",
        )
    )
    assert threads[0]["originalLine"] == 3, outcome(
        tmp_path,
        completed,
        "a thread must keep the originalLine that its page reports",
    )
    calls = "\n".join(_calls(tmp_path))
    assert "threadCursor=OUTER1" in calls, outcome(
        tmp_path,
        completed,
        "the outer thread connection must be paged with its own cursor",
    )
    assert "threadId=T1" in calls and "commentsCursor=C2" in calls, outcome(
        tmp_path,
        completed,
        "the nested comments of T1 must be paged with cursor C2",
    )
    assert "threadId=T2" not in calls, outcome(
        tmp_path,
        completed,
        "a resolved thread needs no more pages",
    )
    assert "node(id: $threadId)" in calls, outcome(
        tmp_path,
        completed,
        "the nested comment pages must be fetched through node(id: $threadId)",
    )
    assert "comments(first: 100, after: $commentsCursor)" in calls, outcome(
        tmp_path,
        completed,
        "the nested comment pages must use comments(first: 100, after: $commentsCursor)",
    )


@pytest.mark.parametrize(
    "pages",
    [
        {
            "first": _threads_page(_thread("T1", "false", 1, ""), "A"),
            "A": _threads_page("", "A"),
        },
        {
            "first": _threads_page(_thread("T1", "false", 1, "C1"), ""),
            "C1": _comments_page(2, "C1"),
        },
        {"first": '{"errors":[{"message":"boom"}]}'},
        {"first": '{"data":{"repository":{"pullRequest":null}}}'},
    ],
    ids=("stuck-thread-cursor", "stuck-comment-cursor", "graphql-error", "no-pr"),
)
def test_review_threads_report_an_incomplete_collection(
    tmp_path: Path,
    pages: dict[str, str],
) -> None:
    """A page that cannot be followed is never read as the last one."""
    completed, bundle = _review_threads(tmp_path, pages)

    assert completed.returncode == 5, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )
    assert "collection=incomplete" in completed.stdout, outcome(
        tmp_path,
        completed,
        f"an unreadable page must make the collection incomplete: {completed.stdout}",
    )
    assert not (_call_dir(bundle) / "unresolved-threads.json").exists(), outcome(
        tmp_path,
        completed,
        "an incomplete collection must write no unresolved-threads.json",
    )


def test_review_threads_report_a_rate_limit(tmp_path: Path) -> None:
    """A rate limit has its own status so the agent can apply its rule."""
    completed, bundle = _review_threads(
        tmp_path,
        {},
        failure="printf 'HTTP 429: API rate limit exceeded\\n' >&2\nexit 1\n",
    )

    assert completed.returncode == 4, outcome(tmp_path, completed)
    assert "collection=rate-limited" in completed.stdout, outcome(
        tmp_path,
        completed,
        f"a rate limit must be reported as collection=rate-limited: {completed.stdout}",
    )
    assert not (_call_dir(bundle) / "unresolved-threads.json").exists(), outcome(
        tmp_path,
        completed,
        "a rate-limited collection must write no unresolved-threads.json",
    )


# -- errexit and pipefail ---------------------------------------------------- #


def test_repeated_rate_limit_headers_do_not_end_a_script(tmp_path: Path) -> None:
    """Reading only the first header must not count as a failed pipeline."""
    stderr = tmp_path / "stderr"
    stderr.write_text("Retry-After: 60\nx-ratelimit-reset: 99\n" * 50_000)
    completed = subprocess.run(  # noqa: S603 - fixed test arguments.
        [
            BASH,
            "-c",
            'set -euo pipefail; . "$1"; parse_rate_limit "$2"; '
            'printf "%s %s\\n" "$parsed_retry_after" "$parsed_reset_at"',
            "bash",
            str(SCRIPTS_DIR / "scrutineer-rate-limit"),
            str(stderr),
        ],
        env=_environment(tmp_path),
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert completed.stdout == "60 99\n", outcome(
        tmp_path,
        completed,
        "a repeated Retry-After or reset header must still parse to 60 99: "
        f"{completed.stdout!r}",
    )


@pytest.mark.parametrize("name", EXECUTABLES)
def test_each_script_checks_for_every_command_it_runs(name: str) -> None:
    """A missing program is status 3, never a failed or unusable read."""
    assert commands_required_by(name) == commands_run_by(name), (
        f"{name} must check, before it starts, for exactly the commands it runs"
    )


@pytest.mark.parametrize("name", EXECUTABLES)
def test_each_script_checks_before_it_runs_anything(tmp_path: Path, name: str) -> None:
    """With ``gh`` missing, no other program has run by the time it says so."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for tool in ("bash", "env", "dirname"):
        (tools / tool).symlink_to(shutil.which(tool))
    for tool in commands_run_by(name) - {"gh"}:
        stub = tools / tool
        stub.write_text(f'#!/usr/bin/env bash\necho {tool} >> "$FAKE_DIR/ran"\n')
        stub.chmod(0o755)

    completed = _run(
        SCRIPTS_DIR / name,
        _arguments(name, _bundle(tmp_path)),
        _environment(tmp_path, path=str(tools)),
    )

    assert completed.returncode == 3, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )
    assert not (tmp_path / "ran").exists(), outcome(
        tmp_path,
        completed,
        f"{name} must check for gh before it runs any other program",
    )
