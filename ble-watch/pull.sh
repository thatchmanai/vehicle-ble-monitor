#!/bin/bash
# Central pull for the BLE presence watch. Copies per-listener JSONL
# rollups from each reachable listener into ~/workspace/ble-watch/data/
# (one folder per listener). Host comes over the SSH lane; Mac 2/Mac 3 logs
# arrive when those Macs are reachable and get staged the same way
# (manual copy for now — their files land in data/<listener>/ too).
#
# Only today's and yesterday's day files are copied (listener dates,
# America/New_York). The old full-history glob copy grew to ~400 MB for
# nano-c6 and repeatedly stalled the hourly pull (Dec 14, 15, 21, 2026).
# Older day files are already in the central store; merge.py dedupes by
# content hash, so re-copying the two live days is enough to stay current.
# Safe to re-run: scp overwrites with the listener's current day file;
# day files are append-only on the listener side.
set -u
DATA="$HOME/workspace/ble-watch/data"
mkdir -p "$DATA/host" "$DATA/nano-c6"
TODAY="$(TZ=America/New_York date +%F)"
YDAY="$(TZ=America/New_York date -d 'yesterday' +%F)"

pull_listener() {
  # $1 = listener name, $2 = fallback message when nothing lands
  local listener="$1" fallback="$2" landed=0 d
  for d in "$TODAY" "$YDAY"; do
    if "$HOME/workspace/scripts/hostscp.sh" "user@<host-tailscale-ip>:blewatch/logs/${listener}-${d}.jsonl" "$DATA/$listener/" 2>/dev/null; then
      landed=1
    fi
  done
  if [ "$landed" -eq 1 ]; then
    echo "$listener: pulled"
  else
    echo "$listener: $fallback"
  fi
}

pull_listener "host" "unreachable"
pull_listener "nano-c6" "no data yet"
ls -la "$DATA/host" "$DATA/nano-c6" 2>/dev/null | grep -v '^total\|^d'
