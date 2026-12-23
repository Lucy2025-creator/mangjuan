package com.mangjuan.reader;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.os.Build;
import android.system.Os;
import android.system.OsConstants;
import android.webkit.WebView;

import org.json.JSONObject;

import java.util.Locale;

/** 运行环境诊断：兼容层里最容易缺的东西都列出来，方便判断闪退原因。 */
public final class Diagnostics {

    private Diagnostics() {
    }

    /** 内核页大小。16 KB 页的设备上，4 KB 对齐的原生库直接 dlopen 会失败。 */
    public static long pageSize() {
        try {
            return Os.sysconf(OsConstants._SC_PAGESIZE);
        } catch (Throwable error) {
            return -1;
        }
    }

    public static String webViewPackage(Context context) {
        try {
            PackageInfo info = WebView.getCurrentWebViewPackage();
            if (info == null) return "none";
            return info.packageName + " " + info.versionName;
        } catch (Throwable error) {
            return "unavailable: " + error.getClass().getSimpleName();
        }
    }

    public static String json(Context context) {
        JSONObject data = new JSONObject();
        try {
            data.put("version", App.version(context));
            data.put("model", Build.MANUFACTURER + " " + Build.MODEL);
            data.put("android", Build.VERSION.RELEASE + " / API " + Build.VERSION.SDK_INT);
            data.put("abis", App.abis());
            data.put("pageSize", pageSize());
            data.put("webview", webViewPackage(context));
            data.put("pythonStarted", PythonState.started());
            data.put("pythonError", PythonState.error());
            data.put("pythonDetail", PythonState.detail());
            data.put("pythonRootClass", PythonState.rootClass());
            data.put("pythonRootMessage", PythonState.rootMessage());
            data.put("pythonUnrecoverable", PythonState.unrecoverable());
            data.put("engineError", EngineError.lastError(context));
            data.put("crash", App.lastCrash(context));
            data.put("previousRun", App.previousRun(context));
            data.put("bootLast", BootLog.lastLine(context));
            data.put("bootLog", BootLog.tail(context));
            data.put("dir", App.dir(context).getAbsolutePath());
        } catch (Throwable error) {
            try {
                data.put("error", String.valueOf(error));
            } catch (Throwable ignored) {
            }
        }
        return data.toString();
    }

    public static String summary(Context context) {
        String python = PythonState.started() ? "已启动"
                : "未启动 " + PythonState.error()
                        + (PythonState.unrecoverable() ? "（不可原地重试，需重启进程）" : "");
        String engine = EngineError.lastError(context);
        return String.format(Locale.US,
                "型号：%s %s\n系统：Android %s（API %d）\nABI：%s\n页大小：%s\nWebView：%s\nPython：%s\n引擎错误：%s\n崩溃记录：%s\n最后启动阶段：%s",
                Build.MANUFACTURER, Build.MODEL, Build.VERSION.RELEASE, Build.VERSION.SDK_INT,
                App.abis(), pageSize(), webViewPackage(context), python,
                engine.isEmpty() ? "无" : "有（完整堆栈见下方 engine-error）",
                App.lastCrash(context).isEmpty() ? "无" : "有（见下方）",
                BootLog.lastLine(context).isEmpty() ? "无" : BootLog.lastLine(context));
    }
}
