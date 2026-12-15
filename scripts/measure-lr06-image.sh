#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    echo "Usage: $0 CHECKED_IMAGE" >&2
    exit 2
fi
candidate=$1
baseline_ref=61d7e3b9ff6f6e35683a60280a3fe732e36c43ca
baseline=rental-app:lr06b-baseline
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/before" "$work/after"
git archive "$baseline_ref" .dockerignore Dockerfile .python-version LICENSE pyproject.toml uv.lock src |
    tar -xf - -C "$work/before"
cp .dockerignore Dockerfile .python-version LICENSE pyproject.toml uv.lock alembic.ini "$work/after/"
cp -r src migrations third_party "$work/after/"

# Seed comparable dependency caches; never tag or publish either probe as a release.
docker build --tag "$baseline" "$work/before"
version="${candidate##*:}"
measure_edit() {
    local context=$1 probe=$2 started elapsed
    printf '\n# Local warm rebuild measurement (not published).\n' >> "$context/src/rental_app/__init__.py"
    started=$(date +%s%N)
    docker build --tag "$probe" --build-arg "APP_VERSION=$version" "$context" >&2
    elapsed=$(($(date +%s%N) - started))
    printf '%s' "$((elapsed / 1000000))"
}
before_ms=$(measure_edit "$work/before" rental-app:lr06b-warm-before)
after_ms=$(measure_edit "$work/after" rental-app:lr06b-warm-after)
measure_size() {
    docker save --output "$work/size.tar" "$1"
    python3 scripts/lr06-image-size.py "$work/size.tar"
}
before=$(measure_size "$baseline")
after=$(measure_size "$candidate")
percent=$(((before - after) * 10000 / before))
# Absolute limit protects against future growth; relative gate enforces the lab criterion.
max_bytes=155000000
{
    printf '\nImage measurements (Linux amd64, same Docker runner)\n\n'
    printf '| Result | Before | After |\n| --- | ---: | ---: |\n'
    printf '| Unpacked image (bytes) | %s | %s |\n' "$before" "$after"
    printf '| Warm rebuild after a code edit (ms) | %s | %s |\n' "$before_ms" "$after_ms"
    printf '\nReduction: %s.%02d%%; max allowed: %s bytes.\n' \
        "$((percent / 100))" "$((percent % 100))" "$max_bytes"
} | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
if ((after * 100 > before * 70 || after > max_bytes)); then
    echo "Image exceeds the size gate (at least 30% smaller and <= $max_bytes bytes)" >&2
    exit 1
fi
