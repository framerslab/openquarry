"""YAML frontmatter and Markdown parser for OpenQuarry threads."""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from typing import Any

import yaml

_FRONTMATTER_RE = re.compile(
    r"^---\r?\n(?P<yaml>[\s\S]*?)\r?\n---(?:\r?\n|$)"
)
_EMPTY_FRONTMATTER_RE = re.compile(r"^---\r?\n---(?:\r?\n|$)")

_MAX_NORMALIZE_NODES = 100_000


class _YAML12SafeLoader(yaml.SafeLoader):
    """YAML SafeLoader using YAML 1.2 boolean rules (only true/false, not on/off/yes/no)."""


# Remove YAML 1.1 bool implicit resolvers (yes/no/on/off) and replace with YAML 1.2 true/false.
for _ch, _resolvers in list(_YAML12SafeLoader.yaml_implicit_resolvers.items()):
    _YAML12SafeLoader.yaml_implicit_resolvers[_ch] = [
        (tag, regexp) for tag, regexp in _resolvers if tag != "tag:yaml.org,2002:bool"
    ]

_YAML12SafeLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


@dataclass(frozen=True)
class ParsedMarkdown:
    """Result of parsing an OpenQuarry Markdown file."""

    frontmatter: dict[str, Any] | None
    body: str
    has_frontmatter: bool


def strip_bom(text: str) -> str:
    """Remove a leading UTF-8 byte-order mark if present."""
    return text[1:] if text.startswith("\ufeff") else text


def normalize_yaml_dates(value: Any, *, max_nodes: int = _MAX_NORMALIZE_NODES) -> Any:
    """Convert YAML-parsed date/datetime scalars to ISO 8601 strings.

    Guards against cyclic YAML aliases and alias-expansion bombs by tracking
    active ancestor container IDs and bounding total visited nodes.
    """
    visited_nodes = 0
    active: set[int] = set()

    def _walk(node: Any) -> Any:
        nonlocal visited_nodes
        visited_nodes += 1
        if visited_nodes > max_nodes:
            raise ValueError("YAML document exceeds maximum allowed structure size")

        if isinstance(node, (datetime.datetime, datetime.date)):
            return node.isoformat()

        if isinstance(node, list):
            nid = id(node)
            if nid in active:
                raise ValueError("YAML document contains a cyclic alias")
            active.add(nid)
            try:
                return [_walk(item) for item in node]
            finally:
                active.remove(nid)

        if isinstance(node, dict):
            nid = id(node)
            if nid in active:
                raise ValueError("YAML document contains a cyclic alias")
            active.add(nid)
            try:
                return {k: _walk(v) for k, v in node.items()}
            finally:
                active.remove(nid)

        return node

    return _walk(value)


def parse_yaml(text: str) -> Any:
    """Parse a YAML document safely (YAML 1.2 bools) and normalize date scalars to strings."""
    parsed = yaml.load(strip_bom(text), Loader=_YAML12SafeLoader)
    return normalize_yaml_dates(parsed)


def parse_markdown(text: str) -> ParsedMarkdown:
    """Split an OpenQuarry Markdown document into frontmatter dict and body.

    When no leading ``---`` frontmatter block is present, returns
    ``ParsedMarkdown(frontmatter=None, body=text, has_frontmatter=False)``.
    Raises ``ValueError`` if the frontmatter block does not decode to a YAML
    mapping or contains cyclic/excessive aliases, and ``yaml.YAMLError`` if
    the YAML is malformed.
    """
    cleaned = strip_bom(text)

    empty_match = _EMPTY_FRONTMATTER_RE.match(cleaned)
    if empty_match:
        return ParsedMarkdown(
            frontmatter={},
            body=cleaned[empty_match.end() :],
            has_frontmatter=True,
        )

    match = _FRONTMATTER_RE.match(cleaned)
    if not match:
        return ParsedMarkdown(frontmatter=None, body=cleaned, has_frontmatter=False)

    raw_yaml = match.group("yaml")
    body = cleaned[match.end() :]
    parsed = parse_yaml(raw_yaml)

    if parsed is None:
        return ParsedMarkdown(frontmatter={}, body=body, has_frontmatter=True)

    if not isinstance(parsed, dict):
        raise ValueError("YAML frontmatter must decode to a mapping")

    return ParsedMarkdown(frontmatter=parsed, body=body, has_frontmatter=True)
