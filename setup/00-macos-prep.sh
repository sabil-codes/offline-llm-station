#!/usr/bin/env bash
# Prepare a Mac Studio to run models unattended: GPU memory limit, no sleep,
# auto-restart after power loss, Homebrew, Tailscale. Safe to re-run.
set -euo pipefail

say() { printf "\n\033[1;32m==> %s\033[0m\n" "$*"; }
[[ "$(uname -m)" == "arm64" ]] || { echo "Apple Silicon only"; exit 1; }

# ---- 1. Let the GPU use more of the 128 GB ----------------------------------
# macOS caps GPU-wired memory at ~75% (96 GB on 128 GB). Raise it to 116 GB,
# leaving ~12 GB for macOS + services. Lower WIRED_MB if the system gets sluggish.
WIRED_MB="${WIRED_MB:-118784}"
say "Raising GPU wired memory limit to ${WIRED_MB} MB (needs sudo)"
sudo sysctl iogpu.wired_limit_mb="$WIRED_MB"

# sysctl resets on reboot, so install a tiny LaunchDaemon that re-applies it at boot.
PLIST=/Library/LaunchDaemons/local.foreman.wiredlimit.plist
sudo tee "$PLIST" >/dev/null <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.foreman.wiredlimit</string>
  <key>ProgramArguments</key><array>
    <string>/usr/sbin/sysctl</string><string>iogpu.wired_limit_mb=${WIRED_MB}</string>
  </array>
  <key>RunAtLoad</key><true/>
</dict></plist>
EOF
sudo chown root:wheel "$PLIST"
sudo launchctl bootout system "$PLIST" 2>/dev/null || true
sudo launchctl bootstrap system "$PLIST"

# ---- 2. Never sleep, come back after a power cut ----------------------------
say "Power settings: no system sleep, restart after power failure, wake on network"
sudo pmset -a sleep 0 disksleep 0 autorestart 1 womp 1 powernap 0
sudo pmset -a displaysleep 10   # the screen can sleep; the machine must not

# ---- 3. Homebrew -------------------------------------------------------------
if ! command -v brew >/dev/null; then
  say "Installing Homebrew"
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  eval "$(/opt/homebrew/bin/brew shellenv)"
fi

# ---- 4. Tailscale (private network to reach the Mac from your phone) --------
# The formula runs tailscaled as a system daemon, so it's up before anyone logs in.
say "Installing Tailscale"
brew install tailscale
sudo brew services start tailscale
if ! tailscale status >/dev/null 2>&1; then
  echo "Log this Mac into your tailnet (opens a URL):"
  sudo tailscale up --ssh     # --ssh lets you `ssh` in from your phone/laptop over the tailnet
fi

say "Done. Two manual steps remain (System Settings):"
cat <<'EOF'
  1. Users & Groups > Automatically log in as: <you>
     (services run as LaunchAgents in your session, so after a power cut the Mac
      must log in by itself. Requires FileVault off. If you keep FileVault on,
      you'll need to unlock once after each reboot, e.g. via screen sharing.)
  2. General > Sharing > Remote Login: on (backup to Tailscale SSH).
  Install the Tailscale app on your phone and sign in with the same account.
EOF
