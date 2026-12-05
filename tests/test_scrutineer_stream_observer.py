"""Behavioural tests for the published foreground stream observer.

The scrutineer manifest publishes the stream wait as one foreground shell
procedure. These tests extract that procedure verbatim and run it against a
fake `gh` that streams an attach notice before sleeping, so reconciliation must
happen while the listener is still attached. The fake also exercises the
independent commit-status checkpoint and a transport failure.

No real GitHub request or preview stream is involved.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import textwrap
import time
from pathlib import Path

from scrutineer_actions_support import snippet_containing

BASH = shutil.which("bash")
if BASH is None:  # pragma: no cover - environment guard.
    raise RuntimeError("bash is required for the stream observer tests")

FAKE_GH = """\
#!/usr/bin/env bash
set -u
case "$1 $2" in
  "pr view")
    if printf '%s\\n' "$*" | grep -q -- '--jq .url'; then
      printf '%s\\n' 'https://github.com/octo/example/pull/124'
    else
      printf '%s\\n' '{"state":"OPEN","isDraft":false,"headRefOid":"head1",\
"baseRefOid":"base1","url":"https://github.com/octo/example/pull/124"}'
    fi
    ;;
  "pr checks")
    count_file="$FAKE_DIR/checks-count"
    count=$(cat "$count_file" 2>/dev/null || echo 0)
    count=$(( count + 1 ))
    printf '%s' "$count" > "$count_file"
    if [ "${FAKE_PENDING_FIRST:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      printf 'CI\\tpending\\t0\\t\\t\\n'
    else
      printf 'CI\\tpass\\t1s\\t\\t\\n'
    fi
    ;;
  "event listen")
    if [ "${FAKE_FAIL:-0}" = 1 ]; then
      printf 'event stream failed\\n' >&2
      exit 1
    fi
    printf '%s\\n' "${FAKE_NOTICE:-}" >&2
    sleep 30 &
    sleeper=$!
    trap 'kill "$sleeper" 2>/dev/null; printf terminated > "$FAKE_DIR/listener-terminated"; exit 143' TERM
    wait "$sleeper"
    ;;
  *)
    printf 'unexpected gh invocation: %s\\n' "$*" >&2
    exit 2
    ;;
esac
"""


def _run_observer(
    tmp_path: Path,
    *,
    notice: str,
    pending_first: bool = False,
    status_checkpoint: int = 60,
    fail: bool = False,
) -> tuple[subprocess.CompletedProcess[str], float, Path]:
    """Run the published observer against a streaming fake `gh`.

    Parameters
    ----------
    tmp_path : Path
        Temporary directory for the fake `gh`, bundle, and listener marker.
    notice : str
        Stderr notice the fake listener prints before sleeping.
    pending_first : bool, optional
        Whether the first `gh pr checks` call reports a pending check.
    status_checkpoint : int, optional
        Independent status-check interval for the published procedure.
    fail : bool, optional
        Make the fake listener exit with a transport error instead.

    Returns
    -------
    tuple
        The completed Bash process, its elapsed seconds, and the bundle path.
    """
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_gh = bin_dir / "gh"
    fake_gh.write_text(FAKE_GH, encoding="utf-8")
    fake_gh.chmod(0o755)
    environment = os.environ.copy()
    environment.pop("BASH_ENV", None)
    environment.update(
        {
            "PATH": f"{bin_dir}:{environment.get('PATH', '')}",
            "BUNDLE_DIR": str(bundle),
            "FAKE_DIR": str(tmp_path),
            "FAKE_NOTICE": notice,
            "FAKE_PENDING_FIRST": "1" if pending_first else "0",
            "FAKE_FAIL": "1" if fail else "0",
            "STATUS_CHECKPOINT": str(status_checkpoint),
        },
    )
    preamble = textwrap.dedent(
        """\
        set -u
        repo="octo/example"
        pr_number="124"
        pr_url="https://github.com/octo/example/pull/124"
        bundle_dir="$BUNDLE_DIR"
        deadline_epoch=$(( $(date +%s) + 120 ))
        execution_allowance_seconds=60
        status_checkpoint_seconds="$STATUS_CHECKPOINT"
        """,
    )
    started = time.monotonic()
    completed = subprocess.run(  # noqa: S603 - fixed arguments.
        [BASH, "-c", preamble + snippet_containing("gh event listen")],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    return completed, time.monotonic() - started, bundle


def _exit_fields(bundle: Path) -> list[str]:
    """Return the stop reason, listener status, and timestamp fields."""
    return (bundle / "event-stream.exit").read_text(encoding="utf-8").split()


def test_attach_notice_reconciles_before_listener_exit(tmp_path: Path) -> None:
    """The observer reads live checks while the listener is still attached."""
    completed, elapsed, bundle = _run_observer(
        tmp_path,
        notice="Listening for events.",
    )

    assert completed.returncode == 0, completed.stderr
    assert elapsed < 15, "the observer must stop the listener, not await its sleep"
    assert _exit_fields(bundle)[0] == "terminal", _exit_fields(bundle)
    assert (tmp_path / "listener-terminated").is_file()
    assert "pass" in (bundle / "reconcile-0.tsv").read_text(encoding="utf-8")
    assert "Listening for events." in (
        bundle / "event-stream.stderr"
    ).read_text(encoding="utf-8")


def test_resubscription_notice_reconciles(tmp_path: Path) -> None:
    """The resubscription notice is an attachment notice too."""
    completed, elapsed, bundle = _run_observer(
        tmp_path,
        notice="Listening for events on a new subscription.",
    )

    assert completed.returncode == 0, completed.stderr
    assert elapsed < 15
    assert _exit_fields(bundle)[0] == "terminal", _exit_fields(bundle)
    assert "Listening for events on a new subscription." in (
        bundle / "event-stream.stderr"
    ).read_text(encoding="utf-8")


def test_status_checkpoint_wakes_without_a_suite_event(tmp_path: Path) -> None:
    """A commit status that completes without an event still ends the wait."""
    completed, elapsed, bundle = _run_observer(
        tmp_path,
        notice="",
        pending_first=True,
        status_checkpoint=1,
    )

    assert completed.returncode == 0, completed.stderr
    assert elapsed < 15
    assert _exit_fields(bundle)[0] == "terminal", _exit_fields(bundle)
    assert "pending" in (bundle / "reconcile-0.tsv").read_text(encoding="utf-8")
    assert "pass" in (bundle / "reconcile-1.tsv").read_text(encoding="utf-8")


def test_transport_error_is_recorded_separately(tmp_path: Path) -> None:
    """A listener error is not reported as a terminal or a check verdict."""
    completed, _elapsed, bundle = _run_observer(
        tmp_path,
        notice="",
        fail=True,
    )

    assert completed.returncode == 0, completed.stderr
    fields = _exit_fields(bundle)
    assert fields[0] == "none", fields
    assert fields[1] == "1", fields
    assert not (tmp_path / "listener-terminated").exists()