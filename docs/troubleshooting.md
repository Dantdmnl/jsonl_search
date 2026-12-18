# Troubleshooting

Find your problem below. If it is not listed, start the tool with `--verbose` for full error
details.

## The launcher does not start the tool

| Message or symptom | What to do |
| --- | --- |
| `Python 3.10+ not found` | Install Python from [python.org](https://www.python.org/downloads/) or with `winget install Python.Python.3.12`, then start again. The message lists the Python installations it tried |
| Windows opens the Microsoft Store when Python is started | Turn off the `python.exe` and `python3.exe` aliases in **Settings > Apps > Advanced app settings > App execution aliases**. The launcher already skips them, but other tools may not |
| `running scripts is disabled on this system` | Start `jsonl_search.cmd` instead, or run once in PowerShell: `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned` and `Unblock-File .\run.ps1` |
| `Failed to install dependencies` | The launcher needs PyPI once. Check the internet connection, proxy or firewall, and start again |
| `.venv exists but is not a virtual environment` | Something else uses that folder name. Move it away and start again |
| The tool starts with an old Python, or something is broken in `.venv` | Start with `--recreate-venv` |
| The window closes straight away | The launcher waits for Enter after an error unless `--no-pause` is given. If it still closes, open PowerShell in the folder and run `.\run.ps1` to see the message |

## Indexing

| Message | What to do |
| --- | --- |
| `the file is gzip-compressed` (or ZIP, xz, ...) | Extract the file and open the extracted file |
| `the file is UTF-16 encoded` | Convert it with the command the message shows |
| `No records were found` | The file is not one JSON object per line. `errors` shows what the lines look like. Pretty-printed JSON can be converted with `jq -c '.[]' input.json > output.jsonl` |
| `only … GB free` | Free up space or put the index on another drive with `--index`; see [Large files](large-files.md#disk-space) |
| `Indexing failed: database or disk is full` | Same as above; the old index is unchanged |
| `Index already exists` | Use `reindex` to rebuild it |

## Searching

| Message or symptom | What to do |
| --- | --- |
| `This index was made by an older version` | Run `reindex`; see [Upgrading](upgrading.md) |
| `Unknown field` | `fields` lists the names you can use. Nested fields need their path, such as `address.city`, unless the last part is unique |
| A search finds nothing, but `show` or `sample` shows the value | Check `fields`: the value may be too long to index (column **Too long**), or the field may be left out with `--skip-fields`. For a date, see [Dates](searching.md#dates) |
| A search finds fewer records than expected | Check `info` for unreadable lines and `errors` for what they are |
| `Data file size has changed since indexing` | The file changed; results can be wrong until you run `reindex` |
| `Index was built for … but this session uses …` | The index belongs to another file, or the file was moved. Run `reindex`, or start with `--index` pointing at the right index |

## Display

| Symptom | What to do |
| --- | --- |
| Characters show as `?` or boxes | The terminal font lacks them. Windows Terminal with a font such as Cascadia Code shows most scripts |
| Columns are cut off | Make the window wider; the result table picks fewer columns when it is narrow. `show N` always shows everything |
| No `Tab` completion or history in Git Bash (mintty) | The tool falls back to plain line input there. Use Windows Terminal or PowerShell for the full prompt |
