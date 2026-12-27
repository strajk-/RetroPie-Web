package io.github.strajk.retropieweb;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.view.InputDevice;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebBackForwardList;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.window.OnBackInvokedDispatcher;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** One window: the start page (assets/start, the same files as in the browser preview) and, once an arcade is
 *  chosen, that arcade's web panel. The start page reaches the app through window.ArcadeApp (see start.js). */
public class MainActivity extends Activity {

    private static final String START = "file:///android_asset/start/index.html";
    private static final long CHECK_EVERY_MS = 10_000;
    private static final long GONE_MS = 20_000;          // an arcade shutting down still answers for a few seconds
    private static final long SEARCH_MS = 6_000;           // "Looking for arcades…" this long after the app comes up
    private static final long PAIR_POLL_MS = 1_500;        // how often the app asks whether its code was entered
    private static final long UPDATE_CHECK_MS = 3_600_000; // an app left open: look for an update again after an hour

    private WebView web;
    private Arcades arcades;
    private Keys keys;
    private Discovery discovery;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newCachedThreadPool();
    private volatile boolean onStart = true;     // the start page is showing (the bridge answers only to it)
    private volatile String state = "{}";        // the arcades and the search, for the start page's first draw
    private boolean searching = true;            // just started looking for arcades on the network
    private boolean resumed;
    private String shown;                        // the arcade whose panel is open (or was last)
    private View fullView;                       // the panel in full screen (onShowCustomView), or null
    private android.window.OnBackInvokedCallback fullBack;   // Android 13+: Back while in full screen (fullView)
    private NativeVideo video;                   // the Native Player (the live view's other player)
    private Pairing pairing;                     // the code the start page shows, while it shows one
    private String pairWhenBack;                 // pair with this arcade once the start page is back (it dropped our key)
    private long lastKeySignIn;
    private Updater.Release update;              // a newer app, when the latest release carries one
    private Updater.Release job;                 // the version being downloaded and installed (newer or older)
    private boolean handedOver;                  // the APK is with Android's install screens
    private String jobStatus, jobError;          // downloading | installing | permission | error
    private double jobProgress, jobSpeed;        // 0..1; bytes a second, smoothed
    private long jobLeft = -1;                   // seconds still to go, -1 while not known yet
    private java.util.List<Updater.Release> versions;   // every app version the releases carry (the version dialog)
    private String versionsStatus, versionsError;       // loading | ok | error
    private long lastUpdateCheck;
    private final java.util.concurrent.atomic.AtomicBoolean jobStop = new java.util.concurrent.atomic.AtomicBoolean();

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        arcades = new Arcades(this);
        keys = new Keys(this);
        for (Arcades.Arcade a : arcades.list) a.paired = keys.has(a.uid);
        discovery = new Discovery(this);
        try {
            snapshot();                           // the saved arcades, ready for the start page's first draw
        } catch (JSONException ignored) {
        }
        if ((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0) WebView.setWebContentsDebuggingEnabled(true);

        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.bg));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);   // the stream and its sound start on their own, as in a browser
        s.setAllowFileAccess(false);                      // only the app's own pages (android_asset) are local
        s.setAllowContentAccess(false);
        web.addJavascriptInterface(new Bridge(), "ArcadeApp");
        web.setWebChromeClient(new WebChromeClient() {
            // the panel's full screen: the page fills the screen, and on phones the system bars go away too
            @Override
            public void onShowCustomView(View view, CustomViewCallback done) {
                if (fullView != null) { done.onCustomViewHidden(); return; }
                fullView = view;
                ((ViewGroup) getWindow().getDecorView()).addView(view, new FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
                systemBars(false);
                // Back goes to the page first here too (the web view's own would just leave full screen): the
                // page may have a menu open or its bar hidden, which Back brings back first (back())
                if (Build.VERSION.SDK_INT >= 33) {
                    fullBack = MainActivity.this::back;
                    getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_OVERLAY, fullBack);
                }
            }

            @Override
            public void onHideCustomView() {
                if (fullView == null) return;
                ((ViewGroup) getWindow().getDecorView()).removeView(fullView);
                fullView = null;
                if (fullBack != null) {
                    getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback(fullBack);
                    fullBack = null;
                }
                systemBars(true);
                web.requestFocus();
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                video.reset();                        // a page that leaves takes its picture with it
                onStart = url != null && url.startsWith(START);
                if (!onStart && atLogin(url)) view.stopLoading();
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                onStart = url != null && url.startsWith(START);
                if (!onStart) return;
                push(null);
                if (pairWhenBack != null) {
                    web.evaluateJavascript("Start.pair(" + JSONObject.quote(pairWhenBack) + ")", null);
                    pairWhenBack = null;
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                // links stay in this window; the panel's sign-in page may be handled by the app (atLogin)
                return request.isForMainFrame() && atLogin(request.getUrl().toString());
            }
        });
        CookieManager.getInstance().setAcceptCookie(true);
        // The page stays clear of the system bars (phones) and of the on-screen keyboard: since Android 15 the app
        // draws behind them and makes room itself. The page area then really gets smaller while one types.
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(getColor(R.color.bg));      // what the page shows where it is see-through (the Native Player)
        root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((v, in) -> {
                android.graphics.Insets bars = in.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                android.graphics.Insets ime = in.getInsets(WindowInsets.Type.ime());
                v.setPadding(bars.left, bars.top, bars.right, Math.max(bars.bottom, ime.bottom));
                return WindowInsets.CONSUMED;
            });
        }
        video = new NativeVideo(this, root, web, this::onArcadePanel, this::systemBars);
        if ((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0 && getIntent() != null) {   // trying settings (debug builds)
            String t = getIntent().getStringExtra("nv.trials");
            if (t != null) video.testTrials = t;
            video.testNoLag = getIntent().getBooleanExtra("nv.nolag", false);
            video.testNoDirect = getIntent().getBooleanExtra("nv.nodirect", false);
            video.testBreakDirect = getIntent().getBooleanExtra("nv.breakdirect", false);
            DirectDecoder.testRender = getIntent().getIntExtra("nv.render", 2);
        }
        web.addJavascriptInterface(video.new Bridge(), "ArcadeVideo");
        setContentView(root);
        web.requestFocus();
        web.loadUrl(START);

        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::back);
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        if (handedOver && "installing".equals(jobStatus)) {
            // back from Android's install screens with this app still running: it didn't install (when it does,
            // Android closes this app)
            handedOver = false;
            jobFailed("Version " + job.version + " wasn’t installed.");
        }
        searching = true;
        discovery.start(this::found);
        ui.removeCallbacks(endSearch);
        ui.postDelayed(endSearch, SEARCH_MS);
        checkAll();
        if (System.currentTimeMillis() - lastUpdateCheck > UPDATE_CHECK_MS) checkUpdate();   // every start, too
    }

    @Override
    protected void onPause() {
        resumed = false;
        discovery.stop();
        ui.removeCallbacks(endSearch);
        ui.removeCallbacks(checker);
        CookieManager.getInstance().flush();              // stay signed in when Android closes the app
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        io.shutdownNow();
        video.destroy();
        web.destroy();
        super.onDestroy();
    }

    /* ---- keys. Back: the start page closes its dialogs or quits; on a panel, back through its pages to the
       start page. Menu: the start page's options for the focused arcade. (Telling the TV remote from keyboards
       and gamepads on the panel's pages comes later.) */
    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() {                         // Android 12 and older
        back();
    }

    /** Back: on the start page its own (dialogs, then quit); on a panel, first whatever is open there (a menu, a
     *  dialog, a layer: tv.js), then full screen, then back through its pages, and before the step back to the
     *  list of arcades a question (Ask: the ring on Leave, so OK or a second Back leaves). Home is Android's own
     *  and never asks: the app just goes to the background, the panel stays as it is. */
    private void back() {
        if (onStart) {
            web.evaluateJavascript("Start.back()", null);
            return;
        }
        web.evaluateJavascript("window.ArcadeTV ? ArcadeTV.back() : false", r -> {
            if ("true".equals(r)) return;
            if (fullView != null) web.evaluateJavascript("document.exitFullscreen && document.exitFullscreen()", null);
            else if (video.fullscreen) web.evaluateJavascript("toggleFullscreen()", null);
            else if (!leavesArcade()) web.goBack();
            else askLeave();
        });
    }

    /** Whether one step back leaves the arcade's panel for the list of arcades. */
    private boolean leavesArcade() {
        WebBackForwardList h = web.copyBackForwardList();
        int i = h.getCurrentIndex();
        return i <= 0 || h.getItemAtIndex(i - 1) == null || h.getItemAtIndex(i - 1).getUrl().startsWith(START);
    }

    private void askLeave() {
        Arcades.Arcade a = shown == null ? null : arcades.get(shown);
        int accent = 0xFFE2483D;
        try {
            if (a != null && a.accent != null) accent = android.graphics.Color.parseColor(a.accent);
        } catch (IllegalArgumentException ignored) {
        }
        Ask.show(this, "Leave " + (a != null ? a.name : "the arcade") + "?",
                "Back to your list of arcades. The arcade itself keeps running.", "Leave", "Stay", accent, this::toStart);
    }

    /** From an arcade's panel back to the list of arcades: the step back when the list is the page before it. */
    private void toStart() {
        if (onStart) return;
        WebBackForwardList h = web.copyBackForwardList();
        int i = h.getCurrentIndex();
        if (i > 0 && h.getItemAtIndex(i - 1).getUrl().startsWith(START)) web.goBack();
        else web.loadUrl(START);
    }

    @SuppressWarnings("deprecation")
    private void systemBars(boolean show) {
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController c = getWindow().getInsetsController();
            if (c == null) return;
            if (show) {
                c.show(WindowInsets.Type.systemBars());
            } else {
                c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                c.hide(WindowInsets.Type.systemBars());
            }
        } else {
            getWindow().getDecorView().setSystemUiVisibility(show ? 0 : View.SYSTEM_UI_FLAG_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
        }
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        // Back in full screen (Android 12 and older; 13+ has fullBack): the page's first, not the web view's own
        if (e.getKeyCode() == KeyEvent.KEYCODE_BACK && fullView != null) {
            if (e.getAction() == KeyEvent.ACTION_UP && !e.isCanceled()) back();
            return true;
        }
        // the remote's Menu button, or a game controller's (≡, Start to Android): the start page's Options.
        // On an arcade's panel both stay what they are there.
        int k = e.getKeyCode();
        if ((k == KeyEvent.KEYCODE_MENU || k == KeyEvent.KEYCODE_BUTTON_START) && onStart) {
            if (e.getAction() == KeyEvent.ACTION_UP) web.evaluateJavascript("Start.key('menu')", null);
            return true;
        }
        if (!onStart) {
            // a game controller is the arcade's (the page reads it as a gamepad): not Android's stand-ins for it,
            // A as OK, B as Back, the D-pad and stick as arrows
            if ((e.getFlags() & KeyEvent.FLAG_FALLBACK) != 0 && isPad(e.getDevice())) return true;
            // a remote whose Back comes as Escape (remotes that are keyboards to Android): Back, never a key for the
            // page. Else the page closed its menu on Escape, and Android then sent a Back of its own for the key the
            // app left unhandled, which found nothing open any more and asked to leave the arcade.
            if (k == KeyEvent.KEYCODE_ESCAPE && fromRemote(e)) {
                if (e.getAction() == KeyEvent.ACTION_UP && !e.isCanceled()) back();
                return true;
            }
            // the TV remote moves through the panel (tv.js); a keyboard stays the arcade's controller
            String nav = navKey(k);
            if (nav != null && fromRemote(e)) {
                if (e.getAction() == KeyEvent.ACTION_DOWN && (!"ok".equals(nav) || e.getRepeatCount() == 0)) {
                    web.evaluateJavascript("window.ArcadeTV ? ArcadeTV.key('" + nav + "') : 'missing'", r -> {
                        if ("\"native\"".equals(r)) pressKey(KeyEvent.KEYCODE_DPAD_CENTER);   // a text box or list: the TV's own
                        else if ("\"missing\"".equals(r)) pressKey(k);                  // a panel older than tv.js
                    });
                }
                return true;
            }
        }
        // OK (or a controller's A) held on an arcade: its options, as TV apps do. A short press acts on release.
        if (onStart && isOk(k) && (e.getFlags() & KeyEvent.FLAG_SOFT_KEYBOARD) == 0) {
            if (e.getAction() == KeyEvent.ACTION_DOWN) {
                if (e.getRepeatCount() == 0) {
                    okDown = e;
                    okHeld = false;
                    ui.postDelayed(okHold, ViewConfiguration.getLongPressTimeout());
                }
            } else if (e.getAction() == KeyEvent.ACTION_UP && okDown != null) {
                ui.removeCallbacks(okHold);
                KeyEvent down = okDown;
                okDown = null;
                if (!okHeld) pressOk(down);
            }
            return true;
        }
        return super.dispatchKeyEvent(e);
    }

    private KeyEvent okDown;            // the OK press being held, not given to the page yet
    private boolean okHeld;             // held long enough: the page has it as a long press, the release does nothing

    private static String navKey(int k) {
        switch (k) {
            case KeyEvent.KEYCODE_DPAD_UP: return "up";
            case KeyEvent.KEYCODE_DPAD_DOWN: return "down";
            case KeyEvent.KEYCODE_DPAD_LEFT: return "left";
            case KeyEvent.KEYCODE_DPAD_RIGHT: return "right";
            case KeyEvent.KEYCODE_DPAD_CENTER: case KeyEvent.KEYCODE_ENTER: case KeyEvent.KEYCODE_NUMPAD_ENTER: return "ok";
            default: return null;
        }
    }

    /** A game controller: it has a controller's buttons (A, B, ...). Not merely an axis: remotes often declare a
     *  volume control, which Android counts as a joystick. */
    private static boolean isPad(InputDevice d) {
        return d != null && (d.getSources() & InputDevice.SOURCE_GAMEPAD) == InputDevice.SOURCE_GAMEPAD;
    }

    /** A TV remote's key, not a keyboard's or a game controller's. Remotes are keyboards without letters (or call
     *  themselves a remote); keys put in by the system (accessibility services, a phone's remote app, adb) count as
     *  a remote too, the on-screen keyboard's not. */
    private static boolean fromRemote(KeyEvent e) {
        if (e.getDeviceId() == KeyCharacterMap.VIRTUAL_KEYBOARD) return (e.getFlags() & KeyEvent.FLAG_SOFT_KEYBOARD) == 0;
        InputDevice d = e.getDevice();
        if (d == null) return true;
        if (isPad(d)) return false;
        if (d.getKeyboardType() != InputDevice.KEYBOARD_TYPE_ALPHABETIC) return true;
        return d.getName() != null && d.getName().toLowerCase(Locale.ROOT).contains("remote");
    }

    private static boolean isOk(int k) {
        return k == KeyEvent.KEYCODE_DPAD_CENTER || k == KeyEvent.KEYCODE_ENTER
                || k == KeyEvent.KEYCODE_NUMPAD_ENTER || k == KeyEvent.KEYCODE_BUTTON_A;
    }

    private final Runnable okHold = () -> {
        if (okDown == null) return;
        okHeld = true;                  // the release waits for the page's answer
        final KeyEvent down = okDown;
        web.evaluateJavascript("Start.hold()", r -> {
            if ("true".equals(r)) return;                // it opened the arcade's options
            okHeld = false;                              // nothing to hold there: a plain OK
            if (okDown == null) pressOk(down);           // (already let go)
        });
    };

    /** Gives the page the OK press held back (as the remote's OK, which the page treats as a click or, in a text
     *  box, opens the keyboard). */
    private void pressOk(KeyEvent down) {
        pressKey(down.getKeyCode() == KeyEvent.KEYCODE_BUTTON_A ? KeyEvent.KEYCODE_DPAD_CENTER : down.getKeyCode());
    }

    /** One press of this key, straight to the page. */
    private void pressKey(int code) {
        long now = SystemClock.uptimeMillis();
        int source = InputDevice.SOURCE_KEYBOARD | InputDevice.SOURCE_DPAD;
        super.dispatchKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_DOWN, code, 0, 0,
                KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, source));
        super.dispatchKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_UP, code, 0, 0,
                KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, source));
    }

    /* ---- the start page */
    /** The arcades and the search state as JSON, also kept for {@link Bridge#state}. */
    private JSONObject snapshot() throws JSONException {
        JSONArray list = new JSONArray();
        for (Arcades.Arcade a : arcades.list) list.put(a.json());
        JSONObject st = new JSONObject().put("arcades", list).put("searching", searching).put("version", BuildConfig.VERSION_NAME);
        st.put("last", shown == null ? JSONObject.NULL : shown);     // the arcade whose panel was open last: it gets the ring
        st.put("update", update == null ? JSONObject.NULL : new JSONObject().put("version", update.version));
        st.put("job", job == null ? JSONObject.NULL : new JSONObject().put("version", job.version).put("status", jobStatus)
                .put("older", Updater.compare(job.version, BuildConfig.VERSION_NAME) < 0)
                .put("progress", jobProgress).put("speed", Math.round(jobSpeed)).put("left", jobLeft)
                .put("error", jobError == null ? JSONObject.NULL : jobError));
        JSONObject vs = new JSONObject().put("status", versionsStatus == null ? JSONObject.NULL : versionsStatus)
                .put("error", versionsError == null ? JSONObject.NULL : versionsError);
        JSONArray vl = new JSONArray();
        if (versions != null) for (Updater.Release r : versions) {
            vl.put(new JSONObject().put("version", r.version).put("date", r.date == null ? "" : r.date)
                    .put("notes", r.notes == null ? "" : r.notes).put("allowed", Updater.allowed(r.version)));
        }
        st.put("versions", vs.put("list", vl));
        state = st.toString();
        return st;
    }

    /** Tells the start page the arcades and the search state, plus {@code extra} (an answer such as "add"). */
    private void push(JSONObject extra) {
        try {
            JSONObject st = snapshot();
            if (!onStart || web == null) return;
            if (extra != null) for (java.util.Iterator<String> k = extra.keys(); k.hasNext(); ) { String key = k.next(); st.put(key, extra.get(key)); }
            web.evaluateJavascript("Start.update(" + st + ")", null);
        } catch (JSONException ignored) {
        }
    }

    private final Runnable checker = this::checkAll;
    private final Runnable endSearch = () -> { searching = false; push(null); };

    /** Asks every known arcade whether it is there, now and every few seconds while the app is in front. */
    private void checkAll() {
        ui.removeCallbacks(checker);
        if (!resumed) return;
        for (Arcades.Arcade known : new ArrayList<>(arcades.list)) {
            String id = known.id, host = known.host, key = keys.get(known.uid);
            int port = known.port;
            io.execute(() -> {
                Arcades.Probe p = Arcades.probe(host, port, key);
                ui.post(() -> {
                    Arcades.Arcade a = arcades.get(id);
                    if (a == null) return;
                    a.online = p.ok;
                    if (p.ok) take(a, p, key);
                    arcades.save();
                    push(null);
                });
            });
        }
        ui.postDelayed(checker, CHECK_EVERY_MS);
    }

    /** An arcade announced itself on the network: check it is a panel, then show it (new, or with its new address). */
    private void found(String host, int port) {
        io.execute(() -> {
            Arcades.Probe p = Arcades.probe(host, port, null);
            if (p.ok) ui.post(() -> { merge(host, port, p); push(null); });
        });
    }

    /** The arcade at host:port, as the list knows it: found again by its own id (its address may have changed) or
     *  by its address, else added. */
    private Arcades.Arcade merge(String host, int port, Arcades.Probe p) {
        Arcades.Arcade a = null;
        if (p.uid != null) for (Arcades.Arcade x : arcades.list) if (p.uid.equals(x.uid)) { a = x; break; }
        if (a == null) a = arcades.get(Arcades.idOf(host, port));
        if (a == null) {
            a = new Arcades.Arcade();
            a.id = p.uid != null ? p.uid : Arcades.idOf(host, port);
            arcades.list.add(a);
        }
        a.host = host;
        a.port = port;
        take(a, p, null);
        arcades.save();
        return a;
    }

    /** What the arcade answered, into the list. {@code key}: the key the question carried, if any. When the arcade no
     *  longer knows that key (an administrator unpaired this device), the device is not paired any more. */
    private void take(Arcades.Arcade a, Arcades.Probe p, String key) {
        if (p.uid != null) a.uid = p.uid;
        a.name = p.name; a.accent = p.accent; a.logo = p.logo;
        a.pairing = p.pairing;
        if (Boolean.FALSE.equals(p.paired) && key != null && key.equals(keys.get(a.uid))) keys.remove(a.uid);
        a.paired = keys.has(a.uid);
        a.online = SystemClock.elapsedRealtime() >= a.goneUntil;
        a.lastSeen = System.currentTimeMillis();
    }

    /* ---- opening an arcade's panel: signed in with this device's key when it has one (the key goes in a header, so
       it is in no address or history), else the panel's own sign-in page, for an account's password */
    private void signIn(Arcades.Arcade a, String next) {
        String key = keys.get(a.uid);
        shown = a.id;
        onStart = false;
        if (key == null) {
            web.loadUrl(a.base() + "/");
            return;
        }
        String path = next != null && next.startsWith("/") && !next.startsWith("//") && next.indexOf('\\') < 0 ? next : "/";
        web.loadUrl(a.base() + "/auth/device?next=" + Uri.encode(path),
                Collections.singletonMap("Authorization", "Bearer " + key));
    }

    /** The panel sent this window to its sign-in page. With a key for that arcade the app handles it: the arcade no
     *  longer knows the key (?device=unpaired): back to the start page, which shows a new code; or the session ran
     *  out: sign in again with the key and go on. Otherwise the sign-in page shows. True: handled. */
    private boolean atLogin(String url) {
        Uri u = url == null ? null : Uri.parse(url);
        if (u == null || !"/login".equals(u.getPath())) return false;
        Arcades.Arcade a = shown == null ? null : arcades.get(shown);
        if (a == null || !keys.has(a.uid) || !sameArcade(a, u)) return false;
        if ("unpaired".equals(u.getQueryParameter("device"))) {
            keys.remove(a.uid);
            a.paired = false;
            arcades.save();
            pairWhenBack = a.id;
            ui.post(() -> web.loadUrl(START));
            return true;
        }
        long now = SystemClock.elapsedRealtime();
        if (now - lastKeySignIn < 30_000) return false;   // signed in a moment ago and sent here again: show the page
        lastKeySignIn = now;
        String next = u.getQueryParameter("next");
        ui.post(() -> signIn(a, next));
        return true;
    }

    /** The window shows the open arcade's panel (main thread): only then may the page use the Native Player. */
    private boolean onArcadePanel() {
        if (onStart || shown == null) return false;
        Arcades.Arcade a = arcades.get(shown);
        String url = web.getUrl();
        return a != null && url != null && sameArcade(a, Uri.parse(url));
    }

    private static boolean sameArcade(Arcades.Arcade a, Uri u) {
        String host = u.getHost() == null ? "" : u.getHost().replace("[", "").replace("]", "");
        int port = u.getPort() < 0 ? 80 : u.getPort();
        return host.equalsIgnoreCase(a.host.replace("[", "").replace("]", "")) && port == a.port;
    }

    /* ---- pairing: the arcade gives a code, the start page shows it, an administrator enters it on the arcade's
       Devices page, and the app collects this device's key (once) and keeps it (Keys). */
    private static final class Pairing {
        String id, uid, base, oldKey, request, pin, error;
        String status = "waiting";
        long expires;
        int total = 300;
    }

    private void startPairing(String id) {
        stopPairing();
        Arcades.Arcade a = arcades.get(id);
        if (a == null) return;
        Pairing p = new Pairing();
        p.id = id; p.uid = a.uid; p.base = a.base(); p.oldKey = keys.get(a.uid);
        pairing = p;
        if (a.uid == null || !a.pairing) {
            fail(p, "This arcade’s panel is older than pairing. Update it (Admin Panel › System), or open it and sign in with an account.");
            return;
        }
        String name = deviceName(), model = deviceModel();
        io.execute(() -> {
            try {
                JSONObject r = Arcades.call("POST", p.base + "/auth/pair", new JSONObject().put("name", name).put("model", model), null);
                ui.post(() -> {
                    p.request = r.optString("request");
                    if (pairing != p) { forgetRequest(p); return; }
                    p.pin = r.optString("pin");
                    p.total = r.optInt("seconds", 300);
                    p.expires = System.currentTimeMillis() + p.total * 1000L;
                    pushPairing(p);
                    ui.postDelayed(pairPoll, PAIR_POLL_MS);
                });
            } catch (Exception e) {
                String why = e instanceof Arcades.HttpStatus && !e.getMessage().startsWith("HTTP ") ? e.getMessage()
                        : "Couldn’t reach the arcade. Check that it is on, then try again.";
                ui.post(() -> { if (pairing == p) fail(p, why); });
            }
        });
    }

    private final Runnable pairPoll = this::pollPairing;

    private void pollPairing() {
        Pairing p = pairing;
        if (p == null || p.request == null || !"waiting".equals(p.status)) return;
        if (System.currentTimeMillis() > p.expires + 3000) {
            p.status = "expired";
            pushPairing(p);
            forgetRequest(p);
            return;
        }
        io.execute(() -> {
            JSONObject r;
            try {
                r = Arcades.call("GET", p.base + "/auth/pair/" + Uri.encode(p.request), null, null);
            } catch (Exception e) {
                r = null;                                 // a moment without the network: ask again
            }
            JSONObject answer = r;
            ui.post(() -> {
                if (pairing != p || !"waiting".equals(p.status)) return;
                String st = answer == null ? "waiting" : answer.optString("status", "waiting");
                if ("paired".equals(st)) {
                    paired(p, answer);
                } else if ("refused".equals(st) || "expired".equals(st)) {
                    p.status = st;
                    pushPairing(p);
                } else {
                    ui.postDelayed(pairPoll, PAIR_POLL_MS);
                }
            });
        });
    }

    private void paired(Pairing p, JSONObject answer) {
        String key = answer.optString("key", "");
        Arcades.Arcade a = arcades.get(p.id);
        if (key.isEmpty() || a == null || !keys.put(p.uid, key)) {
            fail(p, "The arcade paired this device, but it couldn’t keep its key. Try again.");
            return;
        }
        if (p.oldKey != null && !p.oldKey.equals(key)) forgetKey(p.base, p.oldKey);   // paired again: the old entry goes
        a.paired = true;
        arcades.save();
        p.status = "paired";
        pushPairing(p);
        ui.postDelayed(() -> {                            // "Paired. Opening …" for a moment, then the panel
            if (pairing != p || !onStart) return;
            pairing = null;
            Arcades.Arcade x = arcades.get(p.id);
            if (x != null) signIn(x, null);
        }, 1400);
    }

    private void fail(Pairing p, String why) {
        p.status = "error";
        p.error = why;
        pushPairing(p);
    }

    /** The start page closed the code (or another one replaces it): the arcade stops waiting for it. */
    private void stopPairing() {
        Pairing p = pairing;
        pairing = null;
        ui.removeCallbacks(pairPoll);
        if (p != null && "waiting".equals(p.status)) forgetRequest(p);
    }

    private void forgetRequest(Pairing p) {
        if (p.request == null || p.request.isEmpty()) return;
        String url = p.base + "/auth/pair/" + Uri.encode(p.request);
        io.execute(() -> {
            try { Arcades.call("DELETE", url, null, null); } catch (Exception ignored) { }
        });
    }

    /** Tells the arcade to drop this key (the device forgot the arcade, or paired again). */
    private void forgetKey(String base, String key) {
        io.execute(() -> {
            try { Arcades.call("DELETE", base + "/auth/device", null, key); } catch (Exception ignored) { }
        });
    }

    private void pushPairing(Pairing p) {
        try {
            JSONObject o = new JSONObject().put("id", p.id).put("pin", p.pin == null ? "" : p.pin)
                    .put("expires", p.expires).put("total", p.total).put("status", p.status);
            if (p.error != null) o.put("error", p.error);
            push(new JSONObject().put("pairing", o));
        } catch (JSONException ignored) {
        }
    }

    /* ---- updates of the app (Updater): looked for in the background, offered on the start page only; its version
       dialog lists every version, to go to any of them (forward, or back within the same first number) */
    private boolean busy() {
        return "downloading".equals(jobStatus) || "installing".equals(jobStatus);
    }

    private void checkUpdate() {
        lastUpdateCheck = System.currentTimeMillis();
        io.execute(() -> {
            Updater.Release r;
            try {
                r = Updater.check();
            } catch (Exception e) {
                return;                                   // no network or no answer: maybe next time
            }
            Updater.Release found = r;
            ui.post(() -> { update = found; push(null); });
        });
    }

    private void loadVersions() {
        if ("loading".equals(versionsStatus)) return;
        versionsStatus = "loading";
        versionsError = null;
        push(null);
        io.execute(() -> {
            try {
                java.util.List<Updater.Release> list = Updater.history();
                ui.post(() -> { versions = list; versionsStatus = "ok"; push(null); });
            } catch (Exception e) {
                android.util.Log.w("RetroPieWeb", "version list", e);
                ui.post(() -> {
                    if (versions != null) { versionsStatus = "ok"; push(null); return; }   // keep the list from before
                    versionsStatus = "error";
                    versionsError = "Couldn’t load the versions from GitHub. Check the network, then try again.";
                    push(null);
                });
            }
        });
    }

    /** Downloads this version and hands it to Android's installer (which asks to confirm). */
    private void install(String version) {
        if (busy()) return;
        Updater.Release r = null;
        if (versions != null) for (Updater.Release x : versions) if (x.version.equals(version)) r = x;
        if (r == null && update != null && update.version.equals(version)) r = update;
        if (r == null || !Updater.allowed(r.version) || r.version.equals(BuildConfig.VERSION_NAME)) return;
        job = r;
        jobError = null;
        if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
            jobStatus = "permission";
            push(null);
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName())));
            } catch (android.content.ActivityNotFoundException e) {
                jobFailed("Allow this app to install apps in Android's settings (Apps › Special app access › Install unknown apps), then try again.");
            }
            return;
        }
        jobStatus = "downloading";
        jobProgress = 0;
        jobSpeed = 0;
        jobLeft = -1;
        jobStop.set(false);
        push(null);
        Updater.Release target = r;
        io.execute(() -> {
            try {
                long[] last = {SystemClock.elapsedRealtime(), 0};          // when, and how much had arrived then
                java.io.File apk = Updater.download(this, target, (done, total) -> {
                    long now = SystemClock.elapsedRealtime();
                    double secs = (now - last[0]) / 1000.0;
                    if (secs < 0.1 && done < total) return;
                    double inst = (done - last[1]) / Math.max(secs, 0.001);
                    last[0] = now;
                    last[1] = done;
                    ui.post(() -> {
                        if (job != target || !"downloading".equals(jobStatus)) return;
                        jobSpeed = jobSpeed == 0 ? inst : jobSpeed * 0.75 + inst * 0.25;   // smoothed: no jumping
                        jobProgress = total > 0 ? (double) done / total : 0;
                        jobLeft = total > 0 && jobSpeed > 0 ? Math.round((total - done) / jobSpeed) : -1;
                        push(null);
                    });
                }, jobStop);
                ui.post(() -> {
                    if (job != target || !"downloading".equals(jobStatus)) return;
                    jobStatus = "installing";
                    jobProgress = 1;
                    push(null);
                    try {
                        handedOver = true;
                        Updater.install(this, apk);
                    } catch (Exception e) {
                        handedOver = false;
                        jobFailed("Android couldn’t take version " + target.version + " (" + e.getMessage() + ").");
                    }
                });
            } catch (Exception e) {
                if (jobStop.get()) return;
                ui.post(() -> jobFailed("The download didn’t work: " + e.getMessage() + ". Check the network and try again."));
            }
        });
    }

    private void jobFailed(String why) {
        jobStatus = "error";
        jobError = why;
        push(null);
    }

    /** Stops a download, or forgets a finished job (the dialog closed). */
    private void cancelJob() {
        if ("installing".equals(jobStatus)) return;           // Android's installer has it now
        jobStop.set(true);
        job = null;
        jobStatus = null;
        jobError = null;
        push(null);
    }

    /** How the arcade's Devices page names this device: the name it has in Android's settings, else its model. */
    private String deviceName() {
        String n = null;
        try {
            if (Build.VERSION.SDK_INT >= 25) n = Settings.Global.getString(getContentResolver(), Settings.Global.DEVICE_NAME);
        } catch (RuntimeException ignored) {
        }
        return n == null || n.trim().isEmpty() ? deviceModel() : n.trim();
    }

    private static String deviceModel() {
        String model = Build.MODEL == null ? "Android device" : Build.MODEL, maker = Build.MANUFACTURER;
        if (maker == null || maker.isEmpty() || model.toLowerCase(Locale.ROOT).startsWith(maker.toLowerCase(Locale.ROOT))) return model;
        return maker.substring(0, 1).toUpperCase(Locale.ROOT) + maker.substring(1) + " " + model;
    }

    /** What the start page may ask (start.js); only while it is the page showing, never a page from an arcade. The
     *  one exception is arcadeGone(), which only sends the app back to its list. */
    private final class Bridge {
        /** An arcade's System page (system.html): the arcade is shutting down or restarting, so its panel is about to
         *  go away. Back to the list of arcades, where it shows Offline until it answers again, and not for GONE_MS
         *  in any case (it answers for a few seconds more while it shuts down). */
        @JavascriptInterface
        public void arcadeGone() {
            ui.post(() -> {
                if (onStart) return;
                Arcades.Arcade a = shown == null ? null : arcades.get(shown);
                if (a != null) {
                    a.online = false;
                    a.goneUntil = SystemClock.elapsedRealtime() + GONE_MS;
                }
                toStart();
            });
        }

        /** The arcades as the app knows them now: read by the start page before it first draws, so it never shows
         *  an empty list for a moment. */
        @JavascriptInterface
        public String state() {
            return onStart ? state : "{}";
        }

        @JavascriptInterface
        public void open(String id) {
            if (!onStart) return;
            ui.post(() -> {
                Arcades.Arcade a = arcades.get(id);
                if (a != null) signIn(a, null);
            });
        }

        @JavascriptInterface
        public void add(String host, int port) {
            if (!onStart) return;
            String h = host == null ? "" : host.trim();
            io.execute(() -> {
                Arcades.Probe p = Arcades.probe(h, port, null);
                ui.post(() -> {
                    JSONObject answer = new JSONObject();
                    try {
                        if (p.ok) {
                            Arcades.Arcade a = merge(h, port, p);
                            answer.put("add", new JSONObject().put("ok", true).put("id", a.id));
                        } else {
                            answer.put("add", new JSONObject().put("error", p.error));
                        }
                    } catch (JSONException ignored) {
                    }
                    push(answer);
                });
            });
        }

        @JavascriptInterface
        public void pair(String id) {
            if (onStart) ui.post(() -> startPairing(id));
        }

        @JavascriptInterface
        public void cancelPairing() {
            if (onStart) ui.post(MainActivity.this::stopPairing);
        }

        /** The version dialog opened: load the list of versions. */
        @JavascriptInterface
        public void versions() {
            if (onStart) ui.post(MainActivity.this::loadVersions);
        }

        /** Install this version (newer, or older with the same first number), after the page asked to confirm. */
        @JavascriptInterface
        public void install(String version) {
            if (onStart) ui.post(() -> MainActivity.this.install(version));
        }

        @JavascriptInterface
        public void cancelInstall() {
            if (onStart) ui.post(MainActivity.this::cancelJob);
        }

        @JavascriptInterface
        public void forget(String id) {
            if (!onStart) return;
            ui.post(() -> {
                Arcades.Arcade a = arcades.get(id);
                if (a == null) return;
                String key = keys.get(a.uid);
                if (key != null) forgetKey(a.base(), key);   // so it also goes from the arcade's Devices page
                keys.remove(a.uid);
                arcades.remove(id);
                push(null);
            });
        }

        @JavascriptInterface
        public void exit() {
            if (!onStart) return;
            ui.post(MainActivity.this::finish);
        }
    }
}
