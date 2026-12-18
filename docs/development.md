# Development

This page is for people who change jsonl_search itself. To report a bug or suggest a feature,
open an [issue](https://github.com/Dantdmnl/jsonl_search/issues).

## Setup

Python 3.10 or later. From the repository root:

```text
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"      (Windows)
.venv/bin/python -m pip install -e ".[dev]"              (Linux, macOS)
```

This installs the tool with `ruff` and `coverage`. Never put real data in the repository:
`.gitignore` excludes `*.jsonl`, `*.ndjson` and indexes, and tests make their own files.

## Layout

| File | Contents |
| --- | --- |
| `jsonl_search.py` | The whole tool, one file so it runs without installation |
| `run.ps1`, `run.sh`, `jsonl_search.cmd` | Launchers: find Python, manage `.venv`, start the tool |
| `demo/make_demo_data.py` | Fictional demo data; see [Demo data](demo.md) |
| `scripts/docs_screenshots.py` | Remakes the terminal images in `docs/assets` |
| `tests/test_jsonl_search.py` | Unit and end-to-end tests |
| `tests/launcher_smoke.ps1`, `tests/launcher_smoke.sh` | Start the launchers in a temporary folder |

`jsonl_search.py` is ordered from input to output:

| Section | Main functions |
| --- | --- |
| Reading lines | `parse_line` turns one line into a record or a reason; `sniff_format` refuses compressed and UTF-16 files |
| Flattening | `iter_values` yields every `(path, text)` in a record |
| Normalizers | `_pick_normalizer` chooses a rule from the field name; `normalize` and `normalize_fuzzy` apply it |
| Aliases | `_make_aliases`, `resolve_field` |
| Indexer | `_worker` indexes one part of the file into a temporary database; `build_index` merges, sorts and swaps in the result |
| Queries | `term_sql` turns one term into SQL; `query_sql` intersects terms |
| State | `AppState` holds the open index, results and paging, and exports |
| Interface | `parse_terms`, `run_repl`, `_dispatch`, `main` |

## Index layout

The index is a SQLite database with four tables:

| Table | Contents |
| --- | --- |
| `entries` | `(field, value, offset)`, the primary key, stored as a `WITHOUT ROWID` table so it is its own index |
| `fields` | Field paths with their number, value count and count of values too long to index |
| `errors` | The first 100 unreadable lines: offset and reason |
| `_meta` | Format version, data file size and time, totals and build options |

`INDEX_FORMAT` in the code is the layout version. Change it whenever the tables or the stored
normalization change, so older indexes ask for `reindex` instead of giving wrong results.

## Rules

- Indexing and searching must normalize with the same function. All normalizers return
  case-folded text.
- Record content is never Rich markup: render values with `Text(...)` or `escape(...)`.
- A failed or cancelled index build leaves the existing index untouched.
- `run.ps1` and `jsonl_search.cmd` are ASCII-only with CRLF line endings, for Windows PowerShell
  5.1; `.gitattributes` takes care of the line endings.
- The dependency list is in `pyproject.toml`, `run.ps1` and `run.sh`; a test keeps them equal.
- Bump `__version__` together with a new section in `CHANGELOG.md`; a test checks that too.

## Checks

```text
python -m ruff check .
python -m unittest discover -s tests -v
powershell -NoProfile -ExecutionPolicy Bypass -File tests\launcher_smoke.ps1
pwsh -NoProfile -File tests\launcher_smoke.ps1
./tests/launcher_smoke.sh
```

CI (`.github/workflows/ci.yml`) runs the tests on Windows, Linux and macOS with Python 3.10, 3.12
and 3.14, and the launcher tests in Windows PowerShell 5.1, PowerShell 7 and bash. The coverage
floor in CI is low on purpose: workers and the piped sessions run in other processes and are not
measured, but the end-to-end tests exercise them.

## Terminal images

The images in `docs/assets` are made from demo data by the real command handler:

```text
python scripts/docs_screenshots.py
python scripts/docs_screenshots.py --only show
```

Run it after changing how results are shown, and commit the changed SVG files.
