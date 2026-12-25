package com.mangjuan.reader;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.animation.DecelerateInterpolator;
import android.webkit.CookieManager;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.Button;
import android.widget.ScrollView;
import android.widget.TextView;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.Locale;

/**
 * 独立版：进程内起 Python 引擎（127.0.0.1:8765），页面与源清单从 assets 拷到私有目录。
 * 3.7 起加原生启动页与底部导航，阅读器页自动让位给正文，不再是一整块浏览器。
 */
public class MainActivity extends Activity {

    private static final String LOCAL = "http://127.0.0.1:8765/";

    private static final String BG = "#080B0E";
    private static final String SURFACE = "#0C1216";
    private static final String ACCENT = "#6EF2C4";
    private static final String MUTED = "#7E9392";

    private WebView web;
    private TextView status;
    private LinearLayout navBar;
    private FrameLayout splash;
    private boolean splashHidden = false;
    private boolean autoUpdateChecked = false;
    // 5.0.0-alpha.11：返回键判定进行中标记，避免 JS 异步回调回来前重复按键导致双退章/双退出。
    private boolean backPending = false;
    private Runnable backTimeoutRunnable;
    private final Handler handler = new Handler(Looper.getMainLooper());

    /** 给更新器派发网页进度事件用。 */
    public WebView webView() {
        return web;
    }

    @Override
    protected void onResume() {
        super.onResume();
        NetworkMonitor.refresh(getApplicationContext());
        // 回到前台恢复 WebView 计时器/动画；不在前台时挂起，减少后台卡顿与耗电。
        if (web != null) web.onResume();
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (web != null) web.onPause();
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        BootLog.stage(this, "MainActivity.onCreate");
        boolean forced = getIntent() != null
                && (getIntent().getBooleanExtra("force_normal", false)
                || getIntent().getBooleanExtra("compat_mode", false));
        final boolean compat = (getIntent() != null
                && getIntent().getBooleanExtra("compat_mode", false))
                || getSharedPreferences("mangjuan-boot", MODE_PRIVATE).getBoolean("compat", false);
        if (App.unfinishedRun() && !forced) {
            BootLog.stage(this, "previous run unfinished -> RecoveryActivity");
            startActivity(new Intent(this, RecoveryActivity.class));
            finish();
            return;
        }
        if (forced) {
            // 从恢复页点「正常启动」：重新写下运行标记，再崩还能回到恢复页
            App.markRunning(this);
            BootLog.stage(this, "forced normal start");
        }
        getWindow().setStatusBarColor(Color.parseColor(BG));
        getWindow().setNavigationBarColor(Color.parseColor(BG));

        try {
            WebBridge.init(this);
        } catch (Throwable ignored) {
            // 网页桥只影响「用真浏览器抓源」，坏了不该拖死整个应用
        }
        try {
            MlKitTranslator.init(this);
        } catch (Throwable ignored) {
            // 端侧翻译是可选能力，初始化失败就退回到纯阅读
        }
        BootLog.stage(this, "native init done");
        // 不在启动时请求通知权限：部分兼容层（如卓易通）在这里弹完框就杀进程。
        // 改由设置页在用户点「开启更新提醒」时再申请。

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor(BG));

        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setBackgroundColor(Color.parseColor(BG));

        status = new TextView(this);
        status.setTextColor(Color.parseColor(MUTED));
        status.setTextSize(10);
        status.setPadding(dp(14), dp(4), dp(14), dp(4));
        status.setVisibility(View.GONE);
        content.addView(status, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        try {
            BootLog.stage(this, "creating WebView");
            web = new WebView(this);
            // 记录系统 WebView 包名/版本；OEM 缺 WebView 或包不可用时由 Diagnostics 暴露，
            // 避免把“无 WebView”误判成引擎崩溃。
            try {
                android.content.pm.PackageInfo wv = WebView.getCurrentWebViewPackage();
                BootLog.stage(this, "WebView created, provider="
                        + (wv == null ? "none" : wv.packageName + " " + wv.versionName));
            } catch (Throwable probe) {
                BootLog.stage(this, "WebView provider probe: " + probe.getClass().getSimpleName());
            }
        } catch (Throwable error) {
            // 容器没有 Android System WebView 时 new WebView 会直接抛异常。
            // 这里不崩，给一个可复制的原生说明页。
            BootLog.stage(this, "WebView create FAILED " + error);
            showNoWebView(error);
            return;
        }
        web.setBackgroundColor(Color.parseColor(BG));
        if (compat) {
            // 部分兼容层的 WebView 硬件合成会直接把渲染进程带走；软件层先保证能显示
            web.setLayerType(View.LAYER_TYPE_SOFTWARE, null);
            BootLog.stage(this, "compat mode: software WebView");
        }
        content.addView(web, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        navBar = buildNavBar();
        // 旧的 Android 原生底栏不再挂载：网页端已经有液态玻璃 Dock，
        // 两套导航同时出现会重复，也会在书架页误把底栏隐藏。
        navBar.setVisibility(View.GONE);

        root.addView(content, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        splash = buildSplash();
        root.addView(splash, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);
        // 桥接临时视图挂到窗口根布局（GONE），避免 detached WebView 复用触发 Chromium 崩溃。
        WebBridge.attachBridge(root);

        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        // 主界面只加载本机 127.0.0.1 引擎；混合内容策略保留为允许，是因为阅读器图片
        // 经本机引擎代理返回，避免误拦引擎侧回源；主界面不会导航到任何站外地址。
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        // 凭据隔离：UI 页只加载本地引擎；不保存表单/密码，关闭第三方 cookie，
        // 不开放文件/内容访问，不允许页面自动弹新窗。
        settings.setSaveFormData(false);
        settings.setSavePassword(false);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setSupportMultipleWindows(false);
        // 不使用定位能力：显式关闭，避免页面触发定位授权弹窗（minSdk 24 兼容）。
        settings.setGeolocationEnabled(false);
        // 安全浏览显式开启（API 26+；低版本 WebView 无此开关，保持默认）。
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            settings.setSafeBrowsingEnabled(true);
        }
        settings.setUserAgentString(settings.getUserAgentString() + " MangjuanApp/" + UpdateChecker.versionName(this));
        web.addJavascriptInterface(new UpdateChecker.Bridge(this), "MjUpdate");
        web.addJavascriptInterface(new LoginBridge(this), "MjLogin");
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String scheme = uri == null ? "" : (uri.getScheme() == null ? "" : uri.getScheme());
                String host = uri == null ? "" : (uri.getHost() == null ? "" : uri.getHost());
                boolean local = ("http".equals(scheme) || "https".equals(scheme))
                        && ("127.0.0.1".equals(host) || "localhost".equals(host));
                if (!local) {
                    BootLog.stage(MainActivity.this, "block external navigation: " + uri);
                    return true;
                }
                return false;
            }

            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                BootLog.stage(MainActivity.this, "onPageStarted " + url);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (url == null) return;
                BootLog.stage(MainActivity.this, "onPageFinished " + url);
                hideSplash();
                status.setVisibility(View.GONE);
                updateNav(url);
                if (!autoUpdateChecked && url.startsWith(LOCAL)) {
                    autoUpdateChecked = true;
                    handler.postDelayed(() -> UpdateChecker.maybeCheck(MainActivity.this), 1800);
                }
                if (!PythonState.started()) return;
                handler.postDelayed(() -> App.markHealthy(MainActivity.this), 15000);
            }

            @Override
            public void onReceivedError(WebView view, int code, String description, String failing) {
                BootLog.stage(MainActivity.this, "onReceivedError " + code + " " + description + " " + failing);
                hideSplash();
                status.setVisibility(View.VISIBLE);
                status.setText("引擎页面加载失败（" + code + " " + description + "）· 点此重试");
                status.setOnClickListener(v -> {
                    status.setText("重新加载中 …");
                    web.loadUrl(LOCAL);
                });
            }
        });

        BootLog.stage(this, "WebView configured, starting engine");
        startPythonThenLoad();
    }

    // ---------------------------------------------------------------- 原生外壳

    private FrameLayout buildSplash() {
        FrameLayout layer = new FrameLayout(this);
        GradientDrawable background = new GradientDrawable(
                GradientDrawable.Orientation.TL_BR,
                new int[]{Color.parseColor("#08110F"), Color.parseColor("#050708"), Color.parseColor("#0B1A16")});
        layer.setBackground(background);

        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setGravity(Gravity.CENTER_HORIZONTAL);

        TextView badge = new TextView(this);
        badge.setText("漫");
        badge.setTextColor(Color.parseColor("#042019"));
        badge.setTextSize(34);
        badge.setGravity(Gravity.CENTER);
        GradientDrawable badgeBg = new GradientDrawable(
                GradientDrawable.Orientation.TL_BR,
                new int[]{Color.parseColor("#9DFFD9"), Color.parseColor("#4FD8A8")});
        badgeBg.setCornerRadius(dp(20));
        badge.setBackground(badgeBg);
        column.addView(badge, new LinearLayout.LayoutParams(dp(72), dp(72)));

        TextView name = new TextView(this);
        name.setText("漫卷");
        name.setTextColor(Color.parseColor("#E9F2F1"));
        name.setTextSize(24);
        name.setLetterSpacing(0.08f);
        name.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams nameParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        nameParams.topMargin = dp(18);
        column.addView(name, nameParams);

        TextView tagline = new TextView(this);
        tagline.setText("漫画 · 轻小说 · 全源聚合");
        tagline.setTextColor(Color.parseColor(MUTED));
        tagline.setTextSize(11);
        tagline.setLetterSpacing(0.12f);
        tagline.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams tagParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tagParams.topMargin = dp(9);
        column.addView(tagline, tagParams);

        TextView boot = new TextView(this);
        boot.setText("本机引擎启动中 …");
        boot.setTextColor(Color.parseColor("#5E7A73"));
        boot.setTextSize(10);
        boot.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams bootParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        bootParams.topMargin = dp(26);
        column.addView(boot, bootParams);

        FrameLayout.LayoutParams columnParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        columnParams.gravity = Gravity.CENTER;
        layer.addView(column, columnParams);

        TextView version = new TextView(this);
        version.setText(UpdateChecker.versionName(this) + " · 本地运行，不上传任何阅读记录");
        version.setTextColor(Color.parseColor("#45605A"));
        version.setTextSize(9);
        version.setLetterSpacing(0.08f);
        FrameLayout.LayoutParams versionParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        versionParams.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        versionParams.bottomMargin = dp(34);
        layer.addView(version, versionParams);
        return layer;
    }

    private LinearLayout buildNavBar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor(SURFACE));
        bg.setStroke(dp(1), Color.parseColor("#152024"));
        bar.setBackground(bg);
        bar.setPadding(dp(6), dp(4), dp(6), dp(4));

        bar.addView(navItem("◈", "首页", "/"), weight());
        bar.addView(navItem("▤", "书架", "/reader"), weight());
        bar.addView(navItem("⧉", "聚合", "/merge"), weight());
        bar.addView(navItem("⚙", "设置", "/settings"), weight());
        return bar;
    }

    private LinearLayout.LayoutParams weight() {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.MATCH_PARENT, 1f);
        params.setMargins(dp(2), 0, dp(2), 0);
        return params;
    }

    private LinearLayout navItem(String icon, String label, String path) {
        LinearLayout item = new LinearLayout(this);
        item.setOrientation(LinearLayout.VERTICAL);
        item.setGravity(Gravity.CENTER);
        item.setTag(path);
        item.setClickable(true);
        item.setFocusable(true);
        TypedValue ripple = new TypedValue();
        getTheme().resolveAttribute(android.R.attr.selectableItemBackgroundBorderless, ripple, true);
        item.setBackgroundResource(ripple.resourceId);

        TextView iconView = new TextView(this);
        iconView.setText(icon);
        iconView.setTextSize(17);
        iconView.setGravity(Gravity.CENTER);
        item.addView(iconView);

        TextView labelView = new TextView(this);
        labelView.setText(label);
        labelView.setTextSize(9);
        labelView.setLetterSpacing(0.08f);
        labelView.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams labelParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        labelParams.topMargin = dp(1);
        item.addView(labelView, labelParams);

        item.setOnClickListener(v -> {
            navigate(path);
            selectNav(path);
            item.animate().scaleX(0.94f).scaleY(0.94f).setDuration(70)
                    .withEndAction(() -> item.animate().scaleX(1f).scaleY(1f).setDuration(160).start())
                    .start();
        });
        return item;
    }

    private void navigate(String path) {
        web.loadUrl("/".equals(path) ? LOCAL : LOCAL + path.substring(1));
    }

    private void selectNav(String path) {
        for (int i = 0; i < navBar.getChildCount(); i++) {
            View item = navBar.getChildAt(i);
            boolean active = path.equals(item.getTag());
            for (int j = 0; j < ((LinearLayout) item).getChildCount(); j++) {
                ((TextView) ((LinearLayout) item).getChildAt(j))
                        .setTextColor(Color.parseColor(active ? ACCENT : MUTED));
            }
            item.setAlpha(active ? 1f : 0.86f);
        }
    }

    private void updateNav(String url) {
        Uri uri = Uri.parse(url);
        String path = uri.getPath();
        if (path == null || path.isEmpty()) path = "/";
        // /reader 既可能是「书架」，也可能是带 source/url/local 的阅读器。
        // 只有带阅读参数的 /reader 才隐藏底栏；书架页必须保留导航。
        boolean readerRoute = path.equals("/reader")
                && (uri.getQueryParameter("source") != null
                || uri.getQueryParameter("url") != null
                || uri.getQueryParameter("local") != null);
        boolean reading = path.startsWith("/read") || path.startsWith("/preview") || readerRoute;
        navBar.setVisibility(reading ? View.GONE : View.VISIBLE);
        // "/".split("/") 在 Java 里返回空数组，直接取 [1] 就是这次首页闪退的根因
        String base = path.startsWith("/") ? path.substring(1) : path;
        int slash = base.indexOf('/');
        if (slash >= 0) base = base.substring(0, slash);
        selectNav("/" + base);
    }

    private void hideSplash() {
        if (splashHidden) return;
        splashHidden = true;
        splash.animate().alpha(0f).setDuration(420).setInterpolator(new DecelerateInterpolator())
                .withEndAction(() -> splash.setVisibility(View.GONE)).start();
    }

    private void requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            try {
                requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 7);
            } catch (Throwable ignored) {
                // 兼容层里权限控制器可能不存在，失败就静默，不能因此崩溃
            }
        }
    }

    /** 由设置页「开启更新提醒」调用：只启用首页更新卡，不申请系统通知权限。
     *  鸿蒙「卓易通」等兼容层在弹出通知授权框后会直接杀进程，权限申请反而成了闪退触发器。 */
    public void askNotifications() {
        try {
            android.widget.Toast.makeText(this,
                    "更新提醒已开启：有新版会在首页显示下载入口",
                    android.widget.Toast.LENGTH_SHORT).show();
        } catch (Throwable ignored) {
        }
    }

    /** WebView 不可用时：原生说明页，带诊断信息和复制按钮。 */
    private void showNoWebView(Throwable error) {
        BootLog.stage(this, "showNoWebView");
        FrameLayout fallback = new FrameLayout(this);
        fallback.setBackgroundColor(Color.parseColor(BG));

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(20), dp(28), dp(20), dp(24));

        TextView title = new TextView(this);
        title.setText("这个运行环境没有可用的 WebView");
        title.setTextColor(Color.parseColor("#E9F2F1"));
        title.setTextSize(20);
        column.addView(title);

        TextView lead = new TextView(this);
        lead.setText("漫卷的界面由系统 Android WebView 渲染。当前容器没有提供它（或初始化失败），"
                + "所以界面打不开，但进程没有崩。下面是可以复制的诊断信息。");
        lead.setTextColor(Color.parseColor(MUTED));
        lead.setTextSize(12);
        lead.setPadding(0, dp(8), 0, dp(14));
        column.addView(lead);

        String detail = Diagnostics.summary(this) + "\n\n"
                + (error == null ? "" : android.util.Log.getStackTraceString(error));
        TextView body = new TextView(this);
        body.setText(detail);
        body.setTextColor(Color.parseColor("#B9CBC7"));
        body.setTextSize(11);
        body.setTypeface(android.graphics.Typeface.MONOSPACE);
        body.setTextIsSelectable(true);
        GradientDrawable box = new GradientDrawable();
        box.setColor(Color.parseColor("#0C1216"));
        box.setCornerRadius(dp(10));
        box.setStroke(dp(1), Color.parseColor("#152024"));
        body.setBackground(box);
        body.setPadding(dp(12), dp(12), dp(12), dp(12));
        column.addView(body);

        Button copy = new Button(this);
        copy.setText("复制诊断信息");
        copy.setAllCaps(false);
        copy.setOnClickListener(v -> {
            android.content.ClipboardManager clipboard =
                    (android.content.ClipboardManager) getSystemService(android.content.Context.CLIPBOARD_SERVICE);
            if (clipboard != null) {
                clipboard.setPrimaryClip(android.content.ClipData.newPlainText("漫卷诊断", detail));
                android.widget.Toast.makeText(this, "已复制", android.widget.Toast.LENGTH_SHORT).show();
            }
        });
        LinearLayout.LayoutParams copyParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        copyParams.topMargin = dp(14);
        column.addView(copy, copyParams);

        scroll.addView(column);
        fallback.addView(scroll, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(fallback);
        App.markHealthy(this);
    }

    // ---------------------------------------------------------------- Python 引擎

    private void startPythonThenLoad() {
        new Thread(() -> {
            boolean failed = false;
            boolean unrecoverable = false;
            boolean pythonEntered = false;
            String headline = "";
            String detail = "";
            try {
                BootLog.stage(this, "engine thread start");
                // Chaquopy 失败态无法原地恢复：再碰 Python.start 只会抛二次包装异常，
                // 首异常堆栈已经在第一次失败时落盘，这里直接走进程重启提示。
                if (PythonState.unrecoverable()) {
                    BootLog.stage(this, "PythonState unrecoverable -> skip in-process retry");
                    throw new IllegalStateException("Python runtime already failed in this process; restart required");
                }
                File rootDir = new File(getFilesDir(), "app");
                BootLog.stage(this, "syncAssets start");
                syncAssets(rootDir);
                BootLog.stage(this, "syncAssets done");
                if (!Python.isStarted()) {
                    BootLog.stage(this, "Python.start start");
                    pythonEntered = true;
                    Python.start(new AndroidPlatform(getApplicationContext()));
                    BootLog.stage(this, "Python.start done");
                }
                BootLog.stage(this, "engine.start start");
                Python.getInstance().getModule("engine")
                        .callAttr("start", rootDir.getAbsolutePath(), rootDir.getAbsolutePath());
                BootLog.stage(this, "engine.start done");
                PythonState.ok();
                NetworkMonitor.start(getApplicationContext());
            } catch (Throwable error) {
                failed = true;
                // Python.start 已尝试但仍未起来，或命中 Chaquopy 二次包装：本进程内不可重试。
                // 资源拷贝/引擎模块失败且 Python 已起来时，保留原地重试的余地。
                unrecoverable = (pythonEntered && !Python.isStarted()) || isPreviouslyFailed(error);
                EngineError.record(this, error, "startPythonThenLoad");
                PythonState.fail(error, unrecoverable);
                headline = PythonState.error();
                detail = EngineError.lastError(this);
            }
            final boolean broke = failed;
            final boolean dead = unrecoverable;
            final String head = headline;
            final String full = detail;
            handler.post(() -> {
                hideSplash();
                if (broke) {
                    showEngineFailure(head, full, dead);
                    return;
                }
                BootLog.stage(this, "loading " + LOCAL);
                web.loadUrl(LOCAL);
            });
        }).start();
    }

    /** Chaquopy 对二次启动失败抛的包装异常，消息里带 "previously failed"。 */
    private static boolean isPreviouslyFailed(Throwable error) {
        Throwable current = error;
        while (current != null) {
            String message = current.getMessage();
            if (message != null && message.toLowerCase(Locale.US).contains("previously failed")) {
                return true;
            }
            current = current.getCause();
        }
        return false;
    }

    /** 引擎启动失败原生页：首异常关键消息 + 完整可复制堆栈；失败态走进程重启，不假启动。 */
    private void showEngineFailure(String headline, String detail, boolean unrecoverable) {
        BootLog.stage(this, "showEngineFailure unrecoverable=" + unrecoverable);
        FrameLayout fallback = new FrameLayout(this);
        fallback.setBackgroundColor(Color.parseColor(BG));

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(20), dp(28), dp(20), dp(24));

        TextView title = new TextView(this);
        title.setText("本机引擎启动失败");
        title.setTextColor(Color.parseColor("#E9F2F1"));
        title.setTextSize(20);
        column.addView(title);

        TextView lead = new TextView(this);
        lead.setText(unrecoverable
                ? "Python 运行时已进入不可重试状态，原地重试只会再次失败。请重启进程后再试；"
                        + "上次失败的完整堆栈已保留在下面的诊断信息里。"
                : "引擎启动失败，可重启进程后重试；首异常与完整堆栈见下面的诊断信息。");
        lead.setTextColor(Color.parseColor(MUTED));
        lead.setTextSize(12);
        lead.setPadding(0, dp(8), 0, dp(14));
        column.addView(lead);

        TextView headView = new TextView(this);
        headView.setText(headline == null || headline.isEmpty() ? "（无首异常信息）" : headline);
        headView.setTextColor(Color.parseColor("#6EF2C4"));
        headView.setTextSize(13);
        headView.setTypeface(android.graphics.Typeface.MONOSPACE);
        headView.setTextIsSelectable(true);
        column.addView(headView);

        String body = Diagnostics.summary(this) + "\n\n" + (detail == null ? "" : detail);
        TextView detailView = new TextView(this);
        detailView.setText(body);
        detailView.setTextColor(Color.parseColor("#B9CBC7"));
        detailView.setTextSize(11);
        detailView.setTypeface(android.graphics.Typeface.MONOSPACE);
        detailView.setTextIsSelectable(true);
        GradientDrawable box = new GradientDrawable();
        box.setColor(Color.parseColor("#0C1216"));
        box.setCornerRadius(dp(10));
        box.setStroke(dp(1), Color.parseColor("#152024"));
        detailView.setBackground(box);
        detailView.setPadding(dp(12), dp(12), dp(12), dp(12));
        LinearLayout.LayoutParams boxParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        boxParams.topMargin = dp(12);
        column.addView(detailView, boxParams);

        Button copy = new Button(this);
        copy.setText("复制诊断信息");
        copy.setAllCaps(false);
        copy.setOnClickListener(v -> {
            android.content.ClipboardManager clipboard =
                    (android.content.ClipboardManager) getSystemService(android.content.Context.CLIPBOARD_SERVICE);
            if (clipboard != null) {
                clipboard.setPrimaryClip(android.content.ClipData.newPlainText("漫卷引擎诊断", body));
                android.widget.Toast.makeText(this, "已复制", android.widget.Toast.LENGTH_SHORT).show();
            }
        });
        LinearLayout.LayoutParams copyParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        copyParams.topMargin = dp(14);
        column.addView(copy, copyParams);

        Button restart = new Button(this);
        restart.setText(unrecoverable ? "重启进程后重试" : "重启进程并重试");
        restart.setAllCaps(false);
        restart.setOnClickListener(v -> restartProcess());
        LinearLayout.LayoutParams restartParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        restartParams.topMargin = dp(8);
        column.addView(restart, restartParams);

        Button exit = new Button(this);
        exit.setText("退出");
        exit.setAllCaps(false);
        exit.setOnClickListener(v -> finish());
        LinearLayout.LayoutParams exitParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        exitParams.topMargin = dp(8);
        column.addView(exit, exitParams);

        scroll.addView(column);
        fallback.addView(scroll, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(fallback);
    }

    /** 重启整个进程：上次失败的日志/堆栈保留在私有目录，不在此处清空。 */
    private void restartProcess() {
        BootLog.stage(this, "engine failure -> restarting process, unrecoverable="
                + PythonState.unrecoverable());
        try {
            Intent intent = new Intent(this, MainActivity.class);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            startActivity(intent);
        } catch (Throwable ignored) {
        }
        android.os.Process.killProcess(android.os.Process.myPid());
        System.exit(10);
    }

    /** 把 assets/webroot/**（原版前端）与 assets/data/**（书目/源清单）拷到私有目录同一层。 */
    private boolean hasAsset(File root, String path) {
        File file = new File(root, path);
        return file.isFile() && file.length() > 0;
    }

    private boolean assetsReady(File root) {
        for (String path : new String[]{"index.html", "reader.html", "reader.js", "reader.css"}) {
            if (!hasAsset(root, path)) return false;
        }
        for (String name : new String[]{"catalog", "publisher-catalogs"}) {
            if (!hasAsset(root, name + ".json.gz") && !hasAsset(root, name + ".gzdata")) return false;
        }
        return true;
    }

    private void syncAssets(File rootDir) throws IOException {
        File stamp = new File(rootDir, ".assets.stamp");
        String want = "apk-" + UpdateChecker.currentVersion(this);
        if (stamp.isFile() && want.equals(readText(stamp)) && assetsReady(rootDir)) return;
        copyTree("webroot", rootDir);
        copyTree("data", rootDir);
        if (!assetsReady(rootDir)) throw new IOException("阅读器资源不完整，请重试");
        writeText(stamp, want);
    }

    private void copyTree(String assetPath, File target) throws IOException {
        String[] children = getAssets().list(assetPath);
        if (children == null) return;
        if (!target.isDirectory() && !target.mkdirs()) throw new IOException("无法创建 " + target);
        for (String name : children) {
            String childAsset = assetPath + "/" + name;
            File child = new File(target, name);
            String[] grand = getAssets().list(childAsset);
            if (grand != null && grand.length > 0) {
                copyTree(childAsset, child);
            } else {
                try (InputStream in = getAssets().open(childAsset)) {
                    writeStream(in, child);
                }
            }
        }
    }

    private void writeStream(InputStream in, File target) throws IOException {
        File pending = File.createTempFile(".asset-", ".tmp", target.getParentFile());
        try {
            try (OutputStream out = new FileOutputStream(pending)) {
                byte[] buffer = new byte[32768];
                int read;
                while ((read = in.read(buffer)) != -1) out.write(buffer, 0, read);
            }
            android.system.Os.rename(pending.getPath(), target.getPath());
        } catch (android.system.ErrnoException e) {
            throw new IOException("无法更新 " + target.getName(), e);
        } finally {
            pending.delete();
        }
    }

    private String readText(File file) {
        try (InputStream in = new java.io.FileInputStream(file)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[256];
            int read;
            while ((read = in.read(buffer)) > 0) out.write(buffer, 0, read);
            return out.toString("UTF-8").trim();
        } catch (IOException error) {
            return "";
        }
    }

    private void writeText(File file, String text) throws IOException {
        if (file.getParentFile() != null) file.getParentFile().mkdirs();
        writeStream(new java.io.ByteArrayInputStream(text.getBytes("UTF-8")), file);
    }

    private int dp(int value) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value,
                getResources().getDisplayMetrics());
    }

    /**
     * 系统返回键（alpha.11 接线）：先把返回交给阅读器页内钩子
     * {@code window.MJReaderBack.handleBack()}。钩子已关闭浮层/退出框选时返回 true，
     * 本次返回被消费，不退章、不退出；钩子未处理（非阅读器页或无浮层）返回 false，
     * 回落既有 {@code canGoBack() → goBack()}，无可退历史时退出 Activity。
     *
     * 安全口径：注入的表达式是 Java 侧写死的固定调用，只调页内约定的钩子，
     * 不接受页面/网络传入任意 JS；主 WebView 只加载本机 127.0.0.1 引擎，
     * 不为此开放新的 JavascriptInterface。
     *
     * evaluateJavascript 回调是异步的：先置 backPending 占位，回调（或超时兜底）
     * 再决定走消费还是历史返回；回调丢失时由 260ms 超时兜底走既有路径，返回键不卡死。
     */
    @Override
    public void onBackPressed() {
        if (web == null) {
            super.onBackPressed();
            return;
        }
        if (backPending) {
            // 上一次返回键的页内判定尚未回来：忽略重复按键，交给回调/超时兜底。
            return;
        }
        backPending = true;
        backTimeoutRunnable = new Runnable() {
            @Override
            public void run() {
                if (backPending) finishBack(false);
            }
        };
        handler.postDelayed(backTimeoutRunnable, 260L);
        try {
            web.evaluateJavascript(
                    "(function(){try{"
                            + "return (window.MJReaderBack&&typeof window.MJReaderBack.handleBack==='function')"
                            + "?window.MJReaderBack.handleBack():false;}catch(e){return false;}})()",
                    raw -> finishBack(parseBoolResult(raw)));
        } catch (Throwable error) {
            backPending = false;
            legacyBack();
        }
    }

    /** JS 钩子消费了返回（关浮层/退出框选）→ 不退章；否则回落既有历史返回/退出。 */
    private void finishBack(boolean consumed) {
        if (!backPending) return;
        backPending = false;
        if (backTimeoutRunnable != null) handler.removeCallbacks(backTimeoutRunnable);
        backTimeoutRunnable = null;
        if (consumed) {
            BootLog.stage(this, "back: reader hook consumed");
            return;
        }
        legacyBack();
    }

    /** 既有返回链：WebView 有历史先 goBack，否则退出 Activity。 */
    private void legacyBack() {
        if (web != null && web.canGoBack()) {
            BootLog.stage(this, "back: web.goBack");
            web.goBack();
        } else {
            BootLog.stage(this, "back: finish");
            // 首页无浏览历史，用户主动按返回退出：这是正常退出而非崩溃/强杀。
            // 清掉 running 标记，避免下次启动被恢复页误判成“上次没正常完成”。
            App.clearRunning(this);
            super.onBackPressed();
        }
    }

    /** evaluateJavascript 回调字符串（"true"/"false" 或带引号）→ boolean；解析失败按未处理。 */
    private static boolean parseBoolResult(String raw) {
        if (raw == null) return false;
        String value = raw.trim();
        if (value.startsWith("\"") || value.startsWith("'")) value = value.substring(1);
        if (value.endsWith("\"") || value.endsWith("'")) value = value.substring(0, value.length() - 1);
        return "true".equalsIgnoreCase(value) || "1".equals(value);
    }

    @Override
    protected void onDestroy() {
        // 先摘掉主线程上挂着的延时回调（更新检查 / 健康标记 / 返回超时），
        // 避免 Activity 销毁后回调仍持有 Context/WebView 继续运行，造成泄漏或二次崩溃。
        handler.removeCallbacksAndMessages(null);
        super.onDestroy();
        // 释放桥接临时上下文（清缓存/cookie/存储并销毁桥接视图），再销毁 UI WebView。
        try {
            WebBridge.releaseSession();
        } catch (Throwable ignored) {
        }
        if (web != null) {
            web.destroy();
            web = null;
        }
    }
}




















