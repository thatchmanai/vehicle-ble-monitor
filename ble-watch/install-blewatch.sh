#!/bin/sh
# BLE presence-watch install for a Mac (Mac 2/Mac 3 pattern) — run by the
# operator in Terminal. Mirrors the proven bleprobe stack:
# uv-managed CPython 3.14 + bleak 3.1.0 in a self-contained venv.
# Usage: sh install-blewatch.sh <listener>     e.g.  sh install-blewatch.sh mac2
# Idempotent. Installs a LaunchAgent (com.vehiclewatch.blewatch-<listener>)
# that runs the collector at login and keeps it alive. Uninstall:
#   launchctl bootout gui/501/com.vehiclewatch.blewatch-<listener>
#   rm ~/Library/LaunchAgents/com.vehiclewatch.blewatch-<listener>.plist
set -e
LISTENER="${1:?usage: install-blewatch.sh <listener>}"
STAGE="$HOME/Documents/staging/blewatch"
DEST="$HOME/blewatch"
mkdir -p "$DEST/logs" "$HOME/Library/LaunchAgents"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "== Installing uv (official astral.sh installer, user-level) =="
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
if [ ! -x "$DEST/.venv/bin/python" ]; then
  echo "== Creating Python 3.14 venv and installing bleak =="
  uv venv --python 3.14 "$DEST/.venv"
  uv pip install --python "$DEST/.venv/bin/python" "bleak==3.1.0"
fi
cp "$STAGE/blewatch_scan.py" "$DEST/blewatch_scan.py"
sed -e "s/__LISTENER__/$LISTENER/g" -e "s|__HOME__|$HOME|g" \
  "$STAGE/com.vehiclewatch.blewatch-mac.plist.tmpl" \
  > "$HOME/Library/LaunchAgents/com.vehiclewatch.blewatch-$LISTENER.plist"
echo "== Foreground test, 75 seconds =="
echo "   If a Bluetooth permission prompt appears, click Allow."
BLEWATCH_LISTENER="$LISTENER" BLEWATCH_HOME="$DEST" \
  "$DEST/.venv/bin/python" "$DEST/blewatch_scan.py" &
TESTPID=$!
sleep 75
kill $TESTPID 2>/dev/null || true
ls -la "$DEST/logs/" || true
echo "== Installing LaunchAgent =="
launchctl bootout "gui/501/com.vehiclewatch.blewatch-$LISTENER" 2>/dev/null || true
launchctl bootstrap gui/501 "$HOME/Library/LaunchAgents/com.vehiclewatch.blewatch-$LISTENER.plist"
sleep 2
launchctl print "gui/501/com.vehiclewatch.blewatch-$LISTENER" | grep -E "state|pid" | head -3 || true
echo "== DONE == Listener '$LISTENER' is logging to $DEST/logs/"
