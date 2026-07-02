#!/usr/bin/env bash
# run.sh — Launch jsonl_search in an isolated Python virtual environment.
# Usage:
#   ./run.sh                        auto-detect the first .jsonl / .txt file in the current directory
#   ./run.sh data.jsonl             use a specific data file
#   ./run.sh data.jsonl --workers 8 pass extra flags to jsonl_search
#   ./run.sh --help                 show this message
#   ./run.sh --no-prompt            fail instead of prompting for a file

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

NO_PROMPT=0
ARGS=()
for arg in "$@"; do
    case "$arg" in
        --no-prompt|--no-pause)
            NO_PROMPT=1
            ;;
        *)
            ARGS+=("$arg")
            ;;
    esac
done

# ── Help ──────────────────────────────────────────────────────────────────────
if [[ "${ARGS[0]:-}" == "--help" || "${ARGS[0]:-}" == "-h" ]]; then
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
  --no-prompt       Do not prompt for a data file if auto-detect fails
EOF
    exit 0
fi

# ── Locate the tool script ────────────────────────────────────────────────────
SCRIPT_SOURCE="${BASH_SOURCE[0]}"
SCRIPT_DIR="${SCRIPT_SOURCE%/*}"
if [ "$SCRIPT_DIR" = "$SCRIPT_SOURCE" ]; then
    SCRIPT_DIR="."
fi
SCRIPT_DIR="$(cd "$SCRIPT_DIR" && pwd)"
[ ! -f "$SCRIPT_DIR/$SCRIPT" ] && die "$SCRIPT not found in $SCRIPT_DIR"

if [[ "${ARGS[0]:-}" == "--version" || "${ARGS[0]:-}" == "-V" ]]; then
    VERSION=""
    while IFS= read -r line; do
        case "$line" in
            __version__*)
                VERSION="${line#*\"}"
                VERSION="${VERSION%%\"*}"
                break
                ;;
        esac
    done < "$SCRIPT_DIR/$SCRIPT"
    [ -z "$VERSION" ] && die "Could not read version from $SCRIPT_DIR/$SCRIPT"
    echo "jsonl_search $VERSION"
    exit 0
fi

# ── Resolve data file ─────────────────────────────────────────────────────────
if [[ "${ARGS[0]:-}" == "" || "${ARGS[0]:-}" == --* ]]; then
    SEARCH_DIR="$PWD"
    PROMPTED_FILE=0
    DATA_FILE=$(find "$SEARCH_DIR" -maxdepth 1 \( -name "*.jsonl" -o -name "*.ndjson" \) \
                | sort | head -1)
    if [ -z "$DATA_FILE" ]; then
        DATA_FILE=$(find "$SEARCH_DIR" -maxdepth 1 -name "*.txt" -size +0c | sort | head -1)
    fi
    if [ -z "$DATA_FILE" ]; then
        if [ "$NO_PROMPT" = "0" ] && [ -t 0 ]; then
            warn "No .jsonl/.ndjson/.txt file found in $SEARCH_DIR."
            echo "Tip: drag or paste a JSONL path here, or run:"
            echo "  ./run.sh /path/to/data.jsonl"
            printf "Data file path (blank to quit): "
            IFS= read -r entered
            entered="${entered%\"}"
            entered="${entered#\"}"
            [ -z "$entered" ] && die "No data file selected."
            [ ! -f "$entered" ] && die "Data file not found: $entered"
            DATA_FILE="$entered"
            PROMPTED_FILE=1
        else
            die "No .jsonl/.ndjson/.txt file found in $SEARCH_DIR. Pass the file as first argument."
        fi
    fi
    if [ "$PROMPTED_FILE" = "0" ]; then
        warn "Auto-detected: $(basename "$DATA_FILE")"
    fi
    EXTRA_ARGS=("${ARGS[@]}")
else
    DATA_FILE="${ARGS[0]}"
    [ ! -f "$DATA_FILE" ] && die "Data file not found: $DATA_FILE"
    EXTRA_ARGS=("${ARGS[@]:1}")
fi

# ── Python version check ──────────────────────────────────────────────────────
PYTHON=$(command -v python3 2>/dev/null || command -v python 2>/dev/null || true)
[ -z "$PYTHON" ] && die "Python not found. Install Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ and try again."

PY_OK=$("$PYTHON" -c "import sys; print(int(sys.version_info >= ($MIN_PYTHON_MAJOR, $MIN_PYTHON_MINOR)))")
PY_VER=$("$PYTHON" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
[ "$PY_OK" != "1" ] && die "Python ${MIN_PYTHON_MAJOR}.${MIN_PYTHON_MINOR}+ required, found ${PY_VER}."

# ── Virtual environment ───────────────────────────────────────────────────────
VENV_PATH="$SCRIPT_DIR/$VENV"
if [ ! -d "$VENV_PATH" ]; then
    info "Creating virtual environment …"
    "$PYTHON" -m venv "$VENV_PATH"
fi

VENV_PYTHON="$VENV_PATH/bin/python"
[ ! -x "$VENV_PYTHON" ] && die "Virtual environment is incomplete: $VENV_PYTHON was not created. Delete $VENV_PATH and try again."

# ── Dependencies ──────────────────────────────────────────────────────────────
DEPS_MARKER="$VENV_PATH/.deps_ok"
if ! "$VENV_PYTHON" -c "import rich, prompt_toolkit" 2>/dev/null || [ ! -f "$DEPS_MARKER" ]; then
    info "Installing dependencies …"
    "$VENV_PYTHON" -m ensurepip --upgrade >/dev/null || die "Failed to bootstrap pip inside the virtual environment."
    "$VENV_PYTHON" -m pip install --quiet --upgrade pip || die "Failed to upgrade pip. Check your Python installation or network connection."
    "$VENV_PYTHON" -m pip install --quiet rich prompt_toolkit || die "Failed to install dependencies. Check your network connection and try again."
    touch "$DEPS_MARKER"
    success "Dependencies ready."
fi

# ── Launch ────────────────────────────────────────────────────────────────────
exec "$VENV_PYTHON" "$SCRIPT_DIR/$SCRIPT" "$DATA_FILE" "${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}"
