set -u
. "$(dirname "$0")/common.sh"

peer_trace() {
  local dir=$1 pk=$2 d=$3
  mkdir -p "$d"
  cd "$dir" || return 1
  go test -count=1 -trace "$d/trace.out" -o "$d/t.test" "$pk" >"$d/gotest.txt" 2>&1
  local k
  for k in net sync syscall sched; do
    go tool trace -pprof="$k" "$d/trace.out" >"$d/$k.pprof" 2>"$d/$k.err"
  done
}
export -f peer_trace

trace_case() {
  local cs=$1 dir=$2 pk=$3
  local d="$OUT/trace/$cs"
  mkdir -p "$d"
  (cd "$dir" && go test -count=1 "$pk" >/dev/null 2>&1)
  "$VX" trace -C "$dir" -o "$d/vxtraces" "$pk" >"$d/vx.warm.out" 2>&1
  local rep
  for rep in $(seq "$REPS"); do
    meas trace "$cs" plain "$rep" "$d/plain.$rep" bash -c 'cd "$1" && go test -count=1 "$2"' _ "$dir" "$pk"
    if [ $((rep % 2)) = 1 ]; then
      meas trace "$cs" vxprof "$rep" "$d/vx.$rep" "$VX" trace -C "$dir" -o "$d/vxtraces$rep" "$pk"
      meas trace "$cs" peer "$rep" "$d/peer.$rep" bash -c 'peer_trace "$@"' _ "$dir" "$pk" "$d/p$rep"
    else
      meas trace "$cs" peer "$rep" "$d/peer.$rep" bash -c 'peer_trace "$@"' _ "$dir" "$pk" "$d/p$rep"
      meas trace "$cs" vxprof "$rep" "$d/vx.$rep" "$VX" trace -C "$dir" -o "$d/vxtraces$rep" "$pk"
    fi
  done
  "$VX" trace -C "$dir" -format json -o "$d/vxtraces-json" "$pk" >"$d/vx.json" 2>"$d/vx.json.err"
  ls -l "$d"/p1/trace.out "$d"/vxtraces1 >"$d/sizes.txt" 2>&1
  (cd "$dir" && go tool trace -h >"$d/gotooltrace.help" 2>&1)
}
