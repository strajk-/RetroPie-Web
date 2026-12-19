'use strict';
/* Preview of the start page in a browser, without the app: made-up arcades that turn up one by one, a stand-in
   for the app's side (window.ArcadeApp), and buttons to jump to each state. Not loaded inside the app. */
(() => {
  const pixelLogo = (fill, rows) => 'data:image/svg+xml,' + encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${rows[0].length} ${rows.length}" shape-rendering="crispEdges">` +
    rows.map((r, y) => [...r].map((c, x) => c === '#' ? `<rect x="${x}" y="${y}" width="1" height="1" fill="${fill}"/>` : '').join('')).join('') + '</svg>');
  // the made-up arcades' logos: plain pixel shapes of our own (a rocket and a star)
  const rocket = pixelLogo('#ffffff', ['....#....', '...###...', '...###...', '..#####..', '..##.##..', '..#####..', '.#######.', '##.###.##', '#..#.#..#', '...#.#...']);
  const star = pixelLogo('#ffffff', ['....#....', '....#....', '...###...', '#########', '.#######.', '..#####..', '..##.##..', '.##...##.', '.#.....#.']);
  const now = Date.now();
  const ALL = [
    { id: 'a1', name: 'Arcade', accent: '#e2483d', logo: null, host: '192.168.1.20', port: 80, online: true, paired: true, lastSeen: now },
    { id: 'a2', name: 'Living Room', accent: '#3b82f6', logo: rocket, host: 'living-room.local', port: 80, online: true, paired: true, lastSeen: now },
    { id: 'a3', name: 'Garage Cabinet', accent: '#22c55e', logo: null, host: '192.168.1.42', port: 8080, online: true, paired: false, lastSeen: now },
    { id: 'a4', name: 'Kids’ Room', accent: '#f59e0b', logo: star, host: '192.168.1.57', port: 80, online: false, paired: true, lastSeen: now - 3 * 3600e3 },
  ];
  const copy = list => list.map(a => ({ ...a }));
  const VERSIONS = [
    { version: '1.2.0', date: '2026-12-12T12:00:00Z', allowed: true, notes: '• Pick any version of the app from the list\n• Download speed and time left while updating\n• Fixed: the ring sometimes stayed on the wrong card\n• Fixed: the keyboard covered the Add dialog\n• Clearer pairing codes on small TVs\n• Faster start on older TVs' },
    { version: '1.1.0', date: '2026-12-05T12:00:00Z', allowed: true, notes: '• Updates of the app from its start page' },
    { version: '1.0.1', date: '2026-11-28T12:00:00Z', allowed: true, notes: '• Fixed: pairing codes sometimes expired early' },
    { version: '1.0.0', date: '2026-11-21T12:00:00Z', allowed: true, notes: '• The first version' },
    { version: '0.9.0', date: '2026-11-14T12:00:00Z', allowed: false, notes: '• A test version from before 1.0.0' },
  ];
  let arcades = [], timers = [];
  const later = (ms, f) => timers.push(setTimeout(f, ms));
  const clear = () => { timers.forEach(clearTimeout); timers = []; };
  const pin = () => String(1000 + Math.floor(Math.random() * 9000));

  function search() {                    // the arcades turn up one by one, as on a real network
    clear(); arcades = [];
    Start.update({ searching: true, arcades: [] });
    later(900, () => { arcades = copy(ALL.slice(0, 1)); Start.update({ arcades }); });
    later(1700, () => { arcades = copy(ALL.slice(0, 3)); Start.update({ arcades }); });
    later(3200, () => { arcades = copy(ALL); Start.update({ arcades, searching: false }); });
  }

  window.ArcadeApp = {
    open(id) {
      const a = arcades.find(x => x.id === id);
      toast(`The app would now open ${a ? a.name : id}'s panel.`);
    },
    add(host, port) {
      later(1100, () => {
        if (/^10\.0\.0\./.test(host) || host === 'nothing') {
          Start.update({ add: { error: `Nothing answered at ${host}${port !== 80 ? ':' + port : ''}. Check the address, and that the arcade is on and on this network.` } });
          return;
        }
        const a = { id: 'm' + Date.now(), name: 'Arcade at ' + host, accent: '#a855f7', logo: null, host, port, online: true, paired: false, lastSeen: Date.now() };
        arcades.push(a);
        Start.update({ arcades: copy(arcades), add: { ok: true, id: a.id } });
      });
    },
    pair(id) {
      Start.update({ pairing: { id, pin: pin(), expires: Date.now() + 300e3, total: 300, status: 'waiting' } });
    },
    cancelPairing() {},
    forget(id) { arcades = arcades.filter(a => a.id !== id); Start.update({ arcades: copy(arcades) }); },
    // the app's versions: made-up releases; installing one downloads for a few seconds, then "Android" asks
    versions() { later(700, () => Start.update({ versions: { status: 'ok', error: null, list: VERSIONS } })); },
    install(v) {
      clear();
      let p = 0;
      const tick = () => {
        p = Math.min(1, p + 0.08);
        Start.update({ job: { version: v, status: p < 1 ? 'downloading' : 'installing', progress: p, speed: 61000, left: Math.round((1 - p) * 14) } });
        if (p < 1) later(400, tick);
      };
      tick();
    },
    cancelInstall() { clear(); Start.update({ job: null }); },
    exit() { toast('The app would close now.'); },
  };

  function toast(text) {
    let t = document.getElementById('toast');
    if (!t) {
      t = document.createElement('div'); t.id = 'toast';
      t.style.cssText = 'position:fixed;left:50%;bottom:4.5rem;transform:translateX(-50%);z-index:30;padding:.7rem 1.1rem;border-radius:.7rem;background:#1d2129;border:1px solid #343b48;color:#e9ecf1;font-size:.85rem;box-shadow:0 1rem 2rem rgba(0,0,0,.5)';
      document.body.appendChild(t);
    }
    t.textContent = text; t.hidden = false; clearTimeout(t.timer); t.timer = setTimeout(() => { t.hidden = true; }, 2600);
  }

  // jump straight to a state
  const pairWith = (id, status, extra = {}) => {
    clear(); arcades = copy(ALL); Start.update({ arcades, searching: false, pairing: null });
    document.querySelector(`[data-key="arcade:${id}"]`).focus();
    const a = arcades.find(x => x.id === id);
    if (!a.paired || status) {
      Start.update({ pairing: null });
      document.querySelector(`[data-key="arcade:${id}"]`).click();
      if (status) Start.update({ pairing: { id, pin: '4827', expires: Date.now() + (status === 'waiting' ? 252e3 : 0), total: 300, status, ...extra } });
    }
  };
  const STATES = {
    'Search again': search,
    'All found': () => { clear(); arcades = copy(ALL); Start.update({ arcades, searching: false }); },
    'Nothing found': () => { clear(); arcades = []; Start.update({ arcades, searching: false }); },
    'Add arcade': () => { STATES['All found'](); document.querySelector('[data-key="add"]').click(); },
    'Pairing': () => pairWith('a3', 'waiting'),
    'Paired': () => pairWith('a3', 'paired'),
    'Code expired': () => pairWith('a3', 'expired'),
    'Turned down': () => pairWith('a3', 'refused'),
    'Options': () => { STATES['All found'](); const el = document.querySelector('[data-key="arcade:a2"]'); el.focus(); el.dispatchEvent(new KeyboardEvent('keydown', { key: 'ContextMenu', bubbles: true })); },
    'Offline': () => { STATES['All found'](); document.querySelector('[data-key="arcade:a4"]').click(); },
    'Versions': () => { clear(); arcades = copy(ALL); Start.update({ arcades, searching: false, version: '1.0.1', update: { version: '1.2.0' }, job: null, versions: { status: 'ok', error: null, list: VERSIONS } }); document.querySelector('[data-key="version"]').click(); },
    'Version: asks': () => { STATES['Versions'](); document.querySelector('[data-key="v:1.0.0"]').focus(); document.querySelector('[data-key="v:1.0.0"]').click(); },
    'Version: download': () => { STATES['Versions'](); Start.update({ job: { version: '1.2.0', status: 'downloading', progress: 0.42, speed: 61000, left: 9 } }); },
    'Version: Android asks': () => { STATES['Versions'](); Start.update({ job: { version: '1.2.0', status: 'installing', progress: 1 } }); },
    'Version: permission': () => { STATES['Versions'](); Start.update({ job: { version: '1.2.0', status: 'permission' } }); },
    'Version: failed': () => { STATES['Versions'](); Start.update({ job: { version: '1.2.0', status: 'error', error: 'The download didn’t work: the connection was reset. Check the network and try again.' } }); },
    'Version: not installed': () => { STATES['Versions'](); focusKey('v:1.0.0'); Start.update({ job: { version: '1.0.0', status: 'error', error: 'Version 1.0.0 wasn’t installed.' } }); },
    'Version: can’t go back': () => { STATES['Versions'](); focusKey('v:0.9.0'); },
    'Versions: loading': () => { clear(); arcades = copy(ALL); Start.update({ arcades, searching: false, version: '1.0.1', update: null, job: null, versions: { status: 'loading', list: [] } }); document.querySelector('[data-key="version"]').click(); clear(); },
    'Versions: no network': () => { STATES['Versions: loading'](); Start.update({ versions: { status: 'error', error: 'Couldn’t load the versions from GitHub. Check the network, then try again.', list: [] } }); },
  };
  const box = document.createElement('div');
  box.className = 'preview';
  box.innerHTML = '<b>Preview (not in the app)</b>' + Object.keys(STATES).map(k => `<button type="button" tabindex="-1">${k}</button>`).join('');
  box.querySelectorAll('button').forEach(b => { b.onmousedown = e => e.preventDefault(); b.onclick = () => STATES[b.textContent](); });
  document.body.appendChild(box);
  if (new URLSearchParams(location.search).has('clean')) box.remove();
  search();
})();
