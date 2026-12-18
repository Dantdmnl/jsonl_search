#!/usr/bin/env bash
# run.sh - Launch jsonl_search in an isolated Python virtual environment.
# Usage:
#   ./run.sh                        auto-detect a .jsonl/.ndjson/.txt file in the current directory
#   ./run.sh data.jsonl             use a specific data file
#   ./run.sh data.jsonl --workers 8 pass extra flags to jsonl_search
#   ./run.sh --help                 show this message
#   ./run.sh --no-prompt            fail instead of prompting for a file
#   ./run.sh --recreate-venv        delete and rebuild the virtual environment first

set -euo pipefail

VENV=".venv"
SCRIPT="jsonl_search.py"
MIN_PYTHON="3.10"
# Keep in sync with [project].dependencies in pyproject.toml (checked by tests).
DEPENDENCIES=("rich>=13.7,<16" "prompt_toolkit>=3.0.43,<4")

# -- Colours (disabled when not a terminal) -----------------------------------
if [ -t 1 ]; then
    C_CYAN="\033[36m" C_GREEN="\033[32m"
    C_YELLOW="\033[33m" C_RED="\033[31m" C_RESET="\033[0m"
else
    C_CYAN="" C_GREEN="" C_YELLOW="" C_RED="" C_RESET=""
fi

info()    { echo -e "${C_CYAN}>>${C_RESET} $*"; }
success() { echo -e "${C_GREEN}OK${C_RESET} $*"; }
warn()    { echo -e "${C_YELLOW}!!${C_RESET} $*"; }
die()     { echo -e "${C_RED}ERROR:${C_RESET} $*" >&2; exit 1; }

NO_PROMPT=0
RECREATE_VENV=0
ARGS=()
for arg in "$@"; do
    case "$arg" in
        --no-prompt|--no-pause) NO_PROMPT=1 ;;
        --recreate-venv)        RECREATE_VENV=1 ;;
        *)                      ARGS+=("$arg") ;;
    esac
done

# -- Help ---------------------------------------------------------------------
if [[ "${ARGS[0]:-}" == "--help" || "${ARGS[0]:-}" == "-h" ]]; then
    cat <<EOF
Usage:
  ./run.sh                     Auto-detect a .jsonl/.ndjson/.txt in this directory
  ./run.sh <file>              Use a specific data file
  ./run.sh <file> [options]    Pass extra flags to jsonl_search

jsonl_search options:
  --index <path>    Path to index DB  (default: <file>.idx)
  --workers <n>     Worker processes for indexing  (default: cpu count)
  --history         Keep command history between sessions
  --verbose         Enable debug logging
  --version         Print version and exit

Launcher options:
  --no-prompt       Do not prompt for a data file if auto-detect fails
  --recreate-venv   Delete and rebuild the .venv folder first
EOF
    exit 0
fi

# -- Locate the tool script ---------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -f "$SCRIPT_DIR/$SCRIPT" ] || die "$SCRIPT not found in $SCRIPT_DIR"

if [[ "${ARGS[0]:-}" == "--version" || "${ARGS[0]:-}" == "-V" ]]; then
    VERSION="$(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$SCRIPT_DIR/$SCRIPT" | head -1)"
    [ -n "$VERSION" ] || die "Could not read version from $SCRIPT_DIR/$SCRIPT"
    echo "jsonl_search $VERSION"
    exit 0
fi

# -- Resolve data file --------------------------------------------------------
interactive() { [ "$NO_PROMPT" = "0" ] && [ -t 0 ]; }

if [[ "${ARGS[0]:-}" == "" || "${ARGS[0]:-}" == -* ]]; then
    SEARCH_DIR="$PWD"
    CANDIDATES=()
    for pattern in "*.jsonl" "*.ndjson" "*.txt"; do
        while IFS= read -r f; do
            [ -n "$f" ] && CANDIDATES+=("$f")
        done < <(find "$SEARCH_DIR" -maxdepth 1 -type f -iname "$pattern" -size +0c | sort)
    done

    if [ "${#CANDIDATES[@]}" -eq 1 ]; then
        DATA_FILE="${CANDIDATES[0]}"
        warn "Auto-detected: $(basename "$DATA_FILE")"
    elif [ "${#CANDIDATES[@]}" -gt 1 ]; then
        interactive || die "Several data files found in $SEARCH_DIR. Pass the file as first argument."
        warn "Several data files found in $SEARCH_DIR:"
        for i in "${!CANDIDATES[@]}"; do
            echo "  [$((i + 1))] $(basename "${CANDIDATES[$i]}")"
        done
        printf "Number to open (blank to quit): "
        IFS= read -r choice
        [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le "${#CANDIDATES[@]}" ] \
            || die "No data file selected."
        DATA_FILE="${CANDIDATES[$((choice - 1))]}"
    else
        interactive || die "No .jsonl/.ndjson/.txt file found in $SEARCH_DIR. Pass the file as first argument."
        warn "No .jsonl/.ndjson/.txt file found in $SEARCH_DIR."
        echo "Tip: drag or paste a JSONL path here, or run:"
        echo "  ./run.sh /path/to/data.jsonl"
        printf "Data file path (blank to quit): "
        IFS= read -r entered
        entered="${entered%\"}"; entered="${entered#\"}"
        entered="${entered%\'}"; entered="${entered#\'}"
        [ -n "$entered" ] || die "No data file selected."
        DATA_FILE="$entered"
    fi
    EXTRA_ARGS=("${ARGS[@]+"${ARGS[@]}"}")
else
    DATA_FILE="${ARGS[0]}"
    EXTRA_ARGS=("${ARGS[@]:1}")
fi
[ -f "$DATA_FILE" ] || die "Data file not found: $DATA_FILE"

# -- Python discovery ---------------------------------------------------------
# Prints the version when $1 is a Python >= MIN_PYTHON, fails otherwise.
python_version() {
    "$1" -c "import sys; v=sys.version_info; raise SystemExit(0 if v >= tuple(map(int, '$MIN_PYTHON'.split('.'))) else 1)" \
        >/dev/null 2>&1 || return 1
    "$1" -c "import sys; print('%d.%d.%d' % sys.version_info[:3])"
}

find_python() {
    local name path
    for name in python3 python python3.14 python3.13 python3.12 python3.11 python3.10; do
        path="$(command -v "$name" 2>/dev/null)" || continue
        if python_version "$path" >/dev/null; then
            echo "$path"
            return 0
        fi
    done
    return 1
}

# -- Virtual environment ------------------------------------------------------
VENV_PATH="$SCRIPT_DIR/$VENV"
VENV_PYTHON="$VENV_PATH/bin/python"
DEPS_STAMP="$VENV_PATH/.jsonl_search-deps"

if [ "$RECREATE_VENV" = "1" ] && [ -d "$VENV_PATH" ]; then
    info "Removing virtual environment as requested ..."
    rm -rf "$VENV_PATH"
fi

if ! VENV_VERSION="$(python_version "$VENV_PYTHON" 2>/dev/null)"; then
    if [ -d "$VENV_PATH" ]; then
        [ -f "$VENV_PATH/pyvenv.cfg" ] || die "$VENV_PATH exists but is not a virtual environment. Move or delete it."
        warn "The virtual environment in $VENV_PATH no longer works. Rebuilding it."
        rm -rf "$VENV_PATH"
    fi
    PYTHON="$(find_python)" || die "Python $MIN_PYTHON+ not found. Install it (e.g. from https://www.python.org or your package manager) and try again."
    info "Creating virtual environment with $("$PYTHON" --version 2>&1) ..."
    "$PYTHON" -m venv "$VENV_PATH" \
        || die "Failed to create the virtual environment. On Debian/Ubuntu, install the python3-venv package."
    VENV_VERSION="$(python_version "$VENV_PYTHON")" \
        || die "The new virtual environment does not work. Run ./run.sh --recreate-venv to try again."
fi

# -- Dependencies -------------------------------------------------------------
WANTED_STAMP="$VENV_VERSION|$(IFS=';'; echo "${DEPENDENCIES[*]}")"
HAVE_STAMP="$(cat "$DEPS_STAMP" 2>/dev/null || true)"
if [ "$HAVE_STAMP" != "$WANTED_STAMP" ] || ! "$VENV_PYTHON" -c "import rich, prompt_toolkit" 2>/dev/null; then
    info "Installing dependencies ..."
    if ! "$VENV_PYTHON" -m pip --version >/dev/null 2>&1; then
        "$VENV_PYTHON" -m ensurepip --upgrade >/dev/null || die "Failed to bootstrap pip inside the virtual environment."
    fi
    "$VENV_PYTHON" -m pip install --disable-pip-version-check --quiet "${DEPENDENCIES[@]}" \
        || die "Failed to install dependencies. Check your network connection or proxy and try again."
    printf '%s\n' "$WANTED_STAMP" > "$DEPS_STAMP"
    success "Dependencies ready."
fi

# -- Launch -------------------------------------------------------------------
exec "$VENV_PYTHON" "$SCRIPT_DIR/$SCRIPT" "$DATA_FILE" "${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}"
