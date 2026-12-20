// The panel's stream in headless Chrome, as a user sees it: runs a plan of steps on the main page of a test VM's
// panel and logs what the page shows (busy notes and their seconds counter, the stream's status, frames, sound).
//   node stream_check.mjs BASE-URL PLAN.json OUTDIR        (BASE-URL e.g. http://127.0.0.1:8070)
// Signed in by ARCADE_SESSION (vm_session.sh sets it). CHROME: the browser (default: Chrome's usual place);
// CHROME_FLAGS: more flags for it. VM_SSH_PORT / VM_SSH_KEY: the VM for "vm" steps (default 2222, ~/.ssh/batocera_vm).
// Chrome runs with --mute-audio: the sound is measured from the decoded samples, nothing plays on this machine.
//
// Steps (each may have "name"):
//   {"open": "webrtc"|"hls"|"mjpeg", "timeout": ms}   load the main page in that stream mode, wait until it plays
//   {"watch": ms}                 sample every 500 ms: frames per second, picture size, sound level, connection
//   {"wait": ms}
//   {"until": "js", "timeout": ms}   wait until the expression (in the page) is true
//   {"launch": ["system", "search text"]}   start the first game found, through the panel's API
//   {"quit": true}                Back to menu (the Games page's API)
//   {"restartEs": true}           System > Restart EmulationStation
//   {"vm": "shell command"}       run a command in the VM over SSH (its output is logged)
//   {"press": "right", "hold": ms, "after": ms}   a press through the page's own path (as a gamepad)
//   {"measure": {"btns": [...], "roi": [x, y, w, h] (fractions of the picture), "n", "hold", "gap", "thr"}}
//                                 press to picture lag, as local/test-tools' latency lab measures it
//   {"snap": "file"}              PNG of the picture as the page has it now
//   {"mjpeg": ms}                 read api/mjpeg directly for that long: time to the first frame, frames per second
//   {"hlsAudio": ms}              the sound level of the HLS player's decoded samples (Web Audio)
//   {"check": "js"}               log the expression's value
// Every busy note and status change is logged as it happens, with the time since the step that came before it.
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const [, , base, planFile, out] = process.argv;
if (!base || !planFile || !out) { console.error('usage: node stream_check.mjs BASE-URL PLAN.json OUTDIR'); process.exit(2); }
const SESSION = process.env.ARCADE_SESSION;
if (!SESSION) { console.error('ARCADE_SESSION is not set (run through vm_session.sh)'); process.exit(2); }
const plan = JSON.parse(fs.readFileSync(planFile, 'utf8'));
fs.mkdirSync(out, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const T0 = Date.now();
const stamp = () => ((Date.now() - T0) / 1000).toFixed(1).padStart(6) + 's';
const log = (...a) => { const s = stamp() + ' ' + a.join(' '); console.log(s); fs.appendFileSync(path.join(out, 'log.txt'), s + '\n'); };

const CHROME = process.env.CHROME || (process.platform === 'win32'
  ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : 'google-chrome');
const DEBUG_PORT = 9300 + Math.floor(Math.random() * 600);
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'stream-check-'));
const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${DEBUG_PORT}`, `--user-data-dir=${profile}`,
  '--window-size=1280,800', '--hide-scrollbars', '--autoplay-policy=no-user-gesture-required', '--mute-audio',
  '--no-first-run', ...(process.env.CHROME_FLAGS || '').split(' ').filter(Boolean), 'about:blank'], { stdio: 'ignore' });
let target;
for (let i = 0; i < 50 && !target; i++) {
  await sleep(200);
  try { target = (await (await fetch(`http://127.0.0.1:${DEBUG_PORT}/json/list`)).json()).find(t => t.type === 'page'); } catch {}
}
if (!target) { console.error('Chrome did not start'); chrome.kill(); process.exit(1); }
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener('open', r, { once: true }));
let id = 0; const waiting = new Map();
ws.addEventListener('message', ev => { const m = JSON.parse(ev.data); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } });
const send = (method, params = {}) => new Promise(r => { const i = ++id; waiting.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const evalJs = async (expr, timeout = 60000) => {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true, timeout });
  if (r.result?.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails).slice(0, 400));
  return r.result?.result?.value;
};

// Put into the page before its own scripts: the arcade's state messages, the busy note and the status as they
// change, a small picture at every change of the busy note, and the measuring code.
const PAGE = mode => `
if (window.top === window) {
  try { localStorage.setItem('arcade.streamMode', ${JSON.stringify(mode)}); } catch (e) {}
  const sc = window.__sc = { events: [], shots: [], last: {} };
  const ev = (kind, o) => sc.events.push({ at: Date.now(), kind, ...o });
  const WS = window.WebSocket;
  window.WebSocket = function (...a) {
    const s = new WS(...a);
    s.addEventListener('message', e => { try { const m = JSON.parse(e.data);
      if (m.t === 'state') ev('state', { game: m.game, busy: m.busy, busyFor: m.busyFor, rom: m.rom }); } catch (x) {} });
    s.addEventListener('close', () => ev('ws', { text: 'closed' }));
    s.addEventListener('open', () => ev('ws', { text: 'open' }));
    return s;
  };
  window.WebSocket.prototype = WS.prototype;
  Object.assign(window.WebSocket, { CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 });
  const PC = window.RTCPeerConnection;
  window.RTCPeerConnection = function (...a) { const pc = new PC(...a); window.__pc = pc; return pc; };
  window.RTCPeerConnection.prototype = PC.prototype;
  sc.media = () => {
    if (document.getElementById('mjpg')) return document.getElementById('mjpg');
    const f = document.getElementById('hlsf');
    if (f) { try { return f.contentDocument.querySelector('video'); } catch (e) { return null; } }
    return document.getElementById('v');
  };
  sc.size = m => m ? (m.videoWidth || m.naturalWidth || 0) + 'x' + (m.videoHeight || m.naturalHeight || 0) : '-';
  sc.picture = (w) => { const m = sc.media(); if (!m) return null; const mw = m.videoWidth || m.naturalWidth, mh = m.videoHeight || m.naturalHeight;
    if (!mw) return null; w = w || mw; const c = document.createElement('canvas'); c.width = w; c.height = Math.round(mh * w / mw);
    c.getContext('2d').drawImage(m, 0, 0, c.width, c.height); return c; };
  setInterval(() => {
    const b = document.getElementById('busy');
    const busy = b && !b.hidden ? document.getElementById('busy-text').textContent : null;
    const secs = b && !b.hidden ? document.getElementById('busy-time').textContent : '';
    const pill = (document.getElementById('pill') || {}).textContent || '';
    const size = sc.size(sc.media());
    if (busy !== sc.last.busy) { ev('busy', { text: busy });
      try { const c = sc.picture(480); if (c) sc.shots.push({ at: Date.now(), why: busy || 'busy note gone', data: c.toDataURL('image/jpeg', 0.7) }); } catch (e) {} }
    if (secs !== sc.last.secs && secs) ev('counter', { text: secs });
    if (pill !== sc.last.pill) ev('pill', { text: pill.replace(/\\n/g, ' / ') });
    if (size !== sc.last.size) ev('size', { text: size });
    Object.assign(sc.last, { busy, secs, pill, size });
  }, 100);
  sc.stats = async () => {
    const pc = window.__pc; if (!pc) return null; const r = { state: pc.connectionState }; const all = new Map();
    (await pc.getStats()).forEach(s => { all.set(s.id, s); if (s.type === 'inbound-rtp') r[s.kind] = s; });
    all.forEach(s => { if (s.type === 'candidate-pair' && s.state === 'succeeded' && (s.nominated || s.selected)) {
      const l = all.get(s.localCandidateId), rm = all.get(s.remoteCandidateId);
      r.pair = (l ? l.protocol + ' ' + l.candidateType : '?') + ' -> ' + (rm ? rm.address + ':' + rm.port + ' ' + rm.protocol + ' ' + rm.candidateType : '?'); } });
    return r;
  };
  sc.measure = async o => {          // press to picture, as the latency lab does (roi in fractions of the picture)
    const v = sc.media(), W = v.videoWidth, H = v.videoHeight;
    const [x, y, w, h] = [o.roi[0] * W, o.roi[1] * H, o.roi[2] * W, o.roi[3] * H].map(Math.round);
    const c = new OffscreenCanvas(w, h), g = c.getContext('2d', { willReadFrequently: true });
    const grab = () => { g.drawImage(v, x, y, w, h, 0, 0, w, h); return g.getImageData(0, 0, w, h).data; };
    const diff = (a, b) => { let s = 0; for (let i = 0; i < a.length; i += 4) s += Math.abs(a[i] - b[i]) + Math.abs(a[i+1] - b[i+1]) + Math.abs(a[i+2] - b[i+2]); return s / (a.length / 4) / 3; };
    const res = [];
    for (let k = 0; k < o.n; k++) {
      const frame = await new Promise(r => { const to = setTimeout(() => r(false), 1500); v.requestVideoFrameCallback(() => { clearTimeout(to); r(true); }); });
      if (!frame) { res.push(null); continue; }
      const ref = grab(), btn = o.btns[k % o.btns.length], t0 = performance.now();
      hold(btn, 'lab', true, 1);
      const hit = await new Promise(resolve => {
        const stop = setTimeout(() => resolve(null), 1500);
        const step = (now, m) => { const d = diff(grab(), ref);
          if (d > (o.thr || 6)) { clearTimeout(stop); resolve({ recv: m.receiveTime ? m.receiveTime - t0 : null, show: m.expectedDisplayTime - t0 }); }
          else v.requestVideoFrameCallback(step); };
        v.requestVideoFrameCallback(step);
      });
      await new Promise(r => setTimeout(r, o.hold || 120));
      hold(btn, 'lab', false, 1);
      res.push(hit);
      await new Promise(r => setTimeout(r, o.gap || 700));
    }
    return res;
  };
  sc.hlsAudio = async ms => {        // RMS of the HLS player's decoded sound (the page's own volume aside)
    const f = document.getElementById('hlsf'); const v = f.contentDocument.querySelector('video'); const w = f.contentWindow;
    if (!v.__an) { const ac = new w.AudioContext(); const src = ac.createMediaElementSource(v); const an = ac.createAnalyser();
      an.fftSize = 2048; src.connect(an); an.connect(ac.destination); await ac.resume(); v.__an = an; }
    v.muted = false; v.volume = 1;
    const buf = new Float32Array(2048); let sum = 0, n = 0, peak = 0; const end = performance.now() + ms;
    while (performance.now() < end) { v.__an.getFloatTimeDomainData(buf); for (const s of buf) { sum += s * s; n++; peak = Math.max(peak, Math.abs(s)); }
      await new Promise(r => setTimeout(r, 40)); }
    return { rms: Math.sqrt(sum / Math.max(1, n)), peak, t: v.currentTime, paused: v.paused };
  };
}`;

const vmSsh = cmd => {
  const key = process.env.VM_SSH_KEY || path.join(os.homedir(), '.ssh', 'batocera_vm');
  const r = spawnSync('ssh', ['-i', key, '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
    '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=60', '-p', process.env.VM_SSH_PORT || '2222', 'root@127.0.0.1', cmd],
    { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 120000 });
  return ((r.stdout || '') + (r.stderr || '')).trim();
};

let seen = 0, shotN = 0, lastStep = Date.now();
async function drain() {             // the page's new events into the log, its pictures into OUTDIR
  let r;
  try { r = await evalJs(`(() => { const s = window.__sc; if (!s) return null; const e = s.events.slice(${seen}); const sh = s.shots.splice(0); return { e, sh, n: s.events.length }; })()`, 5000); }
  catch { return; }
  if (!r) return;
  for (const e of r.e) log(`   [${e.kind}] +${((e.at - lastStep) / 1000).toFixed(1)}s`, JSON.stringify(e.kind === 'state' ? { game: e.game, busy: e.busy, busyFor: e.busyFor, rom: e.rom } : e.text));
  seen = r.n;
  for (const s of r.sh) { const f = `shot-${String(++shotN).padStart(2, '0')}.jpg`; fs.writeFileSync(path.join(out, f), Buffer.from(s.data.split(',')[1], 'base64')); log(`   [shot] ${f}: ${s.why}`); }
}
const drainer = setInterval(drain, 400);

async function api(method, url, body) {
  return evalJs(`fetch(${JSON.stringify(url)}, { method: ${JSON.stringify(method)}, headers: { 'Content-Type': 'application/json' },
    body: ${body === undefined ? 'undefined' : JSON.stringify(JSON.stringify(body))} }).then(async r => r.status + ' ' + (await r.text()).slice(0, 300))`);
}

async function playing(mode) {
  return evalJs(`(async () => { const m = __sc.media(); if (!m) return false;
    if (${JSON.stringify(mode)} === 'mjpeg') return m.naturalWidth > 0;
    if (m.readyState < 2) return false; const a = m.currentTime; await new Promise(r => setTimeout(r, 600)); return m.currentTime > a; })()`, 5000).catch(() => false);
}

try {
  await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable');
  await send('Network.setCookie', { name: 'arcade_session', value: SESSION, url: base, httpOnly: true });
  let scriptId = null, mode = null;
  for (const st of plan.steps) {
    await drain();
    lastStep = Date.now();
    const label = st.name ? ` (${st.name})` : '';
    if (st.open) {
      mode = st.open;
      if (scriptId) await send('Page.removeScriptToEvaluateOnNewDocument', { identifier: scriptId });
      scriptId = (await send('Page.addScriptToEvaluateOnNewDocument', { source: PAGE(mode) })).result.identifier;
      seen = 0;
      log(`open ${mode}${label}`);
      await send('Page.navigate', { url: base + '/' });
      const end = Date.now() + (st.timeout || 30000); let ok = false;
      while (!ok && Date.now() < end) { await sleep(300); ok = await playing(mode); }
      log(ok ? `  playing after ${((Date.now() - lastStep) / 1000).toFixed(1)} s` : '  NOT playing', await evalJs('__sc.size(__sc.media())').catch(() => '?'));
    } else if (st.wait) {
      await sleep(st.wait);
    } else if (st.until) {
      const end = Date.now() + (st.timeout || 60000); let ok = false;
      while (!ok && Date.now() < end) { await sleep(250); await drain(); ok = await evalJs(st.until, 5000).catch(() => false); }
      log(`until ${st.until}: ${ok ? 'yes after ' + ((Date.now() - lastStep) / 1000).toFixed(1) + ' s' : 'NO (timed out)'}`);
    } else if (st.watch) {
      const rows = []; let prev = await evalJs('__sc.stats()').catch(() => null); let prevT = Date.now();
      const end = Date.now() + st.watch;
      while (Date.now() < end) {
        await sleep(500); await drain();
        const now = Date.now();
        const row = await evalJs(`(async () => { const m = __sc.media(); const q = m && m.getVideoPlaybackQuality ? m.getVideoPlaybackQuality().totalVideoFrames : null;
          return { s: await __sc.stats(), size: __sc.size(m), t: m && m.currentTime != null ? m.currentTime : null, q }; })()`).catch(() => null);
        if (!row) continue;
        const dt = (now - prevT) / 1000, s = row.s, p = prev;
        const r = { size: row.size, t: row.t };
        if (s && s.video && p && p.video) r.fps = Math.round((s.video.framesDecoded - p.video.framesDecoded) / dt);
        if (s && s.audio && p && p.audio && s.audio.totalSamplesDuration > p.audio.totalSamplesDuration)
          r.rms = +Math.sqrt((s.audio.totalAudioEnergy - p.audio.totalAudioEnergy) / (s.audio.totalSamplesDuration - p.audio.totalSamplesDuration)).toFixed(4);
        if (s) { r.pair = s.pair; r.state = s.state; }
        rows.push(r); prev = s; prevT = now;
      }
      const fps = rows.map(r => r.fps).filter(x => x != null), rms = rows.map(r => r.rms).filter(x => x != null);
      const med = a => a.length ? [...a].sort((x, y) => x - y)[a.length >> 1] : null;
      log(`watch ${st.watch} ms${label}:`, JSON.stringify({ fps_median: med(fps), fps_min: fps.length ? Math.min(...fps) : null,
        rms_median: med(rms), rms_max: rms.length ? Math.max(...rms) : null, sizes: [...new Set(rows.map(r => r.size))],
        pairs: [...new Set(rows.map(r => r.pair).filter(Boolean))], states: [...new Set(rows.map(r => r.state).filter(Boolean))],
        media_time: rows.length ? [rows[0].t, rows[rows.length - 1].t] : null }));
      fs.writeFileSync(path.join(out, `watch-${st.name || Date.now()}.json`), JSON.stringify(rows, null, 1));
    } else if (st.launch) {
      const [sys, q] = st.launch;
      const list = JSON.parse((await api('GET', `api/library/${sys}?q=${encodeURIComponent(q)}`)).replace(/^\d+ /, '') || '{}');
      const g = (list.games || [])[0];
      if (!g) { log(`launch ${sys} "${q}": not found`); continue; }
      log(`launch ${sys} ${g.id}${label}:`, await api('POST', 'api/library/launch', { system: sys, id: g.id }));
    } else if (st.quit) {
      log(`quit${label}:`, await api('POST', 'api/library/quit', {}));
    } else if (st.restartEs) {
      log(`restart EmulationStation${label}:`, await api('POST', 'api/system/power', { action: 'restart-es' }));
    } else if (st.vm) {
      log(`vm: ${st.vm}${label}\n` + vmSsh(st.vm).split('\n').map(l => '         | ' + l).join('\n'));
    } else if (st.press) {
      await evalJs(`hold(${JSON.stringify(st.press)}, 'lab', true, 1)`); await sleep(st.hold || 120);
      await evalJs(`hold(${JSON.stringify(st.press)}, 'lab', false, 1)`); await sleep(st.after || 400);
    } else if (st.measure) {
      const r = await evalJs(`__sc.measure(${JSON.stringify(st.measure)})`, 180000);
      const hits = r.filter(Boolean), med = k => { const a = hits.map(x => x[k]).filter(x => x != null).sort((p, q) => p - q); return a.length ? Math.round(a[a.length >> 1]) : null; };
      log(`measure${label}:`, JSON.stringify({ hits: hits.length + '/' + r.length, arrive_median: med('recv'), shown_median: med('show'),
        shown_range: hits.length ? [Math.round(Math.min(...hits.map(h => h.show))), Math.round(Math.max(...hits.map(h => h.show)))] : null }));
      fs.writeFileSync(path.join(out, `measure-${st.name || Date.now()}.json`), JSON.stringify(r, null, 1));
    } else if (st.snap) {
      const d = await evalJs('(() => { const c = __sc.picture(); return c ? c.toDataURL("image/png") : null; })()').catch(() => null);
      if (d) { fs.writeFileSync(path.join(out, st.snap + '.png'), Buffer.from(d.split(',')[1], 'base64')); log(`snap ${st.snap}.png`); }
      else log(`snap ${st.snap}: no picture`);
    } else if (st.mjpeg) {
      const ac = new AbortController(), t = Date.now();
      const r = await fetch(new URL('api/mjpeg?t=' + t, base + '/'), { headers: { cookie: 'arcade_session=' + SESSION }, signal: ac.signal });
      let first = null, n = 0, prevByte = -1; const reader = r.body.getReader(); const stop = setTimeout(() => ac.abort(), st.mjpeg);
      try {
        for (;;) { const { value, done } = await reader.read(); if (done) break;
          for (let i = 0; i < value.length; i++) { if (prevByte === 0xff && value[i] === 0xd8) { n++; if (first == null) first = Date.now() - t; } prevByte = value[i]; } }
      } catch {}
      clearTimeout(stop);
      const secs = (Date.now() - t) / 1000;
      log(`mjpeg${label}: HTTP ${r.status} ${r.headers.get('content-type')}; first frame after ${first} ms; ${n} frames in ${secs.toFixed(1)} s; ` +
        `${first == null ? 0 : ((n - 1) / (secs - first / 1000)).toFixed(1)} fps after the first`);
    } else if (st.hlsAudio) {
      log(`hls sound${label}:`, JSON.stringify(await evalJs(`__sc.hlsAudio(${st.hlsAudio})`, st.hlsAudio + 20000).catch(e => 'error ' + e.message)));
    } else if (st.check) {
      log(`check ${st.check}:`, JSON.stringify(await evalJs(st.check).catch(e => 'error ' + e.message)));
    }
  }
  await sleep(500); await drain();
} finally {
  clearInterval(drainer); ws.close(); chrome.kill();
  try { fs.rmSync(profile, { recursive: true, force: true }); } catch {}
}
