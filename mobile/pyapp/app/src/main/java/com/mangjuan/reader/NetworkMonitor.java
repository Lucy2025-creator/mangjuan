package com.mangjuan.reader;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.os.Build;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 把 Android 系统网络状态同步给本机 Python 引擎的离线队列：
 * Wi-Fi/以太网 -> wifi，蜂窝 -> cellular，无网络 -> offline，其他 -> any。
 * 不读取或上传任何网络内容；只 POST 127.0.0.1:8765/api/offline/network-mode。
 */
public final class NetworkMonitor {
    private static final String ENDPOINT = "http://127.0.0.1:8765/api/offline/network-mode";
    private static final ExecutorService EXEC = Executors.newSingleThreadExecutor();
    private static volatile boolean registered = false;
    private static volatile String lastMode = "";
    private static volatile String lastSentMode = "";

    private NetworkMonitor() {}

    public static void start(Context context) {
        final Context app = context.getApplicationContext();
        if (registered) {
            refresh(app);
            return;
        }
        registered = true;
        try {
            ConnectivityManager cm = (ConnectivityManager) app.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm != null) {
                NetworkRequest request = new NetworkRequest.Builder()
                        .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                        .build();
                cm.registerNetworkCallback(request, new ConnectivityManager.NetworkCallback() {
                    @Override public void onAvailable(Network network) { schedule(app, true); }
                    @Override public void onLost(Network network) { schedule(app, true); }
                    @Override public void onCapabilitiesChanged(Network network, NetworkCapabilities caps) { schedule(app, true); }
                });
            }
            BootLog.stage(app, "NetworkMonitor started");
        } catch (Throwable error) {
            BootLog.stage(app, "NetworkMonitor start FAILED " + error);
        }
        schedule(app, true);
    }

    /** 页面回到前台或引擎刚就绪时调用：重新探测并补发上一次失败的状态。 */
    public static void refresh(Context context) {
        schedule(context.getApplicationContext(), true);
    }

    private static void schedule(final Context app, final boolean detect) {
        EXEC.execute(() -> {
            String mode = detect ? detectMode(app) : lastMode;
            if (mode.equals(lastMode) && mode.equals(lastSentMode)) return;
            for (int attempt = 0; attempt < 6; attempt++) {
                if (sendMode(mode)) {
                    lastMode = mode;
                    lastSentMode = mode;
                    BootLog.stage(app, "NetworkMonitor mode=" + mode);
                    return;
                }
                try {
                    Thread.sleep(500);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        });
    }

    static String detectMode(Context context) {
        try {
            ConnectivityManager cm = (ConnectivityManager) context.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) return "any";
            if (Build.VERSION.SDK_INT >= 23) {
                Network active = cm.getActiveNetwork();
                if (active == null) return "offline";
                NetworkCapabilities caps = cm.getNetworkCapabilities(active);
                if (caps == null) return "any";
                if (!caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) return "offline";
                if (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                        || caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) return "wifi";
                if (caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) return "cellular";
                return "any";
            }
            return "any";
        } catch (Throwable error) {
            return "any";
        }
    }

    private static boolean sendMode(String mode) {
        HttpURLConnection connection = null;
        try {
            URL url = new URL(ENDPOINT);
            connection = (HttpURLConnection) url.openConnection();
            connection.setConnectTimeout(1200);
            connection.setReadTimeout(1800);
            connection.setRequestMethod("POST");
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", "application/json");
            connection.setRequestProperty("X-Mangjuan", "reader");
            byte[] body = ("{\"mode\":\"" + mode + "\"}").getBytes(StandardCharsets.UTF_8);
            connection.setFixedLengthStreamingMode(body.length);
            try (OutputStream output = connection.getOutputStream()) {
                output.write(body);
            }
            int code = connection.getResponseCode();
            return code >= 200 && code < 300;
        } catch (Throwable error) {
            return false;
        } finally {
            if (connection != null) connection.disconnect();
        }
    }
}