# Requirements

| Needed | Why |
| --- | --- |
| Python 3.10 or later | The tool is a Python script. Tested with 3.10, 3.12 and 3.14 |
| Windows 10 or 11, Linux, or macOS | Tested in CI on all three |
| Windows PowerShell 5.1 or PowerShell 7 | Only for the Windows launcher `run.ps1`; both are tested |
| Bash | Only for the Linux and macOS launcher `run.sh` |
| Internet access, once | The launcher installs `rich` and `prompt_toolkit` from PyPI into `.venv` |

## Disk space

The index is about as large as the data file, often somewhat smaller. While it is built, the
tool also needs temporary space in the same folder for a staging copy and for sorting, so plan
for two to three times the size of the data file during indexing. The temporary files are
removed when indexing ends, also when it fails. The tool warns before it starts when there is
less free space than twice the size of the data file. Use `--index` to put the index on another drive; see
[Large files](large-files.md#disk-space).

## Memory

Searching uses little memory: results are read from disk page by page. Indexing uses up to a few
hundred megabytes per worker process. Lower `--workers` on a machine with little memory.

## How the launcher finds Python

`run.ps1` uses an existing working `.venv` first and needs no other Python then. To create
`.venv` it tries, in this order: the Python launcher `py -3`, `python` and `python3` on `PATH`,
the installations registered in Windows, and the default install folders. It skips the
Microsoft Store placeholder that only opens the Store.

`run.sh` tries `python3`, `python` and `python3.14` down to `python3.10`.

When the Python that `.venv` was made with is removed or upgraded, both launchers notice and
rebuild `.venv` by themselves. `--recreate-venv` does that on request.
