#!/bin/bash
# Unpacks a real package the old and the new way. Needs the output of `android/check.sh --keep DIR`.
#   android/bench/run.sh DIR RUNS PACKAGE [PREVIOUS_PACKAGE]
# Set TMPDIR to choose the file system. SINGLE=before or SINGLE=<threads> runs one case once, and
# WRAP is put in front of java, for example WRAP="strace -f -c".
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
KEEP=$(cd "$1" && pwd); shift
OUT=$(mktemp -d); trap 'rm -rf "$OUT"' EXIT
unset JAVA_TOOL_OPTIONS _JAVA_OPTIONS
ID=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["app"]["id"])' "$HERE/../../distro/distro.json")
sed "s/@APP_PACKAGE@/$ID/g" "$HERE/UnpackBench.java" > "$OUT/UnpackBench.java"
javac -d "$OUT" -cp "$KEEP/pure" "$OUT/UnpackBench.java"
${WRAP:-} java -Xmx256m ${SINGLE:+-Dsingle=$SINGLE} -Djava.io.tmpdir="${TMPDIR:-/tmp}" -cp "$OUT:$KEEP/pure" "$ID.assets.UnpackBench" "$@"
