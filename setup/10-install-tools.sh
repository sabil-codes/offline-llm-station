#!/usr/bin/env bash
# Install runtimes (oMLX, llama.cpp), the gateway (LiteLLM), harnesses (OpenCode,
# Aider, optionally Claude Code) and Foreman. Creates ~/.config/foreman/env with secrets.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
say() { printf "\n\033[1;32m==> %s\033[0m\n" "$*"; }

say "CLI basics"
brew install git gh tmux jq node uv llama.cpp

say "oMLX (MLX server: OpenAI + Anthropic APIs, SSD-backed prompt cache, multi-model)"
brew tap jundot/omlx https://github.com/jundot/omlx
brew install jundot/omlx/omlx || brew upgrade jundot/omlx/omlx || true

say "LiteLLM gateway + Hugging Face CLI"
uv tool install --force 'litellm[proxy]'
uv tool install --force 'huggingface_hub[cli]'

say "Coding harnesses"
npm install -g opencode-ai@latest
uv tool install --force aider-chat || echo "aider install failed (optional, skipping)"
if [[ "${WITH_CLAUDE_CODE:-1}" == "1" ]]; then
  npm install -g @anthropic-ai/claude-code@latest
fi

say "Foreman (the orchestrator)"
uv tool install --force --editable "$ROOT/foreman"

say "Configs"
mkdir -p ~/.config/opencode ~/.config/foreman ~/models ~/models-gguf ~/foreman/logs
if [[ ! -f ~/.config/opencode/opencode.json ]]; then
  cp "$ROOT/config/opencode.json" ~/.config/opencode/opencode.json
else
  echo "~/.config/opencode/opencode.json exists; merge $ROOT/config/opencode.json by hand"
fi

ENV=~/.config/foreman/env
if [[ ! -f "$ENV" ]]; then
  cat > "$ENV" <<EOF
# Secrets for Foreman and the gateway. chmod 600. Never commit this file.
FOREMAN_CONFIG=$ROOT/config/foreman.yaml
LITELLM_MASTER_KEY=sk-local-$(openssl rand -hex 16)
OMLX_API_KEY=local
FOREMAN_TOKEN=$(openssl rand -hex 16)
# Pick a long random topic, install the ntfy app on your phone and subscribe to it.
NTFY_TOPIC=foreman-$(openssl rand -hex 8)
# Optional: Claude as planner/reviewer through the gateway
ANTHROPIC_API_KEY=
# Optional: Telegram bot (talk to @BotFather, then get your chat id)
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
EOF
  chmod 600 "$ENV"
  echo "Wrote $ENV"
fi
grep -E '^(NTFY_TOPIC|FOREMAN_TOKEN)=' "$ENV"
say "Next: setup/20-download-models.sh default"
