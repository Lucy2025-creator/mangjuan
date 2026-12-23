package com.mangjuan.reader;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.method.ScrollingMovementMethod;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/** 崩溃页：原生控件，不依赖 WebView，保证「闪退」至少能留下证据。 */
public class CrashActivity extends Activity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        String stack = getIntent().getStringExtra("stack");
        if (stack == null || stack.isEmpty()) stack = App.lastCrash(this);
        String full = Diagnostics.summary(this) + "\n\n" + (stack.isEmpty() ? "（没有捕获到 Java 堆栈）" : stack);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#080B0E"));
        root.setPadding(dp(20), dp(28), dp(20), dp(20));

        TextView title = new TextView(this);
        title.setText("漫卷遇到问题");
        title.setTextColor(Color.parseColor("#E9F2F1"));
        title.setTextSize(22);
        root.addView(title);

        TextView lead = new TextView(this);
        lead.setText("把下面这段发给开发者，就能定位是哪一步失败。");
        lead.setTextColor(Color.parseColor("#7E9392"));
        lead.setTextSize(12);
        lead.setPadding(0, dp(6), 0, dp(14));
        root.addView(lead);

        ScrollView scroll = new ScrollView(this);
        TextView body = new TextView(this);
        body.setText(full);
        body.setTextColor(Color.parseColor("#B9CBC7"));
        body.setTextSize(11);
        body.setTypeface(android.graphics.Typeface.MONOSPACE);
        body.setTextIsSelectable(true);
        body.setMovementMethod(new ScrollingMovementMethod());
        GradientDrawable box = new GradientDrawable();
        box.setColor(Color.parseColor("#0C1216"));
        box.setCornerRadius(dp(10));
        box.setStroke(dp(1), Color.parseColor("#152024"));
        body.setBackground(box);
        body.setPadding(dp(12), dp(12), dp(12), dp(12));
        scroll.addView(body, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(scroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        actions.setGravity(Gravity.CENTER);
        actions.setPadding(0, dp(14), 0, 0);

        Button copy = new Button(this);
        copy.setText("复制错误信息");
        copy.setAllCaps(false);
        copy.setOnClickListener(v -> {
            ClipboardManager clipboard = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            if (clipboard != null) {
                clipboard.setPrimaryClip(ClipData.newPlainText("漫卷错误信息", body.getText()));
                Toast.makeText(this, "已复制", Toast.LENGTH_SHORT).show();
            }
        });
        actions.addView(copy);

        Button close = new Button(this);
        close.setText("关闭");
        close.setAllCaps(false);
        close.setOnClickListener(v -> finish());
        LinearLayout.LayoutParams closeParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        closeParams.leftMargin = dp(12);
        actions.addView(close, closeParams);
        root.addView(actions);

        setContentView(root);
        getWindow().setStatusBarColor(Color.parseColor("#080B0E"));
        getWindow().setNavigationBarColor(Color.parseColor("#0C1216"));
    }

    private int dp(int value) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value,
                getResources().getDisplayMetrics());
    }
}
