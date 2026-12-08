#!/usr/bin/env bash
# Download the models of a profile from config/models.yaml.
#   setup/20-download-models.sh default          # worker + planner (~95 GB download)
#   setup/20-download-models.sh --list           # show profiles and sizes
#   setup/20-download-models.sh --check default  # only check the repo ids exist
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec uv run --quiet --with pyyaml --with httpx python "$ROOT/scripts/models.py" "$@"
