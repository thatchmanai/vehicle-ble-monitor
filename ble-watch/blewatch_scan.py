#!/usr/bin/env python3
"""BLE presence collector — local radio (Mac or Linux), via bleak.

Continuously scans and writes one JSONL rollup line per minute to
$BLEWATCH_HOME/logs/<listener>-<YYYY-MM-DD>.jsonl (default home:
~/blewatch). Each line lists every device heard that minute with its
best RSSI and advertisement count. Raw packets are never stored.

Identity: on macOS the key is the CoreBluetooth UUID (stable per
device per host for most IoT gear; phones rotate). On Linux the key
is the real MAC. The header line records which scheme applies.

Env: BLEWATCH_LISTENER (e.g. host, mac2, mac3), BLEWATCH_HOME.
"""
import asyncio
import json
import os
import socket
import sys
from datetime import datetime, timezone

HOME = os.environ.get("BLEWATCH_HOME", os.path.expanduser("~/blewatch"))
LISTENER = os.environ.get("BLEWATCH_LISTENER", socket.gethostname().split(".")[0].lower())
LOGDIR = os.path.join(HOME, "logs")
os.makedirs(LOGDIR, exist_ok=True)


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Rollup:
    def __init__(self):
        self.devs = {}

    def add(self, key, name, rssi, services, mfr_ids, svc_uuids):
        d = self.devs.get(key)
        if d is None:
            d = self.devs[key] = {
                "key": key, "name": name, "rssi_max": rssi, "count": 0,
                "services": set(), "mfr": set(), "svc_data": set(),
            }
        d["count"] += 1
        if rssi is not None and (d["rssi_max"] is None or rssi > d["rssi_max"]):
            d["rssi_max"] = rssi
        if name:
            d["name"] = name
        d["services"].update(services or [])
        d["mfr"].update(mfr_ids or [])
        d["svc_data"].update(svc_uuids or [])

    def flush(self):
        if not self.devs:
            return
        rec = {"ts": now_iso(), "listener": LISTENER, "kind": "minute",
               "devices": []}
        for d in self.devs.values():
            rec["devices"].append({
                "key": d["key"], "name": d["name"], "rssi_max": d["rssi_max"],
                "count": d["count"], "services": sorted(d["services"]),
                "mfr": sorted(d["mfr"]), "svc_data": sorted(d["svc_data"]),
            })
        path = os.path.join(
            LOGDIR, f"{LISTENER}-{datetime.now().strftime('%Y-%m-%d')}.jsonl")
        with open(path, "a") as f:
            f.write(json.dumps(rec) + "\n")
        self.devs = {}


async def main():
    from bleak import BleakScanner

    rollup = Rollup()
    scheme = "corebluetooth-uuid" if sys.platform == "darwin" else "mac"
    header = {"ts": now_iso(), "listener": LISTENER, "kind": "header",
              "identity_scheme": scheme, "source": "blewatch_scan"}
    path = os.path.join(
        LOGDIR, f"{LISTENER}-{datetime.now().strftime('%Y-%m-%d')}.jsonl")
    with open(path, "a") as f:
        f.write(json.dumps(header) + "\n")

    def cb(device, adv):
        mfr_ids = [str(k) for k in (adv.manufacturer_data or {}).keys()]
        svc_data = [str(k) for k in (adv.service_data or {}).keys()]
        rollup.add(device.address, adv.local_name or device.name,
                   adv.rssi, adv.service_uuids, mfr_ids, svc_data)

    scanner = BleakScanner(detection_callback=cb)
    await scanner.start()
    try:
        while True:
            await asyncio.sleep(60)
            rollup.flush()
    finally:
        try:
            await scanner.stop()
        except Exception:  # noqa: BLE001, S110 - teardown must not mask
            pass


if __name__ == "__main__":
    asyncio.run(main())
