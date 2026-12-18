# Contributing to jsonl_search

Thank you for helping. Bug reports and feature ideas are welcome as
[issues](https://github.com/Dantdmnl/jsonl_search/issues); include the steps to reproduce, your
jsonl_search and Python version, and a made-up example line when the problem depends on the data.

> [!IMPORTANT]
> Never put real records or other personal data in an issue, pull request, test or commit. Issues
> are public. Use made-up values, or reproduce the problem with the demo data from
> `python demo/make_demo_data.py`.

## Changing the code

The full guide is [Development](../docs/development.md). In short:

1. Fork the repository and create a branch.
2. Install the tool with the development tools:

   ```text
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -e ".[dev]"      (Windows)
   .venv/bin/python -m pip install -e ".[dev]"              (Linux, macOS)
   ```

3. Make your change in `jsonl_search.py`, the launchers or the tests. The tool stays one file, so
   it runs without installation.
4. Run the same checks as CI:

   ```text
   python scripts/check.py
   ```

5. Record the change in `CHANGELOG.md` and update the page in `docs/` that describes the behavior.
6. Open a pull request that explains what changed and why.

## Pull request checklist

- [ ] `python scripts/check.py` passes
- [ ] New behavior has a test; tests make their own data in a temporary folder
- [ ] No real personal data anywhere, also not in test data or screenshots
- [ ] Changed the index schema or the stored normalization? `INDEX_FORMAT` is raised
- [ ] Record values are shown with `Text(...)` or `escape(...)`, never as Rich markup
- [ ] `run.ps1` and `jsonl_search.cmd` are still ASCII-only
- [ ] `CHANGELOG.md` and `docs/` updated; changed output? `python scripts/docs_screenshots.py`

## Code of Conduct

Please follow the [Code of Conduct](CODE_OF_CONDUCT.md) in all interactions.
