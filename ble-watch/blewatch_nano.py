#!/usr/bin/env python3
"""BLE presence collector — NanoC6 ESPHome proxy subscription.

Connects to the proxy's ESPHome API and subscribes to its raw BLE
advertisement stream (the proxy hears everything in its area; this
logs it without consuming any of its 3 connection slots). Writes
the same per-minute JSONL rollups as blewatch_scan.py, with
listener=nano-c6 and real MAC keys. Reconnects forever — the proxy
may be unplugged or moved; absence is not an error.

Env: BLEWATCH_HOME, NANO_HOST (required — no default; the
LaunchAgent supplies it via the plist's EnvironmentVariables).
"""
import asyncio
import json
import os
from datetime import datetime, timezone

HOME = os.environ.get("BLEWATCH_HOME", os.path.expanduser("~/blewatch"))
HOST = os.environ.get("NANO_HOST")
LISTENER = "nano-c6"
LOGDIR = os.path.join(HOME, "logs")
os.makedirs(LOGDIR, exist_ok=True)


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def mac_str(addr_int):
    h = f"{addr_int:012x}"
    return ":".join(h[i:i + 2] for i in range(0, 12, 2)).upper()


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


def parse_ad_structures(data):
    """Parse raw BLE advertisement AD structures.

    Returns (name, service_uuids, mfr_ids, svc_data_uuids). 16-bit
    UUIDs are expanded to the Bluetooth base UUID form so records
    match the bleak-based collector's format.
    """
    name = None
    services, mfr_ids, svc_data = [], [], []
    i = 0
    while i + 1 < len(data):
        ln = data[i]
        if ln == 0:
            break
        if i + 1 + ln > len(data):
            # The length byte claims more bytes than remain:
            # malformed or truncated structure — reject it and
            # stop; never parse a partial structure.
            break
        typ = data[i + 1]
        val = data[i + 2:i + 1 + ln]
        if typ in (0x08, 0x09) and val:
            try:
                name = val.decode("utf-8", "replace")
            except Exception:
                pass
        elif typ in (0x02, 0x03):
            for j in range(0, len(val) - 1, 2):
                u = val[j] | (val[j + 1] << 8)
                services.append(f"0000{u:04x}-0000-1000-8000-00805f9b34fb")
        elif typ in (0x06, 0x07):
            for j in range(0, len(val) - 15, 16):
                b = val[j:j + 16][::-1]
                services.append(
                    f"{b[0:4].hex()}-{b[4:6].hex()}-{b[6:8].hex()}-"
                    f"{b[8:10].hex()}-{b[10:16].hex()}")
        elif typ == 0xFF and len(val) >= 2:
            mfr_ids.append(str(val[0] | (val[1] << 8)))
        elif typ == 0x16 and len(val) >= 2:
            u = val[0] | (val[1] << 8)
            svc_data.append(f"0000{u:04x}-0000-1000-8000-00805f9b34fb")
        elif typ == 0x21 and len(val) >= 16:
            b = val[0:16][::-1]
            svc_data.append(
                f"{b[0:4].hex()}-{b[4:6].hex()}-{b[6:8].hex()}-"
                f"{b[8:10].hex()}-{b[10:16].hex()}")
        i += 1 + ln
    return name, services, mfr_ids, svc_data


async def run_once(rollup):
    from aioesphomeapi import APIClient

    client = APIClient(HOST, 6053, None)
    await client.connect(login=True)
    header = {"ts": now_iso(), "listener": LISTENER, "kind": "header",
              "identity_scheme": "mac", "source": "blewatch_nano"}
    path = os.path.join(
        LOGDIR, f"{LISTENER}-{datetime.now().strftime('%Y-%m-%d')}.jsonl")
    with open(path, "a") as f:
        f.write(json.dumps(header) + "\n")

    last_adv = [asyncio.get_running_loop().time()]

    def cb(batch):
        # subscribe_bluetooth_le_raw_advertisements delivers batches:
        # the parsed subscription (flags=0) never starts this
        # firmware's on-demand scanner, the raw one does.
        if batch.advertisements:
            last_adv[0] = asyncio.get_running_loop().time()
        for adv in batch.advertisements:
            name, services, mfr_ids, svc_data = parse_ad_structures(adv.data)
            rollup.add(mac_str(adv.address), name, adv.rssi,
                       services, mfr_ids, svc_data)

    unsub = client.subscribe_bluetooth_le_raw_advertisements(cb)
    try:
        while True:
            await asyncio.sleep(60)
            rollup.flush()
            # Liveness watchdog: the API connection can die silently
            # (half-open — e.g. when another client session displaces
            # this one, as the BM200 poll attempts did on Nov 29).
            # A healthy proxy in this house delivers ads constantly;
            # 3 silent minutes means the stream is dead — reconnect.
            if asyncio.get_running_loop().time() - last_adv[0] > 180:
                raise ConnectionError("advertisement stream starved")
    finally:
        try:
            unsub()
        except Exception:
            pass
        try:
            await client.disconnect()
        except Exception:
            pass


async def main():
    if not HOST:
        raise SystemExit(
            "NANO_HOST is not set: the ESPHome proxy host must be "
            "supplied via the NANO_HOST environment variable (the "
            "com.vehiclewatch.blewatch-nano LaunchAgent sets it in the "
            "plist's EnvironmentVariables).")
    rollup = Rollup()
    while True:
        try:
            await run_once(rollup)
        except Exception:
            # Proxy offline / moved / rebooting. Keep what we have and
            # retry quietly; the flush loop resumes on reconnect.
            rollup.flush()
            await asyncio.sleep(30)


if __name__ == "__main__":
    asyncio.run(main())
