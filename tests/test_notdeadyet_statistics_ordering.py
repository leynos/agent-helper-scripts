"""Keep a pulse write ahead of completion and optional statistics output."""

import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

from notdeadyet_support import OBSERVER


class OnePulseEvent:
    """Let the reporter emit once, then wait for observer completion."""

    def __init__(self) -> None:
        """Start with one immediate pulse available."""
        self.stopping = threading.Event()
        self.first_wait = True

    def wait(self, timeout: float | None = None) -> bool:
        """Trigger the first pulse and then honour cancellation."""
        if self.first_wait:
            self.first_wait = False
            return False
        return self.stopping.wait(timeout)

    def set(self) -> None:
        """Release any reporter waiting for cancellation."""
        self.stopping.set()


def _collect_statistics(sink: Callable[[bytes], int]) -> None:
    """Emit statistics through the same controlled sink."""
    OBSERVER.collect_statistics(
        "sccache",
        False,
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=b"stats"),
        lambda line: OBSERVER.write(line, sink),
        lambda data: OBSERVER.write_bytes(data, sink),
        threading.Thread,
    )


def test_in_flight_pulse_finishes_before_statistics_output() -> None:
    """Completion and cache statistics wait behind a pulse already being written."""
    pulse_started = threading.Event()
    completion_seen = threading.Event()
    release_pulse = threading.Event()
    observer_finished = threading.Event()
    records: list[bytes] = []

    class Completion:
        """Complete only after the reporter entered the controlled sink."""

        def poll(self) -> None:
            """Observe completion once a pulse reaches the sink."""
            assert pulse_started.wait(1), "the reporter did not reach its pulse write"
            completion_seen.set()

    def sink(data: bytes) -> int:
        """Hold the pulse in flight while accepting statistics normally."""
        if b"still compiling" in data:
            pulse_started.set()
            assert release_pulse.wait(1), "the test did not release its blocked pulse"
        records.append(data)
        return len(data)

    def observe() -> None:
        """Run observation without blocking the test's release barrier."""
        OBSERVER.observe(
            Completion(),
            OBSERVER.Pulse(60, 0, "example"),
            lambda: "2001-02-03T04:05:06Z",
            lambda: 1,
            lambda line: OBSERVER.write(line, sink),
            event=OnePulseEvent,
        )
        observer_finished.set()

    observer = threading.Thread(target=observe)
    observer.start()
    try:
        assert completion_seen.wait(1), "completion did not reach the in-flight pulse"
        finished_before_release = observer_finished.wait(0.1)
        if finished_before_release:
            _collect_statistics(sink)
        release_pulse.set()
        observer.join(timeout=1)
        assert observer_finished.is_set(), (
            "the observer did not finish after sink release"
        )
        if not finished_before_release:
            _collect_statistics(sink)
    finally:
        release_pulse.set()
        observer.join(timeout=1)

    assert completion_seen.is_set(), "completion must follow the controlled pulse start"
    pulse_index = next(
        index for index, record in enumerate(records) if b"still compiling" in record
    )
    statistics_index = next(
        index for index, record in enumerate(records) if b"sccache stats:" in record
    )
    assert pulse_index < statistics_index, (
        "an in-flight pulse must precede statistics output"
    )


class ReporterFactory:
    """Retain the reporter so the test can wait beyond the production join."""

    def __init__(self) -> None:
        """Start without any reporter threads."""
        self.threads: list[threading.Thread] = []

    def __call__(
        self, *, target: Callable[..., None], args: tuple[object, ...], daemon: bool
    ) -> threading.Thread:
        """Construct the real reporter thread and retain its handle."""
        reporter = threading.Thread(target=target, args=args, daemon=daemon)
        self.threads.append(reporter)
        return reporter

    def wait(self) -> None:
        """Require one finished reporter before inspecting its records."""
        (reporter,) = self.threads
        reporter.join(timeout=5)
        assert not reporter.is_alive(), (
            "the reporter must finish before inspecting events"
        )


def test_timed_out_wait_racing_completion_does_not_emit_a_pulse() -> None:
    """A wait racing completion cannot send a heartbeat after stop is recorded."""
    records: list[tuple[str, bytes]] = []

    class Completion:
        """Return completion immediately to race the reporter's first wait."""

        def poll(self) -> None:
            """Report that the compiler is complete."""

    class CompletionRaceEvent:
        """Return one timed-out wait only after observer completion is set."""

        def __init__(self) -> None:
            """Create the event and track the bounded reporter wait sequence."""
            self.stopping = threading.Event()
            self.wait_calls = 0

        def wait(self, timeout: float | None = None) -> bool:
            """Make the first timeout race completion, then stop the loop."""
            self.wait_calls += 1
            if self.wait_calls == 1:
                assert self.stopping.wait(timeout), (
                    "the first wait must return only after completion is recorded"
                )
                return False
            return True

        def set(self) -> None:
            """Record completion before releasing the reporter wait."""
            records.append(("completion", b""))
            self.stopping.set()

    reporter = ReporterFactory()
    events: list[CompletionRaceEvent] = []

    def create_event() -> CompletionRaceEvent:
        """Retain the event so the test can verify the bounded loop."""
        stopping = CompletionRaceEvent()
        events.append(stopping)
        return stopping

    def sink(data: bytes) -> int:
        """Record every line that reaches the diagnostic sink."""
        records.append(("sink", data))
        return len(data)

    OBSERVER.observe(
        Completion(),
        OBSERVER.Pulse(60, 0, "example"),
        lambda: "2001-02-03T04:05:06Z",
        lambda: 1,
        lambda line: OBSERVER.write(line, sink),
        event=create_event,
        thread=reporter,
    )
    reporter.wait()

    completion_index = next(
        index for index, (kind, _) in enumerate(records) if kind == "completion"
    )
    later_pulses = [
        data
        for index, (kind, data) in enumerate(records)
        if index > completion_index and kind == "sink" and b"still compiling" in data
    ]
    assert not later_pulses, (
        "no heartbeat may reach the sink after completion is recorded"
    )
    assert len(events) == 1, "observe must construct exactly one stopping event"
    assert events[0].wait_calls == 2, (
        "the race must emit at most one bounded wait result"
    )


def test_full_relay_pipe_does_not_block_diagnostic_write(tmp_path: Path) -> None:
    """A full private pipe makes a diagnostic drop promptly instead of waiting."""
    read_fd, write_fd = os.pipe()
    try:
        os.set_blocking(write_fd, False)
        while True:
            try:
                os.write(write_fd, b"x" * 4096)
            except BlockingIOError:
                break
        os.set_blocking(write_fd, True)

        observer_path = Path(__file__).with_name("notdeadyet_support.py")
        script = """
import os
import sys
sys.path.insert(0, sys.argv[2])
from notdeadyet_support import OBSERVER
os.dup2(int(sys.argv[1]), 3)
assert not OBSERVER.write_bytes(b'blocked', OBSERVER.diagnostic)
"""
        completed = subprocess.run(
            [sys.executable, "-c", script, str(write_fd), str(observer_path.parent)],
            pass_fds=(write_fd,),
            capture_output=True,
            check=False,
            timeout=1,
        )
        assert completed.returncode == 0, completed.stderr.decode(errors="replace")
    finally:
        os.close(write_fd)
        os.close(read_fd)
