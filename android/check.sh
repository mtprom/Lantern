#!/bin/bash
# Applies distro/patches to a fresh copy of Kodi, builds the resources, compiles all Java against
# the Android platform, looks for calls newer than the minimum API level, and runs the JVM tests.
# Needs git, a JDK and the Android SDK, but neither the NDK nor Gradle.
#
#   android/check.sh [--kodi CHECKOUT] [--keep DIR] [--activities]
#
# --kodi  local clone of xbmc/xbmc that has the pinned commit (default: $KODI_REF, ~/ref/xbmc22,
#         or a download)
# --keep  leave the work in this new directory: java/ (expanded sources), classes/, r/, app.apk
#         (manifest and resources only)
# --activities  also run the activities on Robolectric for API 24, 31, 34 and 37. Downloads 700 MB
#         the first time.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
KODI=${KODI_REF:-$HOME/ref/xbmc22}
[ -d "$KODI" ] || KODI=/path/to/kodi
KEEP=
ACTIVITIES=
while [ $# -gt 0 ]; do
  case $1 in
    --kodi) KODI=$2; shift 2 ;;
    --keep) KEEP=$2; shift 2 ;;
    --activities) ACTIVITIES=1; shift ;;
    *) sed -n '2,15p' "$0"; exit 2 ;;
  esac
done
step() { echo "== $*"; }
json() { python3 -I -c 'import json,sys
v=json.load(open(sys.argv[1]))
for k in sys.argv[2].split("."): v=v[k]
print(v)' "$ROOT/distro/distro.json" "$1"; }

SDK=${ANDROID_HOME:-/opt/android-sdk}
PLATFORM=$SDK/platforms/$(json android.platform)
TOOLS=$SDK/build-tools/$(json android.build_tools)
MIN_SDK=$(json android.min_sdk)
COMMIT=$(json kodi.commit)
[ -f "$PLATFORM/android.jar" ] || { echo "no $PLATFORM/android.jar" >&2; exit 1; }

if [ -n "$KEEP" ]; then
  mkdir "$KEEP"
  WORK=$(cd "$KEEP" && pwd)
else
  WORK=$(mktemp -d)
  trap 'rm -rf "$WORK"' EXIT
fi

step "Applying patches to $COMMIT"
if [ -d "$KODI" ]; then
  git clone -q --shared --no-checkout "$KODI" "$WORK/kodi"
else
  git clone -q --filter=blob:none --no-checkout "$(json kodi.repo)" "$WORK/kodi"
fi
G=(git -C "$WORK/kodi" -c user.name=check -c user.email=check@localhost -c advice.detachedHead=false)
"${G[@]}" checkout -q "$COMMIT"
shopt -s nullglob
patches=("$ROOT"/distro/patches/*.patch)
[ ${#patches[@]} -gt 0 ] || { echo "no patches" >&2; exit 1; }
"${G[@]}" am -q "${patches[@]}"
echo "${#patches[@]} applied"

step "Expanding templates"
python3 -I "$HERE/expand.py" "$WORK/kodi" "$WORK" "$ROOT/distro/distro.json"

step "Building resources and manifest"
R=$WORK/kodi/tools/android/packaging
mkdir "$WORK/r" "$WORK/classes"
cp -r "$R/xbmc/res" "$WORK/res"
cp -r "$R"/media/mipmap-* "$WORK/res/"
mkdir -p "$WORK/res/values" "$WORK/res/xml"
cp "$WORK/strings.xml" "$WORK/colors.xml" "$WORK/res/values/"
cp "$WORK/searchable.xml" "$WORK/res/xml/"
cp "$WORK/kodi/media/applaunch_screen.png" "$WORK/res/drawable/"
"$TOOLS/aapt2" compile --dir "$WORK/res" -o "$WORK/res.zip"
"$TOOLS/aapt2" link -I "$PLATFORM/android.jar" --manifest "$WORK/AndroidManifest.xml" \
  --min-sdk-version "$MIN_SDK" --target-sdk-version "$(json android.target_sdk)" \
  --java "$WORK/r" -o "$WORK/app.apk" --auto-add-overlay "$WORK/res.zip" 2> "$WORK/aapt2.log" ||
  { cat "$WORK/aapt2.log"; exit 1; }

step "Compiling Java"
PYTHONPATH=$ROOT/tools python3 - "$WORK" > "$WORK/deps" <<'P'
import sys, zipfile
from pathlib import Path
from lanternlib import config, maven
out = Path(sys.argv[1], "libs")
out.mkdir()
for path in maven.locked(config.load(), log=lambda *a: print(*a, file=sys.stderr)):
    if path.suffix == ".aar":
        jar = out / (path.stem + ".jar")
        jar.write_bytes(zipfile.ZipFile(path).read("classes.jar"))
        path = jar
    print(path)
P
# The platform jar lacks the classes lambdas are compiled to, D8 replaces those
CP=$PLATFORM/android.jar:$TOOLS/core-lambda-stubs.jar:$(paste -sd: "$WORK/deps")
find "$WORK/java" "$WORK/r" -name '*.java' > "$WORK/sources"
unset JAVA_TOOL_OPTIONS
unset _JAVA_OPTIONS
# -bootclasspath, so that java.* comes from the platform and not from the JDK
javac -nowarn -Xlint:-options -encoding UTF-8 -source 8 -target 8 -bootclasspath "$CP" \
  -d "$WORK/classes" @"$WORK/sources" 2> "$WORK/javac.log" || { cat "$WORK/javac.log"; exit 1; }
echo "$(wc -l < "$WORK/sources") files"

step "Looking for calls newer than API $MIN_SDK"
python3 -I "$HERE/apicheck.py" "$PLATFORM/data/api-versions.xml" "$MIN_SDK" "$WORK/classes" \
  "$HERE/apicheck-allowed.txt"

step "Compiling the logic without Android"
JUNIT=${JUNIT_CP:-$(ls /opt/gradle*/lib/junit-4*.jar /opt/gradle*/lib/hamcrest*.jar 2>/dev/null | paste -sd:)}
[ -n "$JUNIT" ] || { echo "set JUNIT_CP to junit 4 and hamcrest" >&2; exit 1; }
mkdir "$WORK/pure" "$WORK/tests"
P=$(find "$WORK/java" -type d -path '*/assets')
PURE=("$P"/*.java "$(dirname "$P")"/util/{SetupProfile,SharedStorage}.java)
javac -Xlint:all,-serial,-options -Werror -encoding UTF-8 --release 8 -d "$WORK/pure" "${PURE[@]}"

step "Running JVM tests"
PACKAGE=$(json app.id)
mkdir "$WORK/tests/src"
for t in "$HERE"/tests/*.java; do
  sed "s/@APP_PACKAGE@/$PACKAGE/g" "$t" > "$WORK/tests/src/$(basename "$t")"
done
javac -encoding UTF-8 -d "$WORK/tests" -cp "$WORK/pure:$JUNIT" "$WORK"/tests/src/*.java
(cd "$WORK/tests/src" && ls *Test.java) | sed "s/\.java$//" |
  while read -r t; do grep -h '^package' "$WORK/tests/src/$t.java" | sed "s/package \(.*\);/\1.$t/"; done |
  xargs java -Djava.io.tmpdir="${TMPDIR:-/tmp}" -cp "$WORK/tests:$WORK/pure:$JUNIT" \
    org.junit.runner.JUnitCore

if [ -n "$ACTIVITIES" ]; then
  step "Running the activities on Robolectric"
  PYTHONPATH=$ROOT/tools python3 "$HERE/robolectric.py" "$WORK/frameworks" > "$WORK/robolectric"
  mkdir -p "$WORK/robo/com/android/tools" "$WORK/robo-src"
  cat > "$WORK/robo/com/android/tools/test_config.properties" <<P
android_merged_manifest=$WORK/AndroidManifest.xml
android_resource_apk=$WORK/app.apk
android_custom_package=$PACKAGE
P
  for t in "$HERE"/robotests/*.java; do
    sed "s/@APP_PACKAGE@/$PACKAGE/g" "$t" > "$WORK/robo-src/$(basename "$t")"
  done
  RCP=$WORK/classes:$(paste -sd: "$WORK/robolectric")
  javac -nowarn -encoding UTF-8 -d "$WORK/robo" -cp "$RCP:$CP" "$WORK"/robo-src/*.java
  java -Xmx1500m -Drobolectric.offline=true -Drobolectric.dependency.dir="$WORK/frameworks" \
    -Drobolectric.logging.enabled=false -cp "$WORK/robo:$RCP:$(paste -sd: "$WORK/deps"):$PLATFORM/android.jar" \
    org.junit.runner.JUnitCore "$PACKAGE.LaunchTest" "$PACKAGE.PressCountTest"
fi
echo "OK"
