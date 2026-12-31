"""Exercise wrapper policy and observer lifecycle through their injected seams."""

import signal
import subprocess
from pathlib import Path
from types import SimpleNamespace

from notdeadyet_support import OBSERVER

WRAPPER = Path(__file__).resolve().parents[1] / "notdeadyet"


def test_bash_policy_units() -> None:
    """Sourcing permits cache and label selection without launching a compiler."""
    result = subprocess.run(
        [
            "bash",
            "-c",
            (
                'source "$1"; use_external_owner "" false; '
                'declare -A choice; select_compiler_chain choice /bin/true "" unavailable; '
                'extract_crate_label --crate-name "two words"; '
                'printf "%s\\n" "${choice[compiler]}" "$crate_name"'
            ),
            "test",
            str(WRAPPER),
        ],
        capture_output=True,
        check=True,
        text=True,
        env={},
    )
    assert result.stdout == "/bin/true\ntwo words\n", (
        "the selected compiler and crate label must be rendered"
    )
    assert not result.stderr, "sourcing the wrapper must stay quiet"


def test_readiness_short_write_is_rejected() -> None:
    """The relay must receive the entire readiness marker before reporting."""
    assert not OBSERVER.announce_readiness(lambda _: 2), (
        "a short readiness write must be rejected"
    )
    assert OBSERVER.announce_readiness(len), (
        "a complete readiness write must be accepted"
    )


def test_prepare_observer_dependencies() -> None:
    """Only non-reserved handles close before signal policy is installed."""
    closed, installed = [], []
    OBSERVER.prepare_observer(
        lambda _: ["0", "3", "8"],
        closed.append,
        lambda signum, handler: installed.append((signum, handler)),
    )
    assert closed == [8], "only the unrelated descriptor must close"
    assert installed == [
        (sig, signal.SIG_IGN) for sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM)
    ], "the detached observer must ignore termination signals"


def test_launch_result_distinguishes_completion_from_sampling_failure() -> None:
    """Both quiet outcomes omit elapsed time but retain their different cause."""

    def failure(_parent: int) -> None:
        """Model inaccessible process identity without leaking path text."""
        raise PermissionError()

    def launch(completed: bool, timestamp: float | None = 1.0) -> OBSERVER.LaunchResult:
        """Use injected completion and sampling boundaries."""
        return OBSERVER.await_launch(
            12,
            (),
            SimpleNamespace(poll=lambda *_: completed),
            lambda: 1.0,
            failure,
            lambda: timestamp,
        )

    assert launch(True).state is OBSERVER.LaunchState.COMPLETE, (
        "pidfd completion must remain distinct"
    )
    assert launch(False).state is OBSERVER.LaunchState.UNAVAILABLE, (
        "failed identity samples must be unavailable"
    )
    assert launch(False, None).started is None, (
        "a missing launch timestamp must not invent an origin"
    )


def test_relay_resumes_after_one_expired_write(tmp_path: Path) -> None:
    """Losing one bounded write must not silence the remaining invocation."""
    marker = tmp_path / "expired"
    timeout = tmp_path / "timeout"
    timeout.write_text(
        "#!/bin/sh\n"
        'if [ "$3" = /usr/bin/printf ] && [ ! -e "$MARKER" ]; then\n'
        '  : > "$MARKER"\n'
        "  exit 137\n"
        "fi\n"
        'exec /usr/bin/timeout "$@"\n'
    )
    timeout.chmod(0o700)
    result = subprocess.run(
        [WRAPPER, "/bin/sleep", "2"],
        env={
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "RUSTC_HEARTBEAT_SECS": "0.1",
            "MARKER": str(marker),
        },
        capture_output=True,
        check=True,
        timeout=6,
    )
    assert marker.exists(), "the first bounded write must reach the injected timeout"
    assert b"still compiling" in result.stderr, (
        "a later heartbeat must survive one expired write"
    )


def test_statistics_failure_is_explicit() -> None:
    """Optional statistics failure returns false with a verbose notice."""
    messages = []

    def unavailable(*_args: object, **_kwargs: object) -> None:
        """Model a missing cache executable."""
        raise OSError()

    assert not OBSERVER.report_statistics(
        "cache", True, unavailable, messages.append, lambda _: True
    ), "a failed cache query must not report statistics as delivered"
    assert messages == ["[rustc-heartbeat] cache statistics unavailable"], (
        "verbose mode must explain why cache statistics are unavailable"
    )


def test_relay_recovers_after_delivery_deadline(tmp_path: Path) -> None:
    """A timed-out diagnostic is dropped and the next line is delivered."""
    helper = tmp_path / "timeout"
    helper.write_text(
        '#!/bin/bash\nif [[ ${@: -1} == one ]]; then exit 124; fi\nshift 2\nexec "$@"\n'
    )
    helper.chmod(0o700)
    script = """source "$1"
declare -A settings=([poll]=0.1 [timeout]="$2" [write]=0.1
 [printf]=/usr/bin/printf [drain]=0.1 [cat]=/bin/cat)
relay_diagnostics settings "$$" 0 <<< $'ready\\none\\ntwo'
"""
    result = subprocess.run(
        ["bash", "-c", script, "test", str(WRAPPER), str(helper)],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.stdout == "two\n", (
        "the relay must deliver the line after a timed-out write"
    )


def test_statistics_unsuccessful_exit_is_reported() -> None:
    """An unsuccessful cache command cannot be reported as delivered statistics."""
    messages = []
    assert not OBSERVER.report_statistics(
        "cache",
        True,
        lambda *_args, **_kwargs: SimpleNamespace(returncode=1),
        messages.append,
        lambda _: True,
    ), "a non-zero cache exit must not report statistics as delivered"
    assert messages == ["[rustc-heartbeat] cache statistics unavailable"], (
        "verbose mode must explain why cache statistics are unavailable"
    )


def test_syntax_gate_compiles_the_embedded_observer(tmp_path: Path) -> None:
    """Reject invalid observer syntax even when the ordinary scripts compile."""
    wrapper = tmp_path / "notdeadyet"
    (tmp_path / "bootstrap-common").touch()
    (tmp_path / "ordinary.py").write_text("value = 1\n")

    def check(module: str) -> subprocess.CompletedProcess[str]:
        """Run the shipped target against a sourceable wrapper fixture."""
        wrapper.write_text(f"observer='{module}'\n")
        return subprocess.run(
            [
                "make",
                "-f",
                str(WRAPPER.parent / "Makefile"),
                "syntax-check",
                "PYTHON_SCRIPTS=ordinary.py",
            ],
            cwd=tmp_path,
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )

    valid = check("value = 1")
    assert valid.returncode == 0, (
        f"valid observer source must pass syntax-check: {valid.stderr}"
    )
    broken = check("value =")
    assert broken.returncode != 0, "invalid observer source must fail syntax-check"
    assert "observer.py" in broken.stderr and "SyntaxError" in broken.stderr, (
        "syntax-check must identify the extracted observer syntax error"
    )


def test_statistics_query_has_no_presentation() -> None:
    """The query returns only captured bytes and reports command failure as None."""
    calls = []

    def run(arguments: list[str], **options: object) -> SimpleNamespace:
        """Record the external request and return a captured response."""
        calls.append((arguments, options))
        return SimpleNamespace(returncode=0, stdout=b"cache counters")

    assert OBSERVER.query_statistics("cache", run) == b"cache counters", (
        "a successful statistics command must return its captured bytes"
    )
    assert calls == [
        (["cache", "--show-stats"], {"capture_output": True, "timeout": 0.2})
    ], "the statistics query must use the bounded capture command"
    assert (
        OBSERVER.query_statistics(
            "cache", lambda *_args, **_kwargs: SimpleNamespace(returncode=1)
        )
        is None
    ), "a non-zero statistics command must have no captured result"


def test_monitor_result_does_not_request_statistics_without_readiness() -> None:
    """A refused handshake produces an explicit empty statistics request."""
    request = OBSERVER.StartRequest(SimpleNamespace(), None, ())
    result = OBSERVER.monitor_request(request, -1, sink=lambda _: 0)
    assert result == OBSERVER.MonitorResult(), (
        "unready observers must not request cache statistics"
    )


def test_snapshot_status_and_argument_rendering(tmp_path: Path) -> None:
    """Unavailable procfs stops snapshotting without launching optional work."""
    script = """source "$1"
declare -A settings=([proc]="$2" [uptime]="$2/missing"
 [interval]=0.1 [crate]=demo [verbose]=0 [statistics]=0)
snapshot=""
if snapshot_wrapper settings snapshot; then exit 7; fi
options=()
render_observer_options settings options notice rustc
printf '%s\\n' "${options[@]}"
"""
    result = subprocess.run(
        ["bash", "-c", script, "test", str(WRAPPER), str(tmp_path)],
        capture_output=True,
        check=True,
        text=True,
        timeout=5,
    )
    assert result.stdout.splitlines()[:4] == [
        "--interval=0.1",
        "--crate=demo",
        "--verbose=0",
        "--message=notice",
    ], "snapshot rendering must preserve the observer option order"
    assert not result.stderr, (
        "unavailable uptime must not leak a diagnostic without verbosity"
    )
