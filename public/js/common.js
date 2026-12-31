export const STATUS = {
  not_started: { label: 'Not started', ar: 'لم يبدأ', c: 'var(--ink2)' },
  team_on_site: { label: 'Team on site', ar: 'الفريق في السايت', c: 'var(--s4)' },
  working: { label: 'Working', ar: 'شغال', c: 'var(--main)' },
  integration: { label: 'Need integration', ar: 'محتاج انتجريشن', c: 'var(--s8)' },
  done: { label: 'Done', ar: 'خلص', c: 'var(--good)' },
  access: { label: 'Access issue', ar: 'مشكلة دخول', c: 'var(--bad)' },
  access_ok: { label: 'Access solved', ar: 'الأكسس اتحل', c: 'var(--s9)' }, // set by the office
  material: { label: 'Material / power issue', ar: 'مشكلة مواد / باور', c: 'var(--warn)' },
  hold: { label: 'On hold / other', ar: 'متوقف / أخرى', c: 'var(--accent)' },
};
export const NO_FB = { label: 'No feedback', ar: 'مفيش فيدباك', c: 'var(--line)' };
// a supplier's request and the admin's answer
export const REQ = {
  open: { label: 'Waiting', ar: 'مستني الرد', c: 'var(--warn)' },
  solved: { label: 'Solved', ar: 'اتحل', c: 'var(--good)' },
  rejected: { label: 'Not solved', ar: 'ماتحلش', c: 'var(--bad)' },
};
// before work: the change request and the access of a site, both asked for again every day
export const CR = {
  wait: { label: 'No CR yet', ar: 'لسه', short: 'Not yet', c: 'var(--warn)' },
  approved: { label: 'CR approved', ar: 'تمام', short: 'Approved', c: 'var(--good)' },
  closed: { label: 'CR closed', ar: 'اتقفل', short: 'Closed', c: 'var(--ink2)' },
};
export const ACCESS = {
  wait: { label: 'No access yet', ar: 'لسه', short: 'Not yet', c: 'var(--warn)' },
  clear: { label: 'Access clear', ar: 'تمام', short: 'Clear', c: 'var(--good)' },
  problem: { label: 'Access problem', ar: 'مشكلة', short: 'Problem', c: 'var(--bad)' },
};
export const ISSUE = new Set(['access', 'material', 'hold']);

export function token() { return localStorage.getItem('lte_token') || ''; }
// the admin looks at the panel of somebody who has plans of their own: every question of the page is then about that person's
export const looking = { of: '' };
export async function api(path, opts = {}) {
  if (looking.of && /^\/api\/(admin|my)\//.test(path)) path += `${path.includes('?') ? '&' : '?'}of=${encodeURIComponent(looking.of)}`;
  const headers = { ...(opts.body ? { 'content-type': 'application/json' } : {}), ...(token() ? { authorization: `Bearer ${token()}` } : {}) };
  let res;
  try { res = await fetch(path, { ...opts, headers, body: opts.body ? JSON.stringify(opts.body) : undefined, credentials: 'same-origin' }); }
  catch { throw new Error('No internet - try again · مفيش نت، جرب تاني'); }
  const data = await res.json().catch(() => ({ error: `Server error (${res.status})` }));
  if (res.status === 401 && !path.includes('/login') && !path.includes('/password')) { localStorage.removeItem('lte_token'); location.href = '/login.html'; }
  if (!res.ok) throw Object.assign(new Error(data.error || `Error ${res.status}`), { status: res.status });
  return data;
}
export function toast(msg, err = false) {
  const t = document.createElement('div');
  t.className = 'toast' + (err ? ' err' : ''); t.textContent = msg;
  document.body.appendChild(t); setTimeout(() => t.remove(), err ? Math.max(3200, msg.length * 55) : 3200); // a long problem needs time to read
}
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export function initTone() {
  const saved = localStorage.getItem('lte_tone') || 'night';
  document.documentElement.dataset.tone = saved;
}
export function toggleTone() {
  const t = document.documentElement.dataset.tone === 'day' ? 'night' : 'day';
  document.documentElement.dataset.tone = t; localStorage.setItem('lte_tone', t);
  window.dispatchEvent(new Event('tone'));
}
export function when(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  const opts = { timeZone: 'Africa/Cairo' };
  const day = d.toLocaleDateString('en-GB', { ...opts, day: '2-digit', month: 'short' });
  const time = d.toLocaleTimeString('en-GB', { ...opts, hour: '2-digit', minute: '2-digit' });
  const today = new Date().toLocaleDateString('en-GB', { ...opts, day: '2-digit', month: 'short' });
  return day === today ? time : `${day} ${time}`;
}
// typed on an Arabic keyboard: ٠١٢٣ -> 0123
export const latinDigits = (s) => String(s ?? '').replace(/[٠-٩]/g, (d) => d.charCodeAt(0) - 0x660).replace(/[۰-۹]/g, (d) => d.charCodeAt(0) - 0x6F0);
export { cairoDay, dayLabel, field, fromDay, gateOf, guessDay, guessStatus, headRank, INFO, infoOf, isDay, isHidden, ownerIn, people, SHEET } from './shared.js';
export function progressText(f) {
  if (!f) return '';
  const s = STATUS[f.status]?.label || f.status;
  return f.text ? `${s} - ${f.text}` : s;
}
export function css(v) { return getComputedStyle(document.documentElement).getPropertyValue(v).trim(); }
