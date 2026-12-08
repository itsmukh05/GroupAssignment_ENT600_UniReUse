/* ==========================================================================
   THEME ENGINE - applies the colour settings (brand, secondary, highlight,
   background, light/dark, roundness, text size) as CSS variables.
   * Logged-in users: theme comes from the server (window.UR_THEME) and is saved with POST /settings/theme
   * Guests: theme is kept in this browser (localStorage "ur_theme")
   Presets live in config.py (THEME_PRESETS); the look itself is in style.css.
   ========================================================================== */
(function () {
  const KEY = 'ur_theme';
  const DEF = window.UR_DEFAULT || {};
  const PRESETS = window.UR_PRESETS || {};
  const root = document.documentElement;

  function store(v) { try { return v === undefined ? localStorage.getItem(KEY) : (v === null ? localStorage.removeItem(KEY) : localStorage.setItem(KEY, v)); } catch (e) { return null; } }
  function current() {
    if (window.UR_THEME) return Object.assign({}, DEF, window.UR_THEME);
    try { const s = JSON.parse(store() || 'null'); if (s) return Object.assign({}, DEF, s); } catch (e) { /* ignore */ }
    return Object.assign({}, DEF);
  }

  function apply(t) {
    t = Object.assign({}, DEF, t);
    const dark = t.mode === 'dark' || (t.mode === 'auto' && window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches);
    const s = root.style;
    s.setProperty('--brand', t.brand);
    s.setProperty('--brand2', t.brand2);
    s.setProperty('--accent', t.accent);
    s.setProperty('--r', t.radius + 'px');
    root.style.fontSize = (16 * t.font / 100) + 'px';
    root.dataset.mode = dark ? 'dark' : 'light';
    if (dark) {
      /* dark mode keeps the brand hues but swaps surfaces and text */
      s.setProperty('--bg', '#10150f');
      s.setProperty('--card', '#1a211a');
      s.setProperty('--ink', '#eef3ea');
      s.setProperty('--mut', '#9fb09f');
      s.setProperty('--line', '#2b362b');
      s.setProperty('--nav', 'color-mix(in srgb, ' + t.brand + ' 55%, #000)');
    } else {
      s.setProperty('--bg', t.bg);
      s.setProperty('--card', '#ffffff');
      s.setProperty('--ink', '#1b2a22');
      s.setProperty('--mut', '#66736b');
      s.setProperty('--line', 'color-mix(in srgb, ' + t.brand + ' 14%, ' + t.bg + ')');
      s.setProperty('--nav', t.brand);
    }
    return t;
  }

  let theme = apply(current());
  window.URTheme = { apply: apply, current: current };
  if (window.matchMedia) matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { if (theme.mode === 'auto') apply(theme); });

  /* ---------- Settings page wiring (only runs when the page has the controls) ---------- */
  document.addEventListener('DOMContentLoaded', function () {
    const box = document.getElementById('presets');
    if (!box) return;
    const $ = id => document.getElementById(id);
    const msg = $('themeMsg');
    const fields = { brand: $('c-brand'), brand2: $('c-brand2'), accent: $('c-accent'), bg: $('c-bg') };
    let draft = Object.assign({}, current());

    function paint() {
      Object.keys(fields).forEach(k => { fields[k].value = draft[k]; });
      document.querySelectorAll('input[name=mode]').forEach(r => { r.checked = r.value === draft.mode; });
      $('radius').value = draft.radius; $('font').value = draft.font;
      document.querySelectorAll('.preset').forEach(b => b.classList.toggle('on', b.dataset.preset === draft.preset));
      theme = apply(draft);
    }
    function say(t, ok) { msg.textContent = t; msg.style.color = ok ? 'var(--brand2)' : '#c0392b'; }

    box.addEventListener('click', e => {
      const b = e.target.closest('.preset'); if (!b) return;
      const p = PRESETS[b.dataset.preset]; if (!p) return;
      draft = Object.assign({}, draft, { brand: p.brand, brand2: p.brand2, accent: p.accent, bg: p.bg, preset: b.dataset.preset });
      paint(); say('Previewing - press Save to keep it.', true);
    });
    Object.keys(fields).forEach(k => fields[k].addEventListener('input', () => { draft[k] = fields[k].value; draft.preset = 'custom'; paint(); }));
    document.querySelectorAll('input[name=mode]').forEach(r => r.addEventListener('change', () => { draft.mode = r.value; paint(); }));
    $('radius').addEventListener('input', e => { draft.radius = +e.target.value; paint(); });
    $('font').addEventListener('input', e => { draft.font = +e.target.value; paint(); });

    $('saveTheme').addEventListener('click', async () => {
      store(JSON.stringify(draft));
      if (document.body.dataset.auth === '1') {
        try {
          const csrf = (document.querySelector('meta[name=csrf]') || {}).content || '';
          const r = await fetch('/settings/theme', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify(draft) });
          if (!r.ok) throw new Error(r.status);
          window.UR_THEME = draft; say('Saved to your account ✔ - it follows you to every device.', true);
        } catch (e) { say('Saved in this browser, but could not reach the server.', false); }
      } else { say('Saved in this browser ✔', true); }
    });
    $('resetTheme').addEventListener('click', async () => {
      draft = Object.assign({}, DEF); store(null); window.UR_THEME = null; paint();
      if (document.body.dataset.auth === '1') {
        try {
          const csrf = (document.querySelector('meta[name=csrf]') || {}).content || '';
          await fetch('/settings/theme', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify({ reset: true }) });
        } catch (e) { /* ignore */ }
      }
      say('Back to the default colours.', true);
    });
    paint();
  });
})();
