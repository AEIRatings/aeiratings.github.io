// Season results on the predictions pages: every completed game this season,
// the pick AEI made from the ratings both teams carried into it, and whether
// it was right. Reads data/<league>_results.csv (kept by results_log.py in
// the daily workflows) and fills <section id="results"> on the page.
(function () {
  const section = document.getElementById('results');
  if (!section) return;
  const league = document.querySelector('main').getAttribute('data-league');
  const SETS = league === 'wvb';

  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const logo = team => `/logos/${league === 'nfl' ? 'nfl' : 'cfb'}/${team.toLowerCase().trim().replace(/\s+/g, '_').replace(/[^a-z0-9_]/g, '')}.png`;
  const dayLabel = d => {
    const [y, m, dd] = d.split('-').map(Number);
    return new Date(Date.UTC(y, m - 1, dd)).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
  };
  // Same formula as the upcoming games above: road win chance from the two Elo ratings.
  const roadWin = (r, h) => 1 / (1 + Math.pow(10, (h - r) / 400));

  function parse(text) {
    const lines = text.trim().split('\n');
    const head = lines.shift().split(',').map(h => h.trim().replace(/^﻿/, ''));
    return lines.map(l => {
      const v = l.split(','), o = {};
      head.forEach((h, i) => { o[h] = (v[i] || '').trim(); });
      return o;
    }).filter(g => g.date && g['away team'] && g['home team']);
  }

  // NFL picks come from the prediction model (data/nfl_model.csv, written by
  // nfl_model.py); the ratings shown stay the plain AEI ones.
  let model = {};
  const shiftDay = (d, n) => { const [y, m, dd] = d.split('-').map(Number); return new Date(Date.UTC(y, m - 1, dd + n)).toISOString().slice(0, 10); };
  const modelProb = g => {
    for (const n of [0, -1, 1]) {
      const p = model[`${shiftDay(g.date, n)}|${g['away team']}|${g['home team']}`];
      if (p !== undefined) return p;
    }
  };

  function enrich(g) {
    const ae = parseFloat(g['away elo']), he = parseFloat(g['home elo']);
    const as = parseInt(g['away score'], 10), hs = parseInt(g['home score'], 10);
    const mp = modelProb(g);
    const pr = mp !== undefined ? mp : roadWin(ae, he);
    const pickAway = pr > 0.5;
    // A team still at exactly 1000 (the starting rating) gets no pick,
    // unless the prediction model gave one.
    const noPick = mp !== undefined ? pr === 0.5 : (ae === 1000 || he === 1000 || ae === he);
    const decided = as !== hs && !noPick;
    return { ...g, ae, he, as, hs, pr, pickAway, noPick, pickProb: pickAway ? pr : 1 - pr,
             decided, right: decided && (as > hs) === pickAway };
  }

  function record(list) {
    const d = list.filter(g => g.decided), r = d.filter(g => g.right).length;
    const brier = d.length ? d.reduce((s, g) => s + ((g.as > g.hs ? 1 : 0) - g.pr) ** 2, 0) / d.length : 0;
    return { n: d.length, r, w: d.length - r, pct: d.length ? (r / d.length * 100).toFixed(1) : '–', brier };
  }

  function side(team, elo, score, won, home) {
    return `<span class="team-cell${home ? ' home-team' : ''}">
        <img src="${logo(team)}" alt="" class="team-logo" onerror="this.style.display='none'">
        <span class="team-name-text"${won ? ' style="font-weight:700"' : ''}>${esc(team)}</span>
        <span class="elo">(${elo.toFixed(0)})</span>
        <span class="res-score${won ? ' won' : ''}">${score}</span>
      </span>`;
  }

  function gameRow(g) {
    const pick = g.pickAway ? g['away team'] : g['home team'];
    const verdict = !g.decided ? '<span class="res-push">Tie</span>'
      : g.right ? '<span class="res-ok">✓ Right</span>' : '<span class="res-bad">✗ Wrong</span>';
    const mid = g.noPick ? `<span class="at-separator res-mid"><span class="res-pct">No pick</span></span>` : `<span class="at-separator res-mid">
          <img src="${logo(pick)}" class="team-logo" style="width:20px;height:20px;margin-bottom:2px" alt="" onerror="this.style.display='none'">
          <span class="res-pct" title="AEI's pick and its chance before the game">${(g.pickProb * 100).toFixed(1)}%</span>
          ${verdict}
        </span>`;
    return `<div class="game res-game">
        ${side(g['away team'], g.ae, g.as, g.as > g.hs, false)}
        ${mid}
        ${side(g['home team'], g.he, g.hs, g.hs > g.as, true)}
      </div>`;
  }

  function render(games) {
    if (!games.length) { section.innerHTML = '<h2>Season results</h2><p>No completed games yet this season.</p>'; return; }
    const days = [...new Set(games.map(g => g.date))].sort().reverse();
    const season = record(games);
    const last7 = record(games.filter(g => g.date >= days[Math.min(6, days.length - 1)]));
    const conf = record(games.filter(g => g.pickProb >= 0.7));
    // Accuracy after initialization: leave out the first four weeks, while
    // ratings are still settling from the preseason values. The season starts
    // on the first day with at least a quarter of the busiest day's games, so
    // an opener or an early tournament on its own doesn't start the clock.
    const perDay = {};
    games.forEach(g => { perDay[g.date] = (perDay[g.date] || 0) + 1; });
    const busiest = Math.max(...Object.values(perDay));
    const start = Object.keys(perDay).sort().find(d => perDay[d] >= busiest / 4);
    const [sy, sm, sd] = start.split('-').map(Number);
    const cut = new Date(Date.UTC(sy, sm - 1, sd + 28)).toISOString().slice(0, 10);
    const cutLabel = new Date(cut + 'T00:00:00Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
    const init = record(games.filter(g => g.date >= cut));
    section.innerHTML = `
      <h2>Season results</h2>
      <div class="res-kpis">
        <div><b>${season.r}–${season.w}</b><span>picks right–wrong</span></div>
        <div><b>${season.pct}%</b><span>season accuracy</span></div>
        <div title="Games since ${cutLabel}: leaves out the first four weeks, while ratings are still settling"><b>${init.n ? init.pct + '%' : '–'}</b><span>after first 4 weeks (${init.r}–${init.w})</span></div>
        <div><b>${last7.pct}%</b><span>last ${Math.min(7, days.length)} game days (${last7.r}–${last7.w})</span></div>
        <div><b>${conf.n ? conf.pct + '%' : '–'}</b><span>when AEI gave 70%+ (${conf.r}–${conf.w})</span></div>
        <div><b>${season.brier.toFixed(3)}</b><span>Brier score</span></div>
      </div>
      <div class="row small" style="margin-top:14px">
        <label for="resDay">Select day</label>
        <select id="resDay">${days.map(d => `<option value="${d}">${dayLabel(d)}</option>`).join('')}</select>
        <span class="muted" id="resDayRec"></span>
      </div>
      <div id="resList"></div>`;
    const sel = document.getElementById('resDay');
    const show = () => {
      const list = games.filter(g => g.date === sel.value).sort((a, b) => (a.right === b.right ? b.pickProb - a.pickProb : a.right ? 1 : -1));
      const rec = record(list);
      document.getElementById('resDayRec').textContent = `${rec.r}–${rec.w} that day`;
      document.getElementById('resList').innerHTML = `<div class="game-day">${list.map(gameRow).join('')}</div>`;
    };
    sel.addEventListener('change', show);
    show();
  }

  const modelLoad = league !== 'nfl' ? Promise.resolve() :
    fetch('../data/nfl_model.csv', { cache: 'no-cache' })
      .then(r => (r.ok ? r.text() : ''))
      .then(t => { if (t) parse(t).forEach(m => { model[`${m.date}|${m['away team']}|${m['home team']}`] = parseFloat(m['away prob']); }); })
      .catch(() => {});
  modelLoad
    .then(() => fetch(`../data/${league}_results.csv`, { cache: 'no-cache' }))
    .then(r => { if (!r.ok) throw new Error(r.status); return r.text(); })
    .then(t => render(parse(t).map(enrich)))
    .catch(() => { section.innerHTML = '<h2>Season results</h2><p>Results are not available yet.</p>'; });
})();
