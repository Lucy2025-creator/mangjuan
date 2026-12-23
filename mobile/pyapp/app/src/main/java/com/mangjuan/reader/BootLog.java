package com.mangjuan.reader;

import android.content.Context;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * 启动阶段日志。每次写一行都 flush + fsync，进程被原生层直接杀掉也不会丢。
 * 下次启动时由 RecoveryActivity 读出来，能准确停在「最后走到哪一步」。
 */
public final class BootLog {

    private static final Object LOCK = new Object();
    private static final String FILE = "boot.log";
    private static final long MAX_BYTES = 64 * 1024;

    private BootLog() {
    }

    static File file(Context context) {
        return new File(App.dir(context), FILE);
    }

    public static void stage(Context context, String text) {
        synchronized (LOCK) {
            try {
                File target = file(context);
                // 超上限时保留尾部 16KB，而不是整份删除：上次失败的证据不能被清掉。
                if (target.length() > MAX_BYTES) {
                    String tail = tail(context);
                    try (FileOutputStream out = new FileOutputStream(target, false)) {
                        out.write(tail.getBytes(StandardCharsets.UTF_8));
                        out.flush();
                        out.getFD().sync();
                    }
                }
                String line = new SimpleDateFormat("HH:mm:ss.SSS", Locale.US).format(new Date())
                        + " " + text + "\n";
                try (FileOutputStream out = new FileOutputStream(target, true)) {
                    out.write(line.getBytes(StandardCharsets.UTF_8));
                    out.flush();
                    out.getFD().sync();
                }
            } catch (Throwable ignored) {
                // 日志本身绝不能影响启动
            }
        }
    }

    public static void clear(Context context) {
        synchronized (LOCK) {
            try {
                file(context).delete();
            } catch (Throwable ignored) {
            }
        }
    }

    /** 最近 12 KB，够看出最后几个阶段。 */
    public static String tail(Context context) {
        synchronized (LOCK) {
            try {
                File target = file(context);
                if (!target.isFile()) return "";
                long length = target.length();
                long skip = Math.max(0, length - 12 * 1024);
                try (FileInputStream in = new FileInputStream(target)) {
                    long left = skip;
                    while (left > 0) {
                        long n = in.skip(left);
                        if (n <= 0) break;
                        left -= n;
                    }
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    byte[] buffer = new byte[4096];
                    int read;
                    while ((read = in.read(buffer)) > 0) out.write(buffer, 0, read);
                    return out.toString("UTF-8");
                }
            } catch (Throwable error) {
                return "";
            }
        }
    }

    public static String lastLine(Context context) {
        String text = tail(context).trim();
        if (text.isEmpty()) return "";
        int index = text.lastIndexOf('\n');
        return index < 0 ? text : text.substring(index + 1);
    }
}
