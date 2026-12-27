package io.github.strajk.retropieweb;

import android.app.Activity;
import android.graphics.Color;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.SystemClock;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;
import android.widget.FrameLayout;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.webrtc.AudioTrack;
import org.webrtc.DataChannel;
import org.webrtc.DefaultVideoDecoderFactory;
import org.webrtc.EglBase;
import org.webrtc.IceCandidate;
import org.webrtc.MediaConstraints;
import org.webrtc.MediaStream;
import org.webrtc.MediaStreamTrack;
import org.webrtc.PeerConnection;
import org.webrtc.PeerConnectionFactory;
import org.webrtc.RTCStats;
import org.webrtc.RendererCommon;
import org.webrtc.RtpReceiver;
import org.webrtc.RtpTransceiver;
import org.webrtc.SdpObserver;
import org.webrtc.SessionDescription;
import org.webrtc.SoftwareVideoEncoderFactory;
import org.webrtc.SurfaceViewRenderer;
import org.webrtc.VideoCodecInfo;
import org.webrtc.VideoDecoder;
import org.webrtc.VideoDecoderFactory;
import org.webrtc.VideoDecoderFallback;
import org.webrtc.VideoFrame;
import org.webrtc.VideoSink;
import org.webrtc.VideoTrack;
import org.webrtc.audio.JavaAudioDeviceModule;

import java.math.BigInteger;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;

/** The Native Player: the live view's Low latency stream (WebRTC) received and drawn by the app itself instead of the
 *  browser view, for devices where the browser view adds delay (TV boxes). The page keeps everything else: it asks
 *  for the stream (WHEP, signed in as usual), reconnects, shows its menus and overlays, and the picture appears in
 *  the page's stage, under the page, which turns that area see-through (stream.js, NativePlayer). The page reaches it
 *  as window.ArcadeVideo; only an arcade's panel may, never the start page. */
final class NativeVideo {

    private final Activity act;
    private final FrameLayout root;
    private final WebView web;
    private final BooleanSupplier allowed;      // the page in the window is the open arcade's panel
    private final Consumer<Boolean> bars;       // show (true) or hide the system bars (the page's full screen)
    private final Handler ui = new Handler(Looper.getMainLooper());

    private EglBase egl;
    private PeerConnectionFactory factory;
    private SurfaceViewRenderer view;           // the picture from WebRTC's own decoder (the fallback)
    private SurfaceView direct;                 // the picture from DirectDecoder, straight from Android's decoder
    private volatile boolean directOn;          // DirectDecoder plays now (else WebRTC's own, on view)
    private volatile boolean directBroken;      // it failed on this device: WebRTC's own until the app restarts
    private final Object surfaceLock = new Object();
    private Surface directSurface;
    private HandlerThread copier;               // PixelCopy of the direct picture, for the input lag
    private Handler copyHandler;
    private View box;                           // black behind it, over the whole stage (the picture keeps its shape)
    private final Map<Integer, Peer> peers = new HashMap<>();
    private float stageX, stageY, stageW, stageH;   // the stage, in the page's CSS pixels
    private int frameW, frameH;
    private boolean shown;
    boolean fullscreen;                         // the page's full screen is on (Back leaves it first)
    private double volume = 1;
    private boolean muted = true;
    private final LagSink lag = new LagSink();
    /** Test builds only (MainActivity, from the start intent): WebRTC field trials, and the input lag measurement
     *  switched off, for trying out settings on a real device. */
    String testTrials = null;
    boolean testNoLag, testNoDirect, testBreakDirect;
    /** Frames are shown as soon as they are decoded, and wait at most 20 ms when one comes late (WebRTC's default
     *  buffer kept them about 25 ms). Measured on a TV box: about 15 ms less delay, and as smooth as before; with
     *  no wait at all, it stuttered every few seconds. */
    private static final String TRIALS = "WebRTC-ForcePlayoutDelay/min_ms:0,max_ms:20/";

    NativeVideo(Activity act, FrameLayout root, WebView web, BooleanSupplier allowed, Consumer<Boolean> bars) {
        this.act = act;
        this.root = root;
        this.web = web;
        this.allowed = allowed;
        this.bars = bars;
    }

    /** A connection to the arcade's stream, one per attempt of the page's (it numbers them). */
    private final class Peer implements PeerConnection.Observer {
        final int id;
        PeerConnection pc;
        VideoTrack video;
        AudioTrack audio;
        boolean offered, closed;

        Peer(int id) { this.id = id; }

        @Override public void onSignalingChange(PeerConnection.SignalingState s) { }
        @Override public void onIceConnectionChange(PeerConnection.IceConnectionState s) { }
        @Override public void onIceConnectionReceivingChange(boolean b) { }
        @Override public void onIceCandidate(IceCandidate c) { }
        @Override public void onIceCandidatesRemoved(IceCandidate[] c) { }
        @Override public void onAddStream(MediaStream s) { }
        @Override public void onRemoveStream(MediaStream s) { }
        @Override public void onDataChannel(DataChannel d) { }
        @Override public void onRenegotiationNeeded() { }
        @Override public void onAddTrack(RtpReceiver r, MediaStream[] s) { }

        @Override
        public void onIceGatheringChange(PeerConnection.IceGatheringState s) {
            if (s == PeerConnection.IceGatheringState.COMPLETE) ui.post(this::offer);
        }

        @Override
        public void onConnectionChange(PeerConnection.PeerConnectionState s) {
            String name = s.name().toLowerCase(java.util.Locale.ROOT);
            ui.post(() -> { if (!closed) send(id, "state", "state", name); });
        }

        /** The offer, once the address search is done (or after 2.5 s, as the page does). */
        void offer() {
            if (offered || closed || pc == null || pc.getLocalDescription() == null) return;
            offered = true;
            send(id, "offer", "sdp", pc.getLocalDescription().description);
        }

        void close() {
            if (closed) return;
            closed = true;
            if (video != null) { video.removeSink(view); video.removeSink(lag); }
            if (pc != null) { pc.dispose(); pc = null; }
        }
    }

    private void setup() {
        if (factory != null) return;
        PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions.builder(act.getApplicationContext())
                .setFieldTrials(testTrials != null ? testTrials : TRIALS).createInitializationOptions());
        egl = EglBase.create();
        VideoDecoderFactory own = new DefaultVideoDecoderFactory(egl.getEglBaseContext());
        // H.264: DirectDecoder first, WebRTC's own when it can't (VideoDecoderFallback switches by itself)
        VideoDecoderFactory decoders = new VideoDecoderFactory() {
            @Override
            public VideoDecoder createDecoder(VideoCodecInfo info) {
                VideoDecoder webrtc = own.createDecoder(info);
                if (webrtc == null || !"H264".equalsIgnoreCase(info.name) || testNoDirect || directBroken) {
                    ui.post(() -> useDirect(false));
                    return webrtc;
                }
                return new VideoDecoderFallback(webrtc, new DirectDecoder(host));
            }
            @Override public VideoCodecInfo[] getSupportedCodecs() { return own.getSupportedCodecs(); }
        };
        factory = PeerConnectionFactory.builder()
                .setVideoDecoderFactory(decoders)
                .setVideoEncoderFactory(new SoftwareVideoEncoderFactory())     // never used: the app only receives
                .setAudioDeviceModule(JavaAudioDeviceModule.builder(act).createAudioDeviceModule())
                .createPeerConnectionFactory();
        box = new View(act);
        box.setBackgroundColor(Color.BLACK);
        box.setVisibility(View.GONE);
        view = new SurfaceViewRenderer(act);
        view.init(egl.getEglBaseContext(), new RendererCommon.RendererEvents() {
            @Override public void onFirstFrameRendered() { }
            @Override public void onFrameResolutionChanged(int w, int h, int rotation) {
                ui.post(() -> {
                    boolean turned = rotation % 180 != 0;
                    frameW = turned ? h : w;
                    frameH = turned ? w : h;
                    layout();
                    send(0, "size", "w", frameW, "h", frameH);
                });
            }
        });
        view.setScalingType(RendererCommon.ScalingType.SCALE_ASPECT_FIT);
        view.setVisibility(View.GONE);
        direct = new SurfaceView(act);
        direct.setVisibility(View.GONE);
        direct.getHolder().addCallback(new SurfaceHolder.Callback() {
            @Override public void surfaceCreated(SurfaceHolder h) {
                synchronized (surfaceLock) { directSurface = h.getSurface(); surfaceLock.notifyAll(); }
            }
            @Override public void surfaceChanged(SurfaceHolder h, int format, int w, int ht) { }
            @Override public void surfaceDestroyed(SurfaceHolder h) {
                synchronized (surfaceLock) { directSurface = null; }
            }
        });
        copier = new HandlerThread("NativePlayer-copy");
        copier.start();
        copyHandler = new Handler(copier.getLooper());
        // under the page: the black box, then the picture (a SurfaceView shows through the window where it is); only
        // the playing decoder's view is shown
        root.addView(box, 0, new FrameLayout.LayoutParams(0, 0));
        root.addView(direct, 1, new FrameLayout.LayoutParams(0, 0));
        root.addView(view, 2, new FrameLayout.LayoutParams(0, 0));
    }

    /** What DirectDecoder needs from here; it calls from its own threads. */
    private final DirectDecoder.Host host = new DirectDecoder.Host() {
        @Override
        public Surface surface(long waitMs) {
            ui.post(() -> useDirect(true));           // its view must be shown for its surface to exist
            if (testBreakDirect) return null;         // (test builds: try the fallback)
            long until = System.currentTimeMillis() + waitMs;
            synchronized (surfaceLock) {
                while ((directSurface == null || !directSurface.isValid()) && System.currentTimeMillis() < until) {
                    try { surfaceLock.wait(50); } catch (InterruptedException e) { Thread.currentThread().interrupt(); break; }
                }
                return directSurface;
            }
        }
        @Override public long refreshNs() {
            float hz = act.getWindowManager().getDefaultDisplay().getRefreshRate();
            return (long) (1e9 / (hz > 1 ? hz : 60));
        }
        @Override public void started(String decoder) {
            android.util.Log.i("NativePlayer", "direct decoder " + decoder);
            ui.post(() -> useDirect(true));
        }
        @Override public void fellBack(String why) {
            android.util.Log.w("NativePlayer", "direct decoder failed (" + why + "), WebRTC's own from now on");
            directBroken = true;
            ui.post(() -> useDirect(false));
        }
        @Override public void size(int w, int h) {
            ui.post(() -> { frameW = w; frameH = h; layout(); send(0, "size", "w", w, "h", h); });
        }
        @Override public void shown(long nanos) { if (!testNoLag) lag.directShown(nanos); }
    };

    private void useDirect(boolean on) {
        if (directOn == on) return;
        directOn = on;
        layout();
    }

    private void open(int id) {
        setup();
        Peer p = new Peer(id);
        PeerConnection.RTCConfiguration cfg = new PeerConnection.RTCConfiguration(new ArrayList<>());
        cfg.sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN;
        cfg.bundlePolicy = PeerConnection.BundlePolicy.MAXBUNDLE;
        cfg.rtcpMuxPolicy = PeerConnection.RtcpMuxPolicy.REQUIRE;
        cfg.continualGatheringPolicy = PeerConnection.ContinualGatheringPolicy.GATHER_ONCE;
        p.pc = factory.createPeerConnection(cfg, p);
        if (p.pc == null) { send(id, "state", "state", "failed"); return; }
        peers.put(id, p);
        useDirect(!testNoDirect && !directBroken);  // its view first, so that its surface is ready for the decoder
        RtpTransceiver.RtpTransceiverInit recv = new RtpTransceiver.RtpTransceiverInit(RtpTransceiver.RtpTransceiverDirection.RECV_ONLY);
        RtpTransceiver vt = p.pc.addTransceiver(MediaStreamTrack.MediaType.MEDIA_TYPE_VIDEO, recv);
        RtpTransceiver at = p.pc.addTransceiver(MediaStreamTrack.MediaType.MEDIA_TYPE_AUDIO, recv);
        if (vt.getReceiver().track() instanceof VideoTrack) {
            p.video = (VideoTrack) vt.getReceiver().track();
            if (!testNoLag) p.video.addSink(lag);  // first: it may ask to hear when this very frame is on the screen
            p.video.addSink(view);
        }
        if (at.getReceiver().track() instanceof AudioTrack) {
            p.audio = (AudioTrack) at.getReceiver().track();
            applyVolume(p);
        }
        p.pc.createOffer(new Sdp() {
            @Override public void onCreateSuccess(SessionDescription d) {
                p.pc.setLocalDescription(new Sdp() {
                    @Override public void onSetSuccess() { ui.postDelayed(p::offer, 2500); }
                    @Override public void onSetFailure(String e) { ui.post(() -> send(id, "state", "state", "failed")); }
                }, d);
            }
            @Override public void onCreateFailure(String e) { ui.post(() -> send(id, "state", "state", "failed")); }
        }, new MediaConstraints());
    }

    private void answer(int id, String sdp) {
        Peer p = peers.get(id);
        if (p == null || p.pc == null) return;
        p.pc.setRemoteDescription(new Sdp() {
            @Override public void onSetFailure(String e) { ui.post(() -> send(id, "state", "state", "failed")); }
        }, new SessionDescription(SessionDescription.Type.ANSWER, sdp));
    }

    /** The connection's statistics, as the browser's getStats() gives them (the page reads the same fields). */
    private void stats(int id, int req) {
        Peer p = peers.get(id);
        if (p == null || p.pc == null) { send(id, "stats", "req", req, "report", new JSONArray()); return; }
        p.pc.getStats(report -> {
            JSONArray list = new JSONArray();
            for (RTCStats s : report.getStatsMap().values()) {
                try {
                    JSONObject o = new JSONObject().put("id", s.getId()).put("type", s.getType())
                            .put("timestamp", s.getTimestampUs() / 1000.0);
                    for (Map.Entry<String, Object> m : s.getMembers().entrySet()) {
                        Object v = m.getValue();
                        if (v instanceof BigInteger) v = ((BigInteger) v).doubleValue();
                        if (v instanceof Number || v instanceof String || v instanceof Boolean) o.put(m.getKey(), v);
                    }
                    list.put(o);
                } catch (JSONException ignored) {
                }
            }
            ui.post(() -> send(id, "stats", "req", req, "report", list));
        });
    }

    private void close(int id) {
        Peer p = peers.remove(id);
        if (p != null) p.close();
    }

    /** The stage moved or changed size (CSS pixels of the page). */
    private void place(float x, float y, float w, float h) {
        stageX = x; stageY = y; stageW = w; stageH = h;
        shown = w > 0 && h > 0;
        setup();
        web.setBackgroundColor(Color.TRANSPARENT);
        layout();
    }

    private void hide() {
        if (!shown && view == null) return;
        shown = false;
        if (fullscreen) { fullscreen = false; bars.accept(true); }
        web.setBackgroundColor(act.getColor(R.color.bg));
        layout();
    }

    /** The black box over the stage and the picture inside it, as large as fits without changing its shape. */
    private void layout() {
        if (view == null) return;
        if (!shown) {
            box.setVisibility(View.GONE);
            view.setVisibility(View.GONE);
            direct.setVisibility(View.GONE);
            view.clearImage();
            return;
        }
        View pic = directOn ? direct : view, other = directOn ? view : direct;
        if (other.getVisibility() != View.GONE) other.setVisibility(View.GONE);
        float d = web.getResources().getDisplayMetrics().density;
        int x = Math.round(stageX * d), y = Math.round(stageY * d), w = Math.round(stageW * d), h = Math.round(stageH * d);
        set(box, x, y, w, h);
        int pw = w, ph = h;
        if (frameW > 0 && frameH > 0) {
            if ((long) w * frameH > (long) h * frameW) pw = Math.round((float) h * frameW / frameH);
            else ph = Math.round((float) w * frameH / frameW);
        }
        set(pic, x + (w - pw) / 2, y + (h - ph) / 2, pw, ph);
    }

    private static void set(View v, int x, int y, int w, int h) {
        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) v.getLayoutParams();
        if (lp.leftMargin != x || lp.topMargin != y || lp.width != w || lp.height != h) {
            lp.leftMargin = x; lp.topMargin = y; lp.width = w; lp.height = h;
            v.setLayoutParams(lp);
        }
        if (v.getVisibility() != View.VISIBLE) v.setVisibility(View.VISIBLE);
    }

    private void applyVolume(Peer p) {
        if (p.audio != null) p.audio.setVolume(muted ? 0 : volume);
    }

    /** The page left (another page loads): every connection ends, the picture goes. */
    void reset() {
        for (Peer p : new ArrayList<>(peers.values())) p.close();
        peers.clear();
        hide();
    }

    void destroy() {
        reset();
        if (view != null) view.release();
        if (copier != null) copier.quitSafely();
        if (factory != null) factory.dispose();
        if (egl != null) egl.release();
        factory = null;
    }

    /** To the page: NativePlayer.message({id, ev, ...pairs}) (stream.js; a script's const, not on window). */
    private void send(int id, String ev, Object... pairs) {
        try {
            JSONObject o = new JSONObject().put("id", id).put("ev", ev);
            for (int i = 0; i + 1 < pairs.length; i += 2) o.put((String) pairs[i], pairs[i + 1]);
            web.evaluateJavascript("typeof NativePlayer !== 'undefined' && NativePlayer.message(" + o + ")", null);
        } catch (JSONException ignored) {
        }
    }

    /** Input lag as in the browser (stream.js, LagMeter): from a press to the first frame that changes a picture
     *  that was still just before it, the same rules. Like the browser's, the time ends when that frame is expected
     *  on the screen: once it is drawn, the screen's next refresh plus two for WebRTC's own view (measured on a TV
     *  box: a drawn frame of that view reached the screen 43 to 46 ms later, at 59.94 Hz), plus one for the direct
     *  view (DIRECT_REFRESHES). The press counts from when the page sent it (its clock, as the browser's does). The
     *  page shows the result. The frames are looked at only in the 10 s after a press (every third, every one while a
     *  press waits for its answer), at 32x24 points of their brightness: WebRTC's frames scaled down on the graphics
     *  chip, the direct view's copied small (PixelCopy). */
    private final class LagSink implements VideoSink {
        static final int W = 32, H = 24, DIFF = 24, PIXELS = 2;
        static final long MS = 1_000_000L, STILL = 150 * MS, WAIT = 800 * MS, ACTIVE = 10_000 * MS;
        private byte[] last;
        private long lastMove, since, activeUntil, pressAt;        // System.nanoTime()
        private boolean pending, ok;
        private int skip;
        private boolean copying;
        private final android.graphics.Bitmap small = android.graphics.Bitmap.createBitmap(W, H, android.graphics.Bitmap.Config.ARGB_8888);
        private final int[] px = new int[W * H];
        static final int VIEW_REFRESHES = 2, DIRECT_REFRESHES = 1;

        /** pageMs: when the page sent the press (Date.now()); the bridge call arrives a moment later. */
        synchronized void press(double pageMs) {
            long now = System.nanoTime();
            long late = Math.max(0, Math.min(1000, System.currentTimeMillis() - Math.round(pageMs)));
            boolean still = last != null && now - since > STILL && now - lastMove > STILL;
            if (pending) ok = false;                 // two presses before an answer: either could have caused it
            else { pending = true; ok = still; pressAt = now - late * MS; }
            activeUntil = now + ACTIVE;
        }

        /** The answering frame was handed to the screen at done: when it shows, from the refresh timing. */
        private void drawn(long press, long done, int refreshes) {
            ui.post(() -> android.view.Choreographer.getInstance().postFrameCallback(vsync -> {
                float hz = act.getWindowManager().getDefaultDisplay().getRefreshRate();
                long period = (long) (1e9 / (hz > 1 ? hz : 60));
                long next = vsync;                   // the first refresh at or after the drawing, from this one
                if (next > done) next -= (next - done) / period * period;
                else next += ((done - next + period - 1) / period) * period;
                long ms = Math.round((next + refreshes * period - press) / 1e6);
                if (ms > 0) send(0, "lag", "ms", ms);
            }));
        }

        /** Whether this frame is to be looked at. Each look waits for the graphics chip: between presses every third
         *  frame is enough to tell a still picture, only an answer to a press is looked for in every frame. */
        private synchronized boolean wanted(long now) {
            if (pending && now - pressAt > WAIT) pending = false;
            if (now > activeUntil && !pending) { last = null; return false; }
            return pending || skip++ % 3 == 0;
        }

        /** A look at a frame (its small picture th, at the time t): the press it answers, or -1. */
        private synchronized long look(byte[] th, long t) {
            long answered = -1;
            if (last == null) since = t;
            else if (moved(th, last)) {
                lastMove = t;
                if (pending) {
                    if (ok) answered = pressAt;
                    pending = false;
                }
            }
            last = th;
            return answered;
        }

        @Override
        public void onFrame(VideoFrame f) {                // WebRTC's own decoder (DirectDecoder's frames are blank)
            if (directOn) return;
            long now = System.nanoTime();
            if (!wanted(now)) return;
            byte[] th = thumb(f);
            if (th == null) return;
            long press = look(th, now);
            if (press >= 0 && view != null)                  // once, after this frame is drawn
                view.addFrameListener(b -> drawn(press, System.nanoTime(), VIEW_REFRESHES), 0f);
        }

        /** DirectDecoder handed a frame to the screen at shownAt: a small copy of the view's newest picture. */
        void directShown(long shownAt) {
            if (!wanted(shownAt)) return;
            synchronized (this) { if (copying) return; copying = true; }
            ui.post(() -> {
                try {
                    android.view.PixelCopy.request(direct, small, result -> {
                        synchronized (this) { copying = false; }
                        if (result != android.view.PixelCopy.SUCCESS) return;
                        small.getPixels(px, 0, W, 0, 0, W, H);
                        byte[] th = new byte[W * H];
                        for (int i = 0; i < px.length; i++) {
                            int c = px[i];
                            th[i] = (byte) ((((c >> 16) & 0xff) + ((c >> 8) & 0xff) + (c & 0xff)) / 3);
                        }
                        long press = look(th, shownAt);
                        if (press >= 0) drawn(press, shownAt, DIRECT_REFRESHES);
                    }, copyHandler);
                } catch (RuntimeException e) {
                    synchronized (this) { copying = false; }
                }
            });
        }

        /** The frame at 32x24, scaled down first (on the graphics chip for a decoded frame) so that only the small
         *  picture is read back: reading the whole frame slowed the player down while it measured. */
        private byte[] thumb(VideoFrame f) {
            VideoFrame.Buffer src = f.getBuffer();
            VideoFrame.Buffer small = null;
            VideoFrame.I420Buffer b = null;
            try {
                small = src.cropAndScale(0, 0, src.getWidth(), src.getHeight(), W, H);
                b = small.toI420();
                if (b == null) return null;
                int stride = b.getStrideY();
                java.nio.ByteBuffer y = b.getDataY();
                byte[] out = new byte[W * H];
                for (int j = 0; j < H; j++) for (int i = 0; i < W; i++) out[j * W + i] = y.get(j * stride + i);
                return out;
            } catch (RuntimeException e) {
                return null;
            } finally {
                if (b != null) b.release();
                if (small != null) small.release();
            }
        }

        private boolean moved(byte[] a, byte[] b) {
            int n = 0;
            for (int i = 0; i < a.length; i++) if (Math.abs((a[i] & 0xff) - (b[i] & 0xff)) > DIFF && ++n >= PIXELS) return true;
            return false;
        }
    }

    private static class Sdp implements SdpObserver {
        @Override public void onCreateSuccess(SessionDescription d) { }
        @Override public void onSetSuccess() { }
        @Override public void onCreateFailure(String e) { }
        @Override public void onSetFailure(String e) { }
    }

    /** window.ArcadeVideo. Every call is checked and done on the main thread. */
    final class Bridge {
        private void run(Runnable r) {
            ui.post(() -> { if (allowed.getAsBoolean()) r.run(); });
        }

        @JavascriptInterface public boolean available() { return true; }
        @JavascriptInterface public void open(int id) { run(() -> NativeVideo.this.open(id)); }
        @JavascriptInterface public void answer(int id, String sdp) { run(() -> NativeVideo.this.answer(id, sdp)); }
        @JavascriptInterface public void stats(int id, int req) { run(() -> NativeVideo.this.stats(id, req)); }
        @JavascriptInterface public void close(int id) { ui.post(() -> NativeVideo.this.close(id)); }
        @JavascriptInterface public void place(float x, float y, float w, float h) { run(() -> NativeVideo.this.place(x, y, w, h)); }
        @JavascriptInterface public void hide() { ui.post(NativeVideo.this::hide); }
        @JavascriptInterface public void press(double pageMs) { lag.press(pageMs); }

        @JavascriptInterface
        public void volume(double v, boolean mute) {
            ui.post(() -> {
                volume = Math.max(0, Math.min(1, v));
                muted = mute;
                for (Peer p : peers.values()) applyVolume(p);
            });
        }

        /** The page's full screen: the system bars go (phones), and Back leaves it first. */
        @JavascriptInterface
        public void fullscreen(boolean on) {
            run(() -> { fullscreen = on; bars.accept(!on); });
        }
    }
}
