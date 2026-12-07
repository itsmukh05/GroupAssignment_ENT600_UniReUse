(function () {
  const csrf = (document.querySelector('meta[name=csrf]') || {}).content || '';
  const loggedIn = document.body.dataset.auth === '1';
  const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));

  /* ---------- notifications: bell badge + toasts ---------- */
  const badge = document.getElementById('bell-badge');
  const toasts = document.getElementById('toasts');
  const baseTitle = document.title;
  function toast(item) {
    const a = document.createElement('a');
    a.className = 'toast'; a.href = item.url;
    a.innerHTML = '<b>🔔 ' + esc(item.who) + ' · ' + esc(item.title) + '</b><span>' + esc(item.text) + '</span>';
    toasts.appendChild(a);
    setTimeout(() => a.remove(), 7000);
  }
  async function pollNotify() {
    try {
      const d = await (await fetch('/api/notify')).json();
      if (badge) { badge.textContent = d.count > 99 ? '99+' : d.count; badge.style.display = d.count ? 'flex' : 'none'; }
      document.title = d.count ? '(' + d.count + ') ' + baseTitle : baseTitle;
      const ids = (d.items || []).map(i => i.id);
      let last = sessionStorage.getItem('ur_last');
      if (last === null) { sessionStorage.setItem('ur_last', String(ids.length ? Math.max(...ids) : 0)); return; }
      last = parseInt(last, 10);
      (d.items || []).filter(i => i.id > last).reverse().forEach(i => { if (location.pathname !== i.url) toast(i); });
      if (ids.length && Math.max(...ids) > last) sessionStorage.setItem('ur_last', String(Math.max(...ids)));
    } catch (e) { /* offline - ignore */ }
  }
  if (loggedIn) { pollNotify(); setInterval(pollNotify, 5000); }

  /* ---------- live chat feed ---------- */
  const msgs = document.getElementById('msgs');
  if (msgs && msgs.dataset.feed) {
    msgs.scrollTop = msgs.scrollHeight;
    let sig = msgs.dataset.sig;
    setInterval(async () => {
      try {
        const d = await (await fetch(msgs.dataset.feed)).json();
        const typing = msgs.contains(document.activeElement) && /INPUT|TEXTAREA/.test(document.activeElement.tagName);
        if (d.sig !== sig && !typing) {
          const nearBottom = msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 80;
          msgs.innerHTML = d.html; sig = d.sig;
          if (nearBottom) msgs.scrollTop = msgs.scrollHeight;
        }
      } catch (e) { /* ignore */ }
    }, 3000);
  }

  /* ---------- AI assistant ---------- */
  const fab = document.getElementById('ai-fab'), panel = document.getElementById('ai-panel');
  if (fab) {
    const log = document.getElementById('ai-log'), form = document.getElementById('ai-form'), input = document.getElementById('ai-input');
    const md = t => esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\*(.+?)\*/g, '<i>$1</i>').replace(/`(.+?)`/g, '<code>$1</code>');
    function add(text, who) { const d = document.createElement('div'); d.className = 'ai-m ' + who; d.innerHTML = md(text); log.appendChild(d); log.scrollTop = log.scrollHeight; }
    function chips(list) {
      if (!list || !list.length) return;
      const w = document.createElement('div'); w.className = 'ai-chips';
      list.forEach(c => { const b = document.createElement('button'); b.type = 'button'; b.textContent = c; b.onclick = () => { w.remove(); ask(c); }; w.appendChild(b); });
      log.appendChild(w); log.scrollTop = log.scrollHeight;
    }
    async function ask(text) {
      add(text, 'me');
      const typing = document.createElement('div'); typing.className = 'ai-m bot'; typing.textContent = '…'; log.appendChild(typing);
      try {
        const r = await fetch('/api/assistant', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf}, body: JSON.stringify({message: text})});
        const d = await r.json(); typing.remove(); add(d.reply || 'Sorry, something went wrong.', 'bot'); chips(d.chips);
      } catch (e) { typing.remove(); add('I could not reach the server. Please try again.', 'bot'); }
    }
    let greeted = false;
    function toggle() {
      panel.classList.toggle('open');
      if (panel.classList.contains('open') && !greeted) {
        greeted = true;
        add('Hi! 👋 I\'m the UniReUse assistant. Ask me how selling, offers, swaps, deals or email verification work.', 'bot');
        chips(['How do I sell?', 'How do swaps work?', 'How do I cancel a deal?', 'I didn\'t get the email code']);
      }
      if (panel.classList.contains('open')) input.focus();
    }
    fab.onclick = toggle; document.getElementById('ai-close').onclick = toggle;
    form.onsubmit = e => { e.preventDefault(); const t = input.value.trim(); if (t) { input.value = ''; ask(t); } };
  }
})();
