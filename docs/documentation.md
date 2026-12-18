# Documentation website

This site is built with [Zensical](https://zensical.org/) from the Markdown in `docs/`, so the
pages also read well on GitHub. The generated `site/` folder is not committed.

## Preview locally

Use Python 3.10 or later in a separate virtual environment, `.venv-docs`, so it does not mix with
the tool's own `.venv`. From the repository root in PowerShell:

```powershell
python -m venv .venv-docs
.venv-docs\Scripts\python.exe -m pip install -r requirements\docs.txt
.venv-docs\Scripts\zensical.exe serve
```

Open the address Zensical prints and stop it with `Ctrl+C`. To make the same strict build as CI,
run `.venv-docs\Scripts\zensical.exe build --clean --strict`.

## Publish on GitHub Pages

`.github/workflows/docs.yml` builds the site for every change to `docs/`, and publishes it from
`main` once publishing is switched on:

1. In the repository, open **Settings > Pages** and choose **GitHub Actions** as the source.
2. Under **Settings > Secrets and variables > Actions > Variables**, add `DOCS_PUBLISH_ENABLED`
   with the value `true`.
3. Run **Actions > Documentation > Run workflow** on `main`, or push a docs change.

The site is published at `https://dantdmnl.github.io/jsonl_search/`. Update `site_url` in
`zensical.toml` if the repository name changes. Pull requests only build and validate.

## Writing

- Write for the person doing the task: what they want, the commands, and how to check the result.
- Use the command names and messages the tool shows, in backticks.
- Use fictional data only: `example.com` addresses, names from the demo data, never real records.
- Check every statement against the code; the tests are the best source for edge cases.
- Terminal images go in `docs/assets/` and are made with `scripts/docs_screenshots.py`; see
  [Development](development.md#terminal-images).
- Add a new page to `nav` in `zensical.toml`. The strict build fails on broken links and anchors.
