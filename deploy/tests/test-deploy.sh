#!/usr/bin/env bash
# Exercises real Git worktrees and deploy orchestration with a fake driver.
# Does not require Docker, a network or access to Cortex.
set -Eeuo pipefail
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
script="$(cd "$(dirname "${BASH_SOURCE[0]}")/../scripts" && pwd)/deploy.sh"
git init -q -b develop "$tmp/origin"
git -C "$tmp/origin" config user.name test
git -C "$tmp/origin" config user.email test@example.invalid
commit() { git -C "$tmp/origin" add .; git -C "$tmp/origin" commit -qm "$1"; git -C "$tmp/origin" rev-parse HEAD; }
printf '# DA\n' > "$tmp/origin/README.md"
first=$(commit infrastructure)
git clone -q --branch develop "$tmp/origin" "$tmp/repo"
export DA_REPO="$tmp/repo" DA_STATE="$tmp/state" DA_REMOTE="$tmp/origin" DA_RELEASE_DRIVER="$tmp/driver" TEST_LOG="$tmp/actions" TEST_FAILURE=""
cat > "$tmp/driver" <<'DRIVER'
#!/usr/bin/env bash
printf '%s %s\n' "$1" "$3" >> "$TEST_LOG"
[[ "$1" != "$TEST_FAILURE" ]]
DRIVER
chmod +x "$tmp/driver"
# Resource gates tested separately from machine free capacity.
mkdir "$tmp/bin"
cat > "$tmp/bin/awk" <<'RESOURCE'
#!/usr/bin/env bash
if [[ "$*" == *MemAvailable* ]]; then echo 4194304; else /usr/bin/awk "$@"; fi
RESOURCE
cat > "$tmp/bin/df" <<'RESOURCE'
#!/usr/bin/env bash
printf 'Filesystem 1024-blocks Used Available Capacity Mounted\ndev 20000000 100 19999900 1%% /\n'
RESOURCE
chmod +x "$tmp/bin/"*
export PATH="$tmp/bin:$PATH"
"$script"
[[ ! -e "$TEST_LOG" && "$(cat "$DA_STATE/waiting")" == "$first" ]]
mkdir -p "$tmp/origin/modules/files"; printf '# fixture\n' > "$tmp/origin/modules/files/Dockerfile"
good=$(commit runnable)
"$script"
[[ "$(cat "$DA_STATE/current")" == "$good" ]]
[[ "$(wc -l < "$TEST_LOG")" == 3 ]]
"$script" # same SHA: no rebuild
[[ "$(wc -l < "$TEST_LOG")" == 3 ]]
echo changes >> "$tmp/origin/README.md"
bad=$(commit fails)
export TEST_FAILURE=prepare
if "$script"; then exit 1; fi
[[ "$(cat "$DA_STATE/current")" == "$good" && "$(cat "$DA_STATE/failed")" == "$bad" ]]
n=$(wc -l < "$TEST_LOG")
"$script"
[[ "$(wc -l < "$TEST_LOG")" == "$n" ]]
echo more >> "$tmp/origin/README.md"
bad2=$(commit activation-fails)
export TEST_FAILURE=activate
if "$script"; then exit 1; fi
[[ "$(cat "$DA_STATE/current")" == "$good" && "$(cat "$DA_STATE/failed")" == "$bad2" && ! -e "$DA_STATE/activating" ]]
grep -q "rollback $good" "$TEST_LOG"
# Interrupted activation must be recovered even for a failed SHA.
printf '%s\n' "$bad2" > "$DA_STATE/activating"
export TEST_FAILURE=""
"$script"
[[ ! -e "$DA_STATE/activating" && "$(cat "$DA_STATE/current")" == "$good" ]]
echo revised >> "$tmp/origin/README.md"
fixed=$(commit fixed)
"$script"
[[ "$(cat "$DA_STATE/current")" == "$fixed" ]]
echo "PASS: no modules, partial module publish, same SHA, failed prepare, rollback, interrupted activation recovery, retry on new SHA"
"$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-build-context.sh"
"$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/test-gateway-image.sh"
