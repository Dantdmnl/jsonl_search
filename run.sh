#!/usr/bin/env bash
# run.sh — Launch jsonl_search in an isolated Python virtual environment.
# Usage:
#   ./run.sh                        auto-detect the first .jsonl / .txt file
#   ./run.sh data.jsonl             use a specific data file
#   ./run.sh data.jsonl --workers 8 pass extra flags to jsonl_search
#   ./run.sh --help                 show this message

set -euo pipefail

VENV=".venv"
SCRIPT="jsonl_search.py"
MIN_PYTHON_MAJOR=3
MIN_PYTHON_MINOR=10

# ── Colours (disabled when not a terminal) ────────────────────────────────────
if [ -t 1 ]; then
    C_CYAN="\033[36m" C_GREEN="\033[32m"
    C_YELLOW="\033[33m" C_RED="\033[31m" C_RESET="\033[0m"
else
    C_CYAN="" C_GREEN="" C_YELLOW="" C_RED="" C_RESET=""
fi

info()    { echo -e "${C_CYAN}→${C_RESET} $*"; }
success() { echo -e "${C_GREEN}✓${C_RESET} $*"; }
warn()    { echo -e "${C_YELLOW}⚠${C_RESET} $*"; }
die()     { echo -e "${C_RED}✗${C_RESET} $*" >&2; exit 1; }

# ── Help ──────────────────────────────────────────────────────────────────────
if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    cat <<EOF
Usage:
  ./run.sh                     Auto-detect the first .jsonl/.ndjson/.txt in this directory
  ./run.sh <file>              Use a specific data file
  ./run.sh <file> [options]    Pass extra flags to jsonl_search

jsonl_search options:
  --index <path>    Path to index DB  (default: <file>.idx)
  --workers <n>     Worker processes for indexing  (default: cpu count)
  --verbose         Enable debug logging
  --version         Print version and exit
EOF
    exit 0
fi

# ── Python version check ──────────────────────────────────────────────────────
PYTHON=$(command -v python3 2>/dev/null || command -v python 2>/dev/null || true)
[ -z "$PYTHON" ] && die "Python not found. Install Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ and try again."

PY_OK=$("$PYTHON" -c "import sys; print(int(sys.version_info >= ($MIN_PYTHON_MAJOR, $MIN_PYTHON_MINOR)))")
PY_VER=$("$PYTHON" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
[ "$PY_OK" != "1" ] && die "Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ required, found ${PY_VER}."

# ── Locate the tool script ────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ ! -f "$SCRIPT_DIR/$SCRIPT" ] && die "$SCRIPT not found in $SCRIPT_DIR"

# ── Resolve data file ─────────────────────────────────────────────────────────
if [[ "${1:-}" == "" || "${1:-}" == --* ]]; then
    DATA_FILE=$(find "$SCRIPT_DIR" -maxdepth 1 \( -name "*.jsonl" -o -name "*.ndjson" \) \
                | sort | head -1)
    if [ -z "$DATA_FILE" ]; then
        DATA_FILE=$(find "$SCRIPT_DIR" -maxdepth 1 -name "*.txt" -size +0c | sort | head -1)
    fi
    [ -z "$DATA_FILE" ] && die "No .jsonl or .txt file found. Pass the file as first argument."
    warn "Auto-detected: $(basename "$DATA_FILE")"
    EXTRA_ARGS=("${@}")
else
    DATA_FILE="$1"
    [ ! -f "$DATA_FILE" ] && die "Data file not found: $DATA_FILE"
    shift
    EXTRA_ARGS=("${@}")
fi

# ── Virtual environment ───────────────────────────────────────────────────────
VENV_PATH="$SCRIPT_DIR/$VENV"
if [ ! -d "$VENV_PATH" ]; then
    info "Creating virtual environment …"
    "$PYTHON" -m venv "$VENV_PATH"
fi

VENV_PYTHON="$VENV_PATH/bin/python"
VENV_PIP="$VENV_PATH/bin/pip"

# ── Dependencies ──────────────────────────────────────────────────────────────
DEPS_MARKER="$VENV_PATH/.deps_ok"
if ! "$VENV_PYTHON" -c "import rich, prompt_toolkit" 2>/dev/null || [ ! -f "$DEPS_MARKER" ]; then
    info "Installing dependencies …"
    "$VENV_PIP" install --quiet --upgrade pip
    "$VENV_PIP" install --quiet rich prompt_toolkit
    touch "$DEPS_MARKER"
    success "Dependencies ready."
fi

# ── Launch ────────────────────────────────────────────────────────────────────
exec "$VENV_PYTHON" "$SCRIPT_DIR/$SCRIPT" "$DATA_FILE" "${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}"