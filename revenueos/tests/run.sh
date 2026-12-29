#!/bin/sh
# Runs the test files side by side, each on its own temporary server. The speed tests run after them, alone.   sh revenueos/tests/run.sh
cd "$(dirname "$0")/../.." || exit 1
PY=.venv/Scripts/python; [ -x "$PY" ] || PY=python
out=$(mktemp -d); jobs=""
for f in revenueos/tests/test_*.py; do
  n=$(basename "$f" .py); "$PY" -m pytest "$f" -m "not speed" -q -s -p no:cacheprovider --tb=short -W ignore >"$out/$n" 2>&1 & jobs="$jobs $!:$n"
done
bad=0
for j in $jobs; do wait "${j%%:*}" || bad=1; echo "== ${j#*:}"; tail -${LINES_SHOWN:-4} "$out/${j#*:}"; done
"$PY" -m pytest revenueos/tests -m speed -q -s -p no:cacheprovider --tb=short -W ignore >"$out/speed" 2>&1 || bad=1; echo "== speed"; grep -E "[0-9] s$|^E |FAILED|passed|failed" "$out/speed"
rm -rf "$out"; exit $bad
