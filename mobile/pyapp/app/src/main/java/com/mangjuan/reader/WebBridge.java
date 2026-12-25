package com.mangjuan.reader;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.view.View;
import android.view.ViewGroup;

import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.net.NetworkInterface;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

/**
 * 手机端 WebView 安全桥（给 Python 侧提供「真浏览器」能力）。
 *
 * alpha.9 安全约束（与 Python 侧 spa_bridge.py / webview_bridge.py 同一套口径）：
 *
 * 1. 导航白名单：Java 侧独立做协议 + host 校验，不依赖 Python 传入。非 http(s)、
 *    file:/javascript:/data:/content: 等协议一律拒绝；不在登记名单内的 host 不加载。
 *    名单基线来自随 APK 同步的 assets/data/sources-extra.json，Python 运行时还可
 *    通过 {@link #registerAllowHosts(String)} 追加登记 host。
 * 2. 固定只读提取器：对外只暴露注册表内函数（title_text / links / images），
 *    按名字索引；不开放通用 evaluate 出口。提取只读 DOM，不写页面、不触发登录/付费。
 * 3. 凭据隔离：桥接视图是独立临时上下文，不注册任何 JavascriptInterface，
 *    关闭第三方 cookie、表单保存、密码保存、文件/内容访问；会话结束清缓存/历史/
 *    表单/cookie 并销毁视图，不持久化凭据。
 * 4. 导航守卫：shouldOverrideUrlLoading 拦截非白名单主文档；shouldInterceptRequest
 *    中止非白名单第三方资源（跟踪/广告域名），未知协议不放行。
 *
 * 兼容：既有适配器仍走旧 {@link #fetch(String, String, long)} /
 * {@link #evalCurrent(String, long)} 通道（旧 JS 来自打包进 APK 的 Python 常量），
 * 旧通道同样先过 host + 协议校验；新代码应使用 {@link #fetchFixed} /
 * {@link #evalFixed}。
 *
 * 和 Playwright 的对应关系：
 *   page.goto(url)            -> loadUrl（先过白名单）
 *   wait_for_function(cond)    -> 注入 JS 自己 await 轮询，Java 只负责超时
 *   page.evaluate(js)          -> 固定提取器注册表内的函数
 */
public final class WebBridge {
    private static final String TAG = "WebBridge";
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final Object LOCK = new Object();
    private static Context appContext;
    private static Activity hostActivity;
    private static ViewGroup hostParent;
    private static WebView view;

    /** 登记允许的 host（小写）；基线来自 APK 资产，运行时可追加。Java 独立校验。 */
    private static final Set<String> ALLOW_HOSTS = new HashSet<>();

    /** 固定只读提取器注册表：名字 -> 浏览器端函数表达式（只读 DOM）。 */
    private static final Map<String, String> EXTRACTORS = new LinkedHashMap<>();

    // alpha.10 诊断缓冲：记录被守卫拦截的资源、页面/资源错误、最近导航与 load 事件，
    // 供 diagnostics() 在不开放任意 JS 的前提下定位超时/阻塞点。仅内存临时记录。
    private static final int DIAG_CAP = 60;
    private static final List<String> blockedResources =
            Collections.synchronizedList(new ArrayList<String>());
    private static final List<String> loadErrors =
            Collections.synchronizedList(new ArrayList<String>());
    private static volatile String lastUrl = "";
    private static volatile boolean loadFired = false;

    // alpha.10 阶段埋点（毫秒时间戳）：定位桥接调用卡在哪一步；诊断快照换算成年龄。
    private static volatile long stampLockEnter = 0L;
    private static volatile long stampLockExit = 0L;
    private static volatile long stampView = 0L;
    private static volatile long stampLoadUrl = 0L;
    private static volatile long stampInjected = 0L;
    private static volatile long stampResult = 0L;
    private static volatile long stampDeadline = 0L;
    private static final AtomicInteger activeCalls = new AtomicInteger(0);

    private static final String TITLE_TEXT_JS =
            "function(){"
                    + "var text=(document.body?document.body.innerText:'')||'';"
                    + "return {title:document.title||'',text_len:text.length,"
                    + "snippet:text.replace(/\\s+/g,' ').trim().slice(0,240)};"
                    + "}";

    private static final String LINKS_JS =
            "function(){"
                    + "var links=[].slice.call(document.querySelectorAll('a[href]'));"
                    + "return links.slice(0,80).map(function(a){"
                    + "return {title:(a.textContent||'').trim().slice(0,60),url:a.href,"
                    + "image:(a.querySelector('img')||{}).src||''};"
                    + "}).filter(function(x){return x.title&&x.url.indexOf('http')===0;});"
                    + "}";

    private static final String IMAGES_JS =
            "function(){"
                    + "var imgs=[].slice.call(document.querySelectorAll('img'));"
                    + "return imgs.map(function(img){"
                    + "return img.dataset.src||img.src||img.currentSrc||'';"
                    + "}).filter(function(s){return s.indexOf('http')===0;}).slice(0,50);"
                    + "}";

    // 小说章节正文（只读 DOM）：取正文容器内段落，去重并剔除父子包含的重复段。
    private static final String BODY_TEXT_JS =
            "function(){"
                    + "var root=document.querySelector('.md-content')||document.querySelector('.reading-content')"
                    + "||document.querySelector('.entry-content')||document.body;"
                    + "var raw=[].slice.call(root.querySelectorAll('p, div[dir]'));"
                    + "var seen={},rawParas=[];"
                    + "for(var i=0;i<raw.length;i++){"
                    + "var t=(raw[i].textContent||'').replace(/\\s+/g,' ').trim();"
                    + "if(t&&!seen[t]){seen[t]=1;rawParas.push(t);}}"
                    + "var out=[];"
                    + "for(var j=0;j<rawParas.length;j++){var nested=false;"
                    + "for(var k=0;k<rawParas.length;k++){"
                    + "if(k!==j&&rawParas[k].length>rawParas[j].length&&rawParas[k].indexOf(rawParas[j])>=0){nested=true;break;}}"
                    + "if(!nested){out.push(rawParas[j]);}}"
                    + "if(!root){return {title:document.title||'',paragraphs:[],text:'',para_len:0};}"
                    + "return {title:document.title||'',paragraphs:out,text:out.join('\\n'),para_len:out.length};"
                    + "}";

    // alpha.10 诊断快照（只读 DOM，不接受调用方脚本）：供定位 readyState/导航/正文阻塞点。
    private static final String DIAG_JS =
            "(function(){"
                    + "var text=(document.body?document.body.innerText:'')||'';"
                    + "return JSON.stringify({readyState:document.readyState,href:location.href,"
                    + "title:document.title||'',text_len:text.length,"
                    + "snippet:text.replace(/\\s+/g,' ').trim().slice(0,240)});"
                    + "})()";

    static {
        EXTRACTORS.put("title_text", TITLE_TEXT_JS);
        EXTRACTORS.put("links", LINKS_JS);
        EXTRACTORS.put("images", IMAGES_JS);
        EXTRACTORS.put("body_text", BODY_TEXT_JS);
    }

    private WebBridge() {
    }

    /** 在 Application/Activity 启动时调一次。 */
    public static void init(Context ctx) {
        appContext = ctx.getApplicationContext();
        hostActivity = ctx instanceof Activity ? (Activity) ctx : null;
        loadAllowlistFromAssets();
    }

    /**
     * 把桥接视图挂到宿主窗口根布局（GONE、1x1）。detached WebView 跨导航复用会触发
     * Chromium partition_alloc 的 dangling raw_ptr 断言；挂载到窗口后生命周期才稳定。
     */
    public static void attachBridge(ViewGroup parent) {
        hostParent = parent;
        MAIN.post(() -> {
            try {
                ensureAttached();
            } catch (Throwable ignored) {
                // 挂载失败不拖死主流程
            }
        });
    }

    private static void ensureAttached() {
        if (view == null || hostParent == null) {
            return;
        }
        if (view.getParent() == null) {
            // INVISIBLE（非 GONE）：视图仍在窗口层级内被 Chromium 保留，避免离屏
            // 释放导致 unretained 指针悬挂；尺寸 1dp 不遮挡、不拦截触摸。
            view.setVisibility(View.INVISIBLE);
            hostParent.addView(view, new ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        }
    }

    /** Python 运行时追加登记 host（逗号/空白分隔）；Java 侧合并进本地白名单。 */
    public static synchronized void registerAllowHosts(String csv) {
        if (csv == null) {
            return;
        }
        for (String piece : csv.split("[,\\s]+")) {
            String host = piece.trim().toLowerCase(Locale.US);
            if (!host.isEmpty()) {
                ALLOW_HOSTS.add(host);
            }
        }
    }

    /** 桥接白名单规模（自检用）。 */
    public static synchronized int allowHostCount() {
        return ALLOW_HOSTS.size();
    }

    /** Python 侧先问一句能不能用，不能用就走原来的 HTTP/Playwright 分支。 */
    public static boolean isReady() {
        return appContext != null;
    }

    /**
     * 校验导航目标；返回 JSON：{ok, allowed, reason}。
     * 非 http(s) 协议、空主机、不在名单内的 host 一律 allowed=false。
     */
    public static String isUrlAllowed(String url) {
        JSONObject out = new JSONObject();
        try {
            String reason = validateUrl(url);
            out.put("ok", true);
            out.put("allowed", reason.isEmpty());
            out.put("reason", reason);
        } catch (Throwable error) {
            try {
                out.put("ok", false);
                out.put("allowed", false);
                out.put("reason", String.valueOf(error.getMessage() == null ? error : error.getMessage()));
            } catch (Throwable ignored) {
            }
        }
        return out.toString();
    }

    // ------------------------------------------------------------ 白名单校验

    private static String hostOf(String url) {
        if (url == null || url.trim().isEmpty()) {
            return "";
        }
        try {
            String host = Uri.parse(url.trim()).getHost();
            return host == null ? "" : host.toLowerCase(Locale.US);
        } catch (Throwable ignored) {
            return "";
        }
    }

    private static String validateUrl(String url) {
        if (url == null || url.trim().isEmpty()) {
            return "空地址";
        }
        Uri uri = Uri.parse(url.trim());
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.US);
        if (!scheme.equals("http") && !scheme.equals("https")) {
            return "非 http(s) 协议（" + scheme + "）";
        }
        String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase(Locale.US);
        if (host.isEmpty()) {
            return "缺少主机名";
        }
        if (!hostAllowed(host)) {
            return "域名不在桥接白名单（" + host + "）";
        }
        return "";
    }

    private static synchronized boolean hostAllowed(String host) {
        host = host.toLowerCase(Locale.US);
        if (host.isEmpty()) {
            return false;
        }
        for (String entry : ALLOW_HOSTS) {
            if (host.equals(entry) || host.endsWith("." + entry)) {
                return true;
            }
            // www.mingzw.net -> mingzw.net：裸域及其子域一并放行。
            String[] ep = entry.split("\\.");
            String bare = ep.length >= 3
                    ? ep[ep.length - 2] + "." + ep[ep.length - 1] : entry;
            if (host.equals(bare) || host.endsWith("." + bare)) {
                return true;
            }
            String[] parts = host.split("\\.");
            String parent = parts.length >= 2
                    ? parts[parts.length - 2] + "." + parts[parts.length - 1] : host;
            if (parent.equals(entry)) {
                return true;
            }
        }
        return false;
    }

    private static void loadAllowlistFromAssets() {
        if (appContext == null) {
            return;
        }
        try (InputStream in = appContext.getAssets().open("data/sources-extra.json")) {
            byte[] buf = new byte[in.available()];
            int n = in.read(buf);
            String raw = new String(buf, 0, Math.max(0, n), "UTF-8");
            Object parsed = new JSONTokener(raw).nextValue();
            List<Object> rows = new ArrayList<>();
            if (parsed instanceof JSONArray) {
                JSONArray arr = (JSONArray) parsed;
                for (int i = 0; i < arr.length(); i++) {
                    rows.add(arr.opt(i));
                }
            } else if (parsed instanceof JSONObject) {
                JSONObject obj = (JSONObject) parsed;
                Iterator<String> keys = obj.keys();
                while (keys.hasNext()) {
                    rows.add(obj.opt(keys.next()));
                }
            }
            for (Object row : rows) {
                if (!(row instanceof JSONObject)) {
                    continue;
                }
                JSONObject entry = (JSONObject) row;
                String home = entry.optString("home", "");
                String host = entry.optString("host", "");
                if (!host.isEmpty()) {
                    addHost(host);
                }
                if (!home.isEmpty()) {
                    Uri u = Uri.parse(home);
                    if (u.getHost() != null) {
                        addHost(u.getHost());
                    }
                }
            }
        } catch (Throwable ignored) {
            // 资产缺失时回退到运行时 Python 登记；不阻塞应用启动
        }
    }

    private static void addHost(String host) {
        if (host != null) {
            String h = host.trim().toLowerCase(Locale.US);
            if (!h.isEmpty()) {
                ALLOW_HOSTS.add(h);
            }
        }
    }

    private static synchronized boolean extractorKnown(String name) {
        return name != null && EXTRACTORS.containsKey(name);
    }

    // ------------------------------------------------------------ 视图与执行

    @SuppressLint("SetJavaScriptEnabled")
    private static WebView ensureView() {
        if (view != null) {
            return view;
        }
        WebView web = new WebView(hostActivity != null ? hostActivity : appContext);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        // 临时上下文：会话期内存 DOM 存储，releaseSession 时清空；不落数据库。
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(false);
        // 图片要真加载：漫画柜这类站靠 img.complete/naturalWidth 判断换页成功
        settings.setLoadsImagesAutomatically(true);
        settings.setBlockNetworkImage(false);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        // 凭据隔离：不保存表单/密码，关闭第三方 cookie，不开放文件/内容访问。
        settings.setSaveFormData(false);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            settings.setSavePassword(false);
        }
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        // 桥接视图不注册任何 JavascriptInterface。
        web.setWebViewClient(new GuardClient());
        // WebView 调试（DevTools/CDP）默认关闭；仅可调试构建或 alpha 测试通道开启，
        // 供双模拟器 smoke/M8 通过 CDP 读取真实 Dock 坐标与更新卡状态。
        // beta/稳定版（versionName 不含 -alpha）即使沿用调试证书也不会开放调试通道。
        boolean debuggable = appContext != null && (
                appContext.getApplicationInfo().flags
                        & android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0;
        boolean alphaChannel = false;
        try {
            if (appContext != null) {
                String vn = appContext.getPackageManager()
                        .getPackageInfo(appContext.getPackageName(), 0).versionName;
                alphaChannel = vn != null && vn.toLowerCase(java.util.Locale.ROOT).contains("-alpha");
            }
        } catch (Throwable ignored) { /* 版本名不可读时按非调试构建处理 */ }
        WebView.setWebContentsDebuggingEnabled(debuggable || alphaChannel);
        view = web;
        ensureAttached();
        return web;
    }

    /** js 必须是「函数表达式」：function(){...} / async function(){...} / () => {...}。 */
    private static String runner(String js) {
        return "(function(){"
                + "window.__MJ_RESULT=null;"
                + "try{"
                + "Promise.resolve((" + js + ")()).then("
                + "function(v){window.__MJ_RESULT=JSON.stringify({ok:true,value:v});},"
                + "function(e){window.__MJ_RESULT=JSON.stringify({ok:false,error:String(e&&e.message||e)});});"
                + "}catch(e){window.__MJ_RESULT=JSON.stringify({ok:false,error:String(e)});"
                + "}"
                + "})()";
    }

    private static String unquote(String raw) {
        if (raw == null) {
            return "";
        }
        try {
            Object value = new JSONTokener(raw).nextValue();
            return value == null ? "" : String.valueOf(value);
        } catch (Throwable ignored) {
            return "";
        }
    }

    private static String blockedJson(String reason) {
        try {
            return new JSONObject()
                    .put("ok", false)
                    .put("error", reason == null ? "" : reason)
                    .toString();
        } catch (Throwable ignored) {
            return "{\"ok\":false,\"error\":\"bridge error\"}";
        }
    }

    /**
     * 打开 url，跑一段可含 await 的 JS，把返回值（JSON 字符串）带回来。
     * 返回形如 {"ok":true,"value":...} 或 {"ok":false,"error":"..."}。
     *
     * @param internal true 时跳过白名单校验（仅自检 about:blank 内部使用）
     */
    private static String run(final String url, final String js, final long timeoutMs,
                              final boolean internal) {
        if (appContext == null) {
            return blockedJson("WebView 桥未初始化");
        }
        if (url != null && !internal) {
            String reason = validateUrl(url);
            if (!reason.isEmpty()) {
                return blockedJson(reason);
            }
        }
        synchronized (LOCK) {
            stampLockEnter = System.currentTimeMillis();
            activeCalls.incrementAndGet();
            final String targetHost = url == null ? "" : hostOf(url);
            try {
                final CountDownLatch finished = new CountDownLatch(1);
                final AtomicReference<String> result = new AtomicReference<>("");
                final long deadline = System.currentTimeMillis() + Math.max(5000L, timeoutMs);

                MAIN.post(() -> {
                    try {
                        final WebView web = ensureView();
                        stampView = System.currentTimeMillis();
                        final boolean[] injected = new boolean[]{url == null};
                        final Runnable[] poll = new Runnable[1];
                        poll[0] = new Runnable() {
                            @Override
                            public void run() {
                                if (System.currentTimeMillis() > deadline) {
                                    stampDeadline = System.currentTimeMillis();
                                    if (result.compareAndSet("", blockedJson("等待页面超时"))) {
                                        finished.countDown();
                                    }
                                    return;
                                }
                                if (!injected[0]) {
                                    // 先核对当前页 host 是否就是目标（允许同域重定向），
                                    // 避免上一页 DOM 尚未替换时把陈旧内容当成新页结果。
                                    web.evaluateJavascript(
                                            "JSON.stringify({rs:document.readyState,href:location.href})",
                                            raw -> {
                                                String snapshot = unquote(raw);
                                                boolean ready = false;
                                                boolean hostOk = targetHost.isEmpty();
                                                try {
                                                    Object parsed = new JSONTokener(snapshot).nextValue();
                                                    if (parsed instanceof JSONObject) {
                                                        JSONObject obj = (JSONObject) parsed;
                                                        String rs = obj.optString("rs", "");
                                                        String href = obj.optString("href", "");
                                                        ready = rs.contains("interactive") || rs.contains("complete");
                                                        String curHost = hostOf(href);
                                                        hostOk = targetHost.isEmpty() || curHost.equals(targetHost)
                                                                || curHost.endsWith("." + targetHost);
                                                    }
                                                } catch (Throwable ignored) {
                                                    // 快照不可解析：继续等下一轮
                                                }
                                                if (ready && hostOk) {
                                                    injected[0] = true;
                                                    stampInjected = System.currentTimeMillis();
                                                    web.evaluateJavascript(runner(js), null);
                                                    MAIN.postDelayed(poll[0], 250);
                                                } else {
                                                    MAIN.postDelayed(poll[0], 400);
                                                }
                                            });
                                    return;
                                }
                                web.evaluateJavascript(
                                        "(window.__MJ_RESULT===null||window.__MJ_RESULT===undefined)?'':window.__MJ_RESULT",
                                        raw -> {
                                            String value = unquote(raw);
                                            boolean ready = !value.isEmpty();
                                            if (ready) {
                                                try {
                                                    Object parsed = new JSONTokener(value).nextValue();
                                                    Object inner = parsed;
                                                    if (parsed instanceof JSONObject
                                                            && ((JSONObject) parsed).has("value")) {
                                                        inner = ((JSONObject) parsed).opt("value");
                                                    }
                                                    if (inner instanceof JSONArray
                                                            && ((JSONArray) inner).length() == 0) {
                                                        ready = false;
                                                    } else if (inner instanceof JSONObject
                                                            && ((JSONObject) inner).length() == 0) {
                                                        ready = false;
                                                    } else if (inner instanceof JSONObject
                                                            && ((JSONObject) inner).optInt("text_len", -1) == 0) {
                                                        // title_text 提取器：正文仍为空，SPA 未渲染完，重试。
                                                        ready = false;
                                                    } else if (inner instanceof JSONObject
                                                            && ((JSONObject) inner).optInt("para_len", -1) == 0) {
                                                        // body_text 提取器：正文段落仍为空，SPA 未渲染完，重试。
                                                        ready = false;
                                                    }
                                                } catch (Throwable ignored) {
                                                    // 非 JSON 结构按就绪处理
                                                }
                                            }
                                            if (ready) {
                                                stampResult = System.currentTimeMillis();
                                                result.set(value);
                                                finished.countDown();
                                            } else {
                                                // SPA 壳尚未渲染：重放同一个只读提取器，等待正文出现，
                                                // 由 deadline 兜底；不引入任意 JS。
                                                web.evaluateJavascript(runner(js), null);
                                                MAIN.postDelayed(poll[0], 400);
                                            }
                                        });
                            }
                        };
                        if (url != null) {
                            stampLoadUrl = System.currentTimeMillis();
                            web.loadUrl(url);
                        } else {
                            web.evaluateJavascript(runner(js), null);
                        }
                        MAIN.postDelayed(poll[0], url != null ? 600 : 250);
                    } catch (Throwable error) {
                        result.set(blockedJson("WebView 启动失败：" + error));
                        finished.countDown();
                    }
                });

                try {
                    finished.await(Math.max(5000L, timeoutMs) + 8000L, TimeUnit.MILLISECONDS);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                }
                String value = result.get();
                return value == null || value.isEmpty() ? blockedJson("等待页面超时") : value;
            } finally {
                activeCalls.decrementAndGet();
                stampLockExit = System.currentTimeMillis();
                // 每次取页后销毁临时视图：不让同一个 WebView 跨多次导航复用，
                // 规避 Chromium 133 模拟器跨导航 unretained 指针悬挂的 SIGTRAP。
                teardownView();
            }
        }
    }

    // ------------------------------------------------------------ 安全新接口

    /**
     * 固定提取器：打开白名单内 url，按注册表名字跑只读提取器。
     * 不接受任意 JS 字符串；未知提取器直接返回 blocked。
     */
    public static String fetchFixed(final String url, final String extractor,
                                    final long timeoutMs) {
        if (!extractorKnown(extractor)) {
            return blockedJson("未知提取器：" + extractor);
        }
        return run(url, EXTRACTORS.get(extractor), timeoutMs, false);
    }

    /** 固定提取器：不重新加载页面，在当前页面跑注册表内只读提取器。 */
    public static String evalFixed(final String extractor, final long timeoutMs) {
        if (!extractorKnown(extractor)) {
            return blockedJson("未知提取器：" + extractor);
        }
        return run(null, EXTRACTORS.get(extractor), timeoutMs, false);
    }

    /**
     * 诊断快照：只读当前桥接视图的 readyState/href/title/正文长度片段，
     * 连同守卫拦截资源与页面错误一起返回。不接受任意 JS，不写页面。
     * 返回 {ok, readyState, href, title, text_len, snippet, last_url,
     * load_fired, blocked_resources, errors}。
     */
    public static String diagnostics() {
        JSONObject out = new JSONObject();
        try {
            final AtomicReference<String> snap = new AtomicReference<>("");
            final CountDownLatch latch = new CountDownLatch(1);
            MAIN.post(() -> {
                try {
                    if (view != null) {
                        view.evaluateJavascript(DIAG_JS, raw -> {
                            snap.set(unquote(raw));
                            latch.countDown();
                        });
                        return;
                    }
                } catch (Throwable ignored) {
                    // 落到空快照
                }
                latch.countDown();
            });
            try {
                latch.await(2500L, TimeUnit.MILLISECONDS);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
            JSONObject snapObj = new JSONObject();
            String snapRaw = snap.get();
            if (snapRaw != null && !snapRaw.isEmpty()) {
                try {
                    Object parsed = new JSONTokener(snapRaw).nextValue();
                    if (parsed instanceof JSONObject) {
                        snapObj = (JSONObject) parsed;
                    }
                } catch (Throwable ignored) {
                    // 保留空快照
                }
            }
            out.put("ok", true);
            out.put("readyState", snapObj.optString("readyState", ""));
            out.put("href", snapObj.optString("href", ""));
            out.put("title", snapObj.optString("title", ""));
            out.put("text_len", snapObj.optInt("text_len", 0));
            out.put("snippet", snapObj.optString("snippet", ""));
            out.put("last_url", lastUrl);
            out.put("load_fired", loadFired);
            long now = System.currentTimeMillis();
            out.put("active_calls", activeCalls.get());
            out.put("stage_age_s", new JSONObject()
                    .put("lock_enter", stampLockEnter == 0 ? 0 : (now - stampLockEnter) / 1000.0)
                    .put("view", stampView == 0 ? 0 : (now - stampView) / 1000.0)
                    .put("load_url", stampLoadUrl == 0 ? 0 : (now - stampLoadUrl) / 1000.0)
                    .put("injected", stampInjected == 0 ? 0 : (now - stampInjected) / 1000.0)
                    .put("result", stampResult == 0 ? 0 : (now - stampResult) / 1000.0)
                    .put("deadline", stampDeadline == 0 ? 0 : (now - stampDeadline) / 1000.0));
            synchronized (blockedResources) {
                out.put("blocked_resources", new JSONArray(blockedResources));
            }
            synchronized (loadErrors) {
                out.put("errors", new JSONArray(loadErrors));
            }
        } catch (Throwable error) {
            try {
                out.put("ok", false);
                out.put("error", String.valueOf(error.getMessage() == null ? error : error.getMessage()));
            } catch (Throwable ignored) {
                return "{\"ok\":false,\"error\":\"diagnostics error\"}";
            }
        }
        return out.toString();
    }

    // ------------------------------------------------------------ 旧兼容通道

    /**
     * 旧通道：打开 url，跑调用方传入的函数表达式。
     * 保留给既有适配器使用；导航前同样先过 host + 协议白名单校验。
     */
    public static String fetch(final String url, final String js, final long timeoutMs) {
        return run(url, js, timeoutMs, false);
    }

    /** 旧通道：不重新加载页面，在当前页面再跑一段 JS（漫蛙逐页 canvas 截图用）。 */
    public static String evalCurrent(final String js, final long timeoutMs) {
        return run(null, js, timeoutMs, false);
    }

    // ------------------------------------------------------------ 会话清理

    /** 在创建视图的主线程上销毁并置空；下次 ensureView 重建全新上下文。 */
    private static void teardownView() {
        final WebView web = view;
        if (web == null) {
            return;
        }
        view = null;
        MAIN.post(() -> {
            try {
                web.stopLoading();
                if (web.getParent() instanceof ViewGroup) {
                    ((ViewGroup) web.getParent()).removeView(web);
                }
                web.removeAllViews();
                web.destroy();
            } catch (Throwable ignored) {
                // 销毁失败不拖死主流程
            }
        });
    }

    /** 会话结束：清缓存/历史/表单/cookie 并销毁桥接视图；下次调用重建全新上下文。 */
    public static synchronized void releaseSession() {
        if (view == null) {
            return;
        }
        try {
            WebView web = view;
            web.stopLoading();
            web.clearCache(true);
            web.clearHistory();
            web.clearFormData();
            web.clearMatches();
            CookieManager.getInstance().removeAllCookies(null);
            web.destroy();
        } catch (Throwable ignored) {
            // 清理失败不影响主流程
        }
        view = null;
    }

    /** 桥自检：不联网也能跑，用来确认 WebView 和 JS 引擎是活的。 */
    public static String selfTest() {
        return run("about:blank",
                "function(){ return {ua: navigator.userAgent, sum: 1 + 1, ready: true}; }",
                10000, true);
    }

    // ------------------------------------------------------------ 网络/VPN 状态

    /**
     * 3.9.12：判断系统级 VPN（V2RayNG / Clash / Shadowrocket 的 VPN 模式）。
     *
     * 手机上的 V2RayNG 默认用 VpnService 接管全部流量，根本不会在本机开
     * 10808/10809 端口；只扫端口永远显示“未检测”。这里读 Android 的
     * 活动网络是否带 TRANSPORT_VPN，以及 VPN 接口名，给 Python 侧一个真实状态。
     */
    public static String vpnStatus() {
        JSONObject out = new JSONObject();
        try {
            out.put("ok", true);
            if (appContext == null) {
                out.put("active", false);
                out.put("reason", "not_initialized");
                return out.toString();
            }
            ConnectivityManager manager =
                    (ConnectivityManager) appContext.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (manager == null) {
                out.put("active", false);
                out.put("reason", "no_connectivity_service");
                return out.toString();
            }
            Network active = manager.getActiveNetwork();
            NetworkCapabilities caps = manager.getNetworkCapabilities(active);
            boolean vpn = caps != null && caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN);
            Network selected = active;
            // 有些 V2RayNG/Clash 版本会把 VPN 作为非 active 网络返回；
            // 只读 getActiveNetwork() 会误判“没有 VPN”。这里遍历全部网络。
            if (!vpn) {
                try {
                    for (Network network : manager.getAllNetworks()) {
                        NetworkCapabilities candidate = manager.getNetworkCapabilities(network);
                        if (candidate != null && candidate.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) {
                            vpn = true;
                            selected = network;
                            break;
                        }
                    }
                } catch (Throwable ignored) {
                    // Android 6 以下没有 getAllNetworks 也能继续走接口名兜底
                }
            }
            String transport = "unknown";
            if (caps != null) {
                if (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
                    transport = "wifi";
                } else if (caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) {
                    transport = "cellular";
                } else if (caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) {
                    transport = "ethernet";
                } else if (caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) {
                    transport = "vpn";
                }
            }
            String iface = "";
            if (vpn && selected != null) {
                LinkProperties link = manager.getLinkProperties(selected);
                if (link != null) {
                    iface = String.valueOf(link.getInterfaceName());
                }
            }
            // 最后兜底：V2RayNG/Clash 的 tun 接口名通常能直接看到。
            // 只认明确的 tun/utun/ppp/tailscale/wireguard 前缀，避免误报。
            if (!vpn) {
                try {
                    Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
                    while (interfaces != null && interfaces.hasMoreElements()) {
                        NetworkInterface network = interfaces.nextElement();
                        String name = network == null ? "" : String.valueOf(network.getName()).toLowerCase();
                        if (network != null && network.isUp()
                                && (name.startsWith("tun") || name.startsWith("utun")
                                    || name.startsWith("ppp") || name.startsWith("wg")
                                    || name.startsWith("tailscale"))) {
                            vpn = true;
                            iface = name;
                            break;
                        }
                    }
                } catch (Throwable ignored) {
                    // 拿不到接口名时保持原判断
                }
            }
            out.put("active", vpn);
            out.put("transport", transport);
            out.put("interface", iface);
            out.put("reason", vpn ? "vpn_service" : "no_vpn");
        } catch (Throwable error) {
            try {
                out.put("ok", false);
                out.put("active", false);
                out.put("error", String.valueOf(error.getMessage() == null ? error : error.getMessage()));
            } catch (Throwable ignored) {
            }
        }
        return out.toString();
    }

    // ------------------------------------------------------------ 导航守卫

    private static void recordBlocked(String url) {
        synchronized (blockedResources) {
            if (!blockedResources.contains(url)) {
                blockedResources.add(url);
                while (blockedResources.size() > DIAG_CAP) {
                    blockedResources.remove(0);
                }
            }
        }
    }

    private static void recordError(String entry) {
        synchronized (loadErrors) {
            if (!loadErrors.contains(entry)) {
                loadErrors.add(entry);
                while (loadErrors.size() > DIAG_CAP) {
                    loadErrors.remove(0);
                }
            }
        }
    }

    /** 桥接视图导航守卫：非白名单主文档/资源/未知协议一律拦截。 */
    private static final class GuardClient extends WebViewClient {
        @Override
        public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
            lastUrl = url == null ? "" : url;
            loadFired = false;
            // 新导航开始：清掉上一页遗留的拦截/错误记录，避免诊断快照跨页串扰。
            loadErrors.clear();
            blockedResources.clear();
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            lastUrl = url == null ? "" : url;
            loadFired = true;
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request,
                                    android.webkit.WebResourceError error) {
            String url = request == null || request.getUrl() == null ? "" : request.getUrl().toString();
            String detail = error == null ? "" : String.valueOf(error.getDescription());
            int code = error == null ? -1 : error.getErrorCode();
            recordError(url + " | code=" + code + " | " + detail);
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request,
                                         WebResourceResponse response) {
            String url = request == null || request.getUrl() == null ? "" : request.getUrl().toString();
            int status = response == null ? -1 : response.getStatusCode();
            recordError(url + " | HTTP " + status);
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            String url = request.getUrl() == null ? "" : request.getUrl().toString();
            String reason = validateUrl(url);
            if (!reason.isEmpty()) {
                Log.w(TAG, "block navigation: " + url + " | " + reason);
                recordBlocked(url);
                return true;
            }
            return false;
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            String url = request.getUrl() == null ? "" : request.getUrl().toString();
            if (validateUrl(url).isEmpty()) {
                return null;
            }
            Log.w(TAG, "block resource: " + url);
            recordBlocked(url);
            return blockedResponse();
        }
    }

    private static WebResourceResponse blockedResponse() {
        try {
            WebResourceResponse response = new WebResourceResponse(
                    "text/plain", "UTF-8", new ByteArrayInputStream(new byte[0]));
            response.setStatusCodeAndReasonPhrase(204, "blocked by bridge allowlist");
            return response;
        } catch (Throwable ignored) {
            return null;
        }
    }
}
