"""Command-line interface for the OpenQuarry Python package."""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from pathlib import Path
from typing import Sequence

from . import __version__
from .schemas import list_schemas
from .validator import ValidationResult, validate_directory, validate_file


def _render_course_files(thread_id: str) -> dict[str, str]:
    return {
        "fabric.yaml": "format: openquarry\nversion: 2\nname: My course\n",
        "weaves/my-course/weave.yaml": (
            "slug: my-course\n"
            "title: My course\n"
            "kind: course\n"
            "description: A course. Each folder under it is a unit, and each Markdown file a lesson, an exercise or an assessment.\n"
            "license: All rights reserved\n"
        ),
        "weaves/my-course/first-unit/loom.yaml": (
            "slug: first-unit\n"
            "title: First unit\n"
            "kind: unit\n"
            "summary: The first unit of the course.\n"
            "ordering: manual\n"
        ),
        "weaves/my-course/first-unit/first-lesson.md": (
            "---\n"
            f"id: {thread_id}\n"
            "slug: first-lesson\n"
            "title: First lesson\n"
            "summary: A lesson is one Markdown file with YAML frontmatter on top.\n"
            "version: 1.0.0\n"
            "contentType: lesson\n"
            "difficulty: beginner\n"
            "teaches:\n"
            "  - my-course/skill/first-skill\n"
            "publishing:\n"
            "  status: draft\n"
            "  license: All rights reserved\n"
            "---\n\n"
            "# First lesson\n\n"
            "Write the lesson here, then run `openquarry check` to validate every file.\n"
        ),
    }


def _render_notes_files(thread_id: str) -> dict[str, str]:
    return {
        "fabric.yaml": "format: openquarry\nversion: 2\nname: My notes\n",
        "weaves/notes/weave.yaml": (
            "slug: notes\n"
            "title: Notes\n"
            "description: A knowledge base. Each folder under it is a loom, and each Markdown file a note.\n"
            "license: All rights reserved\n"
        ),
        "weaves/notes/getting-started/loom.yaml": (
            "slug: getting-started\n"
            "title: Getting started\n"
            "summary: The first folder of notes.\n"
            "ordering: manual\n"
        ),
        "weaves/notes/getting-started/first-note.md": (
            "---\n"
            f"id: {thread_id}\n"
            "slug: first-note\n"
            "title: First note\n"
            "summary: A note is one Markdown file with YAML frontmatter on top.\n"
            "version: 1.0.0\n"
            "contentType: markdown\n"
            "taxonomy:\n"
            "  subjects: [getting-started]\n"
            "publishing:\n"
            "  status: draft\n"
            "  license: All rights reserved\n"
            "---\n\n"
            "# First note\n\n"
            "Write your note here, then run `openquarry check` to validate every file.\n"
        ),
    }


def _cmd_version() -> int:
    print(f"openquarry {__version__}")
    return 0


def _cmd_schemas() -> int:
    for name in list_schemas():
        print(name)
    return 0


def _ensure_safe_within(root_resolved: Path, target_path: Path) -> None:
    """Reject any symlink component or resolved path escaping root_resolved."""
    current = root_resolved
    rel_parts = target_path.relative_to(root_resolved).parts
    for part in rel_parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"refusing to write through symlink: {current}")
    resolved = target_path.resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"refusing to write outside target directory: {target_path}") from exc


def _cmd_init(target: Path, kind: str, force: bool) -> int:
    if target.exists() and not target.is_dir():
        print(f"openquarry init: {target} exists and is not a directory", file=sys.stderr)
        return 1

    if target.exists():
        non_git_entries = [entry for entry in target.iterdir() if entry.name != ".git"]
        if non_git_entries and not force:
            print(
                f"openquarry init: {target} is not empty (pass --force to add missing files)",
                file=sys.stderr,
            )
            return 1

    thread_id = str(uuid.uuid4())
    files = _render_course_files(thread_id) if kind == "course" else _render_notes_files(thread_id)

    target.mkdir(parents=True, exist_ok=True)
    root_resolved = target.resolve()

    # Pre-check all starter paths for symlink escapes or non-directory ancestor conflicts before writing.
    planned: list[tuple[str, Path, str]] = []
    for rel_path, content in files.items():
        full_path = root_resolved / rel_path
        try:
            _ensure_safe_within(root_resolved, full_path)
        except ValueError as exc:
            print(f"openquarry init: {exc}", file=sys.stderr)
            return 1
        ancestor = full_path.parent
        while ancestor != root_resolved:
            if ancestor.exists() and not ancestor.is_dir():
                print(
                    f"openquarry init: cannot create {rel_path}: {ancestor} exists and is not a directory",
                    file=sys.stderr,
                )
                return 1
            ancestor = ancestor.parent
        planned.append((rel_path, full_path, content))

    created: list[str] = []
    for rel_path, full_path, content in planned:
        try:
            full_path.parent.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            try:
                fd = os.open(full_path, flags, 0o644)
            except FileExistsError:
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
            created.append(rel_path)
        except OSError as exc:
            print(f"openquarry init: failed writing {rel_path}: {exc}", file=sys.stderr)
            if created:
                print(
                    f"openquarry init: already created {', '.join(created)} (re-run with --force after resolving)",
                    file=sys.stderr,
                )
            return 1

    for rel_path in created:
        print(f"created {rel_path}")
    print(f"Initialized OpenQuarry {kind} project in {target} ({len(created)} files created).")
    return 0


def _display_path(file_str: str | None, root: Path) -> str:
    if not file_str:
        return "<input>"
    p = Path(file_str)
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return p.as_posix()


def _print_results(results: list[ValidationResult], root: Path) -> int:
    if not results:
        print(
            "No OpenQuarry files found: expected fabric.yaml, catalogue.yaml, "
            "blocks-index.json or a weaves/ folder here."
        )
        return 1

    invalid = 0
    for result in results:
        label = _display_path(result.file, root)
        if result.valid:
            print(f"ok {label}")
            for warning in result.warnings:
                print(f"  warning: {warning}")
        else:
            invalid += 1
            print(f"not ok {label}")
            for issue in result.errors:
                print(f"  {issue}")
            for warning in result.warnings:
                print(f"  warning: {warning}")

    total = len(results)
    if invalid > 0:
        print(f"{invalid} of {total} files invalid.")
        return 1

    unit = "file" if total == 1 else "files"
    print(f"{total} {unit} checked, all valid.")
    return 0


def _cmd_check(target: Path) -> int:
    if not target.exists():
        print(f"openquarry check: {target} does not exist", file=sys.stderr)
        return 1

    if target.is_file():
        result = validate_file(target)
        return _print_results([result], target.parent)

    if target.is_dir():
        results = validate_directory(target)
        return _print_results(results, target)

    print(f"openquarry check: {target} is not a file or directory", file=sys.stderr)
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="openquarry",
        description="The OpenQuarry format for Markdown knowledge bases and courses.",
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"openquarry {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("version", help="Print the openquarry version.")
    subparsers.add_parser("schemas", help="List bundled OpenQuarry JSON Schemas.")

    init_parser = subparsers.add_parser(
        "init",
        help="Initialize an OpenQuarry notes or course project.",
    )
    init_parser.add_argument("dir", help="Directory to initialize.")
    init_parser.add_argument(
        "--kind",
        choices=("course", "notes"),
        default="notes",
        help="Project template kind (default: notes).",
    )
    init_parser.add_argument(
        "--force",
        action="store_true",
        help="Add missing starter files into a non-empty directory without overwriting.",
    )

    check_parser = subparsers.add_parser(
        "check",
        help="Validate an OpenQuarry file or project directory.",
    )
    check_parser.add_argument(
        "path",
        nargs="?",
        default=".",
        help="Path to an OpenQuarry file or directory (default: current directory).",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "version":
        return _cmd_version()
    if args.command == "schemas":
        return _cmd_schemas()
    if args.command == "init":
        return _cmd_init(Path(args.dir), kind=args.kind, force=args.force)
    if args.command == "check":
        return _cmd_check(Path(args.path))

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
