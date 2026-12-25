#!/usr/bin/env bash
# Offline regression for private Git build context and image cache keys.
set -Eeuo pipefail
umask 077
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
repo="$tmp/repo"
ctx="$tmp/context"
driver="$(cd "$(dirname "${BASH_SOURCE[0]}")/../scripts" && pwd)/release-driver"
# Source only the pure helpers, never deployment actions.
source "$driver"
git init -q "$repo"
git -C "$repo" config user.name test
git -C "$repo" config user.email test@example.invalid
# Simulate a restrictive user Git configuration and a private worktree.
git -C "$repo" config tar.umask 0077
mkdir -p "$repo/modules/core-web" "$repo/modules/files" "$repo/deploy/scripts" "$ctx"
printf 'print("ok")\n' > "$repo/modules/core-web/app.py"
printf '#!/bin/sh\nexit 0\n' > "$repo/modules/core-web/health"
chmod 0700 "$repo/modules/core-web/health"
printf '#!/bin/sh\n' > "$repo/deploy/scripts/release-driver"
printf '# another module\n' > "$repo/modules/files/Dockerfile"
printf '# DA\n' > "$repo/README.md"
commit() {
    git -C "$repo" add .
    git -C "$repo" commit -qm "$1"
    git -C "$repo" rev-parse HEAD
}
first=$(commit initial)
[[ "$(stat -c %a "$repo/modules/core-web/app.py")" == 600 ]]
archive_context "$repo" "$first" "$ctx" modules/core-web
[[ "$(stat -c %a "$ctx")" == 700 ]]
[[ "$(stat -c %a "$ctx/modules/core-web/app.py")" == 644 ]]
[[ "$(stat -c %a "$ctx/modules/core-web/health")" == 755 ]]
[[ "$(stat -c %a "$ctx/modules/core-web")" == 755 ]]
[[ ! -e "$ctx/modules/files" && ! -e "$ctx/deploy" ]]
first_hash=$(module_source_hash "$repo" "$first" core-web)
echo docs >> "$repo/README.md"
docs_sha=$(commit docs)
[[ "$(module_source_hash "$repo" "$docs_sha" core-web)" == "$first_hash" ]]
echo other >> "$repo/modules/files/Dockerfile"
other_sha=$(commit other)
[[ "$(module_source_hash "$repo" "$other_sha" core-web)" == "$first_hash" ]]
echo fixed >> "$repo/deploy/scripts/release-driver"
driver_sha=$(commit driver)
driver_hash=$(module_source_hash "$repo" "$driver_sha" core-web)
[[ "$driver_hash" != "$first_hash" ]]
echo changed >> "$repo/modules/core-web/app.py"
module_sha=$(commit module)
[[ "$(module_source_hash "$repo" "$module_sha" core-web)" != "$driver_hash" ]]
module_hash=$(module_source_hash "$repo" "$module_sha" core-web)
mkdir -p "$repo/design" "$repo/packages/ui"
printf '{"color":{"primary":"#9E0059"}}\n' > "$repo/design/tokens.json"
printf '{"name":"@da/ui"}\n' > "$repo/packages/ui/package.json"
design_sha=$(commit design)
design_hash=$(module_source_hash "$repo" "$design_sha" core-web)
[[ "$design_hash" != "$module_hash" ]]
echo tokens >> "$repo/design/tokens.json"
tokens_sha=$(commit tokens)
tokens_hash=$(module_source_hash "$repo" "$tokens_sha" core-web)
[[ "$tokens_hash" != "$design_hash" ]]
echo component >> "$repo/packages/ui/package.json"
ui_sha=$(commit ui)
[[ "$(module_source_hash "$repo" "$ui_sha" core-web)" != "$tokens_hash" ]]
mkdir -p "$tmp/shared-context"
archive_context "$repo" "$ui_sha" "$tmp/shared-context" modules/core-web design packages
[[ -r "$tmp/shared-context/design/tokens.json" && -r "$tmp/shared-context/packages/ui/package.json" ]]
[[ ! -e "$tmp/shared-context/modules/files" ]]
echo "PASS: Git archive modes; private context; module and shared design/UI cache invalidation"
