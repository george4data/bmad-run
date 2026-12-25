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
  classes="$(python3 - "$file" <<'EOF'
import sys, unittest, importlib.util
spec = importlib.util.spec_from_file_location("tests_here", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
load = unittest.defaultTestLoader
for n, c in vars(mod).items():
    if isinstance(c, type) and issubclass(c, unittest.TestCase):
        names = load.getTestCaseNames(c)
        parts = -(-len(names) // 5)      # at most five tests in a row
        for i in range(parts):
            print("%s-%d" % (n, i + 1), *["%s.%s" % (n, t) for t in names[i::parts]])
EOF
)"
  [ -n "$classes" ] || { echo "FAIL $mod: no tests found"; exit 1; }
  while read -r part names; do
    # shellcheck disable=SC2086  # test names contain no spaces
    start "$mod.$part" python3 "$file" $names
  done <<<"$classes"
done
wait
failed=0
for rc in "$LOGS"/*.rc; do
  name="$(basename "$rc" .rc)"
  if [ "$(cat "$rc")" = 0 ]; then
    echo "ok   $name  $(grep -E '^(Ran|PASS)' "$LOGS/$name" | tail -1)$(grep -oE 'skipped=[0-9]+' "$LOGS/$name" | sed 's/^/  /')"
  else
    failed=1; echo "FAIL $name"; cat "$LOGS/$name"
  fi
done
exit $failed
