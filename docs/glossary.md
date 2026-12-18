# Terms explained

Short explanations of the words these pages use, in alphabetical order.

**Alias**
:   Another accepted spelling of a field name. `first`, `firstname` and `first_name` can all be
    aliases of `FirstName`. `fields` shows the shortest alias of each field.

**Byte offset**
:   The position of a line in the data file, counted in bytes from the start. The index stores
    the byte offset of every record, so the tool can read just that record. `errors` shows the
    byte offset of every unreadable line.

**Byte order mark (BOM)**
:   Three invisible bytes that some Windows programs put at the start of a UTF-8 file. JSON Lines
    does not allow them; jsonl_search ignores them.

**Field path**
:   The name of a nested field, made of the names of the objects around it joined with dots:
    `address.city` is the `city` inside `address`.

**Index**
:   The `.idx` file next to the data file. It holds every value, normalized, with the byte
    offset of its record, sorted so a value is found at once. See [Large files](large-files.md).

**JSON Lines**
:   A file with one JSON object per line, also called NDJSON. Common for exports and logs,
    because it can be written and read one record at a time. See [jsonlines.org](https://jsonlines.org/).

**Normalization**
:   Rewriting a value to a standard form before storing or searching it, so `Müller`, `MULLER`
    and `muller` are the same. See [Value normalization](data.md#value-normalization).

**Record**
:   One line of the data file: one JSON object, such as one customer.

**Redact**
:   Replace a value with `[REDACTED]` in an export. See [Exporting](exporting.md#masking-fields).

**Substring search**
:   A search for values that contain the text anywhere, made with `find` or `~field:value`.

**Virtual environment (`.venv`)**
:   A private Python folder the launcher creates next to the tool, with the two libraries it
    needs. It does not change your other Python installations.

**Windows-1252**
:   The text encoding older Windows programs use for Western European text. Lines in it are not
    valid UTF-8; jsonl_search reads them as Windows-1252 and counts them in `info`.

**Worker**
:   One of the processes that read the data file in parallel while indexing. Set the number with
    `--workers`.
