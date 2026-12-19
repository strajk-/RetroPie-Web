/* The TV remote, in the app (android/ in the repository). The app hands this page the remote's keys, and only the
   remote's: keyboards and game controllers stay the arcade's controllers, as everywhere else. Here the remote moves
   a ring over everything that can be clicked, OK clicks it, Back closes what is open.
     ArcadeTV.key('up' | 'down' | 'left' | 'right' | 'ok')  'done', or 'native': the app then gives the page a real
                                                           OK press. That one clicks the item under the ring as a person
                                                           does (full screen, for one, only follows a real press), opens
                                                           the TV's keyboard in a text box, its picker on a list.
     ArcadeTV.back()                                       true when it closed something here
   In a browser nothing calls these and nothing changes. Loaded by every page, also inside the layers (Games, Controls,
   Admin Panel): each page has its own, and a page passes the keys on to the layer open over it.
   - The ring jumps into a menu, dialog or layer when one opens, arrows stay inside it, and Back closes it and puts
     the ring back on the button that opened it.
   - Arrows only move; OK chooses (P1 / P2 / Extra and other button rows keep their own look for what is chosen).
   - Rows remember their place: Up or Down into another row (the toolbar, the platforms, the games) goes back to
     where the ring last was in that row, else to its selected item (the current platform), else the nearest one.
   - A text box only gets the ring; OK starts typing (the TV's keyboard), Back ends it, then the arrows move on.
   - A slider (the stream's volume): Up and Down change it in steps of 5 %, Left and Right move on.
   - A mouse or touch hides the ring (a remote's cursor mode is a mouse); the next remote key shows it again. */
(function () {
  'use strict';
  if (window.ArcadeTV) return;
  const FOCUSABLE = 'button, a[href], input:not([type=hidden]), select, textarea, summary, [tabindex]';
  // rows and groups, for "back to where the ring last was" (innermost first; the outermost new one counts)
  const GROUPS = '[data-tv-group], [role=toolbar], [role=tablist], [role=menu], [role=listbox], [role=grid], [role=group], ' +
    '[role=radiogroup], header, nav, aside, .bar, .tb, .tbseg, .seg, .grid, .list';
  const TEXT = 'input:not([type=range]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=reset]), textarea';
  const TYPING = 'input:not([type=range]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=reset]), textarea, select';
  let on = false, tip = null, openers = [];
  let last = null, lastEl = null;       // where the ring was (its item, and that item's middle), for redraws
  let mine = null;                      // the last item this script put the ring on (the browser moves focus too)
  let ringEl = null;                    // the item with the ring (a text box has it without the focus)
  const memory = new WeakMap();         // row or group -> the item the ring was last on in it
  let realOk = 0;                       // until then the Enter key coming in is the remote's OK, from the app

  /* The remote's OK reaches the page as Enter. It only clicks: the page's own key handlers never see it (Enter is
     START for a keyboard used as the arcade's controller, and Controls would take it as the key being set). */
  function shield(ev) {
    if (ev.key !== 'Enter' || Date.now() > realOk) return;
    ev.stopImmediatePropagation();
    if (ev.type === 'keyup') realOk = 0;
  }
  addEventListener('keydown', shield, true);
  addEventListener('keypress', shield, true);
  addEventListener('keyup', shield, true);

  function activate() {
    if (on) return;
    on = true;
    const s = document.createElement('style');
    s.textContent = `
      html.tv .tv-focus { scroll-margin:10px; outline:3px solid var(--accent2, var(--accent, #ff6a5c)) !important; outline-offset:3px !important;
                          box-shadow:0 0 0 6px rgba(0,0,0,.55) !important; z-index:1; }
      html.tv input[type=range].tv-focus { border-radius:8px; }
      html.tv .tv-focus.tv-in { outline-offset:-3px !important; box-shadow:inset 0 0 0 5px rgba(0,0,0,.55) !important; }
      html.tv-pointer .tv-focus { outline:none !important; box-shadow:none !important; }
      .tv-tip { position:fixed; z-index:2147483647; transform:translateX(-50%); padding:3px 9px; border-radius:7px;
                background:var(--panel2, #1d2129); border:1px solid var(--line2, #343b48); color:var(--fg, #e9ecf1);
                font:600 13px/1.3 system-ui, sans-serif; pointer-events:none; font-variant-numeric:tabular-nums; }
      html.tv-pointer .tv-tip { display:none; }`;
    document.head.appendChild(s);
    document.documentElement.classList.add('tv');
    // a mouse or a finger: no ring until the remote is used again
    addEventListener('pointerdown', () => document.documentElement.classList.add('tv-pointer'), true);
    document.addEventListener('focusin', ev => mark(ev.target));
    // switching full screen moves the page to another view on Android, which puts the focus on the page's first
    // item by itself: the ring goes back to the item it was on
    const fix = () => {
      const sc = scope(), el = mine && mine.isConnected && usable(mine) && sc.contains(mine) ? mine : null;
      if (el) { if (document.activeElement !== el) put(el); } else if (!current(sc)) put(nearest(sc) || first(sc));
    };
    const again = () => { if (on) { setTimeout(fix, 200); setTimeout(fix, 700); } };   // (the app may hand the
    // page its focus back a little later; full screen may also end by Android's own Back)
    document.addEventListener('fullscreenchange', again);
    document.addEventListener('webkitfullscreenchange', again);
  }

  const shown = el => {
    if (!el.getClientRects().length) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== 'hidden' && cs.display !== 'none';
  };
  const usable = el => !el.disabled && el.tabIndex >= 0 && shown(el) && !el.closest('[hidden], [inert], [aria-hidden="true"]');

  /* Where the remote is: the menu or dialog open on top, else the whole page. */
  function scope() {
    const menu = [...document.querySelectorAll('[role=menu]')].find(m => !m.hidden && shown(m));
    if (menu) return menu;
    const dialogs = [...document.querySelectorAll('dialog[open]')].filter(shown);
    return dialogs.length ? dialogs[dialogs.length - 1] : document.body;
  }
  /* A layer: a dialog showing another page (Games, Controls, the Admin Panel), which then gets the keys. */
  function layer(sc) {
    const f = sc.tagName === 'DIALOG' && [...sc.querySelectorAll('iframe')].find(shown);
    try { return f && f.contentWindow && f.contentWindow.ArcadeTV ? f : null; } catch (e) { return null; }
  }
  const items = sc => [...sc.querySelectorAll(FOCUSABLE)].filter(usable);

  function mark(el) {
    document.querySelectorAll('.tv-focus').forEach(x => x.classList.remove('tv-focus'));
    if (!on || !el || el === document.body || !el.matches) return;
    if (el.tagName === 'IFRAME') return;                 // the page inside draws its own ring
    el.classList.add('tv-focus');
    el.classList.toggle('tv-in', clipped(el));
    ringEl = el;
    for (const g of groupsOf(el, document.body)) memory.set(g, el);
    const r = el.getBoundingClientRect();
    last = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    lastEl = el;
    showTip(el);
  }
  /* Whether a scrolling box around the item would cut the ring off (it reaches 6px beyond the item): then the
     ring goes just inside the item's edge instead. */
  function clipped(el) {
    const r = el.getBoundingClientRect();
    for (let p = el.parentElement; p && p !== document.body && p !== document.documentElement; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.overflowX === 'visible' && cs.overflowY === 'visible') continue;
      const q = p.getBoundingClientRect();
      if (r.top - q.top < 6 || q.bottom - r.bottom < 6 || r.left - q.left < 6 || q.right - r.right < 6) return true;
    }
    return false;
  }
  /* The item where the ring was: a page that redraws a row of buttons (P1 / P2 / Extra) replaces the one in focus. */
  function nearest(sc) {
    if (!last) return null;
    let best = null, d = Infinity;
    for (const el of items(sc)) {
      const r = el.getBoundingClientRect(), e = Math.hypot(r.left + r.width / 2 - last.x, r.top + r.height / 2 - last.y);
      if (e < d) { d = e; best = el; }
    }
    return best;
  }
  function put(el) {
    if (!el) return;
    mine = el;
    document.documentElement.classList.remove('tv-pointer');
    if (el.matches(TEXT) && document.activeElement !== el) {
      // a text box: only the ring. The focus would bring up the TV's keyboard, in the way of moving on; OK does.
      const a = document.activeElement;
      if (a && a !== document.body && a.blur) a.blur();
    } else {
      el.focus({ preventScroll: true });
    }
    mark(el);
    reveal(el);
    el.classList.toggle('tv-in', clipped(el));         // where it ended up after scrolling
  }
  /* Scrolls the item into view, and clear of a bar that stays put at the top or bottom (Games keeps its search and
     platforms at the top): an item half under it is hidden, and nothing would count as above it. */
  function reveal(el) {
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    const stuck = p => {
      for (let c = p; c && c !== document.body && c !== el; c = c.parentElement) {
        const pos = getComputedStyle(c).position;
        if (pos === 'fixed' || pos === 'sticky') return c;
      }
      return null;
    };
    const r = el.getBoundingClientRect(), x = Math.min(innerWidth - 1, Math.max(0, r.left + Math.min(r.width / 2, 24)));
    let scroller = el.parentElement;
    while (scroller && scroller !== document.body && !(scroller.scrollHeight > scroller.clientHeight && /auto|scroll/.test(getComputedStyle(scroller).overflowY))) scroller = scroller.parentElement;
    const by = dy => (scroller && scroller !== document.body ? scroller : window).scrollBy(0, dy);
    const over = document.elementFromPoint(x, Math.max(0, r.top + 1)), topBar = over && !el.contains(over) && stuck(over);
    if (topBar) { by(r.top - topBar.getBoundingClientRect().bottom - 8); return; }
    const under = document.elementFromPoint(x, Math.min(innerHeight - 1, r.bottom - 1)), bottomBar = under && !el.contains(under) && stuck(under);
    if (bottomBar) by(r.bottom - bottomBar.getBoundingClientRect().top + 8);
  }
  function current(sc) {
    const a = document.activeElement;
    if (a && a !== document.body && sc.contains(a) && usable(a)) return a;
    const r = ringEl;                    // a text box with the ring, not (yet) the focus
    return r && r.isConnected && r.matches(TEXT) && r.classList.contains('tv-focus') && sc.contains(r) && usable(r) ? r : null;
  }
  function groupsOf(el, sc) {
    const out = [];
    for (let g = el.parentElement && el.parentElement.closest(GROUPS); g && g !== sc && sc.contains(g);
         g = g.parentElement && g.parentElement.closest(GROUPS)) out.push(g);
    return out;
  }
  /* Up or Down into another row: where the ring last was in that row, else its selected item, else that nearest one. */
  function enter(sc, from, to) {
    const fresh = groupsOf(to, sc).filter(g => !g.contains(from));
    const g = fresh[fresh.length - 1];
    if (!g) return to;
    const m = memory.get(g);
    if (m && m.isConnected && g.contains(m) && usable(m)) return m;
    const chosen = [...g.querySelectorAll('.active, [aria-selected="true"], [aria-pressed="true"], [aria-current]:not([aria-current="false"])')]
      .find(el => el.matches(FOCUSABLE) && usable(el));
    return chosen || to;
  }
  /* The first place in a scope: what the page itself put the focus on, else the first item. */
  function first(sc) {
    return current(sc) || items(sc)[0];
  }

  /* The next item in that direction. Left and Right stay in the row: the smallest gap between the edges, so a wide
     search box right beside you wins (another row only when this one has nothing that way). Up and Down go row by
     row: the nearest row that way first, then in it the item nearest across. */
  function next(sc, from, dir) {
    const a = from.getBoundingClientRect(), ax = a.left + a.width / 2, ay = a.top + a.height / 2;
    const cands = [];
    for (const el of items(sc)) {
      if (el === from || el.contains(from) || from.contains(el)) continue;
      const b = el.getBoundingClientRect();
      const gap = { left: a.left - b.right, right: b.left - a.right, up: a.top - b.bottom, down: b.top - a.bottom }[dir];
      const beyond = { left: b.right <= a.left + 2, right: b.left >= a.right - 2, up: b.bottom <= a.top + 2, down: b.top >= a.bottom - 2 }[dir];
      if (beyond) cands.push({ el, b, gap: Math.max(0, gap) });
    }
    if (!cands.length) return null;
    if (dir === 'left' || dir === 'right') {
      // the same row first (items level with this one); only when it has nothing that way, the nearest other one
      const level = cands.filter(c => c.b.top < a.bottom - 2 && c.b.bottom > a.top + 2);
      let best = null, score = Infinity;
      for (const c of level.length ? level : cands) {
        const across = Math.max(0, c.b.top - a.bottom, a.top - c.b.bottom);
        const s = c.gap + across * 3 + Math.abs(c.b.top + c.b.height / 2 - ay) * 0.1;
        if (s < score) { score = s; best = c.el; }
      }
      return best;
    }
    const nearest = Math.min(...cands.map(c => c.gap));
    const row = cands.filter(c => c.gap <= nearest + 12);           // the next row (a little slack for uneven ones)
    let best = null, score = Infinity;
    for (const c of row) {
      const across = Math.max(0, c.b.left - a.right, a.left - c.b.right);
      const s = across + Math.abs(c.b.left + c.b.width / 2 - ax) * 0.1;
      if (s < score) { score = s; best = c.el; }
    }
    return best;
  }

  function showTip(el) {
    if (tip) { tip.remove(); tip = null; }
    if (!on || !el || el.type !== 'range') return;
    tip = document.createElement('div');
    tip.className = 'tv-tip';
    const min = +el.min || 0, max = +el.max || 100;
    tip.textContent = Math.round((+el.value - min) / (max - min) * 100) + ' %';
    document.body.appendChild(tip);
    const r = el.getBoundingClientRect();
    tip.style.left = (r.left + r.width / 2) + 'px';
    tip.style.top = (r.bottom + 10) + 'px';
  }
  function slide(el, dir) {
    const min = +el.min || 0, max = +el.max || 100, step = Math.max(+el.step || 1, (max - min) / 20);
    const v = Math.min(max, Math.max(min, +el.value + (dir === 'up' ? step : -step)));
    if (v === +el.value) return;
    el.value = v;
    el.dispatchEvent(new Event('input', { bubbles: true }));   // not "change": the page gives up the focus on that
    showTip(el);
  }

  /* After OK: if that opened a menu, dialog or layer, the ring goes into it (and back to here when it closes); if
     the page redrew what was clicked, the ring stays at its place. */
  function follow(opener, before) {
    let tries = 0;
    const look = () => {
      const sc = scope();
      if (sc !== before) {
        const f = layer(sc);
        if (f) {
          openers.push({ sc, opener });
          try { f.contentWindow.ArcadeTV.show(); } catch (e) {}
          return;
        }
        if (sc.tagName === 'DIALOG' && sc.querySelector('iframe') && ++tries < 30) {   // its page is still loading
          setTimeout(look, 100);
          return;
        }
        openers.push({ sc, opener });
        if (!current(sc)) put(first(sc));
        return;
      }
      if (!current(sc)) {                           // the page took the focus away, or redrew what was clicked
        if (opener.isConnected) { if (usable(opener)) put(opener); }    // (not usable yet: still being redrawn)
        else put(nearest(sc) || first(sc));
      }
      if (++tries < 20) setTimeout(look, 100);      // a layer's page may take a moment to load
    };
    setTimeout(look, 60);
  }
  /* A menu or dialog closed (by Back, or by itself): the ring goes back to what opened it. */
  function returnRing() {
    const sc = scope();
    while (openers.length && !openers[openers.length - 1].sc.isConnected) openers.pop();
    while (openers.length && !shown(openers[openers.length - 1].sc)) {
      const o = openers.pop();
      if (o.opener && o.opener.isConnected && sc.contains(o.opener) && usable(o.opener)) { put(o.opener); return; }
    }
    if (!current(sc)) put(nearest(sc) || first(sc));
  }

  function key(k) {
    activate();
    const sc = scope(), f = layer(sc);
    if (f) { f.focus(); return f.contentWindow.ArcadeTV.key(k); }
    const was = document.documentElement.classList.contains('tv-pointer');
    document.documentElement.classList.remove('tv-pointer');
    let cur = current(sc);
    if (!cur) { returnRing(); return 'done'; }           // the first press only shows where the ring is
    if (was) { mark(cur); return 'done'; }              // back from the mouse: show the ring where it is first
    if (k === 'ok') {
      if (cur.type === 'range') return 'done';
      follow(cur, scope());
      mine = cur;
      if (cur.matches(TEXT) && document.activeElement !== cur) cur.focus({ preventScroll: true });   // now typing
      if (cur.matches(TYPING) || cur.matches('button, a[href], summary, input[type=button], input[type=submit], input[type=reset]')) {
        realOk = Date.now() + 1500;
        return 'native';
      }
      cur.click();                                      // checkboxes and the like: Enter would not tick them
      return 'done';
    }
    if (cur.type === 'range' && (k === 'up' || k === 'down')) { slide(cur, k); return 'done'; }
    const to = next(sc, cur, k);
    if (to) put(k === 'up' || k === 'down' ? enter(sc, cur, to) : to);
    return 'done';
  }

  function back() {
    const sc = scope(), f = layer(sc);
    if (f) {
      try { if (f.contentWindow.ArcadeTV.back()) return true; } catch (e) {}
      closeDialog(sc);
      setTimeout(returnRing, 120);
      return true;
    }
    if (sc.matches('[role=menu]')) {
      const btn = document.querySelector('[aria-haspopup][aria-expanded="true"]');
      if (btn) btn.click(); else document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      setTimeout(returnRing, 60);
      return true;
    }
    if (sc.tagName === 'DIALOG') {
      closeDialog(sc);
      setTimeout(returnRing, 60);
      return true;
    }
    // the top bar hidden (bar.js): Back brings it back first, then leaves full screen
    if (window.ArcadeBar && window.ArcadeBar.hidden()) { window.ArcadeBar.show(); return true; }
    // full screen: Back leaves it (the real one, or the page's own version of it in the window)
    if (document.fullscreenElement) { document.exitFullscreen(); return true; }
    const fs = document.querySelector('#fs[aria-pressed="true"]');
    if (fs) { fs.click(); return true; }
    return false;
  }
  function closeDialog(d) {
    if (typeof d.requestClose === 'function') { d.requestClose(); return; }
    if (d.dispatchEvent(new Event('cancel', { cancelable: true }))) d.close();
  }

  /* A layer just opened over the page that holds this one, by the remote: show the ring here at once. */
  function show() {
    activate();
    document.documentElement.classList.remove('tv-pointer');
    const sc = scope();
    put(first(sc));
  }

  window.ArcadeTV = { key, back, show };
})();
