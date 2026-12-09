"""In-memory `GitReader` fixtures for the ADR serial namespace sweep.

`FakeReader` simulates the `GitReader` port from `adr_serial_sweep_model` from
simple mappings of refs, trees, introductions, ancestry, and file contents, so
the ordering and report logic runs without a Git repository. `make_fake_reader`
builds one, `commit_info` builds dated commits, and `sweep` re-exports the
production facade. `tests/test_adr_serial_sweep.py`,
`tests/test_adr_serial_sweep_properties.py`, and
`tests/test_adr_serial_sweep_report.py` consume these helpers.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
import sys

from adr_serial_sweep_test_support import SCRIPTS_DIRECTORY

if str(SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIRECTORY))

import adr_serial_sweep as sweep


class FakeReader:
    """An in-memory `sweep.GitReader` implementation for ordering tests."""

    def __init__(
        self,
        root: Path,
        *,
        tips: Iterable[tuple[str, str]] = (),
        trees: Mapping[str, Iterable[str]] | None = None,
        introductions: Mapping[
            tuple[str, str], Iterable[sweep.CommitInfo]
        ]
        | None = None,
        ancestry: Iterable[tuple[str, str]] = (),
        shallow: bool = False,
        files: Mapping[tuple[str, str], str] | None = None,
        detached_head: str | None = None,
        fail_introductions_for: str | None = None,
        fail_ancestry_for: tuple[str, str] | None = None,
    ) -> None:
        """Store the fake repository's refs, trees, and evidence.

        Parameters
        ----------
        root
            Root path reported by the ``root`` property.
        tips
            ``(ref, commit)`` pairs returned by `inventory`.
        trees
            Mapping of commit to the ADR paths in that tree.
        introductions
            Mapping of ``(revision, path)`` to introduction records.
            An absent key returns an empty tuple; a path named by
            ``fail_introductions_for`` raises `sweep.SweepError` instead.
        ancestry
            ``(ancestor, descendant)`` pairs returned by `is_ancestor`.
        shallow
            Value returned by `is_shallow`.
        files
            Mapping of ``(revision, path)`` to committed file contents.
            An absent key raises `sweep.SweepError`.
        detached_head
            Commit reported as a detached ``HEAD``, or ``None``.
        fail_introductions_for
            Path whose `introductions` lookup raises an injected
            `sweep.SweepError`, distinct from an unconfigured lookup.
        fail_ancestry_for
            ``(ancestor, descendant)`` pair whose `is_ancestor` lookup
            raises an injected `sweep.SweepError`.
        """
        self._root = root
        self._tips = tuple(
            sweep.RefTip(ref=ref, commit=commit) for ref, commit in tips
        )
        self._trees = {
            commit: tuple(paths) for commit, paths in (trees or {}).items()
        }
        self._introductions = {
            key: tuple(value)
            for key, value in (introductions or {}).items()
        }
        self._ancestry = set(ancestry)
        self._shallow = shallow
        self._files = dict(files or {})
        self._detached_head = detached_head
        self._fail_introductions_for = fail_introductions_for
        self._fail_ancestry_for = fail_ancestry_for

    @property
    def root(self) -> str:
        """Return the fake repository's root label.

        Returns
        -------
        str
            The root supplied to the constructor, as a display label.
        """
        return str(self._root)

    def inventory(self) -> sweep.RefInventory:
        """Return the configured refs and counts.

        Returns
        -------
        sweep.RefInventory
            Tips, detached HEAD, local and remote counts, and remote names.
        """
        local_count = sum(
            1 for tip in self._tips if tip.ref.startswith("refs/heads/")
        )
        remote_count = len(self._tips) - local_count
        remote_names = tuple(
            sorted(
                {
                    tip.ref[len("refs/remotes/") :].split("/", 1)[0]
                    for tip in self._tips
                    if tip.ref.startswith("refs/remotes/")
                    and "/" in tip.ref[len("refs/remotes/") :]
                }
            )
        )
        return sweep.RefInventory(
            tips=self._tips,
            detached_head=self._detached_head,
            local_count=local_count,
            remote_count=remote_count,
            remote_names=remote_names,
        )

    def adr_paths_at(self, commit: str) -> tuple[str, ...]:
        """Return the configured tree for ``commit``.

        Parameters
        ----------
        commit
            Commit whose tree is requested.

        Returns
        -------
        tuple of str
            Configured paths, or an empty tuple when none are configured.
        """
        return self._trees.get(commit, ())

    def introductions(
        self, revision: str, path: str
    ) -> tuple[sweep.CommitInfo, ...]:
        """Return the configured introduction commits for a revision and path.

        Parameters
        ----------
        revision
            Revision passed to the production port.
        path
            ADR path being resolved.

        Returns
        -------
        tuple of sweep.CommitInfo
            Configured introductions, or an empty tuple.

        Raises
        ------
        sweep.SweepError
            When ``path`` was named by ``fail_introductions_for``.
        """
        if self._fail_introductions_for == path:
            raise sweep.SweepError(
                f"git log {revision} -- {path} failed with status 128"
            )
        return self._introductions.get((revision, path), ())

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        """Return whether the configured ancestry contains this pair.

        Parameters
        ----------
        ancestor
            Candidate ancestor commit.
        descendant
            Candidate descendant commit.

        Returns
        -------
        bool
            ``True`` when the pair was configured as ancestry.

        Raises
        ------
        sweep.SweepError
            When the pair was named by ``fail_ancestry_for``.
        """
        if self._fail_ancestry_for == (ancestor, descendant):
            raise sweep.SweepError(
                "git merge-base --is-ancestor "
                f"{ancestor} {descendant} failed with status 128"
            )
        return (ancestor, descendant) in self._ancestry

    def is_shallow(self) -> bool:
        """Return the configured shallow flag.

        Returns
        -------
        bool
            The value supplied to the constructor.
        """
        return self._shallow

    def file_text(self, revision: str, path: str) -> str:
        """Return the configured file contents for a revision and path.

        Parameters
        ----------
        revision
            Revision passed to the production port.
        path
            ADR path being read.

        Returns
        -------
        str
            The configured committed contents.

        Raises
        ------
        sweep.SweepError
            When the ``(revision, path)`` pair is not configured.
        """
        key = (revision, path)
        if key not in self._files:
            raise sweep.SweepError(
                f"git show {revision}:{path} failed with status 128"
            )
        return self._files[key]


def commit_info(
    commit: str,
    author_date: str,
    committer_date: str | None = None,
) -> sweep.CommitInfo:
    """Build a `CommitInfo` from ISO-8601 date strings.

    Parameters
    ----------
    commit
        Commit object ID.
    author_date
        ISO-8601 author date.
    committer_date
        ISO-8601 committer date. When omitted, the author date is used.

    Returns
    -------
    sweep.CommitInfo
        The parsed commit record.
    """
    return sweep.CommitInfo(
        commit=commit,
        author_datetime=datetime.fromisoformat(author_date),
        committer_datetime=datetime.fromisoformat(
            committer_date or author_date
        ),
    )


def make_fake_reader(
    root: Path,
    *,
    refs: Mapping[str, str],
    trees: Mapping[str, Iterable[str]],
    introductions: Mapping[tuple[str, str], Iterable[sweep.CommitInfo]]
    | None = None,
    ancestry: Iterable[tuple[str, str]] = (),
    shallow: bool = False,
    files: Mapping[tuple[str, str], str] | None = None,
    detached_head: str | None = None,
    fail_introductions_for: str | None = None,
    fail_ancestry_for: tuple[str, str] | None = None,
) -> FakeReader:
    """Build a `FakeReader` from simple mappings.

    Parameters
    ----------
    root
        Root path reported by the reader.
    refs
        Mapping of ref name to commit.
    trees
        Mapping of commit to ADR paths.
    introductions
        Mapping of ``(revision, path)`` to introduction records.
    ancestry
        ``(ancestor, descendant)`` pairs.
    shallow
        Shallow-history flag.
    files
        Mapping of ``(revision, path)`` to committed contents.
    detached_head
        Detached ``HEAD`` commit, or ``None``.
    fail_introductions_for
        Path whose introduction lookup raises an injected error.
    fail_ancestry_for
        ``(ancestor, descendant)`` pair whose ancestry lookup raises an
        injected error.

    Returns
    -------
    FakeReader
        A reader backed by the supplied mappings.
    """
    return FakeReader(
        root,
        tips=tuple(refs.items()),
        trees=trees,
        introductions=introductions,
        ancestry=ancestry,
        shallow=shallow,
        files=files,
        detached_head=detached_head,
        fail_introductions_for=fail_introductions_for,
        fail_ancestry_for=fail_ancestry_for,
    )