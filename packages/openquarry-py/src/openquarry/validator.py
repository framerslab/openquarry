"""OpenQuarry Draft 2020-12 JSON Schema validators for data, files, and directories."""

from __future__ import annotations

import datetime
import json
import re
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker

from .parser import parse_markdown, parse_yaml, strip_bom
from .schemas import load_schema

_RFC3339_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})$"
)

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}

_ROOT_MANIFESTS: tuple[tuple[str, str], ...] = (
    ("fabric.yaml", "fabric"),
    ("fabric.yml", "fabric"),
    ("catalogue.yaml", "catalogue"),
    ("catalogue.yml", "catalogue"),
    ("blocks-index.json", "blocks-index"),
)


@dataclass(frozen=True)
class ValidationIssue:
    """A single validation failure with its JSON Pointer path and message."""

    path: str
    message: str
    schema_path: str = ""

    def __str__(self) -> str:
        return f"{self.path} {self.message}"


@dataclass
class ValidationResult:
    """Outcome of validating a data structure or file."""

    valid: bool
    errors: list[ValidationIssue] = field(default_factory=list)
    file: str | None = None
    schema: str | None = None


def _build_format_checker() -> FormatChecker:
    checker = FormatChecker()

    @checker.checks("uuid", ValueError)
    def _check_uuid(value: object) -> bool:
        if not isinstance(value, str):
            return True
        parsed = uuid.UUID(value)
        return str(parsed) == value.lower()

    @checker.checks("date-time", ValueError)
    def _check_datetime(value: object) -> bool:
        if not isinstance(value, str):
            return True
        if not _RFC3339_DATETIME_RE.match(value):
            return False
        normalized = value
        if normalized.endswith(("Z", "z")):
            normalized = normalized[:-1] + "+00:00"
        datetime.datetime.fromisoformat(normalized)
        return True

    return checker


_FORMAT_CHECKER = _build_format_checker()


@lru_cache(maxsize=16)
def _validator_for(schema_name: str) -> Draft202012Validator:
    schema = load_schema(schema_name)
    return Draft202012Validator(schema, format_checker=_FORMAT_CHECKER)


def _format_pointer(parts: Any) -> str:
    items = [str(p).replace("~", "~0").replace("/", "~1") for p in parts]
    return "/" + "/".join(items) if items else "/"


def _find_cycles(links: dict[str, list[str]]) -> list[list[str]]:
    found: list[list[str]] = []
    settled: set[str] = set()
    path: list[str] = []
    place_on_path: dict[str, int] = {}
    followed: list[int] = []

    def enter(node: str) -> None:
        place_on_path[node] = len(path)
        path.append(node)
        followed.append(0)

    for start in links:
        if start in settled:
            continue
        enter(start)
        while path:
            top = len(path) - 1
            node = path[top]
            outgoing = links.get(node, [])
            if followed[top] == len(outgoing):
                path.pop()
                followed.pop()
                place_on_path.pop(node, None)
                settled.add(node)
                continue
            nxt = outgoing[followed[top]]
            followed[top] += 1
            if nxt in place_on_path:
                found.append([*path[place_on_path[nxt] :], nxt])
            elif nxt not in settled:
                enter(nxt)
    return found


def _catalogue_link_errors(catalogue: dict[str, Any]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []

    subject_at: dict[str, int] = {}
    subjects = catalogue.get("subjects", [])
    for idx, subject in enumerate(subjects):
        sid = subject["id"]
        if sid in subject_at:
            issues.append(
                ValidationIssue(
                    path=f"/subjects/{idx}/id",
                    message=f"is listed twice: {json.dumps(sid)}",
                )
            )
        else:
            subject_at[sid] = idx

    for idx, subject in enumerate(subjects):
        for at, broader_id in enumerate(subject.get("broader", [])):
            if broader_id not in subject_at:
                issues.append(
                    ValidationIssue(
                        path=f"/subjects/{idx}/broader/{at}",
                        message=f"names a subject the catalogue does not list: {json.dumps(broader_id)}",
                    )
                )

    entry_at: dict[str, int] = {}
    entries = catalogue.get("entries", [])
    for idx, entry in enumerate(entries):
        slug = entry["slug"]
        if slug in entry_at:
            issues.append(
                ValidationIssue(
                    path=f"/entries/{idx}/slug",
                    message=f"is listed twice: {json.dumps(slug)}",
                )
            )
        else:
            entry_at[slug] = idx

    for idx, entry in enumerate(entries):
        entry_subjects = entry.get("subjects", [])
        for at, sid in enumerate(entry_subjects):
            if sid not in subject_at:
                issues.append(
                    ValidationIssue(
                        path=f"/entries/{idx}/subjects/{at}",
                        message=f"names a subject the catalogue does not list: {json.dumps(sid)}",
                    )
                )
        home = entry.get("home")
        if home not in entry_subjects:
            allowed = ", ".join(json.dumps(s) for s in entry_subjects)
            issues.append(
                ValidationIssue(
                    path=f"/entries/{idx}/home",
                    message=f"must be one of the entry's subjects: {allowed}",
                )
            )
        for at, req_slug in enumerate(entry.get("requires", [])):
            if req_slug not in entry_at:
                issues.append(
                    ValidationIssue(
                        path=f"/entries/{idx}/requires/{at}",
                        message=f"names an entry the catalogue does not list: {json.dumps(req_slug)}",
                    )
                )

    broader_graph = {sid: subjects[idx].get("broader", []) for sid, idx in subject_at.items()}
    for cycle in _find_cycles(broader_graph):
        chain = " > ".join(json.dumps(n) for n in cycle)
        issues.append(
            ValidationIssue(
                path=f"/subjects/{subject_at[cycle[0]]}/broader",
                message=f"makes a circle: {chain}",
            )
        )

    requires_graph = {slug: entries[idx].get("requires", []) for slug, idx in entry_at.items()}
    for cycle in _find_cycles(requires_graph):
        chain = " > ".join(json.dumps(n) for n in cycle)
        issues.append(
            ValidationIssue(
                path=f"/entries/{entry_at[cycle[0]]}/requires",
                message=f"makes a circle: {chain}",
            )
        )

    return issues


def validate_data(data: Any, schema_name: str) -> ValidationResult:
    """Validate an in-memory Python object against a named OpenQuarry schema."""
    validator = _validator_for(schema_name)
    raw_errors = sorted(
        validator.iter_errors(data),
        key=lambda err: (list(err.absolute_path), err.message),
    )
    issues = [
        ValidationIssue(
            path=_format_pointer(err.absolute_path),
            message=err.message,
            schema_path=_format_pointer(err.absolute_schema_path),
        )
        for err in raw_errors
    ]

    if not issues and schema_name == "catalogue" and isinstance(data, dict):
        issues.extend(_catalogue_link_errors(data))

    return ValidationResult(valid=len(issues) == 0, errors=issues, schema=schema_name)


def infer_schema_for_file(path: str | Path) -> str | None:
    """Infer the OpenQuarry schema name from a file's name or extension."""
    p = Path(path)
    name = p.name.lower()
    if name in ("fabric.yaml", "fabric.yml"):
        return "fabric"
    if name in ("weave.yaml", "weave.yml"):
        return "weave"
    if name in ("loom.yaml", "loom.yml"):
        return "loom"
    if name in ("catalogue.yaml", "catalogue.yml"):
        return "catalogue"
    if name == "blocks-index.json":
        return "blocks-index"
    if p.suffix.lower() == ".md":
        return "thread"
    return None


def validate_file(
    path: str | Path,
    schema_name: str | None = None,
) -> ValidationResult:
    """Validate an OpenQuarry Markdown, YAML, or JSON file."""
    file_path = Path(path)
    resolved_schema = schema_name or infer_schema_for_file(file_path)
    if resolved_schema is None:
        return ValidationResult(
            valid=False,
            errors=[
                ValidationIssue(
                    path="/",
                    message=f"cannot infer OpenQuarry schema for {file_path.name!r}",
                )
            ],
            file=str(file_path),
        )

    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        return ValidationResult(
            valid=False,
            errors=[ValidationIssue(path="/", message=f"cannot be read: {exc}")],
            file=str(file_path),
            schema=resolved_schema,
        )

    suffix = file_path.suffix.lower()
    try:
        if suffix == ".md":
            parsed = parse_markdown(text)
            if not parsed.has_frontmatter or parsed.frontmatter is None:
                return ValidationResult(
                    valid=False,
                    errors=[
                        ValidationIssue(
                            path="/",
                            message="has no YAML frontmatter between two --- lines at the top",
                        )
                    ],
                    file=str(file_path),
                    schema=resolved_schema,
                )
            data: Any = parsed.frontmatter
        elif suffix == ".json":
            data = json.loads(strip_bom(text))
        else:
            data = parse_yaml(text)
    except (yaml.YAMLError, json.JSONDecodeError, ValueError) as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        kind = "JSON" if suffix == ".json" else "YAML"
        return ValidationResult(
            valid=False,
            errors=[ValidationIssue(path="/", message=f"cannot be read as {kind}: {first_line}")],
            file=str(file_path),
            schema=resolved_schema,
        )

    result = validate_data(data, resolved_schema)
    result.file = str(file_path)
    return result


def _walk_weaves(weaves_dir: Path) -> list[tuple[Path, str]]:
    discovered: list[tuple[Path, str]] = []
    for entry in sorted(weaves_dir.rglob("*")):
        if any(part in _SKIP_DIRS or part.startswith(".") for part in entry.relative_to(weaves_dir).parts):
            continue
        if not entry.is_file():
            continue
        lower = entry.name.lower()
        if lower in ("weave.yaml", "weave.yml"):
            discovered.append((entry, "weave"))
        elif lower in ("loom.yaml", "loom.yml"):
            discovered.append((entry, "loom"))
        elif entry.suffix.lower() == ".md":
            discovered.append((entry, "thread"))
    return discovered


def validate_directory(path: str | Path) -> list[ValidationResult]:
    """Validate an OpenQuarry project directory.

    Validates top-level ``fabric.yaml``, ``catalogue.yaml``, and
    ``blocks-index.json`` when present, and all ``weave.yaml``, ``loom.yaml``,
    and Markdown thread files under ``weaves/``. Also rejects duplicate thread
    ``id`` values across the directory.
    """
    root = Path(path)
    if not root.is_dir():
        raise NotADirectoryError(f"{root} is not a directory")

    targets: list[tuple[Path, str]] = []
    for filename, schema_name in _ROOT_MANIFESTS:
        candidate = root / filename
        if candidate.exists():
            targets.append((candidate, schema_name))

    weaves_dir = root / "weaves"
    if weaves_dir.is_dir():
        targets.extend(_walk_weaves(weaves_dir))

    results: list[ValidationResult] = []
    seen_thread_ids: dict[str, Path] = {}

    for file_path, schema_name in targets:
        res = validate_file(file_path, schema_name=schema_name)
        if schema_name == "thread" and res.valid:
            try:
                parsed = parse_markdown(file_path.read_text(encoding="utf-8"))
                tid = parsed.frontmatter.get("id") if parsed.frontmatter else None
                if isinstance(tid, str):
                    if tid in seen_thread_ids:
                        other_rel = seen_thread_ids[tid].relative_to(root).as_posix()
                        res.valid = False
                        res.errors.append(
                            ValidationIssue(
                                path="/id",
                                message=f"is already the id of {other_rel}: give this file its own id",
                            )
                        )
                    else:
                        seen_thread_ids[tid] = file_path
            except (OSError, yaml.YAMLError, ValueError):
                pass
        results.append(res)

    return results
