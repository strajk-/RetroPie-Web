'use strict';
/* The app's start page: the arcades on the network (and ones added by address), adding one, pairing with a PIN.
   The Android side finds the arcades and keeps the paired ones; this page only shows them.

   The app -> this page:  window.Start.update(state), Start.key('up'|'down'|'left'|'right'|'ok'|'menu'), Start.back()
     state: { searching: bool,
              arcades: [{ id, name, accent, logo (URL or null), host, port, online, paired, pairing (false: a panel
                          too old to pair, opened with an account's password), lastSeen (ms) }],
              add:     { busy } | { error } | { ok, id },                    answer to ArcadeApp.add()
              pairing: { id, pin, expires (ms), total (s), status: 'waiting'|'paired'|'expired'|'refused'|'error',
                         error (the reason, with 'error') } | null,
              last: the id of the arcade whose panel was open last (it gets the ring) | null,
              version: this app's version, update: { version } (a newer one is out) | null,
              job: { version, status: 'downloading'|'installing'|'permission'|'error', progress (0..1), speed (B/s),
                     left (s), error } | null (a version being installed),
              versions: { status: 'loading'|'ok'|'error', error, list: [{ version, date, notes, allowed }] } }
   This page -> the app (window.ArcadeApp, the Android bridge): open(id), add(host, port), pair(id), cancelPairing(),
   versions(), install(version), cancelInstall(),
     forget(id), exit().
   In a browser, without the app, a preview with made-up arcades stands in for it (see the end of this file). */

const app = document.getElementById('app'), layer = document.getElementById('layer');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const svg = (body, cls = '') => `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
const ICON = {
  check: svg('<path d="M20 6 9 17l-5-5"/>'),
  plus: svg('<path d="M12 5v14M5 12h14"/>'),
  alert: svg('<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>'),
  play: svg('<path d="m6 4 14 8-14 8z"/>'),
  key: svg('<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6M15.5 7.5l3 3L22 7l-3-3"/>'),
  trash: svg('<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6"/>'),
  refresh: svg('<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>'),
  back: svg('<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>'),
  menu: svg('<path d="M4 6h16M4 12h16M4 18h16"/>'),
  download: svg('<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>'),
};
// the panel's built-in logo: the joystick, in the arcade's colour
const joystick = accent => `<svg class="logo" viewBox="0 0 34 34" aria-hidden="true"><rect x="1" y="1" width="32" height="32" rx="9" fill="#1d2129" stroke="#343b48"/><rect x="9" y="22" width="16" height="5" rx="2.5" fill="#3a404b"/><rect x="15.5" y="12" width="3" height="11" rx="1.5" fill="#9aa2b0"/><circle cx="17" cy="11" r="5" fill="${esc(accent)}"/><circle cx="15.4" cy="9.4" r="1.6" fill="rgba(255,255,255,.4)"/></svg>`;

const S = { searching: true, arcades: [], add: null, pairing: null, screen: null, focus: null, moved: false,
            update: null, version: '', job: null, versions: null, last: null };
// Until someone moves, the focus follows the list: the first arcade that can be opened, as they turn up.
function firstKey() {
  // the arcade just left (Leave, or it shut down) keeps the ring, as Back puts it back on what opened something
  const a = S.arcades.find(x => x.id === S.last) || S.arcades.find(x => x.online && x.paired) || S.arcades.find(x => x.online) || S.arcades[0];
  return a ? 'arcade:' + a.id : 'add';
}
const inApp = !!window.ArcadeApp;
// calls go to window.ArcadeApp as it is at that moment (in a browser, the preview puts a stand-in there)
const bridge = new Proxy({}, { get: (_, name) => (...args) => { const b = window.ArcadeApp; if (b && b[name]) return b[name](...args); } });

function ago(ms) {
  const m = Math.round((Date.now() - ms) / 60000);
  return m < 2 ? 'a moment ago' : m < 60 ? `${m} minutes ago` : m < 120 ? 'an hour ago' : m < 1440 ? `${Math.round(m / 60)} hours ago` : `${Math.round(m / 1440)} days ago`;
}
const where = a => a.port && a.port !== 80 ? `${a.host}:${a.port}` : a.host;
const byId = id => S.arcades.find(a => a.id === id);

// online: true, false, or null for an arcade the app knows but has not reached yet since it started
function card(a, attrs = 'data-nav') {
  const meta = a.online === true ? `<i class="dot on"></i>Online · ${esc(where(a))}`
    : a.online === false ? `<i class="dot"></i>Offline · seen ${esc(ago(a.lastSeen))}`
    : `<i class="dot checking"></i>Checking · ${esc(where(a))}`;
  const state = a.online === true ? 'online' : a.online === false ? 'offline' : 'checking';
  return `<button class="card${a.online === false ? ' offline' : ''}" ${attrs} data-key="arcade:${esc(a.id)}" data-id="${esc(a.id)}" style="--a:${esc(a.accent)}"
      aria-label="${esc(a.name)}, ${state}${a.paired ? ', paired' : ''}">
    <span class="art">${a.logo ? `<img src="${esc(a.logo)}" alt="">` : joystick(a.accent)}</span>
    <span class="info"><span class="name">${esc(a.name)}</span><span class="meta">${meta}</span></span>
    ${a.paired ? `<span class="badge paired">${ICON.check}Paired</span>` : a.pairing === false ? '' : '<span class="badge new">New</span>'}
  </button>`;
}

/* ---- the main screen */
// the arcade the bar and the Menu button act on: the one in focus, or last in focus before moving into the bar
function chosenId() {
  const k = S.focus || firstKey();
  return k.startsWith('arcade:') ? k.slice('arcade:'.length) : null;
}
// What the main screen shows, to tell whether an update changes anything (the app sends the list every few seconds).
let shownKey = '';
const homeKey = () => JSON.stringify([S.searching, S.version, S.update && S.update.version, S.arcades.map(a =>
  [a.id, a.name, a.accent, a.logo, a.host, a.port, a.online, a.paired, a.pairing, a.online === false ? ago(a.lastSeen) : ''])]);
function renderHome() {
  shownKey = homeKey();
  const oldRow = app.querySelector('.row'), scroll = oldRow ? oldRow.scrollLeft : 0;
  document.body.classList.add('instant');       // drawn again: no focus animation, so nothing flickers
  requestAnimationFrame(() => requestAnimationFrame(() => document.body.classList.remove('instant')));
  drawHome();
  const row = app.querySelector('.row'); if (row) row.scrollLeft = scroll;
}
function drawHome() {
  const list = S.arcades, n = list.length, online = list.filter(a => a.online === true).length;
  // while it looks, the status at the top says so; arcades join the row as they turn up
  const status = S.searching ? 'Looking for arcades…' : n ? `${online} of ${n} arcade${n === 1 ? '' : 's'} online` : 'No arcades found';
  app.innerHTML = `
    <header class="top">
      <span class="brand">${joystick('#e2483d')}RetroPie-Web</span>
      <span class="status" role="status"><i class="radar${S.searching ? ' searching' : online ? '' : ' none'}"></i>${status}</span>
      ${S.update ? `<button class="upd" data-nav data-key="version">${ICON.download}Update to ${esc(S.update.version)}</button>`
        : S.version ? `<button class="ver" data-nav data-key="version">Version ${esc(S.version)}</button>` : ''}
    </header>
    <section class="head">
      <h1>${n || S.searching ? 'Choose an arcade' : 'No arcades yet'}</h1>
      <p>${n || S.searching ? 'Arcades on your network show up here by themselves.' : 'Arcades on your network show up here by themselves. Add one by its address if yours doesn’t.'}</p>
    </section>
    <div class="row" role="list">
      ${list.map(a => card(a)).join('')}
      <button class="card add" data-nav data-key="add" aria-label="Add an arcade by its address">
        <span class="art"><span class="plus">${ICON.plus}</span></span>
        <span class="info"><span class="name">Add arcade</span><span class="meta">By its address</span></span>
      </button>
      ${!n && !S.searching ? `<div class="empty"><ul>
        <li>Is the arcade switched on, with RetroPie-Web installed?</li>
        <li>Is it on the same network as this device?</li>
        <li>Its address is under Web Panel: in the RetroPie menu, or in Ports on Batocera.</li></ul></div>` : ''}
    </div>
    <footer class="hints" role="toolbar" aria-label="For the chosen arcade">
      <button type="button" data-nav data-key="bar-open"><i class="key">OK</i>Open</button>
      <button type="button" data-nav data-key="bar-options"><i class="key">${ICON.menu}</i>Options</button>
      <button type="button" data-nav data-key="bar-back"><i class="key">${ICON.back}</i>Back</button>
    </footer>`;
  // the bar along the bottom: the remote's buttons, and reachable themselves (a game controller has no Menu button)
  const bar = k => app.querySelector(`[data-key="${k}"]`);
  bar('bar-open').onclick = () => { const id = chosenId(); if (id) choose(id); else openAdd(); };
  bar('bar-options').onclick = () => { const id = chosenId(); if (id) openOptions(id); };
  bar('bar-back').onclick = back;
  const ver = app.querySelector('[data-key="version"]'); if (ver) ver.onclick = openVersions;
  for (const el of app.querySelectorAll('.card[data-id]')) {
    el.onclick = () => choose(el.dataset.id);
    el.oncontextmenu = e => { e.preventDefault(); openOptions(el.dataset.id); };   // long press on phones
  }
  app.querySelector('.card.add').onclick = openAdd;
}

/* ---- dialogs */
function renderLayer() {
  const sc = S.screen;
  if (!sc) { layer.innerHTML = ''; delete layer.dataset.shown; return; }
  drawLayer(sc);
  // the entrance animation only when a dialog opens, not each time its contents change
  const again = layer.dataset.shown === sc.type;
  layer.dataset.shown = sc.type;
  const screen = layer.querySelector('.screen'); if (screen && again) screen.classList.add('still');
}
function drawLayer(sc) {
  if (sc.type === 'add') {
    const add = S.add || {};
    layer.innerHTML = `<div class="screen" role="dialog" aria-modal="true" aria-labelledby="add-title"><form class="sheet" novalidate>
      <h2 id="add-title">Add an arcade</h2>
      <p class="sub">For an arcade that doesn’t show up by itself. Its address is under Web Panel: in the RetroPie menu, or in Ports on Batocera.</p>
      <div class="fields">
        <div class="field"><label for="host">Address</label>
          <input id="host" data-nav data-key="host" inputmode="url" autocomplete="off" autocapitalize="off" spellcheck="false"
            placeholder="192.168.1.20" value="${esc(sc.host || '')}" aria-describedby="host-help"></div>
        <div class="field"><label for="port">Port</label>
          <input id="port" data-nav data-key="port" inputmode="numeric" autocomplete="off" value="${esc(sc.port || '80')}"></div>
      </div>
      <p class="help" id="host-help">A name like <b>arcade.local</b> works too.</p>
      ${add.error ? `<div class="error" role="alert">${ICON.alert}<span>${esc(add.error)}</span></div>` : ''}
      <div class="buttons">
        <button type="button" class="btn" data-nav data-key="add-cancel">Cancel</button>
        <button type="submit" class="btn primary" data-nav data-key="add-ok"${add.busy ? ' aria-disabled="true"' : ''}>${add.busy ? '<i class="spin"></i>Checking…' : 'Add arcade'}</button>
      </div></form></div>`;
    const form = layer.querySelector('form');
    form.onsubmit = e => { e.preventDefault(); submitAdd(); };
    layer.querySelector('[data-key="add-cancel"]').onclick = closeLayer;
    return;
  }
  if (sc.id && byId(sc.id)) document.body.style.setProperty('--glow', byId(sc.id).accent);   // the arcade's colour
  if (sc.type === 'options') {
    const a = byId(sc.id); if (!a) { closeLayer(); return; }
    layer.innerHTML = `<div class="screen" role="dialog" aria-modal="true" aria-labelledby="opt-title"><div class="sheet">
      ${sc.confirm ? `
        <h2 id="opt-title">Forget ${esc(a.name)}?</h2>
        <p class="sub">${a.paired ? 'This device stops being paired. To use the arcade again, you pair it again with a new code.' : 'It disappears from this list until it shows up on the network again.'}</p>
        <div class="buttons"><button class="btn" data-nav data-key="opt-no">Keep</button>
          <button class="btn primary" data-nav data-key="opt-yes">Forget</button></div>` : `
        <h2 id="opt-title">${esc(a.name)}</h2>
        <p class="sub">${esc(where(a))} · ${a.paired ? 'paired with this device' : a.pairing === false ? 'signs in with an account' : 'not paired yet'}</p>
        <div class="menu">
          <button class="btn" data-nav data-key="opt-open">${ICON.play}${a.paired || a.pairing === false ? 'Open' : 'Pair and open'}</button>
          ${a.paired ? `<button class="btn" data-nav data-key="opt-pair">${ICON.key}Pair again</button>` : ''}
          <button class="btn danger" data-nav data-key="opt-forget">${ICON.trash}Forget this arcade</button>
        </div>`}</div></div>`;
    const on = (k, f) => { const el = layer.querySelector(`[data-key="${k}"]`); if (el) el.onclick = f; };
    on('opt-open', () => { closeLayer(); choose(a.id); });
    on('opt-pair', () => startPairing(a.id));
    on('opt-forget', () => { sc.confirm = true; renderLayer(); focusKey('opt-no'); });
    on('opt-no', () => { sc.confirm = false; renderLayer(); focusKey('opt-forget'); });
    on('opt-yes', () => { S.focus = 'add'; closeLayer(); bridge.forget(a.id); });
    return;
  }
  if (sc.type === 'unreachable') {
    const a = byId(sc.id); if (!a) { closeLayer(); return; }
    layer.innerHTML = `<div class="screen" role="dialog" aria-modal="true" aria-labelledby="un-title"><div class="sheet">
      <h2 id="un-title">Can’t reach ${esc(a.name)}</h2>
      <p class="sub">It was last seen ${esc(ago(a.lastSeen))} at ${esc(where(a))}. Is it switched on and on this network?</p>
      <div class="buttons"><button class="btn" data-nav data-key="un-close">Close</button>
        <button class="btn primary" data-nav data-key="un-retry">${ICON.refresh}Try again</button></div></div></div>`;
    layer.querySelector('[data-key="un-close"]').onclick = closeLayer;
    layer.querySelector('[data-key="un-retry"]').onclick = () => { closeLayer(); bridge.open(a.id); };
    return;
  }
  if (sc.type === 'versions') {
    const v = S.versions || {}, list = versionList();
    layer.innerHTML = `<div class="screen" role="dialog" aria-modal="true" aria-labelledby="ver-title"><div class="sheet vers">
      <h2 id="ver-title">RetroPie-Web app</h2>
      <p class="sub">Version ${esc(S.version)} is installed.${S.update ? ` Version ${esc(S.update.version)} is out.` : ''}</p>
      <div class="vers-body">
        <div class="vers-list" role="listbox" aria-label="Versions">${
          !list.length || (v.status !== 'ok' && list.length < 2)
            ? `<p class="vers-msg">${v.status === 'error' ? esc(v.error) : 'Loading the versions…'}</p>` : ''}${
          list.length > 1 || v.status === 'ok' ? list.map(x => `<button class="vrow${x.version === sc.sel ? ' sel' : ''}" role="option"
              data-nav data-key="v:${esc(x.version)}" data-v="${esc(x.version)}"><span class="vnum">${esc(x.version)}</span>
              <span class="vdate">${esc(day(x.date))}</span>${tagOf(x)}</button>`).join('') : ''}</div>
        <div class="vers-detail" id="vers-detail">${detail(sc)}</div>
      </div>
      <div class="buttons">${v.status === 'error' ? `<button type="button" class="btn" data-nav data-key="vers-retry">${ICON.refresh}Try again</button>` : ''}
        <button type="button" class="btn" data-nav data-key="vers-close">Close</button></div>
    </div></div>`;
    wireVersions(sc);
    return;
  }
  if (sc.type === 'pair') {
    const a = byId(sc.id), p = S.pairing;
    if (!a || !p) { closeLayer(); return; }
    document.body.style.setProperty('--glow', a.accent);
    const digits = String(p.pin || '').split('').map(d => `<span>${esc(d)}</span>`).join('');
    let body;
    if (p.status === 'paired') {
      body = `<div class="done">${ICON.check}<span>Paired. Opening ${esc(a.name)}…</span></div>`;
    } else if (p.status === 'refused' || p.status === 'error') {
      const why = p.status === 'refused' ? 'An administrator turned this device down. Ask them, then try again.' : p.error || 'Pairing didn’t work. Try again.';
      body = `<div class="error" role="alert" style="margin:1.4rem 0 0">${ICON.alert}<span>${esc(why)}</span></div>
        <div class="buttons"><button class="btn" data-nav data-key="pair-cancel">Cancel</button>
          <button class="btn primary" data-nav data-key="pair-again">${ICON.refresh}Try again</button></div>`;
    } else {
      const expired = p.status === 'expired';
      body = `<div class="pin${expired ? ' expired' : ''}" aria-label="Pairing code ${esc(String(p.pin).split('').join(' '))}">${digits}</div>
        ${expired ? '<div class="timer">This code has expired.</div>' : '<div class="timer"><span id="left"></span><span class="bar"><i id="bar"></i></span></div>'}
        <div class="buttons"><button class="btn" data-nav data-key="pair-cancel">Cancel</button>
          ${expired ? `<button class="btn primary" data-nav data-key="pair-again">${ICON.refresh}New code</button>` : ''}</div>`;
    }
    layer.innerHTML = `<div class="screen" role="dialog" aria-modal="true" aria-labelledby="pair-title"><div class="pair">
      ${card(a, 'tabindex="-1" aria-hidden="true"')}
      <div><h2 id="pair-title">Pair with ${esc(a.name)}</h2>
        <p class="sub">On a phone or computer, open <b>${esc(where(a))}</b>, sign in as an administrator, and enter this code under <b>Admin Panel › Devices</b>.</p>
        ${body}</div></div></div>`;
    const cancel = layer.querySelector('[data-key="pair-cancel"]'), again = layer.querySelector('[data-key="pair-again"]');
    if (cancel) cancel.onclick = () => { bridge.cancelPairing(); closeLayer(); };
    if (again) again.onclick = () => bridge.pair(a.id);
    tick();
  }
}
function tick() {                         // the pairing code's countdown
  const p = S.pairing, left = document.getElementById('left'), bar = document.getElementById('bar');
  if (!p || !left || p.status !== 'waiting') return;
  const s = Math.max(0, Math.round((p.expires - Date.now()) / 1000));
  left.textContent = `Expires in ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  bar.style.transform = `scaleX(${Math.min(1, s / (p.total || 300))})`;
}
setInterval(tick, 1000);

/* ---- actions */
function choose(id) {
  const a = byId(id); if (!a) return;
  S.focus = 'arcade:' + id;
  if (a.online === false) { S.screen = { type: 'unreachable', id }; renderLayer(); focusKey('un-retry'); return; }
  if (!a.paired && a.pairing !== false) { startPairing(id); return; }
  bridge.open(id);
}
function startPairing(id) {
  S.screen = { type: 'pair', id }; S.pairing = null;
  bridge.pair(id);                        // the app answers with update({pairing})
}
/* ---- the app's versions: the button at the top right, and the dialog it opens (every version the releases carry,
   to read what changed and go to any of them: newer, or older with the same first number) */
const cmp = (a, b) => { const x = String(a).split('.').map(Number), y = String(b).split('.').map(Number);
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) - (y[i] || 0); return 0; };
const day = iso => iso ? new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '';
function versionList() {             // newest first, the installed one always in it (a build that isn't a release, too)
  const list = ((S.versions && S.versions.list) || []).slice();
  if (S.version && !list.some(x => x.version === S.version)) list.push({ version: S.version, date: '', notes: '', allowed: true, local: true });
  return list.sort((a, b) => cmp(b.version, a.version));
}
function tagOf(x) {
  if (x.version === S.version) return '<span class="vtag on">Installed</span>';
  if (!x.allowed) return '<span class="vtag no">Can’t go back</span>';
  return cmp(x.version, S.version) > 0 ? '<span class="vtag new">Newer</span>' : '<span class="vtag">Older</span>';
}
// under the download's bar: "Downloading… 45 %" on the left, "61 KB/s · about 9 s left" on the right (once known)
const percent = j => `Downloading… ${Math.round((j.progress || 0) * 100)} %`;
function rate(j) {
  const parts = [];
  if (j.speed > 0) parts.push(j.speed >= 1e6 ? `${(j.speed / 1e6).toFixed(1)} MB/s` : `${Math.max(1, Math.round(j.speed / 1e3))} KB/s`);
  if (j.left >= 0 && j.progress < 1) parts.push(j.left < 60 ? `about ${Math.max(1, j.left)} s left` : `about ${Math.round(j.left / 60)} min left`);
  return parts.join(' · ');
}
// the version under the ring (or chosen): its date, changes, and what can be done with it
function detail(sc) {
  const x = versionList().find(y => y.version === sc.sel);
  if (!x) return '';
  const j = S.job && S.job.version === x.version ? S.job : null, newer = cmp(x.version, S.version) > 0;
  const go = label => `<button type="button" class="btn primary" data-nav data-key="vers-go">${newer ? ICON.download : ICON.back}${label}</button>`;
  const fail = text => `<div class="error" role="alert">${ICON.alert}<span>${text}</span></div>`;
  let act;
  if (sc.confirm === x.version) {
    act = `<p class="vq">${newer ? `Update to ${esc(x.version)}?` : `Go back to ${esc(x.version)}? You give up ${esc(S.version)}.`}
        Your arcades and pairings stay.</p>
      <div class="buttons"><button type="button" class="btn" data-nav data-key="vers-no">Cancel</button>
        <button type="button" class="btn primary" data-nav data-key="vers-yes">${newer ? ICON.download + 'Update' : ICON.back + 'Go back'}</button></div>`;
  } else if (j && j.status === 'downloading') {
    act = `<div class="vline"><div class="dl"><span class="bar"><i id="dl-bar" style="transform:scaleX(${(j.progress || 0).toFixed(3)})"></i></span>
        <div class="dl-meta"><span id="dl-pct">${percent(j)}</span><span id="dl-rate">${rate(j)}</span></div></div>
      <button type="button" class="btn" data-nav data-key="vers-stop">Cancel</button></div>`;
  } else if (j && j.status === 'installing') {
    act = `<div class="done">${ICON.check}<span>Downloaded. In Android’s window, choose Update, then Open once it’s installed.</span></div>`;
  } else if (j && j.status === 'permission') {    // the message next to the button, or under it when it doesn't fit there
    act = `<div class="vline">${go('Try again')}${fail('Android first needs your OK: in the settings that opened, switch <b>RetroPie-Web</b> on, come back, and choose Try again.')}</div>`;
  } else if (j && j.status === 'error') {
    act = `<div class="vline">${go('Try again')}${fail(esc(j.error || 'That didn’t work.'))}</div>`;
  } else if (x.version === S.version) {
    act = '<p class="vq dim">This version is installed.</p>';
  } else if (!x.allowed) {
    act = `<p class="vq dim">You can’t go back to this one: version ${esc(String(S.version).split('.')[0])}.0.0 changed how the app keeps its data, so Android doesn’t install older versions over it.</p>`;
  } else {
    act = go(newer ? `Update to ${esc(x.version)}` : `Go back to ${esc(x.version)}`);
  }
  const listed = S.versions && S.versions.status === 'ok';
  const notes = x.notes ? esc(x.notes) : !listed ? '' : x.local ? 'This build isn’t a published version.' : 'This release lists no changes to the app.';
  return `<div class="vhead"><h3>Version ${esc(x.version)}</h3>${x.date ? `<span class="vwhen">${esc(day(x.date))}</span>` : ''}</div>
    ${notes ? `<div class="notes" data-key="v-notes"><div class="notes-in">${notes}</div></div>` : ''}
    <div class="vact">${act}</div>`;
}
function drawDetail(sc) {
  const d = layer.querySelector('#vers-detail');
  if (d) { d.innerHTML = detail(sc); wireDetail(sc); }
}
function ask(sc) {                         // the version chosen: confirm first
  const x = versionList().find(y => y.version === sc.sel);
  if (!x || x.version === S.version || !x.allowed || (S.job && (S.job.status === 'downloading' || S.job.status === 'installing'))) return;
  sc.confirm = x.version;
  drawDetail(sc);
  focusKey('vers-yes');
}
// the details follow the ring down the list (called from mark(): no focus events reach a page in a background window)
function selectRow(b) {
  const sc = S.screen, list = b.closest('.vers-list');
  if (list) {                    // the row under the ring stays clear of the list's fading edges, ring and all
    const room = parseFloat(getComputedStyle(document.documentElement).fontSize) * 1.9;
    const l = list.getBoundingClientRect(), r = b.getBoundingClientRect();
    if (r.top - l.top < room && list.scrollTop > 0) list.scrollTop -= room - (r.top - l.top);
    else if (l.bottom - r.bottom < room) list.scrollTop += room - (l.bottom - r.bottom);
    edges(list);
  }
  if (!sc || sc.type !== 'versions' || sc.sel === b.dataset.v) return;
  sc.sel = b.dataset.v; sc.confirm = null;
  layer.querySelectorAll('.vrow.sel').forEach(r => r.classList.remove('sel'));
  b.classList.add('sel');
  drawDetail(sc);
}
// the list's edges fade where it goes on beyond them
function edges(list) {
  list.classList.toggle('more-up', list.scrollTop > 2);
  list.classList.toggle('more-down', list.scrollTop + list.clientHeight < list.scrollHeight - 2);
}
function wireVersions(sc) {
  const list = layer.querySelector('.vers-list');
  if (list) { list.addEventListener('scroll', () => edges(list)); requestAnimationFrame(() => edges(list)); }
  layer.querySelectorAll('.vrow').forEach(b => {
    b.addEventListener('focus', () => selectRow(b));
    b.onclick = () => { sc.sel = b.dataset.v; ask(sc); };
  });
  const q = k => layer.querySelector(`[data-key="${k}"]`);
  q('vers-close').onclick = closeLayer;
  if (q('vers-retry')) q('vers-retry').onclick = () => bridge.versions();
  wireDetail(sc);
}
function wireDetail(sc) {
  const q = k => layer.querySelector(`[data-key="${k}"]`);
  if (q('vers-go')) q('vers-go').onclick = () => ask(sc);
  if (q('vers-yes')) q('vers-yes').onclick = () => { const v = sc.confirm; sc.confirm = null; bridge.install(v); };
  if (q('vers-no')) q('vers-no').onclick = () => { sc.confirm = null; drawDetail(sc); focusKey('v:' + sc.sel); };
  if (q('vers-stop')) q('vers-stop').onclick = () => bridge.cancelInstall();
  // changes longer than their box: the box takes the ring, Up/Down scroll it (move), its edges fade where it goes on
  const box = q('v-notes'), text = box && box.firstElementChild;
  if (text) {
    text.addEventListener('scroll', () => edges(text));
    requestAnimationFrame(() => {
      const more = text.scrollHeight > text.clientHeight + 2;
      if (more) { box.setAttribute('data-nav', ''); box.tabIndex = 0; } else { box.removeAttribute('data-nav'); box.removeAttribute('tabindex'); }
      edges(text);
    });
  }
}
function openVersions() {
  S.screen = { type: 'versions', sel: S.update ? S.update.version : S.version, confirm: null };
  renderLayer();
  focusKey(layer.querySelector(`[data-key="v:${S.screen.sel}"]`) ? 'v:' + S.screen.sel : 'vers-close');
  bridge.versions();
}
function openAdd() { S.focus = 'add'; S.add = null; S.screen = { type: 'add' }; renderLayer(); focusKey('host'); }
function openOptions(id) { if (!byId(id)) return; S.focus = 'arcade:' + id; S.screen = { type: 'options', id }; renderLayer(); focusKey('opt-open'); }
function submitAdd() {
  if (S.add && S.add.busy) return;                  // still checking the last one
  const host = layer.querySelector('#host').value.trim(), port = layer.querySelector('#port').value.trim() || '80';
  S.screen.host = host; S.screen.port = port;
  if (!host) { S.add = { error: 'Enter the arcade’s address.' }; renderLayer(); focusKey('host'); return; }
  if (!/^\d{1,5}$/.test(port) || +port < 1 || +port > 65535) { S.add = { error: 'The port is a number from 1 to 65535 (usually 80).' }; renderLayer(); focusKey('port'); return; }
  S.add = { busy: true }; renderLayer(); focusKey('add-ok');
  bridge.add(host, +port);
}
function closeLayer() {
  if (S.screen && S.screen.type === 'pair') bridge.cancelPairing();    // the arcade stops waiting for the code
  if (S.screen && S.screen.type === 'versions') bridge.cancelInstall();  // a download stops; a finished one is forgotten
  S.screen = null; S.add = null; renderLayer(); restoreFocus();
}

/* ---- focus and the remote: arrows move to the nearest item in that direction */
const items = () => [...(layer.querySelector('.screen') || app).querySelectorAll('[data-nav]')].filter(el => !el.disabled && el.offsetParent);
function focusKey(key) { const el = items().find(e => e.dataset.key === key) || items()[0]; if (el) { el.focus({ preventScroll: true }); mark(el); } reveal(el); }
function restoreFocus() { focusKey(S.focus || firstKey()); }
function reveal(el) { if (el) el.scrollIntoView({ block: 'nearest', inline: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); }
function move(dir) {
  const all = items(), cur = document.activeElement;
  if (!all.includes(cur)) { restoreFocus(); return; }
  if (!S.screen && dir === 'down' && cur.closest('.row')) { focusKey('bar-open'); return; }       // into the bar
  if (!S.screen && dir === 'up' && cur.closest('.hints')) { restoreFocus(); return; }             // back to the arcade
  if (!S.screen && dir === 'down' && cur.closest('header')) {                                     // back to the card you were on
    const key = all.some(e => e.dataset.key === S.focus && e.closest('.row')) ? S.focus : firstKey();
    if (all.some(e => e.dataset.key === key)) { focusKey(key); return; }
  }
  if ((dir === 'up' || dir === 'down') && cur.classList.contains('notes')) {                      // scroll the changes first
    const t = cur.firstElementChild, end = t.scrollHeight - t.clientHeight;
    if (dir === 'down' ? t.scrollTop < end - 1 : t.scrollTop > 1) {
      t.scrollBy({ top: (dir === 'down' ? 1 : -1) * t.clientHeight * .7, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
      return;
    }
  }
  const a = cur.getBoundingClientRect(), ax = a.left + a.width / 2, ay = a.top + a.height / 2;
  let best = null, score = Infinity;
  for (const el of all) {
    if (el === cur) continue;
    const b = el.getBoundingClientRect(), dx = b.left + b.width / 2 - ax, dy = b.top + b.height / 2 - ay;
    const main = { left: -dx, right: dx, up: -dy, down: dy }[dir], side = dir === 'left' || dir === 'right' ? Math.abs(dy) : Math.abs(dx);
    if (main <= 4) continue;
    const s = main + side * 2.5;
    if (s < score) { score = s; best = el; }
  }
  if (best) { best.focus({ preventScroll: true }); mark(best); reveal(best); }
}
function back() {
  if (S.screen) {
    const sc = S.screen;
    if (sc.type === 'options' && sc.confirm) { sc.confirm = false; renderLayer(); focusKey('opt-forget'); }
    else if (sc.type === 'versions' && sc.confirm) { sc.confirm = null; drawDetail(sc); focusKey('v:' + sc.sel); }
    else closeLayer();
    return;
  }
  bridge.exit();
}
// The focused item also gets the class "focus": the look stays even when the window itself is not in focus.
// Not after a touch (a phone): there the ring would only linger.
let touched = false;
addEventListener('pointerdown', e => { touched = e.pointerType !== 'mouse'; }, true);
addEventListener('keydown', () => { touched = false; }, true);
function mark(target) {                   // (also called directly: no focus events reach a page in a background window)
  document.querySelectorAll('.focus').forEach(el => el.classList.remove('focus'));
  if (!target || !target.matches) return;
  if (!touched && target.matches('[data-nav]')) target.classList.add('focus');
  if (target.classList.contains('vrow')) selectRow(target);
  const inBar = !!target.closest('.hints');
  // the other cards step back while one is chosen: on the row, or from the bar along the bottom
  const row = app.querySelector('.row'); if (row) row.classList.toggle('dim', !touched && (!!target.closest('.row') || inBar));
  const el = target.closest('.card[data-id]');
  if (el && !S.screen) { S.focus = el.dataset.key; document.body.style.setProperty('--glow', byId(el.dataset.id)?.accent || '#e2483d'); }
  if (target.dataset.key === 'add' && !S.screen) S.focus = 'add';
  // in the bar: the card it acts on stays forward (chosen, not in focus); Options only for an arcade
  app.querySelectorAll('.current').forEach(c => c.classList.remove('current'));
  if (inBar) { const c = app.querySelector(`[data-key="${S.focus}"]`); if (c) c.classList.add('current'); }
  const opt = app.querySelector('[data-key="bar-options"]');
  if (opt) opt.disabled = !(S.focus && S.focus.startsWith('arcade:'));
}
document.addEventListener('focusin', e => mark(e.target));
document.addEventListener('keydown', e => {
  const input = e.target.tagName === 'INPUT', dirs = { ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right' };
  if (dirs[e.key]) {
    if (input && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) return;     // move the caret
    e.preventDefault(); S.moved = true; move(dirs[e.key]);
  } else if (e.key === 'Escape' || e.key === 'GoBack' || e.key === 'BrowserBack' || (e.key === 'Backspace' && !input)) {
    e.preventDefault(); back();
  } else if (e.key === 'ContextMenu' || (e.key === 'm' && !input)) {
    const id = chosenId();                       // the card in focus, or the one the bar acts on
    if (id && !S.screen) { e.preventDefault(); openOptions(id); }
  }
});

/* ---- the app's side */
window.Start = {
  // the app: pair with this arcade now (it no longer knows this device's key)
  pair(id) { if (byId(id)) { S.focus = 'arcade:' + id; startPairing(id); } },
  update(st) {
    if (typeof st === 'string') st = JSON.parse(st);
    if ('arcades' in st) S.arcades = st.arcades || [];
    if ('searching' in st) S.searching = !!st.searching;
    if ('last' in st) S.last = st.last;
    if ('version' in st) S.version = st.version;
    if ('update' in st) S.update = st.update;
    const wasJob = S.job, wasVersions = JSON.stringify(S.versions);
    if ('job' in st) S.job = st.job;
    if ('versions' in st) S.versions = st.versions;
    const sc = S.screen;
    if (sc && sc.type === 'versions' && homeKey() === shownKey) {
      const j = S.job, had = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.key : null;
      if (JSON.stringify(S.versions) !== wasVersions) {          // the list arrived (or failed): the dialog anew
        renderLayer();
        focusKey(had && had !== 'vers-close' && layer.querySelector(`[data-key="${had}"]`) ? had : 'v:' + sc.sel);
        return;
      }
      if (j && wasJob && j.version === wasJob.version && j.status === 'downloading' && wasJob.status === 'downloading') {
        // the download's progress: only the numbers and the bar change (drawing anew would flash the buttons)
        const pct = layer.querySelector('#dl-pct'), bar = layer.querySelector('#dl-bar'), rt = layer.querySelector('#dl-rate');
        if (pct) { pct.textContent = percent(j); rt.textContent = rate(j); bar.style.transform = `scaleX(${(j.progress || 0).toFixed(3)})`; }
        return;
      }
      if (JSON.stringify(j) !== JSON.stringify(wasJob)) {
        if (j) sc.sel = j.version;
        drawDetail(sc);
        layer.querySelectorAll('.vrow').forEach(r => r.classList.toggle('sel', r.dataset.v === sc.sel));
        focusKey(j && j.status === 'downloading' ? 'vers-stop' : j && layer.querySelector('[data-key="vers-go"]') ? 'vers-go'
          : had && layer.querySelector(`[data-key="${had}"]`) ? had : 'v:' + sc.sel);
      }
      return;
    }
    const typing = S.screen && S.screen.type === 'add' && layer.contains(document.activeElement) && document.activeElement.tagName === 'INPUT';
    if ('add' in st && S.screen && S.screen.type === 'add') {
      S.add = st.add;
      if (st.add && st.add.ok) {                     // added: pair with it, or back to the list with it in focus
        const a = byId(st.add.id); S.focus = 'arcade:' + st.add.id; S.screen = null; S.add = null;
        if (a && !a.paired && a.online) { renderHome(); startPairing(a.id); return; }
      }
    }
    if ('pairing' in st) {
      S.pairing = st.pairing;
      if (st.pairing && st.pairing.status === 'paired') {
        const a = byId(st.pairing.id); if (a) a.paired = true;
      }
    }
    // nothing that shows has changed (the regular check of the arcades): leave the screen as it is
    if (homeKey() === shownKey && !('add' in st) && !('pairing' in st)) return;
    const had = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.key : null;
    renderHome();
    // a dialog is drawn again when the update is about it; other updates wait while someone types in it
    if (typing && !('add' in st) && !('pairing' in st)) return;
    if (typing) { S.screen.host = layer.querySelector('#host').value; S.screen.port = layer.querySelector('#port').value; }
    renderLayer();
    focusKey(S.screen ? had : S.moved ? (had || S.focus) : firstKey());
  },
  // OK held down (the app's long press): on an arcade, its options. True when it did something; otherwise the app
  // gives the page a plain OK.
  hold() {
    const el = document.activeElement && document.activeElement.closest('.card[data-id]');
    if (!el || S.screen) return false;
    openOptions(el.dataset.id);
    return true;
  },
  key(k) {
    if (k === 'ok') document.activeElement && document.activeElement.click();
    else if (k === 'menu') document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ContextMenu' }));
    else { S.moved = true; move(k); }
  },
  back,
};

// in the app: the arcades it already knows, before the first draw (so no empty list shows for a moment)
if (inApp && window.ArcadeApp.state) {
  try {
    const st = JSON.parse(window.ArcadeApp.state());
    if (st.arcades) S.arcades = st.arcades;
    if ('searching' in st) S.searching = !!st.searching;
    if ('last' in st) S.last = st.last;
  } catch (e) { /* the regular update fills it in */ }
}
renderHome();
restoreFocus();
if (!inApp) {                                   // a browser: the preview
  const s = document.createElement('script'); s.src = 'preview.js'; document.body.appendChild(s);
}
