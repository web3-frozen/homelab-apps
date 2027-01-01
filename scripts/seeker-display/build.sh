#!/usr/bin/env bash
# Compile against the Android 16 signatures. Only package the explicit production classes.
set -euo pipefail
cd "$(dirname "$0")"
: "${R8_JAR:?Set R8_JAR to the absolute path of Google Maven com.android.tools:r8:9.6.3}"
printf '%s  %s\n' 1b6a1ae2e088c7821256c71e1e5df7b0d0b1e4ed397bede779bfe116754895ac "$R8_JAR" | sha256sum -c -
out=$(mktemp -d)
trap 'rm -r -- "$out"' EXIT
if [[ $# != 0 && ( $# != 1 || ${1:-} != --write ) ]]; then
    echo "Expected no arguments to verify, or --write to regenerate." >&2
    exit 2
fi
javac --release 17 -g:none -proc:none -d "$out" -sourcepath compile-only \
    SeekerDisplay.java VerifyDisplay.java SeekerGame.java VerifyGame.java SeekerPlay.java GameObserver.java VerifyPlay.java
for helper in Display Game Play; do
    java -ea -cp "$out" "Verify$helper"
    mkdir "$out/$helper"
    classes=("$out/homelab/android/Seeker$helper.class")
    if [[ $helper == Play ]]; then classes+=("$out/homelab/android/GameObserver.class"); fi
    java -cp "$R8_JAR" com.android.tools.r8.D8 --release --min-api 36 --output "$out/$helper" \
        "${classes[@]}"
done
for helper in Display Game Play; do
    dex="../../workloads/android/Seeker$helper.dex"
    if [[ $# == 0 ]]; then
        cmp "$out/$helper/classes.dex" "$dex"
    else
        cp "$out/$helper/classes.dex" "$dex"
    fi
done
