package com.mangjuan.reader;

import android.content.Context;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.HashSet;
import java.util.Locale;
import java.util.Set;

/**
 * 引擎启动异常的全链路记录。
 *
 * 问题背景：Chaquopy 的 Python 一旦在本进程启动失败，再次调用 Python.start 只会抛出
 * 二次包装的 IllegalStateException（"Python startup previously failed, and cannot be retried"），
 * 首异常的堆栈会丢失。这里在第一次失败时就遍历 cause 链与 suppressed，把完整堆栈落盘，
 * 并同步进 BootLog（64KB 以内），供诊断页/恢复页复制。
 *
 * 证据策略：engine-error.txt 追加写入，重试/重启进程都不清空；超出上限时把旧内容
 * 轮转成 engine-error-prev.txt，保留上一轮失败记录。
 */
public final class EngineError {

    static final String FILE = "engine-error.txt";
    static final String PREV_FILE = "engine-error-prev.txt";
    private static final long MAX_FILE_BYTES = 256 * 1024;
    /** 内存里给 UI/诊断保留的详情上限，避免一次失败把进程内存撑大。 */
    static final int MAX_MEMORY_CHARS = 64 * 1024;

    private EngineError() {
    }

    /** 纯 Java：把异常及其 cause 链、suppressed 完整展开成文本（不依赖 Android）。 */
    public static String formatFull(Throwable error) {
        StringWriter buffer = new StringWriter();
        PrintWriter writer = new PrintWriter(buffer);
        Throwable current = error;
        int depth = 0;
        Set<Throwable> seen = new HashSet<>();
        while (current != null && seen.add(current)) {
            if (depth > 0) writer.println();
            writer.println("[" + depth + "] " + current.getClass().getName()
                    + (current.getMessage() == null ? "" : ": " + current.getMessage()));
            Throwable[] suppressed = current.getSuppressed();
            for (Throwable child : suppressed) {
                writer.print("    suppressed: ");
                child.printStackTrace(writer);
            }
            current = current.getCause();
            depth++;
        }
        writer.flush();
        return buffer.toString();
    }

    /** 首异常短标题：类名 + 消息。 */
    public static String headline(Throwable error) {
        if (error == null) return "unknown";
        return error.getClass().getSimpleName() + ": "
                + (error.getMessage() == null ? "" : error.getMessage());
    }

    /** 截断到 64KB 以内，保留头部（首异常信息在最前面）。 */
    public static String cap(String text) {
        if (text == null) return "";
        return text.length() <= MAX_MEMORY_CHARS
                ? text
                : text.substring(0, MAX_MEMORY_CHARS) + "\n…（堆栈过长，已截断）";
    }

    /**
     * 落盘：追加到 engine-error.txt；超出上限时旧内容轮转为 engine-error-prev.txt。
     * 同时把首异常类名/消息/堆栈写进 BootLog（BootLog 自身有 64KB 上限保护）。
     */
    public static void record(Context context, Throwable error, String stage) {
        String full = formatFull(error);
        String head = headline(error);
        String stamp = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(new Date());
        StringBuilder entry = new StringBuilder();
        entry.append("===== engine error ").append(stage == null ? "" : stage)
                .append(" ").append(stamp).append(" =====\n");
        entry.append(App.device(context));
        entry.append("headline: ").append(head).append('\n');
        entry.append(full).append('\n');
        try {
            File target = new File(App.dir(context), FILE);
            byte[] existing = target.isFile() ? readAllBytes(target) : new byte[0];
            if (existing.length + entry.length() > MAX_FILE_BYTES) {
                File prev = new File(App.dir(context), PREV_FILE);
                if (prev.isFile()) prev.delete();
                if (target.isFile()) target.renameTo(prev);
            }
            try (FileOutputStream out = new FileOutputStream(target, true)) {
                out.write(entry.toString().getBytes(StandardCharsets.UTF_8));
                out.flush();
                out.getFD().sync();
            }
        } catch (Throwable ignored) {
            // 证据落盘失败不能拖死启动流程
        }
        BootLog.stage(context, "engine FAILED " + head);
        for (String line : full.split("\n")) {
            BootLog.stage(context, "  " + line);
        }
    }

    /** 读取已落盘的引擎错误详情；主文件为空时回退到上一轮轮转记录。 */
    public static String lastError(Context context) {
        File target = new File(App.dir(context), FILE);
        String text = readAll(target);
        if (text.isEmpty()) text = readAll(new File(App.dir(context), PREV_FILE));
        return text;
    }

    private static String readAll(File file) {
        byte[] raw = readAllBytes(file);
        return raw.length == 0 ? "" : new String(raw, StandardCharsets.UTF_8);
    }

    private static byte[] readAllBytes(File file) {
        if (!file.isFile()) return new byte[0];
        try (FileInputStream in = new FileInputStream(file)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[4096];
            int read;
            while ((read = in.read(buffer)) > 0) out.write(buffer, 0, read);
            return out.toByteArray();
        } catch (Throwable error) {
            return new byte[0];
        }
    }
}
