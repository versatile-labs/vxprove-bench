set -u
. "$(dirname "$0")/common.sh"

peer_bench() {
  local dir=$1 base=$2 pk=$3 d=$4 p=$5
  mkdir -p "$d"
  local w
  w=$(mktemp -d)
  git -C "$dir" worktree add -q --detach "$w/base" "$base" || return 1
  local rel
  rel=$(git -C "$dir" rev-parse --show-prefix)
  : >"$d/peer.base.txt"
  : >"$d/peer.head.txt"
  local i
  for i in $(seq "$p"); do
    (cd "$w/base/$rel" && go test -run '^$' -bench "$BENCH_RE" -benchtime "$BENCHTIME" -count "$COUNT" -benchmem "$pk" >>"$d/peer.base.txt")
    (cd "$dir" && go test -run '^$' -bench "$BENCH_RE" -benchtime "$BENCHTIME" -count "$COUNT" -benchmem "$pk" >>"$d/peer.head.txt")
  done
  benchstat "$d/peer.base.txt" "$d/peer.head.txt" >"$d/peer.benchstat.txt"
  git -C "$dir" worktree remove --force "$w/base"
}
export -f peer_bench

bench_case() {
  local cs=$1 dir=$2 base=$3 pk=$4
  local d="$OUT/bench/$cs"
  mkdir -p "$d"
  export BENCH_RE BENCHTIME COUNT
  local vx=("$VX" bench -C "$dir" -bench "$BENCH_RE" -benchtime "$BENCHTIME" -count "$COUNT" -against "$base" "$pk")
  "${vx[@]}" >"$d/warm.out" 2>"$d/warm.err"
  local p
  p=$(sed -n 's/.*processes \([0-9]*\)).*/\1/p' "$d/warm.err" | head -1)
  p=${p:-1}
  echo "$p" >"$d/processes"
  (cd "$dir" && go test -run '^$' -bench "$BENCH_RE" -benchtime 50ms -count 1 "$pk" >/dev/null 2>&1)
  "$VX" bench -C "$dir" -bench "$BENCH_RE" -benchtime "$BENCHTIME" -count "$COUNT" -against "$base" -format json -o "$d/vx.json" "$pk" >/dev/null 2>&1
  local rep
  for rep in $(seq "$REPS"); do
    if [ $((rep % 2)) = 1 ]; then
      meas bench "$cs" vxprof "$rep" "$d/vx.$rep" "${vx[@]}"
      meas bench "$cs" peer "$rep" "$d/peer.$rep" bash -c 'peer_bench "$@"' _ "$dir" "$base" "$pk" "$d/p$rep" "$p"
    else
      meas bench "$cs" peer "$rep" "$d/peer.$rep" bash -c 'peer_bench "$@"' _ "$dir" "$base" "$pk" "$d/p$rep" "$p"
      meas bench "$cs" vxprof "$rep" "$d/vx.$rep" "${vx[@]}"
    fi
  done
}
