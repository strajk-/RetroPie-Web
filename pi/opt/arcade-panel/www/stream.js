// The stream's input lag readout (LagMeter), shared by the main page and handheld mode (pad.html).
'use strict';

/* ---- Input lag as you feel it: from a press to the change it makes on your screen. The parts can't simply be
   added up (how fast the arcade itself reacts depends on the game), so it is measured on the picture, as the
   latency lab does: each press is timed until the picture changes. A press counts only when the picture had
   been still just before it (else a moving scene would look like an answer), alone (no other press before its
   change), and with an answer within 800 ms. The readout is the median of the last 9 that counted, from 3 on.
   The picture is only watched in the 10 s after a press, at 32x24 pixels. */
const LagMeter = (() => {
  const W = 32, H = 24, DIFF = 24, PIXELS = 2, STILL = 150, WAIT = 800, KEEP = 9, ACTIVE = 10000;
  let g = null, last = null, lastMove = 0, since = 0, activeUntil = 0, pending = null, samples = [], vgen = 0;
  const listeners = [];
  function thumb(src) {
    if (!g) { const c = document.createElement('canvas'); c.width = W; c.height = H; g = c.getContext('2d', { willReadFrequently: true }); }
    g.drawImage(src, 0, 0, W, H);
    return g.getImageData(0, 0, W, H).data;
  }
  function moved(a, b) {
    let n = 0;
    for (let i = 0; i < a.length; i += 4) {
      if ((Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2])) / 3 > DIFF && ++n >= PIXELS) return true;
    }
    return false;
  }
  function notify() { listeners.forEach(fn => { try { fn(); } catch (e) {} }); }
  // a frame of the picture, and when it is (expected to be) on the screen
  function frame(src, shownAt) {
    const now = performance.now();
    if (pending && now - pending.t0 > WAIT) pending = null;
    if (now > activeUntil && !pending) { last = null; return; }
    let th;
    try { th = thumb(src); } catch (e) { return; }
    if (!last) since = now;
    else if (moved(th, last)) {
      lastMove = now;
      if (pending) {
        const ms = shownAt - pending.t0;
        if (pending.ok && ms > 0) { samples.push(ms); if (samples.length > KEEP) samples.shift(); notify(); }
        pending = null;
      }
    }
    last = th;
  }
  return {
    // a press was sent to the arcade (t0: when, in this page's performance clock)
    press(t0 = performance.now()) {
      if (typeof NativePlayer !== 'undefined' && NativePlayer.showing()) NativePlayer.press();   // the app measures its own
      const now = performance.now();
      const still = !!last && now - since > STILL && now - lastMove > STILL;
      if (pending) pending.ok = false;             // two presses before an answer: either could have caused it
      else pending = { t0, ok: still };
      activeUntil = now + ACTIVE;
    },
    // follow the frames of a <video> (its frame callbacks say when each frame is shown); null: stop
    watch(video) {
      const my = ++vgen;
      last = null;
      if (!video || !video.requestVideoFrameCallback) return;
      const step = (now, m) => {
        if (my !== vgen) return;
        frame(video, (m && m.expectedDisplayTime) || now);
        video.requestVideoFrameCallback(step);
      };
      video.requestVideoFrameCallback(step);
    },
    reset() { samples = []; pending = null; last = null; notify(); },
    // a press-to-change time measured elsewhere (the Native Player, which gets the frames instead of this page)
    add(ms) { if (ms > 0) { samples.push(ms); if (samples.length > KEEP) samples.shift(); notify(); } },
    value() {
      if (samples.length < 3) return null;
      const s = [...samples].sort((a, b) => a - b);
      return { ms: Math.round(s[s.length >> 1]), n: samples.length };
    },
    onchange(fn) { listeners.push(fn); },
  };
})();

/* ---- Where the picture's delay goes on this device, written to the arcade's log (api/clientlog) every 30 s while
   the low-latency stream plays, at most 120 times per page. From the browser's own statistics: which decoder it
   uses, how long frames wait in the buffer and take to decode, how many it drops, and (frame callbacks) how long
   from a frame's arrival to its expected time on the screen. Nothing is shown; it is for comparing devices. */
const StreamDiag = (() => {
  const EVERY = 30000, MAX = 120;
  let sent = 0, prev = null, prevAt = 0, shown = [], skipped = 0, lastPresented = 0, vgen = 0;
  function post(msg, extra) {
    if (sent++ >= MAX) return;
    fetch('api/clientlog', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ msg, extra }) }).catch(() => {});
  }
  const per = (a, b, da, db) => (b - db) > 0 ? Math.round(((a - da) / (b - db)) * 10000) / 10 : null;   // seconds per item, as ms with 1 decimal
  function median(a) { if (!a.length) return null; const s = [...a].sort((x, y) => x - y); return Math.round(s[s.length >> 1]); }
  return {
    // follow a <video>'s frames: arrival to expected display, and frames the screen never showed
    watch(video) {
      const my = ++vgen;
      shown = []; skipped = 0; lastPresented = 0;
      if (!video || !video.requestVideoFrameCallback) return;
      const step = (now, m) => {
        if (my !== vgen) return;
        if (m) {
          if (m.receiveTime && m.expectedDisplayTime) { shown.push(m.expectedDisplayTime - m.receiveTime); if (shown.length > 2000) shown.shift(); }
          if (lastPresented && m.presentedFrames > lastPresented + 1) skipped += m.presentedFrames - lastPresented - 1;
          lastPresented = m.presentedFrames;
        }
        video.requestVideoFrameCallback(step);
      };
      video.requestVideoFrameCallback(step);
    },
    reset() { prev = null; },
    // call often with the live connection (or null); it reports once per EVERY
    async sample(conn) {
      if (!conn || conn.connectionState !== 'connected') { prev = null; return; }
      const now = performance.now();
      if (prev && now - prevAt < EVERY) return;
      let v = null;
      (await conn.getStats()).forEach(s => { if (s.type === 'inbound-rtp' && s.kind === 'video') v = s; });
      if (!v) return;
      if (prev) {
        const lag = typeof LagMeter !== 'undefined' ? LagMeter.value() : null;
        post('stream numbers', {
          decoder: v.decoderImplementation, powerEfficient: v.powerEfficientDecoder,
          size: v.frameWidth + 'x' + v.frameHeight, fps: Math.round((v.framesDecoded - prev.framesDecoded) / ((now - prevAt) / 1000)),
          decodeMs: per(v.totalDecodeTime, v.framesDecoded, prev.totalDecodeTime, prev.framesDecoded),
          receiveToDecodedMs: per(v.totalProcessingDelay, v.framesDecoded, prev.totalProcessingDelay, prev.framesDecoded),
          bufferMs: per(v.jitterBufferDelay, v.jitterBufferEmittedCount, prev.jitterBufferDelay, prev.jitterBufferEmittedCount),
          bufferTargetMs: per(v.jitterBufferTargetDelay, v.jitterBufferEmittedCount, prev.jitterBufferTargetDelay, prev.jitterBufferEmittedCount),
          dropped: (v.framesDropped || 0) - (prev.framesDropped || 0),
          freezes: (v.freezeCount || 0) - (prev.freezeCount || 0),
          lost: (v.packetsLost || 0) - (prev.packetsLost || 0),
          arrivalToScreenMs: median(shown), notShown: skipped,
          inputLagMs: lag ? lag.ms : null,
          screen: screen.width + 'x' + screen.height + '@' + (window.devicePixelRatio || 1),
          browser: (['Chrome', 'Firefox', 'Version'].map(n => navigator.userAgent.match(new RegExp(n + '/[\\d.]+'))).find(Boolean) || [''])[0],
        });
        shown = []; skipped = 0;
      }
      prev = v; prevAt = now;
    },
  };
})();

/* ---- The Native Player (the Android app only, window.ArcadeVideo): the Low latency stream received and drawn by the
   app instead of this page, under the page, which turns the stage see-through. Peer stands in for the browser's
   RTCPeerConnection, as far as the live view uses one (offer, answer, state, statistics, close), so the asking for
   the stream (signed in as usual) and the reconnecting stay the page's. */
const NativePlayer = (() => {
  const A = window.ArcadeVideo;
  const available = !!(A && A.available && A.available());
  let next = 1, stage = null, rect = '', timer = 0, ro = null;
  const peers = new Map(), waits = new Map();
  class Peer {
    constructor() {
      this.id = next++; peers.set(this.id, this);
      this.connectionState = 'new'; this.iceGatheringState = 'new'; this.localDescription = null;
      this.onconnectionstatechange = null; this.onicegatheringstatechange = null; this.ontrack = null;
      this._offer = new Promise(res => { this._gotOffer = res; });
      A.open(this.id);
    }
    addTransceiver() {}
    async createOffer() { return { type: 'offer', sdp: await this._offer }; }
    async setLocalDescription(d) { this.localDescription = d; this.iceGatheringState = 'complete'; }
    async setRemoteDescription(d) { A.answer(this.id, d.sdp); }
    getStats() {
      return new Promise(res => {
        const req = next++; waits.set(req, res); A.stats(this.id, req);
        setTimeout(() => { if (waits.delete(req)) res(new Map()); }, 3000);
      });
    }
    close() {
      if (this.connectionState === 'closed') return;
      this.connectionState = 'closed'; peers.delete(this.id); A.close(this.id);
    }
  }
  // the stage's place on the page, to the app whenever it changes (scrolling, turning the phone, full screen)
  function place() {
    if (!stage) return;
    const r = stage.getBoundingClientRect(), k = [r.left, r.top, r.width, r.height].map(n => Math.round(n * 10) / 10).join();
    if (k !== rect) { rect = k; A.place(r.left, r.top, r.width, r.height); }
  }
  const media = {             // what the volume controls set (applyVolume), as on a <video>
    v: 1, m: true,
    get volume() { return this.v; }, set volume(x) { this.v = x; A.volume(this.v, this.m); },
    get muted() { return this.m; }, set muted(x) { this.m = !!x; A.volume(this.v, this.m); },
    play() { return Promise.resolve(); },
  };
  return {
    available, media,
    onsize: null,             // (width, height) of the picture
    peer() { return new Peer(); },
    show(el) {
      stage = el; rect = '';
      document.documentElement.classList.add('native-player');
      place();
      if (!ro && window.ResizeObserver) { ro = new ResizeObserver(place); ro.observe(el); }
      window.addEventListener('scroll', place, true); window.addEventListener('resize', place);
      clearInterval(timer); timer = setInterval(place, 500);
    },
    hide() {
      if (!stage) return;
      stage = null; rect = '';
      if (ro) { ro.disconnect(); ro = null; }
      window.removeEventListener('scroll', place, true); window.removeEventListener('resize', place);
      clearInterval(timer);
      document.documentElement.classList.remove('native-player');
      A.hide();
    },
    showing() { return !!stage; },
    press() { if (stage) A.press(Date.now()); },   // when it was sent: the app counts from then
    fullscreen(on) { A.fullscreen(!!on); setTimeout(place, 50); },
    message(m) {               // from the app
      const p = peers.get(m.id);
      if (m.ev === 'offer' && p) p._gotOffer(m.sdp);
      else if (m.ev === 'state' && p && p.connectionState !== 'closed') {
        p.connectionState = m.state;
        if (p.onconnectionstatechange) p.onconnectionstatechange();
      } else if (m.ev === 'stats') {
        const res = waits.get(m.req);
        if (res) { waits.delete(m.req); res(new Map((m.report || []).map(s => [s.id, s]))); }
      } else if (m.ev === 'size' && this.onsize) this.onsize(m.w, m.h);
      else if (m.ev === 'lag') LagMeter.add(m.ms);
    },
  };
})();
