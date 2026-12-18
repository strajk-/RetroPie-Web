// The Admin Panel pages, usually shown as a layer over the main page (page.html?embed=1 in a frame), which stays
// as it is behind them: full screen, the stream. There "← Panel" becomes Close, the tabs change pages inside the
// layer without adding steps to the tab's history (so the phone's back button still closes the layer at once),
// and Esc closes it. A page that uses Esc itself (cancelling a step) calls preventDefault on that key press.
// A page with unsaved changes defines keepOpen() (true: stay); the main page asks it before closing the layer.
// adminTop() is the window to send a signed-out user to the sign-in page from: the whole window, not the layer.
(function () {
  'use strict';
  const EMBED = window.parent !== window && new URLSearchParams(location.search).get('embed') === '1';
  window.adminTop = () => (EMBED ? window.top : window);
  if (!EMBED) return;
  const close = () => parent.postMessage({ t: 'page-close' }, location.origin);
  function wire() {
    const back = document.querySelector('.adminbar a.back');
    if (back) { back.textContent = '✕ Close'; back.addEventListener('click', ev => { ev.preventDefault(); close(); }); }
    document.querySelectorAll('.adminnav a[href]').forEach(a => a.addEventListener('click', ev => {
      ev.preventDefault();
      if (a.getAttribute('aria-current') !== 'page') location.replace(a.getAttribute('href') + '?embed=1');
    }));
    // registered once the page's own handlers are, so theirs run first and can keep Esc for themselves
    addEventListener('keydown', ev => {
      if (ev.key !== 'Escape' || ev.defaultPrevented || document.querySelector('dialog[open]')) return;
      if (ev.target.closest && ev.target.closest('select')) return;
      close();
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', wire); else wire();
})();
