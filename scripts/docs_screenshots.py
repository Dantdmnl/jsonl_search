#!/usr/bin/env python3
"""Remake the terminal images in docs/assets from fictional demo data.

Generates demo data in a temporary folder, indexes it, runs a few commands
through the real command handler and saves what they print as SVG. Nothing
from the user's own files is used. The images contain no timestamps or paths,
so running this twice gives the same files.

    python scripts/docs_screenshots.py            # all images
    python scripts/docs_screenshots.py --only show
"""

import argparse
import io
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "demo"))

import jsonl_search as js  # noqa: E402
import make_demo_data  # noqa: E402
from rich.console import Console  # noqa: E402

WIDTH = 104
ASSETS = ROOT / "docs" / "assets"


def scenes(example: dict) -> dict[str, tuple[str, list[str]]]:
    """name -> (window title, commands)."""
    return {
        "search": ("search", ["search lastname:muller birthdate:1985"]),
        "show": ("show", [f"show {example['customer_id']}"]),
        "any": ("any field", [f"search any:{example['email'].upper()}"]),
        "fields": ("fields", ["fields"]),
        "errors": ("errors", ["errors 4"]),
        "count": ("count", ["count tags:vip", "count sku:router paid:false", "count ~first:zo"]),
    }


def _strip_web_fonts(svg: str) -> str:
    """Keep the images self-contained: no font downloads from a CDN."""
    return re.sub(r',?\s*url\("https?://[^"]+"\)\s*format\("[^"]+"\)', "", svg)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--only", help="make one image, e.g. 'show'")
    args = p.parse_args(argv)

    ASSETS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        data = Path(tmp) / "demo_customers.jsonl"
        stats = make_demo_data.generate(data, 40_000, seed=42)
        js.console = Console(file=io.StringIO())             # silence indexing progress
        index = data.with_name(data.name + ".idx")
        if not js.build_index(data, index, 2):
            print(js.console.file.getvalue(), file=sys.stderr)
            return 1
        state = js.AppState(data, index)
        state.load_fields()
        try:
            todo = scenes(stats["example"])
            if args.only:
                if args.only not in todo:
                    p.error(f"unknown image {args.only!r}; choose from {', '.join(todo)}")
                todo = {args.only: todo[args.only]}
            for name, (title, commands) in todo.items():
                rec = Console(record=True, width=WIDTH, file=io.StringIO(), force_terminal=True,
                              color_system="truecolor")
                js.console = rec
                for command in commands:
                    rec.print(f"[bold bright_cyan]❯[/] {command}", highlight=False)
                    parts = command.split()
                    js._dispatch(parts[0], parts[1:], state, 1)
                out = ASSETS / f"{name}.svg"
                out.write_text(_strip_web_fonts(rec.export_svg(title=f"jsonl_search — {title}")),
                               encoding="utf-8", newline="\n")
                print(f"wrote {out.relative_to(ROOT)}")
        finally:
            state.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
