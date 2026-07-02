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

__version__ = "1.1.0"

import sys

if "--version" in sys.argv or "-V" in sys.argv:
    print(f"jsonl_search {__version__}")
    sys.exit(0)

import json
import sqlite3
import argparse
import atexit
import logging
import re
import signal
import time
import unicodedata
import uuid
import multiprocessing as mp
from multiprocessing.pool import Pool as MpPool
from pathlib import Path
from datetime import datetime
from typing import Callable

log = logging.getLogger("jsonl_search")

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
# Larger batches reduce SQLite commit overhead, especially on Windows.
BATCH_SIZE   = 200_000
RESULTS_PAGE = 10

# ── Field skip patterns ───────────────────────────────────────────────────────
# Fields whose cleaned names contain any of these are skipped at index time.
_SKIP_PATTERNS = (
    "url", "html", "photo", "image", "icon", "logo",
    "systemmodstamp", "lastcurequest", "lastcuupdate",
    "modifiedby", "createdby",
)

def _should_skip(field: str) -> bool:
    fl = field.lower().replace("_", "")
    return any(p in fl for p in _SKIP_PATTERNS)


# ── Pattern-based value normalizers ──────────────────────────────────────────
_WHITESPACE_PUNCT = re.compile(r"[ \t\-().+/]+")

def _norm_phone(v: str) -> str:
    """Generic E.164-ish: strip formatting, preserve/expand leading + or 00.
    Handles formats like +31..., (+ 1)..., 00..., and plain local numbers.
    """
    v = v.strip()
    # Detect a + sign in the leading punctuation (e.g. "+31" or "(+1)")
    leading = re.match(r"^[\s().]*\+", v)
    had_plus = bool(leading)
    v = _WHITESPACE_PUNCT.sub("", v)
    if had_plus:
        v = "+" + v
    elif v.startswith("00"):
        v = "+" + v[2:]
    return v

def _norm_text(v: str) -> str:
    """Lowercase + strip diacritics so accented/unaccented forms match."""
    return unicodedata.normalize("NFD", v.lower()).encode("ascii", "ignore").decode()

def _norm_email(v: str) -> str:
    return v.strip().lower()

_DATE_SEP = re.compile(r"[/-]")

def _norm_date(v: str) -> str:
    """Normalise common date formats to ISO YYYY-MM-DD.
    Partial inputs (YYYY or YYYY-MM) are returned as-is for prefix search."""
    v = v.strip()
    if re.fullmatch(r"\d{8}", v):
        return f"{v[:4]}-{v[4:6]}-{v[6:]}"
    parts = _DATE_SEP.split(v)
    if len(parts) == 3:
        a, b, c = parts
        if len(a) == 4:  return f"{a}-{b.zfill(2)}-{c.zfill(2)}"
        if len(c) == 4:  return f"{c}-{b.zfill(2)}-{a.zfill(2)}"
    if len(parts) == 2 and len(parts[0]) == 4:
        return f"{parts[0]}-{parts[1].zfill(2)}"
    return v

def _norm_id(v: str) -> str:
    """Strip spaces/dashes and uppercase — for document/ID numbers."""
    return re.sub(r"[\s\-]", "", v).upper()

_NORMALIZER_PATTERNS: list[tuple[str, Callable[[str], str]]] = [
    ("email",    _norm_email),
    ("phone",    _norm_phone),
    ("mobile",   _norm_phone),
    ("fax",      _norm_phone),
    ("date",     _norm_date),
    ("birth",    _norm_date),
    ("valid",    _norm_date),
    ("expires",  _norm_date),
    ("id_num",   _norm_id),
    ("idnum",    _norm_id),
    ("passport", _norm_id),
    ("document", _norm_id),
    ("bsn",      _norm_id),
    ("ssn",      _norm_id),
    ("name",     _norm_text),
    ("nation",   _norm_text),
    ("country",  _norm_text),
    ("city",     _norm_text),
]

def _pick_normalizer(field: str) -> Callable[[str], str] | None:
    fl = field.lower()
    for pattern, fn in _NORMALIZER_PATTERNS:
        if pattern in fl:
            return fn
    return None

def normalize(field: str, value: str) -> str:
    fn = _pick_normalizer(field)
    return fn(value) if fn and value else value

def _norm_hint(field: str) -> str:
    fn = _pick_normalizer(field)
    return {
        _norm_phone: "E.164 (strip formatting, 00→+)",
        _norm_email: "lowercase",
        _norm_date:  "ISO date (YYYY-MM-DD)",
        _norm_id:    "uppercase, strip spaces",
        _norm_text:  "lowercase, no accents",
    }.get(fn, "")  # type: ignore

def _is_partial_date(field: str, value: str) -> bool:
    if _pick_normalizer(field) is not _norm_date:
        return False
    v = value.strip()
    return bool(re.fullmatch(r"\d{4}", v) or re.fullmatch(r"\d{4}-\d{1,2}", v))


# ── Field alias generation ────────────────────────────────────────────────────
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

def _make_aliases(fields: list[str]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for f in fields:
        candidates: set[str] = set()
        lower = f.lower()
        candidates.add(lower)
        clean = _VENDOR_PREFIX.sub("", lower)
        clean = re.sub(r"__[a-z]$", "", clean)
        candidates.add(clean)
        candidates.add(clean.replace("_", ""))
        for long, brief in _SHORT_FORMS.items():
            if long in clean:
                candidates.add(brief)
                candidates.add(clean.replace(long, brief).replace("_", ""))
        for alias in candidates:
            if alias and alias not in aliases:
                aliases[alias] = f
    return aliases

INDEXED_FIELDS: list[str] = []
FIELD_ALIASES:  dict[str, str] = {}

def resolve_field(alias: str) -> str | None:
    return FIELD_ALIASES.get(alias.lower())


# ── Auto-detect indexable fields ─────────────────────────────────────────────
def detect_fields(data_path: Path) -> list[str]:
    """
    Sample up to DETECT_SAMPLE records from the file and return the union of
    all string-valued fields that pass the skip filter, preserving first-seen
    order.  Sampling guards against sparse records where the first record may
    not have all fields.
    """
    DETECT_SAMPLE = 50
    seen_fields: dict[str, None] = {}   # ordered set
    records_read = 0

    with open(data_path, "rb") as fh:
        for _ in range(max(200, DETECT_SAMPLE * 10)):
            raw = fh.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    continue
                for k, v in obj.items():
                    if isinstance(v, str) and not _should_skip(k) and k not in seen_fields:
                        seen_fields[k] = None
                records_read += 1
                if records_read >= DETECT_SAMPLE:
                    break
            except (json.JSONDecodeError, AttributeError):
                continue

    return list(seen_fields.keys())


# ── SQLite helpers ────────────────────────────────────────────────────────────
def _table(field: str) -> str:
    """Map field name → safe SQLite identifier (lowercase, non-alphanumeric → _)."""
    clean = re.sub(r"[^a-z0-9]", "_", field.lower()).strip("_")
    return re.sub(r"_+", "_", clean)

def _ensure_schema(con: sqlite3.Connection) -> None:
    cur = con.cursor()
    for field in INDEXED_FIELDS:
        t = _table(field)
        cur.execute(f"CREATE TABLE IF NOT EXISTS idx_{t} (value TEXT NOT NULL, offset INTEGER NOT NULL)")
        cur.execute(f"CREATE INDEX IF NOT EXISTS idx_{t}_v ON idx_{t}(value COLLATE NOCASE)")
    cur.execute("CREATE TABLE IF NOT EXISTS _meta (key TEXT PRIMARY KEY, value TEXT)")
    con.commit()

def _get_meta(con: sqlite3.Connection, key: str) -> str | None:
    try:
        row = con.execute("SELECT value FROM _meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None

def _set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT OR REPLACE INTO _meta(key,value) VALUES(?,?)", (key, value))
    con.commit()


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

def _worker(args: tuple) -> tuple[str, int, int]:
    file_path, start, end, indexed_fields, temp_db = args
    con = sqlite3.connect(temp_db)
    # Fast, disposable per-worker databases. The final index is durable.
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA locking_mode=EXCLUSIVE")
    con.execute("PRAGMA page_size=32768")
    con.execute("PRAGMA mmap_size=0")
    con.execute("PRAGMA cache_size=-200000")
    cur = con.cursor()
    for field in indexed_fields:
        cur.execute(f"CREATE TABLE IF NOT EXISTS idx_{_table(field)} (value TEXT, offset INTEGER)")
    con.commit()
    batch: dict[str, list] = {f: [] for f in indexed_fields}
    total = errors = local_bytes = 0

    def flush() -> None:
        for field in indexed_fields:
            cur.executemany(f"INSERT INTO idx_{_table(field)} VALUES(?,?)", batch[field])
            batch[field].clear()
        con.commit()

    # Block reads keep memory usage low even for very large files.
    CHUNK = 32 * 1024 * 1024  # 32MB chunks
    with open(file_path, "rb") as fh:
        fh.seek(start)

        buffer = b""
        file_cursor = start

        while file_cursor < end:
            # Lees veilig een stuk file zonder RAM vol te trekken
            to_read = min(CHUNK, end - file_cursor)
            chunk = fh.read(to_read)
            if not chunk:
                break

            file_cursor += len(chunk)
            local_bytes += len(chunk)
            if _progress_queue is not None:
                _progress_queue.put(len(chunk))
            data = buffer + chunk

            # Split on newlines and keep the incomplete tail for the next chunk.
            lines = data.split(b"\n")
            buffer = lines.pop()  # keep the trailing incomplete line

            # Absolute offset van de eerste byte in 'data'
            offset_cursor = file_cursor - len(data)
            for raw in lines:
                line_bytes = raw + b"\n"
                offset = offset_cursor
                offset_cursor += len(line_bytes)

                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue

                try:
                    obj = json.loads(line)
                except Exception:
                    errors += 1
                    continue

                if not isinstance(obj, dict):
                    errors += 1
                    continue

                total += 1
                for field in indexed_fields:
                    val = obj.get(field)
                    if val and isinstance(val, str):
                        norm = normalize(field, val)
                        if norm:
                            batch[field].append((norm, offset))
                            if len(batch[field]) >= BATCH_SIZE:
                                flush()

        # Process the final line when the file does not end with a newline.
        if buffer:
            offset = file_cursor - len(buffer)
            line = buffer.decode("utf-8", errors="replace").strip()
            if line:
                try:
                    obj = json.loads(line)
                except Exception:
                    errors += 1
                else:
                    if isinstance(obj, dict):
                        total += 1
                        for field in indexed_fields:
                            val = obj.get(field)
                            if val and isinstance(val, str):
                                norm = normalize(field, val)
                                if norm:
                                    batch[field].append((norm, offset))
                                    if len(batch[field]) >= BATCH_SIZE:
                                        flush()
                    else:
                        errors += 1
    flush()
    con.close()
    return temp_db, total, errors


def build_index(data_path: Path, index_path: Path, n_workers: int) -> bool:
    global INDEXED_FIELDS, FIELD_ALIASES
    console.print("[dim]Detecting fields …[/]", end="\r")
    fields = detect_fields(data_path)
    if not fields:
        console.print("[red]Could not read any fields.[/] Is this a valid JSONL file?")
        return False
    seen: set[str] = set()
    unique: list[str] = []
    for f in fields:
        t = _table(f)
        if t not in seen:
            seen.add(t); unique.append(f)
    INDEXED_FIELDS = unique
    FIELD_ALIASES  = _make_aliases(unique)
    skipped = len(fields) - len(unique)
    console.print(f"  [dim]Detected [bold]{len(unique)}[/] fields ({skipped} skipped as duplicates)[/]")

    file_size = data_path.stat().st_size
    chunks    = _find_chunk_boundaries(data_path, n_workers)
    n_workers = max(1, min(n_workers, len(chunks)))
    console.print(f"  [dim]{n_workers} workers · {file_size / 1_073_741_824:.1f} GB[/]\n")

    tmp_dir = index_path.parent
    run_id = f"{time.time_ns()}_{uuid.uuid4().hex[:8]}"
    tmp_dbs = [str(tmp_dir / f"_jls_tmp_{run_id}_{i}.db") for i in range(n_workers)]

    def _cleanup() -> None:
        for p in tmp_dbs:
            for ext in ("", "-wal", "-shm"):
                Path(p + ext).unlink(missing_ok=True)

    atexit.register(_cleanup)
    _cleanup()

    progress_queue: mp.Queue = mp.Queue()
    worker_args = [(str(data_path), s, e, INDEXED_FIELDS, tmp_dbs[i]) for i, (s, e) in enumerate(chunks)]
    pool: MpPool | None = None
    total_records = total_errors = 0

    try:
        worker_pool = mp.Pool(processes=n_workers, initializer=_worker_init, initargs=(progress_queue,))
        pool = worker_pool
        result = worker_pool.map_async(_worker, worker_args)
        worker_pool.close()

        with Progress(SpinnerColumn(), TextColumn("[bold cyan]{task.description}"),
                      BarColumn(), TaskProgressColumn(), TimeRemainingColumn(), console=console) as prog:
            task      = prog.add_task(f"Parsing ({n_workers} cores) …", total=file_size)
            completed = 0
            while not result.ready():
                # Drain pending progress updates without blocking.
                while not progress_queue.empty():
                    try:
                        completed += progress_queue.get_nowait()
                    except Exception:
                        break
                prog.update(task, completed=min(completed, file_size))
                time.sleep(0.15)
            # Drain any remaining messages after result.ready()
            while True:
                try:
                    completed += progress_queue.get_nowait()
                except Exception:
                    break
            prog.update(task, completed=file_size)

        if pool is not None:
            pool.join()
        for _, n_lines, n_errors in result.get():
            total_records += n_lines; total_errors += n_errors
    except (KeyboardInterrupt, Exception) as exc:
        if pool is not None:
            pool.terminate()
            pool.join()
        _cleanup()
        if isinstance(exc, KeyboardInterrupt):
            console.print("\n[yellow]Indexing cancelled.[/]")
        else:
            console.print(f"\n[red]Indexing failed:[/] {exc}")
            log.exception("build_index error")
        return False

    try:
        con = sqlite3.connect(index_path)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA cache_size=-262144")
        _ensure_schema(con)
        cur = con.cursor()
        for field in INDEXED_FIELDS:
            t = _table(field)
            cur.execute(f"DELETE FROM idx_{t}")
            cur.execute(f"DROP INDEX IF EXISTS idx_{t}_v")
        con.commit()

        with Progress(SpinnerColumn(), TextColumn("[bold cyan]{task.description}"),
                      BarColumn(), TaskProgressColumn(), TimeRemainingColumn(), console=console) as prog:
            task = prog.add_task("Merging …", total=len(tmp_dbs))
            for tmp_db in tmp_dbs:
                if not Path(tmp_db).exists():
                    prog.advance(task); continue
                src = sqlite3.connect(_db_uri(tmp_db), uri=True)
                src.execute("PRAGMA cache_size=-32768")
                for field in INDEXED_FIELDS:
                    t = _table(field)
                    src_cur = src.execute(f"SELECT value, offset FROM idx_{t}")
                    while True:
                        chunk = src_cur.fetchmany(50_000)
                        if not chunk: break
                        cur.executemany(f"INSERT INTO idx_{t}(value, offset) VALUES(?,?)", chunk)
                src.close()
                con.commit()
                for ext in ("", "-wal", "-shm"):
                    Path(tmp_db + ext).unlink(missing_ok=True)
                prog.advance(task)

        with Progress(SpinnerColumn(), TextColumn("[bold cyan]{task.description}"),
                      BarColumn(), TaskProgressColumn(), console=console) as prog:
            task = prog.add_task("Building indexes …", total=len(INDEXED_FIELDS))
            for field in INDEXED_FIELDS:
                t = _table(field)
                con.execute(f"CREATE INDEX idx_{t}_v ON idx_{t}(value COLLATE NOCASE)")
                con.commit()
                prog.advance(task)

        _set_meta(con, "data_path",   str(data_path.resolve()))
        stat = data_path.stat()
        _set_meta(con, "data_size",   str(stat.st_size))
        _set_meta(con, "data_mtime",  str(stat.st_mtime_ns))
        _set_meta(con, "indexed_at",  datetime.now().isoformat(timespec="seconds"))
        _set_meta(con, "total_lines", str(total_records))
        _set_meta(con, "errors",      str(total_errors))
        _set_meta(con, "fields",      json.dumps(INDEXED_FIELDS))
        _set_meta(con, "version",     __version__)
        con.close()
    except Exception as exc:
        _cleanup()
        console.print(f"\n[red]Merge failed:[/] {exc}")
        log.exception("merge error")
        return False

    console.print(f"\n[bold green]✓[/] Indexed [bold]{total_records:,}[/] records "
                  f"([yellow]{total_errors}[/] parse errors) → [dim]{index_path}[/]")
    return True


# ── Record fetcher ────────────────────────────────────────────────────────────
def fetch_record(fh, offset: int) -> dict | None:
    try:
        fh.seek(offset)
        raw = fh.readline()
        if not raw: return None
        obj = json.loads(raw.decode("utf-8", errors="replace").strip())
        return obj if isinstance(obj, dict) else None
    except (json.JSONDecodeError, OSError, ValueError):
        return None


# ── Display helpers ───────────────────────────────────────────────────────────
def _detect_id_field(rec: dict) -> str | None:
    for name in rec:
        if name.lower().strip("_") in ("id", "uuid", "key", "guid", "recordid", "pk"):
            return name
    for name, val in rec.items():
        if name.lower().endswith("id") and val:
            return name
    return None

def _detect_name_field(rec: dict) -> str | None:
    for candidate in ("name", "fullname", "full_name", "displayname",
                       "display_name", "title", "label", "username"):
        for name in rec:
            if name.lower().replace("_", "") == candidate and rec.get(name):
                return name
    return None

def _select_summary_columns(records: list[dict]) -> list[str]:
    if not records: return []
    non_empty = [k for k in records[0].keys() if any(r.get(k) for r in records)]
    priority = []
    for k in non_empty:
        kl = k.lower().replace("_", "")
        if any(p in kl for p in ("name", "fullname")):            score = 100
        elif any(p in kl for p in ("email", "mail")):             score = 90
        elif any(p in kl for p in ("phone", "mobile", "tel")):    score = 80
        elif any(p in kl for p in ("birth", "dob", "birthdate")): score = 70
        elif any(p in kl for p in ("date", "time")):              score = 60
        elif any(p in kl for p in ("address", "street", "city")): score = 50
        elif any(p in kl for p in ("country", "nation", "state")):score = 45
        elif any(p in kl for p in ("status", "type", "class")):   score = 40
        elif any(p in kl for p in ("id", "uuid", "key")):         score = 30
        else:                                                      score = 10
        priority.append((score, k))
    priority.sort(key=lambda x: -x[0])
    return [k for _, k in priority[:8]]

def render_summary_table(records: list[dict], title: str = "") -> Table:
    cols = _select_summary_columns(records)
    if not cols and records:
        cols = list(records[0].keys())[:6]
    tbl = Table(title=title, box=box.ROUNDED, show_lines=True,
                header_style="bold magenta", title_style="bold white", border_style="bright_black")
    for col in cols:
        tbl.add_column(col, overflow="fold", max_width=35, min_width=4)
    for rec in records:
        tbl.add_row(*[str(rec.get(c) or "") for c in cols])
    return tbl

def render_full_record(rec: dict) -> Panel:
    id_field   = _detect_id_field(rec)
    name_field = _detect_name_field(rec)
    title_val  = (rec.get(name_field) if name_field else None) or (rec.get(id_field) if id_field else None) or "Record"
    sub_val    = rec.get(id_field, "") if id_field else ""
    tbl = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    tbl.add_column("Field", style="bold cyan", no_wrap=True)
    tbl.add_column("Value", style="white", overflow="fold")
    for k, v in rec.items():
        if v not in ("", None, False):
            tbl.add_row(k, str(v))
    return Panel(tbl, title=f"[bold white]{title_val}[/]",
                 subtitle=f"[dim]{sub_val}[/]" if sub_val and sub_val != title_val else "",
                 border_style="cyan")


# ── Session state ─────────────────────────────────────────────────────────────
class AppState:
    def __init__(self, data_path: Path, index_path: Path):
        self.data_path        = data_path
        self.index_path       = index_path
        self.last_offsets:    list[int]  = []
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
            except Exception: pass
            self._con = None

    def reset_results(self, offsets: list[int], label: str) -> None:
        """Store new search results and invalidate the page cache."""
        self.last_offsets    = offsets
        self.last_label      = label
        self.page            = 0
        self._page_cache     = []
        self._page_cache_idx = -1

    def index_exists(self) -> bool:
        return self.index_path.exists()

    def index_info(self) -> dict:
        if not self.index_exists(): return {}
        try:
            return {k: _get_meta(self.con, k) for k in
                    ("data_path", "data_size", "data_mtime", "indexed_at",
                     "total_lines", "errors", "fields", "version")}
        except Exception:
            return {}

    def load_fields(self) -> None:
        global INDEXED_FIELDS, FIELD_ALIASES
        try:
            raw = _get_meta(self.con, "fields")
            if raw:
                INDEXED_FIELDS = json.loads(raw)
                FIELD_ALIASES  = _make_aliases(INDEXED_FIELDS)
        except Exception as e:
            log.warning("Could not load fields: %s", e)

    def search(self, field: str, value: str, fuzzy: bool = False) -> list[int]:
        t = _table(field)
        try:
            norm = normalize(field, value)
            if _is_partial_date(field, value):
                cur = self.con.execute(
                    f"SELECT offset FROM idx_{t} WHERE value LIKE ? COLLATE NOCASE", (f"{norm}%",))
            elif fuzzy:
                cur = self.con.execute(
                    f"SELECT offset FROM idx_{t} WHERE value LIKE ? COLLATE NOCASE", (f"%{norm}%",))
            else:
                cur = self.con.execute(
                    f"SELECT offset FROM idx_{t} WHERE value = ? COLLATE NOCASE", (norm,))
            return [row[0] for row in cur.fetchall()]
        except sqlite3.OperationalError as e:
            console.print(f"[red]Search error:[/] {e}")
            return []

    def fetch_page(self, page_idx: int) -> list[dict]:
        if page_idx == self._page_cache_idx:
            return self._page_cache
        start   = page_idx * RESULTS_PAGE
        offsets = self.last_offsets[start : start + RESULTS_PAGE]
        records = []
        try:
            with open(self.data_path, "rb") as fh:
                for off in offsets:
                    rec = fetch_record(fh, off)
                    if rec: records.append(rec)
        except OSError as e:
            console.print(f"[red]Read error:[/] {e}")
        self._page_cache     = records
        self._page_cache_idx = page_idx
        return records

    def export(self, path: Path, redact: set[str] | None = None) -> int:
        """Stream current results to a JSONL file, optionally redacting fields."""
        return self.export_offsets(self.last_offsets, path, redact=redact)

    def export_offsets(self, offsets: list[int], path: Path,
                       redact: set[str] | None = None) -> int:
        """Stream arbitrary offsets to a JSONL file with optional field redaction."""
        n = 0
        _REDACT_PLACEHOLDER = "[REDACTED]"
        path = path.expanduser()
        tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
        try:
            if _same_path(path, self.data_path):
                console.print("[red]Refusing to export over the source data file.[/]")
                return 0
            if not path.parent.exists() or not path.parent.is_dir():
                console.print(f"[red]Export error:[/] invalid directory: {path.parent}")
                return 0
            with open(self.data_path, "rb") as src, open(tmp_path, "w", encoding="utf-8") as dst:
                for off in offsets:
                    rec = fetch_record(src, off)
                    if rec:
                        if redact:
                            rec = {
                                k: (_REDACT_PLACEHOLDER if k in redact else v)
                                for k, v in rec.items()
                            }
                        dst.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        n += 1
            tmp_path.replace(path)
        except OSError as e:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            console.print(f"[red]Export error:[/] {e}")
        return n

    @property
    def last_results(self) -> list[dict]:
        return self._page_cache


# ── Multi-term query parser ───────────────────────────────────────────────────
# Unquoted value consumes everything up to the next field: token (allows spaces in values)
_TERM_RE = re.compile(
    r'(~?)([A-Za-z0-9_]+):'
    r'(?:'
    r'"([^"]*)"'
    r'|'
    r'([^"]*?)(?=\s+[A-Za-z0-9_~]+:|$)'
    r')'
)

def parse_terms(raw: str) -> "list[tuple[str, str, bool]] | str":
    terms = []
    for m in _TERM_RE.finditer(raw):
        fuzzy_flag, alias, quoted, unquoted = m.groups()
        value = (quoted if quoted is not None else unquoted or "").strip()
        if not value:
            continue
        field = resolve_field(alias.lower())
        if not field:
            return f"Unknown field: {alias!r}  (type [bold cyan]fields[/] to see all)"
        terms.append((field, value, bool(fuzzy_flag)))
    if not terms:
        return "No valid terms — use  field:value  or  ~field:value  (Tab autocompletes field names)"
    return terms

def intersect_offsets(state: AppState, terms: list) -> tuple:
    sets:   list[set[int]] = []
    labels: list[str]      = []
    for field, value, fuzzy in terms:
        offs = state.search(field, value, fuzzy=fuzzy)
        sets.append(set(offs))
        sym = "≈" if fuzzy else "="
        labels.append(f"[cyan]{field}[/][dim]{sym}[/][yellow]{value!r}[/]")
    if not sets:
        return [], labels
    result = sets[0]
    for s in sets[1:]:
        result &= s
    return sorted(result), labels


# ── Command completer ─────────────────────────────────────────────────────────
COMMANDS = [
    "search", "find", "show", "count", "export",
    "index", "reindex", "info", "fields", "sample",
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
        for alias in sorted(FIELD_ALIASES.keys()):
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
            ("info",        "",                 "Show index metadata"),
            ("fields",      "",                 "List all indexed fields and aliases"),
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
            ("search", 'name:"van der berg" status:active',  "← quote spaces"),
            ("count",  "status:active",                      ""),
            ("show",   "1",                                  "← expand first result"),
            ("export", "results.jsonl",                      "← export last search"),
            ("export", "--force results.jsonl",              "← overwrite an existing export"),
            ("export", "lastname:smith results.jsonl",        "← search + export in one step"),
            ("export", "--redact email,phone results.jsonl", "← mask PII fields"),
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

def run_repl(state: AppState, n_workers: int, no_history: bool = False) -> None:
    atexit.register(state.close)
    history_file = Path.home() / ".jsonl_search_history"
    if no_history:
        from prompt_toolkit.history import InMemoryHistory
        history = InMemoryHistory()
    else:
        history = FileHistory(str(history_file))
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

    if state.index_exists():
        try:
            state.load_fields()
            info = state.index_info()
            banner = (
                f"[bold bright_cyan]jsonl_search[/] [dim]v{__version__} ·[/] "
                f"[yellow]{state.data_path.name}[/]  [dim]·[/]  "
                f"[green]{int(info.get('total_lines') or 0):,} records[/]"
                f"[dim], {len(INDEXED_FIELDS)} fields · indexed "
                f"{info.get('indexed_at', '?')} · type [/][bold cyan]help[/]"
            )
        except Exception as e:
            banner = f"[bold bright_cyan]jsonl_search[/]  [red]Index error: {e}[/]"

        # Warn when the index looks stale or was copied from another source file.
        try:
            indexed_data = info.get("data_path", "")
            if indexed_data and not _same_path(Path(indexed_data), state.data_path):
                console.print(
                    f"[yellow]Warning:[/] Index was built for [dim]{indexed_data}[/], "
                    f"but this session uses [dim]{state.data_path.resolve()}[/]. "
                    f"Run [bold cyan]reindex[/] if that is not intentional."
                )

            current = state.data_path.stat()
            indexed_size = info.get("data_size")
            indexed_mtime = info.get("data_mtime")
            if indexed_size and int(indexed_size) != current.st_size:
                console.print(
                    "[yellow]Warning:[/] Data file size has changed since indexing; "
                    "search results may be stale."
                )
            elif indexed_mtime and int(indexed_mtime) != current.st_mtime_ns:
                console.print(
                    "[yellow]Warning:[/] Data file timestamp has changed since indexing; "
                    "consider running [bold cyan]reindex[/]."
                )

            indexed_at = info.get("indexed_at", "")
            if indexed_at:
                age_days = (datetime.now() - datetime.fromisoformat(indexed_at)).days
                if age_days > 30:
                    console.print(
                        f"[yellow]⚠[/]  Index is [bold]{age_days}[/] days old — "
                        f"consider running [bold cyan]reindex[/] if the source file has changed."
                    )
        except Exception:
            pass
    else:
        banner = (
            f"[bold bright_cyan]jsonl_search[/] [dim]v{__version__} ·[/] "
            f"[yellow]{state.data_path.name}[/]  [dim]·[/]  "
            f"[yellow]no index[/][dim] — type [/][bold cyan]index[/][dim] to build one[/]"
        )
    console.print(banner)

    while True:
        try:
            raw = session.prompt(HTML('<ansibrightcyan><b>\u276f </b></ansibrightcyan>'))
        except KeyboardInterrupt:
            console.print("[dim]^C[/]"); continue
        except EOFError:
            console.print("[dim]bye[/]"); break

        parts = raw.strip().split()
        if not parts: continue
        cmd   = parts[0].lower()
        # Rebuild args as everything after the command, split on whitespace.
        # The query parsers (_coerce_legacy, parse_terms) handle multi-word values.
        args  = parts[1:]
        cmd   = cmd  # already lowercased above
        cmd = cmd.lower()
        if cmd in ("quit", "exit"):
            console.print("[dim]bye[/]"); break
        try:
            _dispatch(cmd, args, state, n_workers)
        except KeyboardInterrupt:
            console.print("[dim]interrupted[/]")
        except Exception as exc:
            console.print(f"[red]Unexpected error:[/] {exc}")
            log.exception("REPL error on %r", cmd)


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
    id_fields = [f for f in INDEXED_FIELDS if any(p in f.lower() for p in ("id", "uuid", "key", "guid"))]
    for field in id_fields:
        offs = state.search(field, value, fuzzy=False)
        if offs:
            with open(state.data_path, "rb") as fh:
                return fetch_record(fh, offs[0])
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
        answer = console.input(f"[bold yellow]{prompt}[/]{suffix}")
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

def _dispatch(cmd: str, args: list[str], state: AppState, n_workers: int) -> None:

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
        tbl = Table(box=box.SIMPLE, show_header=True, header_style="bold magenta")
        tbl.add_column("Field name",  style="white")
        tbl.add_column("Alias",       style="bold cyan")
        tbl.add_column("Normalizer",  style="dim")
        for f in INDEXED_FIELDS:
            tbl.add_row(f, rev.get(f, f.lower()), _norm_hint(f))
        console.print(tbl); return

    if cmd == "info":
        if not state.index_exists():
            console.print("[yellow]No index yet.[/] Run [bold cyan]index[/] first."); return
        info = state.index_info()
        tbl = Table(box=box.SIMPLE, show_header=False)
        tbl.add_column("Key",   style="bold cyan")
        tbl.add_column("Value", style="white")
        tbl.add_row("Tool version",   info.get("version", "pre-1.0"))
        tbl.add_row("Data file",      info.get("data_path", "?"))
        tbl.add_row("Index file",     str(state.index_path))
        tbl.add_row("Indexed at",     info.get("indexed_at", "?"))
        if info.get("data_size"):
            tbl.add_row("Data size",  f"{int(info.get('data_size') or 0):,} bytes")
        tbl.add_row("Total records",  f"{int(info.get('total_lines') or 0):,}")
        tbl.add_row("Indexed fields", str(len(INDEXED_FIELDS)))
        tbl.add_row("Parse errors",   info.get("errors", "0"))
        console.print(Panel(tbl, title="[dim]index info[/]", border_style="bright_black")); return

    if cmd == "index":
        if state.index_exists():
            console.print(
                "[yellow]Index already exists.[/] Use [bold cyan]reindex[/] "
                "to rebuild it, or choose another path with [bold cyan]--index[/]."
            )
            return
        console.print(f"[dim]Building index for [bold]{state.data_path.name}[/] …[/]\n")
        state.close()
        ok = build_index(state.data_path, state.index_path, n_workers)
        if ok: state.load_fields()
        return

    if cmd == "reindex":
        args, yes = _pop_flags(args, {"--yes", "-y"})
        if args:
            console.print("[red]Usage:[/] reindex [--yes]"); return
        if state.index_exists() and not yes:
            if not _confirm_action(
                f"Rebuild index at {state.index_path}? Existing index contents will be replaced."
            ):
                return
        console.print(f"[dim]Building index for [bold]{state.data_path.name}[/] …[/]\n")
        state.close()
        ok = build_index(state.data_path, state.index_path, n_workers)
        if ok: state.load_fields()
        return

    if cmd == "count":
        if not args:
            console.print("[red]Usage:[/] count field:value [field:value …]"); return
        if not state.index_exists():
            console.print("[yellow]No index.[/] Run [bold cyan]index[/] first."); return
        terms = parse_terms(_coerce_legacy(args, fuzzy=False))
        if isinstance(terms, str):
            console.print(f"[red]{terms}[/]"); return
        offsets, labels = intersect_offsets(state, terms)
        console.print(f"  [bold white]{len(offsets):,}[/] match(es)  "
                      f"{'  [dim]+[/]  '.join(labels)}"); return

    if cmd in ("search", "find"):
        if not args:
            console.print(f"[red]Usage:[/] {cmd} field:value [field:value …]"); return
        if not state.index_exists():
            console.print("[yellow]No index.[/] Run [bold cyan]index[/] first."); return
        raw_q = _coerce_legacy(args, fuzzy=(cmd == "find"))
        terms = parse_terms(raw_q)
        if isinstance(terms, str):
            console.print(f"[red]{terms}[/]"); return
        if cmd == "find":
            terms = [(f, v, True) for f, v, _ in terms]
        offsets, labels = intersect_offsets(state, terms)
        label_str = "  [dim]+[/]  ".join(labels)
        if not offsets:
            console.print(f"  [dim]No results for {label_str}[/]"); return
        state.reset_results(offsets, label_str)
        total = len(offsets)
        console.print(f"  [bold white]{total:,}[/] result(s) …", end="\r")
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
        return

    if cmd in ("page", "next", "prev", "n", "p"):
        if not state.last_offsets:
            console.print("[dim]No results yet — run a search first.[/]"); return
        total       = len(state.last_offsets)
        total_pages = max(1, (total + RESULTS_PAGE - 1) // RESULTS_PAGE)
        if cmd in ("next", "n"):   state.page = min(state.page + 1, total_pages - 1)
        elif cmd in ("prev", "p"): state.page = max(state.page - 1, 0)
        elif args:
            try:   state.page = max(0, min(int(args[0]) - 1, total_pages - 1))
            except ValueError:
                console.print("[red]Usage:[/] page <number>"); return
        start = state.page * RESULTS_PAGE
        chunk = state.fetch_page(state.page)
        if not chunk:
            console.print(f"[dim]Already at the end ({total:,} records).[/]"); return
        nav  = "[bold cyan]prev[/][dim] · [/]" if state.page > 0 else ""
        nav += f"[dim]page {state.page + 1}/{total_pages}[/]"
        if state.page < total_pages - 1: nav += "[dim] · [/][bold cyan]next[/]"
        console.print(render_summary_table(chunk,
            title=f"{start+1}–{min(start+RESULTS_PAGE, total)} of {total:,}"))
        console.print(f"  {nav}"); return

    if cmd == "show":
        if not args:
            console.print("[red]Usage:[/] show <#N>  or  show <id-value>"); return
        token = args[0]
        rec   = None
        if token.isdigit():
            idx = int(token) - 1
            page_recs = state.last_results
            if not page_recs and not state.last_offsets:
                console.print("[dim]No results yet — run a search first.[/]"); return
            if 0 <= idx < len(page_recs):
                rec = page_recs[idx]
            else:
                console.print(f"[red]#{token}[/] out of range (page has {len(page_recs)} records)."); return
        else:
            if not state.index_exists():
                console.print("[yellow]No index.[/] Run [bold cyan]index[/] first."); return
            rec = _lookup_by_value(state, token)
            if not rec:
                console.print(f"[dim]No record found for [yellow]{token!r}[/].[/]"); return
        if rec: console.print(render_full_record(rec)); return

    if cmd == "export":
        if not state.index_exists():
            console.print("[yellow]No index.[/] Run [bold cyan]index[/] first."); return

        # Parse redact flags
        redact_fields: set[str] = set()
        force_overwrite = False
        remaining = []
        i = 0
        while i < len(args):
            if args[i] in ("--redact", "-r") and i + 1 < len(args):
                for alias in args[i + 1].split(","):
                    f = resolve_field(alias.strip().lower())
                    if f:
                        redact_fields.add(f)
                    else:
                        console.print(f"[yellow]Warning:[/] unknown field: {alias!r}")
                i += 2
            elif args[i] in ("--force", "-f"):
                force_overwrite = True
                i += 1
            else:
                remaining.append(args[i])
                i += 1

        # Loose words without ':' belong to the previous query term. Only tokens
        # with export-like extensions are treated as filenames.
        query_parts = []
        filename_tokens = []

        for token in remaining:
            lower = token.lower()

            # Does this look like an export filename?
            if any(lower.endswith(ext) for ext in (".jsonl", ".json", ".txt", ".csv")):
                filename_tokens.append(token)
                continue

            # Is this a field:value term?
            if ":" in token:
                query_parts.append(token)
                continue

            # Otherwise it is a loose word and belongs to the previous query term.
            if query_parts:
                last = query_parts.pop()
                if ":" in last:
                    field, val = last.split(":", 1)
                else:
                    field = last
                    val = ""

                new_val = f"{val} {token}".strip()

                if " " in new_val:
                    new_val = f'"{new_val}"'

                query_parts.append(f"{field}:{new_val}")
            else:
                safe = token
                if " " in safe:
                    safe = f'"{safe}"'
                query_parts.append(f"default:{safe}")

        fname = filename_tokens[-1] if filename_tokens else None

        # Resolve offsets from query, or fallback to last results
        if query_parts:
            raw_q = _coerce_legacy(query_parts, fuzzy=False)
            terms = parse_terms(raw_q)
            if isinstance(terms, str):
                console.print(f"[red]{terms}[/]"); return
            offsets, labels = intersect_offsets(state, terms)
            label_str = " [dim]+[/] ".join(labels)
            if not offsets:
                console.print(f"[dim]No results for {label_str}[/]"); return
            state.reset_results(offsets, label_str)
        elif state.last_offsets:
            offsets = state.last_offsets
            label_str = state.last_label
        else:
            console.print(
                "[dim]Nothing to export.[/] Run a search first or specify query terms."
            ); return

        if fname is None:
            fname = f"export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jsonl"
        out = Path(fname).expanduser()
        out_parent = out.parent if str(out.parent) else Path(".")
        if not out_parent.exists():
            console.print(f"[red]Export error:[/] directory does not exist: {out_parent}")
            return
        if not out_parent.is_dir():
            console.print(f"[red]Export error:[/] not a directory: {out_parent}")
            return
        if _same_path(out, state.data_path):
            console.print("[red]Refusing to export over the source data file.[/]")
            return
        if out.exists() and not force_overwrite:
            console.print(
                f"[yellow]Refusing to overwrite:[/] {out}. "
                "Choose a new filename or add [bold cyan]--force[/]."
            )
            return
        if redact_fields:
            console.print(
                f" [dim]Redacting fields: [yellow]{', '.join(redact_fields)}[/][/]"
            )

        total = len(offsets)
        console.print(f" [dim]Streaming {total:,} records …[/]", end="\r")
        with Progress(SpinnerColumn(), TextColumn("[bold cyan]{task.description}"),
                      BarColumn(), TaskProgressColumn(), console=console) as prog:
            task = prog.add_task(f"Exporting …", total=total)
            n = 0
            _RE = "[REDACTED]"
            tmp_out = out_parent / f".{out.name}.{uuid.uuid4().hex}.tmp"
            try:
                with open(state.data_path, "rb") as src, open(tmp_out, "w", encoding="utf-8") as dst:
                    for off in offsets:
                        rec = fetch_record(src, off)
                        if rec:
                            if redact_fields:
                                rec = {k: (_RE if k in redact_fields else v)
                                       for k, v in rec.items()}
                            dst.write(json.dumps(rec, ensure_ascii=False) + "\n")
                            n += 1
                        prog.advance(task)
                if force_overwrite:
                    tmp_out.replace(out)
                else:
                    tmp_out.rename(out)
            except OSError as e:
                try:
                    tmp_out.unlink(missing_ok=True)
                except OSError:
                    pass
                console.print(f"[red]Export error:[/] {e}"); return

        console.print(f"[green]✓[/] Exported [bold]{n:,}[/] records → [yellow]{out.resolve()}[/]")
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
        if state.index_path.exists():
            try:
                state.close()
                state.index_path.unlink()
                for ext in ("-wal", "-shm"):
                    state.index_path.with_suffix(state.index_path.suffix + ext).unlink(missing_ok=True)
                deleted.append(f"index ({state.index_path.name})")
            except OSError as e:
                console.print(f"[red]Could not delete index:[/] {e}")
        hist = Path.home() / ".jsonl_search_history"
        if hist.exists():
            try:
                hist.unlink()
                deleted.append("command history")
            except OSError as e:
                console.print(f"[red]Could not delete history:[/] {e}")
        if deleted:
            console.print(f"[green]✓[/]  Deleted: {', '.join(deleted)}")
            console.print("[dim]Run [bold cyan]index[/] to rebuild the index.[/]")
        else:
            console.print("[dim]Nothing to purge.[/]")
        return

    if cmd == "sample":
        # Show N random-ish records from the full file (no search needed)
        if not state.index_exists():
            console.print("[yellow]No index.[/] Run [bold cyan]index[/] first."); return
        try:
            n_sample = int(args[0]) if args else 5
            n_sample = max(1, min(n_sample, 50))
        except ValueError:
            console.print("[red]Usage:[/] sample [N]  (default 5, max 50)"); return
        info = state.index_info()
        total_lines = int(info.get("total_lines") or 0)
        if total_lines == 0:
            console.print("[dim]No records in index.[/]"); return
        import random
        # Pick n_sample evenly-spaced offsets from the first indexed field's table
        if not INDEXED_FIELDS:
            console.print("[dim]No fields loaded.[/]"); return
        t = _table(INDEXED_FIELDS[0])
        try:
            total_idx = state.con.execute(f"SELECT COUNT(*) FROM idx_{t}").fetchone()[0]
            if total_idx == 0:
                console.print("[dim]Index is empty.[/]"); return
            step      = max(1, total_idx // n_sample)
            row_idxs  = [random.randint(i * step, min((i + 1) * step - 1, total_idx - 1))
                         for i in range(n_sample)]
            offsets   = []
            for row_idx in row_idxs:
                row = state.con.execute(
                    f"SELECT offset FROM idx_{t} LIMIT 1 OFFSET ?", (row_idx,)
                ).fetchone()
                if row:
                    offsets.append(row[0])
        except sqlite3.OperationalError as e:
            console.print(f"[red]Sample error:[/] {e}"); return

        records = []
        with open(state.data_path, "rb") as fh:
            for off in offsets:
                rec = fetch_record(fh, off)
                if rec: records.append(rec)
        if records:
            console.print(render_summary_table(records, title=f"Sample of {len(records)} records"))
        return

    console.print(f"[red]Unknown command:[/] {cmd!r}  (type [bold cyan]help[/])")


# ── Entry point ───────────────────────────────────────────────────────────────
def main() -> None:
    p = argparse.ArgumentParser(
        description="Interactive search TUI for large JSONL files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("data",     help="Path to the JSONL data file")
    p.add_argument("--index",  help="Path to index DB (default: <data>.idx)")
    # On Windows (spawn), each worker starts a fresh interpreter.
    # Using half the CPU count avoids spawn overhead and I/O contention.
    default_workers = max(1, mp.cpu_count() // 2) if sys.platform == "win32" else mp.cpu_count()
    p.add_argument("--workers", type=int, default=default_workers, metavar="N",
                   help=f"Worker processes for indexing (default: {default_workers})")
    p.add_argument("--version", action="version", version=f"jsonl_search {__version__}")
    p.add_argument("--verbose", action="store_true", help="Enable debug logging")
    p.add_argument("--history", action="store_true",
                   help="Persist command history to ~/.jsonl_search_history (off by default — search terms may contain PII)")
    args = p.parse_args()

    if args.verbose:
        logging.basicConfig(level=logging.DEBUG)

    data_path  = Path(args.data).expanduser()
    index_path = Path(args.index).expanduser() if args.index else data_path.with_suffix(data_path.suffix + ".idx")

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
    worker_count = min(args.workers, mp.cpu_count())
    if worker_count < args.workers:
        console.print(
            f"[yellow]Requested {args.workers} workers; using {worker_count} "
            "available CPU cores instead.[/]"
        )

    if hasattr(signal, "SIGTERM"):  # SIGTERM not reliably available on Windows
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    run_repl(AppState(data_path, index_path), worker_count, no_history=not args.history)


if __name__ == "__main__":
    mp.freeze_support()
    # fork is fastest on Linux/macOS; Windows only supports spawn
    if sys.platform != "win32":
        mp.set_start_method("fork", force=True)
    main()
