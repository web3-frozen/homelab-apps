#!/usr/bin/env bash
# Compile against the Android 16 method signatures. Only our class goes in the dex.
set -euo pipefail
cd "$(dirname "$0")"
: "${R8_JAR:?Set R8_JAR to the absolute path of Google Maven com.android.tools:r8:9.6.3}"
printf '%s  %s\n' 1b6a1ae2e088c7821256c71e1e5df7b0d0b1e4ed397bede779bfe116754895ac "$R8_JAR" | sha256sum -c -
dex=../../workloads/android/SeekerDisplay.dex
out=$(mktemp -d)
trap 'rm -r -- "$out"' EXIT
javac --release 17 -g:none -proc:none -d "$out" -sourcepath compile-only SeekerDisplay.java VerifyDisplay.java
java -ea -cp "$out" VerifyDisplay
java -cp "$R8_JAR" com.android.tools.r8.D8 --release --min-api 36 --output "$out" \
    "$out/homelab/android/SeekerDisplay.class"
if [[ $# == 0 ]]; then
    cmp "$out/classes.dex" "$dex"
elif [[ $# == 1 && "$1" == --write ]]; then
    cp "$out/classes.dex" "$dex"
else
    echo "Expected no arguments to verify, or --write to regenerate." >&2
    exit 2
fi
