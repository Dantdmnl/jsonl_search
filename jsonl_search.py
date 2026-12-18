#!/usr/bin/env python3
"""
jsonl_search — Interactive search TUI for large JSONL files.

Indexes any JSONL file by all string fields, then lets you search
interactively using multi-field queries with AND logic.

Dependencies:
    pip install rich prompt_toolkit

Usage:
    python jsonl_search.py data.jsonl
    python jsonl_search.py data.jsonl --index /path/to/custom.idx
    python jsonl_search.py data.jsonl --workers 8
"""

__version__ = "1.2.0"

import sys

# Fast path: answer --version before importing the third-party dependencies.
if __name__ == "__main__" and ("--version" in sys.argv[1:] or "-V" in sys.argv[1:]):
    print(f"jsonl_search {__version__}")
    sys.exit(0)

import fnmatch
import json
import os
import random
import shutil
import sqlite3
import argparse
import logging
import re
import signal
import time
import unicodedata
import uuid
import multiprocessing as mp
from array import array
from multiprocessing.pool import Pool as MpPool
from pathlib import Path
from datetime import datetime
from typing import Callable, Iterable

log = logging.getLogger("jsonl_search")
log.addHandler(logging.NullHandler())   # details only with --verbose

# ── Dependency check ──────────────────────────────────────────────────────────
try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.text import Text
    from rich.progress import (
        Progress, SpinnerColumn, BarColumn,
        TaskProgressColumn, TimeRemainingColumn, TextColumn,
    )
    from rich.markup import escape
    from rich import box
except ImportError:
    sys.exit("Missing dependency: pip install rich")

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.history import FileHistory
    from prompt_toolkit.styles import Style as PTStyle
    from prompt_toolkit.formatted_text import HTML
except ImportError:
    sys.exit("Missing dependency: pip install prompt_toolkit")

# ── Cross-platform SQLite URI helper ─────────────────────────────────────────
def _db_uri(p, mode: str = "ro") -> str:
    """
    Build a SQLite URI that works on all platforms.
    Path.as_uri() gives file:///C:/... on Windows and file:///... on Unix,
    both of which SQLite accepts.  A bare f-string with backslashes does not.
    """
    return f"{Path(p).resolve().as_uri()}?mode={mode}"

def _same_path(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


# ─ Tuning constants ──────────────────────────────────────────────────────────
# Rows buffered per worker before a commit; larger batches cut SQLite overhead.
BATCH_SIZE   = 200_000
RESULTS_PAGE = 10
# Values longer than this are not indexed (HTML, base64 images, free-text
# blobs). They stay in the records and are counted in `info`. 0 = no limit.
MAX_VALUE_LEN = 1024
# Index layout version. Older indexes must be rebuilt with `reindex`.
INDEX_FORMAT = "2"
# How many unreadable lines are remembered for the `errors` command.
ERROR_SAMPLES = 100
# Pseudo-field that searches every field at once.
ANY_FIELD = "any"


# ── Reading lines ─────────────────────────────────────────────────────────────
_UTF8_BOM = b"\xef\xbb\xbf"
_STRUCTURAL_LINES = {b"[", b"]", b"],", b"[,", b"{}"}

def parse_line(raw: bytes) -> tuple[dict | None, str | None, bool]:
    """Decode one physical line into a record.

    Returns (record, error, used_fallback_encoding).  `record` and `error` are
    both None for lines that carry no data (blank, NUL padding, the brackets of
    a "one object per line" JSON array).  Accepts what real exports contain
    beyond strict JSON Lines: a UTF-8 BOM, CRLF endings, trailing commas from
    JSON arrays, and Windows-1252 text where UTF-8 is invalid.
    """
    s = raw.strip()
    if s.startswith(_UTF8_BOM):
        s = s[len(_UTF8_BOM):].lstrip()
    s = s.strip(b"\x00").strip()
    if not s or s in _STRUCTURAL_LINES:
        return None, None, False
    if s.endswith(b","):
        s = s[:-1].rstrip()
    fallback = False
    try:
        text = s.decode("utf-8")
    except UnicodeDecodeError:
        text = s.decode("cp1252", errors="replace")
        fallback = True
    try:
        obj = json.loads(text)
    except ValueError as exc:
        obj = None
        error = f"invalid JSON: {getattr(exc, 'msg', str(exc))}"
        # First or last element of a JSON array that shares a line with the bracket.
        for variant in (text[1:] if text.startswith("[") else None,
                        text[:-1] if text.endswith("]") else None):
            if variant:
                try:
                    obj = json.loads(variant)
                    break
                except ValueError:
                    continue
        if obj is None:
            return None, error, fallback
    if isinstance(obj, list) and len(obj) == 1 and isinstance(obj[0], dict):
        obj = obj[0]                   # "[{...}]" on one line
    if not isinstance(obj, dict):
        return None, f"not a JSON object ({type(obj).__name__})", fallback
    return obj, None, fallback


def sniff_format(path: Path) -> str | None:
    """Explain why a file cannot be indexed, or None when it looks usable."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(64 * 1024)
    except OSError as exc:
        return f"cannot read the file: {exc}"
    if not head:
        return "the file is empty"
    magic = {
        b"\x1f\x8b": "gzip-compressed (.gz)",
        b"PK\x03\x04": "a ZIP archive",
        b"BZh": "bzip2-compressed",
        b"\xfd7zXZ\x00": "xz-compressed",
        b"\x28\xb5\x2f\xfd": "zstd-compressed",
        b"7z\xbc\xaf\x27\x1c": "a 7-Zip archive",
        b"SQLite format 3\x00": "a SQLite database",
    }
    for sig, name in magic.items():
        if head.startswith(sig):
            return f"the file is {name}; extract it first (records are read by byte offset)"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")) or (len(head) > 3 and head[1] == 0 and head[3] == 0):
        return ("the file is UTF-16 encoded; convert it to UTF-8 first, e.g.  "
                "python -c \"import sys,shutil; shutil.copyfileobj(open(sys.argv[1],encoding='utf-16'),"
                " open(sys.argv[2],'w',encoding='utf-8'))\" in.jsonl out.jsonl")
    return None


# ── Flattening records into searchable (path, value) pairs ───────────────────
def iter_values(obj, prefix: str = ""):
    """Yield (path, text) for every scalar in a record, at any depth.

    Nested objects become dotted paths (address.city); array elements share
    their parent's path (tags, items.sku).  Numbers and booleans are indexed
    as their JSON text; null is skipped.
    """
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from iter_values(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(obj, list):
        for v in obj:
            yield from iter_values(v, prefix)
    elif isinstance(obj, str):
        if prefix:
            yield prefix, obj
    elif isinstance(obj, bool):
        if prefix:
            yield prefix, "true" if obj else "false"
    elif isinstance(obj, (int, float)):
        if prefix:
            yield prefix, json.dumps(obj)


def iter_leaves(obj, prefix: str = ""):
    """Yield (display path, value) for every non-empty leaf, keeping list indices."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from iter_leaves(v, f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(obj, list):
        if not obj:
            return
        for i, v in enumerate(obj):
            yield from iter_leaves(v, f"{prefix}[{i}]")
    elif obj not in ("", None):
        yield prefix, obj


def redact_record(obj, paths: set[str], prefix: str = ""):
    """Copy of `obj` with every value under one of `paths` replaced."""
    if prefix in paths:
        return REDACTED
    if isinstance(obj, dict):
        return {k: redact_record(v, paths, f"{prefix}.{k}" if prefix else str(k)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_record(v, paths, prefix) for v in obj]
    return obj

REDACTED = "[REDACTED]"


# ── Value normalizers ─────────────────────────────────────────────────────────
# Every normalizer returns case-folded text, so exact lookups can use the
# plain B-tree order and need no COLLATE NOCASE (which only folds ASCII).
_SPACES = re.compile(r"\s+")
_PHONE_PUNCT = re.compile(r"[\s\-().+/]+")

def _norm_default(v: str) -> str:
    """Unicode-aware: compatibility forms unified, case folded, spaces collapsed."""
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", v).casefold()).strip()

def _norm_text(v: str) -> str:
    """Like the default, and accents removed: 'Ångström' == 'angstrom'.

    Only combining marks are dropped, so Cyrillic, Greek, Arabic and CJK text
    keep their letters (an ASCII-only filter would erase them entirely).
    """
    decomposed = unicodedata.normalize("NFKD", v.casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _SPACES.sub(" ", unicodedata.normalize("NFC", stripped)).strip()

def _norm_phone(v: str) -> str:
    """E.164-ish: strip formatting, keep a leading + and turn 00 into +."""
    v = unicodedata.normalize("NFKC", v).strip()
    had_plus = bool(re.match(r"^[\s().]*\+", v))
    v = _PHONE_PUNCT.sub("", v).casefold()
    if had_plus:
        return "+" + v
    if v.startswith("00"):
        return "+" + v[2:]
    return v

def _norm_email(v: str) -> str:
    return unicodedata.normalize("NFKC", v).strip().casefold()

_DATE_SEP = re.compile(r"[/.\-]")

def _norm_date(v: str) -> str:
    """Common date notations to ISO YYYY-MM-DD; anything else falls back to default.

    Partial inputs (YYYY or YYYY-MM) are kept partial for prefix search.  An
    ISO timestamp keeps its time part after the date.
    """
    s = v.strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})([T ].*)?", s)
    if m:
        return f"{m[1]}-{m[2].zfill(2)}-{m[3].zfill(2)}" + (m[4] or "").casefold()
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    parts = _DATE_SEP.split(s)
    if all(p.isdigit() for p in parts):
        if len(parts) == 3:
            a, b, c = parts
            if len(a) == 4:  return f"{a}-{b.zfill(2)}-{c.zfill(2)}"
            if len(c) == 4:  return f"{c}-{b.zfill(2)}-{a.zfill(2)}"
        if len(parts) == 2 and len(parts[0]) == 4:
            return f"{parts[0]}-{parts[1].zfill(2)}"
    return _norm_default(s)

def _norm_id(v: str) -> str:
    """Strip spaces/dashes — for document and ID numbers."""
    return re.sub(r"[\s\-]", "", unicodedata.normalize("NFKC", v)).casefold()

_NORMALIZER_PATTERNS: list[tuple[str, Callable[[str], str]]] = [
    ("email",    _norm_email),
    ("phone",    _norm_phone),
    ("mobile",   _norm_phone),
    ("fax",      _norm_phone),
    ("date",     _norm_date),
    ("birth",    _norm_date),
    ("dob",      _norm_date),
    ("valid",    _norm_date),
    ("expir",    _norm_date),
    ("idnum",    _norm_id),
    ("passport", _norm_id),
    ("document", _norm_id),
    ("iban",     _norm_id),
    ("bsn",      _norm_id),
    ("ssn",      _norm_id),
    ("name",     _norm_text),
    ("nation",   _norm_text),
    ("country",  _norm_text),
    ("city",     _norm_text),
    ("street",   _norm_text),
]

def _leaf(field: str) -> str:
    """Last path segment, lowercased, without separators: 'Address.Zip_Code' → 'zipcode'."""
    return re.sub(r"[\s_\-]", "", field.rsplit(".", 1)[-1].lower())

def _pick_normalizer(field: str) -> Callable[[str], str]:
    leaf = _leaf(field)
    for pattern, fn in _NORMALIZER_PATTERNS:
        if pattern in leaf:
            return fn
    return _norm_default

def normalize(field: str, value: str) -> str:
    return _pick_normalizer(field)(value) if value else value

def normalize_fuzzy(field: str, value: str) -> str:
    """Normalization for substring search: only what cannot break a partial match.

    A partial phone number must not gain a '+' and a partial date must not be
    re-ordered, so those fields only lose formatting characters.
    """
    fn = _pick_normalizer(field)
    if fn is _norm_phone:
        return _PHONE_PUNCT.sub("", value).casefold()
    if fn is _norm_text:
        return _norm_text(value)
    return _norm_default(value)

def _norm_hint(field: str) -> str:
    return {
        _norm_phone:   "phone: no formatting, 00→+",
        _norm_email:   "lowercase",
        _norm_date:    "ISO date (YYYY-MM-DD)",
        _norm_id:      "no spaces/dashes, lowercase",
        _norm_text:    "lowercase, no accents",
        _norm_default: "lowercase",
    }[_pick_normalizer(field)]

def _is_partial_date(field: str, value: str) -> bool:
    if _pick_normalizer(field) is not _norm_date:
        return False
    v = value.strip()
    return bool(re.fullmatch(r"\d{4}", v) or re.fullmatch(r"\d{4}[-/.]\d{1,2}", v))


# ── Field aliases ─────────────────────────────────────────────────────────────
_VENDOR_PREFIX = re.compile(r"^[a-z]+__")   # strips vendor__FieldName__c → fieldname

_SHORT_FORMS: dict[str, str] = {
    "firstname":    "first",
    "lastname":     "last",
    "middlename":   "middle",
    "birthdate":    "birth",
    "mobilephone":  "mobile",
    "phonenumber":  "phone",
    "emailaddress": "email",
    "nationality":  "nation",
    "zipcode":      "zip",
    "postalcode":   "postal",
}

def _clean_alias(text: str) -> str:
    clean = _VENDOR_PREFIX.sub("", text.lower())
    clean = re.sub(r"__[a-z]$", "", clean)
    return re.sub(r"[^\w.]+", "_", clean).strip("_")

def _make_aliases(fields: list[str]) -> dict[str, str]:
    """Map every accepted spelling to a field path.

    Full paths win over shorthands; a bare leaf name ('city' for 'address.city')
    is only an alias when no other field already claims it.
    """
    aliases: dict[str, str] = {}
    later: list[tuple[str, str]] = []
    for f in fields:
        lower = f.lower()
        clean = _clean_alias(f)
        candidates = [lower, clean, clean.replace("_", "")]
        for long, brief in _SHORT_FORMS.items():
            if long in clean.replace("_", "") and "." not in clean:
                candidates += [brief, clean.replace("_", "").replace(long, brief)]
        for alias in candidates:
            if alias and alias != ANY_FIELD and alias not in aliases:
                aliases[alias] = f
        if "." in clean:
            leaf = clean.rsplit(".", 1)[-1]
            later += [(leaf, f), (leaf.replace("_", ""), f)]
    for alias, f in later:
        if alias and alias != ANY_FIELD and alias not in aliases:
            aliases[alias] = f
    return aliases

INDEXED_FIELDS: list[str] = []
FIELD_ALIASES:  dict[str, str] = {}
FIELD_IDS:      dict[str, int] = {}

def resolve_field(alias: str) -> str | None:
    if alias.lower() == ANY_FIELD:
        return ANY_FIELD
    lower = alias.lower()
    return (FIELD_ALIASES.get(lower) or FIELD_ALIASES.get(_clean_alias(alias))
            or FIELD_ALIASES.get(lower.replace("_", "")))

def _parse_skip_patterns(text: str | None) -> list[str]:
    return [p.strip().lower() for p in (text or "").split(",") if p.strip()]

def _skipped(path: str, patterns: list[str]) -> bool:
    lower = path.lower()
    return any(fnmatch.fnmatchcase(lower, p) for p in patterns)


# ── SQLite helpers ────────────────────────────────────────────────────────────
def _like_escape(value: str) -> str:
    """Escape LIKE wildcards so user input such as '50%' or 'a_b' is literal."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

_ID_TOKENS = {"id", "uuid", "guid", "key", "pk"}

def _is_id_field(name: str) -> bool:
    """True for identifier-like field names: id, record_id, recordId, Id__c, user.uuid.

    Plain substring matching would also hit 'valid', 'paid' or 'provider'.
    """
    base = re.sub(r"__[a-z]$", "", name.rsplit(".", 1)[-1], flags=re.IGNORECASE)
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z0-9]+", base)
    return bool(words) and words[-1].lower() in _ID_TOKENS

_SCHEMA = """
CREATE TABLE IF NOT EXISTS _meta  (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS fields (id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE,
                                   n_values INTEGER NOT NULL DEFAULT 0,
                                   n_long INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS entries (field INTEGER NOT NULL, value TEXT NOT NULL, offset INTEGER NOT NULL,
                                    PRIMARY KEY (field, value, offset)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS errors (offset INTEGER PRIMARY KEY, reason TEXT NOT NULL);
"""

def _get_meta(con: sqlite3.Connection, key: str) -> str | None:
    try:
        row = con.execute("SELECT value FROM _meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None

def _set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT OR REPLACE INTO _meta(key,value) VALUES(?,?)", (key, value))
    con.commit()

def _remove_db_files(path: Path) -> None:
    for ext in ("", "-wal", "-shm", "-journal"):
        Path(str(path) + ext).unlink(missing_ok=True)


# ── Indexer ───────────────────────────────────────────────────────────────────
def _find_chunk_boundaries(file_path: Path, n_chunks: int) -> list[tuple[int, int]]:
    size   = file_path.stat().st_size
    approx = max(1, size // n_chunks)
    bounds: list[tuple[int, int]] = []
    with open(file_path, "rb") as fh:
        start = 0
        for i in range(n_chunks):
            if i == n_chunks - 1:
                bounds.append((start, size)); break
            fh.seek(start + approx)
            fh.readline()
            end = fh.tell()
            if end >= size:
                bounds.append((start, size)); break
            bounds.append((start, end))
            start = end
    return bounds

# Progress queue: workers push byte increments, main process drains.
# mp.Queue works correctly under both fork and spawn (Windows).
_progress_queue: mp.Queue = None  # type: ignore

def _worker_init(q: mp.Queue) -> None:
    global _progress_queue
    _progress_queue = q

def _worker(args: tuple) -> dict:
    """Index one byte range of the file into a private, disposable database."""
    file_path, start, end, temp_db, max_len, skip_patterns = args
    con = sqlite3.connect(temp_db)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA locking_mode=EXCLUSIVE")
    con.execute("PRAGMA cache_size=-200000")
    con.execute("CREATE TABLE paths (id INTEGER PRIMARY KEY, path TEXT NOT NULL, "
                "n_values INTEGER NOT NULL, n_long INTEGER NOT NULL)")
    con.execute("CREATE TABLE rows (field INTEGER NOT NULL, value TEXT NOT NULL, offset INTEGER NOT NULL)")
    con.execute("CREATE TABLE errors (offset INTEGER NOT NULL, reason TEXT NOT NULL)")

    path_ids: dict[str, int] = {}
    n_values: list[int] = []
    n_long: list[int] = []
    normalizers: list[Callable[[str], str]] = []
    skipped_paths: set[str] = set()
    rows: list[tuple[int, str, int]] = []
    stats = {"records": 0, "errors": 0, "fallback": 0, "long": 0, "empty": 0}
    error_samples: list[tuple[int, str]] = []

    def flush() -> None:
        con.executemany("INSERT INTO rows VALUES(?,?,?)", rows)
        rows.clear()
        con.commit()

    def index_line(raw: bytes, offset: int) -> None:
        obj, error, fallback = parse_line(raw)
        if fallback:
            stats["fallback"] += 1
        if error:
            stats["errors"] += 1
            if len(error_samples) < ERROR_SAMPLES:
                error_samples.append((offset, error))
            return
        if obj is None:
            return
        stats["records"] += 1
        had_value = False
        for path, text in iter_values(obj):
            fid = path_ids.get(path)
            if fid is None:
                if path in skipped_paths:
                    continue
                if skip_patterns and _skipped(path, skip_patterns):
                    skipped_paths.add(path)
                    continue
                fid = path_ids[path] = len(n_values)
                n_values.append(0); n_long.append(0)
                normalizers.append(_pick_normalizer(path))
            if max_len and len(text) > max_len:
                n_long[fid] += 1
                stats["long"] += 1
                continue
            norm = normalizers[fid](text)
            if norm:
                rows.append((fid, norm, offset))
                n_values[fid] += 1
                had_value = True
        if not had_value:
            stats["empty"] += 1
        if len(rows) >= BATCH_SIZE:
            flush()

    # Block reads keep memory usage low even for very large files.
    CHUNK = 32 * 1024 * 1024
    with open(file_path, "rb") as fh:
        fh.seek(start)
        buffer = b""
        file_cursor = start
        while file_cursor < end:
            chunk = fh.read(min(CHUNK, end - file_cursor))
            if not chunk:
                break
            file_cursor += len(chunk)
            if _progress_queue is not None:
                _progress_queue.put(len(chunk))
            data = buffer + chunk
            lines = data.split(b"\n")
            buffer = lines.pop()                 # incomplete tail waits for the next block
            offset = file_cursor - len(data)     # absolute offset of data[0]
            for raw in lines:
                index_line(raw, offset)
                offset += len(raw) + 1
        if buffer:                               # last line without a trailing newline
            index_line(buffer, file_cursor - len(buffer))

    flush()
    con.executemany("INSERT INTO paths VALUES(?,?,?,?)",
                    [(i, p, n_values[i], n_long[i]) for p, i in path_ids.items()])
    con.executemany("INSERT INTO errors VALUES(?,?)", error_samples)
    con.commit()
    con.close()
    stats["db"] = temp_db
    return stats


def _drain_queue(q: "mp.Queue") -> int:
    """Sum all pending progress increments without blocking."""
    total = 0
    while True:
        try:
            total += q.get_nowait()
        except Exception:  # queue.Empty, or a closed queue during shutdown
            return total


def _check_free_space(folder: Path, data_size: int) -> None:
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return
    # The finished index is often close to the data size; the staging copy and
    # SQLite's sort files need about as much again while it is built.
    if free < 2 * data_size:
        console.print(
            f"[yellow]Warning:[/] only {free / 1_073_741_824:.1f} GB free in {escape(str(folder))}; "
            f"indexing a {data_size / 1_073_741_824:.1f} GB file can temporarily need twice that or more. "
            "Use [bold cyan]--index[/] to put the index on another drive."
        )


def build_index(data_path: Path, index_path: Path, n_workers: int,
                max_value_len: int = MAX_VALUE_LEN, skip_fields: str | None = None) -> bool:
    """Index every field of every record.

    Fields are discovered while reading, so a field that first appears on the
    last line is still indexed.  The index is built in a temporary file and
    swapped in only on success: an interrupted run leaves an existing index
    untouched.
    """
    global INDEXED_FIELDS, FIELD_ALIASES, FIELD_IDS
    problem = sniff_format(data_path)
    if problem:
        console.print(f"[red]Cannot index {escape(data_path.name)}:[/] {escape(problem)}")
        return False

    file_size = data_path.stat().st_size
    chunks    = _find_chunk_boundaries(data_path, n_workers)
    n_workers = max(1, min(n_workers, len(chunks)))
    console.print(f"  [dim]{n_workers} workers · {file_size / 1_073_741_824:.2f} GB[/]\n")
    tmp_dir = index_path.parent
    _check_free_space(tmp_dir, file_size)

    run_id = f"{time.time_ns()}_{uuid.uuid4().hex[:8]}"
    tmp_dbs = [tmp_dir / f"_jls_tmp_{run_id}_{i}.db" for i in range(len(chunks))]
    staging = tmp_dir / f"_jls_tmp_{run_id}_staging.db"
    building = tmp_dir / f"{index_path.name}.building-{run_id}"
    skip_patterns = _parse_skip_patterns(skip_fields)

    def _cleanup() -> None:
        for p in (*tmp_dbs, staging, building):
            _remove_db_files(p)

    progress_queue: mp.Queue = mp.Queue()
    worker_args = [(str(data_path), s, e, str(tmp_dbs[i]), max_value_len, skip_patterns)
                   for i, (s, e) in enumerate(chunks)]
    pool: MpPool | None = None
    con: sqlite3.Connection | None = None
    totals = {"records": 0, "errors": 0, "fallback": 0, "long": 0, "empty": 0}
    saved_env = {k: os.environ.get(k) for k in ("SQLITE_TMPDIR", "TMP", "TEMP")}

    try:
        pool = mp.Pool(processes=n_workers, initializer=_worker_init, initargs=(progress_queue,))
        result = pool.map_async(_worker, worker_args)
        pool.close()
        with Progress(SpinnerColumn(), TextColumn("[bold cyan]{task.description}"),
                      BarColumn(), TaskProgressColumn(), TimeRemainingColumn(), console=console) as prog:
            task      = prog.add_task(f"Parsing ({n_workers} cores) …", total=file_size)
            completed = 0
            while not result.ready():
                completed += _drain_queue(progress_queue)
                prog.update(task, completed=min(completed, file_size))
                time.sleep(0.15)
            _drain_queue(progress_queue)
            prog.update(task, completed=file_size)
        pool.join()
        pool = None
        worker_stats = result.get()
        for st in worker_stats:
            for k in totals:
                totals[k] += st[k]

        # SQLite sorts in its temp directory; keep that next to the index
        # instead of a possibly small system drive.
        for k in saved_env:
            os.environ[k] = str(tmp_dir.resolve())
        con = sqlite3.connect(_db_uri(building, "rwc"), uri=True)
        con.execute("PRAGMA journal_mode=OFF")      # disposable until the final swap
        con.execute("PRAGMA synchronous=OFF")
        con.execute("PRAGMA cache_size=-524288")
        con.execute("PRAGMA temp_store=FILE")
        con.executescript(_SCHEMA)
        con.execute("ATTACH DATABASE ? AS stage", (_db_uri(staging, "rwc"),))
        con.execute("PRAGMA stage.journal_mode=OFF")
        con.execute("PRAGMA stage.synchronous=OFF")
        con.execute("CREATE TABLE stage.rows (field INTEGER NOT NULL, value TEXT NOT NULL, offset INTEGER NOT NULL)")

        with Progress(SpinnerColumn(), TextColumn("[bold cyan]{task.description}"),
                      BarColumn(), TaskProgressColumn(), TimeRemainingColumn(), console=console) as prog:
            task = prog.add_task("Collecting …", total=len(tmp_dbs))
            for tmp_db in tmp_dbs:
                con.execute("ATTACH DATABASE ? AS src", (_db_uri(tmp_db),))
                con.execute("INSERT OR IGNORE INTO main.fields(path) SELECT path FROM src.paths")
                con.execute("""UPDATE main.fields SET
                                 n_values = n_values + (SELECT n_values FROM src.paths p WHERE p.path = fields.path),
                                 n_long   = n_long   + (SELECT n_long   FROM src.paths p WHERE p.path = fields.path)
                               WHERE path IN (SELECT path FROM src.paths)""")
                con.execute("""INSERT INTO stage.rows
                               SELECT f.id, r.value, r.offset FROM src.rows r
                               JOIN src.paths p ON p.id = r.field
                               JOIN main.fields f ON f.path = p.path""")
                con.execute(f"""INSERT OR IGNORE INTO main.errors
                                SELECT offset, reason FROM src.errors
                                LIMIT max(0, {ERROR_SAMPLES} - (SELECT COUNT(*) FROM main.errors))""")
                con.commit()
                con.execute("DETACH DATABASE src")
                _remove_db_files(tmp_db)
                prog.advance(task)

        with Progress(SpinnerColumn(), TextColumn("[bold cyan]{task.description}"),
                      TextColumn("[dim]sorting on disk — the slowest step on large files[/]"),
                      console=console) as prog:
            prog.add_task("Writing index …", total=None)
            # Sorted insert into the WITHOUT ROWID table appends pages in order.
            con.execute("""INSERT OR IGNORE INTO main.entries(field, value, offset)
                           SELECT field, value, offset FROM stage.rows ORDER BY field, value, offset""")
            con.commit()
        con.execute("DETACH DATABASE stage")
        _remove_db_files(staging)

        stat = data_path.stat()
        for key, value in (
            ("format",      INDEX_FORMAT),
            ("data_path",   str(data_path.resolve())),
            ("data_size",   str(stat.st_size)),
            ("data_mtime",  str(stat.st_mtime_ns)),
            ("indexed_at",  datetime.now().isoformat(timespec="seconds")),
            ("total_lines", str(totals["records"])),
            ("errors",      str(totals["errors"])),
            ("fallback_decoded", str(totals["fallback"])),
            ("long_values", str(totals["long"])),
            ("empty_records", str(totals["empty"])),
            ("max_value_len", str(max_value_len)),
            ("skip_fields", ",".join(skip_patterns)),
            ("version",     __version__),
        ):
            _set_meta(con, key, value)
        con.execute("PRAGMA journal_mode=DELETE")
        con.close()
        con = None

        # Swap the finished index in. Old WAL/SHM files belong to the old index.
        for ext in ("-wal", "-shm"):
            Path(str(index_path) + ext).unlink(missing_ok=True)
        os.replace(building, index_path)
    except KeyboardInterrupt:
        console.print("\n[yellow]Indexing cancelled.[/] Any existing index was left unchanged.")
        return False
    except Exception as exc:  # noqa: BLE001 - report every failure, keep the old index
        console.print(f"\n[red]Indexing failed:[/] {escape(str(exc))}")
        log.exception("build_index error")
        return False
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if pool is not None:
            pool.terminate()
            pool.join()
        if con is not None:
            con.close()
        _cleanup()

    _report_index(totals, index_path)
    return True


def _report_index(totals: dict, index_path: Path) -> None:
    console.print(f"\n[bold green]✓[/] Indexed [bold]{totals['records']:,}[/] records "
                  f"→ [dim]{escape(str(index_path))}[/]")
    if totals["errors"]:
        console.print(f"  [yellow]{totals['errors']:,}[/] unreadable line(s) — "
                      "type [bold cyan]errors[/] to see which and why.")
        if totals["records"] == 0:
            console.print("  [yellow]No records were found.[/] The file is probably not JSON Lines "
                          "(one JSON object per line), e.g. pretty-printed JSON or CSV.")
    if totals["fallback"]:
        console.print(f"  [dim]{totals['fallback']:,} line(s) were not valid UTF-8 and were read as Windows-1252.[/]")
    if totals["long"]:
        console.print(f"  [dim]{totals['long']:,} value(s) longer than the --max-value-length limit "
                      "were not indexed (they are still shown and exported).[/]")
    if totals["empty"]:
        console.print(f"  [dim]{totals['empty']:,} record(s) had no searchable value.[/]")


# ── Record fetcher ────────────────────────────────────────────────────────────
def fetch_record(fh, offset: int) -> dict | None:
    try:
        fh.seek(offset)
        raw = fh.readline()
    except (OSError, ValueError):
        return None
    if not raw:
        return None
    obj, _, _ = parse_line(raw)
    return obj


# ── Display helpers ───────────────────────────────────────────────────────────
def _detect_id_field(rec: dict) -> str | None:
    for name, val in rec.items():
        if _is_id_field(name) and val not in ("", None) and not isinstance(val, (dict, list)):
            return name
    return None

def _detect_name_field(rec: dict) -> str | None:
    for candidate in ("name", "fullname", "displayname", "title", "label", "username"):
        for name in rec:
            if name.lower().replace("_", "") == candidate and rec.get(name):
                return name
    return None

def _cell(value) -> Text:
    """Render a data value as plain text: record content is never Rich markup."""
    if value is None or value == "":
        return Text("")
    if isinstance(value, bool):
        return Text("true" if value else "false")
    if isinstance(value, (dict, list)):
        return Text(json.dumps(value, ensure_ascii=False))
    return Text(str(value))

def _summary_values(rec: dict) -> dict[str, object]:
    """One-line view of a record: nested objects become dotted columns
    (address.city), lists of scalars are joined, lists of objects are left to
    `show` because they do not fit in a table cell."""
    flat: dict[str, object] = {}
    def walk(obj, prefix: str) -> None:
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                walk(v, path)
            elif isinstance(v, list):
                if v and all(not isinstance(x, (dict, list)) for x in v):
                    flat[path] = ", ".join("" if x is None else _cell(x).plain for x in v)
            elif v not in ("", None):
                flat[path] = v
    walk(rec, "")
    return flat

def _column_score(path: str) -> int:
    leaf = path.rsplit(".", 1)[-1].lower().replace("_", "")
    if any(p in leaf for p in ("name", "fullname")):            return 100
    if any(p in leaf for p in ("email", "mail")):               return 90
    if any(p in leaf for p in ("phone", "mobile", "tel")):      return 80
    if any(p in leaf for p in ("birth", "dob")):                return 70
    if any(p in leaf for p in ("city", "town")):                return 55
    if any(p in leaf for p in ("date", "time")):                return 50
    if any(p in leaf for p in ("status", "state", "type")):     return 45
    if any(p in leaf for p in ("country", "nation")):           return 40
    if _is_id_field(path):                                      return 35
    if any(p in leaf for p in ("address", "street", "zip", "postal")): return 30
    return 10

def _select_summary_columns(flat_records: list[dict], max_columns: int = 8) -> list[str]:
    if not flat_records: return []
    keys: dict[str, None] = {}
    for rec in flat_records:
        for k in rec:
            keys.setdefault(k, None)
    priority = []
    for k in keys:
        values = [str(r[k]) for r in flat_records if k in r]
        score = _column_score(k)
        if sum(map(len, values)) / len(values) > 40:
            score -= 25                         # long free text makes a poor column
        if len(values) * 2 < len(flat_records):
            score -= 60                         # mostly empty on this page
        priority.append((score, k))
    priority.sort(key=lambda x: -x[0])          # stable: keeps file order within a score
    return [k for _, k in priority[:max_columns]]

def render_summary_table(records: list[dict], title: str = "", first_number: int = 1) -> Table:
    flat = [_summary_values(r) for r in records]
    max_columns = max(3, min(8, (console.width - 8) // 14))
    cols = _select_summary_columns(flat, max_columns)
    tbl = Table(title=title, box=box.ROUNDED, show_lines=True,
                header_style="bold magenta", title_style="bold white", border_style="bright_black")
    tbl.add_column("#", style="dim", no_wrap=True, justify="right")
    for col in cols:
        tbl.add_column(escape(col), overflow="fold", max_width=35, min_width=4)
    for n, rec in enumerate(flat, start=first_number):
        tbl.add_row(str(n), *[_cell(rec.get(c)) for c in cols])
    return tbl

def render_full_record(rec: dict) -> Panel:
    id_field   = _detect_id_field(rec)
    name_field = _detect_name_field(rec)
    title_val  = (rec.get(name_field) if name_field else None) or (rec.get(id_field) if id_field else None) or "Record"
    sub_val    = rec.get(id_field, "") if id_field else ""
    tbl = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    tbl.add_column("Field", style="bold cyan", no_wrap=True)
    tbl.add_column("Value", style="white", overflow="fold")
    for path, v in iter_leaves(rec):
        tbl.add_row(Text(path), _cell(v))
    subtitle = f"[dim]{escape(str(sub_val))}[/]" if sub_val and sub_val != title_val else ""
    return Panel(tbl, title=f"[bold white]{escape(str(title_val))}[/]",
                 subtitle=subtitle, border_style="cyan")


# ── Query terms → SQL ─────────────────────────────────────────────────────────
Term = tuple[str, str, bool]   # (field path or ANY_FIELD, raw value, fuzzy)

def _prefix_range(prefix: str) -> tuple[str, str]:
    """[low, high) bounds selecting all strings that start with `prefix`."""
    return prefix, prefix + "\U0010ffff"

def term_sql(field: str, value: str, fuzzy: bool) -> tuple[str, tuple]:
    """SQL selecting the offsets that match one term, plus its parameters."""
    if field == ANY_FIELD:
        if fuzzy:
            return ("SELECT offset FROM entries WHERE value LIKE ? ESCAPE '\\'",
                    ("%" + _like_escape(_norm_text(value)) + "%",))
        # Each normalizer may turn the input into a different stored form.
        groups: dict[str, list[int]] = {}
        for path, fid in FIELD_IDS.items():
            groups.setdefault(normalize(path, value), []).append(fid)
        if not groups:
            return "SELECT offset FROM entries WHERE 0", ()
        clauses, params = [], []
        for norm, ids in groups.items():
            clauses.append(f"(value = ? AND field IN ({','.join(map(str, ids))}))")
            params.append(norm)
        return f"SELECT offset FROM entries WHERE {' OR '.join(clauses)}", tuple(params)

    fid = FIELD_IDS.get(field, -1)
    if _is_partial_date(field, value):
        low, high = _prefix_range(normalize(field, value))
        return ("SELECT offset FROM entries WHERE field = ? AND value >= ? AND value < ?",
                (fid, low, high))
    if fuzzy:
        return ("SELECT offset FROM entries WHERE field = ? AND value LIKE ? ESCAPE '\\'",
                (fid, "%" + _like_escape(normalize_fuzzy(field, value)) + "%"))
    norm = normalize(field, value)
    if _pick_normalizer(field) is _norm_phone:
        # '+31612345678' and '0612345678' are the same number written with and
        # without a country code: also match on the last 9 digits.
        digits = re.sub(r"\D", "", norm)
        if len(digits) >= 9:
            return ("SELECT offset FROM entries WHERE field = ? AND (value = ? OR value LIKE ?)",
                    (fid, norm, "%" + digits[-9:]))
    return "SELECT offset FROM entries WHERE field = ? AND value = ?", (fid, norm)

def query_sql(terms: list[Term]) -> tuple[str, tuple]:
    """AND all terms with INTERSECT, so SQLite does the set work instead of Python."""
    parts: list[str] = []
    params: list = []
    for field, value, fuzzy in terms:
        sql, p = term_sql(field, value, fuzzy)
        parts.append(sql)
        params.extend(p)
    if len(parts) == 1:
        return f"SELECT DISTINCT offset FROM ({parts[0]})", tuple(params)
    return " INTERSECT ".join(parts), tuple(params)

def term_labels(terms: list[Term]) -> list[str]:
    return [f"[cyan]{escape(field)}[/][dim]{'≈' if fuzzy else '='}[/][yellow]{escape(repr(value))}[/]"
            for field, value, fuzzy in terms]


# ── Session state ─────────────────────────────────────────────────────────────
class AppState:
    def __init__(self, data_path: Path, index_path: Path):
        self.data_path        = data_path
        self.index_path       = index_path
        # array('q') stores 8 bytes per hit instead of ~36 for a list of ints.
        self.last_offsets:    array = array("q")
        self.last_label       = ""
        self.page             = 0
        self._page_cache:     list[dict] = []
        self._page_cache_idx: int        = -1
        self._con:            sqlite3.Connection | None = None

    @property
    def con(self) -> sqlite3.Connection:
        if self._con is None:
            if not self.index_path.exists():
                raise FileNotFoundError(f"Index not found: {self.index_path}")
            c = sqlite3.connect(_db_uri(self.index_path), uri=True)
            c.execute("PRAGMA cache_size=-65536")
            if sys.platform != "win32":  # mmap_size unsupported on Windows
                c.execute("PRAGMA mmap_size=2147483648")
            c.execute("PRAGMA temp_store=MEMORY")
            self._con = c
        return self._con

    def close(self) -> None:
        if self._con:
            try: self._con.close()
            except sqlite3.Error: pass
            self._con = None

    def reset_results(self, offsets: Iterable[int], label: str) -> None:
        """Store new search results and invalidate the page cache."""
        self.last_offsets    = offsets if isinstance(offsets, array) else array("q", offsets)
        self.last_label      = label
        self.page            = 0
        self._page_cache     = []
        self._page_cache_idx = -1

    def index_exists(self) -> bool:
        return self.index_path.exists()

    def index_problem(self) -> str | None:
        """Why the index cannot be searched, or None when it is ready."""
        if not self.index_exists():
            return "[yellow]No index.[/] Run [bold cyan]index[/] first."
        if _get_meta(self.con, "format") != INDEX_FORMAT:
            return ("[yellow]This index was made by an older version.[/] "
                    "Run [bold cyan]reindex[/] to rebuild it (it now covers every field).")
        return None

    def index_info(self) -> dict:
        if not self.index_exists(): return {}
        try:
            return {k: _get_meta(self.con, k) for k in
                    ("format", "data_path", "data_size", "data_mtime", "indexed_at",
                     "total_lines", "errors", "fallback_decoded", "long_values",
                     "empty_records", "max_value_len", "skip_fields", "version")}
        except sqlite3.Error:
            return {}

    def load_fields(self) -> None:
        global INDEXED_FIELDS, FIELD_ALIASES, FIELD_IDS
        INDEXED_FIELDS, FIELD_ALIASES, FIELD_IDS = [], {}, {}
        try:
            if _get_meta(self.con, "format") != INDEX_FORMAT:
                return
            rows = self.con.execute("SELECT id, path FROM fields ORDER BY id").fetchall()
        except sqlite3.Error as e:
            log.warning("Could not load fields: %s", e)
            return
        FIELD_IDS      = {path: fid for fid, path in rows}
        INDEXED_FIELDS = [path for _, path in rows]
        FIELD_ALIASES  = _make_aliases(INDEXED_FIELDS)

    def field_stats(self) -> dict[str, tuple[int, int]]:
        try:
            return {p: (n, lng) for p, n, lng in
                    self.con.execute("SELECT path, n_values, n_long FROM fields")}
        except sqlite3.Error:
            return {}

    def error_samples(self) -> list[tuple[int, str]]:
        try:
            return self.con.execute("SELECT offset, reason FROM errors ORDER BY offset").fetchall()
        except sqlite3.Error:
            return []

    def query(self, terms: list[Term]) -> array:
        """Sorted offsets of the records matching every term."""
        sql, params = query_sql(terms)
        try:
            cur = self.con.execute(f"SELECT offset FROM ({sql}) ORDER BY offset", params)
            out = array("q")
            while True:
                rows = cur.fetchmany(100_000)
                if not rows:
                    return out
                out.extend(r[0] for r in rows)
        except sqlite3.OperationalError as e:
            console.print(f"[red]Search error:[/] {escape(str(e))}")
            return array("q")

    def count(self, terms: list[Term]) -> int:
        sql, params = query_sql(terms)
        try:
            return self.con.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
        except sqlite3.OperationalError as e:
            console.print(f"[red]Search error:[/] {escape(str(e))}")
            return 0

    def search(self, field: str, value: str, fuzzy: bool = False) -> array:
        return self.query([(field, value, fuzzy)])

    def fetch_offsets(self, offsets: Iterable[int]) -> list[dict]:
        records = []
        try:
            with open(self.data_path, "rb") as fh:
                for off in offsets:
                    rec = fetch_record(fh, off)
                    if rec: records.append(rec)
        except OSError as e:
            console.print(f"[red]Read error:[/] {escape(str(e))}")
        return records

    def read_raw_line(self, offset: int, limit: int = 160) -> str:
        try:
            with open(self.data_path, "rb") as fh:
                fh.seek(offset)
                raw = fh.readline(limit + 1)
        except OSError:
            return ""
        text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        return text if len(text) <= limit else text[:limit] + " …"

    def random_offsets(self, n: int) -> list[int]:
        """Start offsets of up to n random lines, read straight from the data file."""
        size = self.data_path.stat().st_size
        found: dict[int, None] = {}
        with open(self.data_path, "rb") as fh:
            for _ in range(n * 20):
                if len(found) >= n or size == 0:
                    break
                pos = random.randrange(size)
                # Start of the line that contains pos (look back up to 64 KiB).
                back = max(0, pos - 65536)
                fh.seek(back)
                newline = fh.read(pos - back).rfind(b"\n")
                if newline >= 0:
                    start = back + newline + 1
                elif back == 0:
                    start = 0
                else:                            # very long line: take the next one
                    fh.seek(pos)
                    fh.readline()
                    start = fh.tell()
                fh.seek(start)
                raw = fh.readline()
                if raw and parse_line(raw)[0] is not None:
                    found.setdefault(start, None)
        return sorted(found)

    def fetch_page(self, page_idx: int) -> list[dict]:
        if page_idx == self._page_cache_idx:
            return self._page_cache
        start = page_idx * RESULTS_PAGE
        self._page_cache     = self.fetch_offsets(self.last_offsets[start : start + RESULTS_PAGE])
        self._page_cache_idx = page_idx
        return self._page_cache

    def export_offsets(self, offsets: Iterable[int], path: Path,
                       redact: set[str] | None = None, overwrite: bool = False,
                       on_record: Callable[[], None] | None = None) -> int:
        """Stream records to a JSONL file, optionally redacting field paths.

        Writes to a temporary file in the target directory and renames it into
        place, so a failed export never leaves a half-written file behind.
        Raises OSError (or FileExistsError) on failure.
        """
        path = path.expanduser()
        if _same_path(path, self.data_path):
            raise OSError("refusing to export over the source data file")
        parent = path.parent if str(path.parent) else Path(".")
        if not parent.is_dir():
            raise OSError(f"directory does not exist: {parent}")
        if path.exists() and not overwrite:
            raise FileExistsError(f"file exists: {path}")
        tmp_path = parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
        n = 0
        try:
            with open(self.data_path, "rb") as src, open(tmp_path, "w", encoding="utf-8", newline="\n") as dst:
                for off in offsets:
                    rec = fetch_record(src, off)
                    if rec:
                        if redact:
                            rec = redact_record(rec, redact)
                        dst.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        n += 1
                    if on_record:
                        on_record()
            if overwrite:
                os.replace(tmp_path, path)
            else:
                tmp_path.rename(path)       # fails instead of overwriting on Windows
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return n

    @property
    def last_results(self) -> list[dict]:
        return self._page_cache


# ── Multi-term query parser ───────────────────────────────────────────────────
# A field token is anything up to ':' without spaces or quotes, so dotted paths
# such as address.city work. An unquoted value runs up to the next field token.
_FIELD_TOKEN = r'[^\s:"~]+'
_TERM_RE = re.compile(
    rf'(~?)({_FIELD_TOKEN}):'
    r'(?:'
    r'"([^"]*)"'
    r'|'
    rf'(.*?)(?=\s+~?{_FIELD_TOKEN}:|$)'
    r')'
)

def parse_terms(raw: str) -> "list[Term] | str":
    terms = []
    for m in _TERM_RE.finditer(raw):
        fuzzy_flag, alias, quoted, unquoted = m.groups()
        value = (quoted if quoted is not None else unquoted or "").strip()
        if not value:
            continue
        field = resolve_field(alias)
        if not field:
            return f"Unknown field: {escape(repr(alias))}  (type [bold cyan]fields[/] to see all)"
        terms.append((field, value, bool(fuzzy_flag)))
    if not terms:
        return ("No valid terms — use  field:value,  ~field:value  or  any:value  "
                "(Tab autocompletes field names)")
    return terms


# ── Command completer ─────────────────────────────────────────────────────────
COMMANDS = [
    "search", "find", "show", "count", "export",
    "index", "reindex", "info", "fields", "sample", "errors",
    "next", "prev", "n", "p", "page",
    "purge", "help", "clear", "quit", "exit",
]

class SearchCompleter(Completer):
    def get_completions(self, document, complete_event):
        before = document.text_before_cursor
        words  = before.split()
        if not words or (len(words) == 1 and not before.endswith(" ")):
            prefix = words[0] if words else ""
            for cmd in COMMANDS:
                if cmd.startswith(prefix.lower()):
                    yield Completion(cmd, start_position=-len(prefix))
            return
        if words[0].lower() not in ("search", "find", "count", "export"):
            return
        current  = words[-1] if not before.endswith(" ") else ""
        if ":" in current:
            return
        tilde    = "~" if current.startswith("~") else ""
        stripped = current.lstrip("~")
        for alias in [ANY_FIELD, *sorted(FIELD_ALIASES.keys())]:
            if alias.startswith(stripped.lower()):
                yield Completion(tilde + alias + ":", start_position=-len(current), display=alias + ":")


# ── Help ──────────────────────────────────────────────────────────────────────
def build_help() -> Panel:
    from rich.table import Table as RTable
    from rich.console import Group
    from rich.text import Text as RText

    def ct(rows):
        t = RTable(box=None, show_header=False, padding=(0, 2, 0, 0))
        t.add_column(style="bold cyan", no_wrap=True)
        t.add_column(style="yellow",    no_wrap=True)
        t.add_column(style="dim white")
        for r in rows: t.add_row(*r)
        return t

    def et(rows):
        t = RTable(box=None, show_header=False, padding=(0, 2, 0, 0))
        t.add_column(style="dim",        no_wrap=True)
        t.add_column(style="cyan",       no_wrap=True)
        t.add_column(style="dim italic")
        for r in rows: t.add_row(*r)
        return t

    return Panel(Group(
        RText(" Commands", style="bold white"),
        ct([
            ("index",       "",                 "Build the search index if it does not exist"),
            ("reindex",     "[--yes]",          "Rebuild an existing index after confirmation"),
            ("info",        "",                 "Show index metadata and what was not indexed"),
            ("fields",      "",                 "List every indexed field with counts and aliases"),
            ("errors",      "[N]",              "Show lines that could not be read, and why"),
            ("search",      "field:value …",    "Exact match · multiple terms = AND"),
            ("find",        "field:value …",    "Fuzzy match · ~field:val = one fuzzy term"),
            ("count",       "field:value …",    "Count results without loading records"),
            ("show",        "<#N | value>",     "Expand result #N or search by identifier"),
            ("next / n",    "",                 "Next page"),
            ("prev / p",    "",                 "Previous page"),
            ("page",        "<n>",              "Jump to page n"),
            ("export",      "[query] [file]",   "Export results; use --force to overwrite"),
            ("sample",      "[N]",              "Show N random records from the file (default 5)"),
            ("purge",       "[--yes]",          "Delete index + command history after confirmation"),
            ("clear",       "",                 "Clear the screen"),
            ("quit / exit", "",                 "Exit"),
        ]),
        RText(""),
        RText(" Query syntax", style="bold white"),
        et([
            ("search", "email:user@example.com",             ""),
            ("search", "name:smith birthdate:1985",          "← AND, partial date"),
            ("find",   "name:smith",                         "← fuzzy on all terms"),
            ("search", "name:smith ~email:gmail",            "← ~ for one fuzzy term"),
            ("search", "any:user@example.com",               "← look in every field"),
            ("search", "address.city:utrecht",               "← nested field (dotted path)"),
            ("search", 'name:"van der berg" status:active',  "← quote spaces"),
            ("count",  "status:active",                      ""),
            ("show",   "1",                                  "← expand first result"),
            ("export", "results.jsonl",                      "← export last search"),
            ("export", "--force results.jsonl",              "← overwrite an existing export"),
            ("export", "lastname:smith results.jsonl",        "← search + export in one step"),
            ("export", "--redact email,phone results.jsonl", "← mask personal-data fields"),
            ("sample", "10",                                  "← browse 10 random records"),
            ("purge",  "",                                    "← wipe index and history"),
        ]),
        RText(""),
        RText(" Keyboard shortcuts", style="bold white"),
        ct([
            ("\u2191 / \u2193", "", "Command history"),
            ("Tab",    "", "Autocomplete field names"),
            ("Ctrl+C", "", "Cancel current input"),
            ("Ctrl+D", "", "Quit"),
        ]),
    ), border_style="bright_black", title="[dim]help[/]")


# ── REPL ──────────────────────────────────────────────────────────────────────
console = Console()
HISTORY_FILE = Path.home() / ".jsonl_search_history"


def _startup_banner(state: AppState) -> None:
    if not state.index_exists():
        console.print(
            f"[bold bright_cyan]jsonl_search[/] [dim]v{__version__} ·[/] "
            f"[yellow]{escape(state.data_path.name)}[/]  [dim]·[/]  "
            f"[yellow]no index[/][dim] — type [/][bold cyan]index[/][dim] to build one[/]"
        )
        return

    info: dict = {}
    try:
        state.load_fields()
        info = state.index_info()
        console.print(
            f"[bold bright_cyan]jsonl_search[/] [dim]v{__version__} ·[/] "
            f"[yellow]{escape(state.data_path.name)}[/]  [dim]·[/]  "
            f"[green]{int(info.get('total_lines') or 0):,} records[/]"
            f"[dim], {len(INDEXED_FIELDS)} fields · indexed "
            f"{info.get('indexed_at') or '?'} · type [/][bold cyan]help[/]"
        )
    except (sqlite3.Error, ValueError) as e:
        console.print(f"[bold bright_cyan]jsonl_search[/]  [red]Index error: {escape(str(e))}[/]")
        return

    if (problem := state.index_problem()):
        console.print(problem)

    # Warn when the index looks stale or was copied from another source file.
    try:
        indexed_data = info.get("data_path") or ""
        if indexed_data and not _same_path(Path(indexed_data), state.data_path):
            console.print(
                f"[yellow]Warning:[/] Index was built for [dim]{escape(indexed_data)}[/], "
                f"but this session uses [dim]{escape(str(state.data_path.resolve()))}[/]. "
                f"Run [bold cyan]reindex[/] if that is not intentional."
            )
        current = state.data_path.stat()
        indexed_size = info.get("data_size")
        indexed_mtime = info.get("data_mtime")
        if indexed_size and int(indexed_size) != current.st_size:
            console.print(
                "[yellow]Warning:[/] Data file size has changed since indexing; "
                "results will be wrong until you run [bold cyan]reindex[/]."
            )
        elif indexed_mtime and int(indexed_mtime) != current.st_mtime_ns:
            console.print(
                "[yellow]Warning:[/] Data file timestamp has changed since indexing; "
                "consider running [bold cyan]reindex[/]."
            )
        indexed_at = info.get("indexed_at") or ""
        if indexed_at:
            age_days = (datetime.now() - datetime.fromisoformat(indexed_at)).days
            if age_days > 30:
                console.print(
                    f"[yellow]⚠[/]  Index is [bold]{age_days}[/] days old — "
                    f"consider running [bold cyan]reindex[/] if the source file has changed."
                )
    except (OSError, ValueError):
        pass


def _interactive_reader(history_enabled: bool) -> Callable[[], str] | None:
    """A prompt_toolkit reader, or None when there is no usable console."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    if history_enabled:
        history = FileHistory(str(HISTORY_FILE))
    else:
        from prompt_toolkit.history import InMemoryHistory
        history = InMemoryHistory()
    try:
        session: PromptSession = PromptSession(
            history=history,
            completer=SearchCompleter(),
            complete_while_typing=True,
            reserve_space_for_menu=4,
            style=PTStyle.from_dict({
                "prompt":                             "ansibrightcyan bold",
                "completion-menu.completion":         "bg:ansibrightblack ansiwhite",
                "completion-menu.completion.current": "bg:ansicyan ansiblack bold",
            }),
        )
    except Exception as exc:  # noqa: BLE001 - e.g. NoConsoleScreenBufferError in mintty
        log.debug("prompt_toolkit unavailable: %s", exc)
        return None
    return lambda: session.prompt(HTML('<ansibrightcyan><b>❯ </b></ansibrightcyan>'))


def _plain_reader() -> Callable[[], str]:
    """Line reader for pipes, scripts and terminals prompt_toolkit cannot drive."""
    show_prompt = sys.stdin.isatty()
    def read() -> str:
        if show_prompt:
            return input("> ")
        line = sys.stdin.readline()
        if not line:
            raise EOFError
        return line
    return read


def run_repl(state: AppState, n_workers: int, history_enabled: bool = False,
             build_opts: dict | None = None) -> None:
    reader = _interactive_reader(history_enabled) or _plain_reader()
    _startup_banner(state)
    try:
        while True:
            try:
                raw = reader()
            except KeyboardInterrupt:
                console.print("[dim]^C[/]"); continue
            except EOFError:
                console.print("[dim]bye[/]"); break

            parts = raw.strip().split()
            if not parts or parts[0].startswith("#"):
                continue
            cmd, args = parts[0].lower(), parts[1:]
            if cmd in ("quit", "exit"):
                console.print("[dim]bye[/]"); break
            try:
                _dispatch(cmd, args, state, n_workers, build_opts)
            except KeyboardInterrupt:
                console.print("[dim]interrupted[/]")
            except Exception as exc:  # noqa: BLE001 - keep the session alive
                console.print(f"[red]Unexpected error:[/] {escape(str(exc))}")
                log.exception("REPL error on %r", cmd)
    finally:
        state.close()


def _coerce_legacy(args: list[str], fuzzy: bool) -> str:
    """Convert bare  'field word1 word2 extra:term'  to  'field:"word1 word2" extra:term'."""
    if not args or ":" in args[0]:
        return " ".join(args)
    value_parts, extra = [], []
    for a in args[1:]:
        if ":" in a or extra:
            extra.append(a)
        else:
            value_parts.append(a)
    if not value_parts:
        return " ".join(args)
    prefix = "~" if fuzzy else ""
    value  = " ".join(value_parts)
    quoted = f'"{value}"' if " " in value else value
    tail   = " " + " ".join(extra) if extra else ""
    return f"{prefix}{args[0]}:{quoted}{tail}"

def _lookup_by_value(state: AppState, value: str) -> dict | None:
    for field in (f for f in INDEXED_FIELDS if _is_id_field(f)):
        offs = state.search(field, value, fuzzy=False)
        if offs:
            recs = state.fetch_offsets(offs[:1])
            if recs:
                return recs[0]
    return None

def _pop_flags(args: list[str], flags: set[str]) -> tuple[list[str], bool]:
    """Return args without any matching flags, plus whether a flag was present."""
    cleaned: list[str] = []
    found = False
    for arg in args:
        if arg in flags:
            found = True
        else:
            cleaned.append(arg)
    return cleaned, found

def _confirm_action(prompt: str, expected: str | None = None) -> bool:
    suffix = f" Type {expected!r} to continue: " if expected else " Continue? [y/N] "
    try:
        answer = console.input(f"[bold yellow]{escape(prompt)}[/]{suffix}")
    except (KeyboardInterrupt, EOFError):
        console.print("\n[dim]Cancelled.[/]")
        return False
    if expected:
        ok = answer.strip() == expected
    else:
        ok = answer.strip().lower() in ("y", "yes")
    if not ok:
        console.print("[dim]Cancelled.[/]")
    return ok

def _parse_query(args: list[str], fuzzy: bool) -> list[Term] | None:
    """Parse query arguments, print any error, and return None on failure."""
    terms = parse_terms(_coerce_legacy(args, fuzzy=fuzzy))
    if isinstance(terms, str):
        console.print(f"[red]{terms}[/]")
        return None
    if fuzzy:
        terms = [(f, v, True) for f, v, _ in terms]
    return terms

def _object_path(name: str) -> str | None:
    """The path of a nested object, such as 'address' when 'address.city' is indexed."""
    prefix = name.lower().rstrip(".") + "."
    for path in INDEXED_FIELDS:
        if path.lower().startswith(prefix):
            return path[: len(prefix) - 1]
    return None

_EXPORT_EXTENSIONS = (".jsonl", ".ndjson", ".json", ".txt")

def _split_export_args(args: list[str]) -> tuple[list[str], str | None, set[str], bool, str | None]:
    """Split export arguments into (query tokens, filename, redact aliases, force, error)."""
    query: list[str] = []
    filename: str | None = None
    redact: set[str] = set()
    force = False
    i = 0
    while i < len(args):
        token = args[i]
        if token in ("--redact", "-r"):
            if i + 1 >= len(args):
                return [], None, set(), False, "--redact needs a comma-separated field list"
            redact.update(a.strip() for a in args[i + 1].split(",") if a.strip())
            i += 2
            continue
        if token in ("--force", "-f"):
            force = True
        elif token.lower().endswith(_EXPORT_EXTENSIONS) or "/" in token or "\\" in token:
            if ":" in token and not re.match(r"^[A-Za-z]:[\\/]", token):
                query.append(token)            # field:value that happens to end in .txt
            else:
                filename = token
        else:
            query.append(token)
        i += 1
    return query, filename, redact, force, None

def _dispatch(cmd: str, args: list[str], state: AppState, n_workers: int,
              build_opts: dict | None = None) -> None:

    if cmd == "clear":
        console.clear(); return

    if cmd == "help":
        console.print(build_help()); return

    if cmd == "fields":
        if not INDEXED_FIELDS:
            console.print("[dim]No index loaded — run [bold cyan]index[/][dim] first.[/]"); return
        rev: dict[str, str] = {}
        for alias, field in FIELD_ALIASES.items():
            if field not in rev or len(alias) < len(rev[field]):
                rev[field] = alias
        stats = state.field_stats()
        tbl = Table(box=box.SIMPLE, show_header=True, header_style="bold magenta")
        tbl.add_column("Field",       style="white")
        tbl.add_column("Alias",       style="bold cyan")
        tbl.add_column("Values",      justify="right")
        tbl.add_column("Too long",    justify="right", style="yellow")
        tbl.add_column("Normalizer",  style="dim")
        for f in INDEXED_FIELDS:
            n, n_long = stats.get(f, (0, 0))
            tbl.add_row(Text(f), Text(rev.get(f, f.lower())), f"{n:,}",
                        f"{n_long:,}" if n_long else "", _norm_hint(f))
        console.print(tbl)
        console.print("  [dim]Nested fields use dots (address.city); [/][bold cyan]any:value[/][dim] searches every field.[/]")
        return

    if cmd == "info":
        if not state.index_exists():
            console.print("[yellow]No index yet.[/] Run [bold cyan]index[/] first."); return
        info = state.index_info()
        tbl = Table(box=box.SIMPLE, show_header=False)
        tbl.add_column("Key",   style="bold cyan")
        tbl.add_column("Value", style="white")
        tbl.add_row("Tool version",   info.get("version") or "pre-1.0")
        tbl.add_row("Data file",      Text(info.get("data_path") or "?"))
        tbl.add_row("Index file",     Text(str(state.index_path)))
        tbl.add_row("Indexed at",     info.get("indexed_at") or "?")
        if info.get("data_size"):
            tbl.add_row("Data size",  f"{int(info.get('data_size') or 0):,} bytes")
        tbl.add_row("Total records",  f"{int(info.get('total_lines') or 0):,}")
        tbl.add_row("Indexed fields", str(len(INDEXED_FIELDS)))
        tbl.add_row("Unreadable lines", f"{int(info.get('errors') or 0):,}")
        tbl.add_row("Read as Windows-1252", f"{int(info.get('fallback_decoded') or 0):,}")
        tbl.add_row("Values too long to index", f"{int(info.get('long_values') or 0):,}"
                    + (f"  (limit {info.get('max_value_len')} chars)" if info.get("max_value_len") else ""))
        tbl.add_row("Records without values", f"{int(info.get('empty_records') or 0):,}")
        if info.get("skip_fields"):
            tbl.add_row("Skipped fields", Text(info["skip_fields"]))
        if info.get("format") != INDEX_FORMAT:
            tbl.add_row("Index format", "[yellow]old — run reindex[/]")
        console.print(Panel(tbl, title="[dim]index info[/]", border_style="bright_black")); return

    if cmd in ("index", "reindex"):
        args, yes = _pop_flags(args, {"--yes", "-y"})
        if args:
            console.print(f"[red]Usage:[/] {cmd}" + (" [--yes]" if cmd == "reindex" else "")); return
        if cmd == "index" and state.index_exists():
            console.print(
                "[yellow]Index already exists.[/] Use [bold cyan]reindex[/] "
                "to rebuild it, or choose another path with [bold cyan]--index[/]."
            )
            return
        if cmd == "reindex" and state.index_exists() and not yes:
            if not _confirm_action(
                f"Rebuild index at {state.index_path}? The current index stays until the new one is ready."
            ):
                return
        console.print(f"[dim]Building index for [bold]{escape(state.data_path.name)}[/] …[/]\n")
        state.close()
        state.reset_results(array("q"), "")
        if build_index(state.data_path, state.index_path, n_workers, **(build_opts or {})):
            state.load_fields()
        return

    if cmd == "count":
        if not args:
            console.print("[red]Usage:[/] count field:value [field:value …]"); return
        if (problem := state.index_problem()):
            console.print(problem); return
        terms = _parse_query(args, fuzzy=False)
        if terms is None: return
        console.print(f"  [bold white]{state.count(terms):,}[/] match(es)  "
                      f"{'  [dim]+[/]  '.join(term_labels(terms))}"); return

    if cmd in ("search", "find"):
        if not args:
            console.print(f"[red]Usage:[/] {cmd} field:value [field:value …]"); return
        if (problem := state.index_problem()):
            console.print(problem); return
        terms = _parse_query(args, fuzzy=(cmd == "find"))
        if terms is None: return
        label_str = "  [dim]+[/]  ".join(term_labels(terms))
        offsets = state.query(terms)
        if not offsets:
            console.print(f"  [dim]No results for {label_str}[/]"); return
        state.reset_results(offsets, label_str)
        total = len(offsets)
        page_recs = state.fetch_page(0)
        console.print(render_summary_table(
            page_recs,
            title=f"{label_str}  ({total:,} result{'s' if total != 1 else ''})",
        ))
        if total > RESULTS_PAGE:
            total_pages = (total + RESULTS_PAGE - 1) // RESULTS_PAGE
            console.print(
                f"  [dim]Page 1/{total_pages} · [/][bold cyan]next[/]"
                f"[dim] for more · [/][bold cyan]show 1[/]"
                f"[dim]–{min(RESULTS_PAGE, total)} to expand[/]"
            )
        else:
            console.print(f"  [bold cyan]show {'1' if total == 1 else f'1[/][dim]–[/][bold cyan]{total}'}[/]"
                          "[dim] for the full record[/]")
        return

    if cmd in ("page", "next", "prev", "n", "p"):
        if not state.last_offsets:
            console.print("[dim]No results yet — run a search first.[/]"); return
        total       = len(state.last_offsets)
        total_pages = max(1, (total + RESULTS_PAGE - 1) // RESULTS_PAGE)
        if cmd in ("next", "n"):
            if state.page >= total_pages - 1:
                console.print(f"[dim]Already on the last page ({total:,} records).[/]"); return
            state.page += 1
        elif cmd in ("prev", "p"):
            if state.page == 0:
                console.print("[dim]Already on the first page.[/]"); return
            state.page -= 1
        elif args:
            try:   state.page = max(0, min(int(args[0]) - 1, total_pages - 1))
            except ValueError:
                console.print("[red]Usage:[/] page <number>"); return
        start = state.page * RESULTS_PAGE
        chunk = state.fetch_page(state.page)
        nav  = "[bold cyan]prev[/][dim] · [/]" if state.page > 0 else ""
        nav += f"[dim]page {state.page + 1}/{total_pages}[/]"
        if state.page < total_pages - 1: nav += "[dim] · [/][bold cyan]next[/]"
        console.print(render_summary_table(chunk,
            title=f"{start+1}–{min(start+RESULTS_PAGE, total)} of {total:,}", first_number=1))
        console.print(f"  {nav}"); return

    if cmd == "show":
        if not args:
            console.print("[red]Usage:[/] show <#N>  or  show <id-value>"); return
        token = " ".join(args)
        page_recs = state.last_results
        if token.isdigit() and 1 <= int(token) <= len(page_recs):
            console.print(render_full_record(page_recs[int(token) - 1])); return
        # Not a row number on this page: treat it as an identifier value.
        if (problem := state.index_problem()):
            console.print(problem); return
        rec = _lookup_by_value(state, token)
        if rec:
            console.print(render_full_record(rec)); return
        if token.isdigit() and page_recs:
            console.print(f"[red]#{token}[/] is not on this page (it has {len(page_recs)} rows) "
                          "and no record has that identifier.")
        else:
            console.print(f"[dim]No record found for [yellow]{escape(repr(token))}[/].[/]")
        return

    if cmd == "export":
        if (problem := state.index_problem()):
            console.print(problem); return
        query_tokens, fname, redact_aliases, force, error = _split_export_args(args)
        if error:
            console.print(f"[red]Usage:[/] {error}"); return
        redact_fields: set[str] = set()
        for alias in redact_aliases:
            f = resolve_field(alias)
            if f == ANY_FIELD:
                f = None
            f = f or _object_path(alias)
            if f:
                redact_fields.add(f)
            else:
                console.print(f"[red]Unknown field to redact:[/] {escape(repr(alias))}"); return

        if query_tokens:
            terms = _parse_query(query_tokens, fuzzy=False)
            if terms is None: return
            label_str = " [dim]+[/] ".join(term_labels(terms))
            offsets = state.query(terms)
            if not offsets:
                console.print(f"[dim]No results for {label_str}[/]"); return
            state.reset_results(offsets, label_str)
        elif state.last_offsets:
            offsets = state.last_offsets
        else:
            console.print("[dim]Nothing to export.[/] Run a search first or specify query terms."); return

        out = Path(fname or f"export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jsonl").expanduser()
        if redact_fields:
            console.print(f" [dim]Redacting fields: [yellow]{escape(', '.join(sorted(redact_fields)))}[/][/]")
        total = len(offsets)
        try:
            with Progress(SpinnerColumn(), TextColumn("[bold cyan]{task.description}"),
                          BarColumn(), TaskProgressColumn(), console=console) as prog:
                task = prog.add_task("Exporting …", total=total)
                n = state.export_offsets(offsets, out, redact=redact_fields, overwrite=force,
                                         on_record=lambda: prog.advance(task))
        except FileExistsError:
            console.print(f"[yellow]Refusing to overwrite:[/] {escape(str(out))}. "
                          "Choose a new filename or add [bold cyan]--force[/].")
            return
        except OSError as e:
            console.print(f"[red]Export error:[/] {escape(str(e))}"); return
        console.print(f"[green]✓[/] Exported [bold]{n:,}[/] records → [yellow]{escape(str(out.resolve()))}[/]")
        return

    if cmd == "purge":
        args, yes = _pop_flags(args, {"--yes", "-y"})
        if args:
            console.print("[red]Usage:[/] purge [--yes]"); return
        if not yes and not _confirm_action(
            "Delete this tool's index files and command history?", expected="purge"
        ):
            return

        # Delete index and history file — GDPR right-to-erasure helper.
        deleted = []
        state.close()
        state.reset_results(array("q"), "")
        if state.index_path.exists():
            try:
                _remove_db_files(state.index_path)
                deleted.append(f"index ({escape(state.index_path.name)})")
            except OSError as e:
                console.print(f"[red]Could not delete index:[/] {escape(str(e))}")
        if HISTORY_FILE.exists():
            try:
                HISTORY_FILE.unlink()
                deleted.append("command history")
            except OSError as e:
                console.print(f"[red]Could not delete history:[/] {escape(str(e))}")
        if deleted:
            console.print(f"[green]✓[/]  Deleted: {', '.join(deleted)}")
            console.print("[dim]Exports you made are not touched; delete those yourself. "
                          "Run [bold cyan]index[/] to rebuild the index.[/]")
        else:
            console.print("[dim]Nothing to purge.[/]")
        return

    if cmd == "sample":
        try:
            n_sample = int(args[0]) if args else 5
            n_sample = max(1, min(n_sample, 50))
        except ValueError:
            console.print("[red]Usage:[/] sample [N]  (default 5, max 50)"); return
        records = state.fetch_offsets(state.random_offsets(n_sample))
        if records:
            console.print(render_summary_table(records, title=f"Sample of {len(records)} records"))
        else:
            console.print("[dim]No readable records found.[/]")
        return

    if cmd == "errors":
        if (problem := state.index_problem()):
            console.print(problem); return
        info = state.index_info()
        samples = state.error_samples()
        total = int(info.get("errors") or 0)
        if not samples:
            console.print("[green]✓[/] Every non-blank line was read as a record."); return
        tbl = Table(box=box.SIMPLE, header_style="bold magenta",
                    title=f"{total:,} unreadable line(s)" + (f", first {len(samples)} shown" if total > len(samples) else ""))
        tbl.add_column("Byte offset", style="dim", justify="right", no_wrap=True)
        tbl.add_column("Problem", style="yellow")
        tbl.add_column("Line start", overflow="fold")
        for offset, reason in samples[:int(args[0]) if args and args[0].isdigit() else 25]:
            tbl.add_row(f"{offset:,}", Text(reason), Text(state.read_raw_line(offset)))
        console.print(tbl)
        return

    console.print(f"[red]Unknown command:[/] {escape(repr(cmd))}  (type [bold cyan]help[/])")


# ── Entry point ───────────────────────────────────────────────────────────────
def _make_output_unicode_safe() -> None:
    """Never crash on text the console cannot encode.

    Redirected output on Windows defaults to the ANSI code page (cp1252), which
    cannot encode Cyrillic names or progress spinners.  Pipes get UTF-8;
    consoles keep their encoding but replace what they cannot show.
    """
    global console
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.isatty():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    try:
        if not sys.stdin.isatty():        # piped commands are UTF-8, not the ANSI code page
            sys.stdin.reconfigure(encoding="utf-8-sig", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    console = Console()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        description="Interactive search TUI for large JSONL files.",
        epilog="Commands can also be piped in, one per line: "
               "echo count email:a@b.c | python jsonl_search.py data.jsonl",
    )
    p.add_argument("data",     help="Path to the JSONL data file")
    p.add_argument("--index",  help="Path to index DB (default: <data>.idx)")
    # On Windows (spawn), each worker starts a fresh interpreter.
    # Using half the CPU count avoids spawn overhead and I/O contention.
    cpus = os.cpu_count() or 1
    default_workers = max(1, cpus // 2) if sys.platform == "win32" else cpus
    p.add_argument("--workers", type=int, default=default_workers, metavar="N",
                   help=f"Worker processes for indexing (default: {default_workers})")
    p.add_argument("--max-value-length", type=int, default=MAX_VALUE_LEN, metavar="N",
                   help=f"Do not index values longer than N characters, 0 = no limit (default: {MAX_VALUE_LEN})")
    p.add_argument("--skip-fields", metavar="PATTERNS",
                   help="Comma-separated field paths or wildcards not to index, e.g. 'photo,*.html'")
    p.add_argument("--version", "-V", action="version", version=f"jsonl_search {__version__}")
    p.add_argument("--verbose", action="store_true", help="Enable debug logging")
    p.add_argument("--history", action="store_true",
                   help="Persist command history to ~/.jsonl_search_history "
                        "(off by default — search terms may contain personal data)")
    args = p.parse_args(argv)

    if args.verbose:
        logging.basicConfig(level=logging.DEBUG)
    _make_output_unicode_safe()

    data_path  = Path(args.data).expanduser()
    index_path = Path(args.index).expanduser() if args.index else data_path.with_name(data_path.name + ".idx")

    if not data_path.exists():
        p.error(f"Data file not found: {data_path}")
    if not data_path.is_file():
        p.error(f"Not a file: {data_path}")
    if not index_path.parent.exists():
        p.error(f"Index directory does not exist: {index_path.parent}")
    if _same_path(index_path, data_path):
        p.error("Index path must be different from the data file path")
    if args.workers < 1:
        p.error("--workers must be at least 1")
    if args.max_value_length < 0:
        p.error("--max-value-length must be 0 or more")
    worker_count = min(args.workers, cpus)
    if worker_count < args.workers:
        console.print(
            f"[yellow]Requested {args.workers} workers; using {worker_count} "
            "available CPU cores instead.[/]"
        )

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    run_repl(AppState(data_path, index_path), worker_count,
             history_enabled=args.history,
             build_opts={"max_value_len": args.max_value_length, "skip_fields": args.skip_fields})


if __name__ == "__main__":
    mp.freeze_support()
    # fork is fastest on Linux. macOS and Windows keep spawn: forking there is
    # unsafe with system frameworks and unsupported respectively.
    if sys.platform.startswith("linux"):
        mp.set_start_method("fork", force=True)
    main()
