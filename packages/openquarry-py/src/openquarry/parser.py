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


@dataclass(frozen=True)
class ParsedMarkdown:
    """Result of parsing an OpenQuarry Markdown file."""

    frontmatter: dict[str, Any] | None
    body: str
    has_frontmatter: bool


def strip_bom(text: str) -> str:
    """Remove a leading UTF-8 byte-order mark if present."""
    return text[1:] if text.startswith("\ufeff") else text


def normalize_yaml_dates(value: Any) -> Any:
    """Convert YAML-parsed date/datetime scalars to ISO 8601 strings.

    PyYAML converts unquoted ISO dates into ``datetime.date`` or
    ``datetime.datetime`` instances, whereas OpenQuarry JSON Schemas model
    timestamps and dates as strings.
    """
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, list):
        return [normalize_yaml_dates(item) for item in value]
    if isinstance(value, dict):
        return {k: normalize_yaml_dates(v) for k, v in value.items()}
    return value


def parse_yaml(text: str) -> Any:
    """Parse a YAML document safely and normalize date scalars to strings."""
    parsed = yaml.safe_load(strip_bom(text))
    return normalize_yaml_dates(parsed)


def parse_markdown(text: str) -> ParsedMarkdown:
    """Split an OpenQuarry Markdown document into frontmatter dict and body.

    When no leading ``---`` frontmatter block is present, returns
    ``ParsedMarkdown(frontmatter=None, body=text, has_frontmatter=False)``.
    Raises ``ValueError`` if the frontmatter block does not decode to a YAML
    mapping, and ``yaml.YAMLError`` if the YAML is malformed.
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
    parsed = normalize_yaml_dates(yaml.safe_load(raw_yaml))

    if parsed is None:
        return ParsedMarkdown(frontmatter={}, body=body, has_frontmatter=True)

    if not isinstance(parsed, dict):
        raise ValueError("YAML frontmatter must decode to a mapping")

    return ParsedMarkdown(frontmatter=parsed, body=body, has_frontmatter=True)
