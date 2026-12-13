set -u
HERE=$(cd "$(dirname "$0")" && pwd)
. "$HERE/common.sh"
. "$HERE/bench.sh"
. "$HERE/leaks.sh"
. "$HERE/pgo.sh"
. "$HERE/trace.sh"

REPS=${REPS:-5}
REPS2=${REPS2:-10}
COUNT=${COUNT:-10}
BENCHTIME=${BENCHTIME:-200ms}
PGO_PROCS=${PGO_PROCS:-5}
PHASES=${PHASES:-bench,leaks,pgo,trace}
export REPS REPS2 COUNT BENCHTIME PGO_PROCS
has() { case ",$PHASES," in *",$1,"*) return 0 ;; esac; return 1; }

C=$RUNNER_TEMP/corpus
G=$C/gin
GR=$C/gin-real
GP=$C/gin-pgo
F=$C/fzf
FIX=$C/leakfix

{
  go version
  uname -a
  nproc
  free -m
  "$VX" -h 2>&1 | head -3
  benchstat -h 2>&1 | head -2
} >"$OUT/env.txt" 2>&1

if has bench; then
  BENCH_RE='OneRoute$|5Params|ManyHandlers|404$|GetMapFromFormData'
  bench_case gin-null "$G" HEAD .
  bench_case gin-real "$GR" HEAD~1 .
  BENCH_RE='NextAnsiEscapeSequence$|ExtractColor|WithCache'
  bench_case fzf-null "$F" HEAD ./src
fi

if has leaks; then
  leaks_case fix-leaky "$FIX" ./leaky main
  leaks_case fix-leaky-pertest "$FIX" ./leaky each
  leaks_case fix-clean "$FIX" ./clean main
  leaks_case gin-root "$G" . main
  leaks_case gin-render "$G" ./render main
  leaks_case gin-binding "$G" ./binding main
  leaks_case fzf-algo "$F" ./src/algo main
  leaks_case fzf-util "$F" ./src/util main
fi

if has pgo; then
  BENCH_RE='OneRoute$|5Params|ManyHandlers|404$|Github$'
  pgo_case gin "$GP" . pgomain .
  BENCH_RE='NextAnsiEscapeSequence$|ExtractColor|WithCache'
  pgo_case fzf "$F" './src/...' . ./src
  fzf_binary_case "$F"
fi

if has trace; then
  trace_case gin "$G" .
  trace_case fzf-algo "$F" ./src/algo
fi
echo finished >"$OUT/finished"
