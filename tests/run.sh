#!/bin/sh
# Usage: tests/run.sh [unit|integration|all] [pytest arguments]
# LANTERN_SHARDS sets how many integration tests run at once (default 2, needs pytest-xdist).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
suite=${1:-unit}
[ $# -gt 0 ] && shift

unit() {
    python3 -m pytest -q -p no:cacheprovider "$here/unit" "$@"
}

integration() {
    if python3 -c 'import xdist' 2>/dev/null; then
        set -- -n "${LANTERN_SHARDS:-2}" "$@"
    fi
    nice python3 -m pytest -q -p no:cacheprovider "$here/integration" "$@"
}

case $suite in
    unit) unit "$@" ;;
    integration) integration "$@" ;;
    all) unit "$@"; integration "$@" ;;
    *) sed -n '2,3p' "$0"; exit 2 ;;
esac
