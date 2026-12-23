package com.mangjuan.reader;

import android.app.Application;
import android.content.Context;
import android.os.Build;
import android.os.Process;
import android.util.Log;

import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStreamWriter;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * 进程入口。装一个全局崩溃捕获：把堆栈写到私有目录，再拉一个原生错误页，
 * 避免「点开就没了」——至少在兼容层里能看见到底哪一步死的。
 *
 * 另外留一个 running 标记：进程如果被原生层直接杀死（信号崩溃、容器强杀），
 * Java 捕获不到，下次启动就能凭标记提示「上次没有正常退出」。
 */
public class App extends Application {

    static final String CRASH_DIR = "crash";
    static final String CRASH_FILE = "last-crash.txt";
    static final String RUNNING_FILE = "running.txt";

    private static volatile boolean unfinished = false;

    @Override
    public void onCreate() {
        super.onCreate();
        String prior = previousRun(this);
        // 旧版本留下的崩溃标记不算数：升级后第一次先正常启动，崩了再进恢复页
        unfinished = prior.contains("version=" + version(this));
        if (!unfinished) clearRunning(this);
        BootLog.stage(this, "Application.onCreate prior=" + (prior.isEmpty() ? "-" : "yes")
                + " unfinished=" + unfinished);
        final Thread.UncaughtExceptionHandler previous = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((thread, error) -> {
            BootLog.stage(this, "FATAL " + error.getClass().getName() + ": " + error.getMessage());
            try {
                saveCrash(this, thread, error);
            } catch (Throwable ignored) {
            }
            // 不再拉起 CrashActivity：主线程已经死了，Activity 起不来，反而会造成闪一下。
            // 崩溃现场留在文件里，下次启动由 RecoveryActivity 显示。
            if (previous != null) {
                try {
                    previous.uncaughtException(thread, error);
                    return;
                } catch (Throwable ignored) {
                }
            }
            Process.killProcess(Process.myPid());
            System.exit(10);
        });
        markRunning(this);
        BootLog.stage(this, "Application.onCreate done");
    }

    static boolean unfinishedRun() {
        return unfinished;
    }

    static void clearRunning(Context context) {
        unfinished = false;
        try {
            new File(dir(context), RUNNING_FILE).delete();
        } catch (Throwable ignored) {
        }
    }

    static File dir(Context context) {
        File base = context.getFilesDir();
        File target = new File(base, CRASH_DIR);
        if (!target.isDirectory()) target.mkdirs();
        return target;
    }

    static void markRunning(Context context) {
        try (OutputStreamWriter writer = new OutputStreamWriter(
                new FileOutputStream(new File(dir(context), RUNNING_FILE)), StandardCharsets.UTF_8)) {
            writer.write("version=" + version(context) + "\n");
            writer.write("time=" + stamp() + "\n");
            writer.write(device(context));
        } catch (Throwable ignored) {
        }
    }

    static void markHealthy(Context context) {
        BootLog.stage(context, "healthy: main page stable 15s");
        unfinished = false;
        File marker = new File(dir(context), RUNNING_FILE);
        if (marker.isFile()) marker.delete();
    }

    /** 上次进程没走正常路径就消失了？返回当时的记录，否则空串。 */
    static String previousRun(Context context) {
        File marker = new File(dir(context), RUNNING_FILE);
        if (!marker.isFile()) return "";
        return readFile(marker);
    }

    static String lastCrash(Context context) {
        File file = new File(dir(context), CRASH_FILE);
        if (!file.isFile()) return "";
        return readFile(file);
    }

    /** 不用 java.nio.file：minSdk 24 上它要到 API 26 才有。 */
    static String readFile(File file) {
        try (java.io.FileInputStream in = new java.io.FileInputStream(file)) {
            java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
            byte[] buffer = new byte[4096];
            int read;
            while ((read = in.read(buffer)) > 0) out.write(buffer, 0, read);
            return out.toString("UTF-8");
        } catch (Throwable error) {
            return "";
        }
    }

    static void saveCrash(Context context, Thread thread, Throwable error) {
        String text = describe(context, thread, error);
        try (OutputStreamWriter writer = new OutputStreamWriter(
                new FileOutputStream(new File(dir(context), CRASH_FILE)), StandardCharsets.UTF_8)) {
            writer.write(text);
        } catch (Throwable ignored) {
        }
        Log.e("Mangjuan", text);
    }

    static String describe(Context context, Thread thread, Throwable error) {
        StringWriter buffer = new StringWriter();
        PrintWriter writer = new PrintWriter(buffer);
        writer.println("time=" + stamp());
        writer.println("thread=" + (thread == null ? "?" : thread.getName()));
        writer.println(device(context));
        writer.println("bootLast=" + BootLog.lastLine(context));
        if (error != null) error.printStackTrace(writer);
        writer.flush();
        return buffer.toString();
    }

    static String version(Context context) {
        try {
            return context.getPackageManager().getPackageInfo(context.getPackageName(), 0).versionName;
        } catch (Throwable error) {
            return "?";
        }
    }

    static String stamp() {
        return new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(new Date());
    }

    static String abis() {
        StringBuilder text = new StringBuilder();
        for (String abi : Build.SUPPORTED_ABIS) {
            if (text.length() > 0) text.append(',');
            text.append(abi);
        }
        return text.toString();
    }

    static String device(Context context) {
        StringBuilder text = new StringBuilder();
        text.append("model=").append(Build.MANUFACTURER).append(' ').append(Build.MODEL).append('\n');
        text.append("android=").append(Build.VERSION.RELEASE).append(" (API ").append(Build.VERSION.SDK_INT).append(")\n");
        text.append("abis=").append(abis()).append('\n');
        text.append("pageSize=").append(Diagnostics.pageSize()).append('\n');
        text.append("webview=").append(Diagnostics.webViewPackage(context)).append('\n');
        return text.toString();
    }
}
