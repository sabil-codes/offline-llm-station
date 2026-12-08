#!/usr/bin/env bash
# Check every layer is up: GPU limit, oMLX, llama-server, gateway, Foreman, Tailscale.
set -uo pipefail
source "$HOME/.config/foreman/env" 2>/dev/null || true
ok()  { printf "  \033[32mok\033[0m   %s\n" "$*"; }
bad() { printf "  \033[31mFAIL\033[0m %s\n" "$*"; }
check() { local name=$1 url=$2; shift 2; if curl -fsS -m 5 "$@" "$url" >/dev/null; then ok "$name ($url)"; else bad "$name ($url)"; fi; }

echo "GPU wired limit: $(sysctl -n iogpu.wired_limit_mb 2>/dev/null || echo '?') MB"
echo "Memory pressure: $(memory_pressure 2>/dev/null | tail -1)"
check "oMLX"          http://127.0.0.1:8000/v1/models
check "llama-server"  http://127.0.0.1:8080/health
check "LiteLLM"       http://127.0.0.1:4000/v1/models -H "Authorization: Bearer ${LITELLM_MASTER_KEY:-}"
check "Foreman API"   http://127.0.0.1:7777/healthz
launchctl list | grep -q local.foreman.foreman-daemon && ok "Foreman daemon loaded" || bad "Foreman daemon not loaded"
tailscale status >/dev/null 2>&1 && ok "Tailscale up: $(tailscale ip -4 2>/dev/null)" || bad "Tailscale down"

echo; echo "Models the gateway exposes:"
curl -fsS -m 5 http://127.0.0.1:4000/v1/models -H "Authorization: Bearer ${LITELLM_MASTER_KEY:-}" | jq -r '.data[].id' 2>/dev/null | sed 's/^/  /'
echo; echo "Models oMLX has on disk:"
curl -fsS -m 5 http://127.0.0.1:8000/v1/models | jq -r '.data[].id' 2>/dev/null | sed 's/^/  /'
