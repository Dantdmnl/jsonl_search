# Demo data

To try jsonl_search without your own data, generate a demo file. Everything in it is made up.

```text
python demo/make_demo_data.py
```

This writes `demo/demo_customers.jsonl`: 250,000 fictional customers, about 130 MB, in about ten
seconds. Then open it:

=== "Windows"

    ```powershell
    .\run.ps1 demo\demo_customers.jsonl
    ```

=== "Linux and macOS"

    ```bash
    ./run.sh demo/demo_customers.jsonl
    ```

Type `index` and try the queries the generator printed. They are chosen to match records in the
file.

## Options

| Option | Does |
| --- | --- |
| `--records N` | Number of records. `--records 2000000` makes about 1 GB |
| `--out PATH` | Where to write the file |
| `--seed N` | The same seed always gives the same file. Default 42 |
| `--force` | Overwrite an existing file |

## What is in it

Each customer has a name, email address, phone number, birth date, status, an `address` object,
a list of `tags`, a list of `orders` with prices and a `paid` flag, a credit score and a document
number. Some records also have `notes` or a `company` object.

It is not realistic data but a test of everything that can go wrong in real exports:

| In the file | Try |
| --- | --- |
| Names in Latin script with accents, Cyrillic, Greek, Japanese, Chinese and Arabic | `search lastname:muller`, `search first:иван` |
| Dates in five notations | `search birthdate:1985`, `search birthdate:1985-04` |
| Phone numbers in six notations, with and without country code | the phone query the generator prints |
| Nested objects and lists of objects | `search city:liege`, `search sku:router paid:false` |
| A field that only appears in the last 2% of the file | `search loyaltytier:gold` |
| Embedded images longer than the index limit | `fields`, column **Too long** |
| A byte order mark, Windows line endings and blank lines | nothing: they are read normally |
| Truncated lines and lines in Windows-1252 | `info`, `errors` |
| Values that look like Rich markup, `%` and `_` | `find notes:50%` |

## Privacy of the demo data

No real person is in it. Email addresses use `example.com`, `example.org` and `example.net`,
which are reserved for examples. Phone numbers use the Dutch `06-00` block, which is not issued
to subscribers. Customer and document numbers are random. Names are combined at random from
common first and last names.

The demo file and its index are in `.gitignore`. Delete them with `purge` and by removing
`demo/demo_customers.jsonl`.
