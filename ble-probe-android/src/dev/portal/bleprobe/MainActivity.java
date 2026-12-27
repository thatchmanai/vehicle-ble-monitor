package dev.portal.bleprobe;

import android.app.Activity;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.widget.ScrollView;
import android.widget.TextView;

public class MainActivity extends Activity {

    // v1.4: the activity is only a launcher + viewer. All Bluetooth work runs
    // in ProbeService (a foreground service), so the cycle keeps going while
    // Stillwatch or anything else is on screen. Opening this app starts a
    // cycle if one is not already running, then shows the live report.

    private TextView view;
    private final Handler handler = new Handler();
    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            view.setText(ProbeService.latestReport);
            handler.postDelayed(this, 1000);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        view = new TextView(this);
        view.setTextSize(12);
        view.setPadding(32, 32, 32, 32);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(view);
        setContentView(scroll);
        view.setText("BLE Probe v1.4 - starting service...");

        Intent svc = new Intent(this, ProbeService.class);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc);
        else startService(svc);
    }

    @Override
    protected void onResume() {
        super.onResume();
        handler.post(tick);
    }

    @Override
    protected void onPause() {
        handler.removeCallbacks(tick);
        super.onPause();
    }
}
