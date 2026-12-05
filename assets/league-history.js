// Weekly rating history for the NFL and college football pages.
// Data: /data/<league>_history/index.json and <season>.json, built by
// build_nfl_history.py and build_cfb_history.py. "Current" leaves the live
// table from script.js in place; any other season shows the ratings as they
// stood at the end of the chosen week.
(() => {
  const $ = id => document.getElementById(id)
  const seasonSel = $('histSeason'), weekSel = $('histWeek')
  if (!seasonSel || !weekSel) return
  const league = document.querySelector('main[data-league]').getAttribute('data-league')
  const dir = `/data/${league}_history`
  const isCfb = league === 'cfb'
  const typeSel = $('leagueTypeFilter'), confSel = $('conferenceFilter')
  let liveConfOptions = null
  const liveCard = document.getElementById('teamsTable').closest('section')
  const histCard = $('historyCard')
  const filterInput = $('filter'), sortSel = $('sortBy'), rowsSel = $('rowsPerPage')
  const cache = {}
  let data = null

  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
  const logo = name => `/logos/${league}/${name.toLowerCase().trim().replace(/\s+/g, '_').replace(/[^a-z0-9_]/g, '')}.png`
  const fmtDay = d => new Date(d + 'T12:00:00Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })
  const fmtRange = w => w.s === w.e ? fmtDay(w.e) : `${fmtDay(w.s)} – ${fmtDay(w.e)}`
  const rec = r => r[2] ? `${r[0]}-${r[1]}-${r[2]}` : `${r[0]}-${r[1]}`

  async function getJSON(url) {
    if (!cache[url]) cache[url] = fetch(url, { cache: 'no-cache' }).then(r => { if (!r.ok) throw new Error(r.status); return r.json() })
    return cache[url]
  }

  function setURL() {
    const p = new URLSearchParams(location.search)
    if (seasonSel.value === 'current') { p.delete('season'); p.delete('week') }
    else { p.set('season', seasonSel.value); p.set('week', String(+weekSel.value + 1)) }
    const q = p.toString()
    history.replaceState(null, '', location.pathname + (q ? '?' + q : ''))
  }

  async function onSeason(weekWanted) {
    const s = seasonSel.value
    const live = s === 'current'
    liveCard.hidden = live ? false : true
    histCard.hidden = live
    weekSel.disabled = live
    $('h-prev').disabled = $('h-next').disabled = live
    if (live) {
      weekSel.innerHTML = '<option>Latest</option>'
      if (confSel && liveConfOptions != null) { confSel.innerHTML = liveConfOptions; liveConfOptions = null }
      setURL(); return
    }
    histCard.innerHTML = '<p class="muted">Loading…</p>'
    try { data = await getJSON(`${dir}/${s}.json`) }
    catch (e) { histCard.innerHTML = `<p class="muted">Couldn't load the ${esc(s)} season.</p>`; return }
    if (seasonSel.value !== s) return
    if (confSel) {
      if (liveConfOptions == null) liveConfOptions = confSel.innerHTML
      const was = confSel.value
      const confs = [...new Set(data.teams.map(t => t.c).filter(Boolean))].sort()
      confSel.innerHTML = '<option value="all">All Conferences</option>' + confs.map(c => `<option>${esc(c)}</option>`).join('')
      confSel.value = confs.includes(was) ? was : 'all'
    }
    weekSel.innerHTML = data.weeks.map((w, i) => `<option value="${i}">${esc(w.l)} (${fmtRange(w)})</option>`).join('')
    const n = data.weeks.length
    weekSel.value = String(weekWanted != null && weekWanted >= 0 && weekWanted < n ? weekWanted : n - 1)
    draw()
  }

  function draw() {
    if (!data || seasonSel.value === 'current') return
    setURL()
    const wi = +weekSel.value, w = data.weeks[wi], prev = wi > 0 ? data.weeks[wi - 1] : null
    $('h-prev').disabled = wi === 0
    $('h-next').disabled = wi === data.weeks.length - 1
    const hide = new Set(data.hide || [])
    const type = typeSel ? typeSel.value : 'combined', conf = confSel ? confSel.value : 'all'
    const inScope = i => {
      const t = data.teams[i]
      if (hide.has(i)) return false
      if (isCfb && type === 'fbs' && t.d !== 'FBS') return false
      if (isCfb && type === 'fcs' && t.d !== 'FCS') return false
      if (conf !== 'all' && t.c !== conf) return false
      return true
    }
    const rankOf = week => {
      const order = data.teams.map((_, i) => i).filter(inScope).sort((a, b) => week.r[b] - week.r[a])
      const m = new Map(); order.forEach((t, k) => m.set(t, k + 1)); return m
    }
    const rk = rankOf(w), prk = prev ? rankOf(prev) : null
    let rows = data.teams.map((t, i) => ({ i, t })).filter(x => inScope(x.i))
    const q = (filterInput?.value || '').trim().toLowerCase()
    if (q) rows = rows.filter(x => x.t.n.toLowerCase().includes(q) || (x.t.lg || x.t.c || '').toLowerCase().includes(q))
    if (sortSel?.value === 'team') rows.sort((a, b) => a.t.n.localeCompare(b.t.n))
    else rows.sort((a, b) => w.r[b.i] - w.r[a.i])
    const lim = +(rowsSel?.value || 0)
    if (lim > 0) rows = rows.slice(0, lim)

    const body = rows.map(({ i, t }) => {
      const before = prev ? prev.r[i] : 1000
      const d = w.r[i] - before
      const dTxt = Math.abs(d) < 0.05 ? '<span class="muted">–</span>' : `<span class="${d > 0 ? 'h-up' : 'h-down'}">${d > 0 ? '+' : '−'}${Math.abs(d).toFixed(1)}</span>`
      let mv = ''
      if (prk) { const m = prk.get(i) - rk.get(i); if (m) mv = ` <span class="${m > 0 ? 'h-up' : 'h-down'} small">${m > 0 ? '▲' : '▼'}${Math.abs(m)}</span>` }
      return `<tr><td>${rk.get(i)}${mv}</td>
        <td class="team-cell"><img src="${logo(t.n)}" alt="" class="team-logo" onerror="this.style.display='none'"><span class="team-name-text">${esc(t.n)}</span>${t.lg ? ` <span class="h-chip">${t.lg}</span>` : ''}</td>
        <td>${w.r[i].toFixed(1)}</td><td>${dTxt}</td><td>${rec(w.w[i])}</td>${isCfb ? `<td class="muted">${esc(t.c || (t.d === 'FCS' ? 'FCS' : ''))}</td>` : ''}</tr>`
    }).join('')

    const shownGame = (a, h) => !isCfb || inScope(a) || inScope(h)
    const games = w.g.filter(([a, h]) => shownGame(a, h)).map(([a, h, as, hs]) => {
      const A = data.teams[a].n, H = data.teams[h].n
      const aw = as > hs, hw = hs > as
      return `<li><span class="${aw ? 'h-win' : ''}">${esc(A)} ${as}</span> <span class="muted">at</span> <span class="${hw ? 'h-win' : ''}">${esc(H)} ${hs}</span></li>`
    }).join('')

    const leagues = [...new Set(data.teams.map(t => t.lg).filter(Boolean))]
    const startNote = isCfb ? 'FBS teams start the season at 1000 and FCS teams at 700.' + (data.season < 2001 ? ' Before 2001 only FBS teams are ranked: games between two non-FBS teams aren\'t in the record, though their games against FBS teams count.' : '') : 'Every team starts the season at 1000.'
    const lgNote = leagues.length ? ` ${leagues.map(l => l === 'AFL' ? 'AFL teams (1960–69) are rated alongside NFL teams.' : 'AAFC teams (1946–49) are rated alongside NFL teams.').join(' ')}` : ''
    histCard.innerHTML = `
      <h2>${data.season} season · ${esc(w.l)}</h2>
      <p>Ratings as they stood after games of ${fmtRange(w)}. ${startNote} Change is against the previous week.${lgNote}</p>
      <table><thead><tr><th>#</th><th>Team</th><th>Elo</th><th>Change</th><th>Record</th>${isCfb ? '<th>Conference</th>' : ''}</tr></thead>
      <tbody>${body || `<tr><td colspan="${isCfb ? 6 : 5}" class="muted">No teams match.</td></tr>`}</tbody></table>
      <h3 class="h-games-title">Results this week</h3>
      <ul class="h-games">${games}</ul>`
  }

  function step(delta) {
    const i = +weekSel.value + delta
    if (data && i >= 0 && i < data.weeks.length) { weekSel.value = String(i); draw() }
  }

  async function init() {
    let seasons = []
    try { seasons = (await getJSON(`${dir}/index.json`)).seasons || [] } catch (e) { }
    seasonSel.innerHTML = '<option value="current">Current</option>' +
      seasons.slice().sort((a, b) => b - a).map(s => `<option value="${s}">${s}</option>`).join('')
    const p = new URLSearchParams(location.search)
    const s = p.get('season')
    if (s && seasons.includes(+s)) { seasonSel.value = s; await onSeason(p.get('week') ? +p.get('week') - 1 : null) }
    else await onSeason()
  }

  seasonSel.addEventListener('change', () => onSeason())
  weekSel.addEventListener('change', draw)
  $('h-prev').addEventListener('click', () => step(-1))
  $('h-next').addEventListener('click', () => step(1))
  filterInput?.addEventListener('input', draw)
  sortSel?.addEventListener('change', draw)
  rowsSel?.addEventListener('change', draw)
  typeSel?.addEventListener('change', draw)
  confSel?.addEventListener('change', draw)
  init()
})()
