// Who has a TCR open on their name. The company that opens them counts it as a violation when somebody is asked for on a second site before the first TCR
// is closed. So the person of a request is held from the moment they are chosen until the TCR is closed, whoever of the team asked for it.
import { cairoDay } from '../public/js/shared.js';
import { phoneOf } from '../public/js/mail.js';

const before = (day, n) => new Date(Date.parse(day) - n * 864e5).toISOString().slice(0, 10);
export const numbers = (phone) => phoneOf(phone).text.split(' / ').filter(Boolean);

// { list: what holds somebody, the newest day first: { id, kind, day, key, site, who, name, phone, sbc, tcr }, known, last }. known and last say what was looked at: see GUARD
export async function heldOf(env, x, today = cairoDay()) {
  const [{ results: loop }, { results: mails }, { results: cl }] = await env.DB.batch([
    env.DB.prepare(`SELECT l.day, l.site_key, l.site_id, l.who, COALESCE(u.display, l.who) display, l.name, l.phone, l.sbc, l.tcr, l.close, l.skip FROM loop l LEFT JOIN users u ON u.username = l.who WHERE l.phone <> ''`),
    env.DB.prepare(`SELECT m.id, m.site_key, m.site_id, m.day, m.created_at, m.created_by who, COALESCE(u.display, m.created_by) display, m.name, m.phone, m.supplier sbc FROM mails m LEFT JOIN users u ON u.username = m.created_by WHERE m.phone <> ''`),
    env.DB.prepare(`SELECT site_key, cr_day, updated_by FROM clearance WHERE cr = 'closed'`),
  ]);
  const freed = await x.setting(env, 'freed', {}), closed = new Map(cl.map((c) => [c.site_key, c])), list = [], rows = new Map(), known = loop.map((r) => `${r.day}|${r.site_key}`);
  const add = (r, kind, id) => { if (!freed[id]) list.push({ id, kind, day: r.day, key: r.site_key, site: r.site_id, who: r.who, display: r.display, name: r.name, phone: r.phone, sbc: r.sbc, tcr: r.tcr || '' }); };
  for (const r of loop) {
    const id = `${r.day}|${r.site_key}`, c = closed.get(r.site_key); rows.set(id, r);
    if (r.close === 'closed' || (c && c.updated_by !== 'Outlook' && c.cr_day >= r.day)) continue; // closed by the NOC, or somebody of the team said so
    // refused: nothing is open, but the NOC may still open it a little later. Not asked for: held only while the day is still to come
    if (r.tcr === 'problem' ? r.day < before(today, 1) : !r.tcr && (r.skip || r.day < today)) continue;
    add(r, 'loop', id);
  }
  const seen = new Set();
  for (const m of mails.reverse()) { // an e-mail made on the CR e-mails page: whether it was sent, and what came of it, is not known here
    m.day ||= cairoDay(Date.parse(m.created_at) + 16 * 36e5);
    const id = `${m.day}|${m.site_key}`, r = rows.get(id), c = closed.get(m.site_key), own = `m|${id}|${m.phone}`;
    if (seen.has(own) || (r && (r.phone === m.phone || r.close === 'closed')) || (c && (c.updated_by === 'Outlook' ? c.cr_day === m.day : c.cr_day >= m.day))) continue;
    seen.add(own); add(m, 'mail', own);
  }
  list.sort((a, b) => b.day.localeCompare(a.day) || a.site.localeCompare(b.site));
  return { list, known: JSON.stringify(known), last: Math.max(0, ...mails.map((m) => m.id)) };
}
export const phonesOf = (list) => list.flatMap((h) => numbers(h.phone));
// Two people can press at the same moment. So what writes a name also says: only if nobody took this phone since I looked. ?P = the phone, ?K = known, ?L = last
export const GUARD = (P, K, L) => `NOT EXISTS (SELECT 1 FROM loop o WHERE o.phone = ${P} AND o.day || '|' || o.site_key NOT IN (SELECT value FROM json_each(${K}))) AND NOT EXISTS (SELECT 1 FROM mails n WHERE n.phone = ${P} AND n.id > ${L})`;
// those of `items` ({ k: site key, p: phone }) whose person is held for another site, also by another item
export function clashes(items, list) {
  const by = new Map(), out = [];
  for (const h of list) for (const n of numbers(h.phone)) by.set(n, [...(by.get(n) || []), h]);
  for (const i of items) { const h = numbers(i.p).flatMap((n) => by.get(n) || []).find((y) => y.key !== i.k); if (h) out.push({ item: i, held: h }); for (const n of numbers(i.p)) by.set(n, [...(by.get(n) || []), { key: i.k, site: i.s, display: '' }]); }
  return out;
}
