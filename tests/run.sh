#!/usr/bin/env bash
# Run every test. Independent parts run side by side; output stays grouped.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
export PYTHONDONTWRITEBYTECODE=1
LOGS="$(mktemp -d "${TMPDIR:-/tmp}/bmad-run-tests.XXXXXX")"
trap 'rm -rf "$LOGS"' EXIT
start() { local name="$1"; shift; ( "$@" >"$LOGS/$name" 2>&1; echo $? >"$LOGS/$name.rc" ) & }


for file in tests/test_*.py; do
  mod="$(basename "$file" .py)"
  for cls in $(sed -n 's/^class \([A-Za-z_]*\)(.*unittest.TestCase).*/\1/p' "$file"); do
    start "$mod.$cls" python3 "$file" "$cls"
  done
done
wait
failed=0
for rc in "$LOGS"/*.rc; do
  name="$(basename "$rc" .rc)"
  if [ "$(cat "$rc")" = 0 ]; then
    echo "ok   $name  $(grep -E '^(Ran|PASS)' "$LOGS/$name" | tail -1)"
  else
    failed=1; echo "FAIL $name"; cat "$LOGS/$name"
  fi
done
exit $failed
