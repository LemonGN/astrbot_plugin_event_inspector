#!/usr/bin/env bash
# Run from a test checkout or pass the plugin directory as the first argument.
# Inputs are copied. The ephemeral container cannot reach live adapters or LLMs.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
source_dir="${1:-$here/..}"
docker_cmd=(docker)
if ! docker info >/dev/null 2>&1; then
    docker_cmd=(sudo -n docker)
fi
image="${2:-$("${docker_cmd[@]}" inspect --format='{{.Image}}' astrbot_2)}"
name=astrbot_plugin_event_inspector
test -f "$source_dir/hooks.py"
temp="$(mktemp -d)"
trap 'rm -rf "$temp"' EXIT
mkdir -p "$temp/$name"
cp "$source_dir"/*.py "$source_dir/metadata.yaml" "$temp/$name/"
cp -R "$source_dir/views" "$temp/$name/views"
cp "$here/snapshot_checks.py" "$temp/"
cp -R "$here/probe" "$temp/"
cp "$here/feature_driver.py" "$here/native_driver.py" "$here/native_checks.py" "$temp/"
"${docker_cmd[@]}" run --rm --network none --memory=768m --memory-swap=768m --pull never -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$temp:/lab" \
    -v "$temp/$name:/AstrBot/data/plugins/$name:ro" \
    -v "$temp/probe:/AstrBot/data/plugins/probe:ro" \
    "$image" python -u /lab/native_driver.py
if [[ -n "${INSPECTOR_TEST_DOCS:-}" ]]; then
    cp "$temp/native_examples.json" "$INSPECTOR_TEST_DOCS"
    cp "$temp/features.json" "$INSPECTOR_TEST_DOCS.features"
    cp "$temp/agents.json" "$INSPECTOR_TEST_DOCS.agents"
    cp "$temp/versions.json" "$INSPECTOR_TEST_DOCS.versions"
    cp "$temp/packed.json" "$INSPECTOR_TEST_DOCS.packed"
fi
python3 "$temp/native_checks.py"
