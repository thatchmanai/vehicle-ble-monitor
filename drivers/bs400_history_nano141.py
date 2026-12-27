#!/usr/bin/env python3
"""bs400_history_nano — read-only BS400 history pull via the NanoC6
ESPHome proxy (network only; runs anywhere with aioesphomeapi).

Same command sequence as bs400_history_probe.py (from j1/n.java):
VERSION, COUNT, CRANK, history sync (D15505 + 3-byte slot count,
2-minute slots), crank history (D1550A + epoch range). No time sync,
no config writes, no force-start family.

Includes the Nov 30, 2026 CCCD fix: after bluetooth_gatt_start_notify,
write 01 00 directly to the FFF4 CCCD descriptor — without it the
proxy reports notify-on while the device CCCD stays 0000 and every
reply is silently empty. Verification is mandatory: a missing CCCD
or a failed read-back aborts the pull before any command is written.

Raw notify bytes are captured per phase into bs400hist-nano141-out.json
next to this script; decryption/parsing happens offline.

The proxy host is not hard-coded: set PAVILION_PROXY_HOST to the proxy's
address before running, e.g.
    PAVILION_PROXY_HOST=<proxy-ip> python3 bs400_history_nano141.py
The tool reports proxy_host_unset and exits nonzero if the
variable is missing.

The pavilion proxy's API key comes from the same source the poller
uses — the psk_file named in the vehicle registry (see load_psk);
the key itself is never stored in this file.
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from aes128 import cbc_encrypt
from aioesphomeapi import APIClient

KEY = bytes([108, 101, 97, 103, 101, 110, 100, 0xFF, 0xFE,
             48, 49, 48, 48, 48, 48, 64])
PROXY_HOST = os.environ.get("PAVILION_PROXY_HOST")
PROXY_PORT = 6053
TARGET_MAC = "AA:BB:CC:DD:EE:01"
SERVICE_UUID = "0000fff0-0000-1000-8000-00805f9b34fb"
CHAR_WRITE_UUID = "0000fff3-0000-1000-8000-00805f9b34fb"
CHAR_NOTIFY_UUID = "0000fff4-0000-1000-8000-00805f9b34fb"
CCCD_UUID = "00002902-0000-1000-8000-00805f9b34fb"
SLOTS = 3600
OUT = HERE / "bs400hist-nano141-out.json"


def load_psk() -> str:
    """Pavilion API key, from the same source the poller uses.

    poll_nano.py takes the key's filename from the vehicle registry
    (proxies.nano141.psk_file in unifiedwatch/vehicles.json) and
    resolves it next to the registry; mirror that here. The
    registry is looked up in the two layouts this tool runs in:
    alongside the unifiedwatch package (source tree) and at
    ~/vehiclewatch/unifiedwatch (the Host deployment). If no
    registry is readable, fall back to the conventional deployed
    key path, so the standalone copy at ~/bs400hist/ keeps working
    exactly as before. The key itself never lives in this file or
    in the registry (the registry names the file only).
    """
    registry_dirs = [HERE / "unifiedwatch",
                     Path.home() / "vehiclewatch" / "unifiedwatch"]
    for reg_dir in registry_dirs:
        try:
            registry = json.loads(
                (reg_dir / "vehicles.json").read_text())
            psk_file = registry["proxies"]["nano141"]["psk_file"]
        except Exception:  # noqa: BLE001 - try the next layout
            continue
        return (reg_dir / psk_file).read_text().strip()
    return (Path.home() / "vehiclewatch" / "unifiedwatch"
            / ".pavilion_psk").read_text().strip()


def encrypt_command(plain: bytes) -> bytes:
    if len(plain) < 16:
        plain = plain + b"\x00" * (16 - len(plain))
    return cbc_encrypt(KEY, plain)


def sync_anchor(now_s: float) -> int:
    anchor = int(now_s // 60) * 60
    if (anchor // 60) % 2 == 0:
        anchor -= 60
    return anchor


async def run() -> dict:
    result = {"ok": False, "phases": {}}
    if not PROXY_HOST:
        result["error"] = "proxy_host_unset"
        result["detail"] = ("PAVILION_PROXY_HOST is not set: the ESPHome proxy "
                            "host must be supplied via the PAVILION_PROXY_HOST "
                            "environment variable")
        return result
    target = int(TARGET_MAC.replace(":", ""), 16)
    psk = load_psk()
    client = APIClient(PROXY_HOST, PROXY_PORT, None, noise_psk=psk)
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
            except Exception:  # noqa: BLE001 - teardown
                pass
            result["error"] = "connect_failed"
            result["detail"] = last_err
            return result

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
            except Exception:  # noqa: BLE001 - teardown
                pass
            try:
                disconnect_fn()
            except Exception:  # noqa: BLE001 - teardown
                pass
            try:
                unsub_adv()
            except Exception:  # noqa: BLE001 - teardown
                pass
            result["error"] = "not_a_leagend_device"
            return result

        if cccd_handle is None:
            # No CCCD on FFF4: abort before starting notify at all,
            # with the same teardown as the gate failure above.
            try:
                await client.bluetooth_device_disconnect(
                    target, timeout=10.0)
            except Exception:  # noqa: BLE001 - teardown
                pass
            try:
                disconnect_fn()
            except Exception:  # noqa: BLE001 - teardown
                pass
            try:
                unsub_adv()
            except Exception:  # noqa: BLE001 - teardown
                pass
            result["error"] = "cccd_missing"
            result["detail"] = "no 2902 descriptor on FFF4"
            return result

        sink = bytearray()

        def on_notify(handle, data):
            sink.extend(bytes(data))

        stop_coro, _cb = await client.bluetooth_gatt_start_notify(
            target, notify_handle, on_notify)
        await asyncio.sleep(1)
        # CCCD verification is MANDATORY (the Nov 30 trap): no CCCD
        # on FFF4, a failed read-back, or a value other than 01 00
        # all mean the device is not actually notifying - abort
        # BEFORE any command write, never pull into silence on an
        # unverified descriptor.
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
            for coro_fn in (lambda: stop_coro(),):
                try:
                    await coro_fn()
                except Exception:  # noqa: BLE001 - teardown
                    pass
            try:
                await client.bluetooth_device_disconnect(
                    target, timeout=10.0)
            except Exception:  # noqa: BLE001 - teardown
                pass
            try:
                disconnect_fn()
            except Exception:  # noqa: BLE001 - teardown
                pass
            try:
                unsub_adv()
            except Exception:  # noqa: BLE001 - teardown
                pass
            result["error"] = cccd_error
            result["detail"] = cccd_detail
            return result

        async def collect(max_s, silence_s):
            start = time.monotonic()
            last_len = len(sink)
            last_change = start
            while time.monotonic() - start < max_s:
                await asyncio.sleep(0.5)
                if len(sink) != last_len:
                    last_len = len(sink)
                    last_change = time.monotonic()
                elif time.monotonic() - last_change >= silence_s:
                    break

        async def phase(name, plain, max_s, silence_s):
            start = len(sink)
            await client.bluetooth_gatt_write(
                target, write_handle, encrypt_command(plain),
                response=True, timeout=15.0)
            await collect(max_s, silence_s)
            seg = bytes(sink[start:])
            result["phases"][name] = {
                "request_hex": plain.hex(), "raw_len": len(seg),
                "raw_hex": seg.hex()}
            OUT.write_text(json.dumps(result))
            return seg

        now = time.time()
        result["sync_anchor_epoch"] = sync_anchor(now)
        result["slots_requested"] = SLOTS
        result["started_epoch"] = int(now)

        await phase("version", bytes.fromhex("D1550101"), 8, 3.0)
        await phase("count", bytes.fromhex("D15504"), 10, 4.0)
        await phase("crank", bytes.fromhex("D15503"), 12, 4.0)
        hist = bytes.fromhex("D15505000000") + SLOTS.to_bytes(3, "big")
        await phase("history", hist, 280, 15.0)
        start_ep = int(now) - 2592000
        crankhist = (bytes.fromhex("D1550A") + start_ep.to_bytes(4, "big")
                     + int(now).to_bytes(4, "big"))
        await phase("crankhist", crankhist, 60, 10.0)

        for coro_fn in (lambda: stop_coro(),):
            try:
                await coro_fn()
            except Exception:  # noqa: BLE001 - teardown
                pass
        try:
            await client.bluetooth_device_disconnect(target, timeout=10.0)
        except Exception:  # noqa: BLE001 - teardown
            pass
        try:
            disconnect_fn()
        except Exception:  # noqa: BLE001 - teardown
            pass
        try:
            unsub_adv()
        except Exception:  # noqa: BLE001 - teardown
            pass
        if any(p.get("raw_len", 0) > 0
               for p in result["phases"].values()):
            result["ok"] = True
        else:
            result["error"] = "no_data_captured"
            result["detail"] = "every phase captured zero bytes"
    finally:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001 - teardown
            pass
    OUT.write_text(json.dumps(result))
    return result


def main() -> int:
    try:
        out = asyncio.run(run())
    except Exception as e:  # noqa: BLE001
        out = {"ok": False, "error": "session_failed", "detail": str(e)}
        OUT.write_text(json.dumps(out))
    summary = {"ok": out.get("ok"), "error": out.get("error"),
               "detail": out.get("detail"),
               "phases": {k: v["raw_len"]
                          for k, v in out.get("phases", {}).items()},
               "anchor": out.get("sync_anchor_epoch"),
               "slots": out.get("slots_requested")}
    print(json.dumps(summary))
    return 0 if out.get("ok") else 3


if __name__ == "__main__":
    raise SystemExit(main())
