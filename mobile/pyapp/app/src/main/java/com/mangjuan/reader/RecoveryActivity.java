package com.mangjuan.reader;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.method.ScrollingMovementMethod;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/**
 * 上次启动没有走到「首页稳定 15 秒」就消失了：先不创建 WebView / Python，
 * 只显示上次停在哪一步。这样即使崩溃发生在 WebView 里，也有一次机会把证据拿出来。
 */
public class RecoveryActivity extends Activity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        BootLog.stage(this, "RecoveryActivity.onCreate");

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#080B0E"));
        root.setPadding(dp(20), dp(26), dp(20), dp(18));

        TextView title = new TextView(this);
        title.setText("上次启动没有完成");
        title.setTextColor(Color.parseColor("#E9F2F1"));
        title.setTextSize(21);
        root.addView(title);

        TextView last = new TextView(this);
        String lastLine = BootLog.lastLine(this);
        last.setText("最后一步：" + (lastLine.isEmpty() ? "（没有启动日志，可能是原生层直接退出）" : lastLine));
        last.setTextColor(Color.parseColor("#6EF2C4"));
        last.setTextSize(12);
        last.setPadding(0, dp(8), 0, dp(6));
        root.addView(last);

        TextView hint = new TextView(this);
        hint.setText("正常启动会继续加载首页；如果再闪退，下次还会回到这里。"
                + "请把下面「诊断信息」复制发给开发者。");
        hint.setTextColor(Color.parseColor("#7E9392"));
        hint.setTextSize(11);
        root.addView(hint);

        ScrollView scroll = new ScrollView(this);
        TextView body = new TextView(this);
        body.setText(detail());
        body.setTextColor(Color.parseColor("#B9CBC7"));
        body.setTextSize(10);
        body.setTypeface(android.graphics.Typeface.MONOSPACE);
        body.setTextIsSelectable(true);
        body.setMovementMethod(new ScrollingMovementMethod());
        GradientDrawable box = new GradientDrawable();
        box.setColor(Color.parseColor("#0C1216"));
        box.setCornerRadius(dp(10));
        box.setStroke(dp(1), Color.parseColor("#152024"));
        body.setBackground(box);
        body.setPadding(dp(12), dp(10), dp(12), dp(10));
        scroll.addView(body, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        LinearLayout.LayoutParams scrollParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        scrollParams.topMargin = dp(12);
        root.addView(scroll, scrollParams);

        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.VERTICAL);
        actions.setGravity(Gravity.CENTER);
        actions.setPadding(0, dp(12), 0, 0);

        Button normal = new Button(this);
        normal.setText("正常启动");
        normal.setAllCaps(false);
        normal.setOnClickListener(v -> {
            App.clearRunning(this);
            getSharedPreferences("mangjuan-boot", MODE_PRIVATE).edit().putBoolean("compat", false).apply();
            BootLog.stage(this, "RecoveryActivity -> normal start");
            Intent intent = new Intent(this, MainActivity.class);
            intent.putExtra("force_normal", true);
            intent.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            startActivity(intent);
            finish();
        });
        actions.addView(normal, fullWidth(0));

        Button compat = new Button(this);
        compat.setText("兼容模式启动（WebView 软件渲染）");
        compat.setAllCaps(false);
        compat.setOnClickListener(v -> {
            App.clearRunning(this);
            getSharedPreferences("mangjuan-boot", MODE_PRIVATE).edit().putBoolean("compat", true).apply();
            BootLog.stage(this, "RecoveryActivity -> compat start (persisted)");
            Intent intent = new Intent(this, MainActivity.class);
            intent.putExtra("compat_mode", true);
            intent.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            startActivity(intent);
            finish();
        });
        actions.addView(compat, fullWidth(8));

        Button copy = new Button(this);
        copy.setText("复制诊断");
        copy.setAllCaps(false);
        copy.setOnClickListener(v -> {
            ClipboardManager clipboard = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            if (clipboard != null) {
                clipboard.setPrimaryClip(ClipData.newPlainText("漫卷启动诊断", detail()));
                Toast.makeText(this, "已复制", Toast.LENGTH_SHORT).show();
            }
        });
        actions.addView(copy, fullWidth(8));

        Button close = new Button(this);
        close.setText("退出");
        close.setAllCaps(false);
        close.setOnClickListener(v -> finish());
        actions.addView(close, fullWidth(8));

        root.addView(actions);
        setContentView(root);

        getWindow().setStatusBarColor(Color.parseColor("#080B0E"));
        getWindow().setNavigationBarColor(Color.parseColor("#080B0E"));
    }

    private LinearLayout.LayoutParams fullWidth(int topMarginDp) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(topMarginDp);
        return params;
    }

    private String detail() {
        String crash = App.lastCrash(this);
        String engine = EngineError.lastError(this);
        return "== 诊断 ==\n" + Diagnostics.summary(this)
                + "\n\n== 上次运行标记 ==\n" + App.previousRun(this)
                + "\n\n== 启动日志 ==\n" + BootLog.tail(this)
                + "\n\n== 引擎错误 ==\n" + (engine.isEmpty() ? "（无）" : engine)
                + "\n\n== Java 崩溃 ==\n" + (crash.isEmpty() ? "（无）" : crash);
    }

    private int dp(int value) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value,
                getResources().getDisplayMetrics());
    }
}
