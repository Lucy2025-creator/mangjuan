package com.mangjuan.reader;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * 内嵌站点登录页（5.0.0-alpha.14）。
 *
 * 边界：
 * - 只加载用户在登录页手动打开的 http(s) 站点；凭据由用户手动输入 / 扫码，本视图不注入
 *   任何读取密码框、表单或绕过验证码 / 付费墙 / DRM 的脚本。
 * - 登录完成后，原生侧只回读 CookieManager 中的 Cookie 与 localStorage 快照，交给后端
 *   {@code /api/site-login/cookie} 持久化；不记录密码明文。
 * - 取消 / 退出不清空站点会话（退出清空由 Web 侧「退出」走 {@code /api/site-login/logout}）。
 */
public final class LoginActivity extends Activity {
    private static final String TAG = "LoginActivity";
    private static final String ENGINE = "http://127.0.0.1:8765";

    public static final String EXTRA_ID = "id";
    public static final String EXTRA_NAME = "name";
    public static final String EXTRA_HOME = "home";
    public static final String EXTRA_KIND = "kind";
    public static final String EXTRA_URL = "url";

    private WebView web;
    private Button done;
    private String siteId, siteName, siteHome, siteKind, startUrl;
    private String capturedCookies = "";
    private String capturedStorage = "{}";
    private final Handler main = new Handler(Looper.getMainLooper());

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        Intent intent = getIntent();
        siteId = intent.getStringExtra(EXTRA_ID);
        siteName = intent.getStringExtra(EXTRA_NAME);
        siteHome = intent.getStringExtra(EXTRA_HOME);
        siteKind = intent.getStringExtra(EXTRA_KIND);
        startUrl = intent.getStringExtra(EXTRA_URL);
        if (siteId == null) siteId = "";
        if (siteName == null) siteName = "站点登录";
        if (siteKind == null) siteKind = "multi";
        if (siteHome == null) siteHome = "";
        if (startUrl == null || !startUrl.startsWith("http")) startUrl = siteHome;

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#16181d"));

        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(android.view.Gravity.CENTER_VERTICAL);
        int pad = dp(14);
        bar.setPadding(pad, dp(10), pad, dp(10));

        TextView title = new TextView(this);
        title.setText(siteName);
        title.setTextColor(Color.WHITE);
        title.setTextSize(16);
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        bar.addView(title, titleLp);

        Button cancel = new Button(this);
        cancel.setText("取消");
        cancel.setOnClickListener(v -> finish());
        done = new Button(this);
        done.setText("完成");
        done.setOnClickListener(v -> saveAndFinish());
        bar.addView(cancel);
        bar.addView(done);
        root.addView(bar, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        web = new WebView(this);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setSupportZoom(true);
        settings.setBuiltInZoomControls(true);
        settings.setMediaPlaybackRequiresUserGesture(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                captureSession(url);
            }
        });
        root.addView(web, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);

        if (startUrl != null && startUrl.startsWith("http")) {
            web.loadUrl(startUrl);
        } else {
            title.setText("缺少站点地址");
        }
    }

    /** 回读当前页 Cookie 与 localStorage，仅用于完成后交给后端持久化。 */
    private void captureSession(String url) {
        if (url == null) return;
        String cookies = CookieManager.getInstance().getCookie(url);
        capturedCookies = cookies == null ? "" : cookies;
        web.evaluateJavascript(
                "JSON.stringify(Object.keys(localStorage).reduce(function(o, k){"
                        + "try { o[k] = localStorage.getItem(k); } catch (e) {} return o; }, {}))",
                value -> {
                    if (value != null && value.startsWith("\"")) {
                        try {
                            capturedStorage = new org.json.JSONTokener(
                                    unquoteJs(value)).nextValue().toString();
                        } catch (Exception ignored) {
                            capturedStorage = "{}";
                        }
                    } else {
                        capturedStorage = value == null ? "{}" : value;
                    }
                });
    }

    private static String unquoteJs(String quoted) {
        // evaluateJavascript 返回的 JSON 字符串先解一层引号
        if (quoted.startsWith("\"") && quoted.endsWith("\"")) {
            quoted = quoted.substring(1, quoted.length() - 1);
        }
        return quoted.replace("\\\"", "\"").replace("\\\\", "\\");
    }

    private void saveAndFinish() {
        final String cookies = capturedCookies;
        final String storage = capturedStorage;
        done.setEnabled(false);
        new Thread(() -> {
            boolean ok = true;
            String error = "";
            try {
                JSONObject body = new JSONObject();
                body.put("id", siteId);
                body.put("name", siteName);
                body.put("home", siteHome);
                body.put("kind", siteKind);
                body.put("cookies", cookies);
                body.put("localStorage", new JSONObject(storage.isEmpty() ? "{}" : storage));
                postEngine("/api/site-login/cookie", body);
            } catch (Exception e) {
                ok = false;
                error = e.getMessage();
                Log.w(TAG, "save session failed: " + error);
            }
            final boolean saved = ok;
            final String savedError = error;
            main.post(() -> {
                if (!saved) {
                    Log.w(TAG, "session not saved: " + savedError);
                }
                finish();
            });
        }).start();
    }

    static String postEngine(String path, JSONObject body) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(ENGINE + path).openConnection();
        try {
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setConnectTimeout(5000);
            conn.setReadTimeout(8000);
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            conn.setRequestProperty("X-Mangjuan", "reader");
            byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
            try (OutputStream out = conn.getOutputStream()) {
                out.write(payload);
            }
            int code = conn.getResponseCode();
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            try (java.io.InputStream in = conn.getInputStream()) {
                byte[] b = new byte[4096];
                int n;
                while ((n = in.read(b)) > 0) buf.write(b, 0, n);
            }
            if (code >= 300) throw new Exception("engine HTTP " + code);
            return buf.toString("UTF-8");
        } finally {
            conn.disconnect();
        }
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        // 摘掉主线程上的回调（保存结果回写、evaluateJavascript 延续），避免销毁后继续触达 WebView。
        main.removeCallbacksAndMessages(null);
        if (web != null) {
            android.view.ViewGroup parent = (android.view.ViewGroup) web.getParent();
            if (parent != null) {
                parent.removeView(web);
            }
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }

    private int dp(int value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }
}
