#!/usr/bin/env bash
# Run a command with ~/.config/foreman/env loaded and Homebrew/uv on PATH (launchd has a bare env).
set -euo pipefail
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:$PATH"
ENV_FILE="${FOREMAN_ENV_FILE:-$HOME/.config/foreman/env}"
if [[ -f "$ENV_FILE" ]]; then set -a; source "$ENV_FILE"; set +a; fi
exec "$@"
