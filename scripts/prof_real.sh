#!/usr/bin/env bash
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
W=${RUNNER_TEMP:-/tmp}/realw
mkdir -p "$OUT" "$W"
N=${N:-15}
dir=$(go list -f '{{.Dir}}' "$PKG")
go test -c -o "$W/orig.test" "$PKG" || exit 1
(cd "$dir" && "$W/orig.test" -test.run '^Test' -test.count=1 >"$OUT/orig.run.log" 2>&1; echo $? >"$OUT/orig.rc")
s=$(date +%s.%N); (cd "$dir" && "$W/orig.test" -test.run '^Test' -test.count=1 >/dev/null 2>&1); e=$(date +%s.%N)
w=$(python3 -I -c "print($e-$s)")
R=$(python3 -I -c "import math; print(1 if $w >= $TARGET_S else max(1, min(50, math.ceil($TARGET_S/max($w,0.02)))))")
echo "$w $R" >"$OUT/w_R.txt"
"$VX" probe -exact -j 2 -runs 3 -repeat "$R" -only "^$(python3 -I -c "import re,sys; print(re.escape(sys.argv[1]))" "$FUNC")\$" -format json -o "$OUT/probe.orig.json" "$PKG" >"$OUT/probe.orig.log" 2>&1
git apply "$GITHUB_WORKSPACE/bench/scripts/patches/$PATCH" || { echo "patch failed" | tee "$OUT/error.txt"; exit 1; }
git diff --stat >"$OUT/patch.stat"
go test -c -o "$W/patched.test" "$PKG" || exit 1
(cd "$dir" && "$W/patched.test" -test.run '^Test' -test.count=1 >"$OUT/patched.run.log" 2>&1; echo $? >"$OUT/patched.rc")
"$VX" probe -exact -j 2 -runs 3 -repeat "$R" -only "^$(python3 -I -c "import re,sys; print(re.escape(sys.argv[1]))" "$FUNC")\$" -format json -o "$OUT/probe.patched.json" "$PKG" >"$OUT/probe.patched.log" 2>&1
git checkout -q -- .
S=$(python3 -I "$HERE/prof_analyze.py" speedup "$OUT/probe.orig.json" "$OUT/probe.patched.json")
echo "$S" >"$OUT/s_real.txt"
timeout 3000 "$VX" causal -j 2 -runs 8 -targets 5 -repeat "$R" -speedup "$S" -format json -o "$OUT/causal.json" "$PKG" >"$OUT/causal.log" 2>&1
: >"$OUT/timing.tsv"
for i in $(seq 1 "$N"); do
  for v in orig patched; do
    (cd "$dir" && /usr/bin/time -f "$v %e" -a -o "$OUT/timing.tsv" taskset -c 0,1 "$W/$v.test" -test.run '^Test' -test.count="$R" >/dev/null 2>&1)
  done
done
python3 -I "$HERE/prof_analyze.py" real "$OUT" "$FUNC"
exit 0
