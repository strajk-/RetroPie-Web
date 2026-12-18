'use strict';
/* Console controller drawings, shared by index.html (the web controller) and setup.html (cabinet controls).

   Every drawn button carries the RetroPad button it presses for that platform's emulator (data-b),
   taken from the emulators' own source: FBNeo (Neo Geo A/B/C/D = RetroPad B/A/Y/X), Genesis Plus GX
   (Mega Drive A/B/C = Y/B/A, X/Y/Z = L/X/R, Mode = Select; Master System 1/2 = B/A, Pause = Start),
   gambatte / mGBA / FCEUmm / Snes9x use the obvious buttons. Keyboard keys follow RetroArch's layout. */
// Keycap text for a RetroPad button. A page sets keycapDefault (the panel: the keyboard key) and sets
// keycapLabel only while drawing a picture with other labels.
let keycapLabel = null, keycapDefault = () => '';
function keycap(b, x, y, where) {                 // small badge with the keyboard key, placed around (x, y)
  const k = (keycapLabel || keycapDefault)(b); if (!k) return '';
  const w = k.length * 4.4 + 5, h = 10;
  const pos = { ne: [x, y - h / 2], n: [x - w / 2, y - h], s: [x - w / 2, y], e: [x, y - h / 2], w: [x - w, y - h / 2] }[where || 'ne'];
  return `<g class="kc2"><rect x="${pos[0]}" y="${pos[1]}" width="${w}" height="${h}" rx="2.5"/><text x="${pos[0] + w / 2}" y="${pos[1] + h / 2 + 0.3}">${k}</text></g>`;
}
// o.sym draws the label as a shape (PS_SYM) instead of text: the font's □ is much smaller than its △ ○ ✕, and
// fonts differ between devices. The text stays in data-label for the cabinet page's labels.
function rb(b, cx, cy, r, fill, label, o = {}) {   // round button
  const kp = { ne: [cx + r * 0.55, cy - r * 0.85], n: [cx, cy - r - 2], s: [cx, cy + r + 2], e: [cx + r + 2, cy], w: [cx - r - 2, cy] }[o.k || 'ne'];
  return `<g class="hit" data-b="${b}"${o.part ? ` data-part="${o.part}"` : ''}${o.sym ? ` data-label="${label}"` : ''}><title>${o.title || label || b}</title>` +
    `<circle class="face" cx="${cx}" cy="${cy}" r="${r}" fill="${fill}" stroke="${o.rim || 'rgba(0,0,0,.45)'}" stroke-width="1.5"/>` +
    (o.sym ? `<g class="sym" fill="none" stroke="${o.ink || '#fff'}" stroke-width="1.7">${o.sym(cx, cy)}</g>`
      : label ? `<text x="${cx}" y="${cy + 0.5}" font-size="${o.fs || Math.round(r * 0.95)}" fill="${o.ink || '#fff'}">${label}</text>` : '') +
    (o.cap ? `<text class="cap" x="${cx}" y="${cy + r + 8}" fill="${o.capInk || '#bbb'}">${o.cap}</text>` : '') +
    keycap(b, kp[0], kp[1], o.k || 'ne') + '</g>';
}
// The PlayStation's face button symbols, all the same size, centred on (x, y)
const PS_SYM = {
  triangle: (x, y) => `<path d="M${x},${y - 5.4} L${x + 5.6},${y + 4.2} H${x - 5.6} Z" stroke-linejoin="round"/>`,
  square: (x, y) => `<rect x="${x - 4.4}" y="${y - 4.4}" width="8.8" height="8.8" rx="0.4"/>`,
  circle: (x, y) => `<circle cx="${x}" cy="${y}" r="4.9"/>`,
  cross: (x, y) => `<path d="M${x - 4.4},${y - 4.4} L${x + 4.4},${y + 4.4} M${x + 4.4},${y - 4.4} L${x - 4.4},${y + 4.4}" stroke-linecap="round"/>`,
};
function pb(b, cx, cy, w, h, rot, fill, cap, o = {}) {   // pill button (select / start style), optionally slanted
  return `<g class="hit" data-b="${b}"><title>${o.title || cap || b}</title>` +
    `<rect class="face" x="${cx - w / 2}" y="${cy - h / 2}" width="${w}" height="${h}" rx="${h / 2}" fill="${fill}" stroke="${o.rim || 'rgba(0,0,0,.4)'}" stroke-width="1" transform="rotate(${rot} ${cx} ${cy})"/>` +
    (cap ? `<text class="cap" x="${cx + (o.capDx || 0)}" y="${cy + (o.capDy ?? (h / 2 + 8))}" fill="${o.capInk || '#bbb'}">${cap}</text>` : '') +
    keycap(b, ...({ n: [cx, cy - h / 2 - 3], s: [cx, cy + h / 2 + 13], e: [cx + w / 2 + 3, cy] }[o.k || 'n']), o.k || 'n') + '</g>';
}
function sb(b, x, y, w, h, fill, label, o = {}) {        // shoulder button
  return `<g class="hit" data-b="${b}" data-part="shoulder"><title>${o.title || label}</title>` +
    `<rect class="face" x="${x}" y="${y}" width="${w}" height="${h}" rx="${o.rx ?? 9}" fill="${fill}" stroke="rgba(0,0,0,.35)" stroke-width="1"/>` +
    `<text x="${x + w / 2}" y="${y + h / 2 + 0.5}" font-size="${o.fs || 10}" fill="${o.ink || '#333'}">${label}</text>` +
    keycap(b, x + w - 20, y + h / 2, 'e') + '</g>';
}
function cross(cx, cy, s, fill, arrow = 'rgba(255,255,255,.28)') {   // D-pad; each arm is its own button
  const h = s / 2, t = s * 0.22;
  const arm = (a, v, x, y, name, d) => `<g class="hit" data-a="${a}" data-v="${v}"><title>${name}</title>` +
    `<rect class="face" x="${x}" y="${y}" width="${s}" height="${s}" fill="${fill}"/><path d="${d}" fill="${arrow}"/></g>`;
  return `<rect x="${cx - h}" y="${cy - 1.5 * s}" width="${s}" height="${3 * s}" rx="3" fill="${fill}"/>` +
    `<rect x="${cx - 1.5 * s}" y="${cy - h}" width="${3 * s}" height="${s}" rx="3" fill="${fill}"/>` +
    arm('y', -1, cx - h, cy - 1.5 * s, 'Up', `M${cx},${cy - 1.3 * s} l${-t},${t * 1.3} h${2 * t}z`) +
    arm('y', 1, cx - h, cy + h, 'Down', `M${cx},${cy + 1.3 * s} l${-t},${-t * 1.3} h${2 * t}z`) +
    arm('x', -1, cx - 1.5 * s, cy - h, 'Left', `M${cx - 1.3 * s},${cy} l${t * 1.3},${-t} v${2 * t}z`) +
    arm('x', 1, cx + h, cy - h, 'Right', `M${cx + 1.3 * s},${cy} l${-t * 1.3},${-t} v${2 * t}z`) +
    `<circle cx="${cx}" cy="${cy}" r="${s * 0.28}" fill="rgba(0,0,0,.25)"/>`;
}
function stick(cx, cy, R, r0, ball) {             // arcade joystick: four clickable direction zones around the ball
  const p = (a, rad) => `${(cx + rad * Math.cos(a)).toFixed(1)},${(cy + rad * Math.sin(a)).toFixed(1)}`;
  const q = Math.PI / 4, mid = (R + r0) / 2;
  const zone = (a, v, a0, a1, name, glyph, ang) => `<g class="hit" data-a="${a}" data-v="${v}"><title>${name}</title>` +
    `<path class="face" d="M${p(a0, R)} A${R},${R} 0 0 1 ${p(a1, R)} L${p(a1, r0)} A${r0},${r0} 0 0 0 ${p(a0, r0)} Z" fill="#2c2c31" stroke="#121214" stroke-width="2"/>` +
    `<text x="${(cx + mid * Math.cos(ang)).toFixed(1)}" y="${(cy + mid * Math.sin(ang)).toFixed(1)}" font-size="9" fill="rgba(255,255,255,.35)">${glyph}</text></g>`;
  return zone('y', -1, -3 * q, -q, 'Up', '▲', -2 * q) + zone('x', 1, -q, q, 'Right', '▶', 0) +
    zone('y', 1, q, 3 * q, 'Down', '▼', 2 * q) + zone('x', -1, 3 * q, 5 * q, 'Left', '◀', 4 * q) +
    `<circle cx="${cx}" cy="${cy}" r="${r0 - 2}" fill="#1b1b1e"/><circle cx="${cx}" cy="${cy - 2}" r="${ball}" fill="#c9302c"/>` +
    `<circle cx="${cx - ball * 0.35}" cy="${cy - 2 - ball * 0.35}" r="${ball * 0.3}" fill="rgba(255,255,255,.35)"/>`;
}
// An analog stick a finger drags (data-s: 0 = left stick, 1 = right stick); its knob follows the finger, up to
// data-travel drawing units. A finger cannot press a drawn stick in, so L3 / R3 is a small button under it
// (o.press false: none, for sticks that cannot be pressed). Both are one piece on the phone (data-part stick).
function astick(s, cx, cy, R, kr, o = {}) {
  const b = s ? 'r3' : 'l3', label = s ? 'R3' : 'L3', side = s ? 'Right' : 'Left';
  return `<g class="astick" data-s="${s}" data-travel="${R - kr}"><title>${o.title || side + ' stick'}</title>` +
    `<circle class="well" cx="${cx}" cy="${cy}" r="${R}" fill="${o.well || '#2a2a30'}" stroke="rgba(0,0,0,.45)" stroke-width="1.5"/>` +
    `<g class="knob"><circle class="face" cx="${cx}" cy="${cy}" r="${kr}" fill="${o.knob || '#3c3c44'}" stroke="rgba(0,0,0,.5)" stroke-width="1.2"/>` +
    `<circle cx="${cx}" cy="${cy}" r="${(kr * 0.62).toFixed(1)}" fill="none" stroke="rgba(255,255,255,.14)" stroke-width="1.5"/></g></g>` +
    (o.press === false ? '' : `<g class="hit" data-b="${b}" data-part="stick"><title>${label} (${side.toLowerCase()} stick pressed in)</title>` +
      `<rect class="face" x="${cx - 10}" y="${cy + R + 3}" width="20" height="9" rx="4.5" fill="${o.btn || '#4a4a52'}" stroke="rgba(0,0,0,.4)" stroke-width="1"/>` +
      `<text x="${cx}" y="${cy + R + 7.8}" font-size="6.5" fill="#e4e4ea">${label}</text>` + keycap(b, cx + 11, cy + R + 7.5, 'e') + '</g>');
}
// A finger on a drawn stick (index.html, pad.html): at(x, y) gives where it points as RetroArch's -32767..32767 per
// axis (full tilt a little inside the rim, nothing near the middle) and moves the knob there; end() centres it.
function stickTouch(el) {
  const r = el.querySelector('.well').getBoundingClientRect(), knob = el.querySelector('.knob'), travel = +el.dataset.travel || 8;
  const cx = r.left + r.width / 2, cy = r.top + r.height / 2, rad = Math.max(8, r.width / 2 * 0.8);
  return {
    s: +el.dataset.s, last: null,
    at(x, y) {
      let dx = (x - cx) / rad, dy = (y - cy) / rad;
      const m = Math.hypot(dx, dy);
      if (m > 1) { dx /= m; dy /= m; }
      if (m < 0.12) dx = dy = 0;
      knob.setAttribute('transform', `translate(${(dx * travel).toFixed(1)} ${(dy * travel).toFixed(1)})`);
      return [Math.round(dx * 32767), Math.round(dy * 32767)];
    },
    end() { knob.removeAttribute('transform'); },
  };
}
// A gamepad's stick shown on a drawing (the Controls page): the knob where the stick is.
function showStick(el, x, y) {
  if (Math.hypot(x, y) < 0.12) x = y = 0;
  const t = +el.dataset.travel || 8;
  el.querySelector('.knob').setAttribute('transform', `translate(${(x * t).toFixed(1)} ${(y * t).toFixed(1)})`);
}
// Drawn buttons that press several RetroPad buttons at once. The DualShock's ANALOG button: PCSX ReARMed switches
// its DualShock between digital and analog mode on L1 + R1 + Select (its default "analog toggle" combination).
const PAD_MULTI = { analog: ['l', 'r', 'select'] };
function gbBody(fill, stroke) {                   // Game Boy shell, with its famous rounded bottom-right corner
  return `<path d="M24,4 H276 Q284,4 284,12 V158 Q284,211 232,211 H24 Q16,211 16,203 V12 Q16,4 24,4 Z" fill="${fill}" stroke="${stroke}" stroke-width="1.5"/>`;
}
function kb(b, cx, cy, w, h, fill, label, o = {}) {  // key or console switch: label inside, caption under it
  const body = `<rect class="face" x="${cx - w / 2}" y="${cy - h / 2}" width="${w}" height="${h}" rx="${Math.min(3, h / 3)}" fill="${fill}" stroke="${o.rim || 'rgba(0,0,0,.45)'}" stroke-width="1"/>` +
    (label ? `<text x="${cx}" y="${cy + 0.5}" font-size="${o.fs || 7}" fill="${o.ink || '#fff'}">${label}</text>` : '') +
    (o.cap ? `<text class="cap" x="${cx}" y="${cy + h / 2 + 7}" fill="${o.capInk || '#bbb'}">${o.cap}</text>` : '');
  if (!b) return body;                                   // a key on no RetroPad button: drawn, not pressable
  return `<g class="hit" data-b="${b}"><title>${o.title || o.cap || label || b}</title>${body}` +
    (o.k === false ? '' : keycap(b, cx, cy - h / 2 - 3, 'n')) + '</g>';
}
function arcadePanel(btn) {   // btn[i] = the RetroPad button that is arcade button i+1
  const at = [[140, 74], [176, 66], [212, 66], [140, 112], [176, 104], [212, 104]];
  const col = ['#d23a33', '#e9bd22', '#2fa24e', '#3a63d4', '#eceff3', '#25282e'];
  const ink = ['#fff', '#3d3000', '#fff', '#fff', '#222', '#fff'];
  return `<rect x="4" y="10" width="292" height="152" rx="16" fill="#18181c" stroke="#33333a" stroke-width="1.5"/>` +
    `<circle cx="62" cy="88" r="44" fill="#202025"/>` + stick(62, 88, 40, 16, 12) +
    at.map(([x, y], i) => rb(btn[i], x, y, 14, col[i], String(i + 1), { ink: ink[i], k: i < 3 ? 'n' : 's', title: 'Button ' + (i + 1) })).join('') +
    pb('select', 256, 58, 22, 9, 0, '#3a3a3f', 'COIN', { capInk: '#9b9ba3', title: 'Coin' }) +
    pb('start', 256, 114, 22, 9, 0, '#3a3a3f', 'START', { capInk: '#9b9ba3' });
}
function gbSpeaker(fill) {
  return [0, 1, 2, 3, 4, 5].map(i => `<rect x="${218 + i * 9}" y="150" width="4" height="40" rx="2" fill="${fill}" transform="rotate(-28 ${220 + i * 9} 170)"/>`).join('');
}

const LAYOUTS = {
  es: { vb: [300, 182], hint: 'A launch · B back · X random · Y favourite · START menu · SELECT options · L / R page',
    draw: () => `<rect x="6" y="22" width="288" height="152" rx="76" fill="#262b35" stroke="#343b48"/>` +
      cross(76, 98, 24, '#161920') +
      rb('x', 224, 70, 14, '#3a404b', 'X', { k: 'n' }) + rb('y', 196, 98, 14, '#3a404b', 'Y', { k: 'w' }) +
      rb('a', 252, 98, 14, '#3a404b', 'A', { k: 'e' }) + rb('b', 224, 126, 14, '#3a404b', 'B', { k: 's' }) +
      pb('select', 132, 136, 28, 10, -25, '#4a515e', 'SELECT', { capInk: '#9aa2b0', k: 's' }) + pb('start', 168, 136, 28, 10, -25, '#4a515e', 'START', { capInk: '#9aa2b0', k: 's' }) +
      sb('l', 22, 6, 76, 24, '#3a404b', 'L', { ink: '#e9ecf1' }) + sb('r', 202, 6, 76, 24, '#3a404b', 'R', { ink: '#e9ecf1' }) },   // shoulders last: on top of the body, fully visible

  snes: { vb: [300, 186], hint: '',
    draw: () => `<rect x="6" y="26" width="288" height="150" rx="75" fill="#cbcad2" stroke="#aeadb7" stroke-width="1.5"/>` +
      `<circle cx="76" cy="101" r="52" fill="#c3c2cb"/><circle cx="224" cy="101" r="52" fill="#b8b7c4"/>` +
      `<text class="logo" x="150" y="60" font-size="7.5" fill="#8a8994">SUPER NINTENDO</text>` +
      cross(76, 101, 24, '#2b2b31') +
      rb('x', 224, 71, 14, '#3a59cf', 'X', { k: 'n' }) + rb('y', 194, 101, 14, '#2a9b4b', 'Y', { k: 'w' }) +
      rb('a', 254, 101, 14, '#d6362f', 'A', { k: 'e' }) + rb('b', 224, 131, 14, '#e8bf24', 'B', { k: 's', ink: '#4a3b00' }) +
      pb('select', 131, 124, 28, 10, -28, '#7d7b86', 'SELECT', { capInk: '#76757f', k: 's' }) + pb('start', 169, 124, 28, 10, -28, '#7d7b86', 'START', { capInk: '#76757f', k: 's' }) +
      sb('l', 20, 8, 84, 26, '#a7a6b0', 'L') + sb('r', 196, 8, 84, 26, '#a7a6b0', 'R') },   // shoulders last: on top of the body, fully visible

  nes: { vb: [300, 150], hint: '',
    draw: () => `<rect x="6" y="10" width="288" height="130" rx="8" fill="#c6c6c9" stroke="#a9a9ad" stroke-width="1.5"/>` +
      `<rect x="16" y="26" width="268" height="102" rx="4" fill="#1d1d20"/>` +
      `<text class="logo" x="244" y="44" font-size="12" fill="#d22f2f" font-style="italic">Nintendo</text>` +
      cross(70, 86, 22, '#3b3b40') +
      `<rect x="112" y="78" width="76" height="30" rx="4" fill="#b8b8bc"/>` +
      `<text class="cap" x="131" y="68" fill="#d22f2f">SELECT</text><text class="cap" x="169" y="68" fill="#d22f2f">START</text>` +
      pb('select', 131, 93, 24, 9, 0, '#2a2a2d', '', { title: 'Select' }) + pb('start', 169, 93, 24, 9, 0, '#2a2a2d', '', { title: 'Start' }) +
      `<rect x="192" y="70" width="38" height="38" rx="4" fill="#b8b8bc"/><rect x="238" y="70" width="38" height="38" rx="4" fill="#b8b8bc"/>` +
      rb('b', 211, 89, 15, '#c8262d', '', { title: 'B' }) + rb('a', 257, 89, 15, '#c8262d', '', { title: 'A' }) +
      `<text class="cap" x="211" y="118" fill="#d22f2f">B</text><text class="cap" x="257" y="118" fill="#d22f2f">A</text>` },

  gb: { vb: [300, 215], hint: '',
    draw: () => gbBody('#c9c6c0', '#aaa7a1') +
      `<text class="logo" x="94" y="22" font-size="9.5" fill="#2e3170" font-style="italic">Nintendo GAME BOY™</text>` +
      cross(76, 84, 22, '#2b2b31') +
      rb('b', 196, 108, 17, '#8e1f4c', '', { cap: 'B', capInk: '#2e3170', title: 'B', k: 'w' }) +
      rb('a', 244, 82, 17, '#8e1f4c', '', { cap: 'A', capInk: '#2e3170', title: 'A', k: 'n' }) +
      pb('select', 118, 160, 28, 8, -28, '#8f8d96', 'SELECT', { capInk: '#2e3170', capDy: 14 }) +
      pb('start', 158, 160, 28, 8, -28, '#8f8d96', 'START', { capInk: '#2e3170', capDy: 14 }) + gbSpeaker('#a6a39d') },

  gbc: { vb: [300, 215], hint: '',
    draw: () => gbBody('#6b4aa1', '#563a8a') +
      `<text class="logo" x="100" y="22" font-size="9.5" fill="#efeaf9" font-style="italic">GAME BOY <tspan fill="#ff5a5f">C</tspan><tspan fill="#ffd34d">O</tspan><tspan fill="#5ad16d">L</tspan><tspan fill="#5aa9ff">O</tspan><tspan fill="#ff8be0">R</tspan></text>` +
      cross(76, 84, 22, '#24222b') +
      rb('b', 196, 108, 17, '#2b2833', '', { cap: 'B', capInk: '#efeaf9', title: 'B', k: 'w' }) +
      rb('a', 244, 82, 17, '#2b2833', '', { cap: 'A', capInk: '#efeaf9', title: 'A', k: 'n' }) +
      pb('select', 118, 160, 28, 8, -28, '#3a3547', 'SELECT', { capInk: '#efeaf9', capDy: 14 }) +
      pb('start', 158, 160, 28, 8, -28, '#3a3547', 'START', { capInk: '#efeaf9', capDy: 14 }) + gbSpeaker('#5a3e8b') },

  gba: { vb: [300, 170], hint: '',
    draw: () => `<rect x="4" y="22" width="292" height="140" rx="62" fill="#5b4fa8" stroke="#463b8f" stroke-width="1.5"/>` +
      `<rect x="88" y="34" width="124" height="94" rx="10" fill="#2d2b3a"/><rect x="100" y="44" width="100" height="68" rx="3" fill="#41493e"/>` +
      `<text class="logo" x="150" y="141" font-size="7" fill="#d9d5f5" font-style="italic">GAME BOY ADVANCE</text>` +
      cross(48, 74, 18, '#2b2838') +
      pb('start', 46, 116, 18, 8, 0, '#3b3456', 'START', { capDy: 10, capInk: '#d9d5f5', k: 'e' }) +
      pb('select', 46, 138, 18, 8, 0, '#3b3456', 'SELECT', { capDy: 10, capInk: '#d9d5f5', k: 'e' }) +
      rb('a', 262, 66, 14, '#8f86cf', 'A', { k: 'n' }) + rb('b', 236, 92, 14, '#8f86cf', 'B', { k: 's' }) +
      sb('l', 16, 8, 78, 24, '#7a71c0', 'L', { ink: '#f0eefc' }) + sb('r', 206, 8, 78, 24, '#7a71c0', 'R', { ink: '#f0eefc' }) },   // shoulders last: on top of the body, fully visible

  megadrive: { vb: [300, 180], hint: '6-button pad · MODE is the Select key',
    draw: () => pb('select', 250, 16, 40, 12, 0, '#2c2c2f', 'MODE', { capDy: 0.5, capInk: '#cfcfd4', title: 'Mode', k: 'e' }) +
      `<rect x="6" y="26" width="288" height="146" rx="73" fill="#1c1c1f" stroke="#38383d" stroke-width="1.5"/>` +
      `<text class="logo" x="150" y="54" font-size="13" fill="#2e6fdc">SEGA</text>` +
      `<circle cx="74" cy="102" r="44" fill="#29292d"/>` + cross(74, 102, 22, '#3a3a40') +
      rb('l', 184, 84, 11, '#2c2c30', 'X', { ink: '#d8d8dc', rim: '#55555b', k: 'n' }) +
      rb('x', 214, 76, 11, '#2c2c30', 'Y', { ink: '#d8d8dc', rim: '#55555b', k: 'n' }) +
      rb('r', 244, 68, 11, '#2c2c30', 'Z', { ink: '#d8d8dc', rim: '#55555b', k: 'n' }) +
      rb('y', 190, 122, 14, '#2c2c30', 'A', { ink: '#ececf0', rim: '#5a5a60', k: 's' }) +
      rb('b', 222, 114, 14, '#2c2c30', 'B', { ink: '#ececf0', rim: '#5a5a60', k: 's' }) +
      rb('a', 254, 106, 14, '#2c2c30', 'C', { ink: '#ececf0', rim: '#5a5a60', k: 's' }) +
      pb('start', 138, 132, 30, 11, 0, '#3a3a40', 'START', { capInk: '#bdbdc3' }) },

  mastersystem: { vb: [300, 140], hint: 'Button 1 also starts most games · PAUSE is on the console',
    draw: () => `<rect x="6" y="10" width="288" height="120" rx="10" fill="#1c1c1f" stroke="#38383d" stroke-width="1.5"/>` +
      `<text class="logo" x="150" y="32" font-size="11" fill="#e8e8ec">SEGA</text>` +
      `<rect x="34" y="34" width="84" height="84" rx="8" fill="#29292d"/>` + cross(76, 76, 22, '#3a3a40') +
      rb('b', 206, 74, 17, '#2c2c30', '1', { ink: '#f2f2f4', rim: '#606066', k: 'n', title: 'Button 1' }) +
      rb('a', 250, 74, 17, '#2c2c30', '2', { ink: '#f2f2f4', rim: '#606066', k: 'n', title: 'Button 2' }) +
      `<text class="cap" x="206" y="101" fill="#9d9da5">1 START</text>` +
      pb('start', 228, 116, 40, 12, 0, '#3a3a40', 'PAUSE', { capDy: 0.5, capInk: '#cfcfd4', title: 'Pause (on the console)', k: 'e' }) },

  neogeo: { vb: [300, 176], hint: 'SELECT inserts a coin · START starts',
    draw: () => `<rect x="4" y="20" width="292" height="150" rx="34" fill="#141416" stroke="#333338" stroke-width="1.5"/>` +
      `<text class="logo" x="150" y="40" font-size="12" fill="#d9b24c">NEO·GEO</text>` +
      `<circle cx="74" cy="104" r="52" fill="#1f1f22"/>` + stick(74, 104, 48, 20, 14) +
      pb('select', 132, 70, 26, 10, 0, '#3a3a3f', 'SELECT', { capInk: '#9b9ba3', title: 'Coin' }) +
      pb('start', 168, 70, 26, 10, 0, '#3a3a3f', 'START', { capInk: '#9b9ba3' }) +
      rb('b', 172, 124, 15, '#d23a33', 'A', { k: 's' }) + rb('a', 205, 110, 15, '#e9bd22', 'B', { ink: '#3d3000', k: 's' }) +
      rb('y', 238, 102, 15, '#2fa24e', 'C', { k: 's' }) + rb('x', 271, 102, 15, '#3a63d4', 'D', { k: 's' }) },

  // Genesis Plus GX, 2-button pad: RetroPad B = button 1, A = button 2, Start = Start
  gamegear: { vb: [300, 160], hint: 'START is the small blue button',
    draw: () => `<rect x="4" y="12" width="292" height="140" rx="42" fill="#1f1f22" stroke="#38383d" stroke-width="1.5"/>` +
      `<rect x="86" y="28" width="128" height="98" rx="10" fill="#141416"/><rect x="100" y="38" width="100" height="74" rx="3" fill="#3b473b"/>` +
      `<text class="logo" x="150" y="140" font-size="9" fill="#cfcfd4">GAME GEAR</text>` +
      cross(46, 86, 20, '#2c2c30') +
      rb('b', 236, 100, 15, '#2c2c30', '1', { ink: '#f2f2f4', rim: '#606066', k: 's', title: 'Button 1' }) +
      rb('a', 268, 82, 15, '#2c2c30', '2', { ink: '#f2f2f4', rim: '#606066', k: 'n', title: 'Button 2' }) +
      rb('start', 254, 40, 8, '#3a63d4', '', { k: 'w', cap: 'START', capInk: '#cfcfd4', title: 'Start' }) },

  // ---------------------------------------------------------------- consoles
  // PCSX ReARMed with its "dualshock" controller (the panel sets it, see control.py --psx-dualshock): RetroPad
  // B = Cross, A = Circle, Y = Square, X = Triangle, L / R = L1 / R1, L2 / R2, L3 / R3 (the sticks pressed in),
  // Select, Start, and the two analog sticks. Like the real one it starts in digital mode, where games read the
  // D-pad; ANALOG switches (L1 + R1 + Select, see PAD_MULTI), and games that need the sticks switch by themselves.
  psx: { vb: [300, 204], hint: 'ANALOG switches the sticks on (games that need them do it themselves)',
    draw: () => `<path d="M62,40 H238 Q288,40 292,94 L296,158 Q296,196 262,196 Q236,196 222,168 Q200,180 150,180 Q100,180 78,168 Q64,196 38,196 Q4,196 4,158 L8,94 Q12,40 62,40 Z" fill="#c8c8cd" stroke="#a6a6ad" stroke-width="1.5"/>` +
      `<circle cx="62" cy="88" r="30" fill="#b9b9bf"/><circle cx="238" cy="88" r="34" fill="#b9b9bf"/>` +
      cross(62, 88, 17, '#3c3c42') +
      rb('x', 238, 62, 12, '#33333a', '△', { ink: '#43c06b', sym: PS_SYM.triangle, k: 'n', title: 'Triangle' }) +
      rb('y', 212, 88, 12, '#33333a', '□', { ink: '#e07ac0', sym: PS_SYM.square, k: 'w', title: 'Square' }) +
      rb('a', 264, 88, 12, '#33333a', '○', { ink: '#ef5350', sym: PS_SYM.circle, k: 'e', title: 'Circle' }) +
      rb('b', 238, 114, 12, '#33333a', '✕', { ink: '#6f9cf0', sym: PS_SYM.cross, k: 's', title: 'Cross' }) +
      pb('select', 128, 86, 20, 8, 0, '#4a4a52', 'SELECT', { capInk: '#55555d' }) +
      pb('start', 172, 86, 20, 8, 0, '#4a4a52', 'START', { capInk: '#55555d' }) +
      `<text class="logo" x="150" y="60" font-size="8" fill="#8a8a92">PlayStation</text>` +
      `<circle cx="150" cy="104" r="2.2" fill="#7a2620"/>` +           // the ANALOG lamp (the panel cannot know its state)
      rb('analog', 150, 114, 6, '#2b2b31', '', { cap: 'ANALOG', capInk: '#55555d', k: 'e', part: 'menu', title: 'Analog mode on / off (L1 + R1 + Select)' }) +
      astick(0, 106, 136, 19, 12) + astick(1, 194, 136, 19, 12) +
      sb('l2', 34, 2, 58, 18, '#9c9ca4', 'L2', { fs: 9 }) + sb('l', 34, 20, 58, 18, '#adadb4', 'L1', { fs: 9 }) +
      sb('r2', 208, 2, 58, 18, '#9c9ca4', 'R2', { fs: 9 }) + sb('r', 208, 20, 58, 18, '#adadb4', 'R1', { fs: 9 }) },

  // Beetle PCE Fast, 2-button pad (default): RetroPad B = II, A = I, Select, Start = Run
  pcengine: { vb: [300, 150], hint: 'RUN is the Start key',
    draw: () => `<rect x="8" y="14" width="284" height="124" rx="22" fill="#e9e7e2" stroke="#c2c0ba" stroke-width="1.5"/>` +
      `<rect x="18" y="24" width="264" height="104" rx="16" fill="#2b2b30"/>` +
      `<text class="logo" x="150" y="44" font-size="9" fill="#e9e7e2">PC ENGINE</text>` +
      cross(66, 82, 20, '#3e3e45') +
      pb('select', 132, 92, 24, 9, 0, '#55555d', 'SELECT', { capInk: '#a8a8b0' }) +
      pb('start', 170, 92, 24, 9, 0, '#55555d', 'RUN', { capInk: '#a8a8b0', title: 'Run' }) +
      rb('b', 222, 90, 15, '#3e3e45', 'II', { ink: '#f2f2f4', fs: 11, k: 's', title: 'Button II' }) +
      rb('a', 260, 78, 15, '#3e3e45', 'I', { ink: '#f2f2f4', fs: 11, k: 'n', title: 'Button I' }) },

  // Beetle NeoPop: RetroPad B = A, A = B, Start = Option (player 1 only)
  ngp: { vb: [300, 170], hint: 'OPTION is the Start key',
    draw: () => `<path d="M40,20 H260 Q292,20 292,52 V118 Q292,160 250,160 H50 Q8,160 8,118 V52 Q8,20 40,20 Z" fill="#cfd2d8" stroke="#a9adb5" stroke-width="1.5"/>` +
      `<rect x="88" y="32" width="124" height="96" rx="8" fill="#2b2d33"/><rect x="100" y="42" width="100" height="76" rx="3" fill="#59635a"/>` +
      `<text class="logo" x="150" y="146" font-size="8" fill="#4a4e57">NEOGEO POCKET</text>` +
      `<circle cx="50" cy="84" r="27" fill="#b8bcc4"/>` + stick(50, 84, 24, 10, 8) +
      rb('b', 236, 98, 13, '#5b6170', 'A', { k: 's' }) + rb('a', 266, 78, 13, '#5b6170', 'B', { k: 'n' }) +
      pb('start', 250, 130, 18, 7, 0, '#7b808c', 'OPTION', { capInk: '#4a4e57', title: 'Option' }) },

  // Handy: RetroPad A = A, B = B, L = Option 1, R = Option 2, Start = Pause (player 1 only)
  atarilynx: { vb: [300, 160], hint: 'START is Pause · L / R are Option 1 / 2',
    draw: () => `<path d="M30,26 H270 Q296,26 296,56 V112 Q296,146 262,146 H38 Q4,146 4,112 V56 Q4,26 30,26 Z" fill="#2a2a2f" stroke="#45454c" stroke-width="1.5"/>` +
      `<rect x="88" y="38" width="124" height="88" rx="6" fill="#16161a"/><rect x="98" y="46" width="104" height="70" rx="2" fill="#3c4a54"/>` +
      `<text class="logo" x="150" y="138" font-size="8" fill="#d0d0d6">ATARI LYNX</text>` +
      cross(48, 80, 18, '#3e3e45') +
      rb('a', 262, 70, 12, '#3e3e45', 'A', { k: 'n' }) + rb('b', 238, 94, 12, '#3e3e45', 'B', { k: 's' }) +
      pb('l', 30, 130, 18, 7, 0, '#55555d', 'OPT 1', { capDy: -9, capInk: '#a8a8b0', k: 'e', title: 'Option 1' }) +
      pb('r', 62, 130, 18, 7, 0, '#55555d', 'OPT 2', { capDy: -9, capInk: '#a8a8b0', k: 'e', title: 'Option 2' }) +
      pb('start', 252, 130, 22, 7, 0, '#55555d', 'PAUSE', { capDy: -9, capInk: '#a8a8b0', k: 'e', title: 'Pause' }) },

  // Mupen64Plus-Next defaults: RetroPad B = A, Y = B, L2 = Z, L / R = L / R, Start; the C buttons are on the right
  // analog stick (or R2 held + A / Y / B / X), so they have no button of their own here
  n64: { vb: [300, 190], hint: 'C buttons: right stick, or hold R2 with A / Y / B / X · movement is the analog stick',
    draw: () => `<path d="M40,40 H260 Q292,40 292,74 L284,118 Q276,150 248,150 L236,150 L214,186 Q202,190 190,180 L168,150 H132 L110,180 Q98,190 86,186 L64,150 L52,150 Q24,150 16,118 L8,74 Q8,40 40,40 Z" fill="#45464f" stroke="#5c5d68" stroke-width="1.5"/>` +
      cross(54, 86, 15, '#2b2c33') +
      astick(0, 150, 128, 19, 10, { press: false, well: '#2b2c33', knob: '#5a5b66', title: 'Analog stick' }) +
      rb('start', 150, 82, 9, '#c43a35', '', { cap: 'START', capInk: '#c9c9d1', k: 'n', title: 'Start' }) +
      rb('y', 214, 100, 12, '#3f9d50', 'B', { k: 'w', title: 'B' }) + rb('b', 236, 120, 12, '#3a63d4', 'A', { k: 's', title: 'A' }) +
      `<g fill="#e9bd22" stroke="rgba(0,0,0,.4)"><circle cx="262" cy="66" r="7"/><circle cx="248" cy="80" r="7"/>` +
      `<circle cx="276" cy="80" r="7"/><circle cx="262" cy="94" r="7"/></g>` +
      `<text class="cap" x="262" y="108" fill="#c9c9d1">C</text>` +
      sb('l2', 120, 160, 60, 14, '#2b2c33', 'Z', { ink: '#c9c9d1', fs: 9, title: 'Z trigger (under the pad)' }) +
      sb('l', 24, 26, 64, 18, '#5c5d68', 'L', { ink: '#e9e9ee' }) + sb('r', 212, 26, 64, 18, '#5c5d68', 'R', { ink: '#e9e9ee' }) },

  // Nestopia: the NES pad (A, B, Select, Start; X / Y = turbo A / B) plus L = insert or flip the disk, R = swap disks
  fds: { vb: [300, 182], hint: 'L flips the disk (or inserts it) · R swaps to the next disk · X / Y are turbo A / B',
    draw: () => LAYOUTS.nes.draw() +
      kb('l', 112, 166, 64, 14, '#c4c2bc', 'DISK SIDE', { fs: 7, ink: '#3a3a3a', title: 'Insert / flip the disk' }) +
      kb('r', 188, 166, 64, 14, '#c4c2bc', 'SWAP DISK', { fs: 7, ink: '#3a3a3a', title: 'Next disk' }) },

  // ---------------------------------------------------------------- Atari
  // Stella 2014: RetroPad B = Fire; Select / Start = Game Select / Reset; L / R = left / right difficulty A (L2 / R2 = B)
  atari2600: { vb: [300, 160], hint: 'SELECT, RESET and the difficulty switches are on the console',
    draw: () => `<rect x="70" y="8" width="160" height="104" rx="14" fill="#1b1b1e" stroke="#36363c" stroke-width="1.5"/>` +
      rb('b', 92, 30, 13, '#d0402f', '', { k: 'w', title: 'Fire' }) +
      stick(150, 62, 40, 14, 11) +
      `<rect x="14" y="122" width="272" height="34" rx="6" fill="#3b2a1d" stroke="#5a412c"/>` +
      kb('l', 46, 142, 30, 10, '#c9c3b4', '', { cap: 'L DIFF', capInk: '#d7c7a8', title: 'Left difficulty A' }) +
      kb('select', 118, 142, 30, 10, '#c9c3b4', '', { cap: 'SELECT', capInk: '#d7c7a8' }) +
      kb('start', 182, 142, 30, 10, '#c9c3b4', '', { cap: 'RESET', capInk: '#d7c7a8', title: 'Reset' }) +
      kb('r', 254, 142, 30, 10, '#c9c3b4', '', { cap: 'R DIFF', capInk: '#d7c7a8', title: 'Right difficulty A' }) },

  // ProSystem: RetroPad B = button 1 (left), A = button 2 (right); X = Reset, Select, Start = Pause; L / R = difficulty
  atari7800: { vb: [300, 160], hint: 'SELECT and PAUSE are console switches',
    draw: () => `<rect x="72" y="8" width="156" height="104" rx="18" fill="#1b1b1e" stroke="#36363c" stroke-width="1.5"/>` +
      stick(150, 66, 42, 15, 11) +
      rb('b', 98, 30, 11, '#d0402f', '1', { k: 'w', ink: '#fff', fs: 9, title: 'Button 1 (left)' }) +
      rb('a', 202, 30, 11, '#d0402f', '2', { k: 'e', ink: '#fff', fs: 9, title: 'Button 2 (right)' }) +
      `<rect x="14" y="122" width="272" height="34" rx="6" fill="#26262b" stroke="#3c3c42"/>` +
      kb('l', 40, 142, 28, 10, '#8d8d95', '', { cap: 'L DIFF', capInk: '#b8b8c0', title: 'Left difficulty' }) +
      kb('x', 96, 142, 28, 10, '#8d8d95', '', { cap: 'RESET', capInk: '#b8b8c0', title: 'Reset' }) +
      kb('select', 150, 142, 28, 10, '#8d8d95', '', { cap: 'SELECT', capInk: '#b8b8c0' }) +
      kb('start', 204, 142, 28, 10, '#8d8d95', '', { cap: 'PAUSE', capInk: '#b8b8c0', title: 'Pause' }) +
      kb('r', 260, 142, 28, 10, '#8d8d95', '', { cap: 'R DIFF', capInk: '#b8b8c0', title: 'Right difficulty' }) },

  // atari800: RetroPad B = Fire; Start / Select / L = START / SELECT / OPTION keys; X = Return, Y = Space
  atari800: { vb: [300, 160], hint: 'START, SELECT and OPTION are keys on the computer',
    draw: () => `<rect x="70" y="8" width="160" height="104" rx="14" fill="#1b1b1e" stroke="#36363c" stroke-width="1.5"/>` +
      rb('b', 92, 30, 13, '#d0402f', '', { k: 'w', title: 'Fire' }) +
      stick(150, 62, 40, 14, 11) +
      `<rect x="14" y="122" width="272" height="34" rx="6" fill="#3a3428" stroke="#57503f"/>` +
      kb('start', 44, 140, 34, 13, '#d9a03a', 'START', { fs: 6.5, ink: '#3a2a08' }) +
      kb('select', 92, 140, 38, 13, '#d9a03a', 'SELECT', { fs: 6.5, ink: '#3a2a08' }) +
      kb('l', 142, 140, 38, 13, '#d9a03a', 'OPTION', { fs: 6.5, ink: '#3a2a08', title: 'Option' }) +
      kb('y', 204, 140, 52, 13, '#cfcfd4', 'SPACE', { fs: 6.5, ink: '#333', title: 'Space bar' }) +
      kb('x', 260, 140, 36, 13, '#cfcfd4', 'RETURN', { fs: 6.5, ink: '#333', title: 'Return' }) },

  // atari800, 5200 joystick: B = top fire, A = bottom fire, Start, Select = Pause;
  // keypad # = Y, * = X, 0 = L, 1 = R, 2 = L2, 3 = R2, 7 = L3 (the other keys have no button)
  atari5200: { vb: [300, 170], hint: 'Seven keypad keys are on buttons: # = Y, * = X, 0 = L, 1 = R, 2 = L2, 3 = R2, 7 = L3',
    draw: () => `<rect x="60" y="6" width="180" height="158" rx="18" fill="#1d1d21" stroke="#37373d" stroke-width="1.5"/>` +
      `<circle cx="150" cy="44" r="30" fill="#2b2b31"/>` + stick(150, 44, 27, 10, 8) +
      [['1', 'r'], ['2', 'l2'], ['3', 'r2'], ['4'], ['5'], ['6'], ['7', 'l3'], ['8'], ['9'], ['*', 'x'], ['0', 'l'], ['#', 'y']].map(([t, b], i) =>
        kb(b || '', 132 + (i % 3) * 18, 92 + Math.floor(i / 3) * 16, 15, 12, b ? '#4a4a52' : '#2e2e34', t, { fs: 7, ink: b ? '#e9e9ee' : '#6c6c74', title: 'Keypad ' + t, k: false })).join('') +
      rb('b', 70, 34, 9, '#d0402f', '', { k: 'w', title: 'Top fire' }) + rb('a', 70, 60, 9, '#d0402f', '', { k: 'w', title: 'Bottom fire' }) +
      kb('start', 216, 96, 28, 10, '#55555d', '', { cap: 'START', capInk: '#a8a8b0' }) +
      kb('select', 216, 126, 28, 10, '#55555d', '', { cap: 'PAUSE', capInk: '#a8a8b0', title: 'Pause' }) },

  // ---------------------------------------------------------------- arcade
  // FinalBurn Neo, "Classic" (its default): Button 1-6 = RetroPad B, A, Y, X, R, L; Select = Coin
  arcade: { vb: [300, 170], hint: 'SELECT inserts a coin · START starts',
    draw: () => arcadePanel(['b', 'a', 'y', 'x', 'r', 'l']) },
  // MAME 2003: Button 1-6 = RetroPad B, Y, X, A, L, R; Select = Coin
  mame: { vb: [300, 170], hint: 'SELECT inserts a coin · START starts',
    draw: () => arcadePanel(['b', 'y', 'x', 'a', 'l', 'r']) },

  // ---------------------------------------------------------------- computers and others
  // FinalBurn Neo (ColecoVision): Fire 1 = B, Fire 2 = A; keypad 1-6 = L R L2 R2 L3 R3, * = Select, # = Start
  // (7, 8, 9 and 0 are on the right analog stick)
  coleco: { vb: [300, 180], hint: 'Keypad: 1-6 on L R L2 R2 L3 R3 · * = Select · # = Start · 7 8 9 0 on the right stick',
    draw: () => `<rect x="76" y="6" width="148" height="168" rx="14" fill="#1d1d21" stroke="#37373d" stroke-width="1.5"/>` +
      `<circle cx="150" cy="40" r="28" fill="#2b2b31"/>` + stick(150, 40, 25, 9, 8) +
      rb('b', 70, 46, 9, '#d0402f', '', { k: 'w', title: 'Left fire (Fire 1)' }) + rb('a', 230, 46, 9, '#d0402f', '', { k: 'e', title: 'Right fire (Fire 2)' }) +
      [['1', 'l'], ['2', 'r'], ['3', 'l2'], ['4', 'r2'], ['5', 'l3'], ['6', 'r3'], ['7'], ['8'], ['9'], ['*', 'select'], ['0'], ['#', 'start']].map(([t, b], i) =>
        kb(b || '', 132 + (i % 3) * 18, 90 + Math.floor(i / 3) * 18, 15, 13, b ? '#4a4a52' : '#2e2e34', t, { fs: 7, ink: b ? '#e9e9ee' : '#6c6c74', title: 'Keypad ' + t, k: false })).join('') },

  // FinalBurn Neo (MSX): joystick Button 1 = B, Button 2 = A
  msx: { vb: [300, 150], hint: '',
    draw: () => `<rect x="60" y="10" width="180" height="120" rx="16" fill="#1b1b1e" stroke="#36363c" stroke-width="1.5"/>` +
      stick(120, 70, 42, 15, 11) +
      rb('b', 196, 56, 12, '#d0402f', '1', { k: 'n', ink: '#fff', fs: 9, title: 'Button 1' }) +
      rb('a', 196, 92, 12, '#d0402f', '2', { k: 's', ink: '#fff', fs: 9, title: 'Button 2' }) },

  // FinalBurn Neo (Channel F): knob push = B, pull = X, twist left = Y, twist right = A, stick = D-pad;
  // console buttons 1 Time = R, 2 Hold = L, 3 Mode = Select, 4 Start = Start (player 1)
  channelf: { vb: [300, 176], hint: 'The knob moves, pushes, pulls and twists · 1-4 are the console buttons',
    draw: () => `<path d="M128,166 L136,76 H164 L172,166 Z" fill="#26262b" stroke="#3c3c42"/>` +
      `<rect x="102" y="20" width="96" height="62" rx="22" fill="#3a3a40" stroke="#4c4c54"/>` +
      stick(150, 51, 27, 10, 9) +
      kb('b', 62, 36, 50, 14, '#4a4a52', 'PUSH', { fs: 7, title: 'Push down' }) + kb('x', 238, 36, 50, 14, '#4a4a52', 'PULL', { fs: 7, title: 'Pull up' }) +
      kb('y', 62, 66, 50, 14, '#4a4a52', 'TWIST ←', { fs: 7, title: 'Twist left' }) + kb('a', 238, 66, 50, 14, '#4a4a52', 'TWIST →', { fs: 7, title: 'Twist right' }) +
      kb('r', 50, 132, 34, 13, '#c9c3b4', '1', { fs: 7, ink: '#333', cap: 'TIME', capInk: '#a8a8b0', title: '1 Time' }) +
      kb('l', 92, 132, 34, 13, '#c9c3b4', '2', { fs: 7, ink: '#333', cap: 'HOLD', capInk: '#a8a8b0', title: '2 Hold' }) +
      kb('select', 208, 132, 34, 13, '#c9c3b4', '3', { fs: 7, ink: '#333', cap: 'MODE', capInk: '#a8a8b0', title: '3 Mode' }) +
      kb('start', 250, 132, 34, 13, '#c9c3b4', '4', { fs: 7, ink: '#333', cap: 'START', capInk: '#a8a8b0', title: '4 Start' }) },

  // vecx: Button 1-4 = RetroPad A, B, X, Y; the stick is the D-pad (or the left analog stick)
  vectrex: { vb: [300, 140], hint: '',
    draw: () => `<rect x="10" y="14" width="280" height="112" rx="12" fill="#1b1b1e" stroke="#36363c" stroke-width="1.5"/>` +
      `<circle cx="66" cy="70" r="38" fill="#26262b"/>` + stick(66, 70, 34, 13, 10) +
      rb('a', 150, 76, 13, '#3a3a40', '1', { k: 's', title: 'Button 1' }) + rb('b', 186, 76, 13, '#3a3a40', '2', { k: 's', title: 'Button 2' }) +
      rb('x', 222, 76, 13, '#3a3a40', '3', { k: 's', title: 'Button 3' }) + rb('y', 258, 76, 13, '#3a3a40', '4', { k: 's', title: 'Button 4' }) },

  // Fuse: fire = A (also X and Y), B = joystick Up, L = Enter, R = Space; a joystick type must be chosen in
  // RetroArch (Port 1 / 2 controls), otherwise the stick does nothing
  zxspectrum: { vb: [300, 160], hint: 'B is also Up · if the stick does nothing, pick a joystick type in RetroArch\'s port controls',
    draw: () => `<rect x="70" y="10" width="160" height="112" rx="14" fill="#1b1b1e" stroke="#36363c" stroke-width="1.5"/>` +
      rb('a', 92, 32, 13, '#d0402f', '', { k: 'w', title: 'Fire' }) + stick(150, 70, 40, 14, 11) +
      kb('l', 112, 144, 48, 14, '#cfcfd4', 'ENTER', { fs: 7, ink: '#333', title: 'Enter' }) +
      kb('r', 188, 144, 64, 14, '#cfcfd4', 'SPACE', { fs: 7, ink: '#333', title: 'Space' }) },

  // Caprice32 ("auto"): A = Fire 1, B = Fire 2, X = Fire 3, Y = Space, L = Control, R = Enter, L2 / R2 = F1 / F2;
  // Select is the combo key (Select + other buttons type commands)
  amstradcpc: { vb: [300, 160], hint: 'Select is the combo key: Select + B types CAT, Select + A types RUN"DISK',
    draw: () => `<rect x="60" y="10" width="180" height="112" rx="16" fill="#1b1b1e" stroke="#36363c" stroke-width="1.5"/>` +
      stick(116, 66, 40, 14, 11) +
      rb('a', 192, 46, 11, '#d0402f', '1', { k: 'n', ink: '#fff', fs: 9, title: 'Fire 1' }) +
      rb('b', 192, 76, 11, '#d0402f', '2', { k: 'e', ink: '#fff', fs: 9, title: 'Fire 2' }) +
      rb('x', 192, 104, 9, '#8a2a20', '3', { k: 'e', ink: '#fff', fs: 8, title: 'Fire 3' }) +
      kb('l', 60, 144, 44, 14, '#cfcfd4', 'CONTROL', { fs: 6.5, ink: '#333', title: 'Control' }) +
      kb('y', 130, 144, 72, 14, '#cfcfd4', 'SPACE', { fs: 7, ink: '#333', title: 'Space' }) +
      kb('r', 206, 144, 44, 14, '#cfcfd4', 'ENTER', { fs: 7, ink: '#333', title: 'Enter' }) },
};
const LAYOUT_FOR = { gb: 'gb', gbc: 'gbc', gba: 'gba', nes: 'nes', fds: 'fds', snes: 'snes', sfc: 'snes',
                     megadrive: 'megadrive', genesis: 'megadrive', segacd: 'megadrive', sega32x: 'megadrive',
                     mastersystem: 'mastersystem', gamegear: 'gamegear', sg1000: 'mastersystem', 'sg-1000': 'mastersystem',
                     neogeo: 'neogeo', psx: 'psx', n64: 'n64', pcengine: 'pcengine', tg16: 'pcengine', ngp: 'ngp', ngpc: 'ngp',
                     atarilynx: 'atarilynx', atari2600: 'atari2600', atari5200: 'atari5200', atari7800: 'atari7800',
                     atari800: 'atari800', arcade: 'arcade', fba: 'arcade', 'mame-libretro': 'mame', mame2003: 'mame',
                     coleco: 'coleco', msx: 'msx', channelf: 'channelf', vectrex: 'vectrex', zxspectrum: 'zxspectrum',
                     amstradcpc: 'amstradcpc' };
const SYSTEM_NAMES = { gb: 'Game Boy', gbc: 'Game Boy Color', gba: 'Game Boy Advance', nes: 'NES', fds: 'Famicom Disk System',
                       snes: 'Super Nintendo', megadrive: 'Mega Drive', genesis: 'Genesis', segacd: 'Mega-CD', sega32x: '32X',
                       mastersystem: 'Master System', gamegear: 'Game Gear', sg1000: 'SG-1000', 'sg-1000': 'SG-1000', neogeo: 'Neo Geo',
                       arcade: 'Arcade', fba: 'Arcade (FBNeo)', 'mame-libretro': 'Arcade (MAME)', n64: 'Nintendo 64', psx: 'PlayStation',
                       pcengine: 'PC Engine', tg16: 'TurboGrafx-16', ngp: 'Neo Geo Pocket', ngpc: 'Neo Geo Pocket Color',
                       atarilynx: 'Atari Lynx', atari2600: 'Atari 2600', atari5200: 'Atari 5200', atari7800: 'Atari 7800',
                       atari800: 'Atari 800', coleco: 'ColecoVision', msx: 'MSX', channelf: 'Channel F', vectrex: 'Vectrex',
                       zxspectrum: 'ZX Spectrum', amstradcpc: 'Amstrad CPC' };
