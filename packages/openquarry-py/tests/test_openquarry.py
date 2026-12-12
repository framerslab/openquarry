"""Tests for the OpenQuarry Python package."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

import openquarry
from openquarry import (
    list_schemas,
    load_schema,
    parse_markdown,
    validate_data,
    validate_directory,
    validate_file,
)
from openquarry.cli import main

REPO_ROOT = Path(__file__).resolve().parents[3]
REPO_SCHEMA_DIR = REPO_ROOT / "schema"


def test_bundled_schemas_match_repo_root() -> None:
    yaml_files = sorted(REPO_SCHEMA_DIR.glob("*.schema.yaml"))
    expected_names = [f.name[: -len(".schema.yaml")] for f in yaml_files]

    assert list_schemas() == expected_names
    for yaml_path, name in zip(yaml_files, expected_names):
        repo_schema = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        bundled_schema = load_schema(name)
        assert bundled_schema == repo_schema


def test_load_schema_returns_copy_and_rejects_unknown() -> None:
    first = load_schema("fabric")
    first["title"] = "Mutated"
    second = load_schema("fabric.schema.json")
    assert second["title"] == "FabricManifest"

    with pytest.raises(KeyError):
        load_schema("does-not-exist")


def test_parse_markdown_with_frontmatter_and_body() -> None:
    doc = (
        "\ufeff---\r\n"
        "id: 762b7f49-4399-427c-8e95-04803b68731e\r\n"
        "slug: sample-note\r\n"
        "title: Sample note\r\n"
        "version: 1.0.0\r\n"
        "contentType: markdown\r\n"
        "publishing:\r\n"
        "  status: draft\r\n"
        "  lastUpdated: 2026-12-12\r\n"
        "---\r\n\r\n"
        "# Heading\r\n\r\nBody text.\r\n"
    )
    parsed = parse_markdown(doc)
    assert parsed.has_frontmatter is True
    assert parsed.frontmatter is not None
    assert parsed.frontmatter["slug"] == "sample-note"
    assert parsed.frontmatter["publishing"]["lastUpdated"] == "2026-12-12"
    assert parsed.body.startswith("\r\n# Heading")


def test_parse_markdown_without_frontmatter() -> None:
    doc = "# Plain Markdown\n\nNo frontmatter block here.\n"
    parsed = parse_markdown(doc)
    assert parsed.has_frontmatter is False
    assert parsed.frontmatter is None
    assert parsed.body == doc


def test_parse_markdown_empty_and_non_mapping_frontmatter() -> None:
    empty = parse_markdown("---\n---\nHello\n")
    assert empty.has_frontmatter is True
    assert empty.frontmatter == {}
    assert empty.body == "Hello\n"

    with pytest.raises(ValueError, match="mapping"):
        parse_markdown("---\n- item-1\n- item-2\n---\nBody\n")


def test_validate_data_fabric_weave_loom_thread() -> None:
    assert validate_data({"format": "openquarry", "version": 2, "name": "Demo"}, "fabric").valid
    bad_fabric = validate_data({"format": "other", "version": 9}, "fabric")
    assert not bad_fabric.valid
    assert len(bad_fabric.errors) >= 2

    assert validate_data({"slug": "my-course", "title": "My Course", "kind": "course"}, "weave").valid
    assert not validate_data({"slug": "Bad Slug!", "title": "My Course"}, "weave").valid

    assert validate_data({"slug": "unit-1", "title": "Unit 1", "ordering": "manual"}, "loom").valid
    assert not validate_data({"slug": "unit-1", "title": "Unit 1", "ordering": "random"}, "loom").valid

    valid_thread = {
        "id": "762b7f49-4399-427c-8e95-04803b68731e",
        "slug": "first-lesson",
        "title": "First lesson",
        "version": "1.0.0",
        "contentType": "lesson",
    }
    assert validate_data(valid_thread, "thread").valid

    bad_uuid = {**valid_thread, "id": "not-a-uuid"}
    res = validate_data(bad_uuid, "thread")
    assert not res.valid
    assert any(issue.path == "/id" for issue in res.errors)

    bad_type = {**valid_thread, "contentType": "podcast"}
    assert not validate_data(bad_type, "thread").valid


def test_validate_data_catalogue_links_and_cycles() -> None:
    valid_cat = {
        "id": "demo-catalogue",
        "title": "Demo Catalogue",
        "subjects": [
            {"id": "math", "title": "Mathematics", "broader": []},
            {"id": "calculus", "title": "Calculus", "broader": ["math"]},
        ],
        "entries": [
            {
                "slug": "calc-1",
                "subjects": ["calculus"],
                "home": "calculus",
                "requires": [],
            },
            {
                "slug": "calc-2",
                "subjects": ["calculus"],
                "home": "calculus",
                "requires": ["calc-1"],
            },
        ],
    }
    assert validate_data(valid_cat, "catalogue").valid

    cyclic_cat = {
        "id": "cyclic-catalogue",
        "title": "Cyclic Catalogue",
        "subjects": [
            {"id": "a", "title": "A", "broader": ["b"]},
            {"id": "b", "title": "B", "broader": ["a"]},
        ],
        "entries": [
            {
                "slug": "e1",
                "subjects": ["a"],
                "home": "b",
                "requires": ["missing-entry"],
            }
        ],
    }
    res = validate_data(cyclic_cat, "catalogue")
    assert not res.valid
    messages = [str(err) for err in res.errors]
    assert any("makes a circle" in msg for msg in messages)
    assert any("must be one of the entry's subjects" in msg for msg in messages)
    assert any("names an entry the catalogue does not list" in msg for msg in messages)


def test_validate_data_blocks_index_datetime() -> None:
    valid_index = {
        "version": "1.0.0",
        "generatedAt": "2026-12-12T00:00:00Z",
        "stats": {
            "totalThreads": 1,
            "totalBlocks": 1,
            "totalTags": 1,
            "worthyBlocks": 1,
            "uniqueTags": 1,
        },
        "threads": {},
    }
    assert validate_data(valid_index, "blocks-index").valid

    invalid_index = {**valid_index, "generatedAt": "not-a-timestamp"}
    res = validate_data(invalid_index, "blocks-index")
    assert not res.valid
    assert any(issue.path == "/generatedAt" for issue in res.errors)


def test_validate_repo_templates() -> None:
    for template_name in ("course", "notes"):
        results = validate_directory(REPO_ROOT / "templates" / template_name)
        assert len(results) >= 4
        assert all(r.valid for r in results), [(r.file, r.errors) for r in results if not r.valid]


def test_validate_directory_detects_duplicate_thread_ids(tmp_path: Path) -> None:
    assert main(["init", str(tmp_path), "--kind", "notes"]) == 0
    first_note = tmp_path / "weaves/notes/getting-started/first-note.md"
    second_note = tmp_path / "weaves/notes/getting-started/second-note.md"
    second_note.write_text(first_note.read_text(encoding="utf-8"), encoding="utf-8")

    results = validate_directory(tmp_path)
    invalid = [r for r in results if not r.valid]
    assert len(invalid) == 1
    assert any("already the id of" in err.message for err in invalid[0].errors)


def test_cli_version_schemas_init_and_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["version"]) == 0
    assert openquarry.__version__ in capsys.readouterr().out

    assert main(["schemas"]) == 0
    schema_lines = capsys.readouterr().out.strip().splitlines()
    assert "thread" in schema_lines
    assert "weave" in schema_lines
    assert "loom" in schema_lines

    course_dir = tmp_path / "demo-course"
    assert main(["init", str(course_dir), "--kind", "course"]) == 0
    capsys.readouterr()
    assert main(["check", str(course_dir)]) == 0
    assert "all valid" in capsys.readouterr().out

    # Refuses non-empty directory without --force
    assert main(["init", str(course_dir), "--kind", "course"]) == 1
    capsys.readouterr()

    # Single file check: valid then invalid
    lesson_path = course_dir / "weaves/my-course/first-unit/first-lesson.md"
    assert main(["check", str(lesson_path)]) == 0
    capsys.readouterr()

    lesson_path.write_text("# Missing frontmatter\n", encoding="utf-8")
    assert main(["check", str(lesson_path)]) == 1
    assert "not ok" in capsys.readouterr().out

    # Empty directory check fails
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert main(["check", str(empty_dir)]) == 1
    capsys.readouterr()


def test_validate_file_bad_json(tmp_path: Path) -> None:
    bad_json = tmp_path / "blocks-index.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    res = validate_file(bad_json)
    assert not res.valid
    assert any("cannot be read as JSON" in err.message for err in res.errors)
