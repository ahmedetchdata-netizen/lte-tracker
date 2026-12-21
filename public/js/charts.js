// Small SVG charts in the Cyber Notch finish: neon glow at night, flat by day.
import { esc } from './common.js';

let uid = 0;
const fmt = (n) => (n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(Math.round(n)));

// ring gauge: share 0..1
export function ring(share, { size = 150, stroke = 14, color = 'var(--main)', color2 = 'var(--accent)', track = 'var(--line)', label = '', sub = '', subColor = 'var(--ink2)' } = {}) {
  const id = 'g' + (++uid), r = (size - stroke) / 2, c = 2 * Math.PI * r, v = Math.max(0, Math.min(1, share || 0));
  return `<svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}" class="ring">
    <defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${color}"/><stop offset="1" stop-color="${color2}"/></linearGradient></defs>
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${track}" stroke-opacity=".55" stroke-width="${stroke}"/>
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="url(#${id})" stroke-width="${stroke}" stroke-linecap="round"
      stroke-dasharray="${c * v} ${c}" transform="rotate(-90 ${size / 2} ${size / 2})" style="filter: drop-shadow(0 0 calc(7px * var(--glow)) ${color})"/>
    <text x="50%" y="${sub ? '47%' : '53%'}" text-anchor="middle" dominant-baseline="middle" class="num" font-size="${size * Math.min(0.22, 1.1 / String(label).length)}" fill="currentColor">${esc(label)}</text>
    ${sub ? `<text x="50%" y="64%" text-anchor="middle" font-size="${size * 0.085}" fill="${subColor}" fill-opacity=".8">${esc(sub)}</text>` : ''}
  </svg>`;
}

// doughnut with a legend: items [{label, value, color}]
export function donut(items, { size = 170, hole = 0.74, center = '', centerSub = '' } = {}) {
  const total = items.reduce((a, b) => a + b.value, 0) || 1;
  const R = size / 2 - 6, w = R * (1 - hole) + 4, r = R - w / 2, C = 2 * Math.PI * r;
  let off = 0;
  const segs = items.filter((i) => i.value > 0).map((i) => {
    const len = (i.value / total) * C, gap = items.length > 1 ? Math.min(4, len * 0.3) : 0;
    const s = `<circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${i.color}" stroke-width="${w}"
      stroke-dasharray="${Math.max(len - gap, 0.1)} ${C}" stroke-dashoffset="${-off}" transform="rotate(-90 ${size / 2} ${size / 2})"
      style="filter: drop-shadow(0 0 calc(6px * var(--glow)) ${i.color})"><title>${esc(i.label)}: ${i.value}</title></circle>`;
    off += len; return s;
  }).join('');
  const legend = items.map((i) => {
    const p = Math.round((i.value / total) * 100);
    return `<div class="lg-row"><span class="lg-dot" style="background:${i.color};box-shadow:0 0 calc(8px * var(--glow)) ${i.color}"></span>
      <span class="lg-name">${esc(i.label)}</span><span class="lg-bar"><i style="width:${p}%;background:${i.color}"></i></span><b class="num">${i.value}</b><span class="lg-p num">${p}%</span></div>`;
  }).join('');
  return `<div class="donut"><svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}">
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="var(--line)" stroke-opacity=".35" stroke-width="${w}"/>${segs}
    <text x="50%" y="47%" text-anchor="middle" dominant-baseline="middle" class="num" font-size="${size * 0.17}" fill="currentColor">${esc(center)}</text>
    <text x="50%" y="62%" text-anchor="middle" font-size="${size * 0.075}" fill="var(--ink2)">${esc(centerSub)}</text></svg>
    <div class="legend">${legend}</div></div>`;
}

// ranking bars on grey tracks: items [{label, value, max, note, color}]
export function rankBars(items, { unit = '%' } = {}) {
  if (!items.length) return '<div class="muted empty-chart">No data yet</div>';
  return `<div class="rank">${items.map((i, k) => {
    const share = i.max ? i.value / i.max : 0;
    return `<div class="rk" ${i.click ? `data-click="${esc(i.click)}"` : ''}>
      <span class="rk-n num" style="--c:${i.color}">${k + 1}</span>
      <div class="rk-body"><div class="rk-top"><span>${esc(i.label)}</span><b class="num" style="color:${i.color}">${unit === '%' ? Math.round(share * 100) + '%' : i.value}</b></div>
      <div class="rk-track"><i style="width:${Math.max(share * 100, 2)}%;background:linear-gradient(90deg, ${i.color}, color-mix(in srgb, ${i.color} 55%, var(--accent)));box-shadow:0 0 calc(10px * var(--glow)) ${i.color}"></i></div>
      ${i.note ? `<div class="rk-note">${esc(i.note)}</div>` : ''}</div></div>`;
  }).join('')}</div>`;
}

// capsule columns (rounded bars) with the value over each; points [{label, value, lit}]
export function capsules(points, { w = 640, h = 190, color = 'var(--main)', color2 = 'var(--accent)' } = {}) {
  if (!points.length) return '<div class="muted empty-chart">No data yet</div>';
  const W = w, top = 26, base = h - 26, max = Math.max(...points.map((p) => p.value), 1);
  const step = W / points.length, bw = Math.min(30, step * 0.56), id = 'c' + (++uid), nth = Math.ceil(44 / step), li = points.length - 1;
  const bars = points.map((p, i) => {
    const x = i * step + (step - bw) / 2, bh = Math.max((p.value / max) * (base - top), p.value ? bw : 3), y = base - bh;
    return `<g ${p.click ? `data-day="${esc(p.click)}" style="cursor:pointer"` : ''}><rect x="${i * step}" y="0" width="${step}" height="${h}" fill="transparent"/><rect x="${x}" y="${top}" width="${bw}" height="${base - top}" rx="${bw / 2}" fill="var(--line)" opacity=".28"/>
      <rect x="${x}" y="${y}" width="${bw}" height="${bh}" rx="${bw / 2}" fill="${p.lit ? `url(#${id}l)` : `url(#${id})`}" style="filter:drop-shadow(0 0 calc(7px * var(--glow)) ${p.lit ? color2 : color})"><title>${esc(p.label)}: ${p.value}</title></rect>
      <text x="${x + bw / 2}" y="${y - 7}" text-anchor="middle" font-size="12" class="num" fill="currentColor">${p.value ? fmt(p.value) : ''}</text>
      <text x="${Math.min(x + bw / 2, W - 18)}" y="${h - 8}" text-anchor="middle" font-size="11" fill="var(--ink2)">${(li - i) % nth === 0 ? esc(p.label) : ''}</text></g>`;
  }).join('');
  return `<svg viewBox="0 0 ${W} ${h}" width="${W}" height="${h}" style="display:block;max-width:100%">
    <defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${color}"/><stop offset="1" stop-color="${color}" stop-opacity=".25"/></linearGradient>
    <linearGradient id="${id}l" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${color2}"/><stop offset="1" stop-color="${color}"/></linearGradient></defs>${bars}</svg>`;
}

// glowing area under a smooth line, with the average (dashed) and the last value marked
export function area(points, { w = 640, h = 190, color = 'var(--s4)', mean = true } = {}) {
  if (points.length < 2) return '<div class="muted empty-chart">The line starts from the second day</div>';
  const W = w, top = 22, base = h - 26, L = 18, Rr = W - 22, nth = Math.ceil((44 * (points.length - 1)) / (Rr - L)), max = Math.max(...points.map((p) => p.value), 1);
  const xs = points.map((_, i) => L + (i * (Rr - L)) / (points.length - 1));
  const ys = points.map((p) => base - (p.value / max) * (base - top));
  let d = `M${xs[0]},${ys[0]}`;
  for (let i = 1; i < xs.length; i++) { const cx = (xs[i - 1] + xs[i]) / 2; d += ` C${cx},${ys[i - 1]} ${cx},${ys[i]} ${xs[i]},${ys[i]}`; }
  const id = 'a' + (++uid), avg = points.reduce((a, b) => a + b.value, 0) / points.length, ay = base - (avg / max) * (base - top);
  const li = xs.length - 1;
  const grid = [0.25, 0.5, 0.75].map((f) => `<line x1="0" x2="${W}" y1="${base - f * (base - top)}" y2="${base - f * (base - top)}" stroke="var(--grid)"/>`).join('');
  const labels = points.map((p, i) => (li - i) % nth === 0 ? `<text x="${xs[i]}" y="${h - 8}" text-anchor="middle" font-size="11" fill="var(--ink2)">${esc(p.label)}</text>` : '').join('');
  return `<svg viewBox="0 0 ${W} ${h}" width="${W}" height="${h}" style="display:block;max-width:100%">
    <defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".45"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
    ${grid}<path d="${d} L${xs[li]},${base} L${xs[0]},${base} Z" fill="url(#${id})"/>
    <path d="${d}" fill="none" stroke="${color}" stroke-width="3" style="filter:drop-shadow(0 0 calc(8px * var(--glow)) ${color})"/>
    ${!mean || avg < 0.5 ? '' : `<line x1="0" x2="${W}" y1="${ay}" y2="${ay}" stroke="var(--accent)" stroke-dasharray="5 6" opacity=".7"/>
    <text x="4" y="${ay - 6}" font-size="11" fill="var(--accent)">avg ${fmt(avg)}</text>`}
    <circle cx="${xs[li]}" cy="${ys[li]}" r="5.5" fill="${color}" stroke="var(--card)" stroke-width="2"/>
    <text x="${xs[li]}" y="${ys[li] - 11}" text-anchor="middle" font-size="12.5" class="num" fill="currentColor">${fmt(points[li].value)}</text>${labels}</svg>`;
}

// radar: axes [{label, value (0..1)}]
export function radar(axes, { size = 230, color = 'var(--accent)' } = {}) {
  if (axes.length < 3) return '<div class="muted empty-chart">Needs three or more groups</div>';
  const c = size / 2, R = size / 2 - 34, n = axes.length;
  const pt = (i, v) => { const a = -Math.PI / 2 + (i * 2 * Math.PI) / n; return [c + Math.cos(a) * R * v, c + Math.sin(a) * R * v]; };
  const rings = [0.25, 0.5, 0.75, 1].map((f) => `<polygon points="${axes.map((_, i) => pt(i, f).join(',')).join(' ')}" fill="none" stroke="var(--grid)" stroke-width="1.2"/>`).join('');
  const spokes = axes.map((_, i) => `<line x1="${c}" y1="${c}" x2="${pt(i, 1)[0]}" y2="${pt(i, 1)[1]}" stroke="var(--grid)"/>`).join('');
  const poly = axes.map((a, i) => pt(i, Math.max(a.value, 0.02)).join(',')).join(' ');
  const labels = axes.map((a, i) => { const [x, y] = pt(i, 1.2); return `<text x="${x}" y="${y}" text-anchor="middle" dominant-baseline="middle" font-size="11" fill="var(--ink2)">${esc(a.label)}</text>`; }).join('');
  const dots = axes.map((a, i) => { const [x, y] = pt(i, Math.max(a.value, 0.02)); return `<circle cx="${x}" cy="${y}" r="3.5" fill="${color}"><title>${esc(a.label)}: ${Math.round(a.value * 100)}%</title></circle>`; }).join('');
  return `<svg viewBox="0 0 ${size} ${size}" width="100%" style="max-height:${size}px">${rings}${spokes}
    <polygon points="${poly}" fill="${color}" fill-opacity=".22" stroke="${color}" stroke-width="2.2" style="filter:drop-shadow(0 0 calc(8px * var(--glow)) ${color})"/>${dots}${labels}</svg>`;
}

// little area sparkline for KPI tiles
export function spark(values, color = 'var(--main)') {
  if (values.length < 2) return '';
  const W = 120, H = 34, max = Math.max(...values, 1);
  const xs = values.map((_, i) => 3 + (i * (W - 6)) / (values.length - 1)), ys = values.map((v) => H - 3 - (v / max) * (H - 8));
  const d = xs.map((x, i) => `${i ? 'L' : 'M'}${x},${ys[i]}`).join(' '); const id = 's' + (++uid);
  return `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" class="spark"><defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".4"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
    <path d="${d} L${W},${H} L0,${H} Z" fill="url(#${id})"/><path d="${d}" fill="none" stroke="${color}" stroke-width="2"/><circle cx="${xs.at(-1)}" cy="${ys.at(-1)}" r="3" fill="${color}"/></svg>`;
}

export const CHART_CSS = `
.donut { display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 16px; } .donut svg { flex: none; }
.legend { flex: 1 1 230px; display: grid; gap: 8px; min-width: 0; }
.lg-row { display: grid; grid-template-columns: 10px minmax(0, 3fr) minmax(20px, 1fr) 24px 36px; align-items: center; gap: 8px; font-size: 12.5px; }
.lg-dot { width: 9px; height: 9px; border-radius: 50%; } .lg-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.lg-bar { height: 5px; background: color-mix(in srgb, var(--line) 50%, transparent); border-radius: 9px; overflow: hidden; } .lg-bar i { display: block; height: 100%; border-radius: 9px; }
.lg-p { color: var(--ink2); text-align: right; }
.rank { display: grid; gap: 11px; } .rk { display: flex; gap: 11px; align-items: flex-start; } .rk[data-click] { cursor: pointer; }
.rk-n { width: 26px; height: 26px; border-radius: 9px; display: grid; place-items: center; font-size: 12px; flex: none;
  background: color-mix(in srgb, var(--c) 20%, transparent); color: var(--c); border: 1px solid color-mix(in srgb, var(--c) 45%, transparent); }
.rk-body { flex: 1; min-width: 0; } .rk-top { display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 5px; }
.rk-track { height: 8px; border-radius: 9px; background: color-mix(in srgb, var(--line) 45%, transparent); overflow: hidden; } .rk-track i { display: block; height: 100%; border-radius: 9px; }
.rk-note { font-size: 11.5px; color: var(--ink2); margin-top: 4px; }
.empty-chart { padding: 34px 0; text-align: center; font-size: 13px; }
`;
