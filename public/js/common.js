export const STATUS = {
  not_started: { label: 'Not started', ar: 'لم يبدأ', c: 'var(--ink2)' },
  team_on_site: { label: 'Team on site', ar: 'الفريق في السايت', c: 'var(--s4)' },
  working: { label: 'Working', ar: 'شغال', c: 'var(--main)' },
  done: { label: 'Done', ar: 'خلص', c: 'var(--good)' },
  access: { label: 'Access issue', ar: 'مشكلة دخول', c: 'var(--bad)' },
  material: { label: 'Material / power issue', ar: 'مشكلة مواد / باور', c: 'var(--warn)' },
  hold: { label: 'On hold / other', ar: 'متوقف / أخرى', c: 'var(--accent)' },
};
export const NO_FB = { label: 'No feedback', ar: 'مفيش فيدباك', c: 'var(--line)' };
export const ISSUE = new Set(['access', 'material', 'hold']);

export function token() { return localStorage.getItem('lte_token') || ''; }
export async function api(path, opts = {}) {
  const headers = { ...(opts.body ? { 'content-type': 'application/json' } : {}), ...(token() ? { authorization: `Bearer ${token()}` } : {}) };
  const res = await fetch(path, { ...opts, headers, body: opts.body ? JSON.stringify(opts.body) : undefined, credentials: 'same-origin' });
  const data = await res.json().catch(() => ({ error: `Server error (${res.status})` }));
  if (res.status === 401 && !path.includes('/login') && !path.includes('/password')) { localStorage.removeItem('lte_token'); location.href = '/login.html'; }
  if (!res.ok) throw new Error(data.error || `Error ${res.status}`);
  return data;
}
export function toast(msg, err = false) {
  const t = document.createElement('div');
  t.className = 'toast' + (err ? ' err' : ''); t.textContent = msg;
  document.body.appendChild(t); setTimeout(() => t.remove(), 3200);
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
export function progressText(f) {
  if (!f) return '';
  const s = STATUS[f.status]?.label || f.status;
  return f.text ? `${s} - ${f.text}` : s;
}
export function css(v) { return getComputedStyle(document.documentElement).getPropertyValue(v).trim(); }
