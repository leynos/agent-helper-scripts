"""Verify boot-clock cadence and UTC presentation across the observer boundary."""

import os
import threading
from types import SimpleNamespace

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

    with os.fdopen(writer, "wb") as stream:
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
                binary=None,
                run=None,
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
