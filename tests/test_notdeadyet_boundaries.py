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
                'select_compiler_chain /bin/true "" unavailable; '
                'extract_crate_label --crate-name "two words"; '
                'printf "%s\\n" "${compiler_cmd[@]}" "$crate_name"'
            ),
            "test",
            str(WRAPPER),
        ],
        capture_output=True,
        check=True,
        text=True,
        env={},
    )
    assert result.stdout == "/bin/true\ntwo words\n"
    assert not result.stderr


def test_readiness_short_write_is_rejected() -> None:
    """The relay must receive the entire readiness marker before reporting."""
    assert not OBSERVER.announce_readiness(lambda _: 2)
    assert OBSERVER.announce_readiness(len)


def test_prepare_observer_dependencies() -> None:
    """Only non-reserved handles close before signal policy is installed."""
    closed, installed = [], []
    OBSERVER.prepare_observer(
        lambda _: ["0", "3", "8"],
        closed.append,
        lambda signum, handler: installed.append((signum, handler)),
    )
    assert closed == [8]
    assert installed == [
        (sig, signal.SIG_IGN) for sig in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM)
    ]


def test_launch_result_distinguishes_completion_from_sampling_failure() -> None:
    """Both quiet outcomes omit elapsed time but retain their different cause."""

    def failure(_parent: int) -> None:
        """Model inaccessible process identity without leaking path text."""
        raise PermissionError()

    def launch(completed: bool, timestamp: float | None = 1.0):
        """Use injected completion and sampling boundaries."""
        return OBSERVER.await_launch(
            12,
            (),
            SimpleNamespace(poll=lambda *_: completed),
            lambda: 1.0,
            failure,
            lambda: timestamp,
        )

    assert launch(True).state is OBSERVER.LaunchState.COMPLETE
    assert launch(False).state is OBSERVER.LaunchState.UNAVAILABLE
    assert launch(False, None).started is None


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
    assert marker.exists()
    assert b"still compiling" in result.stderr
