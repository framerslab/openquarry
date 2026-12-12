"""Load bundled OpenQuarry Draft 2020-12 JSON Schemas."""

from __future__ import annotations

import copy
import json
from functools import lru_cache
from importlib import resources
from typing import Any

_SCHEMA_SUFFIX = ".schema.json"


def normalize_schema_name(name: str) -> str:
    """Normalize a schema name or filename alias to its canonical stem."""
    cleaned = name.strip()
    for suffix in (".schema.json", ".schema.yaml", ".json", ".yaml"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)]
            break
    return cleaned


@lru_cache(maxsize=1)
def _schema_index() -> dict[str, dict[str, Any]]:
    package_dir = resources.files(__name__)
    loaded: dict[str, dict[str, Any]] = {}
    for entry in package_dir.iterdir():
        if entry.name.endswith(_SCHEMA_SUFFIX):
            key = entry.name[: -len(_SCHEMA_SUFFIX)]
            loaded[key] = json.loads(entry.read_text(encoding="utf-8"))
    return loaded


def list_schemas() -> list[str]:
    """Return the sorted names of all bundled OpenQuarry JSON Schemas."""
    return sorted(_schema_index().keys())


def load_schema(name: str) -> dict[str, Any]:
    """Return a copy of the named bundled OpenQuarry JSON Schema.

    Accepts bare names (for example ``"thread"`` or ``"blocks-index"``) as well
    as filenames with ``.schema.json`` or ``.schema.yaml`` suffixes.
    """
    key = normalize_schema_name(name)
    schemas = _schema_index()
    if key not in schemas:
        available = ", ".join(sorted(schemas.keys()))
        raise KeyError(f"Unknown OpenQuarry schema {name!r}. Available schemas: {available}")
    return copy.deepcopy(schemas[key])


__all__ = ["list_schemas", "load_schema", "normalize_schema_name"]
