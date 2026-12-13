set -u
. "$(dirname "$0")/common.sh"

leaks_case() {
  local cs=$1 dir=$2 pk=$3 mode=${4:-main}
  local d="$OUT/leaks/$cs"
  mkdir -p "$d"
  local rel=${pk#./}
  local pdir="$dir/$rel"
  if [ "$mode" = main ] && grep -ls 'func TestMain' "$pdir"/*_test.go >/dev/null 2>&1; then
    echo "$cs skipped: package has TestMain" >>"$OUT/skips.txt"
    return 0
  fi
  local name
  name=$(cd "$dir" && go list -f '{{.Name}}' "$pk")
  local w
  w=$(mktemp -d)
  cp -r "$dir"/. "$w/"
  rm -rf "$w/.git"
  python3 -I "$HERE/inject.py" "$mode" "$w/$rel" "$name"
  (cd "$w" && GOFLAGS=-mod=mod go get go.uber.org/goleak@latest >"$d/goget.log" 2>&1)
  (cd "$w" && GOFLAGS=-mod=mod go test -count=1 -run '^$' "$pk" >/dev/null 2>&1)
  "$VX" leaks -C "$dir" "$pk" >"$d/warm.vx.out" 2>&1
  local rep
  for rep in $(seq "$REPS"); do
    if [ $((rep % 2)) = 1 ]; then
      meas leaks "$cs" vxprof "$rep" "$d/vx.$rep" "$VX" leaks -C "$dir" "$pk"
      meas leaks "$cs" goleak "$rep" "$d/goleak.$rep" bash -c 'cd "$1" && GOFLAGS=-mod=mod go test -count=1 -v "$2"' _ "$w" "$pk"
    else
      meas leaks "$cs" goleak "$rep" "$d/goleak.$rep" bash -c 'cd "$1" && GOFLAGS=-mod=mod go test -count=1 -v "$2"' _ "$w" "$pk"
      meas leaks "$cs" vxprof "$rep" "$d/vx.$rep" "$VX" leaks -C "$dir" "$pk"
    fi
  done
  "$VX" leaks -C "$dir" -json "$pk" >"$d/vx.json" 2>"$d/vx.json.err"
  rm -rf "$w"
}
