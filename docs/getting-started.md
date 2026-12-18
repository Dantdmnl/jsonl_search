# Getting started

This page takes you from download to your first search. It takes about five minutes, plus the
time to index your file.

## Requirements

- Python 3.10 or later. On Windows, install it from [python.org](https://www.python.org/downloads/)
  or with `winget install Python.Python.3.12`.
- A JSON Lines file: one JSON object per line, usually named `.jsonl`, `.ndjson` or `.txt`.
- Free disk space next to the file of about the size of the file, for the index.

[Requirements](requirements.md) has the details.

## 1. Download

Download the repository as a ZIP from
[GitHub](https://github.com/Dantdmnl/jsonl_search) (**Code > Download ZIP**) and extract it to a
folder where it can stay, or clone it:

```text
git clone https://github.com/Dantdmnl/jsonl_search.git
```

## 2. Start it

The launcher finds Python, creates a private environment in the `.venv` folder and installs the
two libraries the tool needs. That happens once; later starts are immediate.

=== "Windows"

    Double-click `jsonl_search.cmd`, or drag your data file onto it. From PowerShell:

    ```powershell
    .\run.ps1 C:\data\records.jsonl
    ```

=== "Linux and macOS"

    ```bash
    ./run.sh ~/data/records.jsonl
    ```

Without a file name, the launcher looks in the current folder for `.jsonl`, `.ndjson` and
`.txt` files. It opens the only one it finds, asks which one when there are several, and asks
for a path when there are none.

You see the prompt `❯` and a line that says the file has no index yet.

## 3. Build the index

```text
❯ index
```

The tool shows progress while it reads the file, and a summary when it is done: how many
records it indexed, and how many lines it could not read. The index is saved as
`records.jsonl.idx` next to the data file and is used again next time.

## 4. Check what was read

```text
❯ info
❯ fields
```

`info` shows the totals. `fields` lists every field it found, with its short name (alias) and
how many values it holds. If `info` reports unreadable lines, `errors` shows which ones and why;
see [What gets indexed](data.md#what-is-counted-and-reported).

## 5. Search

```text
❯ search email:anna@example.com
❯ search lastname:jansen birthdate:1985
❯ find lastname:jans
❯ search any:0600123456
```

`search` finds exact values (ignoring case, accents and formatting), `find` finds values that
contain the text, and `any:` looks in every field. [Searching](searching.md) explains all of it.

Type `help` for an overview, and `quit` or `Ctrl+D` to stop. `Tab` completes commands and field
names.

## Run it without the launcher

If you manage Python environments yourself:

```text
python -m pip install rich prompt_toolkit
python jsonl_search.py records.jsonl
```

Or install it as a command with `python -m pip install .` and run `jsonl-search records.jsonl`.
