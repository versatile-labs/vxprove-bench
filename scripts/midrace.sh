#!/usr/bin/env bash
set +e
: "${NAME:?}" "${URL:?}" "${SHA:?}" "${PEERS:?}" "${N:=3}" "${CAP:=1200}"
OUT="${OUT:-$PWD/out}"; mkdir -p "$OUT"
W="$RUNNER_TEMP/w"; mkdir -p "$W"; R="$W/$NAME"; RD="$R/${SUBDIR:-.}"
export GOCACHE="${GOCACHE:-$HOME/.cache/go-build}"
git init -q "$R" && cd "$R" && git fetch -q --depth 1 "$URL" "$SHA" && git checkout -q FETCH_HEAD
git rev-parse HEAD >"$OUT/commit.txt"
go mod download >/dev/null 2>&1
cd "$RD"
s=$(date +%s.%N); go test -count=1 ./... >"$OUT/warmup.log" 2>&1; echo "warmup_rc=$? wall=$(echo "$(date +%s.%N) - $s" | bc)" | tee "$OUT/warmup.txt"
{ echo "nproc: $(nproc)"; lscpu | grep 'Model name'; free -m | sed -n 2p; go version; gremlins version 2>&1 | head -1; vxaudit version 2>&1 | head -1; } >"$OUT/runner.txt" 2>&1
find . -name '*.go' -not -name '*_test.go' -not -path './vendor/*' | xargs cat | wc -l | sed 's/^/non_test_loc /' >"$OUT/loc.txt"
find . -name '*_test.go' -not -path './vendor/*' | xargs cat | wc -l | sed 's/^/test_loc /' >>"$OUT/loc.txt"
printf 'operators:\n  - all\nshow_survived: true\noutputs:\n  - json:r.json\n' >"$W/g.yml"
clean() { cd "$R" && git checkout -q -f . && git clean -qfdx && cd "$RD" && rm -f report.json r.json; }
cmdline() {
  case "$1:$2" in
    gremlins:peer) echo "gremlins unleash -o $OUT/$3.json" ;;
    gremlins:vx) echo "vxaudit gremlins unleash -o $OUT/$3.json" ;;
    gorgon:peer) echo "gorgon -config $W/g.yml ." ;;
    gorgon:vx) echo "vxaudit gorgon -config $W/g.yml ." ;;
    go-mutesting:peer) echo "go-mutesting ./..." ;;
    go-mutesting:vx) echo "vxaudit go-mutesting ./..." ;;
  esac
}
grab() {
  case "$1" in
    gorgon) cp r.json "$OUT/$2.json" 2>/dev/null ;;
    go-mutesting) cp report.json "$OUT/$2.json" 2>/dev/null ;;
  esac
}
one() {
  tool=$1; side=$2; tag=$3; env_extra=$4
  clean
  mkdir -p "$W/xdg.$tag"
  c=$(cmdline "$tool" "$side" "$tag")
  /usr/bin/time -v -o "$OUT/$tag.time" env XDG_CACHE_HOME="$W/xdg.$tag" $env_extra timeout "$CAP" $c >"$OUT/$tag.out" 2>"$OUT/$tag.err"
  echo "rc=$?" >>"$OUT/$tag.time"
  cd "$RD"; grab "$tool" "$tag"
  rm -rf "$W/xdg.$tag"
  echo "$tag: $(grep -E 'Elapsed|rc=' "$OUT/$tag.time" | tr '\n' ' ')"
}
for tool in $PEERS; do
  for i in $(seq 1 "$N"); do
    for side in $(printf 'peer\nvx\n' | shuf); do
      one "$tool" "$side" "$tool.$side.$i" ""
    done
  done
  e="$OUT/$tool.emit"; mkdir -p "$e"
  one "$tool" vx "$tool.vx.emit" "VXAUDIT_EMIT_DIR=$e VXAUDIT_TRACE_PHASES=1"
  cp "$OUT/$tool.vx.emit.json" "$OUT/$NAME.$tool.vx.json" 2>/dev/null
  cp "$OUT/$tool.peer.1.json" "$OUT/$NAME.$tool.peer.json" 2>/dev/null
  case $tool in go-mutesting) k=gm ;; *) k=$tool ;; esac
  for f in vx peer; do [ -f "$OUT/$NAME.$tool.$f.json" ] && mv "$OUT/$NAME.$tool.$f.json" "$OUT/$NAME.$k.$f.json"; done
  [ -d "$e" ] && mv "$e" "$OUT/$NAME.$k.emit"
done
