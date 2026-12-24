"""Read a manifest file from disk.

This is the YAML adapter in front of ``manifest.py``: it refuses keys that
would silently collapse, turns everything PyYAML can raise into
``ManifestError``, and hands the parsed document on for validation.
``scripts/install_sub_agents_cli.py`` is its caller.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from .manifest import parse_manifest
from .model import Manifest, ManifestError

_MERGE_TAG = "tag:yaml.org,2002:merge"
# PyYAML reads a bare ``=`` key as the string.
_VALUE_TAG = "tag:yaml.org,2002:value"


class _UniqueKeyLoader(yaml.SafeLoader):
    """Refuse a mapping whose written keys would collapse into one.

    Keys are compared as constructed, so ``yes`` and ``true``, or ``1`` and
    ``0x1``, collide as they would in the dictionary. The check precedes the
    expansion of merge keys, so overriding a merged value stays ordinary YAML.
    """

    def __init__(self, stream: str) -> None:
        """Track the mappings whose keys have been checked."""
        super().__init__(stream)
        self._checked: set[yaml.MappingNode] = set()

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        """Check the keys written in ``node``, then expand its merge keys.

        Every constructed or merged mapping passes through here, and only the
        first visit sees it before merged pairs are added to it.
        """
        if node not in self._checked:
            self._checked.add(node)
            self._require_distinct_keys(node)
        super().flatten_mapping(node)

    def _require_distinct_keys(self, node: yaml.MappingNode) -> None:
        """Compare the constructed values of the keys written in ``node``."""
        seen: set[object] = set()
        for key_node, _ in node.value:
            # A collection as a key is refused later, as unhashable.
            if not isinstance(key_node, yaml.ScalarNode) or key_node.tag == _MERGE_TAG:
                continue
            key = (
                key_node.value
                if key_node.tag == _VALUE_TAG
                else self.construct_object(key_node, deep=True)
            )
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"repeated key {key_node.value!r}", key_node.start_mark
                )
            seen.add(key)


# PyYAML reports syntax as YAMLError, but lets these out of its constructors for
# a scalar it cannot convert, such as an impossible date or ``!!bool x``.
_LOAD_ERRORS = (OSError, yaml.YAMLError, ValueError, LookupError, AttributeError)


def load_manifest(path: Path) -> Manifest:
    """Read and validate the manifest at ``path``.

    Raises
    ------
    ManifestError
        If the file cannot be read or parsed, or its content is invalid.
    """
    try:
        # A SafeLoader subclass: it constructs no arbitrary objects.
        document = yaml.load(  # noqa: S506
            path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader
        )
    except _LOAD_ERRORS as error:
        msg = f"cannot read the manifest {path}: {error}"
        raise ManifestError(msg) from error
    return parse_manifest(document)
