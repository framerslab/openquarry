"""The OpenQuarry format for Markdown knowledge bases and courses."""

from __future__ import annotations

__version__ = "0.1.0"

from .parser import ParsedMarkdown, parse_markdown
from .schemas import list_schemas, load_schema
from .validator import (
    ValidationIssue,
    ValidationResult,
    validate_data,
    validate_directory,
    validate_file,
)

__all__ = [
    "__version__",
    "ParsedMarkdown",
    "ValidationIssue",
    "ValidationResult",
    "list_schemas",
    "load_schema",
    "parse_markdown",
    "validate_data",
    "validate_directory",
    "validate_file",
]
