#!/usr/bin/env bash
# Starts run.sh end to end: venv creation, dependency install, a piped session.
# Works on a copy in a temporary folder, so the repository's own .venv is untouched.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/jls_smoke.XXXXXX")"
cleanup() { case "$WORK" in */jls_smoke.*) rm -rf -- "$WORK" ;; esac; }
trap cleanup EXIT

cp "$ROOT/run.sh" "$ROOT/jsonl_search.py" "$WORK/"
bash -n "$WORK/run.sh"
expected="jsonl_search $(sed -n 's/^__version__ *= *"\([^"]*\)".*/\1/p' "$ROOT/jsonl_search.py")"
[ "$("$WORK/run.sh" --version)" = "$expected" ]

printf '{"id":"a1","name":"Smoke"}\n' > "$WORK/data.jsonl"
out="$(cd "$WORK" && printf 'index\ncount name:smoke\nquit\n' | ./run.sh --no-prompt 2>&1)"
echo "$out"
grep -q "1 match(es)" <<<"$out"

# A venv whose interpreter is gone must be rebuilt, not reported as "Python not found".
rm -f -- "$WORK/.venv/bin/python"
out="$(cd "$WORK" && printf 'count name:smoke\nquit\n' | ./run.sh data.jsonl --no-prompt 2>&1)"
echo "$out"
grep -q "Rebuilding" <<<"$out"
grep -q "1 match(es)" <<<"$out"
echo "run.sh smoke test passed"
