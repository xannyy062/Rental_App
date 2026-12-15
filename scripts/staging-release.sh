#!/usr/bin/env bash
# Apply only to the isolated rental-staging Compose project.
set -euo pipefail
umask 077
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."

readonly image='ghcr.io/xannyy062/rental-app'
readonly state='.staging-state'
readonly pending='.staging-pending'
readonly journal='.staging-releases.tsv'
readonly sample_interval=1
mode="${1:-}"
requested="${2:-}"
actor="${3:-local}"
run_url="${4:--}"
valid_tag() { [[ "$1" =~ ^sha-[0-9a-f]{40}$ ]]; }
valid_ref() { [[ "$1" == "$image"@sha256:* && "${1##*@sha256:}" =~ ^[0-9a-f]{64}$ ]]; }
[[ "$actor" =~ ^[A-Za-z0-9_-]{1,39}$ ]] || actor=unknown
[[ "$run_url" == - || "$run_url" =~ ^https://github\.com/xannyy062/Rental_App/actions/runs/[0-9]+$ ]] || run_url=-
tag=-
ref=-
switch_start=
probe_result=
probe_pid=

finish() {
  local rc=$? result=success duration=- failed=- outage=-
  trap - EXIT
  set +e
  [[ $rc == 0 ]] || result=failure
  if [[ -n "$probe_pid" ]]; then
    kill "$probe_pid" 2>/dev/null
    wait "$probe_pid" 2>/dev/null
  fi
  if [[ -n "$probe_result" ]]; then
    if [[ -s "$probe_result" ]]; then
      read -r failed outage < "$probe_result"
    fi
    rm -f -- "$probe_result" "$probe_result.next"
  fi
  [[ -z "$switch_start" ]] || duration=$((SECONDS - switch_start))
  local time safe_mode="${mode:-unknown}"
  [[ "$safe_mode" == deploy || "$safe_mode" == rollback ]] || safe_mode=unknown
  valid_tag "$tag" || tag=-
  valid_ref "$ref" || ref=-
  time="$(date -u +%FT%TZ)"
  if ! printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "$time" "$safe_mode" "$tag" "$ref" "$actor" "$result" "$run_url" \
    "$duration" "$failed" "$outage" >> "$journal"; then
    echo 'Could not append the release journal' >&2
    result=failure
    [[ $rc != 0 ]] || rc=1
  fi
  printf 'release_result=%s time=%s operation=%s tag=%s digest=%s actor=%s run=%s switch_seconds=%s failed_health_samples=%s estimated_downtime_ms=%s probe_pause_seconds=%s\n' \
    "$result" "$time" "$safe_mode" "$tag" "${ref#*@}" "$actor" "$run_url" \
    "$duration" "$failed" "$outage" "$sample_interval"
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
[[ -f .env.staging && -r .env.staging ]] || { echo 'Missing staging .env' >&2; exit 1; }
exec 9>.staging-lock
flock -w 30 9
compose=(docker compose --env-file .env.staging -p rental-staging -f compose.prod.yaml)
current_tag=-
current_ref=-
previous_tag=-
previous_ref=-
if [[ -s "$state" ]]; then
  {
    read -r current_tag current_ref
    read -r previous_tag previous_ref
  } < "$state"
  valid_tag "$current_tag" && valid_ref "$current_ref" ||
    { echo 'Bad current release record' >&2; exit 2; }
  if [[ "$previous_tag $previous_ref" != '- -' ]]; then
    valid_tag "$previous_tag" && valid_ref "$previous_ref" ||
      { echo 'Bad previous release record' >&2; exit 2; }
  fi
fi

case "$mode" in
  deploy)
    valid_tag "$requested" || { echo 'Expected deploy sha-<40 hex>' >&2; exit 2; }
    tag="$requested"
    docker pull "$image:$tag"
    ref="$(docker image inspect "$image:$tag" --format '{{range .RepoDigests}}{{println .}}{{end}}' |
      awk -v prefix="$image@sha256:" 'index($0,prefix)==1 {print; exit}')"
    ;;
  rollback)
    [[ -z "$requested" ]] || { echo 'Rollback selects a saved release' >&2; exit 2; }
    if [[ -f "$pending" ]]; then
      # Incomplete switch: target the last known good release, not its predecessor.
      tag="$current_tag" ref="$current_ref"
    else
      tag="$previous_tag" ref="$previous_ref"
    fi
    valid_tag "$tag" && valid_ref "$ref" ||
      { echo 'No successful release to roll back to' >&2; exit 2; }
    if ! docker image inspect "$ref" >/dev/null 2>&1; then
      docker pull "$ref"
    fi
    ;;
  *) echo 'Expected deploy or rollback' >&2; exit 2 ;;
esac
valid_ref "$ref" || { echo 'Image has no verified registry digest' >&2; exit 1; }
export RENTAL_IMAGE="$ref"

docker run --rm "$ref" python -c \
  'import os, sys; sys.exit(os.environ.get("APP_VERSION") != sys.argv[1])' "$tag"
"${compose[@]}" config --quiet
port="$("${compose[@]}" config --format json | python3 -c '
import json, sys
ports = [p["published"] for p in json.load(sys.stdin)["services"]["api"]["ports"]
         if p["target"] == 8080 and p.get("host_ip") == "127.0.0.1"]
if len(ports) != 1:
    sys.exit("Expected one fixed staging API loopback port")
print(ports[0])
')"
[[ "$port" =~ ^[0-9]{1,5}$ ]] && (( 10#$port >= 1 && 10#$port <= 65535 )) ||
  { echo 'Expected one fixed staging API loopback port' >&2; exit 2; }
base_url="http://127.0.0.1:$port"
host_get() { curl --fail --silent --noproxy '*' --max-time 1 "$base_url/$1"; }
is_healthy() { host_get health | python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("status") != "ok")' 2>/dev/null; }
if [[ "$mode" == deploy ]]; then
  "${compose[@]}" up -d --wait --wait-timeout 90 db rabbitmq valkey mailpit
  "${compose[@]}" run --rm --no-deps -T api alembic upgrade head
fi

# Leave the marker in place after a failed or interrupted switch.
printf '%s %s\n' "$tag" "$ref" > "$pending.tmp"
mv -f -- "$pending.tmp" "$pending"
switch_start=$SECONDS
probe_result="$(mktemp .staging-probe.XXXXXX)"
probe() {
  local failed=0 first_fail=-1 total=0 at next
  while true; do
    at="$(date +%s%3N)"
    if is_healthy; then
      if (( first_fail >= 0 )); then
        total=$((total + at - first_fail))
        first_fail=-1
      fi
    else
      failed=$((failed + 1))
      if (( first_fail < 0 )); then first_fail=$at; fi
    fi
    next="$(date +%s%3N)"
    local measured=$total
    if ((first_fail >= 0)); then measured=$((total + next - first_fail)); fi
    printf '%s %s\n' "$failed" "$measured" > "$probe_result.next"
    mv -f -- "$probe_result.next" "$probe_result"
    sleep "$sample_interval"
  done
}
probe &
probe_pid=$!
"${compose[@]}" up -d --no-deps --no-build --pull never --wait --wait-timeout 90 api worker
is_healthy
host_get version | python3 -c '
import json, sys
payload = json.load(sys.stdin)
if payload.get("version") != sys.argv[1] or payload.get("environment") != "production":
    sys.exit("Unexpected /version response from staging host")
print(payload["version"])
' "$tag"
[[ "$("${compose[@]}" ps --status running -q worker)" ]] || { echo 'Worker not running' >&2; exit 1; }
# Let a final host sample close any outage interval before stopping the probe.
sleep "$sample_interval"
if [[ "$current_tag $current_ref" != "$tag $ref" ]]; then
  previous_tag="$current_tag" previous_ref="$current_ref"
fi
printf '%s %s\n%s %s\n' "$tag" "$ref" "$previous_tag" "$previous_ref" > "$state.tmp"
mv -f -- "$state.tmp" "$state"
rm -f -- "$pending"
"${compose[@]}" ps
