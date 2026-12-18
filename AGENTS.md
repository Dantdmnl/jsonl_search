# Working on jsonl_search

These instructions apply to the entire repository.

## Repository map

- `jsonl_search.py` is the whole tool, kept as one file so it runs without installation. Sections in order: line reading (`parse_line`, `sniff_format`), flattening (`iter_values`), normalizers, aliases, the SQLite schema, the indexer (`_worker`, `build_index`), display, query SQL (`term_sql`, `query_sql`), `AppState`, the query parser, the REPL and `_dispatch`, and `main`.
- `run.ps1` (Windows PowerShell 5.1 and 7) and `run.sh` (bash) find Python, manage `.venv` and start the tool. `jsonl_search.cmd` starts `run.ps1` for double-click and drag-and-drop.
- `tests/test_jsonl_search.py` holds the unit and end-to-end tests; `tests/launcher_smoke.*` start the launchers in a temporary folder.
- `demo/make_demo_data.py` generates fictional demo data; a test indexes its output and compares the counts.
- `docs/` is the Zensical documentation site (`zensical.toml`, `.github/workflows/docs.yml`). `scripts/docs_screenshots.py` regenerates the terminal images in `docs/assets/` from demo data; run it after changing how results are shown. Update the docs page that describes a behaviour when you change that behaviour.
- `CHANGELOG.md` records every user-visible change.
- `scripts/release.py` is used by the release job in `.github/workflows/ci.yml`: pushing a tag `vX.Y.Z` on `main` publishes the release after the tests pass. Never create releases by hand.

## Constraints

- Never commit data, indexes or exports, and never use real personal data in tests. Tests generate their own files in temporary folders.
- The index layout is versioned by `INDEX_FORMAT`. Change it whenever the schema or the stored normalization changes, so old indexes ask for `reindex` instead of returning wrong results.
- Indexing and searching must normalize a value with the same function (`normalize`, and `normalize_fuzzy` for substring search). All normalizers return case-folded text.
- Record content is never Rich markup: render values with `Text(...)` or `escape(...)`.
- A failed or cancelled `index`/`reindex` must leave an existing index untouched; build in a temporary file and swap with `os.replace`.
- `run.ps1` and `jsonl_search.cmd` stay ASCII-only with CRLF line endings (`.gitattributes`), because Windows PowerShell 5.1 reads files without a BOM as ANSI.
- The dependency list appears in `pyproject.toml`, `run.ps1` and `run.sh`; a test keeps them equal. Bump `__version__` and add a `CHANGELOG.md` section together; a test checks that too.

## Verify

```text
python scripts/check.py              ruff, tests and the launcher smoke tests for this platform
python scripts/check.py --docs       also the strict docs build (needs pip install -e ".[dev,docs]")
```

On Windows this runs the launcher test in Windows PowerShell 5.1 and PowerShell 7; run
`./tests/launcher_smoke.sh` in WSL as well when `run.sh` changes. Record changes under `## Unreleased` in `CHANGELOG.md`.
