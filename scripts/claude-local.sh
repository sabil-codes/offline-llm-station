#!/usr/bin/env bash
# Start Claude Code against your LOCAL models through the gateway.
#   scripts/claude-local.sh                  # interactive, model local-worker
#   MODEL=local-planner scripts/claude-local.sh -p "explain this repo"
# Claude Code's housekeeping calls ("haiku") are routed to the local worker by litellm.yaml,
# and nonessential traffic is off, so nothing leaves the Mac.
# Note: Claude Code sends ~25K tokens of tool definitions on the first turn. On an M1 Ultra
# that first prefill takes a while; later turns hit the prompt cache and are fast.
set -euo pipefail
source "$HOME/.config/foreman/env"
GATEWAY="${GATEWAY:-http://127.0.0.1:4000}"   # from a laptop: https://<mac>.<tailnet>.ts.net:8443
export ANTHROPIC_BASE_URL="$GATEWAY"
export ANTHROPIC_AUTH_TOKEN="$LITELLM_MASTER_KEY"
export ANTHROPIC_MODEL="${MODEL:-local-worker}"
export ANTHROPIC_DEFAULT_HAIKU_MODEL="${FAST_MODEL:-local-worker}"
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
unset ANTHROPIC_API_KEY
exec claude "$@"
