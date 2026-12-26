// Live signals view: reads the engine's latest results from the API.
{
  const $ = s => document.querySelector(s);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const API = (window.MPL_API || '').replace(/\/$/, '');
  const LABEL = {strong_buy:'Strong buy', buy:'Buy', hold:'Hold', sell:'Sell', strong_sell:'Strong sell'};
  const num = v => v == null || v === '' ? '—' : Number(v).toLocaleString('en-IN', {maximumFractionDigits: 2});
  let key = '';
  try { key = localStorage.getItem('mpl_key') || ''; } catch (e) {}

  // Tabs
  const VIEWS = ['live', 'crypto', 'lab'];
  const show = v => {
    VIEWS.forEach(x => { $('#' + x).hidden = x !== v; $('#v-' + x).setAttribute('aria-pressed', x === v); });
    if (location.hash !== '#' + v) history.replaceState(null, '', '#' + v);
    window.dispatchEvent(new CustomEvent('mpl:view', {detail: v}));
  };
  VIEWS.forEach(x => $('#v-' + x).addEventListener('click', () => show(x)));
  window.MPL_SHOW = show;
  setTimeout(() => show(VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'live'), 0);

  const ago = iso => {
    if (!iso) return '';
    const m = Math.round((Date.now() - new Date(iso)) / 60000);
    if (m < 1) return 'just now';
    if (m < 60) return m + ' min ago';
    const h = Math.round(m / 60);
    return h < 24 ? h + ' h ago' : new Date(iso).toLocaleString('en-IN', {dateStyle: 'medium', timeStyle: 'short'});
  };

  const md = text => {
    if (window.marked && window.DOMPurify)
      return DOMPurify.sanitize(marked.parse(text || ''), {FORBID_TAGS: ['style','form','input','button','select','textarea','img','iframe'], FORBID_ATTR: ['style','color','bgcolor']});
    return '<p>' + esc(text) + '</p>';
  };

  function card(q, d) {
    const a = q.analysis || {}, m = q.metrics || {}, p = a.plan || {};
    const list = xs => (xs && xs.length) ? '<ul>' + xs.slice(0, 3).map(x => `<li>${esc(x)}</li>`).join('') + '</ul>' : '';
    const deep = d ? `<details><summary>Today's NSE research note · ${esc(d.analysis?.verdict || '')}</summary>
      <div class="dn">${md(d.analysis?.markdown)}</div>
      <div class="srcs">${(d.analysis?.sources || []).filter(s => /^https:\/\//.test(s.url)).slice(0, 6)
        .map(s => `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title || new URL(s.url).hostname)}</a>`).join(' · ')}</div>
      <div class="meta">Written ${esc(ago(d.created_at))}</div></details>` : '';
    const ch = m.change_pct;
    return `<article class="card">
      <div class="ct"><div><h3>${esc(q.symbol)}</h3>
        <div class="px">₹${num(q.price)} <span>${ch == null ? '' : (ch >= 0 ? '+' : '') + num(ch) + '%'}</span></div></div>
        <span class="badge ${esc(q.signal)}">${esc(LABEL[q.signal] || q.signal)}${q.confidence != null ? ' · ' + esc(q.confidence) + '%' : ''}</span></div>
      <p class="hl">${esc(a.headline || '')}</p>
      <div class="plan"><div>Entry<b>${num(p.entry)}</b></div><div>Stop<b>${num(p.stop_loss)}</b></div><div>Target<b>${num(p.target)}</b></div><div>R:R<b>${num(p.risk_reward)}</b></div></div>
      <div class="meta">${m.live && m.live.vwap ? 'VWAP ' + num(m.live.vwap) + ' · ' : ''}${m.live && m.live.delivery_pct ? 'Delivery ' + num(m.live.delivery_pct) + '% · ' : ''}RSI ${num(m.rsi14)} · Trend ${esc(m.trend?.daily || '—')} / ${esc(m.trend?.weekly || '—')} · ${esc(a.pattern && a.pattern !== 'none clear' ? a.pattern : 'Rule-based read')}</div>
      ${a.watch?.length ? '<b style="font-size:14px">Watch</b>' + list(a.watch) : ''}
      ${a.risks?.length ? '<b style="font-size:14px">Risks</b>' + list(a.risks) : ''}
      <div class="meta">Updated ${esc(ago(q.created_at))} · prices as of ${esc(m.as_of || '—')}</div>
      ${deep}</article>`;
  }

  async function load() {
    if (!API) { $('#status').textContent = 'Set the API address in config.js'; return; }
    const slow = setTimeout(() => { $('#status').textContent = 'Waking the server — the free plan sleeps when idle, this takes up to a minute…'; }, 3000);
    try {
      const r = await fetch(API + '/api/latest', {headers: key ? {'X-Access-Key': key} : {}});
      clearTimeout(slow);
      if (r.status === 401) {
        $('#keyrow').hidden = false;
        $('#status').textContent = key ? 'That key did not work.' : 'Enter the access key to see signals.';
        return;
      }
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const data = await r.json();
      $('#keyrow').hidden = true;
      const deep = Object.fromEntries((data.deep || []).map(d => [d.symbol, d]));
      const q = data.quick || [];
      $('#cards').innerHTML = q.length ? q.map(x => card(x, deep[x.symbol])).join('')
        : '<div class="empty">No signals yet. The engine runs every 30 minutes on market days (09:15–15:30 IST), or start it by hand from GitHub → Actions → Analysis engine → Run workflow.</div>';
      const lr = data.last_run;
      $('#status').textContent = lr ? `Last run ${ago(lr.finished_at || lr.started_at)} · ${lr.status}${lr.note && lr.note.startsWith('Market closed') ? ' · market closed' : ''}` : 'Waiting for the first run';
    } catch (e) {
      clearTimeout(slow);
      $('#status').textContent = 'Could not reach the API (' + e.message + '). Retrying in a minute.';
    }
  }

  $('#keygo').addEventListener('click', () => {
    key = $('#akey').value.trim();
    try { localStorage.setItem('mpl_key', key); } catch (e) {}
    load();
  });
  load();
  setInterval(() => { if (!document.hidden) load(); }, 5 * 60 * 1000);
}
