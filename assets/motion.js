// Transitions. Three rules: move only what changed; 150 to 300 ms, then still; nothing at all under reduced motion.
// Each one only adds or removes a class; the movement itself is in motion.css.
import { $, $$ } from './core.js';
export const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const again = (el, c, ms) => { el.classList.remove(c); void el.offsetWidth; el.classList.add(c); setTimeout(() => el.classList.remove(c), ms) };

/* Pill glide: one highlight that slides to the chosen tab */
export function glide(box, on) {
  let g = box._g; const first = !g;
  if (first) { g = box._g = document.createElement('span'); g.className = 'glide'; g.setAttribute('aria-hidden', 'true'); box.prepend(g); box.classList.add('gl'); new ResizeObserver(() => put(box, true)).observe(box) }
  box._on = on; put(box, first);
}
function put(box, jump) { const g = box._g, on = box._on; if (!on) { g.style.opacity = 0; return } if (jump) g.style.transition = 'none'; g.style.opacity = 1; g.style.width = on.offsetWidth + 'px'; g.style.transform = `translateX(${on.offsetLeft}px)`; if (jump) { void g.offsetWidth; g.style.transition = '' } }
export const pills = (root = document) => { for (const s of $$('.seg', root)) glide(s, $('[aria-pressed=true]', s)) };
document.fonts?.ready.then(() => { for (const b of $$('.gl')) put(b, true) });

/* Skeleton handoff: blocks on screen hand over one after another, the rest at once */
let slot = 0;
export function reveal(el) {
  const r = el.getBoundingClientRect(), now = performance.now(); if (still() || r.bottom < 0 || r.top > innerHeight) { el.classList.remove('wait'); return }
  slot = Math.max(now, slot + 60); setTimeout(() => el.classList.remove('wait'), slot - now);
}

/* Origin-aware panel: grows from the button that opened it and shrinks back into it */
export function openFrom(d, el) {
  clearTimeout(d._t); d.classList.remove('grow', 'shrink'); if (!d.open) d.showModal(); d.scrollTop = 0;
  const r = d.getBoundingClientRect(), o = el?.getBoundingClientRect(); d.style.transformOrigin = o ? `${o.left + o.width / 2 - r.left}px ${o.top + o.height / 2 - r.top}px` : ''; d.classList.add('grow');
}
export function shut(d) { if (!d.open || d.classList.contains('shrink')) return; if (still()) return d.close(); d.classList.remove('grow'); d.classList.add('shrink'); d._t = setTimeout(() => { d.close(); d.classList.remove('shrink') }, 140) }

/* Button to result: the button itself says what happened, then goes back */
export function said(b, text, ok = true) { if (b._o == null) { b._o = b.textContent; b.style.minWidth = b.offsetWidth + 'px' } b.innerHTML = '<span class="roll"></span>'; b.firstChild.textContent = (ok ? '✓ ' : '') + text; b.classList.toggle('ok', ok); clearTimeout(b._t); b._t = setTimeout(() => { b.textContent = b._o; b._o = null; b.style.minWidth = ''; b.classList.remove('ok') }, 1800) }

/* Update transitions */
export function roll(el, text, up) { el.innerHTML = '<span class="roll"></span>'; el.firstChild.textContent = text; again(el, up ? 'fl-up' : 'fl-dn', 1400) }
export const pop = el => again(el, 'pop', 420);
export const tint = el => again(el, 'fresh', 2700);
const io = new IntersectionObserver(es => { for (const e of es) if (e.isIntersecting) { io.unobserve(e.target); e.target._f?.() } }, { threshold: .6 });
export const seen = (el, f) => { el._f = f; io.observe(el) }; // run once the element is actually on screen
export const ring = (left, title = '') => `<svg class="cring" viewBox="0 0 18 18" ${title ? `role="img" aria-label="${title}"` : 'aria-hidden="true"'}><circle cx="9" cy="9" r="7"/><circle class="left" cx="9" cy="9" r="7" style="--off:${(44 * (1 - Math.max(0, Math.min(1, left)))).toFixed(1)}"/></svg>`;
