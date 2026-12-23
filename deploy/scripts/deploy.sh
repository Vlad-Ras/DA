#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
: "${DA_REPO:?}" "${DA_STATE:?}" "${DA_RELEASE_DRIVER:?}" "${DA_REMOTE:?}"
mkdir -p "$DA_STATE/releases"
exec 9>"$DA_STATE/deploy.lock"
flock -n 9 || exit 0
[[ -x "$DA_RELEASE_DRIVER" ]] || { echo 'Release driver not configured'; exit 1; }
[[ "$(git -C "$DA_REPO" remote get-url origin)" == "$DA_REMOTE" ]] || { echo 'Unexpected repository'; exit 1; }
# Recover an interrupted activation even when the candidate SHA is now marked
# failed, no network is available, or there is a newer commit.
previous=$(cat "$DA_STATE/current" 2>/dev/null || true)
pending=$(cat "$DA_STATE/activating" 2>/dev/null || true)
if [[ -n "$pending" ]]; then
  [[ "$pending" =~ ^[0-9a-f]{40}$ ]] || exit 1
  if [[ "$previous" =~ ^[0-9a-f]{40}$ ]]; then
    "$DA_RELEASE_DRIVER" rollback "$DA_STATE/releases/$previous" "$previous" &&
    "$DA_RELEASE_DRIVER" health "$DA_STATE/releases/$previous" "$previous" ||
      { echo 'CRITICAL: interrupted activation recovery failed'; exit 1; }
  else
    "$DA_RELEASE_DRIVER" stop "$DA_STATE/releases/$pending" "$pending" ||
      { echo 'CRITICAL: interrupted first activation recovery failed'; exit 1; }
  fi
  rm -f "$DA_STATE/activating"
fi
git -C "$DA_REPO" fetch --no-tags origin refs/heads/develop
sha=$(git -C "$DA_REPO" rev-parse --verify FETCH_HEAD^{commit})
previous=$(cat "$DA_STATE/current" 2>/dev/null || true)
[[ "$sha" != "$previous" ]] || exit 0
[[ "$sha" != "$(cat "$DA_STATE/failed" 2>/dev/null || true)" ]] || exit 0
mem=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
if (( mem < 3145728 )); then echo 'Build postponed: less than 3 GiB host RAM available'; exit 0; fi
if (( $(df -Pk "$DA_STATE" | awk 'END{print $4}') < 10485760 )); then echo 'Build postponed: less than 10 GiB available'; exit 0; fi
release="$DA_STATE/releases/$sha"
[[ -d "$release" ]] || git -C "$DA_REPO" worktree add --detach "$release" "$sha"
[[ "$(git -C "$release" rev-parse HEAD)" == "$sha" ]] || exit 1
[[ -z "$(git -C "$release" status --porcelain --untracked-files=no)" ]] || exit 1
# Permit partial integration: one or more ready modules can be published even
# if the others are not implemented. Missing services are not stubbed publicly.
ready=0
for module in core-web files admin-security; do
  if [[ -f "$release/modules/$module/Dockerfile" ]]; then ready=$((ready+1)); fi
  if [[ "$previous" =~ ^[0-9a-f]{40}$ && -f "$DA_STATE/releases/$previous/modules/$module/Dockerfile" && ! -f "$release/modules/$module/Dockerfile" ]]; then
    echo "Refusing unexpected removal of previously deployed $module"
    printf '%s\n' "$sha" > "$DA_STATE/failed"
    exit 1
  fi
done
if (( ready == 0 )); then
  if [[ "$(cat "$DA_STATE/waiting" 2>/dev/null || true)" != "$sha" ]]; then
    printf '%s\n' "$sha" > "$DA_STATE/waiting"
    echo "Waiting for first runnable module at $sha"
  fi
  exit 0
fi
failed() { printf '%s\n' "$sha" > "$DA_STATE/failed"; echo "Deployment failed: $sha"; }
recover() {
  if [[ "$previous" =~ ^[0-9a-f]{40}$ ]]; then
    "$DA_RELEASE_DRIVER" rollback "$DA_STATE/releases/$previous" "$previous" &&
    "$DA_RELEASE_DRIVER" health "$DA_STATE/releases/$previous" "$previous"
  else
    "$DA_RELEASE_DRIVER" stop "$release" "$sha"
  fi
}
if ! "$DA_RELEASE_DRIVER" prepare "$release" "$sha"; then failed; exit 1; fi
printf '%s\n' "$sha" > "$DA_STATE/activating"
if ! "$DA_RELEASE_DRIVER" activate "$release" "$sha" || ! "$DA_RELEASE_DRIVER" health "$release" "$sha"; then
  if recover; then rm -f "$DA_STATE/activating"; else echo 'CRITICAL: rollback failed' >&2; fi
  failed; exit 1
fi
printf '%s\n' "$sha" > "$DA_STATE/current.tmp"
mv "$DA_STATE/current.tmp" "$DA_STATE/current"
rm -f "$DA_STATE/activating" "$DA_STATE/failed" "$DA_STATE/waiting"
echo "Deployment successful: $sha"
