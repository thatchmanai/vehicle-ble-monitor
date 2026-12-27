#!/usr/bin/env python3
"""Merge the per-listener BLE watch logs into one central repository
file: ~/workspace/ble-watch/data/combined.jsonl (every record already
carries its listener tag; duplicates from repeated pulls are dropped
by content hash). Prints a one-line-per-listener summary."""
import glob
import hashlib
import json
import os

DATA = os.path.expanduser("~/workspace/ble-watch/data")


def main():
    seen = set()
    records = []
    for path in sorted(glob.glob(os.path.join(DATA, "*", "*.jsonl"))):
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                h = hashlib.sha256(line.encode()).hexdigest()
                if h in seen:
                    continue
                seen.add(h)
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    records.sort(key=lambda r: (r.get("ts", ""), r.get("listener", "")))
    out = os.path.join(DATA, "combined.jsonl")
    with open(out, "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    by_listener = {}
    for r in records:
        if r.get("kind") != "minute":
            continue
        agg = by_listener.setdefault(
            r["listener"], {"minutes": 0, "devices": set(), "latest": ""})
        agg["minutes"] += 1
        agg["latest"] = max(agg["latest"], r["ts"])
        for d in r["devices"]:
            agg["devices"].add((r["listener"], d["key"]))
    print(f"combined: {len(records)} records -> {out}")
    for listener, agg in sorted(by_listener.items()):
        print(f"  {listener}: {agg['minutes']} minutes, "
              f"{len(agg['devices'])} distinct devices, "
              f"latest {agg['latest']}")


if __name__ == "__main__":
    main()
