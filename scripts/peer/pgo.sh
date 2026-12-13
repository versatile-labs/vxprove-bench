set -u
. "$(dirname "$0")/common.sh"

manual_profile() {
  local dir=$1 pat=$2 out=$3
  local w
  w=$(mktemp -d)
  cd "$dir" || return 1
  local i=0 pkg
  for pkg in $(go list -f '{{if or .TestGoFiles .XTestGoFiles}}{{.ImportPath}}{{end}}' "$pat"); do
    i=$((i + 1))
    go test -count=1 -cpuprofile "$w/$i.prof" -o "$w/$i.test" "$pkg" >/dev/null 2>&1
    rm -f "$w/$i.test"
  done
  go tool pprof -proto "$w"/*.prof >"$out" 2>"$out.err"
  rm -rf "$w"
}
export -f manual_profile

pgo_case() {
  local cs=$1 dir=$2 pat=$3 mainrel=$4 bpk=$5
  local d="$OUT/pgo/$cs"
  mkdir -p "$d"
  export BENCH_RE BENCHTIME COUNT
  local reset="git -C $dir checkout -q -- . && git -C $dir clean -fdq"
  (cd "$dir" && go test -count=1 "$pat" >/dev/null 2>&1)
  local rep
  for rep in $(seq "$REPS"); do
    eval "$reset"
    meas pgo "$cs" vxprof-gated "$rep" "$d/vxg.$rep" "$VX" pgo -C "$dir" -main "$mainrel" -write "$pat"
    eval "$reset"
    meas pgo "$cs" vxprof-o "$rep" "$d/vx.$rep" "$VX" pgo -C "$dir" -main "$mainrel" -o "$d/vx.$rep.pgo" "$pat"
    if [ "$rep" = 1 ] && [ -s "$d/vx.1.pgo" ]; then cp "$d/vx.1.pgo" "$d/vx.pgo"; fi
    eval "$reset"
    meas pgo "$cs" manual "$rep" "$d/manual.$rep" bash -c 'manual_profile "$@"' _ "$dir" "$pat" "$d/manual.$rep.pgo"
    if [ "$rep" = 1 ]; then cp "$d/manual.1.pgo" "$d/manual.pgo"; fi
  done
  eval "$reset"
  ls -l "$d"/*.pgo >"$d/profiles.txt" 2>&1
  local rel
  rel=$(cd "$dir" && go list -f '{{.Dir}}' "$bpk")
  local v
  for v in off vx manual; do
    local flag="-pgo=off"
    [ "$v" != off ] && flag="-pgo=$d/$v.pgo"
    if [ "$v" != off ] && [ ! -s "$d/$v.pgo" ]; then echo "$v no profile" >>"$d/missing.txt"; continue; fi
    (cd "$dir" && go test -c $flag -o "$d/$v.test" "$bpk") >"$d/build.$v.log" 2>&1
    : >"$d/bench.$v.txt"
  done
  local i
  for i in $(seq "$PGO_PROCS"); do
    for v in off vx manual; do
      [ -x "$d/$v.test" ] || continue
      (cd "$rel" && "$d/$v.test" -test.run '^$' -test.bench "$BENCH_RE" -test.benchtime "$BENCHTIME" -test.count "$COUNT" -test.benchmem >>"$d/bench.$v.txt" 2>&1)
    done
  done
  benchstat "$d/bench.off.txt" "$d/bench.vx.txt" >"$d/benchstat.off-vx.txt" 2>&1
  benchstat "$d/bench.off.txt" "$d/bench.manual.txt" >"$d/benchstat.off-manual.txt" 2>&1
  benchstat "$d/bench.vx.txt" "$d/bench.manual.txt" >"$d/benchstat.vx-manual.txt" 2>&1
}

fzf_binary_case() {
  local d="$OUT/pgo/fzf-binary" dir=$1
  mkdir -p "$d"
  python3 -I -c "
import random
random.seed(7)
w=['alpha','beta','gamma','delta','epsilon','src','main','test','util','core','vendor','module','index','handler','server','client']
with open('$d/input.txt','w') as f:
    for i in range(600000):
        f.write('/'.join(random.choice(w) for _ in range(random.randint(2,6)))+'/%d.go\n'%i)
"
  local pgodir="$OUT/pgo/fzf"
  local v
  for v in off vx manual; do
    local flag="-pgo=off"
    [ "$v" != off ] && flag="-pgo=$pgodir/$v.pgo"
    if [ "$v" != off ] && [ ! -s "$pgodir/$v.pgo" ]; then continue; fi
    (cd "$dir" && go build $flag -o "$d/fzf.$v" .) >"$d/build.$v.log" 2>&1
  done
  local rep
  for rep in $(seq "$REPS2"); do
    for v in off vx manual; do
      [ -x "$d/fzf.$v" ] || continue
      meas pgo-binary fzf-filter "$v" "$rep" "$d/run.$v.$rep" bash -c 'for q in abc srcmain handler9 "^alpha" "go$"; do "$1" --filter "$q" <"$2" >/dev/null; done' _ "$d/fzf.$v" "$d/input.txt"
    done
  done
}
