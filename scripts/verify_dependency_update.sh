#!/usr/bin/env bash
set -euo pipefail

head_sha=$1
base_sha=$2
trust_sha=$3
signers=$(mktemp)
trap 'rm -f "$signers"' EXIT
git show "$trust_sha:.github/dependency-update-signers" > "$signers"
git -c gpg.format=ssh -c "gpg.ssh.allowedSignersFile=$signers" verify-commit "$head_sha"

# The base must still have the original manifest for the signed update.
test "$(git rev-list --count "$base_sha..$head_sha")" = 1
mapfile -t files < <(git diff --name-only --no-renames "$head_sha^" "$head_sha")
test "${#files[@]}" = 1
case "${files[0]}" in
  apps/*.yaml|platform/*/kustomization.yaml|workloads/*/kustomization.yaml) ;;
  *) exit 1 ;;
esac
git diff --quiet "$head_sha^" "$base_sha" -- "${files[0]}"
