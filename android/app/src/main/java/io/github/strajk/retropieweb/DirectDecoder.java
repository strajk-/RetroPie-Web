package io.github.strajk.retropieweb;

import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaCodecList;
import android.media.MediaFormat;
import android.os.Build;
import android.view.Surface;

import org.webrtc.EncodedImage;
import org.webrtc.JavaI420Buffer;
import org.webrtc.VideoCodecStatus;
import org.webrtc.VideoDecoder;
import org.webrtc.VideoFrame;

import java.nio.ByteBuffer;

/** The Native Player's first choice for the picture (H.264): Android's decoder writing straight onto the video surface,
 *  as Moonlight does, instead of WebRTC's own (decoder to texture, then drawn with OpenGL, which cost a frame on a TV
 *  box: 46 ms from decoded to on the screen, against 24 ms here). Each frame is shown as soon as it is decoded, paced
 *  so that one coming right behind another waits for the next refresh instead of being dropped (pace()); Android 11's
 *  low-latency mode and real-time priority are asked for.
 *  WebRTC still gets a (blank) frame for each decoded one, so its statistics and the page's picture checks go on.
 *  Wrapped in WebRTC's VideoDecoderFallback: when this one can't start, or shows no picture within a few seconds, it
 *  answers FALLBACK_SOFTWARE and WebRTC goes on with its own decoder (NativeVideo then shows that one's view). */
final class DirectDecoder implements VideoDecoder {

    interface Host {
        Surface surface(long waitMs);              // the direct view's surface, once it exists (decoder thread)
        long refreshNs();                          // the screen's refresh period
        void started(String decoder);
        void fellBack(String why);
        void size(int width, int height);
        void shown(long nanos);                     // a frame was handed to the screen (System.nanoTime)
    }

    private static final String MIME = "video/avc";
    /** How a ready frame goes to the screen: 2, paced (pace()), measured best on a TV box (about 20 ms less delay than
     *  WebRTC's own decoder). Test builds can pick the others: 0, stamped with now (overtaken frames dropped: a frame
     *  went missing about ten times a second); 1, plain and in order (smooth, but as slow as WebRTC's own). */
    static volatile int testRender = 2;
    private long lastStamp;
    private static final long NO_PICTURE_NS = 4_000_000_000L;

    private final Host host;
    private MediaCodec codec;
    private Callback callback;
    private Thread output;
    private volatile boolean running, failed;
    private boolean gotKey;
    private long startedAt;
    private volatile long framesOut;
    private int blankW, blankH;
    private ByteBuffer blankY, blankUV;

    DirectDecoder(Host host) { this.host = host; }

    @Override public String getImplementationName() { return codec != null ? codec.getName() + " (direct)" : "direct"; }

    @Override
    public VideoCodecStatus initDecode(Settings settings, Callback callback) {
        this.callback = callback;
        Surface surface = host.surface(1500);
        if (surface == null || !surface.isValid()) return fail("no video surface");
        String name = pick();
        if (name == null) return fail("no hardware H.264 decoder");
        int w = settings.width > 0 ? settings.width : 640, h = settings.height > 0 ? settings.height : 480;
        // most to least: every low-latency option, then the official ones, then none (a decoder may refuse a key)
        for (int attempt = 0; attempt < 3 && codec == null; attempt++) {
            MediaCodec c = null;
            try {
                c = MediaCodec.createByCodecName(name);
                MediaFormat f = MediaFormat.createVideoFormat(MIME, w, h);
                f.setInteger(MediaFormat.KEY_MAX_WIDTH, Math.max(w, 1920));   // a change of size needs no new decoder
                f.setInteger(MediaFormat.KEY_MAX_HEIGHT, Math.max(h, 1080));
                if (attempt < 2) {
                    if (Build.VERSION.SDK_INT >= 30) f.setInteger(MediaFormat.KEY_LOW_LATENCY, 1);
                    if (Build.VERSION.SDK_INT >= 23) f.setInteger(MediaFormat.KEY_PRIORITY, 0);
                }
                if (attempt < 1) f.setInteger("vdec-lowlatency", 1);           // MediaTek and Amlogic boxes
                c.configure(f, surface, null, 0);
                c.setVideoScalingMode(MediaCodec.VIDEO_SCALING_MODE_SCALE_TO_FIT);
                c.start();
                codec = c;
            } catch (Exception e) {
                if (c != null) c.release();
            }
        }
        if (codec == null) return fail("the decoder didn't start");
        running = true;
        startedAt = System.nanoTime();
        output = new Thread(this::drain, "NativePlayer-direct");
        output.setPriority(Thread.MAX_PRIORITY);
        output.start();
        host.started(name);
        return VideoCodecStatus.OK;
    }

    @Override
    public VideoCodecStatus decode(EncodedImage frame, DecodeInfo info) {
        if (failed) return VideoCodecStatus.FALLBACK_SOFTWARE;
        if (codec == null) return VideoCodecStatus.UNINITIALIZED;
        if (framesOut == 0 && System.nanoTime() - startedAt > NO_PICTURE_NS) return fail("no picture");
        if (!gotKey) {
            if (frame.frameType != EncodedImage.FrameType.VideoFrameKey) return VideoCodecStatus.NO_OUTPUT;
            gotKey = true;
        }
        try {
            int i = codec.dequeueInputBuffer(100_000);
            if (i < 0) return VideoCodecStatus.ERROR;                // the decoder is behind: this frame is dropped
            ByteBuffer in = codec.getInputBuffer(i);
            ByteBuffer data = frame.buffer.duplicate();
            int size = data.remaining();
            if (in == null || size > in.capacity()) return fail("frame too large");
            in.clear();
            in.put(data);
            codec.queueInputBuffer(i, 0, size, frame.captureTimeNs / 1000,
                    frame.frameType == EncodedImage.FrameType.VideoFrameKey ? MediaCodec.BUFFER_FLAG_KEY_FRAME : 0);
            return VideoCodecStatus.OK;
        } catch (Exception e) {
            return fail("decoding: " + e);
        }
    }

    /** Output: the newest ready frame goes to the screen, older ready ones are dropped; each is reported decoded. */
    private void drain() {
        MediaCodec.BufferInfo bi = new MediaCodec.BufferInfo();
        while (running) {
            try {
                int i = codec.dequeueOutputBuffer(bi, 50_000);
                if (i == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) { sized(codec.getOutputFormat()); continue; }
                if (i < 0) continue;
                long pts = bi.presentationTimeUs;
                int j;
                while ((j = codec.dequeueOutputBuffer(bi, 0)) >= 0) {        // a newer one is ready too
                    codec.releaseOutputBuffer(i, false);
                    report(pts);
                    i = j;
                    pts = bi.presentationTimeUs;
                }
                if (j == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) sized(codec.getOutputFormat());
                long now = System.nanoTime();
                if (testRender == 1) codec.releaseOutputBuffer(i, true);
                else if (testRender == 2) codec.releaseOutputBuffer(i, pace(now));
                else codec.releaseOutputBuffer(i, now);                     // stamped: overtaken frames get dropped
                host.shown(now);
                report(pts);
            } catch (Exception e) {
                if (running) { failed = true; host.fellBack("output: " + e); }
                return;
            }
        }
    }

    /** When this frame is to be shown: now, but never earlier than a refresh after the one before, so that a frame
     *  coming right behind another shows at the next refresh instead of overtaking it (Android drops an overtaken
     *  frame). When frames run a whole refresh ahead (a 60 fps stream on a 59.94 Hz screen, every 16 s or so), the
     *  frame is shown now and the one before it dropped, so that no queue builds up. */
    private long pace(long now) {
        long period = host.refreshNs();
        long t = Math.max(now, lastStamp + period - period / 32);
        if (t - now >= period) t = now;
        lastStamp = t;
        return t;
    }

    private void sized(MediaFormat f) {
        int w = f.getInteger(MediaFormat.KEY_WIDTH), h = f.getInteger(MediaFormat.KEY_HEIGHT);
        if (f.containsKey("crop-right") && f.containsKey("crop-left")) w = f.getInteger("crop-right") - f.getInteger("crop-left") + 1;
        if (f.containsKey("crop-bottom") && f.containsKey("crop-top")) h = f.getInteger("crop-bottom") - f.getInteger("crop-top") + 1;
        host.size(w, h);
        blank(w, h);
    }

    /** A blank frame of the picture's size for WebRTC (its statistics and the page's picture checks). */
    private synchronized void blank(int w, int h) {
        if (w == blankW && h == blankH && blankY != null) return;
        blankW = w; blankH = h;
        blankY = ByteBuffer.allocateDirect(w * h);
        blankUV = ByteBuffer.allocateDirect(((w + 1) / 2) * ((h + 1) / 2));
    }

    private void report(long ptsUs) {
        framesOut++;
        Callback cb = callback;
        if (cb == null) return;
        synchronized (this) { if (blankY == null) blank(640, 480); }
        int cw = (blankW + 1) / 2;
        VideoFrame.Buffer b = JavaI420Buffer.wrap(blankW, blankH, blankY.duplicate(), blankW, blankUV.duplicate(), cw,
                blankUV.duplicate(), cw, () -> { });
        VideoFrame vf = new VideoFrame(b, 0, ptsUs * 1000);
        cb.onDecodedFrame(vf, null, null);
        vf.release();
    }

    private VideoCodecStatus fail(String why) {
        failed = true;
        stop();
        host.fellBack(why);
        return VideoCodecStatus.FALLBACK_SOFTWARE;
    }

    private void stop() {
        running = false;
        Thread t = output;
        output = null;
        if (t != null && t != Thread.currentThread()) {
            try { t.join(500); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        }
        MediaCodec c = codec;
        codec = null;
        if (c != null) {
            try { c.stop(); } catch (Exception ignored) { }
            c.release();
        }
    }

    @Override
    public VideoCodecStatus release() {
        stop();
        callback = null;
        return VideoCodecStatus.OK;
    }

    /** The device's hardware H.264 decoder (never Android's software one: WebRTC's own path does that better). */
    private static String pick() {
        for (MediaCodecInfo i : new MediaCodecList(MediaCodecList.REGULAR_CODECS).getCodecInfos()) {
            if (i.isEncoder()) continue;
            boolean avc = false;
            for (String t : i.getSupportedTypes()) avc |= MIME.equalsIgnoreCase(t);
            if (!avc) continue;
            String n = i.getName().toLowerCase(java.util.Locale.ROOT);
            boolean software = Build.VERSION.SDK_INT >= 29 ? i.isSoftwareOnly()
                    : n.startsWith("omx.google.") || n.startsWith("c2.android.") || n.contains(".sw.");
            if (!software) return i.getName();
        }
        return null;
    }
}
