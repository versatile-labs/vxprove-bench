#!/usr/bin/env bash
set -u
PHASES=${PHASES:-agree,cost,causal}
TARGET_S=${TARGET_S:-15}
PROBE_S=${PROBE_S:-4}
HERE=$(cd "$(dirname "$0")" && pwd)
W=${RUNNER_TEMP:-/tmp}/profw
mkdir -p "$OUT/agree" "$OUT/probe" "$OUT/causal" "$OUT/cost" "$W"
has() { case ",$PHASES," in *",$1,"*) return 0 ;; esac; return 1; }
now() { date +%s.%N; }
tm() { /usr/bin/time -f "%e %U %S %M" -o "$1" "${@:2}"; }

pkglist() {
  go list -f '{{if or .TestGoFiles .XTestGoFiles}}{{.ImportPath}}|{{.Dir}}{{end}}' ./... 2>/dev/null | grep . 
}

repeat_cap() {
  python3 -I - "$1" "$2" <<'PY'
import sys, math
w = float(sys.argv[1]); t = float(sys.argv[2])
print(1 if w >= t else max(1, min(400, math.ceil(t / max(w, 0.005)))))
PY
}

agree_pkg() {
  local id=$1 pkg=$2 dir=$3 bin="$W/$1.test"
  echo "$id $pkg $dir" >>"$OUT/pkgs.txt"
  if ! go test -c -o "$bin" "$pkg" >"$OUT/agree/$id.build.log" 2>&1; then echo "$id build-failed" >>"$OUT/skips.txt"; return; fi
  [ -x "$bin" ] || { echo "$id no-binary" >>"$OUT/skips.txt"; return; }
  local s e w
  s=$(now)
  (cd "$dir" && timeout 300 "$bin" -test.run '^Test' -test.count=1 -test.cpuprofile="$OUT/agree/$id.A0.cpu" >"$OUT/agree/$id.A0.log" 2>&1)
  echo $? >"$OUT/agree/$id.A0.rc"
  e=$(now); w=$(python3 -I -c "print($e-$s)")
  echo "$w" >"$OUT/agree/$id.w1"
  if python3 -I -c "import sys; sys.exit(0 if $w < 90 else 1)"; then :; else echo "$id too-slow $w" >>"$OUT/skips.txt"; return; fi
  local Rp; Rp=$(repeat_cap "$w" "$PROBE_S"); echo "$Rp" >"$OUT/agree/$id.Rp"
  local big=0
  python3 -I -c "import sys; sys.exit(0 if $w >= 0.05 else 1)" && big=1
  local R=1
  if [ "$big" = 1 ] && has agree; then
    R=$(repeat_cap "$w" "$TARGET_S"); echo "$R" >"$OUT/agree/$id.R"
    for tag in A B; do
      (cd "$dir" && tm "$OUT/agree/$id.$tag.time" timeout 900 "$bin" -test.run '^Test' -test.count="$R" -test.cpuprofile="$OUT/agree/$id.$tag.cpu" >"$OUT/agree/$id.$tag.log" 2>&1)
    done
    tm "$OUT/agree/$id.vx.time" timeout 1800 "$VX" tests -isolate -no-alloc -j 2 -repeat "$R" -top 25 -pprof "$OUT/agree/$id.vx.pb.gz" -format json -o "$OUT/agree/$id.vx.json" "$pkg" >"$OUT/agree/$id.vx.log" 2>&1
    tm "$OUT/agree/$id.lab.time" timeout 1800 "$VX" tests -j 1 -repeat "$R" -top 25 -pprof "$OUT/agree/$id.lab.pb.gz" -format json -o "$OUT/agree/$id.lab.json" "$pkg" >"$OUT/agree/$id.lab.log" 2>&1
    tm "$OUT/agree/$id.lab2.time" timeout 1800 "$VX" tests -j 1 -repeat "$R" -top 25 -pprof "$OUT/agree/$id.lab2.pb.gz" -format json -o "$OUT/agree/$id.lab2.json" "$pkg" >"$OUT/agree/$id.lab2.log" 2>&1
    if [ "$R" -gt 1 ]; then
      timeout 1200 "$VX" tests -j 1 -repeat 1 -top 25 -pprof "$OUT/agree/$id.vx1.pb.gz" -format json -o "$OUT/agree/$id.vx1.json" "$pkg" >"$OUT/agree/$id.vx1.log" 2>&1
    fi
    echo "$Rp" >"$OUT/agree/$id.Rp"
  else
    echo 1 >"$OUT/agree/$id.R"
  fi
  if has probe; then
    timeout 1800 "$VX" probe -j 2 -runs 3 -repeat "$Rp" -format json -o "$OUT/probe/$id.all.json" "$pkg" >"$OUT/probe/$id.all.log" 2>&1
    if [ "$big" = 1 ] && [ -f "$OUT/agree/$id.A.cpu" ]; then
      local hot; hot=$(python3 -I "$HERE/prof_analyze.py" hot "$OUT/agree/$id.A.cpu" "$pkg")
      timeout 1800 "$VX" probe -exact -j 2 -runs 3 -repeat "$Rp" -format json -o "$OUT/probe/$id.all-exact.json" "$pkg" >"$OUT/probe/$id.all-exact.log" 2>&1
      if [ -n "$hot" ]; then
        timeout 1800 "$VX" probe -j 2 -runs 3 -repeat "$Rp" -only "$hot" -format json -o "$OUT/probe/$id.hot.json" "$pkg" >"$OUT/probe/$id.hot.log" 2>&1
        timeout 1800 "$VX" probe -exact -j 2 -runs 3 -repeat "$Rp" -only "$hot" -format json -o "$OUT/probe/$id.hot-exact.json" "$pkg" >"$OUT/probe/$id.hot-exact.log" 2>&1
      fi
    fi
  fi
  if has causal && [ "$big" = 1 ]; then
    if python3 -I -c "import sys; sys.exit(0 if 0.3 <= $w <= 30 else 1)"; then
      timeout 3000 "$VX" causal -j 2 -runs 10 -targets 3 -repeat "$Rp" -format json -o "$OUT/causal/$id.json" "$pkg" >"$OUT/causal/$id.log" 2>&1
    fi
  fi
}

if has agree || has probe || has causal; then
  : >"$OUT/pkgs.txt"; : >"$OUT/skips.txt"
  while IFS='|' read -r pkg dir; do
    n=$((${n:-0}+1)); id=$(printf %03d "$n")
    agree_pkg "$id" "$pkg" "$dir"
    rm -f "$W/$id.test"
  done < <(pkglist)
fi

if has cost; then
  pkglist | cut -d'|' -f1 >"$W/pkgs.list"
  cat >"$W/gotest_all.sh" <<'SH'
#!/usr/bin/env bash
while read -r pkg; do
  go test -count=1 -run '^Test' -cpuprofile "$1/c.prof" -outputdir "$1" "$pkg" >/dev/null 2>&1
done <"$1/pkgs.list"
SH
  chmod +x "$W/gotest_all.sh"
  for n in 1 2 3; do
    tm "$OUT/cost/gotest.$n.time" timeout 3000 "$W/gotest_all.sh" "$W"
    tm "$OUT/cost/iso.$n.time" timeout 3000 "$VX" tests -isolate -no-alloc -repeat 1 -top 10 -pprof "$W/all.pb.gz" -format json -o "$OUT/cost/iso.json" ./... >"$OUT/cost/iso.$n.log" 2>&1
    echo $? >"$OUT/cost/iso.$n.rc"
    tm "$OUT/cost/lab1.$n.time" timeout 3000 "$VX" tests -j 1 -repeat 1 -top 10 -pprof "$W/all2.pb.gz" -format json -o "$OUT/cost/lab1.json" ./... >"$OUT/cost/lab1.$n.log" 2>&1
    echo $? >"$OUT/cost/lab1.$n.rc"
    tm "$OUT/cost/lab.$n.time" timeout 3000 "$VX" tests -repeat 1 -top 10 -pprof "$W/all3.pb.gz" -format json -o "$OUT/cost/lab.json" ./... >"$OUT/cost/lab.$n.log" 2>&1
    echo $? >"$OUT/cost/lab.$n.rc"
  done
fi
exit 0
