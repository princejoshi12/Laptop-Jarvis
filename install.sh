#!/bin/zsh
# Installs Jarvis into a venv and (optionally) registers it as a LaunchAgent that starts at login.
set -e
cd "$(dirname "$0")"
PROJECT="$(pwd)"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -e .
mkdir -p ~/.jarvis/logs
echo "Installed. Try:  .venv/bin/jarvis check"
if [[ "$1" == "--launchd" ]]; then
  PLIST=~/Library/LaunchAgents/ai.jarvis.daemon.plist
  sed -e "s#__PROJECT__#$PROJECT#g" -e "s#__HOME__#$HOME#g" launchd/ai.jarvis.daemon.plist > "$PLIST"
  launchctl bootout gui/$(id -u)/ai.jarvis.daemon 2>/dev/null || true
  launchctl bootstrap gui/$(id -u) "$PLIST"
  echo "LaunchAgent loaded: tail -f ~/.jarvis/logs/jarvis.log"
fi
