"""Verify boot-clock cadence and UTC presentation across the observer boundary."""

import os
import threading
from types import SimpleNamespace

from hypothesis import given
from hypothesis import strategies as st
from notdeadyet_support import OBSERVER


def test_monitor_uses_supplied_utc() -> None:
    """The monitor passes its UTC provider through to the reporting worker."""
    reader, writer = os.pipe()
    options = SimpleNamespace(
        parent=12,
        verbose="0",
        interval="0.1",
        crate="probe",
        message="",
        statistics_command=None,
    )
    lines = []

    def emit(line: str) -> None:
        """Make the completion descriptor readable on the first heartbeat."""
        lines.append(line)
        os.write(writer, b"x")

    with os.fdopen(reader, "rb"), os.fdopen(writer, "wb") as stream:
        timer = threading.Timer(5, lambda: os.write(stream.fileno(), b"x"))
        timer.start()
        try:
            OBSERVER.monitor(
                options,
                reader,
                "wrapper",
                now=lambda: 12.0,
                sample=lambda _: "compiler",
                read=lambda: 10.0,
                emit=emit,
                now_utc=lambda: "2001-02-03T04:05:06Z",
            )
        finally:
            timer.cancel()
            timer.join()
    assert lines[0] == (
        "[rustc-heartbeat] crate=probe still compiling at 2001-02-03T04:05:06Z elapsed=0s"
    )


def test_delayed_wake_skips_missed_intervals() -> None:
    """A wake after five intervals emits once and starts a fresh full wait."""
    lines = []
    clock = [0.0]

    def wait(seconds: float) -> bool:
        """Simulate a delayed first wake and stop at the second deadline."""
        assert seconds == 2.0
        if clock[0]:
            return True
        clock[0] = 10.0
        return False

    OBSERVER.report(
        SimpleNamespace(wait=wait),
        OBSERVER.Pulse(2.0, 0.0, "demo"),
        lambda: "utc",
        lambda: clock[0],
        lines.append,
    )
    assert lines == ["[rustc-heartbeat] crate=demo still compiling at utc elapsed=10s"]


@given(st.lists(st.integers(1, 1000), min_size=1, max_size=40))
def test_delayed_wakes_do_not_accumulate_debt(delays: list[int]) -> None:
    """Every wake reports once and the next wait starts from scratch."""
    times = []
    remaining = iter(delays)
    elapsed = 0

    def wait(seconds: float) -> bool:
        """Advance the clock by a generated number of complete intervals."""
        nonlocal elapsed
        assert seconds == 2.0
        delay = next(remaining, None)
        if delay is None:
            return True
        elapsed += 2 * delay
        return False

    def record(line: str) -> None:
        """Read the elapsed time shown to the user."""
        times.append(int(line.rsplit("=", 1)[1].removesuffix("s")))

    OBSERVER.report(
        SimpleNamespace(wait=wait),
        OBSERVER.Pulse(2.0, 0.0, "demo"),
        lambda: "utc",
        lambda: elapsed,
        record,
    )
    assert times == [2 * sum(delays[:i]) for i in range(1, len(delays) + 1)]


def test_request_and_schedule() -> None:
    """A missing clock allows a verbose startup notice without pulses."""
    request = OBSERVER.start_request(
        [
            "--interval=0",
            "--crate=demo",
            "--message=chain",
            "--parent=3",
            "--verbose=yes",
            "--",
            "rustc",
        ],
        lambda fd, size: b"- birth code stack args",
    )
    assert request.mapping == (b"birth", b"code", b"stack", b"args")
    assert request.stamp is None
    pulse = OBSERVER.make_pulse(request.options, request.stamp)
    assert pulse.verbose and pulse.started is None and pulse.reason == "invalid"


def test_reused_pid_releases_handle() -> None:
    """The detached observer rejects a replacement process before readiness."""
    closed = []
    request = OBSERVER.StartRequest(SimpleNamespace(parent=12), 1.0, (b"old",))
    handle = OBSERVER.detach_and_confirm_observer(
        request,
        lambda _: (b"new",),
        closed.append,
        detach=lambda parent, close_fd: (OBSERVER.ObserverRole.CHILD, 8),
        ready=lambda *_: ([], [], []),
    )
    assert handle is None
    assert closed == [8]


def test_descriptor_boundaries() -> None:
    """Reserved descriptors survive enumeration and short writes are visible."""
    closed = []
    OBSERVER.close_inherited(lambda _: ["0", "2", "3", "7"], closed.append)
    assert closed == [7]
    assert not OBSERVER.write_bytes(b"pulse", lambda _: 2)
    assert OBSERVER.write_bytes(b"pulse", len)
