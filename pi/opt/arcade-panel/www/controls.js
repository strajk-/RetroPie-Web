// The browser's own controls, shared by the main page and the Controls page: the RetroPad buttons, the default keys
// and gamepad buttons, the settings saved in this browser (set on the Controls page), and when a gamepad
// button or axis counts as pressed. Keeping it in one place means both pages always read presses the same way.
const RP = [
  ['up', 'D-pad up'], ['down', 'D-pad down'], ['left', 'D-pad left'], ['right', 'D-pad right'],
  ['a', 'A', 'right'], ['b', 'B', 'bottom'], ['x', 'X', 'top'], ['y', 'Y', 'left'],
  ['l', 'L', 'shoulder'], ['r', 'R', 'shoulder'], ['l2', 'L2', 'trigger'], ['r2', 'R2', 'trigger'],
  ['l3', 'L3', 'left stick pressed'], ['r3', 'R3', 'right stick pressed'], ['select', 'Select'], ['start', 'Start'],
];
const DIRS = { up: ['y', -1], down: ['y', 1], left: ['x', -1], right: ['x', 1] };
const KB_DEFAULT = { up: 'ArrowUp', down: 'ArrowDown', left: 'ArrowLeft', right: 'ArrowRight', a: 'KeyX', b: 'KeyZ',
                     x: 'KeyS', y: 'KeyA', l: 'KeyQ', r: 'KeyW', l2: 'KeyE', r2: 'KeyR', l3: 'KeyD', r3: 'KeyF',
                     select: 'ShiftLeft', start: 'Enter' };
// Browsers report most controllers in the "standard" layout: 0 bottom, 1 right, 2 left, 3 top face button,
// 4/5 shoulders, 6/7 triggers, 8 back/select, 9 start, 10/11 sticks pressed, 12-15 D-pad. RetroPad buttons go by
// position, as in RetroArch.
const PAD_DEFAULT = { up: 'b12', down: 'b13', left: 'b14', right: 'b15', a: 'b1', b: 'b0', x: 'b3', y: 'b2',
                      l: 'b4', r: 'b5', l2: 'b6', r2: 'b7', l3: 'b10', r3: 'b11', select: 'b8', start: 'b9' };
const CTL_KEY = 'arcade.controls';
// A saved setting plus the defaults for buttons it does not have yet (L2, R2, L3 and R3 came later). A default
// that the setting already uses elsewhere stays empty: one key or button never presses two things.
function withDefaults(defaults, saved) {
  const map = Object.assign({}, saved), used = new Set(Object.values(map).filter(Boolean));
  for (const [btn, bind] of Object.entries(defaults)) if (!(btn in map)) map[btn] = used.has(bind) ? null : bind;
  return map;
}
function loadControls() {
  let c = {};
  try { c = JSON.parse(localStorage.getItem(CTL_KEY)) || {}; } catch (e) {}
  c.keyboard = Object.assign({ on: true, player: 'panel' }, c.keyboard);
  c.keyboard.map = withDefaults(KB_DEFAULT, c.keyboard.map);
  c.pads = c.pads || {};
  for (const id in c.pads) c.pads[id] = Object.assign({ on: true, player: 'panel', stick: true }, c.pads[id], { map: withDefaults(PAD_DEFAULT, c.pads[id].map) });
  return c;
}
// A Batocera arcade's menus: which of A and B chooses there, one choice for every controller of this browser (the
// Controls page's "Menu buttons", offered only by a Batocera arcade). 'retropie', the default: A chooses and B goes
// back, as on RetroPie; 'batocera': Batocera's own buttons, as on the arcade's own controllers. A press from a browser
// set to 'batocera' says so (menus: 'batocera'); a press without it gets the default. Games take the buttons by
// position either way, and a RetroPie arcade has nothing to swap: its pages never offer it, its presses never carry it.
function menuButtons(c) { return c && c.menus === 'batocera' ? 'batocera' : 'retropie'; }
function withMenus(msg, c) { if (menuButtons(c) === 'batocera') msg.menus = 'batocera'; return msg; }
const DIR_OF = { 'x-1': 'left', 'x1': 'right', 'y-1': 'up', 'y1': 'down' };
const KEY_NAMES = { ArrowUp: '↑', ArrowDown: '↓', ArrowLeft: '←', ArrowRight: '→', ShiftLeft: 'Shift', ShiftRight: 'RShift',
  ControlLeft: 'Ctrl', ControlRight: 'RCtrl', AltLeft: 'Alt', AltRight: 'AltGr', Space: 'Space', Enter: 'Enter',
  NumpadEnter: 'NumEnter', Backquote: '`', Minus: '-', Equal: '=', BracketLeft: '[', BracketRight: ']', Backslash: '\\',
  Semicolon: ';', Quote: "'", Comma: ',', Period: '.', Slash: '/', Tab: 'Tab', CapsLock: 'Caps' };
function keyName(code) {
  return KEY_NAMES[code] || code.replace(/^Key|^Digit/, '').replace(/^Numpad/, 'Num ').replace(/^Arrow/, '');
}
// The Controls page shown over the panel reads the panel's controllers: a page only sees a controller once it was
// pressed there. (The panel shown inside the handheld page keeps its own.)
function connectedPads() {
  let nav = navigator;
  try {
    if (window.parent !== window && location.pathname.endsWith('/controls.html') && window.parent.navigator.getGamepads) nav = window.parent.navigator;
  } catch (e) {}
  return nav.getGamepads ? [...nav.getGamepads()].filter(g => g && g.connected) : [];
}
function axisOn(v, sign, held) { return v * sign > (held ? 0.35 : 0.5); }        // a little hysteresis
function bindOn(gp, bind, held) {
  if (!bind) return false;
  if (bind[0] === 'b') { const b = gp.buttons[+bind.slice(1)]; return !!b && (b.pressed || b.value > (held ? 0.35 : 0.5)); }
  return axisOn(gp.axes[parseInt(bind.slice(1), 10)] || 0, bind.endsWith('-') ? -1 : 1, held);
}

// The key a gamepad's settings are saved under: its name, and for a second (third...) connected device with the same
// name "name #2" (#3...), counted in the browser's slot order. Browsers give identical controllers the same name,
// and Firefox calls every Xbox-compatible one "xinput": without the number such pads would share one setting.
function padKey(gp, pads = connectedPads()) {
  const n = pads.filter(g => g.id === gp.id && g.index < gp.index).length;
  return n ? `${gp.id} #${n + 1}` : gp.id;
}
function padName(key) {
  const m = /^(.*) #(\d+)$/.exec(key), id = m ? m[1] : key;
  const name = /^xinput$/i.test(id) ? 'Xbox controller (XInput)'
    : id.replace(/\s*\((?:[^()]*STANDARD GAMEPAD[^()]*|Vendor:[^()]*)\)\s*/gi, ' ').replace(/^[0-9a-f]{1,4}-[0-9a-f]{1,4}-/i, '').trim() || 'Controller';
  return m ? `${name} ${m[2]}` : name;
}
// The USB ID (vendor:product) when the browser reports one: Chrome as "Vendor: 045e Product: 028e" in the name,
// Firefox as a "45e-28e-" prefix. Firefox's "xinput" (Xbox-compatible controllers) has none.
function padUsbId(key) {
  const id = key.replace(/ #\d+$/, '');
  const m = /Vendor:\s*([0-9a-f]{1,4})\s+Product:\s*([0-9a-f]{1,4})/i.exec(id) || /^([0-9a-f]{1,4})-([0-9a-f]{1,4})-/i.exec(id);
  return m ? `${m[1].padStart(4, '0')}:${m[2].padStart(4, '0')}`.toLowerCase() : '';
}

// What a controller's buttons are called, by family (the browser's standard layout), and a binding's name
// ("b0" -> "A" on an Xbox pad, "a1-" -> "Left stick ↑"); dev is 'keyboard' or 'pad:' + padKey.
const PAD_BTNS = {
  xbox: ['A', 'B', 'X', 'Y', 'LB', 'RB', 'LT', 'RT', 'Back', 'Start', 'LS', 'RS', 'D-pad ↑', 'D-pad ↓', 'D-pad ←', 'D-pad →', 'Guide'],
  ps: ['✕', '○', '□', '△', 'L1', 'R1', 'L2', 'R2', 'Share', 'Options', 'L3', 'R3', 'D-pad ↑', 'D-pad ↓', 'D-pad ←', 'D-pad →', 'PS'],
  std: ['Bottom', 'Right', 'Left', 'Top', 'L1', 'R1', 'L2', 'R2', 'Select', 'Start', 'L3', 'R3', 'D-pad ↑', 'D-pad ↓', 'D-pad ←', 'D-pad →', 'Home'],
};
function padFamily(id) { return /xbox|xinput|045e/i.test(id) ? 'xbox' : /054c|playstation|dualshock|dualsense|wireless controller/i.test(id) ? 'ps' : 'std'; }
function bindName(dev, bind) {
  if (!bind) return '—';
  if (dev === 'keyboard') return KEY_NAMES[bind] && bind.startsWith('Arrow') ? 'Arrow ' + KEY_NAMES[bind] : keyName(bind);
  const id = dev.slice(4), gp = connectedPads().find(g => padKey(g) === id), standard = !gp || gp.mapping === 'standard';
  const n = parseInt(bind.slice(1), 10);
  if (bind[0] === 'b') return standard && PAD_BTNS[padFamily(id)][n] || 'Button ' + n;
  const sign = bind.endsWith('-') ? '−' : '+';
  if (standard && n < 4) return (n < 2 ? 'Left stick ' : 'Right stick ') + (n % 2 ? (sign === '−' ? '↑' : '↓') : (sign === '−' ? '←' : '→'));
  return 'Axis ' + n + ' ' + sign;
}
