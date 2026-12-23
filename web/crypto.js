// Crypto paper-trading dashboard: reads /api/crypto/dashboard.
{
  const $ = s => document.querySelector(s);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const API = (window.MPL_API || '').replace(/\/$/, '');
  const inr = v => v == null ? '—' : '₹' + Number(v).toLocaleString('en-IN', {maximumFractionDigits: 0});
  const usd = v => v == null ? '—' : Number(v).toLocaleString('en-US', {maximumSignificantDigits: 6});
  const pct = v => v == null ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%';
  const when = iso => iso ? new Date(iso).toLocaleString('en-IN', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'}) : '—';
  const md = t => (window.marked && window.DOMPurify)
    ? DOMPurify.sanitize(marked.parse(t || ''), {FORBID_TAGS: ['style','form','input','img','iframe'], FORBID_ATTR: ['style']})
    : '<pre style="white-space:pre-wrap">' + esc(t) + '</pre>';
  let loaded = false;

  function curve(points) {
    const svg = $('#curve');
    const w = svg.clientWidth || 600, h = 160;
    svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    if (!points || points.length < 2) {
      svg.innerHTML = `<text x="8" y="24" fill="currentColor" font-size="14">The curve appears after a few scans.</text>`;
      return;
    }
    const ys = points.map(p => p[1]), min = Math.min(...ys), max = Math.max(...ys), pad = (max - min) * 0.1 || 1;
    const x = i => 8 + i * (w - 16) / (points.length - 1);
    const y = v => h - 22 - (v - (min - pad)) / ((max + pad) - (min - pad)) * (h - 34);
    const d = points.map((p, i) => (i ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(p[1]).toFixed(1)).join(' ');
    svg.innerHTML = `<path d="${d}" fill="none" stroke="currentColor" stroke-width="2"/>
      <text x="8" y="${h - 4}" fill="currentColor" font-size="12">${esc(inr(min))} – ${esc(inr(max))}</text>`;
  }

  function render(d) {
    const a = d.account, s = d.stats || {};
    $('#ckpis').innerHTML = [
      ['Equity', inr(a.equity_inr), true], ['Return', pct(a.return_pct)], ['Cash', inr(a.cash_inr)],
      ['Win rate', s.win_rate_pct == null ? '—' : s.win_rate_pct + '%'], ['Trades', s.trades ?? 0],
      ['Net P&L', inr(s.net_pnl_inr)], ['Drawdown', pct(-(a.drawdown_pct || 0))], ['Profit factor', s.profit_factor ?? '—'],
    ].map(([k, v, hot]) => `<div class="kpi${hot ? ' hot' : ''}"><span>${k}</span><b>${esc(v)}</b></div>`).join('');

    const reg = d.regime || {};
    const ban = $('#cbanner');
    const msg = [reg.label ? `Market: ${reg.label} — ${reg.why}` : '', d.block ? `New trades: ${d.block}` : 'New trades: allowed'].filter(Boolean).join(' · ');
    ban.hidden = !msg; ban.textContent = msg;

    const p = d.position;
    $('#cpos').innerHTML = p ? `<article class="card" style="max-width:560px">
        <div class="ct"><div><h3>${esc(p.asset)} · open</h3><div class="px">since ${esc(when(p.opened_at))} · score ${esc(p.score)}</div></div>
        <span class="badge ${p.unrealized_inr >= 0 ? 'buy' : 'sell'}">${esc(inr(p.unrealized_inr))} (${esc(pct(p.unrealized_pct))})</span></div>
        <div class="plan"><div>Entry $<b>${usd(p.entry_usd)}</b></div><div>Now $<b>${usd(p.mark_usd)}</b></div><div>Stop $<b>${usd(p.stop_usd)}</b></div><div>Target $<b>${usd(p.target_usd)}</b></div></div>
        <div class="meta">Size ${esc(inr(p.cost_inr))}${p.breakeven ? ' · stop moved to breakeven' : ''}</div>
        <div class="meta">${esc((p.reasons || []).slice(0, 4).join(' · '))}</div></article>`
      : '<div class="empty">No open position. The bot waits for a setup scoring above 70 with at least 3 indicator groups agreeing.</div>';

    $('#cscan tbody').innerHTML = (d.scans || []).map(r => {
      const sc = r.score ?? 0, det = r.detail || {};
      return `<tr><td><b>${esc(r.asset)}</b></td><td>${usd(r.price_usd)}</td>
        <td><div style="display:flex;gap:8px;align-items:center"><span>${esc(r.score ?? '—')}</span><div class="bar"><i class="${sc > 70 ? 'q' : ''}" style="width:${Math.max(0, Math.min(100, sc))}%"></i></div></div></td>
        <td>${esc(pct(det.ret_24h_pct))}</td><td class="dec">${esc(r.decision)}</td><td>${esc(r.reason)}</td></tr>`;
    }).join('') || '<tr><td colspan="6">No scan yet.</td></tr>';

    curve(d.curve);
    $('#ctrades tbody').innerHTML = (d.trades || []).map(t => `<tr><td><b>${esc(t.asset)}</b></td><td>${esc(when(t.closed_at))}</td>
      <td>${esc(inr(t.pnl_inr))}</td><td>${t.r_multiple == null ? '—' : esc(Number(t.r_multiple).toFixed(2))}</td><td>${esc(t.exit_reason)}</td></tr>`).join('')
      || '<tr><td colspan="5">No closed trades yet.</td></tr>';
    $('#cfilt tbody').innerHTML = (d.filtered || []).slice(0, 15).map(r => `<tr><td>${esc(when(r.at))}</td><td>${esc(r.asset)}</td><td>${esc(r.score)}</td><td>${esc(r.reason)}</td></tr>`).join('')
      || '<tr><td colspan="4">Nothing filtered yet.</td></tr>';
    $('#creps').innerHTML = (d.reports || []).map((r, i) => `<details class="rep"${i ? '' : ' open'}><summary>${esc(r.session_date)}</summary><div class="dn">${md(r.markdown)}</div></details>`).join('')
      || '<div class="empty">The first report is written when the IST day ends.</div>';
    const R = d.rules || {}, C = d.circuit_breakers || {};
    $('#crules').textContent = `Spot only, one position at a time. Enter only above ${R.min_score} with ${R.min_groups}+ indicator groups agreeing and the market not risk-off. ` +
      `Risk ${R.risk_per_trade_pct}% of equity per trade, stop ${R.min_stop_pct}–${R.max_stop_pct}%, target ${R.reward_risk}R, stop to breakeven at +${R.breakeven_at_r}R, ` +
      `max position ${R.max_position_pct}% of equity. Pauses: ${C.daily_loss_pct}% daily loss, ${C.loss_streak} losses in a row, ${C.max_drawdown_pct}% drawdown. ` +
      `Fees and slippage included.`;
    $('#cstatus').textContent = a.last_tick_at ? `Last scan ${when(a.last_tick_at)} · USD/INR ${a.usd_inr ? Number(a.usd_inr).toFixed(2) : '—'}` : 'Waiting for the first scan';
  }

  async function load() {
    if (!API) return;
    let key = '';
    try { key = localStorage.getItem('mpl_key') || ''; } catch (e) {}
    try {
      const r = await fetch(API + '/api/crypto/dashboard', {headers: key ? {'X-Access-Key': key} : {}});
      if (r.status === 401) { $('#cstatus').textContent = 'Enter the access key on the Live signals tab first.'; return; }
      if (!r.ok) throw new Error('HTTP ' + r.status);
      render(await r.json());
      loaded = true;
    } catch (e) {
      $('#cstatus').textContent = 'Could not reach the API (' + e.message + ').';
    }
  }

  window.addEventListener('mpl:view', e => { if (e.detail === 'crypto') load(); });
  if (location.hash === '#crypto' || !$('#crypto').hidden) load();
  setInterval(() => { if (!document.hidden && !$('#crypto').hidden) load(); }, 60 * 1000);
  new ResizeObserver(() => { if (loaded) load(); }).observe($('#crypto'));
}
