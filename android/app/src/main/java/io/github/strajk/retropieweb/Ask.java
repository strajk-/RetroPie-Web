package io.github.strajk.retropieweb;

import android.app.Activity;
import android.app.Dialog;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.graphics.drawable.StateListDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** A question with two answers, in the start page's look (a dark card, the arcade's colour on the answer it asks
 *  for). Made for the remote: the ring starts on that answer, so OK confirms and one arrow press reaches the other;
 *  Back counts as that answer too (pressing Back twice does what the first Back was for). A tap beside the card,
 *  like the other answer, keeps things as they are. */
final class Ask {
    private static final int PANEL = 0xFF1D2129, LINE = 0xFF343B48, BTN = 0xFF262B35,
            FG = 0xFFE9ECF1, DIM = 0xFF9AA2B0;

    static void show(Activity activity, String title, String text, String yes, String no, int accent, Runnable onYes) {
        Dialog d = new Dialog(activity);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);
        LinearLayout card = new LinearLayout(activity);
        card.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(activity, 28);
        card.setPadding(pad, dp(activity, 24), pad, dp(activity, 22));
        card.setBackground(round(PANEL, dp(activity, 18), LINE, dp(activity, 1)));

        TextView t = new TextView(activity);
        t.setText(title);
        t.setTextColor(FG);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
        t.setTypeface(Typeface.create("sans-serif-medium", Typeface.BOLD));
        card.addView(t);

        TextView s = new TextView(activity);
        s.setText(text);
        s.setTextColor(DIM);
        s.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        s.setLineSpacing(0, 1.25f);
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(-1, -2);
        sp.topMargin = dp(activity, 8);
        card.addView(s, sp);

        LinearLayout row = new LinearLayout(activity);
        row.setGravity(Gravity.END);
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(-1, -2);
        rp.topMargin = dp(activity, 22);
        card.addView(row, rp);
        Button stay = button(activity, no, BTN);
        Button go = button(activity, yes, accent);
        row.addView(stay);
        LinearLayout.LayoutParams gp = new LinearLayout.LayoutParams(-2, -2);
        gp.leftMargin = dp(activity, 12);
        row.addView(go, gp);

        stay.setOnClickListener(v -> d.dismiss());
        go.setOnClickListener(v -> { d.dismiss(); onYes.run(); });
        d.setOnKeyListener((dlg, key, e) -> {
            if (key != KeyEvent.KEYCODE_BACK) return false;
            if (e.getAction() == KeyEvent.ACTION_UP && !e.isCanceled()) { d.dismiss(); onYes.run(); }
            return true;
        });
        if (android.os.Build.VERSION.SDK_INT >= 33) {       // there Back comes through Android's back callbacks
            d.getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, () -> { d.dismiss(); onYes.run(); });
        }
        d.setCanceledOnTouchOutside(true);
        d.setContentView(card);
        Window w = d.getWindow();
        if (w != null) {
            w.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
            w.setLayout(Math.min(dp(activity, 460), (int) (activity.getResources().getDisplayMetrics().widthPixels * 0.9)), -2);
            w.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
            w.setDimAmount(0.6f);
        }
        d.show();
        go.requestFocus();
    }

    private static Button button(Activity a, String label, int color) {
        Button b = new Button(a);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextColor(FG);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        b.setTypeface(Typeface.create("sans-serif-medium", Typeface.BOLD));
        b.setMinWidth(dp(a, 104));
        b.setMinHeight(dp(a, 44));
        b.setPadding(dp(a, 20), 0, dp(a, 20), 0);
        b.setStateListAnimator(null);
        b.setFocusable(true);
        b.setFocusableInTouchMode(false);
        int r = dp(a, 12);
        StateListDrawable st = new StateListDrawable();
        st.addState(new int[]{android.R.attr.state_focused}, round(color, r, Color.WHITE, dp(a, 3)));   // the ring
        st.addState(new int[]{}, round(color, r, color == BTN ? LINE : color, dp(a, 1)));
        b.setBackground(new RippleDrawable(ColorStateList.valueOf(0x33FFFFFF), st, null));
        return b;
    }

    private static GradientDrawable round(int fill, int radius, int stroke, int width) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(fill);
        g.setCornerRadius(radius);
        g.setStroke(width, stroke);
        return g;
    }

    private static int dp(Activity a, int v) {
        return Math.round(v * a.getResources().getDisplayMetrics().density);
    }

    private Ask() {
    }
}
