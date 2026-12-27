"""Unified watch lane: Host-direct BLE poll (venv314 interpreter).

Usage: poll_direct.py <vehicle-slug>
Prints ONE JSON object: {"ok": true, "method": "uuid"|"name-scan",
"latest": {...}} or {"ok": false, "error": ...}.

BS400 vehicles poll by host_uuid (name-scan fallback). BM6 vehicles
poll by advertised name: the BM200 advertises as "BM6" (proven
Dec 2, 2026 — the earlier "no name / direct unsupported" verdict was
a wrong-name hunt for "BM200"). When the Device Information System
ID (2A23) is readable it must match the registered BLE MAC
(EUI-64 form), so a same-named neighbour's BM6 is never polled as
this car. Standing rule (Dec 2, 2026): when the Nano lane
can't reach a car, the Host-direct lane is always tried next.

Read-only: single encrypted D15507 write, and only after the GATT
gate passes (FFF3/FFF4 inside service FFF0, FFF4 CCCD present).
"""
import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
# Repo layout only: the standalone drivers live in ../drivers there;
# in the deployed layout bs400.py sits in HERE.parent itself.
sys.path.insert(0, str(HERE.parent / "drivers"))

import bs400
import parsers
from bs400 import CMD_REAL

SYSID_UUID = "00002a23-0000-1000-8000-00805f9b34fb"


def load_vehicle(slug: str) -> dict:
    reg = json.loads((HERE / "vehicles.json").read_text())
    for v in reg["vehicles"]:
        if v["slug"] == slug:
            return v
    raise SystemExit(f"unknown vehicle slug: {slug}")


async def poll_by_uuid(vehicle: dict) -> dict:
    from bleak import BleakClient
    raw = bytearray()
    async with BleakClient(vehicle["host_uuid"], timeout=30.0) as client:
        # GATT gate: FFF3/FFF4 must belong to the FFF0 service and
        # FFF4 must expose its CCCD before anything is written.
        gate = bs400.find_leagend_chars(client)
        if gate is None:
            return {"ok": False, "error": "not_a_leagend_device"}
        write_char, notify_char = gate

        def cb(_ch, data: bytearray):
            raw.extend(data)

        await client.start_notify(notify_char, cb)
        await asyncio.sleep(0.3)
        await client.write_gatt_char(
            write_char,
            parsers.encrypt_command(
                parsers.key_for(vehicle["key_last_byte"]), CMD_REAL),
            response=True)
        await asyncio.sleep(4.0)
        try:
            await client.stop_notify(notify_char)
        except Exception:  # noqa: BLE001, S110 - frames already collected
            pass
    key = parsers.key_for(vehicle["key_last_byte"])
    latest = parsers.decode_bs400_stream(key, bytes(raw))
    if latest is None:
        return {"ok": False, "error": "no_frames"}
    return {"ok": True, "latest": latest, "method": "uuid"}


def _expected_system_id(ble_mac: str) -> bytes:
    """IEEE 11073 System ID for a BLE MAC: the MAC byte-reversed with
    00 00 inserted after the third byte (EUI-64 form). Verified
    against the BS400: MAC AA:BB:CC:DD:EE:01 -> 01eedd0000ccbbaa."""
    m = bytes.fromhex(ble_mac.replace(":", ""))
    return bytes([m[5], m[4], m[3], 0, 0, m[2], m[1], m[0]])


async def poll_bm6_by_name(vehicle: dict) -> dict:
    from bleak import BleakClient, BleakScanner
    name = vehicle.get("advertised_name")
    if not name:
        return {"ok": False, "error": "no_advertised_name"}
    dev = await BleakScanner.find_device_by_name(name, timeout=30.0)
    if dev is None:
        return {"ok": False, "error": "not_found_in_scan"}
    key = parsers.key_for(vehicle["key_last_byte"])
    raw = bytearray()
    async with BleakClient(dev, timeout=25.0) as client:
        # GATT gate: FFF3/FFF4 must belong to the FFF0 service and
        # FFF4 must expose its CCCD before anything is written.
        gate = bs400.find_leagend_chars(client)
        if gate is None:
            return {"ok": False, "error": "not_a_leagend_device"}
        write_char, notify_char = gate
        # The System ID lives in the Device Information service, not
        # FFF0 — look it up across all services separately.
        sysid_char = None
        for s in client.services:
            for c in s.characteristics:
                if str(c.uuid).lower() == SYSID_UUID.lower():
                    sysid_char = c
        if sysid_char is not None:
            try:
                val = bytes(await client.read_gatt_char(sysid_char))
                expected = _expected_system_id(vehicle["ble_mac"])
                plain = bytes.fromhex(
                    vehicle["ble_mac"].replace(":", ""))[::-1]
                if val and val not in (expected, plain):
                    return {"ok": False, "error": "wrong_device_system_id"}
            except Exception:  # noqa: BLE001 - unreadable ID: the FFF gate
                pass          # plus a key-decoded frame still required

        def cb(_ch, data: bytearray):
            raw.extend(data)

        await client.start_notify(notify_char, cb)
        await asyncio.sleep(0.3)
        await client.write_gatt_char(
            write_char, parsers.encrypt_command(key), response=True)
        await asyncio.sleep(6.0)
        try:
            await client.stop_notify(notify_char)
        except Exception:  # noqa: BLE001, S110 - frames already collected
            pass
    latest = parsers.decode_bm6_stream(key, bytes(raw))
    if latest is None:
        return {"ok": False, "error": "no_frames"}
    return {"ok": True, "latest": latest, "method": "name-scan"}


async def run_poll(vehicle: dict) -> dict:
    if vehicle["device_type"] == "bm6":
        try:
            return await poll_bm6_by_name(vehicle)
        except Exception as e:  # noqa: BLE001 - record as JSON error
            return {"ok": False, "error": "session_failed",
                    "detail": str(e)}
    if vehicle["device_type"] != "bs400" or not vehicle.get("host_uuid"):
        return {"ok": False, "error": "direct_unsupported_for_device"}
    try:
        out = await poll_by_uuid(vehicle)
        if out.get("ok"):
            return out
        primary_error = out.get("error", "uuid_failed")
    except Exception as e:  # noqa: BLE001 - record as JSON error
        primary_error = f"uuid_exception: {e}"
    try:
        out = await bs400.poll(vehicle["advertised_name"], 45.0, 4.0)
    except Exception as e:  # noqa: BLE001 - record as JSON error
        return {"ok": False, "error": "session_failed", "detail": str(e),
                "primary_error": primary_error}
    if out.get("ok") and out.get("latest"):
        return {"ok": True, "latest": out["latest"], "method": "name-scan",
                "primary_error": primary_error}
    return {"ok": False, "error": out.get("error", "no_frames"),
            "primary_error": primary_error}


def main() -> int:
    vehicle = load_vehicle(sys.argv[1])
    out = asyncio.run(run_poll(vehicle))
    print(json.dumps(out))
    return 0 if out.get("ok") else 3


if __name__ == "__main__":
    sys.exit(main())
