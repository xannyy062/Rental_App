#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "Usage: $0 CHECKED_IMAGE_TAR BASELINE_IMAGE" >&2
    exit 2
fi
artifact=$1
baseline=$2
version=0.77.0
checksum=c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6
[[ -r "$artifact" ]]
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
archive="$work/trivy.tar.gz"
curl --fail --silent --show-error --location --retry 3 \
    "https://github.com/aquasecurity/trivy/releases/download/v$version/trivy_${version}_Linux-64bit.tar.gz" \
    --output "$archive"
printf '%s  %s\n' "$checksum" "$archive" | sha256sum --check -
tar -xzf "$archive" -C "$work" trivy
scanner="$work/trivy"
"$scanner" --version
export TRIVY_CACHE_DIR="${TRIVY_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/trivy}"
docker save -o "$work/baseline.tar" "$baseline"
scan() {
    "$scanner" image --scanners vuln --severity HIGH,CRITICAL "$@"
}
scan --input "$work/baseline.tar" --ignorefile /dev/null --exit-code 0 \
    --format json --output "$work/baseline.json"
scan --input "$artifact" --skip-db-update --ignorefile /dev/null --exit-code 0 \
    --format json --output "$work/candidate.json"
count() {
    jq -r --arg severity "$1" \
        '[.Results[]?.Vulnerabilities[]? | select(.Severity == $severity)] | length' "$2"
}
{
    printf '\nTrivy %s (HIGH / CRITICAL, raw findings)\n\n' "$version"
    printf '| Image | HIGH | CRITICAL |\n| --- | ---: | ---: |\n'
    for name in baseline candidate; do
        printf '| %s | %s | %s |\n' "$name" \
            "$(count HIGH "$work/$name.json")" "$(count CRITICAL "$work/$name.json")"
    done
} | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
scan --input "$artifact" --skip-db-update --ignorefile /dev/null --exit-code 1
