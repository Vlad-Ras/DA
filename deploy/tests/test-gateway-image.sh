#!/usr/bin/env bash
# Offline regression: exact pinned gateway image, cold cache and failed pull.
set -Eeuo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/../scripts" && pwd)/release-driver"
resolved_image="nginx@sha256:$(printf 'a%.0s' {1..64})"
calls=()
# Return only Compose's resolved gateway reference, never its secret env.
dc() {
  case "$*" in
    "config --images gateway") printf '%s\n' "$resolved_image";;
    "pull gateway") calls+=(pull); [[ "$pull_ok" == yes ]] || return 1; cached="$pulled_image";;
    *) echo "Unexpected compose arguments: $*" >&2; return 1;;
  esac
}
docker() {
  [[ "$1 $2" == 'image inspect' && $# == 3 ]] || return 1
  [[ "$3" == "$cached" ]]
}
pull_ok=yes
pulled_image="$resolved_image"
cached="$resolved_image"
ensure_gateway_image
[[ "${#calls[@]}" == 0 ]]
# A different digest must not be accepted just because nginx is cached.
cached="nginx@sha256:$(printf 'b%.0s' {1..64})"
ensure_gateway_image
[[ "${calls[*]}" == pull && "$cached" == "$resolved_image" ]]
# A pull error aborts; never start an unverified gateway.
cached=""
pull_ok=no
if ensure_gateway_image; then echo 'Expected failed pull to abort' >&2; exit 1; fi
[[ "${calls[*]}" == "pull pull" ]]
# Even successful pull exit must not allow a mismatched digest.
pull_ok=yes
pulled_image="nginx@sha256:$(printf 'b%.0s' {1..64})"
if ensure_gateway_image; then echo 'Expected digest verification failure' >&2; exit 1; fi
[[ "${calls[*]}" == "pull pull pull" ]]
# A mutable tag cannot claim digest-based cache validity.
resolved_image="nginx:1.28-alpine"
if ensure_gateway_image; then echo 'Expected mutable tag rejection' >&2; exit 1; fi
[[ "${calls[*]}" == "pull pull pull" ]]
echo "PASS: exact gateway cache; cold/mismatched image; pull error; digest verification; mutable tag rejected"
