"""Unified watch lane: poll via the NanoC6 ESPHome proxy
(homeassistant-venv interpreter, network only — no Bluetooth grant).

Usage: poll_nano.py <vehicle-slug> [proxy-profile]
Proxy profiles live in vehicles.json under "proxies": "nano" is the
garage-window board (.184, unencrypted API); "nano141" is the pavilion
board (.141, encrypted API — key read from the psk_file it names).
Prints ONE JSON object: {"ok": true, "method": "nano-proxy",
"latest": {...}} or {"ok": false, "error": ...}.

Generic over the registry: target MAC, key variant and parser come
from vehicles.json. Read-only: single encrypted D15507 write per
round (a second round only if the first yields no frames), and only
after the FFF0/FFF3/FFF4 GATT gate passes. The BM200 6-write
handshake is never used (it contains a config write).

CCCD FIX (Nov 30, 2026, diag-notify-3) — DO NOT REMOVE: through this
ESPHome proxy, bluetooth_gatt_start_notify returns OK but the
device's CCCD reads back 0000 and every poll silently returns 0
bytes. After start_notify, write 01 00 directly to the FFF4 CCCD
descriptor and read it back; a read-back other than 0100 aborts the
poll instead of polling into silence. Verification is MANDATORY: a
missing CCCD or a failed read-back also aborts, before any command
write.
"""
import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import parsers
from aioesphomeapi import APIClient

SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
CHAR_WRITE_UUID = "0000fff3-0000-1000-8000-00805f9b34fb"
CHAR_NOTIFY_UUID = "0000fff4-0000-1000-8000-00805f9b34fb"
CCCD_UUID = "00002902-0000-1000-8000-00805f9b34fb"


def load_registry() -> dict:
    return json.loads((HERE / "vehicles.json").read_text())


async def run_poll(vehicle: dict, proxy: dict) -> dict:
    key = parsers.key_for(vehicle["key_last_byte"])
    target = int(vehicle["ble_mac"].replace(":", ""), 16)
    psk = None
    if proxy.get("psk_file"):
        # Encrypted-API board (e.g. the pavilion Nano): the key lives in
        # a 0600 file next to this script, never in the registry.
        psk = (HERE / proxy["psk_file"]).read_text().strip()
    client = APIClient(proxy["host"], proxy["port"], None, noise_psk=psk)
    await client.connect(login=True)
    try:
        info = await client.device_info()
        raw_flags = info.bluetooth_proxy_feature_flags
        flags = raw_flags if isinstance(raw_flags, int) else 0
        if not isinstance(raw_flags, int):
            for f in raw_flags or []:
                flags |= int(f)
        unsub_adv = client.subscribe_bluetooth_le_raw_advertisements(
            lambda batch: None)
        await asyncio.sleep(3)

        def on_conn_state(connected_flag, mtu, error):
            pass

        disconnect_fn = None
        services = None
        last_err = ""
        for _attempt in range(1, 4):
            try:
                disconnect_fn = await client.bluetooth_device_connect(
                    target, on_conn_state, has_cache=False,
                    feature_flags=flags, timeout=30.0,
                    disconnect_timeout=10.0, address_type=0)
                services = await client.bluetooth_gatt_get_services(target)
                break
            except Exception as err:  # noqa: BLE001 - retry loop
                last_err = f"{type(err).__name__}: {err}"
                services = None
                try:
                    await client.bluetooth_device_disconnect(
                        target, timeout=5.0)
                except Exception:  # noqa: BLE001, S110 - may not be connected
                    pass
                await asyncio.sleep(4)
        if services is None:
            try:
                unsub_adv()
            except Exception:  # noqa: BLE001, S110 - best-effort teardown
                pass
            return {"ok": False, "error": "connect_failed",
                    "detail": last_err}

        write_handle = notify_handle = cccd_handle = None
        for svc in services.services:
            if svc.uuid.lower() != SERVICE_UUID:
                continue
            for ch in svc.characteristics:
                if ch.uuid.lower() == CHAR_WRITE_UUID:
                    write_handle = ch.handle
                elif ch.uuid.lower() == CHAR_NOTIFY_UUID:
                    notify_handle = ch.handle
                    cccd_handle = None  # reset: belongs to THIS FFF4
                    for d in ch.descriptors:
                        if d.uuid.lower() == CCCD_UUID:
                            cccd_handle = d.handle
        if write_handle is None or notify_handle is None:
            # Release the proxy connection slot before returning.
            try:
                await client.bluetooth_device_disconnect(
                    target, timeout=10.0)
            except Exception:  # noqa: BLE001, S110 - best-effort teardown
                pass
            try:
                if disconnect_fn is not None:
                    disconnect_fn()
            except Exception:  # noqa: BLE001, S110 - best-effort teardown
                pass
            try:
                unsub_adv()
            except Exception:  # noqa: BLE001, S110 - best-effort teardown
                pass
            return {"ok": False, "error": "not_a_leagend_device"}

        if cccd_handle is None:
            # No CCCD on FFF4: abort before starting notify at all,
            # with the same teardown as the gate failure above.
            try:
                await client.bluetooth_device_disconnect(
                    target, timeout=10.0)
            except Exception:  # noqa: BLE001, S110 - best-effort teardown
                pass
            try:
                if disconnect_fn is not None:
                    disconnect_fn()
            except Exception:  # noqa: BLE001, S110 - best-effort teardown
                pass
            try:
                unsub_adv()
            except Exception:  # noqa: BLE001, S110 - best-effort teardown
                pass
            return {"ok": False, "error": "cccd_missing",
                    "detail": "no 2902 descriptor on FFF4"}

        raw = bytearray()

        def on_notify(handle, data):
            raw.extend(bytes(data))

        stop_coro, _cb = await client.bluetooth_gatt_start_notify(
            target, notify_handle, on_notify)
        await asyncio.sleep(1)
        # CCCD verification is MANDATORY (the Nov 30 trap): no CCCD
        # on FFF4, a failed read-back, or a value other than 01 00
        # all mean the device is not actually notifying — abort
        # BEFORE the encrypted command write, never poll into
        # silence on an unverified descriptor.
        cccd_error = None
        cccd_detail = ""
        if cccd_handle is None:
            cccd_error = "cccd_missing"
            cccd_detail = "no 2902 descriptor on FFF4"
        else:
            try:
                await client.bluetooth_gatt_write_descriptor(
                    target, cccd_handle, b"\x01\x00", timeout=10.0)
            except Exception:  # noqa: BLE001 - the read-back below decides
                pass
            await asyncio.sleep(1)
            try:
                cccd_value = bytes(
                    await client.bluetooth_gatt_read_descriptor(
                        target, cccd_handle, timeout=10.0))
            except Exception as err:  # noqa: BLE001 - unverifiable = abort
                cccd_error = "cccd_read_failed"
                cccd_detail = f"{type(err).__name__}: {err}"
            else:
                if cccd_value != b"\x01\x00":
                    cccd_error = "cccd_not_enabled"
                    cccd_detail = f"cccd={cccd_value.hex()}"
        if cccd_error is not None:
            try:
                await stop_coro()
            except Exception:  # noqa: BLE001, S110 - teardown
                pass
            try:
                await client.bluetooth_device_disconnect(
                    target, timeout=10.0)
            except Exception:  # noqa: BLE001, S110 - teardown
                pass
            try:
                if disconnect_fn is not None:
                    disconnect_fn()
            except Exception:  # noqa: BLE001, S110 - teardown
                pass
            try:
                unsub_adv()
            except Exception:  # noqa: BLE001, S110 - teardown
                pass
            return {"ok": False, "error": cccd_error,
                    "detail": cccd_detail}

        decode = (parsers.decode_bs400_stream
                  if vehicle["device_type"] == "bs400"
                  else parsers.decode_bm6_stream)
        latest = None
        for wait_s in (25, 35):
            await client.bluetooth_gatt_write(
                target, write_handle, parsers.encrypt_command(key),
                response=True, timeout=15.0)
            await asyncio.sleep(wait_s)
            latest = decode(key, bytes(raw))
            if latest is not None:
                break
        try:
            await stop_coro()
        except Exception:  # noqa: BLE001, S110 - best-effort teardown
            pass
        try:
            await client.bluetooth_device_disconnect(target, timeout=10.0)
        except Exception:  # noqa: BLE001, S110 - best-effort teardown
            pass
        try:
            disconnect_fn()
        except Exception:  # noqa: BLE001, S110 - best-effort teardown
            pass
        try:
            unsub_adv()
        except Exception:  # noqa: BLE001, S110 - best-effort teardown
            pass
        if latest is None:
            return {"ok": False, "error": "no_frames",
                    "detail": f"raw_bytes={len(raw)}"}
        return {"ok": True, "latest": latest,
                "method": proxy.get("method", "nano-proxy")}
    finally:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001, S110 - best-effort teardown
            pass


def main() -> int:
    reg = load_registry()
    slug = sys.argv[1]
    profile = sys.argv[2] if len(sys.argv) > 2 else "nano"
    vehicle = next((v for v in reg["vehicles"] if v["slug"] == slug), None)
    if vehicle is None:
        print(json.dumps({"ok": False, "error": f"unknown slug {slug}"}))
        return 2
    proxies = reg.get("proxies") or {"nano": reg["proxy"]}
    if profile not in proxies:
        print(json.dumps({"ok": False,
                          "error": f"unknown proxy profile {profile}"}))
        return 2
    proxy = dict(proxies[profile])
    proxy["method"] = ("nano141-proxy" if profile == "nano141"
                       else "nano-proxy")
    try:
        out = asyncio.run(run_poll(vehicle, proxy))
    except Exception as e:  # noqa: BLE001 - record as JSON error
        out = {"ok": False, "error": "session_failed", "detail": str(e)}
    print(json.dumps(out))
    return 0 if out.get("ok") else 3


if __name__ == "__main__":
    sys.exit(main())
