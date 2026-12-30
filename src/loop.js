// The e-mail loop. The plan is here, Outlook is on the office computer: an Excel file there asks this server every two minutes what is planned, sends the
// e-mails, reads the answers, and reports how far each site is. No e-mail is sent from here and no text of an e-mail is kept: only the state of each step.
import { cairoDay, field, gateOf, KINDS, ownerIn, people } from '../public/js/shared.js';
import { clashes, GUARD, heldOf, phonesOf } from './held.js';
import { addresses, caseOf, deal, freeOf, mailHtml, regionOf, REGION, signOf, subjectOf } from '../public/js/mail.js';

const LATE = 7; // days that a TCR nobody closed stays in the loop
// Every site of a plan gets its own TCR for that day, also when the one of the day before is still open: it renews the permission. So the row of an
// earlier day matters only while no later one was opened. ?1 = whose, ?2 = today, ?3 = the first day to look at
export const ROWS = `l.who = ?1 AND (l.day >= ?2 OR (l.day >= ?3 AND l.tcr = 'open' AND l.close <> 'closed' AND NOT EXISTS
  (SELECT 1 FROM loop n WHERE n.who = l.who AND n.site_key = l.site_key AND n.day > l.day AND n.day <= ?2 AND n.skip = 0 AND n.tcr = 'open')))`;
const TCR = ['', 'later', 'asked', 'open', 'problem'], ACCESS = ['', 'asked', 'clear', 'problem'], CLOSE = ['', 'asked', 'closed', 'problem'];
const sha = async (t) => [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(t)))].map((b) => b.toString(16).padStart(2, '0')).join('');
const oneLine = (t) => String(t ?? '').replace(/[\t\r\n]+/g, ' ').trim();
const before = (day, n) => new Date(Date.parse(day) - n * 864e5).toISOString().slice(0, 10);

// "Sharing-ETS", "Sharing- ETS", "Sharing VOD": the company the site is shared with; 'SHARING' when it does not say which
export function shareOf(data) {
  const t = Object.values(data || {}).map(String).find((v) => /\bsharing\b/i.test(v) && v.length < 60); if (!t) return '';
  return /\b(ets|etisalat)\b/i.test(t) ? 'ETS' : /\b(org|orange)\b/i.test(t) ? 'ORG' : /\b(vdf|vod|voda\w*)\b/i.test(t) ? 'VDF' : 'SHARING';
}
// The type of a site that is written in by hand: what the last plan that had it says. '?' = no plan ever had it, so a person has to say it
const SHARES = ['', 'ETS', 'ORG', 'VDF'];
async function typesOf(env, keys) {
  const { results } = await env.DB.prepare(`SELECT k.value k, (SELECT s.data FROM sites s WHERE s.site_id = substr(k.value, instr(k.value, ':') + 1) ORDER BY s.kind = substr(k.value, 1, instr(k.value, ':') - 1) DESC, s.plan_id DESC LIMIT 1) data FROM json_each(?) k`).bind(JSON.stringify(keys)).all();
  return new Map(results.map((r) => { const d = r.data && JSON.parse(r.data); return [r.k, !d || riggers(d) ? '?' : shareOf(d)]; }));
}
const riggers = (data) => Object.entries(data || {}).some(([h, v]) => /access.*spoc/i.test(h) && /rigger/i.test(v));

// x = what worker.js lends: { setting, putSetting, now, DAY, LINE, linesOf, clearanceStatement, currentPlan, loginName }. own: null = the admin, else the owner texts
// that name this person. Somebody with plans of their own (a line, see worker.js) gets the sites of those plans, and nothing of anybody else's
// The sites of `who` from today on, with those whose TCR is still open from the days before. New ones get their CR number and a technician here,
// somebody who has no TCR open: see held.js
export async function jobsOf(env, x, who, own, today = cairoDay()) {
  const set = await x.setting(env, 'loop:' + who, {}); if (!set.owner && own === null) return { set, jobs: [], taken: [], days: [] };
  const { line } = await x.linesOf(env, { username: who, role: own === null ? 'admin' : 'owner' }); await x.currentPlan(env, line); // a day that has just started settles its owners first
  const { results: plans } = await env.DB.prepare(`SELECT MAX(id) id, ${x.DAY} day, COALESCE(json_extract(summary, '$.baseId'), id) base, json_extract(summary, '$.chief') chief FROM plans WHERE ${x.LINE} = ? AND ${x.DAY} >= ? GROUP BY ${x.DAY} ORDER BY day`).bind(line, before(today, LATE)).all();
  const { results: all } = await env.DB.prepare(`SELECT p.value->>'day' day, s.site_key, s.kind, s.site_id, s.supplier, s.data, COALESCE(o.set_owner, p.value->>'chief', o.owner, '') owner, p.value->>'chief' chief,
      (SELECT f.status FROM feedback f WHERE f.site_key = s.site_key AND f.plan_id = p.value->>'base' ORDER BY f.id DESC LIMIT 1) said
    FROM json_each(?1) p JOIN sites s ON s.plan_id = p.value->>'id' LEFT JOIN site_owner o ON o.site_key = s.kind || ':' || s.site_id
    WHERE ?2 IS NULL OR o.owner IN (SELECT value FROM json_each(?2))`).bind(JSON.stringify(plans), line ? null : own).all();
  const mine = (o) => own !== null || set.owner === '*' || people(o).some((n) => n.toLowerCase() === set.owner.toLowerCase());
  // a site that is in today's plan too, and that the plan of the next day gives to somebody else: it stays out of that day until the day starts
  const leaves = (s) => { const o = !line && !s.chief && s.day > today ? ownerIn(s.data) : ''; return !!o && o !== s.owner && !(own === null ? mine(o) : people(o).some((n) => x.loginName(n) === who)); };
  const plan = new Map(); for (const s of all) { const key = `${s.kind}:${s.site_id}`, k = `${s.day}|${key}`; if (!mine(s.owner)) continue; if (plan.has(k)) { if (s.said === 'done') plan.get(k).said = 'done'; } else plan.set(k, { ...s, key, data: JSON.parse(s.data) }); }
  const read = async () => (await env.DB.prepare(`SELECT * FROM loop l WHERE ${ROWS} ORDER BY day, site_id`).bind(who, today, before(today, LATE)).all()).results;
  let rows = await read();
  // the plan was corrected, or other sites were chosen: what is not in it any more and has no e-mail yet goes away
  const have = new Set(rows.map((r) => `${r.day}|${r.site_key}`)), drop = rows.filter((r) => { const s = plan.get(`${r.day}|${r.site_key}`); return !r.added && !r.tcr && !r.skip && (!s || leaves(s)); }), fresh = [...plan.values()].filter((s) => s.day >= today && !have.has(`${s.day}|${s.key}`) && !leaves(s));
  const mail = await x.setting(env, 'mail', {}), codeOf = (kind, site, said) => mail.codes?.[caseOf(kind, regionOf(site, said))] || '';
  const stmts = drop.map((r) => env.DB.prepare('DELETE FROM loop WHERE day=? AND site_key=? AND who=?').bind(r.day, r.site_key, who));
  // an e-mail made on the CR e-mails page for this day: the same CR number and the same person stay
  const need = () => rows.filter((r) => !r.tcr && !r.name && !r.skip), was = new Map();
  if (fresh.length || need().length) for (const m of (await env.DB.prepare('SELECT site_key, supplier, cr, name, phone, day, created_at FROM mails WHERE id IN (SELECT MAX(id) FROM mails GROUP BY site_key, day) AND created_at >= ? ORDER BY id').bind(before(today, 1)).all()).results) was.set(`${m.day || cairoDay(Date.parse(m.created_at) + 16 * 36e5)}|${m.site_key}`, m);
  for (const s of fresh) stmts.push(env.DB.prepare('INSERT OR IGNORE INTO loop (day, site_key, who, site_id, cr, share, updated_at) VALUES (?,?,?,?,?,?,?)')
    .bind(s.day, s.key, who, s.site_id, was.get(`${s.day}|${s.key}`)?.cr || codeOf(s.kind, s.site_id, field(s.data, 'region')), shareOf(s.data), x.now()));
  if (stmts.length) { await env.DB.batch(stmts); rows = await read(); }
  // Then the technicians: nobody who has a TCR open, whoever asked for it. When somebody else of the team took one of them just now, it chooses once more
  for (let n = 0; n < 3 && need().length; n++) {
    const L = need(), names = (await x.setting(env, 'mail_names', null))?.list || [], { list, known, last } = await heldOf(env, x, today), id = (r) => `${r.day}|${r.site_key}`;
    const { results: used } = await env.DB.prepare("SELECT phone, MAX(created_at) at FROM mails WHERE phone <> '' GROUP BY phone").all();
    const same = new Map(), taken = []; // the person of the page's e-mail, unless they have a TCR open on another site
    for (const r of L) { const m = was.get(id(r)); if (m?.phone && !clashes([...taken, { k: r.site_key, p: m.phone }], list).some((c) => c.item.k === r.site_key)) { same.set(id(r), { name: m.name, phone: m.phone, firm: m.supplier }); taken.push({ k: r.site_key, p: m.phone }); } }
    const given = deal(L.filter((r) => !same.has(id(r))).map((r) => ({ id: id(r) })), names, { used: Object.fromEntries(used.map((u) => [u.phone, cairoDay(u.at)])), held: phonesOf(list) });
    const put = L.map((r) => [r, same.get(id(r)) || given.get(id(r))]).filter(([, p]) => p); if (!put.length) break;
    await env.DB.batch(put.map(([r, p]) => env.DB.prepare(`UPDATE loop SET name=?1, phone=?2, sbc=?3 WHERE day=?4 AND site_key=?5 AND who=?6 AND name='' AND ${GUARD('?2', '?7', '?8')}`).bind(p.name, p.phone, p.firm, r.day, r.site_key, who, known, last)));
    rows = await read();
  }
  const { results: cl } = await env.DB.prepare('SELECT * FROM clearance WHERE site_key IN (SELECT value FROM json_each(?))').bind(JSON.stringify(rows.map((r) => r.site_key))).all();
  const clear = new Map(cl.map((c) => [c.site_key, c]));
  // a site is in one person's loop only on a day, so that one TCR is asked for and not two. Those of this plan that are in somebody else's
  const got = new Set(rows.map((r) => `${r.day}|${r.site_key}`)), lost = [...plan].filter(([id, s]) => s.day >= today && !got.has(id) && !leaves(s)).map(([id]) => id);
  const taken = lost.length ? (await env.DB.prepare("SELECT l.day, l.site_id, IIF(u.role = 'admin', 'the office', COALESCE(u.display, l.who)) who FROM loop l LEFT JOIN users u ON u.username = l.who WHERE l.who <> ?1 AND l.day || '|' || l.site_key IN (SELECT value FROM json_each(?2)) ORDER BY l.day, l.site_id").bind(who, JSON.stringify(lost)).all()).results : [];
  // finished on its own day, or on a later one: then its TCR is to be closed
  const done = (r) => plans.some((p) => p.day >= r.day && (p.day <= today || p.day === r.day) && plan.get(`${p.day}|${r.site_key}`)?.said === 'done');
  const all_ = rows.map((r) => {
    const s = plan.get(`${r.day}|${r.site_key}`), like = s || (r.added ? [...plan.values()].filter((p) => p.key === r.site_key && p.day < r.day).sort((a, b) => b.day.localeCompare(a.day))[0] : null), c = clear.get(r.site_key), kind = r.site_key.split(':')[0], data = like?.data || {}, g = gateOf(s?.data || {}, null, r.day), reg = regionOf(r.site_id, field(data, 'region'));
    // what a person said on this site for this very day: then the loop does not ask for it. A CR that the plan calls approved is one of before, so it is asked for all the same
    const crBy = c?.cr === 'approved' && c.cr_day === r.day && r.tcr !== 'open' ? 'hand' : '';
    const accessBy = c?.access === 'clear' && c.access_day === r.day && r.access !== 'clear' ? 'hand' : g.access === 'clear' ? 'plan' : '';
    return { ...r, kind, cr: r.tcr ? r.cr : r.cr || codeOf(kind, r.site_id, field(data, 'region')), supplier: like?.supplier || '', owner: like?.owner || '', action: field(data, 'action'), work: KINDS[kind] || '', region: REGION[reg] && reg !== 'other' ? REGION[reg] : field(data, 'region'),
      share: s ? shareOf(data) || r.share.replace('?', '') : r.share.replace('?', ''), ask: !s && r.share === '?', wait: r.added === 2 && !r.tcr, crBy, accessBy, closeBy: c?.cr === 'closed' && c.cr_day >= r.day && r.close !== 'closed' ? 'hand' : '', done: done(r), gone: !s && !r.added, hold: riggers(data) ? 'TE rigger plan' : !s && r.share === '?' ? 'is it Normal or Sharing? Choose it on the website, E-mail loop page' : '' };
  });
  // the plan of today asks for it again: then the row of the day before is over
  const again = new Set(all_.filter((j) => j.day === today && !j.skip && !j.gone && (j.tcr || !(j.done || j.closeBy))).map((j) => j.site_key)), jobs = all_.filter((j) => j.day >= today || !again.has(j.site_key));
  return { set, jobs, taken, days: plans.map((p) => p.day).filter((d) => d >= today), mail };
}

// E-mails made on the CR e-mails page for sites that are in no plan of their day: they come into the loop too, so that Excel follows them like the others.
// added = 2: the TCR e-mail is the person's own, so the loop never sends one. Until Excel finds it in Outlook nothing else goes for this site (wait, see jobsOf)
export async function takeMails(env, x, me, own, items) {
  const set = await x.setting(env, 'loop:' + me.username, {}), today = cairoDay(), L = items.filter((i) => i.d >= today && i.n && i.p); if (!L.length || !set.hash || (own === null && !set.owner)) return [];
  const { line } = await x.linesOf(env, { username: me.username, role: own === null ? 'admin' : 'owner' }), keys = JSON.stringify(L.map((i) => `${i.d}|${i.k}`));
  const { results: had } = await env.DB.prepare(`SELECT p.day || '|' || s.kind || ':' || s.site_id k FROM (SELECT MAX(id) id, ${x.DAY} day FROM plans WHERE ${x.LINE} = ?1 AND ${x.DAY} >= ?2 GROUP BY ${x.DAY}) p JOIN sites s ON s.plan_id = p.id WHERE p.day || '|' || s.kind || ':' || s.site_id IN (SELECT value FROM json_each(?3))`).bind(line, today, keys).all();
  const plan = new Set(had.map((r) => r.k)), N = L.filter((i) => !plan.has(`${i.d}|${i.k}`)); if (!N.length) return [];
  const types = await typesOf(env, N.map((i) => i.k));
  const r = await env.DB.batch(N.map((i) => env.DB.prepare(`INSERT INTO loop (day, site_key, who, site_id, cr, name, phone, sbc, share, added, updated_at) VALUES (?,?,?,?,?,?,?,?,?,2,?)
    ON CONFLICT (day, site_key) DO UPDATE SET added = 2, cr = excluded.cr, name = excluded.name, phone = excluded.phone, sbc = excluded.sbc, updated_at = excluded.updated_at WHERE loop.who = excluded.who AND loop.added > 0 AND loop.tcr = ''`).bind(i.d, i.k, me.username, i.s, i.c, i.n, i.p, i.u, types.get(i.k), x.now())));
  return N.filter((_, n) => r[n].meta.changes).map((i) => ({ day: i.d, site: i.s, ask: types.get(i.k) === '?' }));
}

// What Excel found out. A step that moved on also shows where the panel and the supplier's app look: CR approved, access clear, CR closed
export async function takeStates(env, x, who, states) {
  const { results: rows } = await env.DB.prepare('SELECT * FROM loop WHERE who=? AND day >= ?').bind(who, before(cairoDay(), LATE + 1)).all();
  const { results: cl } = await env.DB.prepare('SELECT site_key, cr_day, access_day FROM clearance WHERE site_key IN (SELECT value FROM json_each(?))').bind(JSON.stringify(rows.map((r) => r.site_key))).all();
  const old = new Map(rows.map((r) => [`${r.day}|${r.site_key}`, r])), clear = new Map(cl.map((c) => [c.site_key, c])), stmts = [], at = x.now();
  for (const s of [...states].sort((a, b) => (a.day < b.day ? -1 : a.day > b.day ? 1 : 0))) {
    const r = old.get(`${s.day}|${s.key}`); if (!r) continue;
    const next = { ...r, tcr: s.tcr, tcr_at: s.tcr_at, access: s.access, access_at: s.access_at, close: s.close, close_at: s.close_at, need: s.need, share: s.share || r.share };
    if (['tcr', 'tcr_at', 'access', 'access_at', 'close', 'close_at', 'need', 'share'].every((k) => next[k] === r[k])) continue;
    stmts.push(env.DB.prepare('UPDATE loop SET tcr=?, tcr_at=?, access=?, access_at=?, close=?, close_at=?, need=?, share=?, updated_at=? WHERE day=? AND site_key=? AND who=?')
      .bind(next.tcr, next.tcr_at, next.access, next.access_at, next.close, next.close_at, next.need, next.share, at, r.day, r.site_key, who));
    const c = {};
    if (next.close !== r.close && next.close === 'closed') c.cr = 'closed';
    else if (next.tcr !== r.tcr && next.tcr === 'open') c.cr = 'approved';
    if (next.access !== r.access && ['clear', 'problem'].includes(next.access)) c.access = next.access;
    // the panel knows one CR and one access for each site: a late answer about the day before does not take the place of what is known of a later day
    const k = clear.get(r.site_key); if (k?.cr_day > r.day) delete c.cr; if (k?.access_day > r.day) delete c.access;
    if (Object.keys(c).length) stmts.push(x.clearanceStatement(env, [{ k: r.site_key, ...c }], r.day, 'Outlook'));
    if (!r.tcr && ['later', 'asked'].includes(next.tcr)) stmts.push(env.DB.prepare('INSERT INTO mails (site_key, site_id, supplier, cr, name, phone, day, created_at, created_by) SELECT ?1,?2,?3,?4,?5,?6,?7,?8,?9 WHERE NOT EXISTS (SELECT 1 FROM mails WHERE site_key=?1 AND phone=?6 AND day=?7 AND created_by=?9)').bind(r.site_key, r.site_id, r.sbc, r.cr, r.name, r.phone, r.day, at, who));
  }
  for (let i = 0; i < stmts.length; i += 100) await env.DB.batch(stmts.slice(i, i + 100));
}

// The two texts that Excel and this server exchange: one line for each thing, tabs between its parts. Excel has nothing to read JSON with
const KEY = /^\w+:\S+$/, TIME = /^\d{4}-\d\d-\d\d \d\d:\d\d$/;
export function readReport(text) {
  const [head, ...lines] = String(text || '').split(/\r?\n/).map((l) => l.split('\t')); if (head?.[0] !== 'LTE1') return null;
  const time = (t) => (TIME.test(t || '') ? t : ''), one = (L, v) => (L.includes(v) ? v : ''), said = (t, n) => oneLine(t).replace(/\d(?:[ \-.()/\u00a0]?\d){6,}/g, '…').slice(0, n); // no phone or ID numbers
  return { mode: ['auto', 'review', 'off'].includes(head[1]) ? head[1] : 'off', note: said(head[2], 200), file: /^\d{1,4}$/.test(head[3] || '') ? +head[3] : 0, // the number in the name of the Excel file; those before 9 do not say it
    states: lines.slice(0, 1000).filter((l) => l[0] === 'S' && /^\d{4}-\d\d-\d\d$/.test(l[1]) && KEY.test(l[2] || '')).map((l) => ({ day: l[1], key: l[2], tcr: one(TCR, l[3]), tcr_at: time(l[4]), access: one(ACCESS, l[5]), access_at: time(l[6]), close: one(CLOSE, l[7]), close_at: time(l[8]), need: said(l[9], 240), share: one(['ETS', 'ORG', 'VDF'], l[10]) })) };
}
export function writeJobs({ set, jobs, mail }, me, whose = null) { // whose: null = the admin, who chooses it; an owner's loop has the owner's sites
  const blank = Object.fromEntries(['site', 'cr', 'name', 'phone', 'sbc', 'region', 'work'].map((k) => [k, `@@${k.toUpperCase()}@@`])), list = (t) => addresses(t).list.map((a) => a.mail).join('; ');
  const out = [['LTE1', set.owner || whose !== null ? 'on' : 'off']];
  if (mail) out.push(['T', list(mail.to), list(me.cc || mail.cc), mailHtml(blank, mail, me, { bare: true }), signOf(mail, me, '')]);
  for (const j of jobs) out.push(['J', j.day, j.site_key, j.site_id, j.work, j.share, j.action, j.cr, j.name, j.phone, j.sbc, subjectOf({ ...j, site: j.site_id }, mail || {}), j.region, j.crBy, j.accessBy, j.closeBy, j.done ? 1 : 0, j.skip || j.wait ? 1 : 0, j.gone ? 1 : 0, j.hold]);
  return out.map((l) => l.map(oneLine).join('\t')).join('\n') + '\nEND\n'; // Excel looks for END: a page that a network puts in place of this answer has none
}

const plain = (t, status = 200) => new Response(t, { status, headers: { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' } });
async function keyed(req, env, x) { // whose Excel file this is
  const key = /^Bearer ([0-9a-f]{48})$/.exec(req.headers.get('authorization') || '')?.[1], link = key && await x.setting(env, 'loop_key:' + await sha(key), null);
  const user = link && await env.DB.prepare('SELECT username, display, role, active FROM users WHERE username=?').bind(link.who).first();
  return user?.active && ['admin', 'owner'].includes(user.role) ? user : null;
}

// Excel's own clock can sleep while its person works in another program. So the file asks this, and the answer waits until a plan, a report of a site or a
// choice on the loop page changes something, or until the time is over: an answer that arrives wakes Excel
export async function wait(req, env, x) {
  const user = await keyed(req, env, x); if (!user) return plain('KEY\n', 401);
  const m = /^LTE1\t(\d{1,2})\n/.exec(await req.text()); if (!m) return plain('WHAT\n', 400);
  const state = async () => JSON.stringify(await env.DB.prepare(`SELECT (SELECT COUNT(*) || '/' || MAX(id) FROM plans) p, (SELECT MAX(id) FROM feedback) f, (SELECT v FROM settings WHERE k = ?1) o,
    (SELECT MAX(updated_at) FROM clearance WHERE updated_by <> 'Outlook') c, (SELECT SUM(skip) || '/' || SUM(added) || '/' || SUM(share = '?') FROM loop WHERE who = ?2) l`).bind('loop:' + user.username, user.username).first());
  const was = await state(), STEP = 5;
  for (let s = Math.min(+m[1], 90); s > 0; s -= STEP) {
    await new Promise((go) => setTimeout(go, Math.min(s, STEP) * 1000));
    if (await state() !== was) return plain('LTE1\tnew\nEND\n');
  }
  return plain('LTE1\ttime\nEND\n');
}

export async function sync(req, env, x) {
  const user = await keyed(req, env, x); if (!user) return plain('KEY\n', 401);
  const said = readReport(await req.text()); if (!said) return plain('WHAT\n', 400);
  // The newest file of this person is the one that works. An older one that is opened by mistake gets an empty list and is not listened to: it has nothing to send
  const f = 'loop_file:' + user.username, top = await x.setting(env, f, {});
  if (said.file < (top.no || 0)) { await x.putSetting(env, f, { ...top, old: x.now() }); return plain('LTE1\told\nEND\n'); }
  if (said.file > (top.no || 0)) await x.putSetting(env, f, { no: said.file });
  if (said.states.length) await takeStates(env, x, user.username, said.states);
  await x.putSetting(env, 'loop_seen:' + user.username, { at: x.now(), mode: said.mode, note: said.note, file: said.file });
  const own = await x.ownOf(env, user), me = await x.setting(env, 'mail_me:' + user.username, { name: user.role === 'admin' ? '' : user.display, phone: '', cc: '' });
  return plain(writeJobs(await jobsOf(env, x, user.username, own), me, own));
}

// The page of the panel
export async function loopAdmin(method, req, env, x, me, own, reader = me) { // reader: who is signed in, when the admin looks at somebody else's
  const { json, fail } = x, k = 'loop:' + me.username;
  if (method === 'GET' && new URL(req.url).searchParams.has('file')) { // the Excel file itself. It holds the addresses the e-mails go to, so not before one has a password of one's own
    if (await x.firstPassword(reader)) return fail('Choose your own password first', 403);
    const f = await x.setting(env, 'loop_xlsm', null), b64 = f && (await x.setting(env, 'loop_xlsm:data', null)); // scripts/excel.mjs puts them there
    return b64 ? json({ name: f.name, b64 }) : fail('There is no Excel file here yet', 404);
  }
  if (method === 'GET') {
    const { set, jobs, taken, days } = await jobsOf(env, x, me.username, own), shut = await x.firstPassword(reader);
    // who is held by a TCR that is not closed: the same people for everybody of the team. A day that is over can be said to be closed here
    const { list } = await heldOf(env, x), names = (await x.setting(env, 'mail_names', null))?.list || [], can = (h) => reader === me && (own === null || h.who === me.username) && (h.kind === 'mail' || h.day < cairoDay());
    const held = { free: freeOf(names, phonesOf(list)), list: list.map((h) => ({ id: h.id, day: h.day, site: h.site, who: h.display, name: shut ? '' : h.name, tcr: h.tcr, kind: h.kind, can: can(h) })) };
    return json({ held, owner: own === null ? set.owner || '' : me.display, linked: !!set.hash, linkedAt: set.linkedAt || '', seen: await x.setting(env, 'loop_seen:' + me.username, null), oldFile: (await x.setting(env, 'loop_file:' + me.username, {})).old || '', excel: await x.setting(env, 'loop_xlsm', null), taken, days, today: cairoDay(), shut,
      jobs: jobs.map(({ who, updated_at, name, phone, ...j }) => (shut ? j : { ...j, name, phone })) });
  }
  const b = await req.json().catch(() => ({})), set = await x.setting(env, k, {});
  if (typeof b.owner === 'string' && own === null && !(await x.setting(env, 'chief', ''))) { set.owner = oneLine(b.owner).slice(0, 80); await x.putSetting(env, k, set); }
  if (b.link) { // a new key takes the place of the one before; it is shown once and only its print is kept
    if (await x.firstPassword(me)) return fail('Choose your own password first: this key opens the names and phones of the technicians', 403);
    const key = x.randHex(24); if (set.hash) await env.DB.prepare('DELETE FROM settings WHERE k=?').bind('loop_key:' + set.hash).run();
    await env.DB.prepare('DELETE FROM settings WHERE k=?').bind('loop_file:' + me.username).run(); // whichever file gets the new key may work, also an older one
    set.hash = await sha(key); set.linkedAt = x.now(); await x.putSetting(env, 'loop_key:' + set.hash, { who: me.username }); await x.putSetting(env, k, set);
    return json({ ok: true, key });
  }
  if (b.unlink && set.hash) { await env.DB.prepare('DELETE FROM settings WHERE k=?').bind('loop_key:' + set.hash).run(); delete set.hash; await x.putSetting(env, k, set); }
  if (b.skip) await env.DB.prepare('UPDATE loop SET skip=?, updated_at=? WHERE day=? AND site_key=? AND who=?').bind(b.skip.on ? 1 : 0, x.now(), String(b.skip.day), String(b.skip.key), me.username).run();
  if (b.type) { // a site that no plan has: normal, or shared with whom
    if (!SHARES.includes(b.type.share)) return fail('Normal, or shared with whom?');
    const r = await env.DB.prepare("UPDATE loop SET share=?, updated_at=? WHERE day=? AND site_key=? AND who=? AND share='?'").bind(b.type.share, x.now(), String(b.type.day), String(b.type.key), me.username).run();
    return r.meta.changes ? json({ ok: true }) : fail('Its type is known already', 404);
  }
  if (b.send) await env.DB.prepare("UPDATE loop SET added=1, updated_at=? WHERE day=? AND site_key=? AND who=? AND added=2 AND tcr=''").bind(x.now(), String(b.send.day), String(b.send.key), me.username).run(); // the e-mail made by hand was never sent: the loop asks for it after all
  if (b.out && String(b.out) >= cairoDay()) { // the sites written in by hand leave the day again. One whose e-mail is in the Outbox stays, as a site that is not planned any more
    const r = await env.DB.batch([env.DB.prepare("DELETE FROM loop WHERE who=?1 AND day=?2 AND added>0 AND tcr=''").bind(me.username, String(b.out)), env.DB.prepare('UPDATE loop SET added=0, updated_at=?3 WHERE who=?1 AND day=?2 AND added>0').bind(me.username, String(b.out), x.now())]);
    return json({ ok: true, n: r[0].meta.changes + r[1].meta.changes, later: r[1].meta.changes });
  }
  if (b.emptied) { // their e-mails were deleted from the Outbox: nothing was asked for, so they leave the loop and their technicians are free
    const { jobs, days } = await jobsOf(env, x, me.username, own), L = jobs.filter((j) => j.day === String(b.emptied) && j.gone && j.tcr === 'later' && days.includes(j.day)); if (!L.length) return fail('There is none left', 404);
    const ids = JSON.stringify(L.map((j) => j.site_key)), said = JSON.stringify(Object.fromEntries(L.map((j) => [`m|${j.day}|${j.site_key}|${j.phone}`, x.now()])));
    await env.DB.batch([env.DB.prepare("DELETE FROM loop WHERE who=? AND day=? AND added=0 AND tcr='later' AND site_key IN (SELECT value FROM json_each(?))").bind(me.username, String(b.emptied), ids), env.DB.prepare(`INSERT INTO settings (k, v) VALUES ('freed', ?1) ON CONFLICT(k) DO UPDATE SET v = json_patch(v, ?1)`).bind(said)]);
    return json({ ok: true, n: L.length });
  }
  if (b.freed) { // the TCR of a day that is over was closed, and Excel did not hear of it: the person can be asked for again
    const ids = new Set([b.freed].flat().map(String)), L = (await heldOf(env, x)).list.filter((h) => ids.has(h.id)); if (!L.length) return fail('This person is free already', 404);
    const other = own !== null && L.find((h) => h.who !== me.username); if (other) return fail(`Only ${other.display} can say this`, 403);
    if (L.some((h) => h.kind === 'loop' && h.day >= cairoDay())) return fail('This TCR is of today: close it in Excel', 400);
    const said = JSON.stringify(Object.fromEntries(L.map((h) => [h.id, x.now()]))); // two people can say it at the same moment: added to what is there, not in its place
    await env.DB.prepare(`INSERT INTO settings (k, v) VALUES ('freed', ?1) ON CONFLICT(k) DO UPDATE SET v = json_patch(v, ?1)`).bind(said).run();
    return json({ ok: true, n: L.length });
  }
  if (b.again) { // open since a day before and not in today's plan: today gets a TCR of its own for them, like every other site of today
    const today = cairoDay(), want = new Set([].concat(b.again).map(String)), ids = (await jobsOf(env, x, me.username, own)).jobs.filter((j) => j.day < today && !j.skip && want.has(`${j.day}|${j.site_key}`)).map((j) => `${j.day}|${j.site_key}`);
    const r = await env.DB.prepare(`INSERT OR IGNORE INTO loop (day, site_key, who, site_id, cr, share, added, updated_at)
      SELECT ?2, l.site_key, l.who, l.site_id, l.cr, l.share, 1, ?3 FROM loop l WHERE l.who = ?1 AND l.day < ?2 AND l.tcr = 'open' AND l.close <> 'closed' AND l.day || '|' || l.site_key IN (SELECT value FROM json_each(?4)) ORDER BY l.day DESC`).bind(me.username, today, x.now(), JSON.stringify(ids)).run();
    return json({ ok: true, n: r.meta.changes, of: want.size });
  }
  if (b.add) { // sites that are in no plan
    const kind = KINDS[b.add.kind] ? b.add.kind : 'cband', sites = [...new Set(String(b.add.sites || '').toUpperCase().match(/\b[A-Z]{3,6}\d{4,6}\b/g) || [])].slice(0, 100);
    if (!sites.length) return fail('Write site codes, like LCAIW12345');
    if (own === null && !set.owner) return fail('Choose whose sites first');
    const { set: _, days } = await jobsOf(env, x, me.username, own), day = days.includes(b.add.day) || b.add.day === cairoDay() ? b.add.day : days.at(-1) || cairoDay(), mail = await x.setting(env, 'mail', {}), types = await typesOf(env, sites.map((s) => `${kind}:${s}`));
    const r = await env.DB.batch(sites.map((s) => env.DB.prepare('INSERT OR IGNORE INTO loop (day, site_key, who, site_id, cr, share, added, updated_at) VALUES (?,?,?,?,?,?,1,?)').bind(day, `${kind}:${s}`, me.username, s, mail.codes?.[caseOf(kind, regionOf(s))] || '', types.get(`${kind}:${s}`), x.now())));
    return json({ ok: true, n: r.reduce((n, q) => n + q.meta.changes, 0), of: sites.length, day });
  }
  return json({ ok: true });
}
