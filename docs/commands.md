# Commands and options

## Commands

Type these at the `❯` prompt. `help` shows a short version of this list.

| Command | Does |
| --- | --- |
| `index` | Build the index when there is none yet |
| `reindex [--yes]` | Rebuild the index; asks first unless you add `--yes`. The old index stays usable until the new one is complete |
| `info` | Index details: data file, when it was indexed, totals, and what was not indexed |
| `fields` | Every indexed field with its alias, number of values, values too long to index, and normalization |
| `errors [N]` | The unreadable lines: byte position, reason and start of the line (default 25, at most 100 are kept) |
| `search field:value …` | Exact search; several terms must all match. See [Searching](searching.md) |
| `find field:value …` | Substring search |
| `count field:value …` | Number of matches only |
| `show N` | Result N of the current page in full |
| `show value` | The record with this identifier |
| `next` / `n`, `prev` / `p` | Next or previous page of results |
| `page N` | Jump to page N |
| `export [query] [--redact f1,f2] [--force] [file]` | Write results to a file. See [Exporting](exporting.md) |
| `sample [N]` | N random records from the data file (default 5, at most 50) |
| `purge [--yes]` | Delete the index and the command history; asks you to type `purge` unless you add `--yes` |
| `clear` | Clear the screen |
| `quit` / `exit` | Stop; `Ctrl+D` does the same |

`↑` and `↓` scroll through earlier commands, `Tab` completes commands and field names, and
`Ctrl+C` cancels the line you are typing or a running command.

## Startup options

```text
python jsonl_search.py FILE [options]
.\run.ps1 FILE [options]
./run.sh FILE [options]
```

| Option | Does |
| --- | --- |
| `--index PATH` | Where the index is kept. Default: next to the data file, named `FILE.idx` |
| `--workers N` | Processes used for indexing. Default: all CPU cores on Linux and macOS, half on Windows |
| `--max-value-length N` | Do not index values longer than N characters; `0` indexes everything. Default 1024. See [What gets indexed](data.md#what-is-left-out-on-purpose) |
| `--skip-fields PATTERNS` | Fields not to index: comma-separated paths or wildcards, such as `photo,*.html` |
| `--history` | Keep command history in `~/.jsonl_search_history` between sessions. Off by default, because queries can contain personal data |
| `--verbose` | Write debug details, including full error traces |
| `--version` | Print the version and stop |

`--max-value-length` and `--skip-fields` are used when the index is built; `info` shows which
values an index was built with.

## Launcher options

Only for `run.ps1` and `run.sh`; everything else is passed on to the tool.

| Option | Does |
| --- | --- |
| `--no-pause` | Fail straight away instead of waiting or asking for input. Use it in scripts |
| `--recreate-venv` | Delete and rebuild the `.venv` folder before starting |
| `--help` | Show the launcher's usage |

## Commands from a script

When the input is not a terminal, the tool reads one command per line and stops at the end of the
input. Lines starting with `#` are skipped. This works with the launchers too.

=== "PowerShell"

    ```powershell
    "count status:active", "count status:closed" | .\run.ps1 records.jsonl --no-pause
    ```

=== "Bash"

    ```bash
    printf 'count status:active\ncount status:closed\n' | ./run.sh records.jsonl --no-prompt
    ```

The exit code is 0 when the session ends normally.
