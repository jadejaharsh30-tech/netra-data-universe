// Small SVG/HTML chart kit. Every chart: one axis, one unit, text in ink, colour only on marks.
import { $, $$, esc, fmt, tn, when, ord } from './core.js';
export const view = { years: 0 }; // 0 = full history
const COL = ['var(--s1)', 'var(--s2)', 'var(--s3)', 'var(--s4)'];
const live = new Map();
const ro = new ResizeObserver(es => { for (const e of es) live.get(e.target)?.() });
const mount = (el, draw) => { live.set(el, draw); ro.observe(el); draw() };
export const redraw = () => { for (const [el, d] of live) if (el.isConnected) d(); else { ro.unobserve(el); live.delete(el) } };

function ticks(lo, hi, n = 4) {
  const raw = (hi - lo) / n || 1, p = 10 ** Math.floor(Math.log10(raw)), m = raw / p, st = (m < 1.5 ? 1 : m < 3 ? 2 : m < 7 ? 5 : 10) * p, o = [];
  for (let v = Math.ceil(lo / st - 1e-9) * st; v <= hi + st * 1e-6; v += st) o.push(Math.abs(v) < st * 1e-9 ? 0 : v);
  return { o, st };
}
const logTicks = (lo, hi) => { const o = []; for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) for (const k of [1, 2, 5]) { const v = k * 10 ** e; if (v >= lo && v <= hi) o.push(v) } return o.length > 6 ? o.filter(v => /^[15]/.test(String(v / 10 ** Math.floor(Math.log10(v))))) : o };
const axisFmt = (u, st) => v => { const d = st >= 1 || st === 0 ? 0 : Math.min(3, Math.ceil(-Math.log10(st) - 1e-9)); return v === 0 && u !== 'pct' && u !== 'x' ? '0' : u === 'lcr' ? fmt(v, 'inr', { d }) : u === 'pp' || u === 'sd' || u === 'mth' ? fmt(v, 'num', { d }) : fmt(v, u, { d }) };

function timeTicks(a, b, W) {
  const Y = b - a, max = Math.max(3, Math.floor(W / 64)), o = [];
  if (Y > 3) { const st = [1, 2, 3, 5, 10, 20, 25, 50].find(s => Y / s <= max) || 50; for (let y = Math.ceil(a / st) * st; y <= b; y += st) o.push([y, String(y)]) }
  else { const st = [1, 2, 3, 6, 12].find(s => Y * 12 / s <= max) || 12; for (let m = Math.ceil(a * 12 / st - 1e-6) * st; m <= b * 12 + 1e-6; m += st) { const y = Math.floor(m / 12 + 1e-9), k = Math.round(m - y * 12); o.push([m / 12, when(`${y}-${String(k + 1).padStart(2, '0')}`, true)]) } }
  return o;
}
function tipBox(el) { let t = $('.tip', el); if (!t) { t = document.createElement('div'); t.className = 'tip'; t.hidden = true; el.append(t) } return t }
function placeTip(t, x, y, W) { t.hidden = false; const w = t.offsetWidth; t.style.left = Math.max(0, Math.min(W - w, x - w / 2)) + 'px'; t.style.top = Math.max(0, y - t.offsetHeight - 12) + 'px' }
const row = (c, n, v) => `<div><i style="background:${c}"></i><span>${esc(n)}</span><b>${esc(v)}</b></div>`;

/* ---------- line ----------
 cfg: series [{n, s:Series, mute}], u, zero, fill, log, clip:[lo,hi], refs:[{v,n}], band:[lo,hi,n], breaks:[{t,n}], step */
export function line(el, cfg) {
  el.classList.add('fig'); el.tabIndex = 0; el.setAttribute('role', 'img'); el.setAttribute('aria-label', cfg.alt || '');
  mount(el, () => {
    const W = el.clientWidth, H = el.clientHeight; if (!W) return;
    const all = cfg.series.filter(q => q.s.n), end = Math.max(...all.map(q => tn(q.s.t))), beg = view.years ? end - view.years : -Infinity;
    const ser = all.map((q, i) => ({ ...q, c: q.c || (q.mute ? 'var(--quiet)' : COL[i % 4]), p: q.s.pts.filter(p => tn(p[0]) >= beg - 1e-6) })).filter(q => q.p.length);
    if (!ser.length) return;
    const x0 = Math.min(...ser.map(q => tn(q.p[0][0]))), x1 = end, vals = ser.flatMap(q => q.p.map(p => p[1]));
    let lo = Math.min(...vals), hi = Math.max(...vals);
    for (const r of cfg.refs || []) if (r.fit !== false) { lo = Math.min(lo, r.v); hi = Math.max(hi, r.v) }
    if (cfg.zero || cfg.fill) { lo = Math.min(lo, 0); hi = Math.max(hi, 0) }
    if (cfg.clip) { lo = Math.max(lo, cfg.clip[0]); hi = Math.min(hi, cfg.clip[1]) }
    let tk, st = 0; if (cfg.log) { lo *= .94; hi *= 1.06; tk = logTicks(lo, hi) } else { const pad = (hi - lo) * .05 || Math.abs(hi) * .05 || 1; if (lo !== 0) lo -= pad; if (hi !== 0) hi += pad; const q = ticks(lo, hi, H < 230 ? 3 : 5); tk = q.o; st = q.st }
    const af = cfg.log ? v => fmt(v, cfg.u, { d: v < 10 ? 1 : 0 }) : axisFmt(cfg.u, st), lab = tk.map(af), L = Math.max(...lab.map(s => s.length)) * 6.9 + 10;
    const named = ser.length > 1 && W >= 620, R = named ? Math.min(170, Math.max(...ser.map(q => q.n.length)) * 7.5 + 14) : 10, T = 10, B = 24;
    const X = t => L + (tn(t) - x0) / (x1 - x0 || 1) * (W - L - R), f = cfg.log ? Math.log : v => v, Y = v => T + (1 - (f(v) - f(lo)) / (f(hi) - f(lo))) * (H - T - B);
    let g = '', lbl = '';
    if (cfg.band) g += `<rect x="${L}" width="${W - L - R}" y="${Y(Math.min(hi, cfg.band[1]))}" height="${Math.max(0, Y(Math.max(lo, cfg.band[0])) - Y(Math.min(hi, cfg.band[1])))}" fill="var(--wash)"/><text x="${L + 6}" y="${Y(cfg.band[1]) + 14}" class="an">${esc(cfg.band[2])}</text>`;
    tk.forEach((v, i) => { g += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" class="${v === 0 && lo < 0 ? 'z' : 'g'}"/><text x="${L - 7}" y="${Y(v) + 4}" text-anchor="end" class="ax">${esc(lab[i])}</text>` });
    for (const [t, s] of timeTicks(x0, x1, W - L - R)) { const x = L + (t - x0) / (x1 - x0 || 1) * (W - L - R); if (x < L + 8 && s.length > 4 || x > W - R - 6 && !named) continue; g += `<line x1="${x}" x2="${x}" y1="${H - B}" y2="${H - B + 4}" class="z"/><text x="${x}" y="${H - 6}" text-anchor="middle" class="ax">${esc(s)}</text>` }
    for (const r of cfg.refs || []) if (r.v >= lo && r.v <= hi) {
      // put the label where the lines leave it the most room, above or below the reference
      const lw = r.n.length * 6.6 + 8, pts = ser.flatMap(q => q.p.map(p => [X(p[0]), Y(p[1])])), y = Y(r.v); let best = [-1, L + 6, -5];
      for (let i = 0; i < 24; i++) for (const [dy, a, b] of [[-5, y - 19, y], [15, y, y + 19]]) { const x = L + 6 + (W - L - R - lw - 10) * i / 23; if (a < T || b > H - B) continue; let c = 1e9; for (const [px, py] of pts) if (px > x - 6 && px < x + lw + 6) c = Math.min(c, py < a ? a - py : py > b ? py - b : 0); if (c > best[0] + 1) best = [c, x, dy] }
      lbl += `<text x="${best[1]}" y="${y + best[2]}" class="an halo">${esc(r.n)}</text>`; g += `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" class="ref"/>`;
    }
    for (const b of cfg.breaks || []) if (tn(b.t) > x0) { const x = X(b.t), rt = x > W * .62; g += `<line x1="${x}" x2="${x}" y1="${T}" y2="${H - B}" class="ref"/><text x="${x + (rt ? -5 : 5)}" y="${T + 11}" text-anchor="${rt ? 'end' : 'start'}" class="an halo">${esc(b.n)}</text>` }
    const id = 'k' + Math.random().toString(36).slice(2, 8); g += `<clipPath id="${id}"><rect x="${L - 1}" y="${T}" width="${W - L - R + 8}" height="${H - T - B + 1}"/></clipPath><g clip-path="url(#${id})">`;
    for (const q of [...ser].reverse()) {
      // lift the pen across missing stretches instead of drawing a line through them
      const gaps = q.p.slice(1).map((p, i) => tn(p[0]) - tn(q.p[i][0])).sort((a, b) => a - b), jump = Math.max(.2, 3.2 * (gaps[gaps.length >> 1] || 1)); let d = '', a = '', x0s;
      q.p.forEach((p, i) => { const x = X(p[0]).toFixed(1), y = Y(p[1]).toFixed(1), cut = !i || tn(p[0]) - tn(q.p[i - 1][0]) > jump; if (cut) { if (i) a += `V${Y(0)}H${x0s}Z`; x0s = x } const s = cut ? `M${x} ${y}` : `L${x} ${y}`; d += s; a += s });
      if (cfg.fill && ser.length === 1) g += `<path d="${a}V${Y(0)}H${x0s}Z" fill="${q.c}" opacity=".13"/>`;
      g += `<path d="${d}" fill="none" stroke="${q.c}" stroke-width="${q.mute ? 1.4 : 2}" stroke-linejoin="round"/>`;
    }
    g += '</g>';
    const ends = ser.map(q => ({ q, x: X(q.p.at(-1)[0]), y: Math.max(T, Math.min(H - B, Y(q.p.at(-1)[1]))) }));
    for (const e of ends) if (!e.q.mute) g += `<circle cx="${e.x}" cy="${e.y}" r="4.5" fill="${e.q.c}" stroke="var(--bg)" stroke-width="2"/>`;
    if (named) { const o = [...ends].sort((a, b) => a.y - b.y); o.forEach((e, i) => { e.ly = i ? Math.max(e.y, o[i - 1].ly + 15) : e.y }); const over = o.at(-1).ly - (H - B); if (over > 0) for (let i = o.length - 1, lim = H - B; i >= 0; i--) { o[i].ly = Math.min(o[i].ly, lim); lim = o[i].ly - 15 } for (const e of o) g += `<text x="${W - R + 10}" y="${e.ly + 4}" class="nm">${esc(e.q.n)}</text>` }
    let svg = $('svg', el); if (!svg) { svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); el.prepend(svg) }
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.innerHTML = g + lbl + `<line class="hv" y1="${T}" y2="${H - B}" visibility="hidden"/>`;
    const tip = tipBox(el), lead = ser.reduce((a, b) => b.p.length > a.p.length ? b : a), hv = $('.hv', svg); let cur = lead.p.length - 1;
    const show = i => { cur = Math.max(0, Math.min(lead.p.length - 1, i)); const t = lead.p[cur][0], tt = tn(t), x = X(t); hv.setAttribute('x1', x); hv.setAttribute('x2', x); hv.setAttribute('visibility', 'visible'); let top = H; const rows = ser.map(q => { let b = null, bd = .13; for (const p of q.p) { const dd = Math.abs(tn(p[0]) - tt); if (dd < bd) { bd = dd; b = p } } if (b) top = Math.min(top, Y(b[1])); return b ? row(q.c, q.n, fmt(b[1], cfg.u)) : '' }).join(''); tip.innerHTML = `<strong>${esc(when(t))}</strong>${rows}`; placeTip(tip, x, Math.max(T, top), W) };
    const hide = () => { tip.hidden = true; hv.setAttribute('visibility', 'hidden') };
    el.onpointermove = e => { const tt = x0 + (e.clientX - el.getBoundingClientRect().left - L) / (W - L - R) * (x1 - x0); let a = 0, b = lead.p.length - 1; while (a < b) { const m = a + b >> 1; tn(lead.p[m][0]) < tt ? a = m + 1 : b = m } if (a && tt - tn(lead.p[a - 1][0]) < tn(lead.p[a][0]) - tt) a--; show(a) };
    el.onpointerleave = hide; el.onblur = hide;
    el.onkeydown = e => { const k = { ArrowLeft: -1, ArrowRight: 1, PageUp: -12, PageDown: 12 }[e.key]; if (k) { e.preventDefault(); show(cur + k) } };
  });
}

/* ---------- vertical bars over time (or categories) ----------
 cfg: series [{n, s}], u, stack, sign, hl:(t,v)=>bool, clip, last:N bars, label */
export function bars(el, cfg) {
  el.classList.add('fig'); el.tabIndex = 0; el.setAttribute('role', 'img'); el.setAttribute('aria-label', cfg.alt || '');
  mount(el, () => {
    const W = el.clientWidth, H = el.clientHeight; if (!W) return;
    const ser = cfg.series.map((q, i) => ({ ...q, c: q.c || COL[i % 4], m: new Map(q.s.pts) }));
    let cats = cfg.cats || [...new Set(ser.flatMap(q => q.s.pts.map(p => p[0])))].sort((a, b) => cfg.cats ? 0 : tn(a) - tn(b));
    if (!cfg.cats) { const end = tn(cats.at(-1)); if (view.years) cats = cats.filter(t => tn(t) > end - view.years - 1e-6); else if (cfg.last) cats = cats.slice(-cfg.last) }
    if (!cats.length) return;
    let lo = 0, hi = 0; for (const t of cats) { if (cfg.stack) { let a = 0, b = 0; for (const q of ser) { const v = q.m.get(t) || 0; v > 0 ? a += v : b += v } hi = Math.max(hi, a); lo = Math.min(lo, b) } else for (const q of ser) { const v = q.m.get(t); if (v != null) { hi = Math.max(hi, v); lo = Math.min(lo, v) } } }
    if (cfg.clip) { lo = Math.max(lo, cfg.clip[0]); hi = Math.min(hi, cfg.clip[1]) } if (cfg.stack === 100) hi = 100;
    const bw0 = (W - 50) / cats.length, showV = !cfg.stack && ser.length === 1 && bw0 >= 40, pad = (hi - lo) * (showV ? .1 : .04); if (cfg.stack !== 100) { if (hi > 0) hi += pad; if (lo < 0) lo -= pad }
    const { o: tk, st } = ticks(lo, hi, H < 230 ? 3 : 4), af = axisFmt(cfg.u, st), lab = tk.map(af), L = Math.max(...lab.map(s => s.length)) * 6.9 + 10, T = 10, B = 24;
    const name = cfg.cat || (t => /^\d{4}(-|Q)/.test(t) ? when(t, true) : String(t)), lw = Math.max(...cats.map(t => String(name(t)).length)) * 6.3 + 8, R = Math.max(4, lw / 2 - (W - L) / cats.length / 2);
    const step = (W - L - R) / cats.length, Y = v => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B), cl = v => Math.max(lo, Math.min(hi, v));
    const gap = step > 8 ? 2 : step > 4 ? 1 : 0, wide = Math.min(step - gap, cfg.stack ? 44 : ser.length * 26), x0 = i => L + step * i + (step - wide) / 2, w1 = cfg.stack ? wide : (wide - (ser.length - 1) * Math.min(2, gap)) / ser.length;
    let g = ''; tk.forEach((v, i) => { g += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" class="${v === 0 ? 'z' : 'g'}"/><text x="${L - 7}" y="${Y(v) + 4}" text-anchor="end" class="ax">${esc(lab[i])}</text>` });
    const bar = (x, a, b, w, c, end) => { const y = Math.min(Y(a), Y(b)), h = Math.max(1, Math.abs(Y(a) - Y(b))), r = end ? Math.min(3, w / 2, h) : 0, up = b >= a; return `<path d="${!r ? `M${x} ${y}h${w}v${h}h${-w}z` : up ? `M${x} ${y + h}v${-(h - r)}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}v${h - r}z` : `M${x} ${y}v${h - r}q0 ${r} ${r} ${r}h${w - 2 * r}q${r} 0 ${r} ${-r}v${-(h - r)}z`}" fill="${c}"/>` };
    cats.forEach((t, i) => {
      if (cfg.stack) { let a = 0, b = 0; for (const q of ser) { const v = q.m.get(t); if (!v) continue; const s = v > 0 ? a : b, e = s + v; g += bar(x0(i), cl(s), cl(e) - (Math.abs(Y(s) - Y(e)) > 4 ? Math.sign(v) * (hi - lo) / (H - T - B) * 1.5 : 0), wide, q.c); v > 0 ? a = e : b = e } }
      else ser.forEach((q, j) => { const v = q.m.get(t); if (v == null) return; const c = cfg.hl ? cfg.hl(t, v) ? 'var(--s1)' : 'var(--quiet)' : cfg.sign && v < 0 ? 'var(--s2)' : q.c; g += bar(x0(i) + j * (w1 + Math.min(2, gap)), 0, cl(v), w1, c, true); if (showV) g += `<text x="${x0(i) + w1 / 2}" y="${Y(cl(v)) + (v < 0 ? 14 : -5)}" text-anchor="middle" class="vl">${esc(fmt(v, cfg.u === 'pct' || cfg.u === 'pp' ? 'num' : cfg.u, { d: cfg.d ?? (cfg.u === 'pct' || cfg.u === 'pp' ? 1 : undefined) }))}</text>` });
    });
    const every = Math.max(1, Math.ceil(lw / step));
    cats.forEach((t, i) => { if ((cats.length - 1 - i) % every) return; const x = x0(i) + wide / 2; g += `<text x="${Math.max(lw / 2 - 4, x)}" y="${H - 6}" text-anchor="middle" class="ax">${esc(name(t))}</text>` });
    let svg = $('svg', el); if (!svg) { svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); el.prepend(svg) }
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.innerHTML = `<rect class="hb" y="${T}" height="${H - T - B}" width="${step}" visibility="hidden"/>` + g;
    const tip = tipBox(el), hb = $('.hb', svg); let cur = cats.length - 1;
    const show = i => { cur = Math.max(0, Math.min(cats.length - 1, i)); const t = cats[cur]; hb.setAttribute('x', L + step * cur); hb.setAttribute('visibility', 'visible'); tip.innerHTML = `<strong>${esc(cfg.cat ? cfg.cat(t) : when(t))}</strong>` + ser.map(q => { const v = q.m.get(t); return v == null ? '' : row(cfg.sign && v < 0 ? 'var(--s2)' : cfg.hl && !cfg.hl(t, v) ? 'var(--quiet)' : q.c, q.n, fmt(v, cfg.u, { d: cfg.d })) }).join(''); placeTip(tip, L + step * (cur + .5), Y(Math.max(0, cfg.stack ? hi : Math.max(...ser.map(q => cl(q.m.get(t) ?? 0))))), W) };
    const hide = () => { tip.hidden = true; hb.setAttribute('visibility', 'hidden') };
    el.onpointermove = e => { const i = Math.floor((e.clientX - el.getBoundingClientRect().left - L) / step); i >= 0 && i < cats.length ? show(i) : hide() };
    el.onpointerleave = hide; el.onblur = hide; el.onkeydown = e => { const k = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (k) { e.preventDefault(); show(cur + k) } };
  });
}

/* ---------- ranked horizontal bars: rows [{n, v, hl, sub}] ---------- */
export function hbar(el, cfg) {
  const R = cfg.rows, max = Math.max(...R.map(r => Math.max(0, r.v))), min = Math.min(...R.map(r => Math.min(0, r.v))), tot = max - min || 1, z = -min / tot * 100, any = R.some(r => r.hl);
  el.classList.add('hbars'); el.innerHTML = R.map(r => { const w = Math.abs(r.v) / tot * 100, c = any ? r.hl ? 'var(--s1)' : 'var(--quiet)' : r.v < 0 ? 'var(--s2)' : 'var(--s1)', neg = r.v < 0;
    return `<div class="hb-r${r.hl ? ' hl' : ''}" title="${esc(r.n)}: ${esc(fmt(r.v, cfg.u, { d: cfg.d }))}${r.sub ? ' · ' + esc(r.sub) : ''}"><span class="hb-n">${esc(r.n)}</span><span class="hb-t"><i style="left:${neg ? z - w : z}%;width:${Math.max(.4, w)}%;background:${c};border-radius:${neg ? '3px 0 0 3px' : '0 3px 3px 0'}"></i>${min < 0 ? `<u style="left:${z}%"></u>` : ''}</span><span class="hb-v">${esc(fmt(r.v, cfg.u, { d: cfg.d, sign: cfg.sign }))}</span></div>` }).join('');
}

/* ---------- now against a reference: rows [{n, a (now), b (reference), hl}] ---------- */
export function dumbbell(el, cfg) {
  const R = cfg.rows.filter(r => r.a != null), vs = R.flatMap(r => [r.a, r.b]).filter(v => v != null), lo = Math.min(cfg.lo ?? Infinity, ...vs), hi = Math.max(...vs), P = v => (v - lo) / (hi - lo) * 100;
  el.classList.add('hbars', 'dumb'); el.innerHTML = `<div class="key"><span><i style="background:var(--s1)"></i>${esc(cfg.an)}</span><span><i class="ring"></i>${esc(cfg.bn)}</span></div>` + R.map(r => `<div class="hb-r${r.hl ? ' hl' : ''}" title="${esc(r.n)}: ${esc(fmt(r.a, cfg.u))} now, ${esc(fmt(r.b, cfg.u))} ${esc(cfg.bn)}"><span class="hb-n">${esc(r.n)}</span><span class="hb-t db">${r.b == null ? '' : `<em style="left:${Math.min(P(r.a), P(r.b))}%;width:${Math.abs(P(r.a) - P(r.b))}%"></em><i class="ring" style="left:${P(r.b)}%"></i>`}<i class="dot" style="left:${P(r.a)}%"></i></span><span class="hb-v">${esc(fmt(r.a, cfg.u))}</span></div>`).join('');
}

/* ---------- now inside its own usual range: rows [{n, lo, hi, mid, v}] ---------- */
export function range(el, cfg) {
  const R = cfg.rows, lo = Math.min(...R.flatMap(r => [r.lo, r.v])), hi = Math.max(...R.flatMap(r => [r.hi, r.v])), P = v => (v - lo) / (hi - lo) * 100;
  el.classList.add('hbars', 'dumb'); el.innerHTML = `<div class="key"><span><i class="now"></i>${esc(cfg.vn)}</span><span><i class="bar"></i>${esc(cfg.rn)}</span><span><i class="mid"></i>${esc(cfg.mn)}</span></div>` + R.map(r => `<div class="hb-r" title="${esc(r.n)}: ${esc(fmt(r.v, cfg.u))} now; usual range ${esc(fmt(r.lo, cfg.u))} to ${esc(fmt(r.hi, cfg.u))}, average ${esc(fmt(r.mid, cfg.u))}"><span class="hb-n">${esc(r.n)}</span><span class="hb-t db">${lo < 0 ? `<u style="left:${P(0)}%"></u>` : ''}<b class="rg" style="left:${P(r.lo)}%;width:${P(r.hi) - P(r.lo)}%"></b><b class="mid" style="left:${P(r.mid)}%"></b><i class="now" style="left:${P(r.v)}%"></i></span><span class="hb-v">${esc(fmt(r.v, cfg.u))}</span></div>`).join('');
}

/* ---------- table: cols [{h, k, u, bar, txt, d}], rows objects ---------- */
export function table(el, cfg) {
  const ex = cfg.cols.map(c => c.bar ? Math.max(...cfg.rows.map(r => Math.abs(r[c.k]) || 0)) : 0);
  el.innerHTML = `<div class="scroll"><table><thead><tr>${cfg.cols.map(c => `<th class="${c.txt ? '' : 'n'}">${esc(c.h)}</th>`).join('')}</tr></thead><tbody>${cfg.rows.map(r => `<tr class="${r.hl ? 'hl' : ''}">${cfg.cols.map((c, i) => c.txt ? `<td>${esc(c.f ? c.f(r[c.k]) : r[c.k] ?? '—')}</td>` : c.bar === 'pct' ? `<td class="n"><span class="pc" title="${esc(ord(r[c.k] ?? 0))} percentile"><i style="left:${Math.max(0, Math.min(100, r[c.k] ?? 0))}%"></i></span>${r[c.k] == null ? '—' : esc(ord(r[c.k]))}</td>` : `<td class="n">${esc(fmt(r[c.k], c.u, { d: c.d, sign: c.sign }))}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

/* ---------- heat table: rows [{n, v:[...]}], cols [names], diverging around 0 ---------- */
export function heat(el, cfg) {
  const m = cfg.max || Math.max(...cfg.rows.flatMap(r => r.v.map(v => Math.abs(v) || 0)));
  const bg = v => v == null ? 'transparent' : `color-mix(in oklab, var(${v < 0 ? '--s2' : '--s1'}) ${Math.round(Math.min(1, Math.abs(v) / m) * 62)}%, var(--mid))`;
  el.innerHTML = `<div class="scroll"><table class="heat"><thead><tr><th></th>${cfg.cols.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${cfg.rows.map(r => `<tr><th scope="row">${esc(r.n)}</th>${r.v.map(v => `<td style="background:${bg(v)}">${esc(fmt(v, 'num', { d: cfg.d ?? 1, sign: true }))}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

/* ---------- quilt: one column per year, best on top ---------- */
export function quilt(el, cfg) {
  const yrs = cfg.years, n = Math.max(...yrs.map(y => y.items.length));
  el.innerHTML = `<div class="scroll"><table class="quilt"><thead><tr>${yrs.map(y => `<th>${esc(y.t)}</th>`).join('')}</tr></thead><tbody>${Array.from({ length: n }, (_, i) => `<tr>${yrs.map(y => { const c = y.items[i]; return c ? `<td class="${c.hl ? 'hl' : ''}"><b>${esc(c.n)}</b><span>${esc(fmt(c.v, 'pct', { d: 0, sign: true }))}</span></td>` : '<td></td>' }).join('')}</tr>`).join('')}</tbody></table></div>`;
}

/* ---------- history strip: every past reading as a hairline, today as the marker ---------- */
export function strip(el, s) {
  el.classList.add('strip');
  mount(el, () => {
    const W = el.clientWidth, H = el.clientHeight; if (!W) return;
    const lo = Math.min(s.q(.01), s.last), hi = Math.max(s.q(.99), s.last), X = v => 6 + Math.max(0, Math.min(1, (v - lo) / (hi - lo || 1))) * (W - 12), n = s.n, o = Math.max(.07, Math.min(.5, 34 / n));
    const d = s.v.slice(0, -1).map(v => `M${X(v).toFixed(1)} 5V${H - 5}`).join('');
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" aria-hidden="true"><path d="${d}" stroke="var(--ink)" stroke-opacity="${o.toFixed(2)}" stroke-width="1.2"/><path d="M${X(s.med)} 2V${H - 2}" stroke="var(--ink)" stroke-width="1.5"/><rect x="${X(s.last) - 3.5}" y="0" width="7" height="${H}" rx="2" fill="var(--mark)" stroke="var(--ink)" stroke-width="1.5"/></svg>`;
  });
}
export function spark(el, s, n = 120) {
  mount(el, () => {
    const W = el.clientWidth, H = el.clientHeight; if (!W) return; const p = s.pts.slice(-n), v = p.map(q => q[1]), lo = Math.min(...v), hi = Math.max(...v), X = i => 1 + i / (v.length - 1 || 1) * (W - 7), Y = y => 4 + (1 - (y - lo) / (hi - lo || 1)) * (H - 8);
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" aria-hidden="true">${lo < 0 && hi > 0 ? `<line x1="0" x2="${W}" y1="${Y(0)}" y2="${Y(0)}" class="g"/>` : ''}<path d="${v.map((y, i) => (i ? 'L' : 'M') + X(i).toFixed(1) + ' ' + Y(y).toFixed(1)).join('')}" fill="none" stroke="var(--s1)" stroke-width="1.6" stroke-linejoin="round"/><circle cx="${X(v.length - 1)}" cy="${Y(v.at(-1))}" r="3.5" fill="var(--mark)" stroke="var(--ink)" stroke-width="1.3"/></svg>`;
  });
}
export const colour = i => COL[i % 4];
