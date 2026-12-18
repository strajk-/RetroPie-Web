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
    value() {
      if (samples.length < 3) return null;
      const s = [...samples].sort((a, b) => a - b);
      return { ms: Math.round(s[s.length >> 1]), n: samples.length };
    },
    onchange(fn) { listeners.push(fn); },
  };
})();
