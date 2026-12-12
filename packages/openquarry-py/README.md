# openquarry

The Python library and CLI for the [OpenQuarry](https://openquarry.dev) format: Markdown knowledge bases and courses organized into fabrics, weaves, looms, and threads.

`openquarry` bundles the OpenQuarry Draft 2020-12 JSON Schemas directly in the package so validation works offline with zero external fetches.

## Install

```bash
pip install openquarry
```

## CLI Usage

Initialize a new OpenQuarry knowledge base or course, list bundled schemas, and check files or directories:

```bash
# Start a notes fabric or a course fabric
openquarry init my-notes --kind notes
openquarry init my-course --kind course

# Validate a project directory or a single file
openquarry check my-course
openquarry check my-course/weaves/my-course/first-unit/first-lesson.md

# List bundled JSON Schemas
openquarry schemas

# Show package version
openquarry version
```

`openquarry check` exits with `0` when all checked files are valid and `1` when any file has validation errors.

## Python API

```python
from openquarry import (
    list_schemas,
    load_schema,
    parse_markdown,
    validate_data,
    validate_directory,
    validate_file,
)

# Inspect bundled Draft 2020-12 JSON Schemas
print(list_schemas())
thread_schema = load_schema("thread")

# Parse Markdown YAML frontmatter and body
parsed = parse_markdown("""---
id: 762b7f49-4399-427c-8e95-04803b68731e
slug: first-lesson
title: First lesson
version: 1.0.0
contentType: lesson
---

# First lesson
""")

# Validate structured data against a named schema
result = validate_data(parsed.frontmatter, "thread")
assert result.valid, result.errors

# Validate a single file or an entire OpenQuarry project folder
file_result = validate_file("my-course/fabric.yaml")
project_results = validate_directory("my-course")
```

## Links

- Format specification and schema host: [openquarry.dev](https://openquarry.dev)
- Courses built on OpenQuarry: [quarry.school](https://quarry.school)
- Source repository: [github.com/framerslab/openquarry](https://github.com/framerslab/openquarry)

## License

MIT
