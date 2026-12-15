#!/usr/bin/env bash
# Apply only to the isolated rental-staging Compose project.
set -euo pipefail
umask 077

cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
readonly image='ghcr.io/xannyy062/rental-app'
readonly current='.staging-current'
readonly previous='.staging-previous'
[[ -f .env.staging && -r .env.staging ]] || { echo 'Missing staging .env' >&2; exit 1; }
exec 9>.staging-lock
flock -w 30 9
compose=(docker compose --env-file .env.staging -p rental-staging -f compose.prod.yaml)
valid_tag() { [[ "$1" =~ ^sha-[0-9a-f]{40}$ ]]; }
valid_ref() { [[ "$1" == "$image"@sha256:* && "${1##*@sha256:}" =~ ^[0-9a-f]{64}$ ]]; }

mode="${1:-}"
case "$mode" in
  deploy)
    [[ $# == 2 ]] && valid_tag "$2" || { echo 'Expected deploy sha-<40 hex>' >&2; exit 2; }
    tag="$2"
    docker pull "$image:$tag"
    ref="$(docker image inspect "$image:$tag" --format '{{range .RepoDigests}}{{println .}}{{end}}' |
      awk -v prefix="$image@sha256:" 'index($0,prefix)==1 {print; exit}')"
    ;;
  rollback)
    [[ $# == 1 && -s "$previous" && -s "$current" ]] ||
      { echo 'No successful previous deployment to roll back to' >&2; exit 2; }
    read -r tag ref < "$previous"
    valid_tag "$tag" && valid_ref "$ref" || { echo 'Bad previous release record' >&2; exit 2; }
    if ! docker image inspect "$ref" >/dev/null 2>&1; then
      docker pull "$ref"
    fi
    ;;
  *) echo 'Expected deploy or rollback' >&2; exit 2 ;;
esac
valid_ref "$ref" || { echo 'Image has no verified registry digest' >&2; exit 1; }
export RENTAL_IMAGE="$ref"

expected="${tag#sha-}"
docker run --rm "$ref" python -c \
  'import os, sys; sys.exit(os.environ.get("APP_VERSION") != sys.argv[1])' "$expected"
"${compose[@]}" config --quiet
if [[ "$mode" == deploy ]]; then
  "${compose[@]}" up -d --wait --wait-timeout 90 db rabbitmq valkey mailpit
  "${compose[@]}" run --rm --no-deps -T api alembic upgrade head
fi

start=$SECONDS
# A loopback HTTP probe measures the cumulative interval when the API fails
# health checks. One second resolution, includes startup on first deploy.
probe_result="$(mktemp .staging-probe.XXXXXX)"
probe() {
  local amount=0
  while [[ -f "$probe_result" ]]; do
    if ! "${compose[@]}" exec -T api python -c \
      'from urllib.request import urlopen; urlopen("http://127.0.0.1:8080/health",timeout=1).close()' \
      >/dev/null 2>&1; then
      amount=$((amount + 1))
    fi
    printf '%s\n' "$amount" > "$probe_result"
    sleep 1
  done
}
probe &
probe_pid=$!
cleanup_probe() {
  kill "$probe_pid" 2>/dev/null || true
  wait "$probe_pid" 2>/dev/null || true
  rm -f -- "$probe_result"
}
trap cleanup_probe EXIT
"${compose[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 90 api worker
"${compose[@]}" exec -T api python -c \
  'import json,sys; from urllib.request import urlopen; assert json.load(urlopen("http://localhost:8080/health",timeout=2))["status"]=="ok"; data=json.load(urlopen("http://localhost:8080/version",timeout=2)); assert data["version"]==sys.argv[1]; print(data["version"])' \
  "$expected"
[[ "$("${compose[@]}" ps --status running -q worker)" ]] || { echo 'Worker not running' >&2; exit 1; }
kill "$probe_pid" 2>/dev/null || true
wait "$probe_pid" 2>/dev/null || true
failed_samples="$(cat "$probe_result")"
if [[ -s "$current" ]] && [[ "$(<"$current")" != "$tag $ref" ]]; then
  cp -- "$current" "$previous.tmp"
  mv -f -- "$previous.tmp" "$previous"
fi
printf '%s %s\n' "$tag" "$ref" > "$current.tmp"
mv -f -- "$current.tmp" "$current"
printf 'release=%s digest=%s switch_seconds=%s failed_health_samples=%s\n' \
  "$tag" "$ref" "$((SECONDS - start))" "${failed_samples:-0}"
"${compose[@]}" ps
