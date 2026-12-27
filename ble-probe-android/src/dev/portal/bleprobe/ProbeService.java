package dev.portal.bleprobe;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanRecord;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.ParcelUuid;
import android.util.SparseArray;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileWriter;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import java.util.UUID;

import javax.crypto.Cipher;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;

public class ProbeService extends Service {

    // BLE Probe v1.4 work engine, run as a FOREGROUND SERVICE (Dec 16, 2026
    // spec addition): scanning + the BS400 connect/read cycle keep running
    // while Stillwatch (or anything else) is on screen. The activity is only
    // a viewer; closing it does not stop the cycle. One full cycle per start:
    // 60 s scan -> up to 2 BS400 connect attempts -> report -> stopSelf.

    private static final long SCAN_MS = 60000;
    private static final long CONNECT_TIMEOUT_MS = 30000;
    private static final long READ_WINDOW_MS = 20000;
    private static final int MAX_ATTEMPTS = 2;

    private static final UUID UUID_FFF0 = UUID.fromString("0000fff0-0000-1000-8000-00805f9b34fb");
    private static final UUID UUID_FFF3 = UUID.fromString("0000fff3-0000-1000-8000-00805f9b34fb");
    private static final UUID UUID_FFF4 = UUID.fromString("0000fff4-0000-1000-8000-00805f9b34fb");
    private static final UUID UUID_CCCD = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");
    private static final byte[] BS400_KEY = new byte[]{
            108, 101, 97, 103, 101, 110, 100, (byte) 0xFF, (byte) 0xFE,
            48, 49, 48, 48, 48, 48, 64};
    private static final byte[] CMD_REAL = new byte[]{(byte) 0xD1, 0x55, 0x07};

    // Latest report text, for the viewer activity.
    public static volatile String latestReport = "BLE Probe v1.4 - service not started";
    public static volatile boolean cycleRunning = false;

    private final Map<String, String> tempi = new TreeMap<>();
    private final Map<String, Dev> devs = new TreeMap<>();
    private final Handler handler = new Handler(Looper.getMainLooper());
    private BluetoothLeScanner scanner;
    private boolean scanning = false;
    private long scanStart = 0;
    private long lastWrite = 0;

    private String readStatus = "not attempted yet";
    private String readDetail = "";
    private BluetoothGatt gatt;
    private BluetoothGattCharacteristic chWrite;
    private BluetoothGattCharacteristic chNotify;
    private final ByteArrayOutputStream rawStream = new ByteArrayOutputStream();
    private int attempt = 0;
    private boolean readFinished = false;
    private String targetAddr = null;
    private int cycleGen = 0;
    private final Runnable finishRunnable = () -> finishRead();
    private final Runnable stageTimeout = () -> {
        if (!readFinished) failAttempt("stage timeout (no GATT progress)");
    };

    // GATT stages after connect (discovery, CCCD write, poll write) have
    // no completion timeout of their own; without this watchdog a stall
    // in any of them would hang the cycle forever with cycleRunning set.
    private void armStageTimeout() {
        handler.removeCallbacks(stageTimeout);
        handler.postDelayed(stageTimeout, CONNECT_TIMEOUT_MS);
    }

    private void disarmStageTimeout() {
        handler.removeCallbacks(stageTimeout);
    }

    private static class Dev {
        String addr;
        String name;
        int lastRssi;
        int bestRssi = Integer.MIN_VALUE;
        int count = 0;
        boolean match = false;
        BluetoothDevice device;
        final java.util.Set<String> uuids = new java.util.TreeSet<>();
        final java.util.Set<Integer> mfg = new java.util.TreeSet<>();
    }

    private static String hex(byte[] bs) {
        if (bs == null) return "(null)";
        StringBuilder sb = new StringBuilder();
        for (byte b : bs) sb.append(String.format("%02x ", b));
        return sb.toString().trim();
    }

    // ---------- crypto (mirrors bs400.py) ----------

    private static byte[] aesBlock(byte[] data, int off, int len, int mode) throws Exception {
        Cipher c = Cipher.getInstance("AES/CBC/NoPadding");
        c.init(mode, new SecretKeySpec(BS400_KEY, "AES"), new IvParameterSpec(new byte[16]));
        return c.doFinal(data, off, len);
    }

    private static byte[] encryptCommand(byte[] plain) throws Exception {
        byte[] padded = new byte[16];
        System.arraycopy(plain, 0, padded, 0, Math.min(plain.length, 16));
        return aesBlock(padded, 0, 16, Cipher.ENCRYPT_MODE);
    }

    private static byte[] decryptReply(byte[] data) throws Exception {
        int n = data.length - (data.length % 16);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        for (int i = 0; i < n; i += 16) out.write(aesBlock(data, i, 16, Cipher.DECRYPT_MODE));
        return out.toByteArray();
    }

    // ---------- scan ----------

    private final ScanCallback callback = new ScanCallback() {
        @Override
        public void onScanResult(int callbackType, ScanResult result) {
            ScanRecord rec = result.getScanRecord();
            String addr = result.getDevice().getAddress();
            String name = result.getDevice().getName();
            if (name == null && rec != null) name = rec.getDeviceName();

            Dev d;
            synchronized (devs) {
                d = devs.get(addr);
                if (d == null) { d = new Dev(); d.addr = addr; devs.put(addr, d); }
            }
            if (name != null) d.name = name;
            d.device = result.getDevice();
            d.lastRssi = result.getRssi();
            if (result.getRssi() > d.bestRssi) d.bestRssi = result.getRssi();
            d.count++;

            boolean fff0 = false;
            if (rec != null && rec.getServiceUuids() != null) {
                for (ParcelUuid u : rec.getServiceUuids()) {
                    String us = u.toString().toLowerCase();
                    d.uuids.add(us);
                    if (us.startsWith("0000fff0")) fff0 = true;
                }
            }
            boolean leagend = false;
            if (rec != null && rec.getManufacturerSpecificData() != null) {
                SparseArray<byte[]> m = rec.getManufacturerSpecificData();
                for (int i = 0; i < m.size(); i++) {
                    d.mfg.add(m.keyAt(i));
                    if (m.keyAt(i) == 9784) leagend = true;
                }
            }
            if (fff0 || leagend || (name != null && name.contains("Engine Booster"))) d.match = true;

            boolean isTempi = name != null && name.startsWith("T_");
            if (!isTempi && rec != null && rec.getServiceUuids() != null) {
                for (ParcelUuid u : rec.getServiceUuids()) {
                    if (u.toString().toLowerCase().startsWith("efaa")) { isTempi = true; break; }
                }
            }
            if (isTempi) {
                StringBuilder sb = new StringBuilder();
                sb.append(name).append("  RSSI ").append(result.getRssi()).append("\n");
                sb.append("addr ").append(addr).append("\n");
                if (rec != null) {
                    sb.append("raw: ").append(hex(rec.getBytes())).append("\n");
                    SparseArray<byte[]> mfg = rec.getManufacturerSpecificData();
                    if (mfg != null) {
                        for (int i = 0; i < mfg.size(); i++) {
                            sb.append("mfg id=").append(mfg.keyAt(i))
                              .append(" (0x").append(Integer.toHexString(mfg.keyAt(i))).append("): ")
                              .append(hex(mfg.valueAt(i))).append("\n");
                        }
                    }
                    Map<ParcelUuid, byte[]> svc = rec.getServiceData();
                    if (svc != null) {
                        for (Map.Entry<ParcelUuid, byte[]> e : svc.entrySet()) {
                            sb.append("svc ").append(e.getKey()).append(": ").append(hex(e.getValue())).append("\n");
                        }
                    }
                    if (rec.getServiceUuids() != null) sb.append("uuids: ").append(rec.getServiceUuids()).append("\n");
                }
                synchronized (tempi) { tempi.put(addr, sb.toString()); }
            }
            long now = System.currentTimeMillis();
            if (now - lastWrite >= 5000) publish(true);
        }

        @Override
        public void onScanFailed(int errorCode) {
            synchronized (tempi) { tempi.put("SCAN_FAILED", "error " + errorCode); }
            publish(true);
        }
    };

    // ---------- BS400 GATT read ----------

    private final BluetoothGattCallback gattCb = new BluetoothGattCallback() {
        @Override
        public void onConnectionStateChange(BluetoothGatt g, int status, int newState) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                setRead("connected (status " + status + "), discovering services", "");
                armStageTimeout();
                g.discoverServices();
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                setRead("disconnected (status " + status + ")", readDetail);
                handler.post(() -> onAttemptEnded("disconnected status " + status));
            }
        }

        @Override
        public void onServicesDiscovered(BluetoothGatt g, int status) {
            armStageTimeout();
            BluetoothGattService svc = g.getService(UUID_FFF0);
            if (svc == null) { setRead("FFF0 service not found", ""); failAttempt("no FFF0 service"); return; }
            chWrite = svc.getCharacteristic(UUID_FFF3);
            chNotify = svc.getCharacteristic(UUID_FFF4);
            if (chWrite == null || chNotify == null) { setRead("FFF3/FFF4 missing", ""); failAttempt("missing characteristics"); return; }
            g.setCharacteristicNotification(chNotify, true);
            BluetoothGattDescriptor cccd = chNotify.getDescriptor(UUID_CCCD);
            if (cccd == null) { setRead("no CCCD on FFF4", ""); failAttempt("no CCCD"); return; }
            cccd.setValue(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
            setRead("enabling notifications (CCCD write)", "");
            g.writeDescriptor(cccd);
        }

        @Override
        public void onDescriptorWrite(BluetoothGatt g, BluetoothGattDescriptor d, int status) {
            if (!UUID_CCCD.equals(d.getUuid())) return;
            if (status != BluetoothGatt.GATT_SUCCESS) { setRead("CCCD write failed " + status, ""); failAttempt("CCCD write failed"); return; }
            try {
                byte[] cmd = encryptCommand(CMD_REAL);
                chWrite.setValue(cmd);
                chWrite.setWriteType(BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT);
                setRead("poll sent (CMD_REAL), collecting frames for " + (READ_WINDOW_MS / 1000) + "s", "");
                synchronized (rawStream) { rawStream.reset(); }
                disarmStageTimeout();
                if (!g.writeCharacteristic(chWrite)) {
                    setRead("writeCharacteristic rejected", "");
                    failAttempt("writeCharacteristic rejected");
                    return;
                }
                handler.postDelayed(finishRunnable, READ_WINDOW_MS);
            } catch (Exception e) {
                setRead("encrypt/write failed: " + e.getMessage(), "");
                failAttempt("encrypt/write failed");
            }
        }

        @Override
        public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic ch) {
            if (UUID_FFF4.equals(ch.getUuid())) {
                byte[] v = ch.getValue();
                if (v != null) {
                    synchronized (rawStream) { rawStream.write(v, 0, v.length); }
                }
            }
        }
    };

    private void setRead(String status, String detail) {
        readStatus = status;
        if (detail != null) readDetail = detail;
        publish(false);
    }

    private void startReadPhase() {
        Dev best = null;
        synchronized (devs) {
            // Prefer an actual "Engine Booster" advertiser: a BM200 in
            // range also matches (FFF0 service / Leagend manufacturer
            // id) but speaks the BM6 key variant, so polling it with
            // the BS400 key would waste the attempt and skip the BS400.
            for (Dev d : devs.values()) {
                if (d.match && d.device != null && d.name != null
                        && d.name.contains("Engine Booster")
                        && (best == null || d.bestRssi > best.bestRssi)) best = d;
            }
            if (best == null) {
                for (Dev d : devs.values()) {
                    if (d.match && d.device != null && (best == null || d.bestRssi > best.bestRssi)) best = d;
                }
            }
        }
        if (best == null) {
            readStatus = "no BS400 match found in scan - nothing to connect to";
            readFinished = true;
            endCycle();
            return;
        }
        targetAddr = best.addr;
        attempt = 0;
        startAttempt(best);
    }

    private void startAttempt(Dev d) {
        attempt++;
        readStatus = "connect attempt " + attempt + " of " + MAX_ATTEMPTS + " to " + d.addr + " (" + d.bestRssi + " dBm best)";
        readDetail = "";
        publish(true);
        try {
            gatt = d.device.connectGatt(this, false, gattCb);
            final int myAttempt = attempt;
            handler.postDelayed(() -> {
                if (!readFinished && attempt == myAttempt && gatt != null
                        && readStatus.startsWith("connect attempt")) {
                    failAttempt("connect timeout");
                }
            }, CONNECT_TIMEOUT_MS);
        } catch (Exception e) {
            failAttempt("connectGatt threw: " + e.getMessage());
        }
    }

    private void failAttempt(String why) {
        if (readFinished) return;
        // Cancel the previous attempt's timers: a stale finishRead from
        // attempt N must never fire in the middle of attempt N+1.
        handler.removeCallbacks(finishRunnable);
        disarmStageTimeout();
        closeGatt();
        if (attempt < MAX_ATTEMPTS) {
            // status 133 here often means the device is busy - e.g. nRF Connect
            // still holding its test connection. The retry gives it time to clear.
            readStatus = "attempt " + attempt + " failed (" + why + ") - retrying in 5s";
            publish(true);
            Dev d;
            synchronized (devs) { d = devs.get(targetAddr); }
            if (d != null) handler.postDelayed(() -> startAttempt(d), 5000);
            else { readFinished = true; endCycle(); }
        } else {
            readStatus = "FAILED after " + MAX_ATTEMPTS + " attempts: " + why;
            readFinished = true;
            endCycle();
        }
    }

    private void onAttemptEnded(String why) {
        if (readFinished) return;
        synchronized (rawStream) {
            if (rawStream.size() >= 64) { finishRead(); return; }
        }
        failAttempt(why);
    }

    private void closeGatt() {
        try { if (gatt != null) { gatt.disconnect(); gatt.close(); } } catch (Exception ignored) { }
        gatt = null;
    }

    private void finishRead() {
        if (readFinished) return;
        readFinished = true;
        handler.removeCallbacks(finishRunnable);
        disarmStageTimeout();
        byte[] raw;
        synchronized (rawStream) { raw = rawStream.toByteArray(); }
        closeGatt();
        if (raw.length == 0) {
            readStatus = "connected but ZERO notification bytes received";
            endCycle();
            return;
        }
        try {
            byte[] plain = decryptReply(raw);
            List<Integer> offs = new ArrayList<>();
            for (int i = 0; i + 2 < plain.length; i++) {
                if (plain[i] == CMD_REAL[0] && plain[i + 1] == CMD_REAL[1] && plain[i + 2] == CMD_REAL[2]) offs.add(i);
            }
            String latest = null;
            int frameCount = 0;
            for (int j = 0; j < offs.size(); j++) {
                int o = offs.get(j);
                int end = (j + 1 < offs.size()) ? offs.get(j + 1) : plain.length;
                if (end - o < 25) continue;
                int volts100 = ((plain[o + 7] & 0xFF) << 8) | (plain[o + 8] & 0xFF);
                int soc = plain[o + 6] & 0xFF;
                double volts = volts100 / 100.0;
                if (volts < 5.0 || volts > 20.0 || soc > 100) continue;
                frameCount++;
                int aVolts100 = ((plain[o + 13] & 0xFF) << 8) | (plain[o + 14] & 0xFF);
                int aSoc = plain[o + 12] & 0xFF;
                int tempC = (plain[o + 9] == 1) ? -(plain[o + 10] & 0xFF) : (plain[o + 10] & 0xFF);
                double tempF = tempC * 9.0 / 5.0 + 32.0;
                latest = "battery " + String.format(Locale.US, "%.2f", volts) + " V, SoC " + soc
                        + "%, status byte " + (plain[o + 5] & 0xFF)
                        + "; assist " + String.format(Locale.US, "%.2f", aVolts100 / 100.0) + " V, SoC " + aSoc
                        + "%, assist temp " + String.format(Locale.US, "%.0f", tempF) + " F"
                        + "; status bits " + String.format("%8s", Integer.toBinaryString(plain[o + 15] & 0xFF)).replace(' ', '0');
            }
            if (latest != null) {
                readStatus = "READ OK - " + frameCount + " plausible frame(s), " + raw.length + " raw bytes";
                readDetail = latest;
            } else {
                readStatus = "got " + raw.length + " raw bytes but no plausible frame after decrypt";
                readDetail = "";
            }
        } catch (Exception e) {
            readStatus = "decrypt/parse failed: " + e.getMessage();
        }
        endCycle();
    }

    // ---------- report ----------

    private String buildReport() {
        long elapsed = scanStart == 0 ? 0 : (System.currentTimeMillis() - scanStart) / 1000;
        int nTempi, nDevs;
        synchronized (tempi) { nTempi = tempi.size(); }
        synchronized (devs) { nDevs = devs.size(); }
        StringBuilder sb = new StringBuilder();
        sb.append("BLE Probe v1.4 (foreground service) - ").append(nTempi).append(" tempi sensor(s), ")
          .append(nDevs).append(" total device(s), ")
          .append(elapsed).append("s elapsed")
          .append(scanning ? " (scanning)" : "").append("\n");
        sb.append("written ").append(new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(new Date())).append("\n\n");

        sb.append("== BS400 READ ==\n");
        sb.append("status: ").append(readStatus).append("\n");
        if (readDetail != null && !readDetail.isEmpty()) sb.append("latest: ").append(readDetail).append("\n");
        sb.append("\n");

        List<Dev> matches = new ArrayList<>();
        List<Dev> rest = new ArrayList<>();
        synchronized (devs) {
            for (Dev d : devs.values()) { if (d.match) matches.add(d); else rest.add(d); }
        }
        Comparator<Dev> byRssi = (a, b) -> Integer.compare(b.bestRssi, a.bestRssi);
        Collections.sort(matches, byRssi);
        Collections.sort(rest, byRssi);

        sb.append("== MATCHES (FFF0 / Engine Booster / Leagend 9784) ==\n");
        if (matches.isEmpty()) sb.append("(none yet)\n");
        for (Dev d : matches) sb.append(devLine(d)).append("\n");
        sb.append("\n== TEMPI ==\n");
        synchronized (tempi) {
            for (Map.Entry<String, String> e : tempi.entrySet()) sb.append(e.getValue()).append("\n");
        }
        sb.append("== ALL OTHER DEVICES (by best RSSI) ==\n");
        for (Dev d : rest) sb.append(devLine(d)).append("\n");
        return sb.toString();
    }

    private String devLine(Dev d) {
        StringBuilder sb = new StringBuilder();
        sb.append(d.addr).append("  best ").append(d.bestRssi).append("  last ").append(d.lastRssi)
          .append("  x").append(d.count);
        if (d.name != null) sb.append("  name \"").append(d.name).append("\"");
        if (!d.uuids.isEmpty()) sb.append("  uuids ").append(d.uuids);
        if (!d.mfg.isEmpty()) sb.append("  mfg ").append(d.mfg);
        return sb.toString();
    }

    private void publish(boolean force) {
        String text = buildReport();
        latestReport = text;
        long now = System.currentTimeMillis();
        if (force || now - lastWrite >= 5000) {
            lastWrite = now;
            try {
                File dir = getExternalFilesDir(null);
                if (dir != null) {
                    FileWriter w = new FileWriter(new File(dir, "scan-results.txt"), false);
                    w.write(text);
                    w.close();
                }
            } catch (Exception ignored) { }
        }
    }

    private void endCycle() {
        publish(true);
        cycleRunning = false;
        final int gen = cycleGen;
        handler.postDelayed(() -> {
            // A new cycle may have started inside this window; only
            // stop the service if this is still the latest cycle.
            if (gen == cycleGen) {
                stopForeground(true);
                stopSelf();
            }
        }, 1500);
    }

    // ---------- service lifecycle ----------

    @Override
    public void onCreate() {
        super.onCreate();
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (Build.VERSION.SDK_INT >= 26 && nm != null) {
            nm.createNotificationChannel(new NotificationChannel(
                    "bleprobe", "BLE Probe", NotificationManager.IMPORTANCE_LOW));
        }
        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, "bleprobe")
                : new Notification.Builder(this);
        Notification n = b.setContentTitle("BLE Probe")
                .setContentText("Scanning / BS400 read in progress")
                .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
                .build();
        startForeground(14, n);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (cycleRunning) return START_NOT_STICKY;
        cycleRunning = true;
        cycleGen++;
        // Reset per-cycle state: a start landing in the previous
        // cycle's shutdown window must not inherit its readFinished,
        // scan results, or partial notification stream.
        readFinished = false;
        attempt = 0;
        targetAddr = null;
        synchronized (devs) { devs.clear(); }
        synchronized (tempi) { tempi.clear(); }
        synchronized (rawStream) { rawStream.reset(); }
        readStatus = "starting";
        publish(true);

        BluetoothManager mgr = (BluetoothManager) getSystemService(Context.BLUETOOTH_SERVICE);
        BluetoothAdapter adapter = mgr != null ? mgr.getAdapter() : null;
        if (adapter == null || !adapter.isEnabled()) {
            readStatus = "Bluetooth adapter missing or off";
            readFinished = true;
            endCycle();
            return START_NOT_STICKY;
        }
        scanner = adapter.getBluetoothLeScanner();
        if (scanner == null) {
            readStatus = "no LE scanner";
            readFinished = true;
            endCycle();
            return START_NOT_STICKY;
        }
        ScanSettings settings = new ScanSettings.Builder()
                .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
                .build();
        scanner.startScan(null, settings, callback);
        scanning = true;
        scanStart = System.currentTimeMillis();
        readStatus = "scanning (" + (SCAN_MS / 1000) + "s), then BS400 connect+read";
        publish(true);
        handler.postDelayed(this::stopScanAndRead, SCAN_MS);
        return START_NOT_STICKY;
    }

    private void stopScanAndRead() {
        if (scanning && scanner != null) {
            try { scanner.stopScan(callback); } catch (Exception ignored) { }
            scanning = false;
        }
        publish(true);
        startReadPhase();
    }

    @Override
    public void onDestroy() {
        if (scanning && scanner != null) {
            try { scanner.stopScan(callback); } catch (Exception ignored) { }
        }
        closeGatt();
        cycleRunning = false;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
