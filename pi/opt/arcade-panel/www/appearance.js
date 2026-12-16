// The panel's name, logo, tab icon and accent colour, as administrators set them on the Appearance page.
// Every page loads this from /auth/appearance.js (reachable before signing in, for the sign-in page) in its
// <head>. It applies the last known values at once from localStorage, so nothing flashes, then asks the
// server for the current ones. Marked elements: [data-app-name] gets the name, img[data-app-logo] the logo,
// [data-default-logo] is hidden while a logo is set. Titles ending in "Arcade" get the name instead.
(function () {
  'use strict';
  const KEY = 'arcade.appearance';
  let latest = null;
  try { latest = JSON.parse(localStorage.getItem(KEY)); } catch (e) {}

  function lighter(hex, t) {             // mix with white: t = 0 keeps the colour, 1 is white
    const n = parseInt(hex.slice(1), 16), c = [n >> 16, (n >> 8) & 255, n & 255];
    return '#' + c.map(v => Math.round(v + (255 - v) * t).toString(16).padStart(2, '0')).join('');
  }

  function apply(a) {
    if (!a) return;
    const root = document.documentElement;
    if (/^#[0-9a-f]{6}$/i.test(a.accent || '')) {
      root.style.setProperty('--accent', a.accent);
      root.style.setProperty('--accent-hi', lighter(a.accent, 0.1));
      root.style.setProperty('--accent2', lighter(a.accent, 0.25));
    }
    const name = a.name || 'Arcade';
    if (root.dataset.baseTitle === undefined) root.dataset.baseTitle = document.title;
    document.title = root.dataset.baseTitle.replace(/Arcade$/, name);
    let icon = document.querySelector('link[rel="icon"]');
    if (!icon) { icon = document.createElement('link'); icon.rel = 'icon'; document.head.appendChild(icon); }
    if (a.icon && icon.getAttribute('href') !== a.icon) icon.href = a.icon;
    document.querySelectorAll('[data-app-name]').forEach(el => { el.textContent = name; });
    document.querySelectorAll('img[data-app-logo]').forEach(img => {
      if (a.logo) { if (img.getAttribute('src') !== a.logo) img.src = a.logo; img.hidden = false; }
      else { img.hidden = true; img.removeAttribute('src'); }
    });
    document.querySelectorAll('[data-default-logo]').forEach(el => { el.style.display = a.logo ? 'none' : ''; });
  }

  function use(a) {
    if (!a) return;
    latest = a;
    try { localStorage.setItem(KEY, JSON.stringify(a)); } catch (e) {}
    apply(a);
  }

  window.arcadeAppearance = { apply, use, current: () => latest };
  apply(latest);                                   // colours and title before the page draws
  document.addEventListener('DOMContentLoaded', () => apply(latest));
  fetch('/auth/appearance', { cache: 'no-store' }).then(r => r.ok ? r.json() : null).then(use).catch(() => {});
})();
