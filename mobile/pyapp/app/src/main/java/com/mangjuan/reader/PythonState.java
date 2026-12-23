package com.mangjuan.reader;

/** Python 引擎状态，给诊断页和启动失败提示共用。 */
public final class PythonState {
    private static volatile boolean started = false;
    private static volatile String error = "";
    private static volatile String detail = "";
    private static volatile String rootClass = "";
    private static volatile String rootMessage = "";
    /** Chaquopy Python 已进入不可重试失败态：原地重试只会再次抛包装异常，必须重启进程。 */
    private static volatile boolean unrecoverable = false;

    private PythonState() {
    }

    public static void ok() {
        error = "";
        detail = "";
        rootClass = "";
        rootMessage = "";
        unrecoverable = false;
        started = true;
    }

    public static void fail(String headline, String fullDetail, boolean unrecoverable) {
        started = false;
        error = headline == null ? "unknown" : headline;
        detail = EngineError.cap(fullDetail);
        // 一旦标记为不可恢复，后续普通失败不能把它洗白成可原地重试。
        unrecoverable = PythonState.unrecoverable || unrecoverable;
    }

    /** 解析异常链：首异常类名/消息/完整堆栈，不吞异常。 */
    public static void fail(Throwable error, boolean unrecoverable) {
        if (error == null) {
            fail("unknown", "", unrecoverable);
            return;
        }
        rootClass = error.getClass().getName();
        rootMessage = String.valueOf(error.getMessage() == null ? "" : error.getMessage());
        fail(rootClass + ": " + rootMessage, EngineError.formatFull(error), unrecoverable);
    }

    public static boolean started() {
        return started;
    }

    public static String error() {
        return error;
    }

    /** 完整可复制详情（cause 链 + suppressed，64KB 以内）。 */
    public static String detail() {
        return detail;
    }

    public static String rootClass() {
        return rootClass;
    }

    public static String rootMessage() {
        return rootMessage;
    }

    public static boolean unrecoverable() {
        return unrecoverable;
    }
}
