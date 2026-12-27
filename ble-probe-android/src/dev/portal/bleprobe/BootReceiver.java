package dev.portal.bleprobe;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;

public class BootReceiver extends BroadcastReceiver {
    // v1.4 boot-start (Dec 16, 2026): a foreground service does not restart
    // after a reboot by itself, so BOOT_COMPLETED starts ProbeService and
    // the Mini's BS400 polling self-restores after a reboot.
    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || !Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())) return;
        Intent svc = new Intent(context, ProbeService.class);
        if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(svc);
        else context.startService(svc);
    }
}
