"""OpenQuarry Draft 2020-12 JSON Schema validators for data, files, and directories."""

from __future__ import annotations

import datetime
import json
import os
import re
import stat
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker

from .parser import parse_markdown, parse_yaml, strip_bom
from .schemas import load_schema, normalize_schema_name

_RFC3339_DATETIME_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})[Tt ](?P<time>\d{2}:\d{2}:\d{2})"
    r"(?:\.(?P<frac>\d+))?"
    r"(?P<tz>[Zz]|(?P<sign>[+-])(?P<tz_h>\d{2}):(?P<tz_m>\d{2}))$"
)

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}

_ROOT_MANIFESTS: tuple[tuple[str, str], ...] = (
    ("fabric.yaml", "fabric"),
    ("fabric.yml", "fabric"),
    ("catalogue.yaml", "catalogue"),
    ("catalogue.yml", "catalogue"),
    ("blocks-index.json", "blocks-index"),
)

_DEPRECATED_BLOCKS_INDEX_KEYS = ("strands", "totalStrands")


@dataclass(frozen=True)
class ValidationIssue:
    """A single validation failure with its JSON Pointer path and message."""

    path: str
    message: str
    schema_path: str = ""

    def __str__(self) -> str:
        prefix = self.path if self.path else "/"
        return f"{prefix} {self.message}"


@dataclass
class ValidationResult:
    """Outcome of validating a data structure or file."""

    valid: bool
    errors: list[ValidationIssue] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    file: str | None = None
    schema: str | None = None


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"invalid JSON constant: {token}")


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
        match = _RFC3339_DATETIME_RE.match(value)
        if not match:
            return False
        tz = match.group("tz")
        if tz in ("Z", "z"):
            tz_norm = "+00:00"
        else:
            tz_h = int(match.group("tz_h"))
            tz_m = int(match.group("tz_m"))
            if tz_h > 23 or tz_m > 59:
                return False
            tz_norm = f"{match.group('sign')}{tz_h:02d}:{tz_m:02d}"
        frac = match.group("frac")
        frac_norm = ""
        if frac is not None:
            # Python 3.10 fromisoformat only supports 3 or 6 fractional digits; pad/truncate to 6.
            frac_norm = "." + (frac[:6].ljust(6, "0"))
        iso_str = f"{match.group('date')}T{match.group('time')}{frac_norm}{tz_norm}"
        datetime.datetime.fromisoformat(iso_str)
        return True

    return checker


_FORMAT_CHECKER = _build_format_checker()


@lru_cache(maxsize=16)
def _validator_for(schema_name: str) -> Draft202012Validator:
    canonical = normalize_schema_name(schema_name)
    schema = load_schema(canonical)
    return Draft202012Validator(schema, format_checker=_FORMAT_CHECKER)


def _format_pointer(parts: Any) -> str:
    items = [str(p).replace("~", "~0").replace("/", "~1") for p in parts]
    return "/" + "/".join(items) if items else ""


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


def _deprecation_warnings(data: Any, canonical_schema: str) -> list[str]:
    warnings: list[str] = []
    if canonical_schema == "blocks-index" and isinstance(data, dict):
        if "strands" in data:
            warnings.append("deprecated field 'strands' in blocks-index.json; rename to 'threads'")
        stats = data.get("stats")
        if isinstance(stats, dict) and "totalStrands" in stats:
            warnings.append(
                "deprecated field 'stats.totalStrands' in blocks-index.json; rename to 'stats.totalThreads'"
            )
    return warnings


def validate_data(data: Any, schema_name: str) -> ValidationResult:
    """Validate an in-memory Python object against a named OpenQuarry schema."""
    canonical = normalize_schema_name(schema_name)
    validator = _validator_for(canonical)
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

    if not issues and canonical == "catalogue" and isinstance(data, dict):
        issues.extend(_catalogue_link_errors(data))

    warnings = _deprecation_warnings(data, canonical)
    return ValidationResult(
        valid=len(issues) == 0,
        errors=issues,
        warnings=warnings,
        schema=canonical,
    )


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


def _read_regular_utf8(file_path: Path) -> str:
    st = os.stat(file_path)
    if not stat.S_ISREG(st.st_mode):
        raise OSError("not a regular file")
    return file_path.read_text(encoding="utf-8")


def _parse_file_data(file_path: Path, text: str) -> tuple[Any, list[ValidationIssue]]:
    suffix = file_path.suffix.lower()
    if suffix == ".md":
        parsed = parse_markdown(text)
        if not parsed.has_frontmatter or parsed.frontmatter is None:
            return None, [
                ValidationIssue(
                    path="/",
                    message="has no YAML frontmatter between two --- lines at the top",
                )
            ]
        return parsed.frontmatter, []
    if suffix == ".json":
        return json.loads(strip_bom(text), parse_constant=_reject_json_constant), []
    return parse_yaml(text), []


def _validate_file_with_data(
    path: str | Path,
    schema_name: str | None = None,
) -> tuple[ValidationResult, Any]:
    file_path = Path(path)
    resolved_schema = (
        normalize_schema_name(schema_name)
        if schema_name is not None
        else infer_schema_for_file(file_path)
    )
    if resolved_schema is None:
        return (
            ValidationResult(
                valid=False,
                errors=[
                    ValidationIssue(
                        path="/",
                        message=f"cannot infer OpenQuarry schema for {file_path.name!r}",
                    )
                ],
                file=str(file_path),
            ),
            None,
        )

    try:
        text = _read_regular_utf8(file_path)
    except (OSError, UnicodeDecodeError) as exc:
        return (
            ValidationResult(
                valid=False,
                errors=[ValidationIssue(path="/", message=f"cannot be read: {exc}")],
                file=str(file_path),
                schema=resolved_schema,
            ),
            None,
        )

    suffix = file_path.suffix.lower()
    try:
        data, parse_errors = _parse_file_data(file_path, text)
    except (yaml.YAMLError, json.JSONDecodeError, ValueError) as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        kind = "JSON" if suffix == ".json" else "YAML"
        return (
            ValidationResult(
                valid=False,
                errors=[ValidationIssue(path="/", message=f"cannot be read as {kind}: {first_line}")],
                file=str(file_path),
                schema=resolved_schema,
            ),
            None,
        )

    if parse_errors:
        return (
            ValidationResult(
                valid=False,
                errors=parse_errors,
                file=str(file_path),
                schema=resolved_schema,
            ),
            None,
        )

    result = validate_data(data, resolved_schema)
    result.file = str(file_path)
    return result, data


def validate_file(
    path: str | Path,
    schema_name: str | None = None,
) -> ValidationResult:
    """Validate an OpenQuarry Markdown, YAML, or JSON file."""
    result, _ = _validate_file_with_data(path, schema_name=schema_name)
    return result


def _walk_weaves(weaves_dir: Path) -> list[tuple[Path, str]]:
    discovered: list[tuple[Path, str]] = []
    for entry in sorted(weaves_dir.rglob("*")):
        rel_parts = entry.relative_to(weaves_dir).parts
        # Skip known hidden/tooling parent directories, but do not silently ignore recognized files.
        if any(part in _SKIP_DIRS or part.startswith(".") for part in rel_parts[:-1]):
            continue
        if entry.is_dir() and not entry.is_symlink():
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
    ``id`` values (case-insensitive) and cross-checks ``catalogue.yaml``
    entries against discovered weave slugs.
    """
    root = Path(path)
    if not root.is_dir():
        raise NotADirectoryError(f"{root} is not a directory")

    targets: list[tuple[Path, str]] = []
    for filename, schema_name in _ROOT_MANIFESTS:
        candidate = root / filename
        if candidate.exists() or candidate.is_symlink():
            targets.append((candidate, schema_name))

    weaves_dir = root / "weaves"
    results: list[ValidationResult] = []

    if weaves_dir.exists() or weaves_dir.is_symlink():
        if weaves_dir.is_dir():
            targets.extend(_walk_weaves(weaves_dir))
        else:
            results.append(
                ValidationResult(
                    valid=False,
                    errors=[ValidationIssue(path="/", message="weaves must be a directory")],
                    file=str(weaves_dir),
                )
            )

    seen_thread_ids: dict[str, Path] = {}
    weave_slugs: dict[str, list[tuple[Path, ValidationResult]]] = {}
    catalogue_entries: list[tuple[ValidationResult, dict[str, Any]]] = []

    for file_path, schema_name in targets:
        res, data = _validate_file_with_data(file_path, schema_name=schema_name)

        if schema_name == "thread" and res.valid and isinstance(data, dict):
            try:
                rel_parts = file_path.relative_to(root).parts
                if "strands" in rel_parts:
                    res.warnings.append(
                        "legacy 'strands/' folder layout detected; move files directly under the loom folder"
                    )
            except ValueError:
                pass

            tid = data.get("id")
            if isinstance(tid, str):
                norm_tid = tid.lower()
                if norm_tid in seen_thread_ids:
                    other_rel = seen_thread_ids[norm_tid].relative_to(root).as_posix()
                    res.valid = False
                    res.errors.append(
                        ValidationIssue(
                            path="/id",
                            message=f"is already the id of {other_rel}: give this file its own id",
                        )
                    )
                else:
                    seen_thread_ids[norm_tid] = file_path

        elif schema_name == "weave" and res.valid and isinstance(data, dict):
            slug = data.get("slug")
            if isinstance(slug, str):
                weave_slugs.setdefault(slug, []).append((file_path, res))

        elif schema_name == "catalogue" and res.valid and isinstance(data, dict):
            catalogue_entries.append((res, data))

        results.append(res)

    # Cross-check catalogue entries against discovered weave slugs (when catalogue.yaml is present).
    if catalogue_entries:
        for slug, occurrences in weave_slugs.items():
            if len(occurrences) > 1:
                first_rel = occurrences[0][0].relative_to(root).as_posix()
                for dup_path, dup_res in occurrences[1:]:
                    dup_res.valid = False
                    dup_res.errors.append(
                        ValidationIssue(
                            path="/slug",
                            message=f"duplicates weave slug {json.dumps(slug)} already defined in {first_rel}",
                        )
                    )

        for cat_res, cat_data in catalogue_entries:
            listed_slugs: set[str] = set()
            for idx, entry in enumerate(cat_data.get("entries", [])):
                slug = entry.get("slug")
                if isinstance(slug, str):
                    listed_slugs.add(slug)
                    if slug not in weave_slugs:
                        cat_res.valid = False
                        cat_res.errors.append(
                            ValidationIssue(
                                path=f"/entries/{idx}/slug",
                                message=f"names a weave not found under weaves/: {json.dumps(slug)}",
                            )
                        )
            for slug in sorted(weave_slugs):
                if slug not in listed_slugs:
                    cat_res.valid = False
                    cat_res.errors.append(
                        ValidationIssue(
                            path="/entries",
                            message=f"omits weave present under weaves/: {json.dumps(slug)}",
                        )
                    )

    return results
