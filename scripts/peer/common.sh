set -u
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TIMES="$OUT/times.tsv"
mkdir -p "$OUT"
[ -f "$TIMES" ] || echo "phase case tool rep wall user sys rss_kb rc" >"$TIMES"

meas() {
  local ph=$1 cs=$2 tool=$3 rep=$4 log=$5
  shift 5
  local t
  t=$(mktemp)
  /usr/bin/time -f "%e %U %S %M" -o "$t" "$@" >"$log.out" 2>"$log.err"
  local rc=$?
  echo "$ph $cs $tool $rep $(tail -n1 "$t") $rc" >>"$TIMES"
  rm -f "$t"
}

now() { date +%s.%N; }
