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

__version__ = "1.0.0"

import sys
import json
import sqlite3
import argparse
import atexit
import logging
import re
import signal
import time
import unicodedata
import multiprocessing as mp
from pathlib import Path
from datetime import datetime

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

## ── Cross-platform SQLite URI helper ────────────────────────────────────────
def _db_uri(p, mode: str = "ro") -> str:
    """
    Build a SQLite URI that works on all platforms.
    Path.as_uri() gives file:///C:/... on Windows and file:///... on Unix,
    both of which SQLite accepts.  A bare f-string with backslashes does not.
    """
    return f"{Path(p).resolve().as_uri()}?mode={mode}"


# ─ Tuning constants ──────────────────────────────────────────────────────────
BATCH_SIZE   = 50_000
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
_WHITESPACE_PUNCT = re.compile(r"[\s\-().+/]+")

def _norm_phone(v: str) -> str:
    """Generic E.164-ish: strip formatting, expand 00 → +."""
    v = _WHITESPACE_PUNCT.sub("", v).strip()
    if v.startswith("00"):
        v = "+" + v[2:]
    return v

def _norm_text(v: str) -> str:
    """Lowercase + strip diacritics so accented/unaccented forms match."""
    return unicodedata.normalize("NFD", v.lower()).encode("ascii", "ignore").decode()

def _norm_email(v: str) -> str:
    return v.strip().lower()

_DATE_SEP = re.compile(r"[/\-]")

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

_NORMALIZER_PATTERNS: list[tuple[str, object]] = [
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

def _pick_normalizer(field: str):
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
    """Read first parseable record, return string fields that pass the skip filter."""
    with open(data_path, "rb") as fh:
        for _ in range(200):
            raw = fh.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                return [
                    k for k, v in obj.items()
                    if isinstance(v, str) and not _should_skip(k)
                ]
            except (json.JSONDecodeError, AttributeError):
                continue
    return []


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
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA cache_size=-65536")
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

    with open(file_path, "rb") as fh:
        fh.seek(start)
        if start > 0:
            local_bytes += len(fh.readline())
        while True:
            offset = fh.tell()
            if offset >= end: break
            raw = fh.readline()
            if not raw: break
            local_bytes += len(raw)
            line = raw.decode("utf-8", errors="replace").strip()
            if not line: continue
            try:
                obj = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                errors += 1; continue
            if not isinstance(obj, dict):
                errors += 1; continue
            for field in indexed_fields:
                val = obj.get(field)
                if val and isinstance(val, str):
                    norm = normalize(field, val)
                    if norm:
                        batch[field].append((norm, offset))
            total += 1
            if total % BATCH_SIZE == 0:
                flush()
                _progress_queue.put(local_bytes)
                local_bytes = 0
    flush()
    _progress_queue.put(local_bytes)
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
    console.print(f"  [dim]{n_workers} workers · {file_size / 1_073_741_824:.1f} GB[/]\n")

    tmp_dir = index_path.parent
    tmp_dbs = [str(tmp_dir / f"_jls_tmp_{i}.db") for i in range(n_workers)]

    def _cleanup() -> None:
        for p in tmp_dbs:
            for ext in ("", "-wal", "-shm"):
                Path(p + ext).unlink(missing_ok=True)

    atexit.register(_cleanup)
    _cleanup()

    progress_queue: mp.Queue = mp.Queue()
    worker_args = [(str(data_path), s, e, INDEXED_FIELDS, tmp_dbs[i]) for i, (s, e) in enumerate(chunks)]
    pool: "mp.Pool | None" = None
    total_records = total_errors = 0

    try:
        pool   = mp.Pool(processes=n_workers, initializer=_worker_init, initargs=(progress_queue,))
        result = pool.map_async(_worker, worker_args)
        pool.close()

        with Progress(SpinnerColumn(), TextColumn("[bold cyan]{task.description}"),
                      BarColumn(), TaskProgressColumn(), TimeRemainingColumn(), console=console) as prog:
            task      = prog.add_task(f"Parsing ({n_workers} cores) …", total=file_size)
            completed = 0
            last_progress = time.monotonic()
            while not result.ready():
                # Drain all pending byte counts from the queue
                got_data = False
                while True:
                    try:
                        completed += progress_queue.get_nowait()
                        got_data = True
                    except Exception:
                        break
                if got_data:
                    last_progress = time.monotonic()
                prog.update(task, completed=min(completed, file_size))
                # Detect stalled workers and surface the error
                if time.monotonic() - last_progress > 60:
                    raise RuntimeError(
                        "No progress for 60s. Worker may have crashed. "
                        "Try fewer --workers or check available disk space."
                    )
                time.sleep(0.15)
            # Drain any remaining messages after result.ready()
            while True:
                try:
                    completed += progress_queue.get_nowait()
                except Exception:
                    break
            prog.update(task, completed=file_size)

        pool.join()
        for _, n_lines, n_errors in result.get():
            total_records += n_lines; total_errors += n_errors
    except (KeyboardInterrupt, Exception) as exc:
        if pool: pool.terminate(); pool.join()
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

    def index_exists(self) -> bool:
        return self.index_path.exists()

    def index_info(self) -> dict:
        if not self.index_exists(): return {}
        try:
            return {k: _get_meta(self.con, k) for k in
                    ("data_path", "indexed_at", "total_lines", "errors", "fields", "version")}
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

    def export(self, path: Path) -> int:
        n = 0
        try:
            with open(self.data_path, "rb") as src, open(path, "w", encoding="utf-8") as dst:
                for off in self.last_offsets:
                    rec = fetch_record(src, off)
                    if rec:
                        dst.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        n += 1
        except OSError as e:
            console.print(f"[red]Export error:[/] {e}")
        return n

    @property
    def last_results(self) -> list[dict]:
        return self._page_cache


# ── Multi-term query parser ───────────────────────────────────────────────────
# Unquoted value consumes everything up to the next field: token (allows spaces in values)
_TERM_RE = re.compile(
    r'(~?)([\w]+):'
    r'(?:"([^"]*)"'   # quoted value
    r'|((?:(?!~?[\w]+:).)+))'  # unquoted: up to next field: or end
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
    "index", "reindex", "info", "fields",
    "next", "prev", "n", "p", "page",
    "help", "clear", "quit", "exit",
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
        if words[0].lower() not in ("search", "find", "count"):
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
            ("index",       "",                 "Build / rebuild the search index"),
            ("reindex",     "",                 "Force rebuild"),
            ("info",        "",                 "Show index metadata"),
            ("fields",      "",                 "List all indexed fields and aliases"),
            ("search",      "field:value …",    "Exact match · multiple terms = AND"),
            ("find",        "field:value …",    "Fuzzy match · ~field:val = one fuzzy term"),
            ("count",       "field:value …",    "Count results without loading records"),
            ("show",        "<#N | value>",     "Expand result #N or search by identifier"),
            ("next / n",    "",                 "Next page"),
            ("prev / p",    "",                 "Previous page"),
            ("page",        "<n>",              "Jump to page n"),
            ("export",      "[filename]",       "Stream all results to JSONL"),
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
            ("export", "results.jsonl",                      ""),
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

def run_repl(state: AppState, n_workers: int) -> None:
    atexit.register(state.close)
    history_file = Path.home() / ".jsonl_search_history"
    session: PromptSession = PromptSession(
        history=FileHistory(str(history_file)),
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

        parts = raw.strip().split(None, 2)
        if not parts: continue
        cmd, *args = parts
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
        tbl.add_row("Total records",  f"{int(info.get('total_lines') or 0):,}")
        tbl.add_row("Indexed fields", str(len(INDEXED_FIELDS)))
        tbl.add_row("Parse errors",   info.get("errors", "0"))
        console.print(Panel(tbl, title="[dim]index info[/]", border_style="bright_black")); return

    if cmd in ("index", "reindex"):
        console.print(f"[dim]Building index for [bold]{state.data_path.name}[/] …[/]\n")
        ok = build_index(state.data_path, state.index_path, n_workers)
        state.close()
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
        state.last_offsets    = offsets
        state.last_label      = label_str
        state.page            = 0
        state._page_cache_idx = -1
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
        if not state.last_offsets:
            console.print("[dim]Nothing to export — run a search first.[/]"); return
        fname = args[0] if args else f"export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jsonl"
        out   = Path(fname)
        if out.exists():
            console.print(f"[yellow]Warning:[/] {out} already exists, overwriting.")
        total = len(state.last_offsets)
        console.print(f"  [dim]Streaming {total:,} records …[/]", end="\r")
        n = state.export(out)
        console.print(f"[green]✓[/]  Exported [bold]{n:,}[/] records → [yellow]{out.resolve()}[/]"); return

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
    args = p.parse_args()

    if args.verbose:
        logging.basicConfig(level=logging.DEBUG)

    data_path  = Path(args.data)
    index_path = Path(args.index) if args.index else data_path.with_suffix(data_path.suffix + ".idx")

    if not data_path.exists():
        p.error(f"Data file not found: {data_path}")
    if not data_path.is_file():
        p.error(f"Not a file: {data_path}")

    if hasattr(signal, "SIGTERM"):  # SIGTERM not reliably available on Windows
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    run_repl(AppState(data_path, index_path), max(1, args.workers))


if __name__ == "__main__":
    # fork is fastest on Linux/macOS; Windows only supports spawn
    if sys.platform != "win32":
        mp.set_start_method("fork", force=True)
    main()