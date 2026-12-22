import { $, $$, esc, headline, HOLD, fmt, ord, when, mon, tn, ago, ahead, secs, clock, plural, G, DB, S, load, loadAll, loadShell, pull, allDatasets, state, STATE, Series, colName, unitOf, nice, sector } from './core.js';
import * as C from './charts.js';
import * as M from './motion.js';
import { READ, readS, PAGES, pageOf, chartsOf, allCharts, dsOf } from './pages.js';

const main = $('#main'), reg = new Map(); // chart id → its built config, for the details dialog
const live = a => a?.phase === 'live';
const badge = (a, link = true) => { if (!a) return ''; const [t, c] = STATE[state(a)]; return link ? `<a class="st ${c}" href="#agents/${esc(a.id)}" title="${esc(t)}">${esc(a.name)}</a>` : `<span class="st ${c}">${esc(t)}</span>` };
const agentOf = ds => G.agents[DB.get(ds)?.agent ?? G.owner[ds]];
const has = ids => ids.every(d => DB.has(d));
const since = (iso, pre = '') => `<time datetime="${esc(iso || '')}" data-ago="${esc(pre)}">${esc(pre + ago(iso))}</time>`;
const CHECK = 300; let looked = Date.now(); // seconds between looks for new data
const livePill = () => `<p class="live" title="Looks for new data every ${CHECK / 60} minutes. The ring empties until the next look." style="--for:${Math.max(1, CHECK - (Date.now() - looked) / 1e3).toFixed(0)}s">${M.ring(1 - (Date.now() - looked) / 1e3 / CHECK)}<span>${since(G.sum.updated, 'Updated ')}</span></p>`;
const RANGES = [[0, 'All'], [10, '10Y'], [5, '5Y'], [3, '3Y'], [1, '1Y']];
const seg = () => `<div class="seg" role="group" aria-label="Time range">${RANGES.map(([y, n]) => `<button type="button" data-years="${y}" aria-pressed="${C.view.years === y}">${n}</button>`).join('')}</div>`;
const head = (h1, p, extra = '') => `<div class="cover title${extra ? ' split' : ''}"><div class="wrap"><div><h1${h1 ? '' : ' class="wait"'}>${h1 ? headline(h1) : '<span class="sr">Loading</span>'}</h1>${p ? `<p>${esc(p)}</p>` : ''}</div>${extra}</div></div>`;
const safe = (f, d) => { try { return f() } catch (e) { console.warn(e.message); return d } };

/* ---------- readings ---------- */
const words = s => { if (s.years < 5) return `Only since ${mon(s.from)}`; const p = s.pct(), y = (when(s.from).match(/\d{4}/) || [''])[0]; return `${p >= 50 ? 'Higher than' : 'Lower than'} ${Math.min(99, Math.floor(p >= 50 ? p : 100 - p))}% since ${y}` };
const rowHTML = r => `<a class="rd${DB.has(r.ds) ? '' : ' wait'}" data-rid="${r.id}" href="#${r.page}/${r.chart}"><span class="n">${esc(r.n)}</span><span class="v"></span><span class="strip"></span><span class="w"></span></a>`;
// What this browser saw last time, so a reading that has moved since can say so once.
const SEEN = (() => { try { return JSON.parse(localStorage.getItem('ndu-seen')) || {} } catch { return {} } })(), then = { v: { ...SEEN.v }, t: SEEN.t || 0 }, told = new Set();
const remember = () => { try { localStorage.setItem('ndu-seen', JSON.stringify(SEEN)) } catch { } };
function setRow(el, r) {
  const s = safe(() => readS(r)); if (!s?.n) return el.remove();
  const v = $('.v', el), t = fmt(s.last, r.u), old = el._v ?? then.v[r.id], moved = old != null && fmt(old, r.u) !== t, first = el._v == null; el._v = s.last;
  el.title = `${r.n}, ${when(s.t)}${moved ? `. Was ${fmt(old, r.u)} when you last looked` : ''}`;
  if (moved && first && !told.has(r.id)) { v.textContent = t; M.seen(el, () => { if (!told.has(r.id)) { told.add(r.id); M.roll(v, t, s.last > old) } }) } else if (moved && !first) M.roll(v, t, s.last > old); else v.textContent = t;
  C.strip($('.strip', el), s); $('.w', el).textContent = words(s); (SEEN.v ||= {})[r.id] = s.last; remember();
}
const rowsIn = root => $$('[data-rid]', root).map(el => [el, READ.find(r => r.id === el.dataset.rid)]);
const fillRows = (root, ok) => rowsIn(root).map(([el, r]) => { if (DB.has(r.ds)) return setRow(el, r); return load(r.ds).catch(() => null).then(() => { if (!ok()) return; setRow(el, r); M.reveal(el) }) });
const paintSparks = root => { for (const el of $$('[data-spark]', root)) C.spark(el, readS(READ.find(r => r.id === el.dataset.spark))) };
const key = `<div class="keyline"><span><i class="a"></i>Every past reading, low to high</span><span><i></i>Median</span><span><i class="m"></i>Latest</span></div>`;

/* ---------- plates ---------- */
const plate = (c, solo) => `<figure class="plate${c.size ? ' ' + c.size : ''}${solo ? ' solo' : ''}${has(c.ds) ? '' : ' wait'}" id="${c.id}"><div class="top"><h3></h3><p class="cap"></p><div class="lg"></div></div><div class="body"></div><div class="foot"></div></figure>`;
function plates(list) { let run = 0; return list.map((c, i) => { if (c.size === 'wide') { run = 0; return plate(c) } run++; const last = !list[i + 1] || list[i + 1].size === 'wide'; return plate(c, last && run % 2) }).join('') }
function paint(c) {
  const el = document.getElementById(c.id); if (!el) return; const body = $('.body', el); let q;
  try { q = c.make() } catch (e) { console.warn(c.id, e.message); el.dataset.failed = e.message; $('h3', el).textContent = 'Waiting for data'; body.innerHTML = `<p class="none">The ${esc(c.ds.map(d => G.agents[DB.get(d)?.agent]?.name).filter(Boolean)[0] || 'owning')} agent has not published everything this chart needs yet.</p>`; return }
  delete el.dataset.failed; reg.set(c.id, { c, q }); $('h3', el).innerHTML = headline(q.title); $('.cap', el).textContent = q.sub;
  $('.lg', el).innerHTML = ''; if ((q.kind === 'line' || q.kind === 'bars') && q.series.length > 1) $('.lg', el).innerHTML = `<div class="leg${q.kind === 'line' ? ' ln' : ''}">${q.series.map((s, i) => `<span><i style="background:${s.mute ? 'var(--quiet)' : C.colour(i)}"></i>${esc(s.n)}${q.cats ? '' : ` <b>${esc(fmt(s.s.last, q.u, { d: q.d }))}</b>`}</span>`).join('')}</div>`;
  const box = document.createElement('div'); body.replaceChildren(box); q.alt = q.title + '. ' + q.sub;
  if (q.kind === 'picker') picker(box, q); else C[q.kind](box, q);
  const as = [...new Set(c.ds.map(agentOf).filter(Boolean))], up = c.ds.map(d => DB.get(d)?.updated).filter(Boolean).sort().at(-1);
  $('.foot', el).innerHTML = as.map(a => badge(a)).join('') + `${since(up, 'Updated ')}<button type="button" data-details="${c.id}">Source and data</button>`;
}
function picker(box, q) {
  const d = DB.get(q.ds); box.style.display = 'flex'; box.style.flexDirection = 'column';
  box.innerHTML = `<div class="pick"><select aria-label="Index">${d.idx.map(i => `<option ${i === q.idx ? 'selected' : ''} value="${esc(i)}">${esc(nice(i))}</option>`).join('')}</select><select aria-label="Measure">${q.cols.map(([c, n]) => `<option value="${c}">${esc(n)}</option>`).join('')}</select></div><p class="cap"></p><div class="holder"></div>`;
  const [a, b] = $$('select', box), draw = () => { const [c, n, u] = q.cols.find(x => x[0] === b.value), s = d.series(c, a.value), f = document.createElement('div'), lg = c === 'eps' || c === 'close', far = s.max > 4 * s.q(.9) && !lg; $('.cap', box).textContent = `${nice(a.value)}: ${n} ${fmt(s.last, u)} in ${mon(s.t)}, ${words(s).toLowerCase()}. Median ${fmt(s.med, u)}.${far ? ' Extreme readings run off the chart.' : ''}`; $('.holder', box).replaceChildren(f); C.line(f, { u, log: lg && s.min > 0, clip: far ? [s.min, s.q(.95) * 1.5] : null, refs: lg ? [] : [{ v: s.med, n: 'Median', left: 1 }], series: [{ n, s }], alt: `${nice(a.value)} ${n}` }) };
  a.onchange = b.onchange = draw; draw();
}

/* ---------- details dialog ---------- */
const csv = (cols, rows) => [cols, ...rows].map(r => r.map(v => v == null ? '' : /[",\n]/.test(v) ? `"${String(v).replace(/"/g, '""')}"` : v).join(',')).join('\n');
const save = (name, text) => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([text], { type: 'text/csv' })); a.download = name + '.csv'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5e3) };
const copy = (b, t) => navigator.clipboard.writeText(t).then(() => M.said(b, 'Copied'), () => M.said(b, 'Copy was blocked', false));
const metricDL = m => `<dl>${[['What it is', m.definition], ['Free source', m.free_source], ['Paid source', m.paid_source], ['History', m.history], ['Watch out for', m.gotcha], ['In Netra', m.netra], ['Also used by', m.also_used_by]].filter(x => x[1]).map(([a, b]) => `<dt>${a}</dt><dd>${esc(b)}</dd>`).join('')}</dl>`;
function details(id, from) {
  const { c, q } = reg.get(id), ds = c.ds.map(d => DB.get(d)).filter(Boolean), d = ds[0], ms = G.cat.metrics.filter(m => (c.ds.includes(m.dataset) || c.ds.includes('nifty_like_for_like') && m.dataset === 'india_co_valuations_monthly' && m.index === 'NIFTY 50') && c.cols.includes(m.column)).slice(0, 4);
  const rows = d.time ? d.rows.slice(-24).reverse() : d.rows.slice(0, 40), keep = d.columns.map((x, i) => i).filter(i => i < 2 || c.cols.includes(d.columns[i]) || d.columns.length < 9).slice(0, 9);
  const ex = c.cols[0] && d.time && d.ix[c.cols[0]] != null ? `#explore?s=${encodeURIComponent([d.id, c.cols[0], d.idx ? (d.idx.includes('NIFTY 50') ? 'NIFTY 50' : d.idx[0]) : ''].join('~'))}` : null;
  $('#dlg').innerHTML = `<div class="dlg"><button class="shut" type="button" aria-label="Close">×</button><h2 id="dlg-t">${esc(q.title)}</h2><p class="mute">${esc(q.sub)}</p>
  <div class="acts">${ex ? `<a class="btn solid" href="${esc(ex)}">Open in Explorer</a>` : ''}<button class="btn" data-a="dl">Download CSV</button><button class="btn" data-a="cp">Copy CSV</button><button class="btn" data-a="ln">Copy link to chart</button></div>
  <h3>Where it comes from</h3>${ds.map(x => { const a = G.agents[x.agent]; return `<p><b>${esc(x.title)}</b><br>${x.note ? esc(x.note) + '<br>' : ''}<span class="mute">Kept by the ${esc(a?.name || x.agent)} agent from ${esc((a?.sources || []).join('; '))}. Updated ${esc(clock(x.updated))}.</span></p>${HOLD.filter(h => h.ds === x.id && h.why && c.cols.some(k => h.c.test(k))).map(h => `<p><b>Left out of this chart:</b> ${esc(h.why)}</p>`).join('')}` }).join('')}
  ${ms.map(m => `<h3>${esc(m.metric)}</h3>${metricDL(m)}`).join('')}
  <h3>${d.time ? 'Latest readings' : 'The data'}</h3><div class="scroll"><table><thead><tr>${keep.map(i => `<th class="${i ? 'n' : ''}">${esc(i && i < d.columns.length ? colName(d.columns[i]) : colName(d.columns[0]))}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${keep.map(i => `<td class="${typeof r[i] === 'number' ? 'n' : ''}">${esc(typeof r[i] === 'number' ? fmt(r[i], unitOf(d.columns[i])) : i ? r[i] ?? '—' : when(r[i]))}</td>`).join('')}</tr>`).join('')}</tbody></table></div></div>`;
  const g = $('#dlg'); M.openFrom(g, from); g.oncancel = e => { e.preventDefault(); M.shut(g) };
  g.onclick = e => { const a = e.target.dataset.a; if (e.target.closest('a')) return g.close(); if (e.target === g || e.target.closest('.shut')) return M.shut(g); if (a === 'dl') { save(d.id, csv(d.columns, d.rows)); M.said(e.target, 'Download started') } if (a === 'cp') copy(e.target, csv(d.columns, d.rows)); if (a === 'ln') copy(e.target, location.href.split('#')[0] + `#${allCharts.find(x => x.id === id).page}/${id}`) };
}

/* ---------- metric library ---------- */
const metricRow = m => { const a = G.agents[m.owner], on = m.status === 'live'; return `<details class="mt${on ? '' : ' off'}"><summary><span>${esc(m.metric)}</span><span class="v">${on ? esc(m.latest_text) : 'Not live yet'}</span><span class="mute">${esc(on ? a?.name || '' : m.frequency)}</span></summary>${metricDL(m)}${on && m.column && !Number.isNaN(tn(m.as_of)) ? `<p style="padding:0 0 16px 30px"><a href="#explore?s=${encodeURIComponent([m.dataset, m.column, m.index || ''].join('~'))}">Plot this in Explorer</a></p>` : ''}</details>` };
const library = (secs, open) => { const by = {}; for (const m of G.cat.metrics) (by[m.section] ||= []).push(m); return Object.entries(by).filter(([s]) => !secs || secs.includes(s.slice(0, 2))).map(([s, ms]) => { const k = ms.filter(m => m.status === 'live').length; return `<details class="sec" ${open ? 'open' : ''}><summary>${esc(s.slice(3))}<span class="c"><span class="cov"><i style="width:${k / ms.length * 100}%"></i></span>${k} of ${ms.length} live</span></summary>${[...ms].sort((a, b) => (b.status === 'live') - (a.status === 'live')).map(metricRow).join('')}</details>` }).join('') };

/* ---------- Today ---------- */
const TODAY = [...new Set([...READ.map(r => r.ds), 'nifty_regime_daily', 'india_gdp_quarterly', 'india_macro_monthly', 'rates_liquidity_monthly'])];
const todayH1 = () => { const pe = readS(READ[0]), f = S('fpi_flows_monthly', 'eq_usd_bn_roll12m'), p = pe.pct(), zone = p >= 85 ? 'near the dear end of its history' : p >= 60 ? 'on the dear side of its history' : p > 40 ? 'near the middle of its history' : p > 15 ? 'on the cheap side of its history' : 'near the cheap end of its history'; return `India trades at ${fmt(pe.last, 'x')} earnings, ${zone}. Foreigners have ${f.last < 0 ? 'sold' : 'bought'} ${fmt(Math.abs(f.last), 'usdbn', { d: 0 })} in a year.` };
function todayCrew() {
  const A = G.sum.agents.filter(live), st = A.map(a => [a, state(a)]), late = st.filter(x => x[1] === 'late'), bad = st.filter(x => ['failed', 'stale', 'stuck'].includes(x[1])), k = G.cat.metrics.filter(m => m.status === 'live').length;
  return `<div class="crew"><b>${A.length} agents keep this current.</b> ${bad.length ? `${esc(bad.map(x => x[0].name).join(', '))} ${bad.length > 1 ? 'need' : 'needs'} attention.` : late.length ? `${plural(late.length, 'run is', 'runs are')} late; the rest are on time.` : 'All are on time.'} <span data-n>${k}</span> of ${G.cat.metrics.length} metrics are live. <a href="#agents">See the agents</a>${livePill()}</div>`;
}
function todayRest() {
  const all = READ.map(r => ({ r, s: safe(() => readS(r)) })).filter(x => x.s?.n), long = all.filter(x => x.s.years >= 8).map(x => ({ ...x, p: x.s.pct() }));
  const hi = long.filter(x => x.p >= 90).sort((a, b) => b.p - a.p).slice(0, 7), lo = long.filter(x => x.p <= 10).sort((a, b) => a.p - b.p).slice(0, 7);
  const mv = long.map(x => ({ ...x, z: x.s.move() })).filter(x => Math.abs(x.z) >= 1).sort((a, b) => Math.abs(b.z) - Math.abs(a.z)).slice(0, 6);
  const line = (x, t) => `<a href="#${x.r.page}/${x.r.chart}" data-x="${x.r.id}" data-at="${x.s.last}"><span>${esc(x.r.n)}<small>${esc(t)}</small></span><span class="spark" data-spark="${x.r.id}"></span><span class="v">${esc(fmt(x.s.last, x.r.u))}</span></a>`;
  const span = t => /Q/.test(t) ? 'quarter' : /-\d\d-/.test(t) ? 'reading' : 'month';
  return `<section><div class="wrap"><h2>At the edge of their range</h2><p class="sub">Out of ${long.length} readings with at least eight years of history, these are in the top or bottom tenth.</p><div class="two">${[['Unusually high', hi], ['Unusually low', lo]].map(([t, a]) => `<div class="ex"><h3>${t}</h3>${a.length ? a.map(x => line(x, words(x.s))).join('') : '<p class="mute">Nothing right now.</p>'}</div>`).join('')}</div></div></section>
    ${mv.length ? `<section><div class="wrap"><h2>What moved most in the latest reading</h2><p class="sub">Ranked by size of move against each series' own usual step.</p><div class="two">${[mv.filter((_, i) => i % 2 === 0), mv.filter((_, i) => i % 2)].map(a => `<div class="ex">${a.map(x => line(x, `From ${fmt(x.s.back(1), x.r.u)} the ${span(x.s.t)} before, ${when(x.s.t)}`)).join('')}</div>`).join('')}</div></div></section>` : ''}
    <section><div class="wrap"><h2>The chartbook</h2><div class="tiles">${PAGES.map(p => { const r = READ.find(r => r.page === p.id && r.top); return `<a class="tile" href="#${p.id}"><b>${esc(p.name)}</b><strong>${headline(safe(p.h1, p.what))}</strong><span class="spark" data-spark="${r.id}"></span><small>${esc(r.n)}. ${plural(chartsOf(p).length, 'chart')}.</small></a>` }).join('')}</div></div></section>
    <section><div class="wrap"><h2>Latest from the agents</h2>${feed(true)}</div></section>`;
}
const fillRest = () => { const el = $('#rest'); el.innerHTML = todayRest(); paintSparks(el); freshFeed(el) };
async function today(ok) {
  const ready = has(TODAY), h1 = () => { try { setH1(todayH1()) } catch { } };
  main.innerHTML = head(null, '', todayCrew()).replace('class="wait"', 'class="wait long"') +
    `<section><div class="wrap"><h2>Where India stands against its own past</h2><p class="sub">Each strip holds every reading since the series began. The marker shows where the latest one falls, and the note says how that compares with its history.</p>${key}<div class="board">${PAGES.map(p => `<div class="bk"><h3><a href="#${p.id}">${esc(p.nav)}</a></h3><div>${READ.filter(r => r.top && r.page === p.id).map(rowHTML).join('')}</div></div>`).join('')}</div></div></section>
    <div id="rest">${ready ? '' : skeleton + skeleton}</div>`;
  if (ready) { h1(); fillRows(main, ok); return fillRest() }
  loadAll([READ[0].ds, 'fpi_flows_monthly']).then(() => ok() && h1());
  await Promise.all([...fillRows(main, ok), loadAll(TODAY)]); if (!ok()) return;
  fillRest(); $('#rest').classList.add('arrive');
}
const skeleton = `<section aria-hidden="true"><div class="wrap"><div class="skb">${'<i></i>'.repeat(6)}</div></div></section>`;
const setH1 = t => { const el = $('h1', main), html = headline(t); if (el.classList.contains('wait')) { el.innerHTML = html; M.reveal(el) } else if (el.innerHTML !== html) { el.innerHTML = `<span class="arrive">${html}</span>` } };
function feed(one) { const seen = new Set(), ev = (G.sum.events || []).filter(e => one ? e.kind !== 'failure' && !seen.has(e.agent) && seen.add(e.agent) : !seen.has(e.agent + e.text) && seen.add(e.agent + e.text)).slice(0, one ? 8 : 25); return `<ul class="feed">${ev.map(e => `<li data-k="${esc(e.agent + e.t)}" data-t="${esc(e.t)}"><a class="st ${e.kind === 'failure' ? 'bad' : 'ok'}" href="#agents/${esc(e.agent)}">${esc(G.agents[e.agent]?.name || e.agent)}</a><p>${esc(e.text)}</p>${since(e.t)}</li>`).join('')}</ul>` }

// notes that arrived since this browser last looked slide in once, when they come on screen
function freshFeed(root) { const ls = $$('.feed li', root), top = Math.max(0, ...(G.sum.events || []).map(e => Date.parse(e.t) || 0)); if (!then.t) then.t = top; else for (const l of ls) if (Date.parse(l.dataset.t) > then.t && !told.has(l.dataset.k)) M.seen(l, () => { if (!told.has(l.dataset.k)) { told.add(l.dataset.k); M.tint(l) } }); if (top > (SEEN.t || 0)) { SEEN.t = top; remember() } }

/* ---------- theme page ---------- */
const themeCrew = p => { const as = [...new Set(dsOf(p).map(agentOf).filter(Boolean))]; return `<div class="crew"><b>${as.length > 1 ? `${as.length} agents feed` : 'One agent feeds'} this page</b><div class="feeds">${as.map(a => badge(a)).join('')}</div>${livePill()}</div>` };
async function theme(p, ok) {
  const ids = dsOf(p), ready = has(ids), ms = G.cat.metrics.filter(m => p.secs.includes(m.section.slice(0, 2))), k = ms.filter(m => m.status === 'live').length, h1 = () => { try { setH1(p.h1()); return true } catch { } };
  main.innerHTML = head(null, p.what, themeCrew(p)) +
    `<section><div class="wrap"><div class="hd"><div><h2>Against its own past</h2></div>${key}</div><div class="board flat">${READ.filter(r => r.page === p.id).map(rowHTML).join('')}</div></div></section>` +
    p.groups.map(([t, cs], i) => `<section><div class="wrap"><div class="hd"><div><h2>${esc(t)}</h2></div>${i ? '' : seg()}</div><div class="grid">${plates(cs)}</div></div></section>`).join('') +
    `<section><div class="wrap"><h2>Every metric behind this page</h2><p class="sub">${k === ms.length ? `All ${k} are live.` : `${k} of ${ms.length} are live. The rest have a source recipe and are waiting for an agent.`}</p><div style="margin-top:16px">${library(p.secs)}</div></div></section>`;
  M.pills(main); if (ready) { h1() || setH1(p.name); fillRows(main, ok); chartsOf(p).forEach(paint); return }
  let named = false; const name = () => { if (!named && ok()) named = h1() };
  await Promise.all([...fillRows(main, ok), ...ids.map(d => load(d).then(name, () => null)), ...chartsOf(p).map(c => loadAll(c.ds).then(() => { if (!ok()) return; paint(c); M.reveal(document.getElementById(c.id)) }))]);
  if (ok() && !named) setH1(p.name);
}

/* ---------- Agents ---------- */
const SRC = [[/NSE|nifty/i, 'NSE and Nifty Indices'], [/\bRBI\b/, 'Reserve Bank of India'], [/MOSPI/, 'MOSPI'], [/NSDL/, 'NSDL'], [/SEBI/, 'SEBI'], [/AMFI/, 'AMFI'], [/FRED/, 'FRED (St. Louis Fed)'], [/\bBIS\b/, 'BIS'], [/MSCI/, 'MSCI'], [/OECD/, 'OECD'], [/World Bank/, 'World Bank'], [/Comtrade/, 'UN Comtrade'], [/\bECB\b/, 'ECB'], [/Shiller/, 'Robert Shiller'], [/French/, 'Ken French'], [/NY Fed/, 'New York Fed'], [/dspim/, 'DSP Netra chartbook'], [/status\//, 'The agents’ own logs']];
const srcOf = a => { const t = (a.sources || []).map(s => s.replace(/\([^)]*\)/g, m => /FRED|dspim/.test(m) ? m : '')).join('; '); return SRC.filter(([r]) => r.test(t)).map(x => x[1]) };
async function agents(focus, open = []) {
  const A = G.sum.agents.filter(live), st = new Map(A.map(a => [a.id, state(a)])), n = s => [...st.values()].filter(x => s.includes(x)).length, bad = n(['failed', 'stale', 'stuck']), late = n(['late']), run = n(['running']);
  const pagesOf = a => PAGES.filter(p => dsOf(p).some(d => agentOf(d)?.id === a.id)), order = { failed: 0, stuck: 0, stale: 1, late: 2, running: 3, waiting: 4, ok: 5 };
  const srcs = SRC.map(x => x[1]).filter(s => A.some(a => srcOf(a).includes(s))), sup = (G.sum.events || []).find(e => e.agent === 'supervisor');
  const h = bad ? `${plural(bad, 'agent needs', 'agents need')} attention` : late ? `All ${A.length} agents are healthy, but ${plural(late, 'run is', 'runs are')} late` : `All ${A.length} agents are healthy and on time`;
  main.innerHTML = head(h, 'Data agents fetch and compute on a schedule. Claude agents read, check and repair. Every number on this site traces back to one of them.', `<div class="crew"><b>${run ? `${plural(run, 'agent is', 'agents are')} running now.` : 'No agent is running right now.'}</b> <span data-n>${G.sum.totals.live}</span> of ${G.cat.metrics.length} metrics are live.${livePill()}</div>`) +
    `<section><div class="wrap"><h2>From source to page</h2><p class="sub">Point at any box to trace what feeds it and what it feeds.</p><div class="flow" id="flow"><svg aria-hidden="true"></svg>
      <div><h3>Sources</h3><div class="c">${srcs.map(s => `<button type="button" class="nd" data-k="s:${esc(s)}">${esc(s)}</button>`).join('')}</div></div>
      <div><h3>Agents</h3><div class="c">${A.map(a => `<a class="nd ag" data-k="a:${a.id}" href="#agents/${a.id}"><span class="st ${STATE[st.get(a.id)][1]}">${esc(a.name)}</span><small>${a.metrics?.live ? esc(plural(a.metrics.live, 'metric')) : 'Claude'}</small></a>`).join('')}</div></div>
      <div><h3>Pages</h3><div class="c">${PAGES.map(p => `<a class="nd" data-k="p:${p.id}" href="#${p.id}">${esc(p.nav)}<small>${plural(chartsOf(p).length, 'chart')}</small></a>`).join('')}</div></div></div></div></section>
    <section><div class="wrap"><h2>The past week, run by run</h2><p class="sub">Each dot is a run. A bar marks how long a scheduled run has been overdue. GitHub often starts scheduled jobs hours late.</p>
      <div class="keyline"><span><svg width="14" height="14"><circle cx="7" cy="7" r="5" fill="var(--s1)"/></svg>Finished</span><span><svg width="14" height="14"><path d="M2 2 12 12M12 2 2 12" stroke="var(--bad)" stroke-width="3"/></svg>Failed</span><span><svg width="14" height="14"><circle cx="7" cy="7" r="4.5" fill="none" stroke="var(--mute)" stroke-width="2"/></svg>Next run</span><span><svg width="22" height="14"><path d="M0 7H22" stroke="var(--warn)" stroke-width="5"/></svg>Overdue</span></div>
      <div class="lanes"><div class="lh"><span>Agent</span><span class="trk" id="axis" style="height:20px"></span><span>Next run</span><span>Data to</span></div>${[...A].sort((a, b) => order[st.get(a.id)] - order[st.get(b.id)]).map(a => { const s = a.status || {}, gh = a.runner === 'github-actions', url = `https://github.com/${G.sum.repo}/actions/workflows/${a.workflow}`, pg = pagesOf(a), monthly = a.max_age_hours >= 720; return `<details class="lane" id="agents/${a.id}" ${focus === a.id || open.includes(a.id) ? 'open' : ''}><summary><span class="nm">${esc(a.name)}<small>${badge(a, false)}</small></span><span class="trk" data-lane="${a.id}"></span><span class="r">${esc(s.state === 'running' ? 'Running now' : monthly ? 'Next month' : s.next_run ? ahead(s.next_run) : '—').replace(/^in /, m => M.ring((Date.parse(s.next_run) - Date.now()) / (Date.parse(s.next_run) - Date.parse(s.finished))) + m)}<small>Ran ${esc(ago(s.finished))}</small></span><span class="r">${esc(s.data_through ? when(s.data_through) : '—')}</span></summary>
        <div class="in"><div><p>${esc(a.role)}</p><div class="acts">${gh ? `<a class="btn solid" href="${esc(url)}">Run it on GitHub</a>` : `<button class="btn solid" type="button" data-ask="Run the ${esc(a.name)} agent for netra-data-universe now">Copy a request for Claude</button>`}${pg.map(p => `<a class="btn" href="#${p.id}">${esc(p.nav)}</a>`).join('')}</div></div>
        <dl><dt>Schedule</dt><dd>${esc(a.schedule)}</dd><dt>Last run</dt><dd>${esc(clock(s.finished))}${s.duration_s ? `, took ${esc(secs(s.duration_s))}` : ''}</dd>${s.message ? `<dt>It said</dt><dd>${esc(s.message)}</dd>` : ''}${s.error ? `<dt>Error</dt><dd>${esc(s.error)}</dd>` : ''}${(s.warnings || []).length ? `<dt>Warnings</dt><dd>${s.warnings.map(esc).join('<br>')}</dd>` : ''}<dt>Sources</dt><dd>${esc((a.sources || []).join('; '))}</dd>${(a.datasets || []).length ? `<dt>Datasets</dt><dd data-titles="${esc(a.datasets.join(' '))}">${plural(a.datasets.length, 'dataset')}</dd>` : ''}</dl></div></details>` }).join('')}</div></div></section>
    ${sup ? `<section><div class="wrap"><h2>The Supervisor's last check</h2><p class="callout"><b>${esc(clock(sup.t))}.</b> ${esc(sup.text)}</p></div></section>` : ''}
    <section><div class="wrap"><h2>Activity</h2>${feed(false)}</div></section>`;
  flow(A, srcs, pagesOf); lanes(A);
  $$('[data-ask]').forEach(b => b.onclick = () => copy(b, b.dataset.ask)); freshFeed(main);
  const titles = l => { const dd = $('[data-titles]', l); if (dd && !dd.dataset.got) { dd.dataset.got = 1; const ids = dd.dataset.titles.split(' '); loadAll(ids).then(() => { dd.innerHTML = ids.map(d => esc(DB.get(d)?.title || d.replace(/_/g, ' '))).join('<br>') }) } };
  for (const l of $$('.lane')) { l.ontoggle = () => l.open && titles(l); if (l.open) titles(l) }
}
function flow(A, srcs, pagesOf) {
  const box = $('#flow'), svg = $('svg', box), L = A.flatMap(a => [...srcOf(a).map(s => ['s:' + s, 'a:' + a.id]), ...pagesOf(a).map(p => ['a:' + a.id, 'p:' + p.id])]), at = k => box.querySelector(`[data-k="${CSS.escape(k)}"]`);
  const draw = () => { const r = box.getBoundingClientRect(); if (getComputedStyle(svg).display === 'none') return; svg.setAttribute('viewBox', `0 0 ${r.width} ${r.height}`); svg.innerHTML = L.map(([a, b]) => { const p = at(a).getBoundingClientRect(), q = at(b).getBoundingClientRect(), x = p.right - r.left, y = p.top + p.height / 2 - r.top, X = q.left - r.left, Y = q.top + q.height / 2 - r.top, m = (x + X) / 2; return `<path data-a="${esc(a)}" data-b="${esc(b)}" d="M${x} ${y}C${m} ${y} ${m} ${Y} ${X} ${Y}"/>` }).join('') };
  const hot = k => { box.classList.toggle('hot', !!k); $$('.on', box).forEach(e => e.classList.remove('on')); if (!k) return; const on = new Set([k]), go = (f, t, s) => { const n = []; for (const l of L) if (s.has(l[f])) { n.push(l[t]); $(`path[data-a="${CSS.escape(l[0])}"][data-b="${CSS.escape(l[1])}"]`, svg)?.classList.add('on') } return new Set(n) };
    if (k[0] === 'a') { go(1, 0, new Set([k])).forEach(x => on.add(x)); go(0, 1, new Set([k])).forEach(x => on.add(x)) } else { const f = k[0] === 's' ? 0 : 1, m = go(f, 1 - f, new Set([k])); m.forEach(x => on.add(x)); go(f, 1 - f, m).forEach(x => on.add(x)) } on.forEach(x => at(x)?.classList.add('on')) };
  new ResizeObserver(draw).observe(box);
  for (const e of $$('.nd', box)) { e.onpointerenter = e.onfocus = () => hot(e.dataset.k); e.onpointerleave = e.onblur = () => hot(null) }
}
function lanes(A) {
  const now = Date.now(), D = 864e5, a = now - 7 * D, b = now + 1.2 * D;
  const draw = (el, f) => { const go = () => { const W = el.clientWidth; if (W) el.innerHTML = f(W, t => (t - a) / (b - a) * W) }; new ResizeObserver(go).observe(el); go() };
  const days = []; for (let t = Math.ceil((a + 198e5) / D) * D - 198e5; t < b; t += D) days.push(t);
  draw($('#axis'), (W, X) => `<svg>${days.map(t => X(t + D / 2) < W - 14 ? `<text x="${X(t + D / 2)}" y="14" text-anchor="middle">${new Date(t + D / 2).toLocaleDateString('en-IN', { weekday: 'short', timeZone: 'Asia/Kolkata' })}</text>` : '').join('')}</svg>`);
  for (const g of A) draw($(`[data-lane="${g.id}"]`), (W, X) => { const s = g.status || {}, nx = Date.parse(s.next_run), od = state(g) === 'late';
    return `<svg role="img" aria-label="${plural((g.runs || []).filter(r => Date.parse(r.started) > a).length, 'run')} in seven days"><path d="M0 17H${W}" class="g"/>${days.map(t => `<path d="M${X(t)} 10V24" class="g"/>`).join('')}<path d="M${X(now)} 2V32" stroke="var(--ink)"/>${od ? `<path d="M${Math.max(0, X(nx))} 17H${X(now)}" stroke="var(--warn)" stroke-width="6"/>` : ''}${nx > now && nx < b ? `<circle cx="${X(nx)}" cy="17" r="5" fill="var(--bg)" stroke="var(--mute)" stroke-width="2"/>` : ''}${(g.runs || []).filter(r => Date.parse(r.started) > a).sort((p, q) => (p.outcome !== 'ok') - (q.outcome !== 'ok')).map(r => { const x = X(Date.parse(r.started)).toFixed(1), t = `<title>${esc(clock(r.started))}: ${esc(r.outcome)}. ${esc(r.message || '')}</title>`; return r.outcome === 'ok' ? `<circle cx="${x}" cy="17" r="5.5" fill="var(--s1)" stroke="var(--bg)" stroke-width="1.5">${t}</circle>` : `<g>${t}<path d="M${x - 5} 12l10 10m0-10l-10 10" stroke="var(--bg)" stroke-width="6"/><path d="M${x - 5} 12l10 10m0-10l-10 10" stroke="var(--bad)" stroke-width="3"/></g>` }).join('')}</svg>` });
}

/* ---------- Explorer ---------- */
const X = { sel: [], idx100: false, q: '' };
const parseSel = s => s.split(',').map(p => { const [ds, c, idx] = p.split('~'); return { ds, c, idx: idx || undefined } }).filter(x => x.ds && x.c).slice(0, 4);
const hashOf = () => `#explore?s=${encodeURIComponent(X.sel.map(x => [x.ds, x.c, x.idx || ''].join('~')).join(','))}${X.idx100 ? '&m=100' : ''}${C.view.years ? '&y=' + C.view.years : ''}`;
const selName = x => { const m = G.cat.metrics.find(m => m.dataset === x.ds && m.column === x.c && (!m.index || m.index === x.idx)); return (x.idx ? nice(sector(x.idx)) + ': ' : '') + (m && !x.idx ? m.metric : colName(x.c)) };
async function explore(qs, ok) {
  const P = new URLSearchParams(qs || ''); if (P.get('s')) X.sel = parseSel(P.get('s')); if (P.has('m')) X.idx100 = true; if (P.has('y')) C.view.years = +P.get('y') || 0;
  if (!X.sel.length) X.sel = [{ ds: 'rates_liquidity_monthly', c: 'repo_rate' }, { ds: 'rates_liquidity_monthly', c: 'cpi_yoy_pct' }];
  main.innerHTML = head('Plot anything in the universe', 'Every column the agents publish. Compare up to four series, take the data, or share the exact view.') +
    `<section><div class="wrap"><div class="xp" style="margin-top:0"><div class="xl"><label class="sr" for="xq">Search series</label><input id="xq" type="search" placeholder="Search, e.g. gold, CPI, midcap" value="${esc(X.q)}"><div class="prog" id="xp" role="status" hidden><i></i><span></span></div><div class="xs" id="xs"></div></div><div><div class="chips" id="chips"></div><div class="xc">${seg()}<div class="seg" role="group" aria-label="Scale"><button type="button" data-m="0">As published</button><button type="button" data-m="1">Start at 100</button></div><button class="btn" id="xln" type="button">Copy link</button><button class="btn" id="xdl" type="button">Download CSV</button></div><div id="panels"></div><div id="xst"></div></div></div></div></section>
    <section id="library"><div class="wrap"><div class="hd"><div><h2>All ${G.cat.metrics.length} metrics</h2><p class="sub">What each one means, where to get it free, and what to watch out for.</p></div><input id="mq" type="search" aria-label="Search metrics" placeholder="Search metrics or sources"></div><div id="lib" style="margin-top:16px">${library()}</div></div></section>`;
  const draw = () => {
    const S4 = X.sel.map((x, i) => ({ ...x, i, d: DB.get(x.ds) })).filter(x => x.d && x.d.ix[x.c] != null).map(x => { if (x.d.idx && !x.d.idx.includes(x.idx)) x.idx = X.sel[x.i].idx = x.d.idx.includes('NIFTY 50') ? 'NIFTY 50' : x.d.idx.includes('India') ? 'India' : x.d.idx[0]; return { ...x, s: x.d.series(x.c, x.idx), u: unitOf(x.c), n: selName(x) } }).filter(x => x.s.n);
    $('#chips').innerHTML = S4.map(x => `<div class="chip"><i style="background:${C.colour(x.i)}"></i><span>${esc(x.n)}<small>${esc(x.d.title)}</small></span>${x.d.idx ? `<select aria-label="Which one" data-i="${x.i}">${x.d.idx.map(k => `<option value="${esc(k)}" ${k === x.idx ? 'selected' : ''}>${esc(nice(k))}</option>`).join('')}</select>` : '<span></span>'}<button class="x" type="button" data-rm="${x.i}" aria-label="Remove ${esc(x.n)}">×</button></div>`).join('') || '<p class="none">Pick a series from the list to start.</p>';
    const groups = {}; const base = S4.length ? Math.max(...S4.map(x => tn(x.s.from)), C.view.years ? Math.max(...S4.map(x => tn(x.s.t))) - C.view.years : -1e9) : 0;
    for (const x of S4) { let s = x.s; if (X.idx100) { const p = s.pts.filter(q => tn(q[0]) >= base - 1e-6), b = p[0]?.[1]; if (!(b > 0)) { x.skip = true; continue } s = new Series(p.map(q => [q[0], q[1] / b * 100])) } (groups[X.idx100 ? 'idx' : x.u] ||= []).push({ ...x, s }) }
    const gs = Object.entries(groups), sk = S4.filter(x => x.skip); $('#panels').innerHTML = gs.map(([, xs]) => `<div class="panel${gs.length === 1 ? ' one' : ''}">${xs.length > 1 || gs.length > 1 ? `<div class="leg">${xs.map(x => `<span><i style="background:${C.colour(x.i)}"></i>${esc(x.n)}</span>`).join('')}</div>` : ''}<div class="pf"></div></div>`).join('') + (gs.length > 1 ? '<p class="mute" style="margin-top:8px">Series with different units get their own chart, so neither scale misleads.</p>' : '') + (sk.length ? `<p class="mute" style="margin-top:8px">${esc(sk.map(x => x.n).join(', '))} cannot start at 100 because it begins at or below zero.</p>` : '');
    $$('.pf', main).forEach((el, k) => { const [u, xs] = gs[k]; C.line(el, { u, zero: ['pct', 'pp'].includes(u), series: xs.map(x => ({ n: x.n.length > 22 ? x.n.slice(0, 21) + '…' : x.n, s: x.s, c: C.colour(x.i) })), alt: xs.map(x => x.n).join(', ') }) });
    $('#xst').innerHTML = S4.length ? '<div class="st-t"></div>' : ''; if (S4.length) { const el = $('.st-t'); el.style.marginTop = '20px'; el.innerHTML = `<div class="scroll"><table><thead><tr><th>Full history</th><th class="n">Latest</th><th class="n">Date</th><th class="n">Percentile</th><th class="n">Median</th><th class="n">Low</th><th class="n">High</th><th class="n">From</th></tr></thead><tbody>${S4.map(x => `<tr><td>${esc(x.n)}</td><td class="n">${esc(fmt(x.s.last, x.u))}</td><td class="n">${esc(when(x.s.t))}</td><td class="n">${ord(x.s.pct())}</td><td class="n">${esc(fmt(x.s.med, x.u))}</td><td class="n">${esc(fmt(x.s.min, x.u))}</td><td class="n">${esc(fmt(x.s.max, x.u))}</td><td class="n">${esc(when(x.s.from))}</td></tr>`).join('')}</tbody></table></div>` }
    $$('[data-m]').forEach(b => b.setAttribute('aria-pressed', String(!!+b.dataset.m === X.idx100))); $$('[data-years]').forEach(b => b.setAttribute('aria-pressed', String(+b.dataset.years === C.view.years))); M.pills(main);
    $$('#xs [data-add]').forEach(b => b.setAttribute('aria-pressed', String(X.sel.some(x => x.ds + '~' + x.c === b.dataset.add)))); history.replaceState(null, '', hashOf()); $('#xdl')._s = S4;
  };
  const colBtn = (d, c) => { let v = ''; try { const s = d.series(c, d.idx ? (d.idx.includes('NIFTY 50') ? 'NIFTY 50' : d.idx.includes('India') ? 'India' : d.idx[0]) : undefined); if (!s.n) return ''; v = fmt(s.last, unitOf(c)) } catch { return '' } const k = d.id + '~' + c; return `<button type="button" data-add="${esc(k)}" aria-pressed="${X.sel.some(x => x.ds + '~' + x.c === k)}">${esc(colName(c))}<span>${esc(v)}</span></button>` };
  const listing = () => { const q = X.q.trim().toLowerCase(), ds = allDatasets().map(id => DB.get(id)).filter(d => d?.time), box = $('#xs'); if (!box) return;
    const byCol = {}; for (const m of G.cat.metrics) if (m.column) (byCol[m.dataset + '~' + m.column] ||= []).push(m.metric);
    const groups = ds.map(d => { const cs = d.columns.slice(1).filter(c => c !== 'index' && c !== 'partial_month'); const hit = !q ? cs : cs.filter(c => q.split(/\s+/).every(w => (d.title + ' ' + colName(c) + ' ' + c + ' ' + (byCol[d.id + '~' + c] || []).join(' ') + ' ' + (d.idx || []).join(' ')).toLowerCase().includes(w))); return { d, hit } }).filter(g => g.hit.length);
    const open = new Set($$('details[open]', box).map(e => e.dataset.ds)); box.innerHTML = groups.map(({ d, hit }) => `<details data-ds="${d.id}" ${q && groups.length < 6 || open.has(d.id) || !q && X.sel[0]?.ds === d.id ? 'open' : ''}><summary>${esc(ds.filter(o => o.title.split(' — ')[0] === d.title.split(' — ')[0]).length > 1 ? d.title : d.title.split(' — ')[0])}<small>${plural(hit.length, 'series', 'series')}, ${esc(G.agents[d.agent]?.name || d.agent)}</small></summary>${hit.map(c => colBtn(d, c)).join('')}</details>`).join('') || '<p class="none">Nothing matches. Try a shorter word, or a source such as NSDL.</p>' };
  // arriving from search: plot the metric if it is a series, otherwise show its entry in the library
  const want = P.get('q') && G.cat.metrics.find(m => m.metric === P.get('q')); let plotted = false; X.draw = draw; M.pills(main);
  if (want?.status === 'live' && want.column) { const d = DB.get(want.dataset) || await load(want.dataset).catch(() => null); if (!ok()) return; if (d?.time && d.ix[want.column] != null) { X.sel = [{ ds: d.id, c: want.column, idx: want.index || undefined }]; plotted = true } }
  if (!has(X.sel.map(x => x.ds))) $('#panels').innerHTML = skeleton; await loadAll(X.sel.map(x => x.ds)); if (!ok()) return; draw(); listing();
  // the list needs every dataset, so the wait shows its real progress
  const need = allDatasets().filter(d => !DB.has(d)), bar = $('#xp'); let got = 0; const step = () => { $('i', bar).style.transform = `scaleX(${got / need.length})`; $('span', bar).textContent = `Loading the full list, ${got} of ${need.length}` };
  if (need.length > 3) { bar.hidden = false; step() } Promise.all(need.map(d => load(d).catch(() => null).then(() => { got++; if (ok()) step() }))).then(() => { if (!ok()) return; bar.classList.add('bye'); setTimeout(() => { bar.hidden = true }, 250); listing() });
  $('#xq').oninput = e => { X.q = e.target.value; listing() };
  $('#xs').onclick = async e => { const b = e.target.closest('[data-add]'); if (!b) return; const [ds, c] = b.dataset.add.split('~'), i = X.sel.findIndex(x => x.ds === ds && x.c === c); if (i >= 0) X.sel.splice(i, 1); else { if (X.sel.length >= 4) X.sel.pop(); X.sel.push({ ds, c }) } await load(ds); draw() };
  $('#chips').onclick = e => { const b = e.target.closest('[data-rm]'); if (b) { X.sel.splice(+b.dataset.rm, 1); draw() } };
  $('#chips').onchange = e => { X.sel[+e.target.dataset.i].idx = e.target.value; draw() };
  main.querySelector('.xc').addEventListener('click', e => { const m = e.target.dataset.m; if (m != null) { X.idx100 = !!+m; draw() } else if (e.target.dataset.years != null) draw() });
  $('#xln').onclick = e => copy(e.target, location.href.split('#')[0] + hashOf());
  $('#xdl').onclick = e => { const s = e.target._s, ts = [...new Set(s.flatMap(x => x.s.pts.map(p => p[0])))].sort((a, b) => tn(a) - tn(b)), maps = s.map(x => new Map(x.s.pts)); M.said(e.target, 'Download started'); save('netra-' + s.map(x => x.c).join('-').slice(0, 60), csv(['date', ...s.map(x => x.n)], ts.map(t => [t, ...maps.map(m => m.get(t))]))) };
  $('#mq').oninput = e => { const q = e.target.value.trim().toLowerCase(); if (!q) { $('#lib').innerHTML = library(); return } const r = G.cat.metrics.filter(m => q.split(/\s+/).every(w => [m.metric, m.definition, m.free_source, m.gotcha, m.section].join(' ').toLowerCase().includes(w))); $('#lib').innerHTML = `<p class="mute" style="padding-bottom:10px">${plural(r.length, 'metric matches', 'metrics match')}</p>` + r.map(metricRow).join('') };
  if (P.get('q')) { const q = $('#mq'); q.value = P.get('q'); q.oninput({ target: q }); const m = $('.mt', $('#lib')); if (m) m.open = true; const to = plotted ? $('#chips') : $('#library'); if (!plotted || to.getBoundingClientRect().top > innerHeight * .6) to.scrollIntoView() }
}

/* ---------- routing ---------- */
const NAV = [['today', 'Today'], ...PAGES.map(p => [p.id, p.nav]), null, ['explore', 'Explorer'], ['agents', 'Agents']];
$('#nav').innerHTML = NAV.map(n => n ? `<a href="#${n[0]}">${esc(n[1])}</a>` : '<span class="sep"></span>').join('');
const OLD = { universe: 'today', 'control-room': 'agents', '': 'today', main: null };
let cur = '', tick = 0;
async function route(force) {
  const raw = decodeURI(location.hash.slice(1)), [path, qs] = raw.split('?'); let [id, sub] = path.split('/'); if (id in OLD) id = OLD[id]; if (!id) return; if (!pageOf[id] && !['today', 'agents', 'explore'].includes(id)) id = 'today';
  const same = cur === id && !force && !(id === 'explore' && qs), mine = same ? tick : ++tick;
  for (const a of $$('#nav a')) { const on = a.hash === '#' + id; on ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'); if (on) { const n = $('#nav'); n.scrollLeft = a.offsetLeft - n.offsetLeft - n.clientWidth / 2 + a.offsetWidth / 2; M.glide(n, a) } }
  if (!same) { cur = id; if (!force) { delete main.dataset.ready; scrollTo(0, 0) } const ok = () => mine === tick; try { await (id === 'today' ? today(ok) : id === 'agents' ? agents(sub) : id === 'explore' ? explore(qs, ok) : theme(pageOf[id], ok)) } catch (e) { if (!ok()) return; console.error(e); main.innerHTML = `<div class="wrap"><p class="load">This page could not load its data (${esc(e.message)}). Reload to try again.</p></div>` } if (!ok()) return }
  document.title = (NAV.find(n => n?.[0] === id)?.[1] || 'Today') + ' | Netra Data Universe'; main.dataset.ready = id;
  if (sub) { const el = document.getElementById(id === 'agents' ? 'agents/' + sub : sub); if (el) { if (el.tagName === 'DETAILS') el.open = true; el.scrollIntoView({ block: 'start' }) } }
}
document.addEventListener('click', e => { const y = e.target.closest('[data-years]'), d = e.target.closest('[data-details]'); if (y) { C.view.years = +y.dataset.years; $$('[data-years]').forEach(b => b.setAttribute('aria-pressed', String(+b.dataset.years === C.view.years))); M.pills(main); if (cur !== 'explore') C.redraw() } if (d) details(d.dataset.details, d) }, true);
const th = $('#theme'), dark = () => (document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme:dark)').matches ? 'dark' : 'light')) === 'dark', lab = () => th.setAttribute('aria-checked', String(dark()));
th.onclick = () => { const t = dark() ? 'light' : 'dark'; document.documentElement.dataset.theme = t; try { localStorage.setItem('theme', t) } catch { } lab(); th.classList.remove('go'); void th.offsetWidth; th.classList.add('go') }; lab();

/* ---------- search from anywhere ---------- */
const box = $('#find'), inp = $('#findI'), out = $('#findL'); let pick = 0;
const plain = s => s.toLowerCase().replace(/(\w)\/(\w)\b/g, '$1$2').replace(/[^a-z0-9.%&]+/g, ' ').trim(); // so "pe" finds P/E
function hits(q) {
  const ws = plain(q).split(' ').filter(Boolean), r = []; if (!ws.length) return r;
  const add = (n, kind, href, extra = '') => { const a = plain(n), all = a + ' ' + plain(extra), at = w => (' ' + a + ' ').includes(' ' + w + ' ') ? 0 : (' ' + a).includes(' ' + w) ? .6 : a.includes(w) ? 2 : (' ' + all).includes(' ' + w) ? 3 : 9, s = ws.map(at); if (Math.max(...s) < 9) r.push({ n, kind, href, w: s.reduce((x, y) => x + y, 0) / ws.length + (a.startsWith(ws[0]) ? 0 : .3) + (kind === 'Not live yet' ? 1.5 : kind === 'Page' ? -.2 : kind === 'Explorer' ? .5 : 0) + Math.min(a.length, 90) / 400 }) };
  for (const n of NAV) if (n) add(n[1], 'Page', '#' + n[0], pageOf[n[0]]?.what || '');
  for (const x of READ) add(x.n, pageOf[x.page].nav, `#${x.page}/${x.chart}`);
  for (const [id, { q }] of reg) { const p = allCharts.find(c => c.id === id).page; add(q.title, pageOf[p].nav, `#${p}/${id}`, q.sub) }
  for (const m of G.cat.metrics) { const c = m.column && allCharts.find(c => c.cols.includes(m.column) && (c.ds.includes(m.dataset) || m.dataset === 'india_co_valuations_monthly' && m.index === 'NIFTY 50' && c.ds.includes('nifty_like_for_like'))), on = m.status === 'live'; add(m.metric, !on ? 'Not live yet' : c ? pageOf[c.page].nav : 'Explorer', c ? `#${c.page}/${c.id}` : `#explore?q=${encodeURIComponent(m.metric)}`, m.section + ' ' + (m.definition || '')) }
  const seen = new Set(); return r.sort((a, b) => a.w - b.w).filter(x => !seen.has(x.n + x.href) && seen.add(x.n + x.href)).slice(0, 9);
}
const find = on => { box.classList.toggle('open', on); $('#findB').setAttribute('aria-expanded', String(on)); if (on) inp.focus({ preventScroll: true }); else { inp.value = ''; out.hidden = true; inp.setAttribute('aria-expanded', 'false'); inp.blur() } };
const mark = i => { const ls = $$('li[id]', out); if (!ls.length) return; pick = (i + ls.length) % ls.length; ls.forEach((l, k) => l.setAttribute('aria-selected', String(k === pick))); ls[pick].scrollIntoView({ block: 'nearest' }); inp.setAttribute('aria-activedescendant', ls[pick].id) };
$('#findB').onclick = () => find(!box.classList.contains('open'));
inp.oninput = () => { const q = inp.value.trim(), r = hits(q), was = out.hidden; out.hidden = !q; inp.setAttribute('aria-expanded', String(!!q)); out.innerHTML = r.map((x, i) => `<li id="f${i}" role="option"><a href="${esc(x.href)}" tabindex="-1"><span>${esc(x.n)}</span><small>${esc(x.kind)}</small></a></li>`).join('') || `<li class="no">Nothing matches “${esc(q)}”. Try a shorter word.</li>`; if (!was) out.style.animation = 'none'; else out.style.animation = ''; mark(0) };
inp.onkeydown = e => { if (e.key === 'Escape') find(false); else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); mark(pick + (e.key === 'ArrowDown' ? 1 : -1)) } else if (e.key === 'Enter') { const a = $('li[aria-selected=true] a', out); if (a) { e.preventDefault(); location.hash = a.getAttribute('href'); find(false) } } };
out.onclick = e => { if (e.target.closest('a')) find(false) };
document.addEventListener('pointerdown', e => { if (box.classList.contains('open') && !box.contains(e.target)) find(false) });
document.addEventListener('keydown', e => { if (e.key === '/' && !e.ctrlKey && !e.metaKey && !/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName) && !$('#dlg').open) { e.preventDefault(); find(true) } });

/* ---------- live updates: every few minutes, change only what the agents changed ---------- */
const stamp = () => { $('#stamp').textContent = `Data last updated ${clock(G.sum.updated)}.` };
const pillsLive = f => $$('.live').forEach(f);
const crewHTML = () => cur === 'today' ? todayCrew() : pageOf[cur] ? themeCrew(pageOf[cur]) : '';
let busy = false;
async function check() {
  if (busy) return; busy = true; const t0 = performance.now(); pillsLive(el => { el.classList.add('busy'); $('span', el).textContent = 'Looking for new data' });
  try {
    const got = await pull(); await new Promise(r => setTimeout(r, Math.max(0, 700 - (performance.now() - t0)))); looked = Date.now();
    const n = got.any || got.restated.length ? apply(got) : 0; if (n) { pillsLive(el => { el.classList.remove('busy'); $('span', el).textContent = `${plural(n, 'thing')} on this page just changed` }); await new Promise(r => setTimeout(r, 3500)) }
  } catch (e) { console.warn('refresh', e.message); looked = Date.now() }
  pillsLive(el => { el.outerHTML = livePill() }); stamp(); busy = false;
}
function apply({ data, restated }) {
  let n = 0; const hit = ds => ds.some(d => data.includes(d)), count = $('[data-n]', main)?.textContent;
  if (cur === 'agents') { const open = $$('.lane[open]').map(l => l.id.slice(7)), y = scrollY; agents(null, open); scrollTo(0, y); n += $$('.feed li', main).filter(l => Date.parse(l.dataset.t) > then.t).length }
  else if (cur === 'explore') { if (hit(X.sel.map(x => x.ds))) { X.draw(); n++ } }
  else {
    const crew = $('.crew', main), html = crewHTML(); if (crew) { crew.outerHTML = html; pillsLive(el => el.classList.add('busy')) }
    for (const [el, r] of rowsIn(main)) if (hit([r.ds])) { const was = $('.v', el).textContent; setRow(el, r); if ($('.v', el).textContent !== was) n++ }
    if (cur === 'today') { const was = Object.fromEntries($$('[data-x]', main).map(a => [a.dataset.x, +a.dataset.at])), notes = new Set($$('.feed li', main).map(l => l.dataset.k)); if (data.length) try { setH1(todayH1()) } catch { } fillRest(); for (const a of $$('[data-x]', main)) { const o = was[a.dataset.x], v = +a.dataset.at; if (o !== v) { if (o == null) M.tint(a); else M.roll($('.v', a), $('.v', a).textContent, v > o); n++ } } n += $$('.feed li', main).filter(l => !notes.has(l.dataset.k)).length }
    else { const p = pageOf[cur]; if (hit(dsOf(p))) try { setH1(p.h1()) } catch { } for (const c of chartsOf(p)) if (hit(c.ds)) { const el = document.getElementById(c.id), old = $('h3', el).textContent; paint(c); if ($('h3', el).textContent !== old) { M.tint($('.top', el)); n++ } } }
  }
  for (const id of restated) for (const e of $$(`a.st[href="#agents/${id}"], .nd[href="#agents/${id}"] .st, [id="agents/${id}"] .nm .st`, main)) { M.pop(e); if (cur === 'agents' && e.closest('.nm')) n++ }
  const c = $('[data-n]', main); if (c && count != null && c.textContent !== count) { M.roll(c, c.textContent, +c.textContent > +count); n++ }
  return n;
}
setInterval(() => { for (const t of $$('time[data-ago]')) t.textContent = t.dataset.ago + ago(t.getAttribute('datetime')) }, 3e4);
document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - looked > CHECK * 1e3) check() });
addEventListener('hashchange', () => route());
loadShell().then(() => { stamp(); looked = Date.now(); route(); setInterval(() => { if (!document.hidden && Date.now() - looked >= CHECK * 1e3 - 500) check() }, 5e3) }).catch(e => { main.innerHTML = `<div class="wrap"><p class="load">The data feed did not load (${esc(e.message)}). Reload to try again.</p></div>` });
window.__ndu = { reg, READ, readS, PAGES, chartsOf, check };
