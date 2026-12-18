# Exporting

`export` writes records to a new JSON Lines file: the results of your last search, or the
results of a query you give it directly.

```text
❯ search lastname:petrov
❯ export petrov.jsonl
```

```text
❯ export lastname:petrov city:utrecht petrov-utrecht.jsonl
```

Without a file name, the file is called `export_<date>_<time>.jsonl` and saved in the folder you
started the tool from. A file name is recognized by its extension (`.jsonl`, `.ndjson`, `.json`,
`.txt`) or by a folder in front of it, such as `C:\exports\petrov` or `exports/petrov`.

Records are exported exactly as they are in the data file, in file order, one per line, in
UTF-8.

## Masking fields

`--redact` replaces the values of the fields you name with `[REDACTED]`. Use field names or
aliases, separated by commas, and dotted paths for nested fields:

```text
❯ export lastname:petrov --redact email,phone,address.street petrov.jsonl
```

```json
{"customer_id": "CUST-00079661", "FirstName": "Bram", "LastName": "Petrov", "email": "[REDACTED]",
 "phone": "[REDACTED]", "address": {"street": "[REDACTED]", "city": "Utrecht", "zip": "1234 AB"}}
```

Naming an object (`--redact address`) masks the whole object. An unknown field name stops the
export, so a typing error never leaves data unmasked.

## Existing files

`export` does not overwrite a file that already exists; it tells you so and stops. Add `--force`
to replace it:

```text
❯ export --force petrov.jsonl
```

The export is written to a temporary file first and only renamed when it is complete. When
something goes wrong halfway, no partial export is left behind. The tool refuses to export over
the data file itself.

## Handle exports with care

An export holds full records. Treat it like the data file it comes from: keep it on an encrypted
drive, do not share it with people who may not see the data, and delete it when you no longer
need it. `purge` does not delete exports. See [Privacy and data](privacy.md).
