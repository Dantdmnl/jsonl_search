# jsonl_search

A fast, interactive command-line tool for searching large [JSONL](https://jsonlines.org/) files without loading them into memory.

It builds a compact SQLite byte-offset index once, then lets you query across any combination of fields instantly — even on files that are tens of gigabytes in size.

---

## ⚠️ Important notice — personal data

This tool is designed for use with structured data files. If your data file contains personal information (names, email addresses, phone numbers, identification documents, etc.), you are responsible for ensuring your use complies with applicable data protection legislation, including but not limited to:

- **GDPR** (EU General Data Protection Regulation)
- **CCPA** (California Consumer Privacy Act)
- Any other local privacy laws in your jurisdiction

**Only use this tool on data you are legally authorized to access and process.** Do not share index files or exported results with unauthorized parties. When you are done, securely delete both the data file and the generated index (`.idx`) file.

---

## Features

- Indexes any JSONL file using all CPU cores in parallel
- Multi-field AND queries: `name:smith birthdate:1985`
- Fuzzy search: `find name:smit`
- Partial date search: `search birthdate:1990` matches all of 1990
- Value normalization at index and query time (phones, dates, emails, ID numbers, names)
- Streams results page by page — no RAM spike regardless of result count
- Export results to a new JSONL file
- Works on any JSONL schema — auto-detects all fields

---

## Requirements

- Python 3.10 or newer
- Linux, macOS, or Windows

---

## Installation

No installation required. Clone or download the files and run the launcher:

```bash
# Linux / macOS
chmod +x run.sh
./run.sh

# Windows (PowerShell)
.\run.ps1
```

The launcher creates a virtual environment, installs the two dependencies (`rich` and `prompt_toolkit`), and starts the tool. Dependencies are only installed once.

Manual install:

```bash
pip install rich prompt_toolkit
python jsonl_search.py your_data.jsonl
```

---

## Usage

```text
./run.sh [file] [options]
.\run.ps1 [file] [options]
```

|Argument|Description|
|---|---|
|`file`|JSONL data file. If omitted, auto-detects the first `.jsonl`, `.ndjson`, or `.txt` in the current directory.|
|`--index <path>`|Path to index DB. Default: `<file>.idx` next to the data file.|
|`--workers <n>`|CPU cores to use during indexing. Default: all cores.|
|`--history`|Persist command history to `~/.jsonl_search_history` (off by default).|
|`--verbose`|Enable debug logging.|
|`--version`|Print version and exit.|
|`--no-pause`|Windows launcher only: fail fast instead of waiting before close on errors.|
|`--no-prompt`|Linux/macOS launcher only: fail fast instead of prompting when no data file is found.|

On Windows, `.\run.ps1` prompts for a data file path if auto-detection does not find one, so the launcher window does not immediately disappear.
On Linux/macOS, `./run.sh` also prompts for a data file path when run interactively; use `--no-prompt` for scripts.

---

## Getting started

**Step 1 — build the index** (once, reuse every run):

```text
❯ index
```

This scans the entire file in parallel and writes a SQLite index. On a 90 GB file with 16 cores this takes roughly 2–4 minutes. The index is written as `<filename>.idx`.

If an index already exists, `index` will not overwrite it. Use `reindex` when you intentionally want to rebuild.

**Step 2 — search:**

```text
❯ search email:user@example.com
❯ search name:smith birthdate:1985
❯ find name:smith
❯ search name:smith ~email:gmail
```

---

## Query syntax

|Syntax|Meaning|
|---|---|
|`search field:value`|Exact match (case-insensitive)|
|`find field:value`|Fuzzy / partial match|
|`search f1:v1 f2:v2`|AND — both fields must match|
|`search f1:v1 ~f2:v2`|Exact on f1, fuzzy on f2|
|`search field:"two words"`|Quote values containing spaces|
|`count field:value`|Count matches without loading records|

Export supports optional redaction for sensitive fields:

```text
export --redact email,phone results.jsonl
export lastname:smith --redact email,phone results.jsonl
```

### Partial date search

Date fields accept partial values and automatically become prefix searches:

```text
search birthdate:1990          → all of 1990
search birthdate:1990-07       → July 1990
search birthdate:1990-07-15    → exact date
search birthdate:15-07-1990    → same (DD-MM-YYYY accepted)
```

### Value normalization

Values are normalized at both index time and query time, so formatting differences are transparent:

|Field type|Example input|Stored / searched as|
|---|---|---|
|Phone / mobile|`06-12 34 56 78`, `0612345678`|`+31612345678`|
|Email|`User@Example.COM`|`user@example.com`|
|Date|`15-07-1990`, `19900715`|`1990-07-15`|
|ID / passport|`AB 123 456`|`AB123456`|
|Name / text|`Ångström`|`angstrom`|

---

## Commands

|Command|Description|
|---|---|
|`index`|Build the search index if it does not already exist|
|`reindex [--yes]`|Rebuild an existing search index after confirmation|
|`info`|Show index metadata|
|`fields`|List indexed fields, aliases, and normalizers|
|`search field:value …`|Exact-match search, multiple terms = AND|
|`find field:value …`|Fuzzy search|
|`count field:value …`|Count matches without loading records|
|`show <N>`|Expand result #N on the current page|
|`show <value>`|Look up a record by identifier|
|`next` / `n`|Next page|
|`prev` / `p`|Previous page|
|`page <n>`|Jump to page n|
|`export [query] [filename]`|Export current results, or run query and export directly|
|`export --force [query] [filename]`|Allow overwriting an existing export file|
|`sample [N]`|Show N random records from the indexed file (default 5, max 50)|
|`purge [--yes]`|Delete index and command history after confirmation (GDPR erasure helper)|
|`clear`|Clear the screen|
|`quit` / `exit`|Exit|

Tab-completion is available for commands and field names.

---

## Files

|File|Description|
|---|---|
|`jsonl_search.py`|The tool|
|`run.sh`|Bash launcher (Linux / macOS)|
|`run.ps1`|PowerShell launcher (Windows)|
|`<data>.idx`|Generated SQLite index — can be deleted and rebuilt at any time|
|`.venv/`|Python virtual environment — can be deleted to reset|

The index file does not contain record data — only field values and byte offsets. It is safe to regenerate from the original data file.

---

## Privacy and security notes

- The index stores **normalized field values and byte offsets only** — not full records.
- Exported JSONL files contain full records and should be treated with the same care as the source file.
- The tool does not make any network connections.
- Command history is **off by default**. Enable with `--history` if you want persistent command history.
- If enabled, history is stored in `~/.jsonl_search_history`. Delete this file if needed.
- When processing sensitive data, ensure the working directory and index location are on an encrypted volume with appropriate access controls.
