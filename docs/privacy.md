# Privacy and data

jsonl_search works only with files on your own computer. It has no telemetry, no account and
makes no network connections. The launchers contact PyPI once, to install `rich` and
`prompt_toolkit`.

## Use it lawfully

If your data contains personal information, data protection law applies to what you do with it,
such as the GDPR in the EU. Only search data you are allowed to process, for a purpose you are
allowed to process it for.

[Disclaimer and legal notice](disclaimer.md) lists what the GDPR asks of you.
Leaked or stolen datasets are not such data, also not when they are easy to find. To check
whether you or your family appear in a known breach, use a service such as
[Have I Been Pwned](https://haveibeenpwned.com/) or the notification of the organization that
was breached, instead of downloading the data.

## What the tool writes

| File | Contents | Removed by |
| --- | --- | --- |
| `<data file>.idx` | Every indexed value, normalized, with its position in the data file | `purge`, or delete the file |
| `_jls_tmp_*`, `*.building-*` next to the index | Temporary files while indexing | Removed automatically when indexing ends, also when it fails |
| Export files | Full records you exported | You; `purge` does not touch them |
| `~/.jsonl_search_history` | Commands you typed, including search values | Only written with `--history`; `purge` deletes it |
| `.venv` next to the launcher | Python and the two libraries | Delete the folder |

## The index contains the data

The index holds the searchable values themselves, such as names, email addresses and phone
numbers, in a normalized form. Anyone with the index can read those values, even without the
data file. Protect the index like the data file:

- keep data, index and exports on an encrypted drive with access limited to the people who need
  it;
- do not copy or share index files;
- use `export --redact` when you need to pass results on, and pass on only what is needed; see
  [Exporting](exporting.md#masking-fields).

## Removing everything

When you are done with a dataset:

1. Run `purge` to delete the index and the command history.
2. Delete your exports.
3. Delete the data file itself.

On SSDs and journaling file systems, deleted files can sometimes be recovered. For sensitive data,
keep it on an encrypted drive from the start, so deleted fragments cannot be read.
