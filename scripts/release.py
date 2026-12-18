"""Release helper for CI: checks a version tag, writes the release notes and builds the zip.

    python scripts/release.py check v1.2.0      tag matches __version__ and CHANGELOG.md has a section
    python scripts/release.py notes 1.2.0       print that CHANGELOG.md section
    python scripts/release.py zip OUT.zip       build the download with the files users need

Used by the release job in .github/workflows/ci.yml; runs on any Python 3.10+.
"""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# What a user needs to run the tool; the launchers set up everything else.
RELEASE_FILES = [
    "jsonl_search.py",
    "run.ps1",
    "run.sh",
    "jsonl_search.cmd",
    "pyproject.toml",
    "README.md",
    "CHANGELOG.md",
    "LICENSE",
    "demo/make_demo_data.py",
]
CRLF_SUFFIXES = {".ps1", ".cmd"}       # Windows PowerShell 5.1 and cmd.exe, see .gitattributes
EXECUTABLE = {"run.sh"}


def version() -> str:
    text = (ROOT / "jsonl_search.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit("jsonl_search.py has no __version__")
    return match.group(1)


def notes(ver: str) -> str:
    """The CHANGELOG.md section for one version, without its heading."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(ver)}\b.*?$\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if not match or not match.group(1).strip():
        raise SystemExit(f"CHANGELOG.md has no section for {ver}")
    return match.group(1).strip() + "\n"


def check(tag: str) -> str:
    ver = version()
    if tag != f"v{ver}":
        raise SystemExit(f"Tag {tag} does not match __version__ {ver}; expected v{ver}.")
    notes(ver)
    return ver


def build_zip(out: Path) -> None:
    ver = version()
    prefix = f"jsonl_search-v{ver}/"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in RELEASE_FILES:
            data = (ROOT / name).read_bytes()
            if Path(name).suffix in CRLF_SUFFIXES:
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            info = zipfile.ZipInfo(prefix + name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if name in EXECUTABLE else 0o644) << 16
            zf.writestr(info, data)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("check", "notes", "zip"):
        print(__doc__, file=sys.stderr)
        return 2
    cmd, arg = argv
    if cmd == "check":
        print(check(arg))
    elif cmd == "notes":
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(notes(arg))
    else:
        build_zip(Path(arg))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
