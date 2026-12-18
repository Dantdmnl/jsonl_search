# jsonl_search

jsonl_search searches very large [JSON Lines](https://jsonlines.org/) files from the command
line, without loading them into memory. It indexes every value of every record once, then
answers queries such as `lastname:muller birthdate:1985` in a fraction of a second, also on
files of tens of gigabytes. It runs on Windows, Linux and macOS and needs only Python.

![Search results for lastname muller born in 1985, ten rows of fictional customers](assets/search.svg){ loading=lazy }

## What do you want to do?

| Your situation | Start with |
| --- | --- |
| I want to install it and run my first search | [Getting started](getting-started.md) |
| I want to try it without my own data | [Demo data](demo.md) |
| I want to know how to write a query | [Searching](searching.md) |
| I want to know what gets indexed, and what does not | [What gets indexed](data.md) |
| I want to save results to a file, with fields masked | [Exporting](exporting.md) |
| I want every command and option on one page | [Commands and options](commands.md) |
| My file is very large | [Large files](large-files.md) |
| Something does not work | [Troubleshooting](troubleshooting.md) |
| I used version 1.1 or older | [Upgrading](upgrading.md) |
| I do not recognize a term | [Terms explained](glossary.md) |
| I want to know my legal obligations | [Disclaimer and legal notice](disclaimer.md) |

## How it works

- **Index once.** The `index` command reads the file with all CPU cores and writes a SQLite
  index next to it: every value, normalized, with the byte position of its record. This takes
  minutes for tens of gigabytes and only needs to happen again when the file changes.
- **Search instantly.** Queries look values up in the index and then read only the matching
  records from the data file. Results arrive page by page, so even millions of hits use little
  memory.
- **Nothing silently missed.** Every field at any depth is indexed, including fields that only
  appear late in the file. What could not be read or indexed is counted and can be listed; see
  [What gets indexed](data.md).
- **Local only.** The tool makes no network connections. See [Privacy and data](privacy.md).

!!! warning "Personal data"
    Only use jsonl_search on data you are legally allowed to process. If the file contains
    personal data, you are responsible under the GDPR (AVG) for everything you do with it, and the
    index and every export contain it too. Read the [disclaimer](disclaimer.md) and
    [Privacy and data](privacy.md) first.

## Which version?

These pages follow the `main` branch, so a feature can appear here shortly before it is
released. The [changelog](https://github.com/Dantdmnl/jsonl_search/blob/main/CHANGELOG.md)
lists what changed in each version. `python jsonl_search.py --version` shows yours; the
version is also shown when the tool starts.
