// The Admin Panel pages, usually shown as a layer over the main page (page.html?embed=1 in a frame), which stays
// as it is behind them: full screen, the stream. There "← Panel" becomes Close, the tabs change pages inside the
// layer without adding steps to the tab's history (so the phone's back button still closes the layer at once),
// and Esc closes it. A page that uses Esc itself (cancelling a step) calls preventDefault on that key press.
// A page with unsaved changes defines keepOpen() (true: stay); the main page asks it before closing the layer.
// adminTop() is the window to send a signed-out user to the sign-in page from: the whole window, not the layer.
// adminAsk({ title, text, yes, no }) asks before something that cannot be taken back, in the page itself: the
// browser's own confirm() can end up hidden in full screen and in the app. It resolves true for the yes button;
// the other button, Esc, the remote's Back and a click beside it answer no. adminClose() closes the layer.
(function () {
  'use strict';
  const EMBED = window.parent !== window && new URLSearchParams(location.search).get('embed') === '1';
  window.adminTop = () => (EMBED ? window.top : window);
  window.adminAsk = ({ title, text = '', yes, no = 'Cancel' }) => new Promise(resolve => {
    const d = document.createElement('dialog');
    d.className = 'ask';
    d.setAttribute('aria-labelledby', 'admin-ask-title');
    d.innerHTML = '<h3 id="admin-ask-title"></h3><p></p><div class="acts"><button type="button" class="primary"></button>' +
      '<button type="button"></button></div>';
    d.querySelector('h3').textContent = title;
    const p = d.querySelector('p');
    p.textContent = text;
    p.hidden = !text;
    const [ok, cancel] = d.querySelectorAll('button');
    ok.textContent = yes;
    cancel.textContent = no;
    let answer = false;
    ok.onclick = () => { answer = true; d.close(); };
    cancel.onclick = () => d.close();
    d.addEventListener('click', ev => {          // beside it: on the backdrop, which counts as the dialog itself
      const r = d.getBoundingClientRect();
      if (ev.target === d && (ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom)) d.close();
    });
    d.addEventListener('close', () => { d.remove(); resolve(answer); });
    document.body.append(d);
    d.showModal();
    cancel.focus();                              // the safe answer first, also for the TV remote's ring
  });
  window.adminClose = () => {};
  if (!EMBED) return;
  const close = () => parent.postMessage({ t: 'page-close' }, location.origin);
  window.adminClose = close;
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
