"""Test how the command tests decide which processes they may pass as reviewed.

Nothing here reads ``/proc``: the decision takes the process state as data.
"""

from __future__ import annotations

import re

from hypothesis import given, settings, strategies as st
import pytest

from scratch_skill_support import Process, is_reviewable_process, review_processes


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


#: The accepted shapes, stated as one pattern over the raw command line.
ACCEPTED = re.compile(rb"(?:\(sd-pam\)|(?:[^\x00]*/)?systemd\x00--user)\x00*")

_WORDS = st.sampled_from(
    [b"systemd", b"/usr/lib/systemd/systemd", b"x/systemd", b"not-systemd"]
    + [b"(sd-pam)", b"--user", b"--system", b"/", b"", b" ", b"\n"]
) | st.binary(max_size=8)
_COMMAND_LINES = st.builds(
    lambda words, nulls: b"\0".join(words) + b"\0" * nulls,
    st.one_of(
        st.sampled_from([[b"(sd-pam)"], [b"/a b/systemd", b"--user"]]),
        st.lists(_WORDS, max_size=4),
    ),
    st.integers(0, 3),
)
_USERS = st.sampled_from([0, 1000, 1001])


@settings(max_examples=500, deadline=None)
@given(uid=_USERS, user=_USERS, cmdline=st.none() | _COMMAND_LINES)
def test_only_the_users_own_systemd_shapes_are_reviewable(
    uid: int, user: int, cmdline: bytes | None
) -> None:
    """Ownership and one of the two shapes are both necessary and sufficient."""
    expected = (
        uid == user and cmdline is not None and ACCEPTED.fullmatch(cmdline) is not None
    )

    assert is_reviewable_process(uid, cmdline, user) is expected, (
        f"uid {uid}, user {user}, {cmdline!r} must give {expected}"
    )


PAM = Process(1000, "S", b"(sd-pam)\0")


@pytest.mark.parametrize("process", [None, Process(0, "Z", b""), Process(0, "X", None)])
def test_a_departed_process_is_neither_reviewed_nor_held(
    process: Process | None,
) -> None:
    """A process that has gone or exited no longer stands in the way."""
    decision = review_processes({7: process}, 1000, frozenset())

    assert decision == (set(), []), f"{process} must be ignored"


def test_a_reviewable_process_is_reviewed_once() -> None:
    """Naming a reviewed process again means the review did not help."""
    assert review_processes({7: PAM}, 1000, frozenset()) == ({7}, []), (
        "a new systemd process must be reviewed"
    )
    added, held = review_processes({7: PAM}, 1000, frozenset({7}))
    assert not added, "a reviewed process must not be reviewed again"
    assert held == ["PID 7: uid 1000, command '(sd-pam)'"], (
        "a process that blocks after review must be held"
    )


@pytest.mark.parametrize(
    "process",
    [
        Process(1001, "S", b"(sd-pam)\0"),
        Process(1000, "S", b"sleep\09\0"),
        Process(1000, "R", None),
    ],
)
def test_any_other_live_process_is_held(process: Process) -> None:
    """It blocks, and the description names the process and its owner."""
    added, held = review_processes({7: process}, 1000, frozenset())

    assert not added, f"{process} must not be reviewed"
    assert len(held) == 1 and held[0].startswith(f"PID 7: uid {process.uid}, "), (
        f"{process} must be held and named: {held}"
    )
