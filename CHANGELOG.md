# Changelog

## Unreleased

### Added

- `CONTRIBUTING.md`, a code of conduct and issue templates that warn against posting personal data.
- `scripts/check.py` runs the same checks as CI on your machine.

### Changed

- A tidier working folder: ruff, coverage and the documentation build write to one ignored `.cache/` folder, the documentation tools are the `docs` extra in `pyproject.toml` instead of `requirements/docs.txt` and a separate `.venv-docs`, and the contributing guide and code of conduct live in `.github/`.

## 1.2.0 - 2026-12-18

This release changes the index format. Run `reindex` once on existing indexes; the tool asks for it.

### Added

- Every field is indexed, at any depth: fields are discovered while indexing instead of from a sample of the first records, so a field that first appears on the last line is still searchable.
- Nested objects and arrays are searchable with dotted paths (`address.city`, `orders.sku`); a unique leaf name works as a shorthand (`city`).
- Numbers and booleans are indexed (`age:42`, `active:true`).
- `any:value` searches every field at once; `~any:value` does a substring search across every field.
- `errors [N]` lists unreadable lines with their byte offset, the reason and the start of the line.
- `fields` shows how many values each field has and how many were too long to index; `info` reports unreadable lines, Windows-1252 lines, skipped long values and records without values.
- `--max-value-length N` (default 1024, 0 = no limit) and `--skip-fields PATTERNS` replace the fixed list of field names that were silently skipped.
- Commands can be piped in, one per line, for scripts and terminals without a full console.
- `demo/make_demo_data.py` generates a large, entirely fictional demo file full of awkward real-world cases, and prints queries that match it.
- `jsonl_search.cmd` starts the Windows launcher by double-click or drag-and-drop.
- A documentation website built with Zensical from `docs/`, published on GitHub Pages, with terminal images made from demo data by `scripts/docs_screenshots.py`. The README is now a short overview that links to it.
- A disclaimer and legal notice (`docs/disclaimer.md`, summarized in the README) on liability and the GDPR (AVG) obligations of whoever searches personal data.
- Releases are published by GitHub Actions when a version tag is pushed, after every test passed on it, with the changelog section as release notes.
- `export --redact` accepts a whole object (`--redact address`) as well as single fields.
- The result table shows nested values as their own columns (`address.city`) and picks as many columns as fit the terminal width.
- Unit and end-to-end tests, a CI matrix for Windows, Linux and macOS on Python 3.10, 3.12 and 3.14, and `pyproject.toml`.

### Fixed

- The Windows launcher reported "Python 3.10+ not found" when `python` was not on `PATH`, even with a working virtual environment. It now reuses a healthy `.venv`, finds Python through `py`, the registry and the default install folders, skips the Microsoft Store alias, and rebuilds a `.venv` whose base Python was removed or upgraded. Both launchers gained `--recreate-venv`.
- Records were missed:
  - the first record of a file with a UTF-8 byte order mark;
  - names in Cyrillic, Greek, Arabic, CJK and other non-Latin scripts (accent stripping removed every non-ASCII character);
  - values on lines that are not valid UTF-8, which were indexed with replacement characters;
  - "one object per line" JSON arrays.
- Exact search is case-insensitive for all of Unicode, not only ASCII.
- Phone numbers match with and without country code (`+31612345678` finds `06-12 34 56 78`).
- Record values containing `[` and `]` could crash the result table, because they were read as Rich markup.
- `find` treated `%` and `_` in the search text as wildcards.
- `count` and multi-term searches loaded every matching offset into Python sets; SQLite now intersects and counts, and result lists use a quarter of the memory.
- An interrupted or failed `index`/`reindex` could leave a half-written index. The index is now built in a temporary file and swapped in on success.
- `sample` used `LIMIT … OFFSET`, which scans the whole table on large indexes; it now reads random lines from the data file.
- `show 123` only looked at the current page; it now falls back to looking up the identifier.
- Identifier lookups no longer match fields such as `valid`, `paid` or `provider`.
- `show` hid fields whose value is `false`.
- Field aliases with an underscore, such as `first_name` for `FirstName`, were not recognized.
- Output to a pipe or a non-UTF-8 console on Windows crashed on characters such as Cyrillic names or the progress spinner.
- The tool crashed with `NoConsoleScreenBufferError` in terminals without a Windows console (Git Bash/mintty).
- macOS no longer forces the unsafe `fork` start method for indexing workers.
- Export no longer fails on loose words before the first `field:value`; exports are written with LF line endings and are always atomic.

## 1.1.0

- Stability improvements.
