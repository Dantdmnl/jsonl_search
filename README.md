# jsonl_search

Search very large [JSON Lines](https://jsonlines.org/) files from the command line, without
loading them into memory. jsonl_search indexes every value of every record once, then answers
queries such as `lastname:muller birthdate:1985` instantly, also on files of tens of gigabytes.
It is a single Python script with launchers for Windows, Linux and macOS.

![Search results in jsonl_search, made from fictional demo data](docs/assets/search.svg)

- **Version:** 1.2.0
- **Documentation:** [dantdmnl.github.io/jsonl_search](https://dantdmnl.github.io/jsonl_search/)
  (also readable in [`docs/`](docs/index.md))
- **Release history:** [CHANGELOG.md](CHANGELOG.md)

> [!WARNING]
> Only use jsonl_search on data you are legally allowed to process. When the data contains
> personal data, you are the controller under the GDPR (AVG) and responsible for everything you do
> with it. Leaked or stolen datasets may never be searched; to check whether you appear in a
> breach, use [Have I Been Pwned](https://haveibeenpwned.com/). Read the
> [disclaimer](#disclaimer) before you start.

## Features

- **Nothing silently missed**: every field at every depth is indexed, also fields that appear
  late in the file, and every line that could not be read is counted and can be listed.
- **Forgiving search** that ignores case, accents and formatting: `muller` finds `Müller`, a phone
  number matches with or without country code, `birthdate:1985` finds every date in 1985.
- **Search every field at once** with `any:`, or by substring with `find`.
- **Real-world files**: byte order marks, Windows line endings, JSON arrays per line and
  Windows-1252 lines are read; compressed and UTF-16 files are recognized and explained.
- **Fast on large files**: parallel indexing on several CPU cores, results read page by page from disk.
- **Safe exports** with masked fields, written atomically, never overwriting without `--force`.
- **Local only**: no network connections, no telemetry, command history off by default.

## Quick start

1. Install Python 3.10 or later, and download this repository
   (**Code > Download ZIP**, or `git clone https://github.com/Dantdmnl/jsonl_search.git`).
2. Start it with your data file. The launcher sets up everything else in a `.venv` folder.
   - **Windows:** double-click `jsonl_search.cmd` or drag the file onto it, or run
     `.\run.ps1 C:\data\records.jsonl` in PowerShell.
   - **Linux and macOS:** `./run.sh ~/data/records.jsonl`
3. Type `index`, then search:

   ```text
   ❯ search lastname:jansen birthdate:1985
   ❯ find any:example.com
   ❯ show 1
   ```

No data at hand? `python demo/make_demo_data.py` makes 250,000 fictional records; see
[Demo data](docs/demo.md).

## Documentation

| Topic | Page |
| --- | --- |
| Install and first search | [Getting started](docs/getting-started.md), [Requirements](docs/requirements.md) |
| Writing queries | [Searching](docs/searching.md) |
| Which files and values are read, and how they are normalized | [What gets indexed](docs/data.md) |
| Saving results, masking fields | [Exporting](docs/exporting.md) |
| Every command and option | [Commands and options](docs/commands.md) |
| Big files, disk space, workers | [Large files](docs/large-files.md) |
| Problems | [Troubleshooting](docs/troubleshooting.md) |
| What is stored and where | [Privacy and data](docs/privacy.md) |
| Your legal obligations (GDPR/AVG) | [Disclaimer and legal notice](docs/disclaimer.md) |
| Coming from 1.1 or older | [Upgrading](docs/upgrading.md) |

## Contributing

Bug reports and ideas are welcome as [issues](https://github.com/Dantdmnl/jsonl_search/issues);
never include real personal data. The tool is the single file `jsonl_search.py`, and
`python scripts/check.py` runs the same checks as CI. See [CONTRIBUTING.md](.github/CONTRIBUTING.md),
[Development](docs/development.md) and the [Code of Conduct](.github/CODE_OF_CONDUCT.md).

## Disclaimer

jsonl_search is provided "as is", without warranty of any kind; the authors are not liable for
any damage, fines or claims that result from its use, including incomplete or wrong results. The
tool runs only on your computer, so the authors never see your data and are neither controller nor
processor of it. When the GDPR applies, **you** are the controller: you need a lawful basis for every dataset and purpose,
must keep data, index and exports secure, delete them when you no longer need them, and report a
data breach when one occurs. Do not use the tool on leaked, stolen or scraped data, or to track or
profile people. This is not legal advice; the full text is in
[Disclaimer and legal notice](docs/disclaimer.md).

## License

MIT. See [LICENSE](LICENSE). Developed by **Dantdmnl**.
