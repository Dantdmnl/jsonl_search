# What gets indexed

jsonl_search is built not to miss anything without telling you. This page explains which files
it reads, which values it indexes, how values are normalized, and how to see what was left out.

## Files it reads

The tool reads [JSON Lines](https://jsonlines.org/): one JSON object per line, in UTF-8. Real
exports often bend those rules, so it also accepts:

| In the file | Handled as |
| --- | --- |
| A byte order mark (BOM) at the start | Ignored; the first record is read normally |
| Windows line endings (`\r\n`) | Read normally |
| Blank lines and a missing final newline | Blank lines are skipped; the last line is read |
| A JSON array with one object per line (`[`, `{...},`, `]`) | Brackets and trailing commas are ignored |
| Lines that are not valid UTF-8 | Read as Windows-1252, the usual encoding of older Windows exports, and counted |

These files are recognized and refused with an explanation, because records are read back from
the file by their position:

| File | What to do |
| --- | --- |
| Compressed: `.gz`, `.zip`, `.bz2`, `.xz`, `.zst`, `.7z` | Extract it first |
| UTF-16 encoded (often from Windows PowerShell) | Convert to UTF-8; the tool prints a command |
| A SQLite database | Not JSON; perhaps the index was opened instead of the data file |

**Pretty-printed JSON**, where one record spans several lines, is not JSON Lines. The tool then
reports that no records were found; convert the file first, for example with
`jq -c '.[]' input.json > output.jsonl`.

## Values it indexes

Every value at every depth, in every record:

| In the record | Indexed as field | Search with |
| --- | --- | --- |
| `"name": "Smith"` | `name` | `name:smith` |
| `"address": {"city": "Utrecht"}` | `address.city` | `address.city:utrecht` or `city:utrecht` |
| `"tags": ["vip", "beta"]` | `tags`, each element | `tags:vip` |
| `"orders": [{"sku": "X-1"}]` | `orders.sku` | `sku:x-1` |
| `"age": 42`, `"active": true` | `age`, `active` | `age:42`, `active:true` |
| `null`, `""`, `[]`, `{}` | nothing | |

Fields are discovered while the whole file is read, so a field that appears for the first time
on the last line is indexed like any other. Records do not need to have the same fields.

## What is left out, on purpose

| Left out | Why | Change it with |
| --- | --- | --- |
| Values longer than 1024 characters | Embedded images, HTML and long notes make the index large and are rarely searched | `--max-value-length 0` indexes everything; another number sets the limit |
| Fields you name | You decide | `--skip-fields "photo,*.html,meta.*"` (paths or wildcards, not case-sensitive) |

Left-out values stay in the records: `show` and `export` include them. The options apply when the
index is built; run `reindex` after changing them.

## What is counted and reported

After indexing, and at any time with `info`, the tool reports:

- **Unreadable lines**: lines that are not a JSON object, such as a truncated line or a line of
  text. `errors` lists the first 100 with their byte position, the reason and how the line
  starts.
- **Read as Windows-1252**: lines that were not valid UTF-8.
- **Values too long to index**: per field in `fields`, in the column **Too long**.
- **Records without values**: records in which every value was empty or left out.

![The errors command listing three unreadable lines](assets/errors.svg){ loading=lazy }

`fields` shows every indexed field with the number of values it holds. A field with far fewer
values than you expected is the first thing to check when a search finds less than you thought.

![The fields command listing every indexed field](assets/fields.svg){ loading=lazy }

## Value normalization

Values are stored and searched in a normalized form, so differences in writing do not matter.
The rule depends on the field name:

| Field name contains | Example values | Stored and searched as |
| --- | --- | --- |
| `email` | `User@Example.COM` | `user@example.com` |
| `phone`, `mobile`, `fax` | `06-12 34 56 78`, `0031 6 1234 5678` | `0612345678`, `+31612345678` |
| `date`, `birth`, `dob`, `valid`, `expir` | `15-07-1990`, `19900715`, `15.07.1990` | `1990-07-15` |
| `passport`, `document`, `idnum`, `iban`, `bsn`, `ssn` | `AB 123-456` | `ab123456` |
| `name`, `city`, `street`, `country`, `nation` | `Ångström`, `ИВАН`, `Café` | `angstrom`, `иван`, `cafe` |
| anything else | `ÉCOLE  Straße` | `école strasse` |

Every rule ignores upper and lower case in every script (not only A to Z), unifies equivalent
Unicode forms and collapses repeated spaces. Names, cities, streets and countries also lose their
accents, while letters of other scripts are kept: `Петров` stays searchable as `петров`.

The normalized form is only used for finding records. `show` and `export` always give the record
exactly as it is in the file.
