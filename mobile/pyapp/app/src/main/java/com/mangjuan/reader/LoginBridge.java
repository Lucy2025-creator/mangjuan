package com.mangjuan.reader;

import android.app.Activity;
import android.content.Intent;
import android.os.Handler;
import android.os.Looper;
import android.webkit.JavascriptInterface;

import org.json.JSONObject;

/**
 * 给本机 WebView 的站点登录桥（5.0.0-alpha.14）。
 *
 * 只做两件事：打开内嵌登录 Activity；向后端请求退出某站会话。不开放任意 JS 执行，
 * 凭据输入 / 扫码 / 验证码均在 {@link LoginActivity} 的真实 WebView 内由用户手动完成。
 */
public final class LoginBridge {
    private final Activity activity;
    private final Handler main = new Handler(Looper.getMainLooper());

    public LoginBridge(Activity activity) {
        this.activity = activity;
    }

    /** 打开站点登录页；url 为空时回落到站点首页。 */
    @JavascriptInterface
    public void openLogin(String id, String name, String home, String kind, String url) {
        final String sid = str(id), sname = str(name), shome = str(home),
                skind = str(kind), surl = str(url);
        main.post(() -> {
            Intent intent = new Intent(activity, LoginActivity.class);
            intent.putExtra(LoginActivity.EXTRA_ID, sid);
            intent.putExtra(LoginActivity.EXTRA_NAME, sname);
            intent.putExtra(LoginActivity.EXTRA_HOME, shome);
            intent.putExtra(LoginActivity.EXTRA_KIND, skind);
            intent.putExtra(LoginActivity.EXTRA_URL, surl);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            activity.startActivity(intent);
        });
    }

    /** 退出某站：清空后端持久化会话，不触碰本机 WebView 的其他站点数据。 */
    @JavascriptInterface
    public void logout(String id) {
        final String sid = str(id);
        new Thread(() -> {
            try {
                JSONObject body = new JSONObject().put("id", sid);
                LoginActivity.postEngine("/api/site-login/logout", body);
            } catch (Exception ignored) {
                // 后端不可达时静默，Web 侧会再以状态回读为准
            }
        }).start();
    }

    private static String str(Object value) {
        return value == null ? "" : String.valueOf(value);
    }
}
