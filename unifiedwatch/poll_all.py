"""Unified vehicle watch orchestrator — runs on the Host.

For each vehicle in vehicles.json, tries its lanes in priority
order, running each lane as a subprocess with that lane's proven
interpreter:
  direct -> ~/scentctl/.venv314/bin/python poll_direct.py <slug>
            (this interpreter's identity holds the Bluetooth grant)
  nano   -> ~/homeassistant-venv/bin/python poll_nano.py <slug>
            (has aioesphomeapi; network only)
  nano141 -> same script with the "nano141" proxy profile: the
            pavilion NanoC6 (.141, encrypted API). Added Dec 17, 2026
            after it read Vehicle 1 from wherever it sits —
            a second, independent Nano lane for that car.

Appends EXACTLY ONE JSON record per vehicle per run to
readings.jsonl next to this file — a success (normalized via
parsers.normalize, method = the lane that worked: "Host direct BLE"
for uuid/name-scan, "ESPHome proxy (NanoC6)" for nano-proxy) or one
ok:false record naming every lane error. Stdlib only.

Lane policy (Dec 17, 2026): STICKY LANES. Each vehicle keeps
a last-good lane in lane_state.json. A run tries the sticky lane
first, then the remaining lanes in registry order; whichever lane
succeeds becomes the new sticky lane. So a vehicle stays on the
source that reaches it until that source fails a check-in, at which
point the same run sweeps the other sources, and the winner sticks.
"""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG = HERE / "readings.jsonl"
STATE = HERE / "lane_state.json"
LANES = {
    "direct": ("/Users/user/scentctl/.venv314/bin/python",
               HERE / "poll_direct.py", 180),
    "nano": ("/Users/user/homeassistant-venv/bin/python",
             HERE / "poll_nano.py", 300),
    "nano141": ("/Users/user/homeassistant-venv/bin/python",
                HERE / "poll_nano.py", 300),
}
# Extra argv a lane's script needs beyond <slug> (proxy profile name).
LANE_ARGS = {"nano141": ["nano141"]}
METHODS = {"nano-proxy": "ESPHome proxy (NanoC6)",
           "nano141-proxy": "ESPHome proxy (Pavilion C6)"}
sys.path.insert(0, str(HERE))
import parsers


def run_lane(lane: str, slug: str) -> dict:
    try:
        interp, script, timeout = LANES[lane]
    except KeyError:
        # A lane name in vehicles.json with no LANES entry is a
        # recorded lane failure, never a crash of the whole run.
        return {"ok": False, "error": "unknown_lane", "detail": lane}
    try:
        proc = subprocess.run(
            [interp, str(script), slug] + LANE_ARGS.get(lane, []),
            capture_output=True, text=True, check=False,
            timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"{lane}_timeout"}
    except Exception as e:  # noqa: BLE001 - record as JSON error
        return {"ok": False, "error": f"{lane}_spawn_failed", "detail": str(e)}
    line = ""
    for ln in proc.stdout.strip().splitlines():
        if ln.strip().startswith("{"):
            line = ln.strip()
    if not line:
        return {"ok": False, "error": f"{lane}_no_output",
                "detail": (proc.stderr or proc.stdout)[-300:]}
    try:
        return json.loads(line)
    except json.JSONDecodeError:
        return {"ok": False, "error": f"{lane}_bad_json", "detail": line[-300:]}


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except Exception:  # noqa: BLE001 - missing/corrupt state = start fresh
        return {}


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")


def lane_order(vehicle: dict, state: dict) -> list:
    """Sticky lane first, then the rest in registry order."""
    lanes = list(vehicle["lanes"])
    sticky = (state.get(vehicle["slug"]) or {}).get("lane")
    if sticky in lanes:
        return [sticky] + [ln for ln in lanes if ln != sticky]
    return lanes


def poll_vehicle(vehicle: dict, state: dict) -> dict:
    ts = datetime.now().astimezone().isoformat(timespec="seconds")
    rec = {"ts": ts, "vehicle": vehicle.get("vehicle"),
           "device": vehicle.get("device")}
    try:
        return _poll_vehicle_inner(vehicle, state, rec, ts)
    except Exception as e:  # noqa: BLE001 - one bad vehicle must
        # not deny the remaining vehicles their record this run.
        rec.update({"ok": False, "error": "poll_exception",
                    "detail": f"{type(e).__name__}: {e}"})
        return rec


def _poll_vehicle_inner(vehicle: dict, state: dict, rec: dict,
                        ts: str) -> dict:
    errors = []
    for lane in lane_order(vehicle, state):
        out = run_lane(lane, vehicle["slug"])
        if out.get("ok") and out.get("latest"):
            method = out.get("method", lane)
            rec.update({
                "ok": True,
                "method": METHODS.get(method, "Host direct BLE"),
                "lane_detail": method,
            })
            rec.update(parsers.normalize(vehicle["device_type"],
                                         out["latest"]))
            if errors:
                rec["primary_error"] = "; ".join(errors)
            # This lane reached the vehicle — it sticks for the next run.
            state[vehicle["slug"]] = {"lane": lane, "since": ts}
            return rec
        errors.append(f"{lane}: {out.get('error', 'failed')}"
                      f" {out.get('detail', '')}".strip())
    rec.update({"ok": False, "error": "all_lanes_failed",
                "detail": "; ".join(errors)})
    return rec


def main() -> int:
    reg = json.loads((HERE / "vehicles.json").read_text())
    only = sys.argv[1] if len(sys.argv) > 1 else None
    state = load_state()
    rc = 0
    with LOG.open("a") as f:
        for vehicle in reg["vehicles"]:
            if only and vehicle["slug"] != only:
                continue
            rec = poll_vehicle(vehicle, state)
            # The reading is recorded FIRST: a lane-state write
            # failure must never lose a reading already collected.
            f.write(json.dumps(rec) + "\n")
            f.flush()
            try:
                save_state(state)
            except Exception as e:  # noqa: BLE001 - reading is safe
                print(f"warning: lane state save failed: {e}",
                      file=sys.stderr)
            print(json.dumps(rec))
            if not rec["ok"]:
                rc = 3
    return rc


if __name__ == "__main__":
    sys.exit(main())
