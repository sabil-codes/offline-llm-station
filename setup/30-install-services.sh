#!/usr/bin/env bash
# Install launchd services so everything starts at login and restarts if it crashes:
#   omlx (:8000)  llama-server (:8080, optional)  litellm (:4000)
#   foreman daemon  foreman api (:7777)  foreman telegram (optional)
# Then publish the phone UI and the gateway to your tailnet with `tailscale serve`.
#   setup/30-install-services.sh            install/refresh all
#   setup/30-install-services.sh uninstall  remove them
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
AGENTS=~/Library/LaunchAgents
LOGS=~/foreman/logs
WRAP="$ROOT/scripts/with-env.sh"
UID_=$(id -u)
mkdir -p "$AGENTS" "$LOGS"
chmod +x "$ROOT"/scripts/*.sh "$ROOT"/setup/*.sh

# GGUF model for llama-server (leave empty to skip the service)
GGUF="${GGUF:-$(ls ~/models-gguf/*/*.gguf 2>/dev/null | grep -v -- '-0000[2-9]-' | head -1 || true)}"

services=(omlx litellm foreman-daemon foreman-api)
[[ -n "$GGUF" ]] && services+=(llama-server)
grep -q '^TELEGRAM_BOT_TOKEN=.\+' ~/.config/foreman/env 2>/dev/null && services+=(foreman-telegram)

cmd_for() {
  case "$1" in
    omlx)          echo "omlx serve --model-dir $HOME/models --host 127.0.0.1 --port 8000 --paged-ssd-cache-dir $HOME/.omlx/cache" ;;
    llama-server)  echo "llama-server -m $GGUF --host 127.0.0.1 --port 8080 -ngl 999 -c 131072 --jinja -fa on --parallel 2 --cache-reuse 256 --cache-type-k q8_0 --cache-type-v q8_0 --alias qwen3-coder-next" ;;
    litellm)       echo "litellm --config $ROOT/config/litellm.yaml --host 127.0.0.1 --port 4000" ;;
    foreman-daemon)   echo "foreman daemon" ;;
    foreman-api)      echo "foreman serve" ;;
    foreman-telegram) echo "foreman telegram" ;;
  esac
}

plist() {  # name, command...
  local name=$1; shift
  local args=""
  for a in "$WRAP" "$@"; do args+="    <string>${a}</string>"$'\n'; done
  cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.foreman.${name}</string>
  <key>ProgramArguments</key><array>
${args}  </array>
  <key>WorkingDirectory</key><string>${HOME}</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>${LOGS}/${name}.log</string>
  <key>StandardErrorPath</key><string>${LOGS}/${name}.log</string>
</dict></plist>
EOF
}

if [[ "${1:-}" == "uninstall" ]]; then
  for f in "$AGENTS"/local.foreman.*.plist; do
    [[ -e "$f" ]] || continue
    launchctl bootout "gui/$UID_" "$f" 2>/dev/null || true; rm -f "$f"; echo "removed $f"
  done
  exit 0
fi

for s in "${services[@]}"; do
  f="$AGENTS/local.foreman.$s.plist"
  # shellcheck disable=SC2046
  plist "$s" $(cmd_for "$s") > "$f"
  launchctl bootout "gui/$UID_" "$f" 2>/dev/null || true
  launchctl bootstrap "gui/$UID_" "$f"
  echo "started $s  (log: $LOGS/$s.log)"
done

# Tailnet-only HTTPS. Nothing listens on a public interface.
if command -v tailscale >/dev/null && tailscale status >/dev/null 2>&1; then
  tailscale serve --bg --https=443  http://127.0.0.1:7777   # phone UI + API
  tailscale serve --bg --https=8443 http://127.0.0.1:4000   # model gateway (for your laptop / Claude Code)
  HOST=$(tailscale status --json | jq -r '.Self.DNSName' | sed 's/\.$//')
  TOKEN=$(grep '^FOREMAN_TOKEN=' ~/.config/foreman/env | cut -d= -f2)
  echo
  echo "Phone UI (open once, then Add to Home Screen):  https://$HOST/?t=$TOKEN"
  echo "Gateway for other machines:                     https://$HOST:8443/v1"
fi
echo "Run scripts/doctor.sh to check everything is answering."
