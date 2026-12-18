# Upgrading

## From 1.1 or older to 1.2

Version 1.2 indexes every field at every depth, which needs a new index layout.

1. Replace the files with the new version, or `git pull`.
2. Start the tool as before. The launcher installs anything new by itself.
3. The tool says `This index was made by an older version`. Run `reindex`.

Searching an old index is refused instead of giving incomplete results. The rebuild takes about as
long as the first index did.

### What changes for you

- **More fields.** Fields that only appeared after the first records, nested fields and numbers
  are now searchable. Fields whose names contain `url`, `photo`, `image`, `icon`, `logo` or
  `html` are no longer skipped; very long values are, see
  [What gets indexed](data.md#what-is-left-out-on-purpose).
- **Field names with dots.** A nested field is named by its path, such as `address.city`.
- **Phone numbers** match with and without country code: `+31612345678` finds `06-12345678`.
- **ID numbers** are stored in lowercase. Searches are not case-sensitive, so nothing changes in
  use.
- **Records that were missed before** are now found: the first record of a file that starts with
  a byte order mark, names in non-Latin scripts such as Cyrillic or Japanese, and values on lines
  that are not valid UTF-8 (they were indexed with garbled characters).
- **The Windows launcher** finds Python in more places and repairs `.venv` by itself.

The [changelog](https://github.com/Dantdmnl/jsonl_search/blob/main/CHANGELOG.md) lists every change.
