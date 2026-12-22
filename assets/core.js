// Data loading, dates, numbers and the small statistics every page uses.
export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];
export const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* ---------- numbers ---------- */
const group = (v, d, loc) => Math.abs(v).toLocaleString(loc, { minimumFractionDigits: d, maximumFractionDigits: d });
const auto = v => { const a = Math.abs(v); return a >= 100 ? 0 : a >= 10 ? 1 : 2 };
// unit → [prefix, suffix, decimals, locale]
const UNITS = {
  pct: ['', '%', 1], pp: ['', ' pp', 1], x: ['', 'x', 1], usd: ['$', '', 0], usd1: ['$', '', 1], inr: ['₹', '', 0, 'en-IN'], inr2: ['₹', '', 2, 'en-IN'],
  usdbn: ['$', 'bn', 1], usdtn: ['$', 'tn', 1], cr: ['₹', ' cr', 0, 'en-IN'], lcr: ['₹', ' lakh cr', 1, 'en-IN'], idx: ['', '', 1], n: ['', '', 0], n2: ['', '', 2], mth: ['', ' months', 1], sd: ['', ' sd', 1], num: ['', '', null]
};
export function fmt(v, u = 'num', { d, sign } = {}) {
  if (v == null || Number.isNaN(v)) return '—';
  const [p, s, dd, loc] = UNITS[u] || UNITS.num, k = d ?? dd ?? auto(v), t = group(v, k, loc || 'en-US');
  const zero = Number(Math.abs(v).toFixed(k)) === 0;
  return (zero ? '' : v < 0 ? '−' : sign ? '+' : '') + p + t + s;
}
export const ord = n => { n = Math.round(n); const t = n % 100; return n + (t >= 11 && t <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] || 'th')) };
export const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;

/* ---------- dates: "2026", "2026-11", "2026-11-30", "2026Q3", "CY2025", "FY26", "2025-26" ---------- */
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const memo = new Map();
export function tn(t) {
  if (memo.has(t)) return memo.get(t);
  let m, v = NaN; const s = String(t);
  if (m = s.match(/^(\d{4})-(\d\d)-(\d\d)/)) v = +m[1] + (+m[2] - 1 + (+m[3] - 1) / 31) / 12;
  else if (m = s.match(/^(\d{4})Q(\d)$/)) v = +m[1] + (+m[2] * 3 - 1) / 12;
  else if (m = s.match(/^(\d{4})-(\d\d)$/)) v = +m[1] + (+m[2] - 1) / 12;
  else if (m = s.match(/^(?:CY)?(\d{4})$/)) v = +m[1];
  else if (m = s.match(/^FY(\d\d|\d{4})$/)) v = m[1].length === 4 ? +m[1] : 2000 + +m[1];
  memo.set(t, v); return v;
}
export function when(t, short) {
  const s = String(t); let m;
  if (m = s.match(/^(\d{4})-(\d\d)-(\d\d)/)) return short ? `${+m[3]} ${MON[m[2] - 1]}` : `${+m[3]} ${MON[m[2] - 1]} ${m[1]}`;
  if (m = s.match(/^(\d{4})Q(\d)$/)) { const a = (m[2] - 1) * 3; return short ? `${MON[a + 2]} ${m[1].slice(2)}` : `${MON[a]}–${MON[a + 2]} ${m[1]}` }
  if ((m = s.match(/^(\d{4})-(\d\d)$/)) && +m[2] >= 1 && +m[2] <= 12) return `${MON[m[2] - 1]} ${short ? m[1].slice(2) : m[1]}`;
  return s;
}
export const mon = t => when(String(t).slice(0, 7));
const span = s => s < 90 ? `${Math.max(0, Math.round(s))} s` : s < 5400 ? `${Math.round(s / 60)} min` : s < 172800 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} days`;
export const ago = t => t ? span((Date.now() - Date.parse(t)) / 1e3) + ' ago' : 'never';
export const ahead = t => { const s = (Date.parse(t) - Date.now()) / 1e3; return s >= 0 ? 'in ' + span(s) : 'was due ' + span(-s) + ' ago' };
export const secs = span;
// titles: keep dates such as "Jul–Sep 2026" on one line
export const headline = s => esc(s).replace(/\b(?:[A-Z][a-z]{2}–)?[A-Z][a-z]{2} \d{4}\b/g, m => `<span class="nb">${m}</span>`);
export const clock = t => t ? new Date(t).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata' }) + ' IST' : '—';

/* ---------- a series and its place in its own history ---------- */
export class Series {
  constructor(pts) { this.pts = pts; this.v = pts.map(p => p[1]) }
  get n() { return this.pts.length }
  get last() { return this.v[this.n - 1] }
  get t() { return this.pts[this.n - 1]?.[0] }
  get from() { return this.pts[0]?.[0] }
  get years() { return tn(this.t) - tn(this.from) }
  back(k) { return this.v[this.n - 1 - k] }
  get max() { return Math.max(...this.v) }
  get min() { return Math.min(...this.v) }
  q(p) { const s = this._s ||= [...this.v].sort((a, b) => a - b), i = (s.length - 1) * p, k = Math.floor(i); return s[k] + ((s[k + 1] ?? s[k]) - s[k]) * (i - k) }
  get med() { return this.q(.5) }
  pct(x = this.last) { let a = 0, b = 0; for (const v of this.v) { if (v < x) a++; else if (v === x) b++ } return 100 * (a + b / 2) / this.n }
  rankHigh(x = this.last) { return 1 + this.v.filter(v => v > x).length }
  yearAgo() { const g = tn(this.t) - 1; let b = null; for (const p of this.pts) if (Math.abs(tn(p[0]) - g) < .05 && (!b || Math.abs(tn(p[0]) - g) < Math.abs(tn(b[0]) - g))) b = p; return b?.[1] }
  after(t) { return new Series(this.pts.filter(p => tn(p[0]) >= tn(t))) }
  streak(test) { let k = 0; for (let i = this.n - 1; i >= 0 && test(this.v[i]); i--) k++; return k }
  move() { const d = this.v.slice(1).map((x, i) => x - this.v[i]); if (d.length < 24) return 0; const m = d.reduce((a, b) => a + b, 0) / d.length, sd = Math.sqrt(d.reduce((a, b) => a + (b - m) ** 2, 0) / d.length); return sd ? (d.at(-1) - m) / sd : 0 }
}

/* ---------- datasets ---------- */
export const DB = new Map();
const wait = new Map();
export const G = { cat: null, sum: null, agents: {}, owner: {}, stamp: '' };
const getJSON = (p, fresh) => fetch(p + (fresh ? '?t=' + Math.floor(Date.now() / 6e4) : G.stamp ? '?v=' + G.stamp : '')).then(r => { if (!r.ok) throw new Error(`${p} answered ${r.status}`); return r.json() });

// Readings held back because the source data is wrong there. Each has a reason, shown in "Source and data".
// Delete a line once the agent that owns the series has been fixed.
export const HOLD = [
  { ds: 'market_structure_signals_monthly', c: /pe_premium_to_nifty50/, drop: t => t < '2021-03', why: 'NSE moved P/E to consolidated earnings in March 2021. That changed the midcap P/E far more than the Nifty’s, so earlier premiums (up to 285%) can’t be compared with today’s.' }
];
export class Dataset {
  constructor(j) { Object.assign(this, j);
    // "2001-02" is a fiscal year here but February everywhere else, so relabel it
    if (j.columns[0] === 'fiscal_year') this.rows = j.rows.map(r => ['FY' + (+r[0].slice(0, 4) + 1), ...r.slice(1)]);
    this.ix = Object.fromEntries(j.columns.map((c, i) => [c, i])); this.time = !Number.isNaN(tn(this.rows[0]?.[0])); this.idx = 'index' in this.ix ? [...new Set(j.rows.map(r => r[this.ix.index]))] : null; this._c = new Map() }
  series(col, idx) {
    const k = col + '|' + (idx ?? ''); if (this._c.has(k)) return this._c.get(k);
    const c = this.ix[col], ii = this.ix.index, pp = this.ix.partial_month; if (c == null) throw new Error(`${this.id} has no column ${col}`);
    const h = HOLD.filter(h => h.ds === this.id && h.c.test(col));
    const s = new Series(this.rows.filter(r => typeof r[c] === 'number' && (idx == null || r[ii] === idx) && !(pp != null && r[pp]) && !h.some(x => x.drop(r[0], r[c]))).map(r => [r[0], r[c]]));
    this._c.set(k, s); return s;
  }
  // rows as objects; latest() keeps only the newest period of a panel
  objs() { return this.rows.map(r => Object.fromEntries(this.columns.map((c, i) => [c, r[i]]))) }
  latest(need) { const o = this.objs(), k = this.columns[0]; let t = null; for (const r of o) if ((!need || r[need] != null) && (t == null || r[k] > t)) t = r[k]; return o.filter(r => r[k] === t) }
}

// Nifty 50 on one earnings basis. NSE moved P/E from standalone to consolidated earnings on 31-Mar-2021;
// the factor comes from the Valuation agent's own yearly table, so the two always agree.
async function likeForLike() {
  const [v, y] = await Promise.all([load('india_co_valuations_monthly'), load('india_co_eps_yearly')]);
  const row = y.objs().find(r => r.period === 'CY2020'), k = row.eps_consolidated_basis / row.eps_as_published;
  const o = v.objs().filter(r => r.index === 'NIFTY 50' && r.pe != null), eps = o.map(r => r.month < '2021-03' ? r.eps * k : r.eps);
  const rows = o.map((r, i) => { const pe = r.close / eps[i]; return [r.month, r.close, eps[i], i >= 12 ? (eps[i] / eps[i - 12] - 1) * 100 : null, pe, r.pb, r.implied_roe_pct, r.div_yield_pct, 100 / pe, r.india_10y_gsec_pct == null ? null : 100 / pe - r.india_10y_gsec_pct] });
  return { id: 'nifty_like_for_like', title: 'Nifty 50 on one earnings basis — monthly', agent: v.agent, freq: 'M', updated: v.updated, factor: k,
    note: `NSE moved its P/E from standalone to consolidated earnings on 31-Mar-2021. Earlier EPS is multiplied by ${k.toFixed(4)} and earlier P/E divided by the same factor, so the whole history is on a consolidated basis. P/B and ROE are as published.`,
    columns: ['month', 'close', 'eps', 'eps_yoy_pct', 'pe', 'pb', 'implied_roe_pct', 'div_yield_pct', 'earnings_yield_pct', 'ey_minus_10y_pp'], rows };
}
const VIRTUAL = { nifty_like_for_like: likeForLike };
export function load(id) {
  if (!wait.has(id)) wait.set(id, (VIRTUAL[id] ? VIRTUAL[id]() : getJSON(`data/series/${id}.json`)).then(j => { const d = new Dataset(j); DB.set(id, d); return d }));
  return wait.get(id);
}
export const loadAll = ids => Promise.all([...new Set(ids)].map(id => load(id).catch(e => { console.warn(id, e.message); return null })));
export const S = (ds, col, idx) => { const d = DB.get(ds); if (!d) throw new Error('not loaded: ' + ds); return d.series(col, idx) };
export const D = ds => { const d = DB.get(ds); if (!d) throw new Error('not loaded: ' + ds); return d };
export const allDatasets = () => [...new Set(['nifty_like_for_like', ...G.sum.agents.flatMap(a => a.datasets || []), ...G.cat.metrics.map(m => m.dataset).filter(Boolean)])];

export async function loadShell(fresh) {
  const s = await getJSON('status/summary.json', true); G.sum = s; G.agents = Object.fromEntries(s.agents.map(a => [a.id, a])); G.stamp = Date.parse(s.updated) || '';
  if (!G.cat || fresh) G.cat = await getJSON('data/catalog.json');
  // who keeps which dataset, known before any dataset is downloaded
  G.owner = { nifty_like_for_like: 'valuation' }; for (const m of G.cat.metrics) if (m.dataset) G.owner[m.dataset] ??= m.owner; for (const a of s.agents) for (const d of a.datasets || []) G.owner[d] = a.id;
}

/* ---------- agent state ---------- */
export function state(a) {
  const s = a?.status || {}, H = 36e5, now = Date.now();
  if (!a || a.phase === 'planned') return 'planned';
  if (s.state === 'running') return now - Date.parse(s.started) > 90 * 6e4 ? 'stuck' : 'running';
  if (s.state === 'failed') return 'failed';
  if (!s.last_success) return 'waiting';
  if (now - Date.parse(s.last_success) > a.max_age_hours * H) return 'stale';
  // monthly agents stop once their edition is in, so a passed "next run" is not lateness
  if (a.max_age_hours < 720 && s.next_run && now - Date.parse(s.next_run) > H) return 'late';
  return 'ok';
}
export const STATE = { ok: ['On time', 'ok'], late: ['Run is late', 'warn'], running: ['Running now', 'run'], stale: ['Stale', 'bad'], failed: ['Failed', 'bad'], stuck: ['Stuck', 'bad'], waiting: ['Awaiting first run', 'mute'], planned: ['Planned', 'mute'] };

/* ---------- names for raw columns ---------- */
const WORD = { usdinr: 'USD/INR', avg: 'average', yoy: 'YoY', cpi: 'CPI', iip: 'IIP', gdp: 'GDP', usd: 'US$', inr: '₹', fpi: 'FPI', fdi: 'FDI', mf: 'MF', aum: 'AUM', etf: 'ETF', eps: 'EPS', pe: 'P/E', pb: 'P/B', roe: 'ROE', ebitda: 'EBITDA', pat: 'PAT', reer: 'REER', neer: 'NEER', bis: 'BIS', us: 'US', ez: 'Euro area', uk: 'UK', cape: 'CAPE', vix: 'VIX', dii: 'DII', fii: 'FII', nse: 'NSE', mtf: 'MTF', ecb: 'ECB', boj: 'BoJ', bs: 'balance sheet', g3: 'G3', m2: 'M2', m3: 'M3', tga: 'TGA', cd: 'C/D', ca: 'Current account', nri: 'NRI', iip_: 'IIP', msme: 'MSME', nbfc: 'NBFC', smid: 'SMID', psu: 'PSU', it: 'IT', fmcg: 'FMCG', tri: 'TRI', n50: 'Nifty 50', n500: 'Nifty 500', dma200: '200-DMA', '200dma': '200-DMA', '50dma': '50-DMA', oecd: 'OECD', cli: 'leading indicator', acwi: 'ACWI', em: 'EM', pctile: 'percentile', '12m': '12M', '4q': '4Q', '5y': '5Y', '3y': '3Y', '10y': '10Y', '20y': '20Y', '1y': '1Y', '2y': '2Y', '3m': '3M', '6m': '6M', hs84: 'HS 84', gscpi: 'GSCPI', ppi: 'PPI', oas: 'spread', hy: 'High-yield', aaa: 'AAA', msf: 'MSF', sdf: 'SDF', repo: 'repo', bn: 'bn', pa: 'a year', capex: 'capex', cagr: 'CAGR', pnfs: 'private non-financial', gfcf: 'investment (GFCF)', pfce: 'consumption (PFCE)', gfce: 'government (GFCE)', erp: 'ERP', ath: 'peak', wacr: 'WACR', vrr: 'VRR', far: 'FAR', xm: 'ex-merger' };
const SUFFIX = [[/_lakh_cr$/, 'lcr'], [/_cr$/, 'cr'], [/_usd_bn_saar$|_usd_bn$|_bn_usd$/, 'usdbn'], [/_usd_mn$|_usd_mn_saar$/, 'num'], [/_pctile$/, 'n'], [/_pct$/, 'pct'], [/_pct_gdp(_bis|_calc)?$/, 'pct'], [/_pp$/, 'pp'], [/_x$/, 'x'], [/^pe$|^pe_/, 'x'], [/^(pb|cape|tr_cape)$/, 'x'], [/_rate$/, 'pct'], [/_usd_oz/, 'usd']];
export const unitOf = c => SUFFIX.find(([r]) => r.test(c))?.[1] || 'num';
const TAIL = /_(pct|pp|usd_bn_saar|usd_bn|lakh_cr|cr|x)$/;
export const colName = c => { const t = c.replace(TAIL, '').split('_').map(w => WORD[w] || w).join(' '); return t[0].toUpperCase() + t.slice(1) };
export const nice = s => String(s).toLowerCase().replace(/\b[a-z]/g, c => c.toUpperCase()).replace(/\b(It|Fmcg|Cpse|Psu|Smid)\b/g, w => w.toUpperCase()).replace('Equal Weight', 'EW').replace(' And ', ' and ');
export const sector = s => String(s).replace('Automobile and Auto Components', 'Autos').replace('Fast Moving Consumer Goods', 'FMCG').replace('Information Technology', 'IT').replace(/Oil,? Gas (&|and) Consumable Fuels/, 'Oil & gas').replace('Media Entertainment & Publication', 'Media').replace('Media, Entertainment and Publication', 'Media').replace('Construction Materials', 'Cement & materials').replace('Metals & Mining', 'Metals').replace('Metals and Mining', 'Metals').replace('Financial Services', 'Financials').replace('Telecommunication', 'Telecom').replace('Consumer Durables', 'Consumer durables').replace('Consumer Services', 'Consumer services').replace('Capital Goods', 'Capital goods').replace('All ex-financials', 'All except financials');

/* ---------- in-place refresh: ask for the summary, then fetch again only what the agents that ran have touched ---------- */
const FROM = { nifty_like_for_like: ['india_co_valuations_monthly', 'india_co_eps_yearly'] };
async function reload(id) {
  const old = DB.get(id); wait.delete(id);
  try { const d = await load(id); return JSON.stringify(d.rows) !== JSON.stringify(old.rows) } catch { DB.set(id, old); wait.set(id, Promise.resolve(old)); return false }
}
export async function pull() {
  const was = G.sum.updated, ran = Object.fromEntries(G.sum.agents.map(a => [a.id, a.status?.finished + '|' + a.status?.state])), states = Object.fromEntries(G.sum.agents.map(a => [a.id, state(a)]));
  await loadShell(); const restated = G.sum.agents.filter(a => state(a) !== states[a.id]).map(a => a.id);
  if (G.sum.updated === was) return { data: [], restated, any: false };
  await loadShell(true);
  const ids = G.sum.agents.filter(a => ran[a.id] !== a.status?.finished + '|' + a.status?.state).flatMap(a => a.datasets || []).filter(d => DB.has(d)), hit = await Promise.all(ids.map(reload)), data = ids.filter((_, i) => hit[i]);
  for (const [v, src] of Object.entries(FROM)) if (DB.has(v) && src.some(d => data.includes(d)) && await reload(v)) data.push(v);
  return { data, restated, any: true };
}
