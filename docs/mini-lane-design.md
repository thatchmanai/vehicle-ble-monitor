# Portal Mini lane for the vehicle watch — design + parked decisions
Written Dec 17, 2026, ~12:20 AM ET (overnight; decisions parked for morning)

## Proven so far (Dec 16 evening)
- Mini #1 (computer-room spot, line of sight to the Vehicle 1's outdoor spot) hears the
  BS400 advertisements reliably: best −82 dBm, 9 sightings / 180 s (BLE Probe v1.3).
- GATT connect from the Mini works: nRF Connect connected 11:42 PM, FFF0 discovered,
  connection held (Portal chat verified from screen).
- BLE Probe v1.4 (foreground service + BOOT_COMPLETED boot-start + BS400 encrypted
  poll) is installed on the Mini and ran its first cycle 11:57 PM: scan found the
  BS400 (−84 dBm), connect attempt 1 failed with status 133 (nRF Connect still held
  its test connection — the predicted busy case), auto-retry fired. The retry outcome
  is in the Mini's current scan-results.txt; the copy pulled to the Mac 2 predates it.
- Mini ADB is self-healing (Mac 2 healer, USB) and Wi-Fi ADB works (Portal chat used it).

## Not yet proven
- A completed voltage READ from the Mini (pending the retry-outcome pull).
- Mini hearing Vehicle 2 or Vehicle 3: the Dec 16 11:40 PM v1.3 census
  (116 devices) contains neither BM200 — but Vehicle 2 was dark/outside then,
  so this is inconclusive, not negative. Retest when Vehicle 2 is in the garage.

## Integration sketch (when the read is proven)
- New lane "mini" in the unified poller (poll_all.py LANES + a poll_mini.py):
  1. From the Host, over Wi-Fi ADB to the Mini: start ProbeService
     (`am start-foreground-service dev.portal.bleprobe/.ProbeService`) — the service
     runs one cycle (60 s scan → connect/read) and stops itself.
  2. Wait out the cycle (~2.5 min worst case), pull
     /sdcard/Android/data/dev.portal.bleprobe/files/scan-results.txt over ADB,
     parse the "== BS400 READ ==" section into a normal readings record.
  3. Sticky-lane policy (live Dec 17) applies unchanged: the Mini lane sticks when
     it wins, and is swept again when the sticky lane fails.
- Cadence question: the poller runs every 4 h; a Mini cycle adds ~2–3 min and a
  Mini wake per run. Fine at 4 h; do NOT add the Mini lane to any tighter loop.
- The Mini lane needs the Mini's Wi-Fi ADB address kept current (healer owns the
  USB side; Wi-Fi ADB address can change on reboot/DHCP — resolve via the Mac 2 or
  eero at lane runtime, don't hardcode).

## Parked decisions for the operator (morning)
1. **Add the Mini as a lane for Vehicle 1 only, or for all three cars?**
   Recommendation: Vehicle 1 only until a census with Vehicle 2 in the
   garage shows whether the Mini hears it; no evidence it hears either BM200 yet.
2. **Approve wiring the Mini lane into the production poller** once the v1.4 retry
   outcome (or a fresh clean cycle) shows a completed read. Recommendation: yes —
   it's the only lane that reaches Vehicle 1 at its current spot; sticky policy
   keeps it from being tried first when a house lane is winning.
3. **Fresh v1.4 cycle with nRF Connect disconnected first** — removes the status-133
   confound and gives a clean read verdict. Needs one operator paste (or Portal chat
   can drive it over Wi-Fi ADB).
