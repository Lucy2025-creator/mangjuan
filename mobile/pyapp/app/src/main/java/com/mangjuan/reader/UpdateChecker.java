package com.mangjuan.reader;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.webkit.JavascriptInterface;
import android.widget.Toast;

import androidx.core.app.NotificationCompat;
import androidx.core.content.FileProvider;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * 应用自更新：启动时按设置的更新地址拉一份版本清单，发现新版就提示下载并安装。
 * 清单格式：{"versionCode":7,"versionName":"3.2","apkUrl":"https://…/mangjuan.apk","changelog":"…"}
 * 不必每次手动找安装包——打开 App 即可检测到更新。
 */
public final class UpdateChecker {
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final java.util.concurrent.atomic.AtomicBoolean checking = new java.util.concurrent.atomic.AtomicBoolean();
    private static final java.util.concurrent.atomic.AtomicBoolean downloading = new java.util.concurrent.atomic.AtomicBoolean();

    // 最近一次更新检查结果（供网页桥 MjUpdate.lastUpdateCheck 读取）：
    //   pending          尚未检查
    //   update-available  远端有新版
    //   up-to-date       远端清单版本不高于本机
    //   invalid          清单缺少有效版本号/下载地址
    //   unreachable      无法连接更新服务器（网络/代理不可达，含 TLS 握手失败）
    //   http-error       服务器返回非 200
    //   error            其他检查异常
    private static volatile String lastStatus = "pending";
    private static volatile String lastDetail = "";
    private static volatile int lastRemoteCode = 0;
    private static volatile int lastLocalCode = 0;
    private static volatile long lastCheckAt = 0L;
    // 最近一份清单里的完整性校验值（sha256 十六进制 / 期望字节数）；下载安装前据此校验。
    private static volatile String lastSha256 = "";
    private static volatile long lastSize = -1L;

    private UpdateChecker() {
    }

    /** 记录最近一次检查结果（不含下载地址/口令），供诊断桥读取。 */
    private static void recordResult(String status, String detail, int remoteCode, int localCode) {
        lastStatus = status;
        lastDetail = detail == null ? "" : detail;
        lastRemoteCode = remoteCode;
        lastLocalCode = localCode;
        lastCheckAt = System.currentTimeMillis();
    }

    /** 当前 App 的 versionCode。 */
    public static int currentVersion(Context ctx) {
        try {
            PackageInfo info = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            return Build.VERSION.SDK_INT >= 28 ? (int) info.getLongVersionCode() : info.versionCode;
        } catch (Exception e) {
            return 0;
        }
    }

    /** 从私有目录的 settings.json 读更新配置。 */
    static String[] configured(Context ctx) {
        // 返回 {清单地址, owner/repo}，都没有就返回空串
        try {
            File file = new File(ctx.getFilesDir(), "app/settings.json");
            if (!file.isFile()) return new String[]{"", ""};
            byte[] raw = readAll(new java.io.FileInputStream(file));
            JSONObject root = new JSONObject(new String(raw, StandardCharsets.UTF_8));
            JSONObject update = root.optJSONObject("update");
            if (update == null) return new String[]{"", ""};
            if (!update.optBoolean("auto_check", true)) return new String[]{"", ""};
            return new String[]{update.optString("url", "").trim(), update.optString("repo", "").trim()};
        } catch (Exception e) {
            return new String[]{"", ""};
        }
    }

    /** 启动/回前台时静默检查：有新版只发通知，不打断阅读。 */
    public static void checkOnStart(final Activity activity) {
        String[] source = configured(activity);
        String url = source[0], repo = source[1];
        if (url.isEmpty() && repo.isEmpty()) return;
        new Thread(() -> check(activity, repo, url, false)).start();
    }

    /** 每 6 小时最多自动查一次，避免频繁联网。 */
    public static void maybeCheck(final Activity activity) {
        long last = activity.getSharedPreferences("mangjuan-update", Context.MODE_PRIVATE)
                .getLong("last_check", 0);
        long elapsed = System.currentTimeMillis() - last;
        if (elapsed >= 0 && elapsed < 6L * 60 * 60 * 1000) return;
        checkOnStart(activity);
    }

    /** 设置页手动检查（通过 JS 桥调用）：无论结果都给反馈。 */
    public static void checkManual(final Activity activity, final String repo, final String url) {
        if ((repo == null || repo.trim().isEmpty()) && (url == null || url.trim().isEmpty())) {
            toast(activity, "请先填写 GitHub 仓库或清单地址");
            return;
        }
        new Thread(() -> check(activity, repo == null ? "" : repo.trim(),
                url == null ? "" : url.trim(), true)).start();
    }

    private static void check(final Activity activity, String repo, String manifestUrl, boolean manual) {
        if (!checking.compareAndSet(false, true)) {
            if (manual) toast(activity, "正在检查更新…");
            return;
        }
        // Activity 已销毁（退后台被回收 / 已 finish）就不再沿用它的上下文读写偏好与弹 toast，
        // 避免后台线程长期持有已销毁 Activity。
        if (activity == null || activity.isFinishing()) {
            checking.set(false);
            return;
        }
        int localCode = currentVersion(activity);
        try {
            JSONObject manifest = manifestUrl.isEmpty() ? fromGitHub(repo) : fetchJson(manifestUrl);
            int remoteCode = manifest.optInt("versionCode", 0);
            String remoteName = manifest.optString("versionName", "");
            String apkUrl = manifest.optString("apkUrl", "");
            String changelog = manifest.optString("changelog", "");
            lastSha256 = normalizeSha256(manifest.optString("sha256", ""));
            lastSize = manifest.optLong("size", -1);
            if (remoteCode <= 0 || (remoteCode > localCode && apkUrl.isEmpty())) {
                String reason = remoteCode <= 0 ? "更新清单版本无效" : "新版暂缺下载地址，请稍后重试";
                recordResult("invalid", reason, remoteCode, localCode);
                if (manual) toast(activity, reason);
                return;
            }
            // 仅在成功拿到有效清单后更新节流时间戳；不可达/无效不刷新，保留稍后重试机会。
            activity.getSharedPreferences("mangjuan-update", Context.MODE_PRIVATE)
                    .edit().putLong("last_check", System.currentTimeMillis()).apply();
            if (remoteCode <= localCode) {
                recordResult("up-to-date", "已是最新版本（" + localCode + "）", remoteCode, localCode);
                if (manual) toast(activity, "已是最新版本（" + localCode + "）");
                return;
            }
            recordResult("update-available", "发现新版本 " + remoteName, remoteCode, localCode);
            if (manual) {
                MAIN.post(() -> promptUpdate(activity, remoteName, remoteCode, apkUrl, changelog, true));
            } else {
                notifyUpdate(activity, remoteName, remoteCode, apkUrl, changelog);
            }
        } catch (Exception e) {
            String status;
            String detail;
            if (isNetworkUnreachable(e)) {
                // 网络/代理不可达（含 UnknownHost / 连接拒绝 / 超时 / TLS 握手失败）：
                // 不要让用户误以为“已是最新”，提示检查网络或代理后重试；不刷新节流时间。
                status = "unreachable";
                detail = "无法连接更新服务器，请检查网络或代理后重试";
            } else if (isHttpError(e)) {
                status = "http-error";
                detail = "更新服务器返回异常：" + e.getMessage();
            } else {
                status = "error";
                detail = "检查更新失败：" + e.getMessage();
            }
            recordResult(status, detail, lastRemoteCode, localCode);
            if (manual) toast(activity, detail);
        } finally {
            checking.set(false);
        }
    }

    /** 判定异常是否属于网络/代理不可达（连接、解析、超时、TLS 握手）。 */
    private static boolean isNetworkUnreachable(Throwable e) {
        Throwable current = e;
        while (current != null) {
            if (current instanceof java.net.UnknownHostException
                    || current instanceof java.net.ConnectException
                    || current instanceof java.net.NoRouteToHostException
                    || current instanceof java.net.SocketTimeoutException
                    || current instanceof javax.net.ssl.SSLException) {
                return true;
            }
            current = current.getCause();
        }
        return false;
    }

    /** 判定是否为服务器返回的非 200（消息带 “HTTP ” 前缀，来自 fromGitHub/fetchJson）。 */
    private static boolean isHttpError(Throwable e) {
        String message = e == null ? "" : String.valueOf(e.getMessage());
        return message.startsWith("GitHub HTTP ") || message.startsWith("HTTP ");
    }

    /**
     * 走 GitHub Releases：取 latest，用 tag 当版本号（v3.3 / 3.3 都认），
     * 下载该 release 里体积最大的 .apk 资产。公开仓库不需要 token。
     */
    private static JSONObject fromGitHub(String repo) throws Exception {
        if (repo == null || repo.trim().isEmpty()) throw new IllegalStateException("未配置 GitHub 仓库");
        String api = "https://api.github.com/repos/" + repo.trim() + "/releases/latest";
        HttpURLConnection conn = (HttpURLConnection) new URL(api).openConnection();
        conn.setConnectTimeout(12000);
        conn.setReadTimeout(20000);
        conn.setRequestProperty("User-Agent", "MangjuanUpdate/2.0");
        conn.setRequestProperty("Accept", "application/vnd.github+json");
        int code = conn.getResponseCode();
        if (code == 404) throw new IllegalStateException("仓库或发布不存在");
        if (code != 200) throw new IllegalStateException("GitHub HTTP " + code);

        JSONObject release = new JSONObject(new String(readAll(conn.getInputStream()), StandardCharsets.UTF_8));
        String tag = release.optString("tag_name", "");
        String name = release.optString("name", "");
        JSONObject result = new JSONObject();
        result.put("versionName", tag.isEmpty() ? name : tag);
        result.put("versionCode", codeFromTag(tag.isEmpty() ? name : tag));
        result.put("changelog", release.optString("body", ""));
        org.json.JSONArray assets = release.optJSONArray("assets");
        String best = "";
        long bestSize = 0;
        if (assets != null) {
            for (int i = 0; i < assets.length(); i++) {
                JSONObject asset = assets.optJSONObject(i);
                if (asset == null) continue;
                String assetName = asset.optString("name", "");
                if (!assetName.toLowerCase().endsWith(".apk")) continue;
                long size = asset.optLong("size", 0);
                if (size > bestSize) {
                    bestSize = size;
                    best = asset.optString("browser_download_url", "");
                }
            }
        }
        result.put("apkUrl", best);
        return result;
    }

    /** 从 tag/名称里抠版本号，例如 "v3.3" -> 33、"3.2.1" -> 321、"3.4" -> 34。 */
    static int codeFromTag(String tag) {
        java.util.regex.Matcher match = java.util.regex.Pattern
                .compile("(\\d+)\\.(\\d+)(?:\\.(\\d+))?").matcher(tag == null ? "" : tag);
        if (!match.find()) {
            java.util.regex.Matcher single = java.util.regex.Pattern.compile("(\\d+)").matcher(tag == null ? "" : tag);
            return single.find() ? Integer.parseInt(single.group(1)) : 0;
        }
        int major = Integer.parseInt(match.group(1));
        int minor = Integer.parseInt(match.group(2));
        int patch = match.group(3) == null ? 0 : Integer.parseInt(match.group(3));
        return major * 100 + minor * 10 + patch;
    }

    private static void promptUpdate(final Activity activity, String name, int code,
                                     final String apkUrl, String changelog, boolean manual) {
        if (activity.isFinishing()) return;
        String message = "发现新版本 " + (name.isEmpty() ? String.valueOf(code) : name)
                + "（当前 " + currentVersion(activity) + "）"
                + (changelog.isEmpty() ? "" : "\n\n" + changelog);
        new AlertDialog.Builder(activity)
                .setTitle("漫卷有更新")
                .setMessage(message)
                .setPositiveButton("立即更新", (d, w) -> downloadAndInstall(activity, apkUrl))
                .setNegativeButton("稍后", null)
                .show();
    }

    private static void downloadAndInstall(final Activity activity, final String apkUrl) {
        downloadAndInstall(activity, apkUrl, "", null);
    }

    /**
     * 下载并安装更新。alpha.14 起不再弹原生顶层进度对话框（去掉灰色悬浮层），
     * 进度只通过 {@code mj-update-progress} 派发到页面内更新卡片显示。
     * 只接受 https 地址，避免被网页层注入 http 明文包。
     */
    private static void downloadAndInstall(final Activity activity, final String apkUrl,
                                           final String versionName, final android.webkit.WebView webView) {
        if (activity == null || activity.isFinishing()) return;
        if (Looper.myLooper() != Looper.getMainLooper()) {
            MAIN.post(() -> downloadAndInstall(activity, apkUrl, versionName, webView));
            return;
        }
        if (apkUrl == null || !apkUrl.startsWith("https://")) {
            toast(activity, "更新地址必须是 HTTPS");
            return;
        }
        final long[] lastDispatch = {0L};
        new Thread(() -> {
            File target = new File(activity.getExternalCacheDir() != null
                    ? activity.getExternalCacheDir() : activity.getCacheDir(), "mangjuan-update.apk");
            try {
                download(apkUrl, target, (percent, done, total) -> {
                    MAIN.post(() -> {
                        if (!alive(activity)) return;
                        long now = System.currentTimeMillis();
                        if (now - lastDispatch[0] >= 250 || percent >= 100) {
                            lastDispatch[0] = now;
                            dispatchProgress(webView, percent, "下载中",
                                    formatProgress(percent, done, total));
                        }
                    });
                });
                VerifyResult vr = verifyApk(target, lastSha256, lastSize);
                if (!vr.ok) {
                    // 完整性校验失败：隔离坏包，绝不拉起安装器，提示重新下载。
                    quarantineBad(target);
                    MAIN.post(() -> {
                        if (!alive(activity)) return;
                        dispatchProgress(webView, 0, "失败", "安装包校验失败，请重新下载");
                        toast(activity, "安装包校验失败，请重新下载");
                    });
                    return;
                }
                MAIN.post(() -> {
                    if (!alive(activity)) return;
                    dispatchProgress(webView, 100, "安装中", "下载完成，正在打开安装程序…");
                    install(activity, target);
                });
            } catch (Exception e) {
                MAIN.post(() -> {
                    if (!alive(activity)) return;
                    dispatchProgress(webView, 0, "失败", "更新下载失败：" + e.getMessage());
                    toast(activity, "下载更新失败：" + e.getMessage());
                });
            }
        }).start();
    }

    private static String formatProgress(int percent, long done, long total) {
        if (total > 0) {
            return percent + "%  ·  " + mb(done) + " / " + mb(total);
        }
        return percent + "%  ·  已下载 " + mb(done);
    }

    private static String mb(long bytes) {
        return String.format(java.util.Locale.CHINA, "%.1f MB", bytes / 1048576.0);
    }

    private static void dispatchProgress(android.webkit.WebView webView, int percent,
                                         String status, String message) {
        if (webView == null) return;
        try {
            String payload = new JSONObject()
                    .put("percent", percent).put("status", status).put("message", message).toString();
            webView.evaluateJavascript(
                    "window.dispatchEvent(new CustomEvent('mj-update-progress',{detail:" + payload + "}))",
                    null);
        } catch (Exception ignored) {
            // 页面还没加载好就跳过这次进度
        }
    }

    /**
     * 归一化清单里的 sha256：兼容 `sha256:` / `sha256=` 前缀、大小写与空白；
     * 非法（非 64 位十六进制）返回空串，调用方按“未提供摘要”处理。
     */
    static String normalizeSha256(String raw) {
        if (raw == null) return "";
        String s = raw.trim().toLowerCase();
        int key = s.indexOf("sha256");
        if (key >= 0) {
            int colon = s.indexOf(':', key);
            int eq = s.indexOf('=', key);
            int cut = -1;
            if (colon >= 0) cut = colon + 1;
            else if (eq >= 0) cut = eq + 1;
            if (cut >= 0) s = s.substring(cut).trim();
        }
        StringBuilder hex = new StringBuilder();
        for (char c : s.toCharArray()) {
            if ((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')) hex.append(c);
        }
        return hex.length() == 64 ? hex.toString() : "";
    }

    /** 计算文件的 SHA-256 十六进制摘要。 */
    static String sha256Hex(File f) throws Exception {
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(f)) {
            byte[] buffer = new byte[65536];
            int read;
            while ((read = in.read(buffer)) > 0) md.update(buffer, 0, read);
        }
        StringBuilder sb = new StringBuilder();
        for (byte b : md.digest()) sb.append(String.format("%02x", b));
        return sb.toString();
    }

    /**
     * 下载完成后、安装前校验：实际大小与清单 size 一致、SHA-256 与清单 sha256 一致。
     * 清单未提供 size/sha256 时返回 no-metadata（旧 GitHub Release 资产路径），不阻断安装。
     */
    static VerifyResult verifyApk(File f, String expectedSha256, long expectedSize) {
        if ((expectedSize < 0) && expectedSha256.isEmpty()) {
            return new VerifyResult("no-metadata", "清单未提供 size/sha256，跳过完整性校验");
        }
        if (f == null || !f.isFile()) return new VerifyResult("missing-file", "安装包文件不存在");
        if (expectedSize >= 0 && f.length() != expectedSize) {
            return new VerifyResult("size-mismatch",
                    "大小不一致：实际 " + f.length() + " / 清单 " + expectedSize);
        }
        if (!expectedSha256.isEmpty()) {
            try {
                String actual = sha256Hex(f);
                if (!actual.equals(expectedSha256)) {
                    return new VerifyResult("sha-mismatch", "SHA-256 不一致");
                }
            } catch (Exception e) {
                return new VerifyResult("sha-error", "摘要校验失败：" + e.getMessage());
            }
        }
        return new VerifyResult("ok", "校验通过");
    }

    /** 校验失败时把坏包移到隔离目录；移不动就直接删除，绝不留在安装缓存里。 */
    private static void quarantineBad(File apk) {
        if (apk == null) return;
        try {
            File dir = new File(apk.getParentFile(), "mangjuan-update.quarantine");
            dir.mkdirs();
            File bad = new File(dir, "mangjuan-update-" + System.currentTimeMillis() + ".apk");
            if (apk.renameTo(bad)) return;
        } catch (Exception ignored) {
            // 落到删除分支
        }
        try { apk.delete(); } catch (Exception ignored) { /* 缓存目录可写性问题，忽略 */ }
    }

    /** 完整性校验结果：ok=true 才允许拉起安装器。 */
    static final class VerifyResult {
        final String status;
        final String detail;
        final boolean ok;

        VerifyResult(String status, String detail) {
            this.status = status;
            this.detail = detail;
            this.ok = "ok".equals(status);
        }
    }

    private static void install(Activity activity, File apk) {
        try {
            Uri uri = FileProvider.getUriForFile(activity,
                    activity.getPackageName() + ".fileprovider", apk);
            Intent intent = new Intent(Intent.ACTION_VIEW);
            intent.setDataAndType(uri, "application/vnd.android.package-archive");
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            activity.startActivity(intent);
        } catch (Exception e) {
            toast(activity, "无法启动安装：" + e.getMessage());
        }
    }

    // ---------------------------------------------------------------- 通知与发布
    private static void notifyUpdate(Activity activity, String name, int code, String apkUrl, String changelog) {
        try {
            if (Build.VERSION.SDK_INT >= 33 && activity.checkSelfPermission(
                    "android.permission.POST_NOTIFICATIONS") != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                // 没授权就别硬发，部分容器会直接抛 SecurityException 甚至杀进程
                return;
            }
            NotificationManager manager = (NotificationManager) activity.getSystemService(Context.NOTIFICATION_SERVICE);
            if (manager == null) return;
            String channel = "mangjuan-updates";
            if (Build.VERSION.SDK_INT >= 26) {
                manager.createNotificationChannel(new NotificationChannel(channel, "版本更新",
                        NotificationManager.IMPORTANCE_DEFAULT));
            }
            Intent intent = new Intent(activity, MainActivity.class);
            intent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            intent.putExtra("update_apk", apkUrl);
            PendingIntent pending = PendingIntent.getActivity(activity, 11, intent,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            String title = "漫卷 " + (name.isEmpty() ? String.valueOf(code) : name) + " 可用";
            String text = changelog == null || changelog.isEmpty() ? "点按查看并安装更新" : changelog;
            NotificationCompat.Builder builder = new NotificationCompat.Builder(activity, channel)
                    .setSmallIcon(android.R.drawable.stat_sys_download_done)
                    .setContentTitle(title)
                    .setContentText(text)
                    .setStyle(new NotificationCompat.BigTextStyle().bigText(text))
                    .setAutoCancel(true)
                    .setContentIntent(pending);
            manager.notify(9101, builder.build());
        } catch (Exception ignored) {
            // 通知不可用时保持静默，不打断阅读
        }
    }

    /** 把当前安装包直接发布到用户自己的 GitHub 仓库（Release + APK 资产）。 */
    public static void publish(final Activity activity, final String repo, final String token,
                               final String tag, final String changelog) {
        if (repo == null || !repo.matches("[A-Za-z0-9_.-]{1,39}/[A-Za-z0-9_.-]{1,100}")) {
            toast(activity, "仓库格式应为 owner/repo");
            return;
        }
        if (token == null || token.trim().isEmpty()) {
            toast(activity, "请先填入 GitHub Token（只需 repo 权限）");
            return;
        }
        final String cleanTag = (tag == null || tag.trim().isEmpty()) ? "v" + versionName(activity) : tag.trim();
        toast(activity, "开始发布 " + cleanTag + " 到 " + repo + " …");
        new Thread(() -> {
            try {
                File apk = new File(activity.getApplicationInfo().sourceDir);
                JSONObject release = createRelease(repo.trim(), token.trim(), cleanTag,
                        changelog == null ? "" : changelog);
                deleteApkAssets(release, repo.trim(), token.trim());
                String upload = release.optString("upload_url", "").replace("{?name,label}", "");
                if (upload.isEmpty()) throw new IllegalStateException("仓库没有返回上传地址");
                String name = "mangjuan-" + cleanTag.replaceFirst("^v", "") + ".apk";
                uploadAsset(upload + "?name=" + URLEncoder.encode(name, "UTF-8"), token.trim(), apk);
                toast(activity, "已发布 " + cleanTag + "，App 下次检查即可收到更新");
            } catch (Exception error) {
                toast(activity, "发布失败：" + error.getMessage());
            }
        }).start();
    }

    static String versionName(Context ctx) {
        try {
            return ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).versionName;
        } catch (Exception e) {
            return "3.7";
        }
    }

    /** 仓库不存在就用 token 自动建一个公开仓库，省得先去网页点新建。 */
    private static void ensureRepo(String repo, String token) throws Exception {
        HttpURLConnection check = (HttpURLConnection) new URL("https://api.github.com/repos/" + repo).openConnection();
        check.setRequestProperty("Authorization", "token " + token);
        check.setRequestProperty("Accept", "application/vnd.github+json");
        check.setRequestProperty("User-Agent", "MangjuanPublisher/1.0");
        if (check.getResponseCode() == 200) return;
        String name = repo.contains("/") ? repo.substring(repo.indexOf('/') + 1) : repo;
        String body = new JSONObject().put("name", name).put("private", false)
                .put("auto_init", true).put("description", "漫卷 APK 发布仓库").toString();
        HttpURLConnection create = (HttpURLConnection) new URL("https://api.github.com/user/repos").openConnection();
        create.setRequestMethod("POST");
        create.setConnectTimeout(15000);
        create.setReadTimeout(30000);
        create.setDoOutput(true);
        create.setRequestProperty("Authorization", "token " + token);
        create.setRequestProperty("Accept", "application/vnd.github+json");
        create.setRequestProperty("User-Agent", "MangjuanPublisher/1.0");
        create.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        try (OutputStream out = create.getOutputStream()) {
            out.write(body.getBytes(StandardCharsets.UTF_8));
        }
        int code = create.getResponseCode();
        if (code != 201 && code != 422) {
            InputStream error = create.getErrorStream();
            String detail = error == null ? "" : new String(readAll(error), StandardCharsets.UTF_8);
            throw new IllegalStateException("无法创建仓库 HTTP " + code + (detail.isEmpty() ? "" : " " + detail));
        }
    }

    private static JSONObject createRelease(String repo, String token, String tag, String changelog) throws Exception {
        ensureRepo(repo, token);
        String body = new JSONObject()
                .put("tag_name", tag)
                .put("name", "漫卷 " + tag)
                .put("body", changelog)
                .put("draft", false)
                .put("prerelease", false)
                .toString();
        HttpURLConnection conn = (HttpURLConnection) new URL(
                "https://api.github.com/repos/" + repo + "/releases").openConnection();
        conn.setRequestMethod("POST");
        conn.setConnectTimeout(15000);
        conn.setReadTimeout(30000);
        conn.setDoOutput(true);
        conn.setRequestProperty("Authorization", "token " + token);
        conn.setRequestProperty("Accept", "application/vnd.github+json");
        conn.setRequestProperty("User-Agent", "MangjuanPublisher/1.0");
        conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        try (OutputStream out = conn.getOutputStream()) {
            out.write(body.getBytes(StandardCharsets.UTF_8));
        }
        int code = conn.getResponseCode();
        if (code == 201) {
            return new JSONObject(new String(readAll(conn.getInputStream()), StandardCharsets.UTF_8));
        }
        if (code == 422) {
            // 同名 tag 已存在：复用那个 release，把新 APK 补上去
            HttpURLConnection get = (HttpURLConnection) new URL(
                    "https://api.github.com/repos/" + repo + "/releases/tags/" + URLEncoder.encode(tag, "UTF-8"))
                    .openConnection();
            get.setRequestProperty("Authorization", "token " + token);
            get.setRequestProperty("Accept", "application/vnd.github+json");
            get.setRequestProperty("User-Agent", "MangjuanPublisher/1.0");
            if (get.getResponseCode() == 200) {
                return new JSONObject(new String(readAll(get.getInputStream()), StandardCharsets.UTF_8));
            }
        }
        InputStream error = conn.getErrorStream();
        String detail = error == null ? "" : new String(readAll(error), StandardCharsets.UTF_8);
        throw new IllegalStateException("GitHub HTTP " + code + (detail.isEmpty() ? "" : " " + detail));
    }

    private static void deleteApkAssets(JSONObject release, String repo, String token) {
        try {
            org.json.JSONArray assets = release.optJSONArray("assets");
            if (assets == null) return;
            for (int i = 0; i < assets.length(); i++) {
                JSONObject asset = assets.optJSONObject(i);
                if (asset == null) continue;
                String name = asset.optString("name", "").toLowerCase();
                if (!name.endsWith(".apk")) continue;
                HttpURLConnection conn = (HttpURLConnection) new URL(
                        "https://api.github.com/repos/" + repo + "/releases/assets/" + asset.optLong("id"))
                        .openConnection();
                conn.setRequestMethod("DELETE");
                conn.setRequestProperty("Authorization", "token " + token);
                conn.setRequestProperty("Accept", "application/vnd.github+json");
                conn.setRequestProperty("User-Agent", "MangjuanPublisher/1.0");
                conn.getResponseCode();
                conn.disconnect();
            }
        } catch (Exception ignored) {
            // 删除旧资产失败时继续尝试上传，GitHub 会给明确错误
        }
    }

    private static void uploadAsset(String url, String token, File apk) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setRequestMethod("POST");
        conn.setConnectTimeout(20000);
        conn.setReadTimeout(180000);
        conn.setDoOutput(true);
        conn.setFixedLengthStreamingMode(apk.length());
        conn.setRequestProperty("Authorization", "token " + token);
        conn.setRequestProperty("Accept", "application/vnd.github+json");
        conn.setRequestProperty("User-Agent", "MangjuanPublisher/1.0");
        conn.setRequestProperty("Content-Type", "application/vnd.android.package-archive");
        try (InputStream in = new FileInputStream(apk); OutputStream out = conn.getOutputStream()) {
            byte[] buffer = new byte[65536];
            int read;
            while ((read = in.read(buffer)) > 0) out.write(buffer, 0, read);
        }
        int code = conn.getResponseCode();
        if (code != 201 && code != 200) {
            InputStream error = conn.getErrorStream();
            String detail = error == null ? "" : new String(readAll(error), StandardCharsets.UTF_8);
            throw new IllegalStateException("上传失败 HTTP " + code + (detail.isEmpty() ? "" : " " + detail));
        }
    }

    // ---------------------------------------------------------------- 网络工具
    private static JSONObject fetchJson(String url) throws Exception {
        return new JSONObject(new String(readAll(open(url)), StandardCharsets.UTF_8));
    }

    private static InputStream open(String url) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setConnectTimeout(12000);
        conn.setReadTimeout(30000);
        conn.setInstanceFollowRedirects(true);
        conn.setRequestProperty("User-Agent", "MangjuanUpdate/1.0");
        int code = conn.getResponseCode();
        if (code != 200) throw new IllegalStateException("HTTP " + code);
        return conn.getInputStream();
    }

    private interface ProgressListener {
        void onProgress(int percent, long done, long total);
    }

    private static void download(String url, File target, ProgressListener listener) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setConnectTimeout(20000);
        conn.setReadTimeout(180000);
        conn.setInstanceFollowRedirects(true);
        conn.setRequestProperty("User-Agent", "MangjuanUpdate/1.0");
        conn.setRequestProperty("Accept-Encoding", "identity");
        int code = conn.getResponseCode();
        if (code != 200) throw new IllegalStateException("HTTP " + code);
        long total = conn.getContentLengthLong();
        if (total <= 0) total = -1;
        File partial = new File(target.getAbsolutePath() + ".part");
        long done = 0L;
        int lastPercent = -1;
        try (InputStream in = conn.getInputStream(); FileOutputStream out = new FileOutputStream(partial)) {
            byte[] buffer = new byte[16384];
            int read;
            while ((read = in.read(buffer)) > 0) {
                out.write(buffer, 0, read);
                done += read;
                if (done > 400L * 1024 * 1024) throw new IllegalStateException("更新包过大");
                int percent = total > 0 ? (int) Math.min(100L, done * 100L / total) : -1;
                if (listener != null && (percent != lastPercent)) {
                    lastPercent = percent;
                    listener.onProgress(percent < 0 ? 0 : percent, done, total);
                }
            }
        } finally {
            conn.disconnect();
        }
        if (total > 0 && done < total) throw new IllegalStateException("更新包下载不完整");
        if (!partial.renameTo(target)) throw new IllegalStateException("无法写入更新包");
    }

    private static byte[] readAll(InputStream in) throws Exception {
        java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        int read;
        while ((read = in.read(buffer)) > 0) out.write(buffer, 0, read);
        in.close();
        return out.toByteArray();
    }

    /** 最近一次检查结果的 JSON 快照（供网页桥读取）。 */
    static String lastUpdateCheckJson() {
        JSONObject o = new JSONObject();
        try {
            o.put("status", lastStatus);
            o.put("detail", lastDetail);
            o.put("remoteCode", lastRemoteCode);
            o.put("localCode", lastLocalCode);
            o.put("checkedAt", lastCheckAt);
        } catch (Exception ignored) {
            // 快照序列化失败时返回空对象，网页侧按缺省处理
        }
        return o.toString();
    }

    /** 后台线程回到主线程前，确认 Activity 仍在前台存活，避免对已销毁页面弹安装器 / Toast。 */
    private static boolean alive(Activity activity) {
        return activity != null && !activity.isFinishing() && !activity.isDestroyed();
    }

    private static void toast(final Activity activity, final String text) {
        MAIN.post(() -> {
            if (activity == null || activity.isFinishing()) return;
            Toast.makeText(activity, text, Toast.LENGTH_LONG).show();
        });
    }

    /** 注入 WebView 的 JS 桥：设置页 window.MjUpdate.checkUpdate(repo, url) / getVersion()。 */
    public static final class Bridge {
        private final Activity activity;

        public Bridge(Activity activity) {
            this.activity = activity;
        }

        @JavascriptInterface
        public void checkUpdate(String repo, String url) {
            checkManual(activity, repo, url);
        }

        @JavascriptInterface
        public int getVersion() {
            return currentVersion(activity);
        }

        @JavascriptInterface
        public String getVersionName() {
            return versionName(activity);
        }

        /** 首页更新卡：直接开始下载，原生对话框与网页进度条同步。 */
        @JavascriptInterface
        public void downloadUpdate(String apkUrl, String name) {
            android.webkit.WebView webView = activity instanceof MainActivity
                    ? ((MainActivity) activity).webView() : null;
            downloadAndInstall(activity, apkUrl, name, webView);
        }

        @JavascriptInterface
        public String getConfiguredUrl() {
            return configured(activity)[0];
        }

        @JavascriptInterface
        public String getConfiguredRepo() {
            return configured(activity)[1];
        }

        /**
         * 最近一次更新检查结果（JSON 字符串）：status / detail / remoteCode /
         * localCode / checkedAt。远端清单不可达时 status=unreachable，网页侧可据此
         * 提示“检查网络或代理后重试”，而不是把回退内置清单误报成已是最新。
         */
        @JavascriptInterface
        public String lastUpdateCheck() {
            return UpdateChecker.lastUpdateCheckJson();
        }

        @JavascriptInterface
        public void publish(String repo, String token, String tag, String changelog) {
            UpdateChecker.publish(activity, repo, token, tag, changelog);
        }

        /** 设置页「开启更新提醒」：此时才申请通知权限。 */
        @JavascriptInterface
        public void askNotifications() {
            MAIN.post(() -> {
                if (activity instanceof MainActivity) ((MainActivity) activity).askNotifications();
            });
        }

        /** 运行环境诊断（JSON 字符串）。 */
        @JavascriptInterface
        public String deviceInfo() {
            return Diagnostics.json(activity);
        }

        @JavascriptInterface
        public String diagnostics() {
            return Diagnostics.summary(activity);
        }

        /** 上次进程是否异常消失（原生崩溃/容器强杀）。 */
        @JavascriptInterface
        public String previousRun() {
            return App.previousRun(activity);
        }
    }
}
