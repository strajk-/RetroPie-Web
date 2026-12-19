/* Hiding the top bar (.tb) of the main page and of the controller page: its button sits next to full screen, and the
   picture takes the room. The way back, for every kind of input: a faint tab at the top edge (click or tap it), the
   mouse at the very top of the window, Esc on a keyboard (Esc can never be an arcade key: the Controls page uses
   it to cancel), and the TV remote: Back (before it leaves full screen), or the arrows onto the tab. Remembered on
   this device. tv.js asks window.ArcadeBar whether the bar is hidden. */
(function () {
  'use strict';
  const KEY = 'arcade.barHidden';
  const bar = document.querySelector('.tb'), fs = document.getElementById('fs');
  if (!bar || !fs || window.ArcadeBar) return;

  const hide = document.createElement('button');
  hide.type = 'button';
  hide.className = 'tbtn ico';
  hide.id = 'bar-hide';
  hide.title = 'Hide the bar (the tab at the top or Esc brings it back)';
  hide.setAttribute('aria-label', 'Hide the bar');
  hide.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16"/><path d="M7 16l5-5 5 5"/></svg>';
  fs.after(hide);

  const tab = document.createElement('button');
  tab.type = 'button';
  tab.className = 'tb-tab';
  tab.id = 'bar-tab';
  tab.title = 'Show the bar (Esc)';
  tab.setAttribute('aria-label', 'Show the bar');
  tab.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10l5 5 5-5"/></svg>';
  tab.hidden = true;
  document.body.append(tab);

  const hidden = () => document.body.classList.contains('bar-off');
  // ring: a keyboard or the remote did it. Shown again, the focus (the remote's ring) is on the hide button; hidden,
  // it rests nowhere, so the tab stays faint while a game runs: the next arrow brings the ring back (in full screen
  // the tab is all there is, so it lands there).
  function set(off, ring) {
    if (off === hidden()) return;
    const had = document.activeElement;
    document.body.classList.toggle('bar-off', off);
    tab.hidden = !off;
    try { localStorage.setItem(KEY, off ? '1' : '0'); } catch (e) {}
    dispatchEvent(new Event('resize'));                    // pages that size the picture themselves follow
    if (off && had && bar.contains(had)) had.blur();
    if (!off && ring) hide.focus();
  }
  // a click has a click count; the remote's OK and the keyboard's Enter don't
  hide.addEventListener('click', ev => set(true, ev.detail === 0));
  tab.addEventListener('click', ev => set(false, ev.detail === 0));
  addEventListener('keydown', ev => {
    if (ev.key !== 'Escape' || !hidden() || ev.defaultPrevented) return;
    if (document.querySelector('dialog[open]')) return;     // Esc closes that first
    set(false, true);
  });
  addEventListener('mousemove', ev => {
    if (hidden() && ev.clientY <= 1 && !document.querySelector('dialog[open]')) set(false, false);
  });

  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  if (saved === '1') set(true, false);

  window.ArcadeBar = { hidden, show: () => set(false, true) };
})();
