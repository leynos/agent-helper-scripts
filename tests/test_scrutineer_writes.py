"""Each entry script writes and removes exactly what its usage text lists.

Every script is run through the situations that make it write: answers,
failures, rate limits, a shared back-off and a moved candidate. The files
created or changed, in the evidence bundle and in the shared state directory,
must all be listed under ``Writes:``, those removed under ``Removes:``, and
every listed path must be seen in one of them. A file created and removed by
one run is in neither.
Every ``gh`` and ``vk`` here is a fake; nothing reaches GitHub.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import re
import time
import typing as typ

import pytest
from scrutineer_diagnostics import outcome
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from test_scrutineer_scripts import (
    EXECUTABLES,
    _environment,
    _fake_gh,
    _run,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)


@dataclasses.dataclass(frozen=True)
class _Case:
    """One situation: what ``gh`` does and what is in place beforehand."""

    gh: str = "exit 1\n"
    options: tuple[str, ...] = ()
    bundle: tuple[tuple[str, str], ...] = ()
    state: tuple[tuple[str, str], ...] = ()


def _listed(name: str, heading: str) -> list[str]:
    """Return the paths one script's usage text lists under ``heading``."""
    text = (SCRIPTS_DIR / name).read_text(encoding="utf-8")
    section = re.search(rf"^{heading}:\n(.*?)\n\n", text, re.M | re.S)
    if not section:
        return []
    return re.findall(r"^  ((?:BUNDLE|STATE)/\S+)$", section[1], re.M)


def _matches(path: str, pattern: str) -> bool:
    """Match one path against a pattern, one directory level at a time."""
    parts, wanted = path.split("/"), pattern.split("/")
    return len(parts) == len(wanted) and all(map(fnmatch.fnmatchcase, parts, wanted))


def _files(root: Path, label: str) -> dict[str, tuple[int, bytes]]:
    """Return every file below ``root`` with its change time and content."""
    return {
        f"{label}/{path.relative_to(root)}": (
            path.stat().st_mtime_ns,
            path.read_bytes(),
        )
        for path in root.rglob("*")
        if path.is_file()
    }


def _effects(tmp_path: Path, name: str, case: _Case) -> tuple[set[str], set[str]]:
    """Run one situation and return the files it wrote and those it removed."""
    bundle, state = tmp_path / "bundle", tmp_path / "state"
    for root, files in ((bundle, case.bundle), (state, case.state)):
        root.mkdir(parents=True)
        for file, content in files:
            (root / file).parent.mkdir(exist_ok=True)
            (root / file).write_text(content, encoding="utf-8")
    _fake_gh(tmp_path / "bin", case.gh)
    vk = tmp_path / "bin" / "vk"
    vk.write_text("#!/bin/sh\necho '{}'\n", encoding="utf-8")
    vk.chmod(0o755)
    arguments = [*_BASE[name](bundle, state), *case.options]
    before = _files(bundle, "BUNDLE") | _files(state, "STATE")
    completed = _run(SCRIPTS_DIR / name, arguments, _environment(tmp_path))
    assert completed.returncode in {0, 4, 5}, outcome(tmp_path, completed)
    after = _files(bundle, "BUNDLE") | _files(state, "STATE")
    written = {path for path, seen in after.items() if before.get(path) != seen}
    return written, before.keys() - after.keys()


_FUTURE = "4102444800"


def _common(bundle: Path, state: Path) -> list[str]:
    """Return the options every bundle-writing step takes."""
    return [
        "--repo",
        "octo/example",
        "--bundle-dir",
        str(bundle),
        "--state-dir",
        str(state),
    ]


def _attempt(bundle: Path, state: Path) -> list[str]:
    """Return the options of an attempt-scoped step."""
    return [*_common(bundle, state), "--run-id", "7", "--attempt", "1"]


def _wait(bundle: Path, state: Path) -> list[str]:
    """Return the options of the two wait scripts."""
    return [
        *_common(bundle, state),
        "--pr",
        "124",
        "--deadline",
        _FUTURE,
        "--expected-head",
        "head1",
        "--expected-base",
        "base1",
        "--allowance",
        "4",
        "--checkpoint",
        "1",
        "--reconcile-timeout",
        "2",
    ]


_BASE: dict[str, typ.Callable[[Path, Path], list[str]]] = {
    "scrutineer-failed-log": _attempt,
    "scrutineer-recheck-attempt": lambda b, s: [
        *_attempt(b, s),
        "--pr",
        "124",
        "--expected-head",
        "head1",
        "--expected-base",
        "base1",
    ],
    "scrutineer-resolve-commit-runs": lambda b, s: [
        *_common(b, s),
        "--expected-sha",
        "head1",
    ],
    "scrutineer-resolve-pr-runs": lambda b, s: [*_common(b, s), "--pr", "124"],
    "scrutineer-review-threads": lambda b, _: [
        "--repo",
        "octo/example",
        "--pr",
        "124",
        "--bundle-dir",
        str(b),
    ],
    "scrutineer-snapshot-attempt": _attempt,
    "scrutineer-status-wait": _wait,
    "scrutineer-stream-wait": _wait,
    "scrutineer-verify-run": lambda b, s: [
        *_common(b, s),
        "--run-id",
        "7",
        "--expected-sha",
        "head1",
        "--pr",
        "124",
        "--expected-base",
        "base1",
    ],
    "scrutineer-vk-watch": lambda b, _: [
        "--pr-url",
        "https://github.com/octo/example/pull/124",
        "--expected-head",
        "head1",
        "--expected-base",
        "0" * 40,
        "--bundle-dir",
        str(b),
        "--deadline",
        _FUTURE,
    ],
    "scrutineer-watch-run": lambda b, s: [
        *_common(b, s),
        "--run-id",
        "7",
        "--deadline",
        _FUTURE,
        "--pr",
        "124",
        "--checkpoint",
        "1",
        "--allowance",
        "4",
    ],
}

# -- what ``gh`` can do ------------------------------------------------------ #

#: A limit that names when to retry, and one that names nothing.
_TIMED = "echo 'HTTP 429: rate limit; Retry-After: 100' >&2; exit 1\n"
_BARE = "echo 'HTTP 429: rate limit' >&2; exit 1\n"
#: ``SOON`` becomes a moment two seconds after the case starts.
_LATE_CALL = ("--call-deadline", "SOON")
_LATE_WAIT = ("--deadline", "SOON")
#: A limit seen just as the caller's time runs out.
_LATE = "echo 'HTTP 429: rate limit' >&2; exec sleep 5\n"
#: A listener during whose life another step sets the shared back-off.
_GATED_LISTENER = (
    "echo 4102444800 > STATE/status-check.backoff; "
    "echo 'Listening for events' >&2; exec sleep 2"
)
_PENDING = '[{"__typename":"CheckRun","name":"CI","status":"IN_PROGRESS"}]'
_PASSED = (
    '[{"__typename":"CheckRun","name":"CI","status":"COMPLETED",'
    '"conclusion":"SUCCESS","checkSuite":{"app":{"slug":"a","name":"A"}}}]'
)
_RUN_URL = "https://github.com/o/r/actions/runs/7"
_PROVIDER = (
    '{"data":{"repository":{"object":{"statusCheckRollup":{"contexts":'
    '{"pageInfo":{"hasNextPage":false},"nodes":' + _PASSED + "}}}}}}"
)


def _github(
    *,
    rollup: str = _PASSED,
    base: str = "base1",
    row: str = "CI\\tpass\\t1s\\thttps://ci.example/1\\t",
    **replace: str,
) -> str:
    """Return a ``gh`` that answers every read; ``replace`` overrides one."""
    view = (
        f'{{"headRefOid":"head1","baseRefOid":"{base}","statusCheckRollup":{rollup}}}'
    )
    replies = {
        "listen": "echo 'Listening for events' >&2; echo '{}'; exec sleep 2",
        "url": "echo https://github.com/octo/example/pull/124",
        "graphql": f"echo '{_PROVIDER}'",
        "limit": "exit 1",
        "checks": f"printf '{row}\\n'",
        "view": f"echo '{view}'",
        "watch": "echo watching",
        "log": "echo log",
        "run": (
            """echo '{"headSha":"head1","event":"push","status":"completed",'"""
            """'"conclusion":"failure","attempt":1,"databaseId":7}'"""
        ),
        "list": "echo '[{\"databaseId\":7}]'",
        "api": ("""echo '{"pull_requests":[{"number":124,"base":{"sha":"base1"}}]}'"""),
    } | replace
    patterns = {
        "listen": '"event listen"*',
        "url": '*"--jq .url"*',
        "graphql": '"api graphql"*',
        "limit": '"api rate_limit"*',
        "checks": '"pr checks"*',
        "view": '"pr view"*',
        "watch": '"run watch"*',
        "log": "*--log-failed*",
        "run": '"run view"*',
        "list": '"run list"*',
        "api": '"api repos/"*',
    }
    cases = "".join(f"  {patterns[key]}) {replies[key]} ;;\n" for key in patterns)
    return f'case "$*" in\n{cases}esac\n'


_BACKOFF = (("status-check.backoff", _FUTURE + "\n"),)
_DUE = (("status-check.recovery-due", "core\n0\n"),)
_FAILED_RUN = (
    ("run.json", '{"status":"completed","conclusion":"failure"}\n'),
    ("snapshot.state", "current\n"),
)
_WATCH_CALL = (
    ("watch-call-1/call.deadline", _FUTURE + "\n"),
    ("watch-latest", "WATCH\n"),
)


#: What earlier calls may leave behind, for a script to replace or remove.
_LEFT_BEHIND = tuple(
    (name, "earlier\n")
    for name in (
        "candidate-runs.txt",
        "candidates.missing",
        "failed-log.incomplete",
        "resolution.failed",
        "run-list.failed",
        "run.json.next",
        "run.snapshot.failed",
        "watch-call-1/run.json.next",
    )
)
_LEFT_STATE = (
    ("status-check.deferred", "backoff until 1\n"),
    ("status-check.due", ""),
    ("status-check.backoff", "1\n"),
)


def _leftovers() -> list[_Case]:
    """Return the situations that start among an earlier call's files."""
    old = {"bundle": _LEFT_BEHIND + _FAILED_RUN, "state": _LEFT_STATE}
    due = {"bundle": _LEFT_BEHIND, "state": (*_DUE, *_LEFT_STATE[:2])}
    return [
        _Case(_github(), **old),
        _Case(_github(row="ci\\tpass\\t1s\\thttps://ci.example/1\\t"), **old),
        _Case(_github(list="echo '[]'", row=""), **old),
        _Case(_github(checks="exit 1", list="exit 1"), **old),
        _Case(_github(), **due),
    ]


def _limits(**where: str) -> list[_Case]:
    """Return the timed and bare limits on the reads named by ``where``."""
    return [
        _Case(_github(**{key: limit for key in where}), bundle=_FAILED_RUN)
        for limit in (_TIMED, _BARE)
    ]


def _attempt_cases(read: str, *extra: _Case) -> list[_Case]:
    """Return the situations every attempt-scoped step shares."""
    return [
        _Case(_github(), bundle=_FAILED_RUN),
        _Case(bundle=_FAILED_RUN),
        _Case(_github(), bundle=_FAILED_RUN, state=_BACKOFF),
        *_limits(**{read: ""}),
        _Case(_github(**{read: _LATE}), options=_LATE_CALL, bundle=_FAILED_RUN),
        *extra,
    ]


def _resolution_cases(read: str) -> list[_Case]:
    """Return the situations of the two resolution steps."""
    return [
        _Case(_github(row=f"ci\\tfail\\t1m\\t{_RUN_URL}\\t")),
        _Case(_github(**{read: "exit 1"})),
        _Case(_github(), state=_BACKOFF),
        _Case(_github(limit="exit 1"), state=_DUE),
        *_limits(**{read: ""}),
    ]


def _wait_cases() -> list[_Case]:
    """Return the situations of the two wait scripts."""
    new_run = f"ci\\tpass\\t1s\\t{_RUN_URL}\\t"
    provider = (("expected-checks.txt", "a::CI\n"),)
    named = (("expected-checks.txt", "CI\n"),)
    return [
        _Case(_github(), bundle=named),
        _Case(_github(), bundle=provider),
        _Case(_github(graphql=_TIMED), bundle=provider),
        _Case(_github(rollup=_PENDING)),
        _Case(_github(row=new_run)),
        _Case(_github(row=new_run, view=_TIMED)),
        _Case(_github(base="base2")),
        _Case(_github(view="exit 1")),
        _Case(_github(view=_TIMED)),
        _Case(_github(view=_BARE)),
        _Case(_github(checks=_TIMED)),
        _Case(_github(url=_BARE)),
        _Case(_github(), state=_BACKOFF),
        _Case(_github(view=_LATE), options=_LATE_WAIT),
    ]


_CASES: dict[str, typ.Callable[[], list[_Case]]] = {
    "scrutineer-failed-log": lambda: _attempt_cases(
        "log",
        _Case(_github()),
        _Case(options=("--call-deadline", "1"), bundle=_FAILED_RUN),
    ),
    "scrutineer-recheck-attempt": lambda: _attempt_cases(
        "run",
        _Case(_github(base="base2")),
        _Case(_github(view=_TIMED)),
        _Case(_github(run="echo '{}'")),
        _Case(
            _github(
                run="""echo '{"attempt":1}'; echo 4102444800 > STATE/status-check.backoff"""
            )
        ),
    ),
    "scrutineer-resolve-commit-runs": lambda: [
        *_resolution_cases("list"),
        _Case(_github(list="echo '[]'")),
    ],
    "scrutineer-resolve-pr-runs": lambda: [
        *_resolution_cases("checks"),
        _Case(_github(view=_TIMED)),
    ],
    "scrutineer-review-threads": lambda: [_Case(_github(graphql=_THREADS))],
    "scrutineer-snapshot-attempt": lambda: _attempt_cases(
        "run",
        _Case(_github(run="echo '{}'")),
        _Case(_github(run="echo note >&2; echo '{}'"), bundle=_WATCH_CALL),
        _Case(
            _github(run="""echo note >&2; echo '{"status":"completed","attempt":1}'"""),
            options=("--watch-call", "WATCH"),
            bundle=_WATCH_CALL,
        ),
        _Case(
            _github(),
            options=("--watch-call", "WATCH"),
            bundle=_WATCH_CALL + _LEFT_BEHIND,
        ),
    ),
    "scrutineer-status-wait": _wait_cases,
    "scrutineer-stream-wait": lambda: [
        *_wait_cases(),
        _Case(_github(listen="echo 'HTTP 429: rate limit' >&2; exit 1")),
        _Case(_github(), options=("--expected-checks", "BUNDLE")),
        _Case(_github(listen=_GATED_LISTENER)),
    ],
    "scrutineer-verify-run": lambda: [
        _Case(_github()),
        _Case(_github(view="""echo '{"baseRefOid":"base2"}'""")),
        _Case(_github(view="""echo '{"baseRefOid":"base1"}'""")),
        _Case(_github(run="exit 1")),
        _Case(_github(), state=_BACKOFF),
        *_limits(run=""),
    ],
    "scrutineer-vk-watch": lambda: [_Case(_github())],
    "scrutineer-watch-run": lambda: [
        _Case(_github()),
        _Case(_github(watch="sleep 2; exit 1")),
        _Case(_github(), state=_BACKOFF),
        _Case(_github(checks="exit 1")),
        _Case(_github(checks=_TIMED)),
        _Case(_github(checks=_BARE)),
        _Case(_github(watch=_TIMED)),
        _Case(_github(watch=_BARE)),
        _Case(_github(watch=_LATE), options=_LATE_WAIT),
        _Case(_github(checks=_LATE), options=_LATE_WAIT),
        _Case(_github(), state=(("status-check.blocked", ""),)),
    ],
}

_COMMENTS = (
    '{"data":{"node":{"comments":{"nodes":[],"pageInfo":{"hasNextPage":false}}}}}'
)
_THREAD_PAGE = (
    '{"data":{"repository":{"pullRequest":{"reviewThreads":{"nodes":[{"id":"T",'
    '"isResolved":false,"comments":{"nodes":[],"pageInfo":{"hasNextPage":true,'
    '"endCursor":"c"}}}],"pageInfo":{"hasNextPage":false}}}}}}'
)
_THREADS = (
    f"case \"$*\" in *threadId=*) echo '{_COMMENTS}' ;; "
    f"*) echo '{_THREAD_PAGE}' ;; esac"
)


def test_every_script_has_situations_here() -> None:
    """A new script must join the write contract."""
    assert sorted(_CASES) == EXECUTABLES, (
        "every shipped executable must have write-contract cases here: "
        f"{sorted(_CASES)!r}, want {EXECUTABLES!r}"
    )


@pytest.mark.parametrize("name", EXECUTABLES)
def test_a_script_changes_exactly_what_it_lists(tmp_path: Path, name: str) -> None:
    """Nothing is written or removed unlisted, and nothing listed is missing."""
    written: set[str] = set()
    removed: set[str] = set()
    for number, case in enumerate([*_CASES[name](), *_leftovers()]):
        root = tmp_path / str(number)
        root.mkdir()
        made, gone = _effects(root, name, _placed(case, root))
        written |= made
        removed |= gone

    for heading, seen in (("Writes", written), ("Removes", removed)):
        listed = _listed(name, heading)
        unlisted = sorted(
            path for path in seen if not any(_matches(path, p) for p in listed)
        )
        unseen = [p for p in listed if not any(_matches(path, p) for path in seen)]
        assert (unlisted, unseen) == ([], []), outcome(
            tmp_path,
            None,
            f"{heading}: unlisted={unlisted} unseen={unseen}",
        )


def _placed(case: _Case, root: Path) -> _Case:
    """Fill ``WATCH``, ``BUNDLE``, ``STATE`` and ``SOON`` for this run."""
    call = str(root / "bundle" / "watch-call-1")
    paths = {
        "WATCH": call,
        "BUNDLE": str(root / "bundle"),
        "SOON": str(int(time.time()) + 2),
    }
    return dataclasses.replace(
        case,
        gh=case.gh.replace("STATE/", f"{root}/state/"),
        options=tuple(paths.get(o, o) for o in case.options),
        bundle=tuple((f, c.replace("WATCH", call)) for f, c in case.bundle),
    )
