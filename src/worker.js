// LTE Site Tracker - Cloudflare Worker (API) + static pages from /public (packed by scripts/embed.mjs)
import STATIC from './static.js';
import { keepPhoto, servePhoto, takeWaiting, withLinks } from './photos.js';
import { cairoDay, fromDay, gateOf, guessDay, guessStatus, headRank, infoKind, isDay, isHidden, ownerIn, people, SHEET } from '../public/js/shared.js';
import { loopAdmin, ROWS, sync, takeMails, wait } from './loop.js';
import { removedOf, removePlan, takeOver } from './remove.js';
import { clashes, GUARD, heldOf, numbers } from './held.js';
import { addresses, CASES, phoneOf, showAddresses } from '../public/js/mail.js';
const DEFAULT_PASSWORD = '1234';
const SESSION_DAYS = 30;
const PART = 900000; // characters of base64 per stored file part
const MAX_TRIES = 8, LOCK_MIN = 10; // wrong passwords for one name from one address, and the wait after them

export const STATUSES = ['not_started', 'team_on_site', 'working', 'integration', 'done', 'access', 'access_ok', 'material', 'hold']; // access_ok: the office solved the access issue
const DEFAULT_HIDDEN = ['owner', 'po', 'du id', 'mno id', 'base line', 'org name', 'sbc', 'progress'];

const json = (data, status = 200, headers = {}) =>
  new Response(JSON.stringify(data), { status, headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', ...headers } });
const fail = (msg, status = 400) => json({ error: msg }, status);
const now = () => new Date().toISOString();
const loginName = (s) => String(s || '').toLowerCase().replace(/\s+/g, ' ').trim();
// feedback goes into an Excel file: no control characters and no half emoji
const cleanText = (s, max) => [...String(s || '').replace(/[\u0000-\u001F\u007F\uFFFE\uFFFF]|[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, ' ').replace(/\s+/g, ' ').trim()].slice(0, max).join('');

const enc = new TextEncoder();
// base64 of UTF-8 (supplier names may be Arabic)
const toB64 = (s) => btoa(String.fromCharCode(...enc.encode(s)));
const fromB64 = (b) => new TextDecoder().decode(Uint8Array.from(atob(b), (c) => c.charCodeAt(0)));
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
const randHex = (n) => hex(crypto.getRandomValues(new Uint8Array(n)));

async function hashPassword(password, salt) {
  const key = await crypto.subtle.importKey('raw', enc.encode(password), 'PBKDF2', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits({ name: 'PBKDF2', salt: enc.encode(salt), iterations: 100000, hash: 'SHA-256' }, key, 256);
  return hex(bits);
}

let schemaReady = false;
async function ensureSchema(env) {
  if (schemaReady) return;
  const row = await env.DB.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='settings'").first();
  if (!row) throw new Error('Database is not set up: run the schema first');
  const admin = await env.DB.prepare("SELECT username FROM users WHERE role='admin' LIMIT 1").first();
  if (!admin) await createUser(env, 'admin', 'Admin', 'admin');
  // plans uploaded before plans had a date: read it from the file name, else the upload day
  const { results: undated } = await env.DB.prepare("SELECT id, filename, uploaded_at FROM plans WHERE json_extract(summary, '$.day') IS NULL").all();
  for (const p of undated) {
    const at = Date.parse(p.uploaded_at);
    await env.DB.prepare("UPDATE plans SET summary = json_set(summary, '$.day', ?) WHERE id=?").bind(guessDay(p.filename, at) || cairoDay(at), p.id).run();
  }
  // plans uploaded before the owners had logins (runs again when the setting is removed: it only fills in what is missing)
  if (!(await setting(env, 'owners_ready', false))) try {
    const managers = await setting(env, 'managers', {}), names = [];
    const { results: scope } = await env.DB.prepare('SELECT site_key, supplier, owner FROM scope').all();
    const { results: plans } = await env.DB.prepare(`SELECT MAX(id) id, ${DAY} day FROM plans WHERE ${LINE} = '' GROUP BY ${DAY} ORDER BY day`).all();
    const note = async (raw, day) => { const rows = realOwners(raw); names.push(...rows.flatMap((r) => people(r.o))); const st = ownerStatements(env, rows, day, managers); if (st.length) await env.DB.batch(st); };
    await note(scope.map((r) => ({ j: r.site_key, u: r.supplier, o: people(r.owner).join(' / ') })), '');
    for (const p of plans) {
      const { results } = await env.DB.prepare('SELECT kind, site_id, supplier, data FROM sites WHERE plan_id=?').bind(p.id).all();
      await note(results.map((r) => ({ j: `${r.kind}:${r.site_id}`, u: r.supplier, o: ownerIn(JSON.parse(r.data)) })), p.day);
    }
    const { stmts } = await accountStatements(env, new Map(), names);
    if (stmts.length) await env.DB.batch(stmts);
    await putSetting(env, 'owners_ready', true);
  } catch (e) { console.error('owners', e); } // tried again on the next start; signing in must not wait for it
  schemaReady = true;
}

// a slid row can show the supplier's name under the owner header: that is not an owner
const realOwners = (rows) => { const sups = new Set(rows.map((r) => r.u)); return rows.map((r) => (people(r.o).some((n) => sups.has(loginName(n))) ? { ...r, o: '' } : r)); };
// Who follows each site of a plan. rows: { j: kind:site, u: supplier, o: owner written in the sheet }; held: sites that stay as they are for now
function ownerStatements(env, rows, day, managers, held = new Set()) {
  const ofSite = {}, ofSup = {};
  for (const r of rows) if (r.o) { ofSite[r.j.split(':')[1]] = r.o; if (r.u) (ofSup[r.u] ||= new Map()).set(r.o.toLowerCase(), r.o); }
  const only = (u) => (ofSup[u]?.size === 1 ? [...ofSup[u].values()][0] : '');
  const all = rows.map((r) => ({ ...r, s: managers[r.u] || '', g: r.o ? '' : ofSite[r.j.split(':')[1]] || only(r.u) })).filter((r) => !held.has(r.j)), out = [];
  for (let i = 0; i < all.length; i += 300) {
    out.push(env.DB.prepare(`INSERT INTO site_owner (site_key, supplier, plan_owner, plan_day, sup_owner, guess, updated_at)
      SELECT value->>'j', value->>'u', value->>'o', ?2, value->>'s', value->>'g', ?3 FROM json_each(?1) WHERE true
      ON CONFLICT(site_key) DO UPDATE SET
        set_owner = IIF(excluded.plan_day >= plan_day AND excluded.plan_owner <> '' AND lower(excluded.plan_owner) <> lower(plan_owner), NULL, set_owner),
        plan_owner = IIF(excluded.plan_owner <> '' AND (plan_owner = '' OR excluded.plan_day >= plan_day), excluded.plan_owner, plan_owner),
        guess = IIF(excluded.guess <> '' AND (guess = '' OR excluded.plan_day >= plan_day), excluded.guess, guess),
        supplier = IIF(excluded.plan_day >= plan_day, excluded.supplier, supplier), sup_owner = IIF(excluded.plan_day >= plan_day, excluded.sup_owner, sup_owner),
        plan_day = MAX(plan_day, excluded.plan_day), updated_at = excluded.updated_at`).bind(JSON.stringify(all.slice(i, i + 300)), day, now()));
  }
  return out;
}

// accounts for the suppliers (login name -> name) and the owners (names) that have none yet
async function accountStatements(env, suppliers, owners) {
  const { results: have } = await env.DB.prepare('SELECT username FROM users').all();
  const names = new Set(have.map((u) => u.username)), fresh = [];
  for (const [u, shown, role] of [...[...suppliers].map(([u, shown]) => [u, shown, 'supplier']), ...owners.map((n) => [loginName(n), n, 'owner'])])
    if (u && !names.has(u)) { names.add(u); fresh.push([u, shown, role]); }
  if (!fresh.length) return { stmts: [], fresh };
  const salt = randHex(16), hash = await hashPassword(DEFAULT_PASSWORD, salt); // one hash for all: they share the default password
  return { fresh, stmts: fresh.map(([u, shown, role]) => env.DB.prepare('INSERT OR IGNORE INTO users (username, display, role, salt, hash, created_at) VALUES (?,?,?,?,?,?)').bind(u, shown, role, salt, hash, now())) };
}

async function createUser(env, display, shown, role) {
  const salt = randHex(16);
  const hash = await hashPassword(DEFAULT_PASSWORD, salt);
  await env.DB.prepare('INSERT OR IGNORE INTO users (username, display, role, salt, hash, created_at) VALUES (?,?,?,?,?,?)')
    .bind(loginName(display), shown, role, salt, hash, now()).run();
}

// still the password every new account gets, the one everybody knows
const firstPassword = async (u) => (await hashPassword(DEFAULT_PASSWORD, u.salt)) === u.hash;

async function setting(env, k, dflt) {
  const r = await env.DB.prepare('SELECT v FROM settings WHERE k=?').bind(k).first();
  return r ? JSON.parse(r.v) : dflt;
}
async function putSetting(env, k, v) {
  await env.DB.prepare('INSERT INTO settings (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v').bind(k, JSON.stringify(v)).run();
}

async function hmacKey(env) {
  let secret = env.SESSION_SECRET || (await setting(env, 'session_secret', null));
  if (!secret) { secret = randHex(32); await putSetting(env, 'session_secret', secret); }
  return crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign', 'verify']);
}

async function makeToken(env, user) {
  const body = toB64(JSON.stringify({ u: user.username, r: user.role, e: Date.now() + SESSION_DAYS * 864e5, h: user.hash.slice(0, 8) }));
  const sig = hex(await crypto.subtle.sign('HMAC', await hmacKey(env), enc.encode(body)));
  return `${body}.${sig}`;
}

async function readSession(env, req) {
  const auth = req.headers.get('authorization') || '';
  let token = auth.startsWith('Bearer ') ? auth.slice(7) : '';
  if (!token) {
    const m = (req.headers.get('cookie') || '').match(/(?:^|;\s*)lte_s=([^;]+)/);
    if (m) token = decodeURIComponent(m[1]);
  }
  if (!token || !token.includes('.')) return null;
  const [body, sig] = token.split('.');
  const good = hex(await crypto.subtle.sign('HMAC', await hmacKey(env), enc.encode(body)));
  if (good !== sig) return null;
  let p; try { p = JSON.parse(fromB64(body)); } catch { return null; }
  if (p.e < Date.now()) return null;
  const user = await env.DB.prepare('SELECT username, display, role, salt, hash, active FROM users WHERE username=?').bind(p.u).first();
  // a password change ends older sessions
  if (!user || !user.active || user.hash.slice(0, 8) !== p.h) return null;
  return user;
}

const cookie = (token, maxAge) => `lte_s=${encodeURIComponent(token)}; Path=/; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Lax`;

// Every plan has a day (summary.day). The plan suppliers work on is the one of today, or of the last day before it; older days are the history.
// A plan of a day that has not come yet waits next to it, to be prepared (nextPlan), and takes over by itself when its day starts in Cairo.
// Uploading a day again corrects it: the new sheet takes over and the feedback stays, because feedback is always
// stored under the first upload of its day (summary.baseId, or the plan itself).
const DAY = "json_extract(summary, '$.day')";
// Several people can use the panel side by side, each with plans of their own. A plan that an owner uploads belongs to that owner (summary.who, a login
// name): it makes a line of days that stands beside the office's own line (no summary.who), and nothing said above goes from one line to another.
const LINE = "COALESCE(json_extract(summary, '$.who'), '')", lineIn = (p) => `COALESCE(json_extract(${p}.summary, '$.who'), '')`;
const OWNER = (name) => `IIF(${name} = '', COALESCE(o.owner, ''), ${name})`; // the owner to show: in a line of one's own (name = that person) it is always that person
async function planOf(env, day, line = '') {
  const cols = 'SELECT id, filename, uploaded_at, uploaded_by, summary FROM plans';
  const p = isDay(day) ? await env.DB.prepare(`${cols} WHERE ${LINE}=? AND ${DAY}=? ORDER BY id DESC LIMIT 1`).bind(line, day).first()
    : await env.DB.prepare(`${cols} WHERE ${LINE}=? AND ${DAY}<=? ORDER BY ${DAY} DESC, id DESC LIMIT 1`).bind(line, cairoDay()).first()
      || await env.DB.prepare(`${cols} WHERE ${LINE}=? ORDER BY ${DAY}, id DESC LIMIT 1`).bind(line).first(); // nothing but days to come: the nearest one
  if (p) { p.summary = JSON.parse(p.summary); p.base = p.summary.baseId || p.id; p.day = p.summary.day; p.line = line; }
  return p;
}
// The office's plans can all belong to one person too, the one behind the admin's account (setting `chief`, a name). A plan that is uploaded meanwhile says so
// (summary.chief), and then its Owner column counts for nothing
const chiefOf = (env) => setting(env, 'chief', '');
const ownerRows = async (env, id) => { // who a plan names for its sites
  const chief = await env.DB.prepare("SELECT json_extract(summary, '$.chief') c FROM plans WHERE id=?").bind(id).first('c'), { results } = await env.DB.prepare('SELECT kind, site_id, supplier, data FROM sites WHERE plan_id=?').bind(id).all(), row = (r, o) => ({ j: `${r.kind}:${r.site_id}`, u: r.supplier, o });
  return chief ? results.map((r) => row(r, chief)) : realOwners(results.map((r) => row(r, ownerIn(JSON.parse(r.data)))));
};
async function currentPlan(env, line = '') {
  const p = await planOf(env, null, line);
  if (p?.summary.wait) { // its day has started: what it says about the owners of sites that were in the plan before it too counts from now on
    await env.DB.batch([...ownerStatements(env, await ownerRows(env, p.id), p.day, await setting(env, 'managers', {})), env.DB.prepare("UPDATE plans SET summary = json_remove(summary, '$.wait') WHERE id=?").bind(p.id)]);
    delete p.summary.wait;
  }
  return p;
}
// the nearest day after the current plan
async function nextPlan(env, plan) {
  const n = plan && await env.DB.prepare(`SELECT MIN(${DAY}) day FROM plans WHERE ${LINE}=? AND ${DAY} > ?`).bind(plan.line, plan.day).first();
  return n?.day ? planOf(env, n.day, plan.line) : null;
}
// What a supplier works on: its sites in every line. now = the plans of today (a line whose last plan is days older than the newest one has stopped),
// next = those of the nearest day to come. The office's line comes first: a site that is in two lines is shown once, from there
async function supplierPlans(env, sup) {
  const { results: lines } = await env.DB.prepare(`SELECT DISTINCT ${LINE} line FROM plans ORDER BY line`).all(), cur = [], soon = [];
  for (const { line } of lines) { const p = await currentPlan(env, line); cur.push(p); soon.push(await nextPlan(env, p)); }
  if (lines.length < 2) return { now: cur, next: soon.filter(Boolean) };
  const { results: has } = await env.DB.prepare('SELECT DISTINCT plan_id FROM sites WHERE supplier=?1 AND plan_id IN (SELECT value FROM json_each(?2))').bind(sup, JSON.stringify([...cur, ...soon].filter(Boolean).map((p) => p.id))).all();
  const ids = new Set(has.map((r) => r.plan_id)), mine = (L) => L.filter((p) => p && ids.has(p.id)), today = cairoDay(), top = (L) => L.map((p) => p.day).sort().at(-1);
  let now = mine(cur), next = mine(soon);
  if (now.some((p) => p.day <= today)) { next = [...now.filter((p) => p.day > today), ...next]; now = now.filter((p) => p.day <= today); } // the first plan of somebody can be one of a day to come
  if (!now.length) now = cur.slice(0, 1);
  const from = new Date(Date.parse(top(now)) - 3 * 864e5).toISOString().slice(0, 10); now = now.filter((p) => p.day >= from);
  const day = next.map((p) => p.day).filter((d) => d > top(now)).sort()[0];
  return { now, next: next.filter((p) => p.day === day) };
}
const isToday = (f, plan) => f.plan_id === plan.base;

async function hiddenColumns(env) {
  return setting(env, 'hidden_columns', DEFAULT_HIDDEN);
}

// last word on each site of a plan, on that day or before it
async function latestFeedback(env, plan, supplier) {
  const q = env.DB.prepare(`SELECT f.*, json_extract(p.summary, '$.day') day FROM sites s JOIN feedback f ON f.id = (
      SELECT f2.id FROM feedback f2 JOIN plans p2 ON p2.id = f2.plan_id
      WHERE f2.site_key = s.site_key AND ${lineIn('p2')} = ?3 ${supplier ? 'AND f2.supplier = s.supplier' : ''} AND json_extract(p2.summary, '$.day') <= ?2
      ORDER BY json_extract(p2.summary, '$.day') DESC, f2.id DESC LIMIT 1)
    JOIN plans p ON p.id = f.plan_id WHERE s.plan_id = ?1 ${supplier ? 'AND s.supplier = ?4' : ''}`)
    .bind(...[plan.id, plan.day, plan.line, supplier].filter((x) => x != null));
  const { results } = await q.all();
  const map = {};
  for (const f of results) map[f.site_key] = f;
  return map;
}

// CR, access, note and "sent to the integration team" of some sites; what an item leaves out stays as it was
const setClearance = (env, items, day, by) => clearanceStatement(env, items, day, by).run();
function clearanceStatement(env, items, day, by) {
  return env.DB.prepare(`INSERT INTO clearance (site_key, cr, cr_day, access, access_day, note, sent, updated_at, updated_by)
    SELECT value->>'k', value->>'cr', IIF(value->>'cr' IS NULL, NULL, COALESCE(value->>'d', ?2)), value->>'access', IIF(value->>'access' IS NULL, NULL, ?2), value->>'note', value->>'sent', ?3, ?4
    FROM json_each(?1) WHERE true
    ON CONFLICT(site_key) DO UPDATE SET cr = COALESCE(excluded.cr, cr), cr_day = COALESCE(excluded.cr_day, cr_day), access = COALESCE(excluded.access, access),
      access_day = COALESCE(excluded.access_day, access_day), note = COALESCE(excluded.note, note), sent = COALESCE(excluded.sent, sent),
      updated_at = excluded.updated_at, updated_by = excluded.updated_by`).bind(JSON.stringify(items), day, now(), by);
}
// photos of some answers: { 'f:12': [{ name, url }] }
async function photosOf(env, abouts) {
  const out = {}; if (!abouts.length) return out;
  const { results } = await env.DB.prepare('SELECT id, about, name FROM photos WHERE about IN (SELECT value FROM json_each(?)) ORDER BY rowid').bind(JSON.stringify(abouts)).all();
  for (const { about, ...p } of await withLinks(env, results)) (out[about] ||= []).push(p);
  return out;
}
// the uploaded photos become part of an answer; `about` is SQL, with ?2 = `bind` in it
const photoStatements = (env, photos, about, bind, job, supplier) => photos.map((p) => env.DB.prepare(`UPDATE photos SET about=${about}, site_key=?3, supplier=?4, name=?5, created_at=?6 WHERE id=?1`).bind(p.id, bind, job, supplier, p.name, now()));

const ownOf = async (env, me) => (me.role !== 'owner' ? null : JSON.stringify((await env.DB.prepare('SELECT DISTINCT owner FROM site_owner').all()).results
  .map((r) => r.owner).filter((o) => people(o).some((n) => loginName(n) === me.username))));
// Which line of plans somebody works with, and which one gets what they upload. The admin has the office's; so has the owner whose sites the admin runs in
// the e-mail loop, who is the same person under another name. Every other owner has a line of their own as soon as they upload a plan; before that they
// see their sites in the office's plans
async function linesOf(env, me) {
  if (me.role !== 'owner') return { line: '', to: '' };
  const { results } = await env.DB.prepare(`SELECT v->>'owner' o FROM settings WHERE k IN (SELECT 'loop:' || username FROM users WHERE role='admin')`).all();
  if (results.some((r) => loginName(r.o) === me.username)) return { line: '', to: '' };
  // also while their only plan is deleted: they do not fall back to the office's plans, and neither does their e-mail loop
  const has = await env.DB.prepare(`SELECT 1 FROM plans WHERE ${LINE}=?1 UNION ALL SELECT 1 FROM removed_plans WHERE ${LINE}=?1 LIMIT 1`).bind(me.username).first();
  return { line: has ? me.username : '', to: me.username };
}
const LEND = { setting, putSetting, now, DAY, LINE, linesOf, clearanceStatement, ownOf, firstPassword, randHex, json, fail, currentPlan, loginName, planOf, ownerRows, ownerStatements }; // what src/loop.js and src/remove.js use of this file

async function handle(req, env) {
  const url = new URL(req.url);
  const path = url.pathname.replace(/\/+$/, '');
  const method = req.method;
  await ensureSchema(env);

  if (path === '/api/login' && method === 'POST') {
    const { username, password } = await req.json().catch(() => ({}));
    const who = `${loginName(username).slice(0, 80)}|${req.headers.get('cf-connecting-ip') || ''}`;
    const tries = await env.DB.prepare('SELECT n, at FROM login_tries WHERE k=?').bind(who).first();
    const recent = tries && Date.now() - tries.at < LOCK_MIN * 6e4 ? tries.n : 0;
    if (recent >= MAX_TRIES) return fail(`Too many wrong tries. Wait ${LOCK_MIN} minutes · استنى ${LOCK_MIN} دقايق`, 429);
    const u = await env.DB.prepare('SELECT * FROM users WHERE username=?').bind(loginName(username)).first();
    if (!u || !u.active || (await hashPassword(String(password || ''), u.salt)) !== u.hash) {
      await env.DB.prepare('INSERT INTO login_tries (k, n, at) VALUES (?,?,?) ON CONFLICT(k) DO UPDATE SET n=excluded.n, at=excluded.at').bind(who, recent + 1, Date.now()).run();
      return fail('Wrong name or password · الاسم أو الباسورد غلط', 401);
    }
    if (tries) await env.DB.prepare('DELETE FROM login_tries WHERE k=?').bind(who).run();
    await env.DB.prepare('UPDATE users SET last_login=? WHERE username=?').bind(now(), u.username).run();
    const token = await makeToken(env, u);
    return json({ ok: true, role: u.role, display: u.display, token },
      200, { 'set-cookie': cookie(token, SESSION_DAYS * 86400) });
  }
  if (path === '/api/logout') return json({ ok: true }, 200, { 'set-cookie': cookie('', 0) });

  if (path === '/api/loop/sync' && method === 'POST') return sync(req, env, LEND); // the Excel file of the e-mail loop, with its own key
  if (path === '/api/loop/wait' && method === 'POST') return wait(req, env, LEND);

  const me = await readSession(env, req);
  if (!me) return fail('Please log in', 401);

  if (path === '/api/me') {
    return json({ username: me.username, display: me.display, role: me.role, defaultPassword: await firstPassword(me), upload: me.role !== 'supplier', ...(me.role === 'supplier' ? {} : await linesOf(env, me)),
      // the admin can look into the panel of everybody who has plans of their own
      ...(me.role === 'admin' ? { lines: (await env.DB.prepare(`SELECT username, display FROM users WHERE role='owner' AND username IN (SELECT ${LINE} FROM plans UNION SELECT ${LINE} FROM removed_plans) ORDER BY display`).all()).results } : {}) });
  }

  if (path === '/api/password' && method === 'POST') {
    const { oldPassword, newPassword } = await req.json().catch(() => ({}));
    const u = await env.DB.prepare('SELECT * FROM users WHERE username=?').bind(me.username).first();
    if ((await hashPassword(String(oldPassword || ''), u.salt)) !== u.hash) return fail('Current password is wrong', 403);
    if (!newPassword || String(newPassword).length < 4) return fail('New password: at least 4 characters');
    if (String(newPassword) === DEFAULT_PASSWORD) return fail('Pick a password other than the default one');
    const salt = randHex(16);
    const hash = await hashPassword(String(newPassword), salt);
    await env.DB.prepare('UPDATE users SET salt=?, hash=? WHERE username=?').bind(salt, hash, me.username).run();
    const token = await makeToken(env, { ...u, hash });
    return json({ ok: true, token }, 200, { 'set-cookie': cookie(token, SESSION_DAYS * 86400) });
  }

  // An owner (implementation manager) works with the sites under their name only. `own` = the owner texts that name this
  // person ("Said", "Said / Mohamed"), null for the admin: every query below takes it, so nothing else ever leaves the server.
  // ?of=<login>: the admin looks at the panel of that person, and gets what that person gets. In a line of one's own every site is one's own.
  const of = me.role === 'admin' && loginName(url.searchParams.get('of')), other = of ? await env.DB.prepare("SELECT username, display, role FROM users WHERE username=? AND role='owner'").bind(of).first() : null;
  if (of && !other) return fail('There is no such owner', 404);
  const as = other || me, own = await ownOf(env, as), { line, to } = await linesOf(env, as), here = line ? null : own;
  // the sites (kind:site) of `as`, for what is kept by site and not by plan; null = all of them
  const myKeys = async () => (own === null ? null : JSON.stringify((await env.DB.prepare(`SELECT site_key k FROM site_owner WHERE owner IN (SELECT value FROM json_each(?1))
    UNION SELECT s.kind || ':' || s.site_id FROM plans p JOIN sites s ON s.plan_id = p.id WHERE ?2 <> '' AND ${lineIn('p')} = ?2`).bind(own, line).all()).results.map((r) => r.k)));
  const allMine = async (keys) => { // keys: kind:site
    if (own === null) return true;
    const L = new Set(JSON.parse(await myKeys())); return keys.every((k) => L.has(k));
  };

  // ---------------- supplier ----------------
  if (me.role === 'owner' && ['/api/my/sites', '/api/my/request'].includes(path)) return fail('For suppliers only', 403);
  if (path === '/api/my/sites' && method === 'GET') {
    const sup = me.role === 'admin' ? loginName(url.searchParams.get('supplier')) : me.username, P = await supplierPlans(env, sup);
    if (!P.now.length) return json({ plan: null, tabs: [], sites: [], requests: [] });
    // ?ahead=1: the plan of the next day, to look at before it starts
    const nSoon = P.next.length ? (await env.DB.prepare('SELECT COUNT(DISTINCT site_key) n FROM sites WHERE plan_id IN (SELECT value FROM json_each(?)) AND supplier=?').bind(JSON.stringify(P.next.map((p) => p.id)), sup).first()).n : 0;
    const ahead = url.searchParams.get('ahead') === '1' && nSoon > 0, plans = ahead ? P.next : P.now, newer = (L) => L.reduce((a, b) => (b.day > a.day ? b : a)), cur = newer(P.now), plan = newer(plans);
    const hidden = isHidden(await hiddenColumns(env)), seen = new Set(), sites = [];
    for (const q of [...plans].sort((a, b) => (a.day < b.day) - (a.day > b.day))) {
      const { results } = await env.DB.prepare('SELECT site_key, tab_key, kind, site_id, last4, data, flags FROM sites WHERE plan_id=? AND supplier=? ORDER BY kind, site_id').bind(q.id, sup).all();
      const last = await latestFeedback(env, q, sup);
      const { results: cl } = await env.DB.prepare("SELECT * FROM clearance WHERE site_key IN (SELECT kind || ':' || site_id FROM sites WHERE plan_id=? AND supplier=?)").bind(q.id, sup).all();
      const clearance = Object.fromEntries(cl.map((c) => [c.site_key, c]));
      // the latest access e-mail of each site stays with it while the access is clear
      const { results: pics } = await env.DB.prepare(`SELECT id, about, name, site_key, created_at FROM photos WHERE supplier=?2 AND about >= 'f:' AND about < 'f;'
        AND site_key IN (SELECT kind || ':' || site_id FROM sites WHERE plan_id=?1 AND supplier=?2) ORDER BY created_at DESC, rowid`).bind(q.id, sup).all();
      const newest = {}; for (const p of pics) newest[p.site_key] ||= p.about;
      const mails = {}; for (const { about, site_key, created_at, ...p } of await withLinks(env, pics.filter((p) => newest[p.site_key] === p.about))) (mails[site_key] ||= { at: created_at, photos: [] }).photos.push(p);
      for (const s of results) {
        if (seen.has(s.site_key)) continue; seen.add(s.site_key);
        const data = JSON.parse(s.data);
        const fields = Object.entries(data).filter(([h, v]) => v && !hidden(h) && !/^column [a-z]+$/i.test(h));
        const f = last[s.site_key], job = `${s.kind}:${s.site_id}`, gate = gateOf(data, ahead ? fromDay(clearance[job], q.day) : clearance[job], q.day);
        sites.push({ key: s.site_key, tab: s.tab_key, kind: s.kind, siteId: s.site_id, last4: s.last4, fields, shifted: s.flags.includes('columns_shifted'), gate, mail: gate.access === 'clear' ? mails[job] || null : null,
          last: f ? { status: f.status, text: f.text, at: f.created_at, day: f.day, today: isToday(f, q) } : null });
      }
    }
    if (plans.length > 1) sites.sort((a, b) => (a.kind < b.kind ? -1 : a.kind > b.kind ? 1 : a.siteId < b.siteId ? -1 : 1));
    const tabs = [...new Map(plans.flatMap((p) => p.summary.tabs).map((t) => [t.key, { key: t.key, label: t.label }])).values()]; // C-Band on two tabs of the sheet is one C-Band here
    const { results: requests } = await env.DB.prepare('SELECT id, kind, site_id, text, created_at, state, reply, closed_at FROM requests WHERE supplier=? ORDER BY id DESC LIMIT 200').bind(sup).all();
    const pr = await photosOf(env, requests.map((r) => 'r:' + r.id));
    return json({ plan: { id: plan.id, filename: plan.filename, uploadedAt: plan.uploaded_at, day: plan.day }, day: cur.day, today: cairoDay(), ahead, next: nSoon ? { day: P.next[0].day, n: nSoon } : null, tabs, sites, requests: requests.map((r) => ({ ...r, photos: (r.state !== 'open' && pr['r:' + r.id]) || [] })), files: env.FILES_URL || '' });
  }

  if (path === '/api/my/history' && method === 'GET') {
    const key = url.searchParams.get('key') || '';
    const sup = me.role === 'supplier' ? me.username : null;
    if (here !== null || line) {
      const s = await env.DB.prepare('SELECT s.kind, s.site_id FROM plans p CROSS JOIN sites s ON s.plan_id = p.id AND s.site_key = ? ORDER BY p.id DESC LIMIT 1').bind(key).first();
      if (!s || !(await allMine([`${s.kind}:${s.site_id}`]))) return fail('This site is not yours', 403);
    }
    const q = env.DB.prepare(`SELECT f.id, f.status, f.text, f.author, f.created_at, json_extract(p.summary, '$.day') day FROM feedback f JOIN plans p ON p.id = f.plan_id
      WHERE f.site_key = ?1 ${sup ? 'AND f.supplier = ?2' : `AND ${lineIn('p')} = ?2`} GROUP BY f.site_key, f.author, f.created_at, f.status, f.text ORDER BY day DESC, f.id DESC LIMIT 200`).bind(key, sup || line); // a report on a site of two lines is one report
    const { results: history } = await q.all(), pf = await photosOf(env, history.map((f) => 'f:' + f.id));
    return json({ history: history.map((f) => ({ ...f, photos: pf['f:' + f.id] || [] })) });
  }

  // a photo that goes with an answer, sent before it
  if (path === '/api/my/photo' && method === 'POST') {
    if (me.role === 'supplier') return fail('The office sends photos', 403);
    const r = await keepPhoto(env, await req.arrayBuffer(), me.username);
    return r.error ? fail(r.error) : json({ ok: true, id: r.id });
  }
  // something between the page and this server answered instead of it: what it was, to find out why (setting `trouble`, the last 20)
  if (path === '/api/my/trouble' && method === 'POST') {
    const x = await req.json().catch(() => ({})), list = await setting(env, 'trouble', []);
    const seen = Object.fromEntries(['what', 'status', 'type', 'server', 'ray', 'size', 'said', 'agent'].map((k) => [k, cleanText(x[k], 300)]));
    await putSetting(env, 'trouble', [{ at: now(), who: me.username, ...seen }, ...list].slice(0, 20));
    return json({ ok: true });
  }

  if (path === '/api/my/feedback' && method === 'POST') {
    const { key, status: said, text, day, photos, mail } = await req.json().catch(() => ({}));
    // a supplier's work ends at "need integration"; Done is set by the office once the integration team confirms
    const office = me.role !== 'supplier', status = said === 'done' && !office ? 'integration' : said;
    if (!STATUSES.includes(status) || (status === 'access_ok' && !office)) return fail('Pick a status');
    // only the office can correct an earlier day. A supplier's report goes to every line that has the site today
    const plans = office ? [await planOf(env, day, line)] : (await supplierPlans(env, me.username)).now, at = plans.length < 2 ? [] : (await env.DB.prepare('SELECT plan_id FROM sites WHERE site_key=? AND supplier=? AND plan_id IN (SELECT value FROM json_each(?))').bind(String(key || ''), me.username, JSON.stringify(plans.map((p) => p.id))).all()).results.map((r) => r.plan_id);
    const plan = plans.find((p) => at.includes(p?.id)) || plans[0];
    if (!plan) return fail('No plan yet');
    if (office && plan.day > cairoDay() && plan.day > (await currentPlan(env, line)).day) return fail('This day has not started yet: there is nothing to report on it');
    const site = await env.DB.prepare('SELECT site_key, site_id, kind, supplier FROM sites WHERE plan_id=? AND site_key=?').bind(plan.id, String(key || '')).first();
    if (!site) return fail('This site is not in today\'s plan', 404);
    if (office ? !(await allMine([`${site.kind}:${site.site_id}`])) : site.supplier !== me.username) return fail('This site is not yours', 403);
    const clean = cleanText(text, 1000), job = `${site.kind}:${site.site_id}`;
    const when = now(), write = (p) => env.DB.prepare('INSERT INTO feedback (site_key, site_id, supplier, plan_id, status, text, author, created_at) VALUES (?,?,?,?,?,?,?,?)')
      .bind(site.site_key, site.site_id, site.supplier, p.base, status, clean, me.username, when), add = write(plan);
    if (office && (status === 'access_ok' || mail)) { // the e-mail that gives access: the report, the photos and the clear access go together or not at all
      const pics = await takeWaiting(env, photos, me.username, `Access_${site.site_id}_${plan.day.slice(8)}-${plan.day.slice(5, 7)}`);
      if (typeof pics === 'string') return fail(pics);
      const liveNow = await currentPlan(env, line); // correcting an earlier day says nothing about the access now
      const r = await env.DB.batch([add, ...photoStatements(env, pics, "'f:' || (SELECT MAX(id) FROM feedback WHERE site_key = ?2)", site.site_key, job, site.supplier),
        ...(plan.id === liveNow.id ? [clearanceStatement(env, [{ k: job, access: 'clear' }], liveNow.day, me.display)] : [])]);
      return json({ ok: true, status, photos: pics.length, full: r.at(-1).meta.size_after > 4e8 }); // the free database holds 500 MB
    }
    await env.DB.batch([...plans.filter((p) => p !== plan && at.includes(p.id)).map(write), add]);
    // the access of the site follows what is reported now: an access issue is a problem until the admin clears it or work goes on
    const isLive = !office || !day || plan.id === (await currentPlan(env, line)).id;
    if (isLive && status === 'access') await setClearance(env, [{ k: job, access: 'problem' }], plan.day, me.username);
    else if (isLive && ['working', 'integration', 'done'].includes(status)) await env.DB.prepare("UPDATE clearance SET access='clear', access_day=?, updated_at=?, updated_by=? WHERE site_key=? AND access='problem'").bind(plan.day, now(), me.username, job).run();
    return json({ ok: true, status });
  }

  // the supplier asks the office for something on one of its sites
  if (path === '/api/my/request' && method === 'POST') {
    const { key, text, ahead } = await req.json().catch(() => ({}));
    const clean = cleanText(text, 1000);
    if (!clean) return fail('Write what you need · اكتب الطلب');
    const find = (p) => p && env.DB.prepare('SELECT site_key, site_id, kind, supplier FROM sites WHERE plan_id=? AND site_key=?').bind(p.id, String(key || '')).first();
    const P = await supplierPlans(env, me.username); if (me.role === 'admin') { const c = await currentPlan(env, line); P.now = c ? [c] : []; P.next = [await nextPlan(env, c)].filter(Boolean); }
    let plan, site = null, theirs = null; // theirs: found, on another company's name
    for (const p of [...(ahead ? [] : P.now), ...P.next]) { const s = await find(p); if (!s) continue; if (me.role === 'admin' || s.supplier === me.username) { plan = p; site = s; break; } theirs ||= s; } // P.next: something the next day needs
    site ||= theirs;
    if (!site) return fail('This site is not in today\'s plan', 404);
    if (me.role !== 'admin' && site.supplier !== me.username) return fail('This site is not yours', 403);
    // the same request pressed twice is one request
    const twin = await env.DB.prepare("SELECT id FROM requests WHERE site_key=? AND supplier=? AND text=? AND state='open'").bind(site.site_key, site.supplier, clean).first();
    if (twin) return json({ ok: true, already: true });
    await env.DB.prepare('INSERT INTO requests (site_key, site_id, kind, supplier, plan_id, text, author, created_at) VALUES (?,?,?,?,?,?,?,?)')
      .bind(site.site_key, site.site_id, site.kind, site.supplier, plan.base, clean, me.username, now()).run();
    return json({ ok: true });
  }

  // ---------------- admin, and owners for their own sites ----------------
  if (!path.startsWith('/api/admin/')) return fail('Not found', 404);
  const OWNER_MAY = ['overview', 'history', 'requests', 'clearance', 'request', 'scope', 'mail', 'mails', 'loop', 'plan', 'plan/remove', 'export'];
  if (me.role !== 'admin' && !(me.role === 'owner' && OWNER_MAY.includes(path.slice(11)))) return fail('Admins only', 403);

  // a wrong plan goes, with every sheet of its day; or comes back
  if (path === '/api/admin/plan/remove' && method === 'POST') {
    const b = await req.json().catch(() => ({}));
    if (me.role !== 'admin' && await firstPassword(me)) return fail('Choose your own password first (Settings)', 403);
    if (to !== line || b.line !== to) return fail('This page is out of date. Refresh it, then try again', 409); // an owner without plans of their own looks at the office's
    return removePlan(env, LEND, me, line, b);
  }
  if (path === '/api/admin/plan' && method === 'POST') {
    const body = await req.json().catch(() => null);
    if (!body || !Array.isArray(body.tabs) || !body.fileB64) return fail('Upload is missing the file or its tabs');
    const day = isDay(body.day) ? body.day : guessDay(body.filename) || cairoDay();
    if (day > cairoDay(Date.now() + 31 * 864e5)) return fail('This date is too far ahead. Check the plan date');
    if (me.role !== 'admin' && await firstPassword(me)) return fail('Choose your own password first (Settings), then upload your plan', 403); // everybody knows 1234
    if (typeof body.line === 'string' && body.line !== to) return fail('This page is out of date. Refresh it, then upload again', 409);
    const same = await planOf(env, day, to), cur = await currentPlan(env, to); // same: this day was uploaded before, so this sheet corrects it
    // a day to come is prepared next to the current plan, which goes on as it is: also who follows its sites
    const ahead = !!cur && day > cur.day && day > cairoDay(), held = new Set(ahead && !to ? (await env.DB.prepare("SELECT kind || ':' || site_id k FROM sites WHERE plan_id=?").bind(cur.id).all()).results.map((r) => r.k) : []);
    const chief = to ? '' : await chiefOf(env), summary = { day, ...(to ? { who: to } : chief ? { chief } : {}), ...(same ? { baseId: same.base } : {}), ...(ahead && body.tabs.some((t) => t.sites.some((s) => held.has(`${t.kind}:${s.siteId}`))) ? { wait: 1 } : {}),
      tabs: body.tabs.map((t) => ({ key: t.key, sheet: t.sheet, kind: t.kind, label: t.label, headerRow: t.headerRow,
        headers: t.headers, progressCol: t.progressCol, progressAdded: t.progressAdded, skipped: t.skipped, notes: t.notes, count: t.sites.length,
        ...(t.across ? { across: true } : {}), ...(t.cells ? { cells: t.cells } : {}), ...(t.head ? { head: t.head } : {}) })) };
    const suppliers = new Map();
    const rows = new Map(), owned = [];
    for (const t of body.tabs) {
      for (const s of t.sites) {
        const key = `${t.kind}:${s.key || s.siteId}`; // the same whatever tab it is on, so a corrected plan keeps its feedback
        if (!s.siteId || rows.has(key)) continue;
        const sup = loginName(s.supplier);
        if (sup) suppliers.set(sup, s.supplier);
        rows.set(key, { k: key, t: t.key, sh: t.sheet, kd: t.kind, r: s.excelRow, s: s.siteId, l: String(s.siteId).slice(-4), u: sup,
          d: JSON.stringify(s.data || {}), p: String(s.progress || ''), f: (s.flags || []).join(',') });
        owned.push({ j: `${t.kind}:${s.siteId}`, u: sup, o: ownerIn(s.data) });
      }
    }
    if (!rows.size) return fail('No sites were found in this file');
    const follow = chief ? owned.map((r) => ({ ...r, o: chief })) : realOwners(owned);
    const ins = await env.DB.prepare('INSERT INTO plans (filename, uploaded_at, uploaded_by, summary) VALUES (?,?,?,?)')
      .bind(cleanText(body.filename || 'plan.xlsx', 200), now(), me.username, JSON.stringify(summary)).run();
    const planId = ins.meta.last_row_id;
    let created = [], fromSheet = 0;
    try {
      const stmts = [];
      for (let i = 0, p = 0; i < body.fileB64.length; i += PART, p++) {
        stmts.push(env.DB.prepare('INSERT INTO plan_files (plan_id, part, b64) VALUES (?,?,?)').bind(planId, p, body.fileB64.slice(i, i + PART)));
      }
      // many sites per statement: a big plan stays inside the free plan's limit on queries per request
      const all = [...rows.values()];
      for (let i = 0; i < all.length; i += 300) {
        stmts.push(env.DB.prepare(`INSERT INTO sites (plan_id, site_key, tab_key, sheet, kind, excel_row, site_id, last4, supplier, data, progress, flags)
          SELECT ?1, value->>'k', value->>'t', value->>'sh', value->>'kd', value->>'r', value->>'s', value->>'l', value->>'u', value->>'d', value->>'p', value->>'f'
          FROM json_each(?2)`).bind(planId, JSON.stringify(all.slice(i, i + 300))));
      }
      // in a line of one's own every site is its person's, whatever the Owner column says: no other logins, and nothing changes in who follows the office's sites
      const accounts = await accountStatements(env, suppliers, to ? [] : follow.flatMap((r) => people(r.o)));
      stmts.push(...accounts.stmts, ...(to ? [] : ownerStatements(env, follow, day, await setting(env, 'managers', {}), held)));
      created = accounts.fresh;
      // Progress already written in the sheet, when the admin asks to count it: the feedback of sites nobody reported here
      const base = same ? same.base : planId;
      if (!same) stmts.push(...await takeOver(env, LEND, to, day, planId));
      stmts.push(env.DB.prepare('DELETE FROM feedback WHERE plan_id=? AND author=?').bind(base, SHEET)); // read again from the new sheet
      if (body.sheetFeedback && !ahead) { // nothing was done yet on a day to come
        const said = all.filter((r) => cleanText(r.p, 1000)).map((r) => ({ k: r.k, s: r.s, u: r.u, st: guessStatus(r.p), t: cleanText(r.p, 1000) }));
        fromSheet = said.length;
        for (let i = 0; i < said.length; i += 300) {
          stmts.push(env.DB.prepare(`INSERT INTO feedback (site_key, site_id, supplier, plan_id, status, text, author, created_at)
            SELECT value->>'k', value->>'s', value->>'u', ?1, value->>'st', value->>'t', ?2, ?3 FROM json_each(?4)
            WHERE NOT EXISTS (SELECT 1 FROM feedback f WHERE f.plan_id = ?1 AND f.site_key = value->>'k')`).bind(base, SHEET, now(), JSON.stringify(said.slice(i, i + 300))));
        }
      }
      await env.DB.batch(stmts); // all or nothing
    } catch (e) {
      await env.DB.prepare('DELETE FROM plans WHERE id=?').bind(planId).run(); // yesterday's plan stays the live one
      throw e;
    }
    // sites that somebody else has on the same day: both would work on them. The TCR is asked for once, by the loop that had the site first (key of the table loop)
    const { results: shared } = await env.DB.prepare(`SELECT DISTINCT s.site_id site, COALESCE(u.display, 'the office') who FROM plans p JOIN sites s ON s.plan_id = p.id LEFT JOIN users u ON u.username = ${lineIn('p')}
      WHERE ${lineIn('p')} <> ?1 AND json_extract(p.summary, '$.day') = ?2 AND p.id = (SELECT MAX(q.id) FROM plans q WHERE ${lineIn('q')} = ${lineIn('p')} AND json_extract(q.summary, '$.day') = ?2)
      AND s.site_key IN (SELECT value FROM json_each(?3)) ORDER BY 1 LIMIT 200`).bind(to, day, JSON.stringify([...rows.keys()])).all();
    return json({ ok: true, planId, day, shared, live: (await currentPlan(env, to)).id === planId, sites: rows.size, fromSheet, newSuppliers: created.filter((x) => x[2] === 'supplier').map((x) => x[1]), newOwners: created.filter((x) => x[2] === 'owner').map((x) => x[1]) });
  }

  // the current plan, or the plan of ?day= as it stood at the end of that day
  if (path === '/api/admin/overview' && method === 'GET') {
    const plan = await planOf(env, url.searchParams.get('day'), line);
    const { results: users } = me.role === 'admin' ? await env.DB.prepare('SELECT username, display, role, active, last_login FROM users ORDER BY role, display').all()
      : await env.DB.prepare("SELECT username, display, role FROM users WHERE role='supplier' AND (username IN (SELECT supplier FROM site_owner WHERE owner IN (SELECT value FROM json_each(?1))) OR username IN (SELECT s.supplier FROM plans p JOIN sites s ON s.plan_id = p.id WHERE ?2 <> '' AND json_extract(p.summary, '$.who') = ?2))").bind(own, line).all();
    // the companies whose names a plan can hold, to read one that is being uploaded
    const companies = me.role === 'admin' ? undefined : (await env.DB.prepare("SELECT display FROM users WHERE role='supplier' ORDER BY display").all()).results.map((r) => r.display);
    const hidden = await hiddenColumns(env), managers = me.role === 'admin' ? await setting(env, 'managers', {}) : {};
    const chief = line ? '' : await chiefOf(env);
    if (!plan) return json({ plan: null, sites: [], log: [], users, companies, hidden, managers, chief });
    const soon = await nextPlan(env, plan); // an open page learns from it that the plan of a day to come was uploaded or corrected
    const { results: sites } = await env.DB.prepare(`SELECT s.site_key, s.tab_key, s.sheet, s.kind, s.excel_row, s.site_id, s.last4, s.supplier, s.data, s.progress, s.flags, ${OWNER('?3')} owner, IIF(?3 = '', o.set_owner, NULL) set_owner
      FROM sites s LEFT JOIN site_owner o ON o.site_key = s.kind || ':' || s.site_id WHERE s.plan_id = ?1 AND (?2 IS NULL OR o.owner IN (SELECT value FROM json_each(?2)))`).bind(plan.id, here, line && as.display).all();
    const last = await latestFeedback(env, plan, null);
    const { results: log } = await env.DB.prepare('SELECT id, site_key, status, text, author, created_at FROM feedback WHERE plan_id=?1 AND (?2 IS NULL OR site_key IN (SELECT value FROM json_each(?2))) ORDER BY id DESC LIMIT 500')
      .bind(plan.base, here && JSON.stringify(sites.map((s) => s.site_key))).all();
    return json({
      plan: { id: plan.id, filename: plan.filename, uploadedAt: plan.uploaded_at, uploadedBy: plan.uploaded_by, ...plan.summary, baseId: plan.base },
      sites: sites.map((s) => ({ ...s, data: JSON.parse(s.data), flags: s.flags ? s.flags.split(',') : [], last: last[s.site_key] || null })),
      log, users, companies, hidden, managers, chief, next: soon && { id: soon.id, day: soon.day },
    });
  }

  // every day so far: its sites, each with the last feedback of that day; and the sites known from before the first plan
  if (path === '/api/admin/history' && method === 'GET') {
    const { results: days } = await env.DB.prepare(`SELECT MAX(id) id, ${DAY} day, COALESCE(json_extract(summary, '$.baseId'), id) base, filename, uploaded_at,
        (SELECT json_group_array(DISTINCT h.value) FROM json_each(summary, '$.tabs') t, json_each(t.value, '$.headers') h) heads
      FROM plans WHERE ${LINE} = ? GROUP BY ${DAY} ORDER BY day DESC LIMIT 400`).bind(line).all();
    // which columns of each plan are its region and its action, the surest first
    const namesOf = (role, heads) => JSON.parse(heads || '[]').map((h) => [headRank(role, h), h]).filter(([r]) => r >= 0).sort((a, b) => a[0] - b[0]).map(([, h]) => h);
    // the database packs each day into one text, so a long history stays light for the server
    const { results } = days.length ? await env.DB.prepare(`SELECT d.value->>'day' day, json_group_array(json_array(s.site_key, s.tab_key, s.kind, s.site_id, s.supplier,
        (SELECT j.value FROM json_each(d.value, '$.region') r CROSS JOIN json_each(s.data) j ON j.key = r.value WHERE j.value <> '' ORDER BY r.key LIMIT 1),
        ${OWNER('?3')},
        (SELECT j.value FROM json_each(d.value, '$.action') r CROSS JOIN json_each(s.data) j ON j.key = r.value WHERE j.value <> '' ORDER BY r.key LIMIT 1),
        f.status, f.text, f.created_at, f.author, f.id)) sites
      FROM json_each(?1) d JOIN sites s ON s.plan_id = d.value->>'id'
      LEFT JOIN site_owner o ON o.site_key = s.kind || ':' || s.site_id
      LEFT JOIN feedback f ON f.id = (SELECT MAX(x.id) FROM feedback x WHERE x.site_key = s.site_key AND x.plan_id = d.value->>'base')
      WHERE ?2 IS NULL OR o.owner IN (SELECT value FROM json_each(?2))
      GROUP BY d.key`).bind(JSON.stringify(days.map(({ id, day, base, heads }) => ({ id, day, base, region: namesOf('region', heads), action: namesOf('action', heads) }))), here, line && as.display).all() : { results: [] };
    // what kind of site each one is, where, and who to call, out of the latest plan it is in
    const said = [...new Set(days.flatMap((d) => JSON.parse(d.heads || '[]')))].filter(infoKind);
    const info = said.length ? (await env.DB.prepare(`SELECT json_group_object(x.job, json((SELECT json_group_object(j.key, j.value) FROM json_each(x.data) j WHERE j.value <> '' AND j.key IN (SELECT value FROM json_each(?3))))) info
      FROM (SELECT s.kind || ':' || s.site_id job, s.data, MAX(d.value->>'day') FROM json_each(?1) d JOIN sites s ON s.plan_id = d.value->>'id' LEFT JOIN site_owner o ON o.site_key = s.kind || ':' || s.site_id
        WHERE ?2 IS NULL OR o.owner IN (SELECT value FROM json_each(?2)) GROUP BY job) x`).bind(JSON.stringify(days.map(({ id, day }) => ({ id, day }))), here, JSON.stringify(said)).first()).info : '{}';
    const { results: scope } = await env.DB.prepare(`SELECT c.site_key, c.kind, c.site_id, c.supplier, c.region, COALESCE(o.owner, '') owner, c.action, c.status, c.text, c.updated_at
      FROM scope c LEFT JOIN site_owner o ON o.site_key = c.site_key WHERE ?1 IS NULL OR o.owner IN (SELECT value FROM json_each(?1))`).bind(own).all();
    return json({ removed: line === to ? await removedOf(env, LEND, line) : [], scope, info, days: days.reverse().map(({ heads, ...d }) => d), sites: Object.fromEntries(results.map((r) => [r.day, r.sites])) });
  }

  // requests from suppliers: every open one, and the latest answered ones; what was set on each site; and the newest report (fid),
  // so an open page knows when there is something new to read
  if (path === '/api/admin/requests' && method === 'GET') {
    const { results } = await env.DB.prepare(`SELECT r.*, json_extract(p.summary, '$.day') day, ${OWNER('?3')} owner FROM requests r LEFT JOIN plans p ON p.id = r.plan_id
      LEFT JOIN site_owner o ON o.site_key = r.kind || ':' || r.site_id
      WHERE (r.state = 'open' OR r.id > (SELECT COALESCE(MAX(id), 0) - 300 FROM requests)) AND (?1 IS NULL OR o.owner IN (SELECT value FROM json_each(?1)))
        AND (${lineIn('p')} = ?2 OR (r.state = 'open' AND EXISTS (SELECT 1 FROM plans q JOIN sites s ON s.plan_id = q.id AND s.site_key = r.site_key WHERE ${lineIn('q')} = ?2 AND json_extract(q.summary, '$.day') = json_extract(p.summary, '$.day'))))
      ORDER BY r.id DESC`).bind(here, line, line && as.display).all();
    const { results: clearance } = await env.DB.prepare('SELECT * FROM clearance WHERE ?1 IS NULL OR site_key IN (SELECT value FROM json_each(?1))').bind(await myKeys()).all();
    const { fid } = await env.DB.prepare('SELECT COALESCE(MAX(id), 0) fid FROM feedback').first();
    const pr = await photosOf(env, results.map((r) => 'r:' + r.id));
    const day0 = cairoDay(), { results: loop } = await env.DB.prepare(`SELECT day, site_key, site_id, tcr, access, close, need, skip FROM loop l WHERE ${ROWS} ORDER BY day, site_id`).bind(as.username, day0, cairoDay(Date.now() - 7 * 864e5)).all();
    const again = new Set(loop.filter((j) => j.day === day0 && !j.skip).map((j) => j.site_key)); // today's plan asks for it again: the row of the day before is over
    return json({ requests: results.map((r) => ({ ...r, photos: (r.state !== 'open' && pr['r:' + r.id]) || [] })), clearance, fid, loop: loop.filter((j) => j.day >= day0 || !again.has(j.site_key)), files: env.FILES_URL || '' });
  }
  if (path === '/api/admin/clearance' && method === 'POST') {
    const { items, plan: ofDay } = await req.json().catch(() => ({}));
    const cur = await currentPlan(env, line), plan = isDay(ofDay) && cur && ofDay > cur.day ? await planOf(env, ofDay, line) : cur; // `plan`: a day to come that is being prepared
    // `day` with a closed CR: the day of the work it was for
    const list = !plan ? [] : (Array.isArray(items) ? items : []).slice(0, 2000).filter((x) => /^\w+:\S/.test(x?.key || '')).map((x) => ({ k: String(x.key).slice(0, 120),
      ...(['wait', 'approved', 'closed'].includes(x.cr) ? { cr: x.cr } : {}), ...(x.cr === 'closed' && isDay(x.day) && x.day <= plan.day ? { d: x.day } : {}), ...(['wait', 'clear', 'problem'].includes(x.access) ? { access: x.access } : {}),
      ...(typeof x.note === 'string' ? { note: cleanText(x.note, 300) } : {}), ...(Number.isInteger(x.sent) ? { sent: x.sent } : {}) })).filter((x) => ['cr', 'access', 'note', 'sent'].some((f) => f in x));
    if (!plan || !list.length) return fail('Nothing to change');
    if (!(await allMine(list.map((x) => x.k)))) return fail('This site is not yours', 403);
    if (plan !== cur) { // CR and access are kept once per site: what is prepared may not change what today's work stands on
      const both = await env.DB.prepare("SELECT site_id FROM sites WHERE plan_id=? AND kind || ':' || site_id IN (SELECT value->>'k' FROM json_each(?)) LIMIT 1").bind(cur.id, JSON.stringify(list)).first();
      if (both) return fail(`${both.site_id} is in the plan of ${cur.day} too. Its CR and access for ${plan.day} can be set once that day starts`);
    }
    await setClearance(env, list, plan.day, me.display);
    return json({ ok: true, n: list.length });
  }
  if (path === '/api/admin/request' && method === 'POST') {
    const { id, state, reply, photos } = await req.json().catch(() => ({}));
    if (!['open', 'solved', 'rejected'].includes(state)) return fail('Unknown answer');
    const asked = await env.DB.prepare('SELECT id, kind, site_id, supplier FROM requests WHERE id=?').bind(Number(id) || 0).first();
    if (!asked) return fail('Request not found', 404);
    if (!(await allMine([`${asked.kind}:${asked.site_id}`]))) return fail('This site is not yours', 403);
    const pics = state === 'open' ? [] : await takeWaiting(env, photos, me.username, `Reply_${asked.site_id}_${cairoDay().slice(8)}-${cairoDay().slice(5, 7)}`);
    if (typeof pics === 'string') return fail(pics);
    const answer = env.DB.prepare('UPDATE requests SET state=?, reply=?, closed_at=?, closed_by=? WHERE id=?')
      .bind(...(state === 'open' ? ['open', '', null, ''] : [state, cleanText(reply, 500), now(), me.display]), asked.id);
    // a new answer takes the place of the one before, with its photos
    await env.DB.batch([answer, ...(state === 'open' ? [] : [env.DB.prepare('DELETE FROM photos WHERE about=?').bind('r:' + asked.id)]), ...photoStatements(env, pics, '?2', 'r:' + asked.id, `${asked.kind}:${asked.site_id}`, asked.supplier)]);
    return json({ ok: true });
  }

  // ---- e-mails that ask for a CR. The text, the addresses, the CR numbers and the names list are the same for everybody and the admin
  // changes them; the signature and the Cc of each person are their own. The e-mails are made on the page: nothing is sent from here.
  if (path === '/api/admin/mail' && method === 'GET') {
    // the names list holds people's phone numbers: it stays closed to a login anybody could guess
    const names = await setting(env, 'mail_names', null), shut = !!names && await firstPassword(me), mine = await setting(env, 'mail_me:' + me.username, null);
    // the last one of each site for each day of work. One that does not say its day was made for the next 8 in the morning, when it left
    const { results: made } = await env.DB.prepare(`SELECT m.site_key key, m.site_id site, m.supplier sbc, m.cr, m.name, m.phone, m.created_at at, m.day, COALESCE(u.display, m.created_by) who
      FROM mails m LEFT JOIN users u ON u.username = m.created_by WHERE m.id IN (SELECT MAX(id) FROM mails GROUP BY site_key, day)
      AND (?1 IS NULL OR m.created_by = ?2 OR m.site_key IN (SELECT value FROM json_each(?1))) ORDER BY m.id DESC LIMIT 3000`).bind(await myKeys(), as.username).all(); for (const m of made) m.day ||= cairoDay(Date.parse(m.at) + 16 * 36e5);
    // whose turn was long ago comes first when the page picks names: the last day each phone was in an e-mail, whoever made it
    const { results: used } = shut ? { results: [] } : await env.DB.prepare("SELECT phone, MAX(created_at) at FROM mails WHERE phone <> '' GROUP BY phone").all();
    // who has a TCR open, whoever of the team asked for it: they cannot be in an e-mail for another site. phone -> [site key, site, who asked]
    const held = {}; if (!shut) for (const h of (await heldOf(env, LEND)).list.reverse()) for (const n of numbers(h.phone)) (held[n] ||= []).push([h.key, h.site, h.display]);
    // the person that the e-mail loop has chosen already for a site: the page takes the same one, so one site does not hold two people
    const chosen = shut ? [] : (await env.DB.prepare("SELECT day || '|' || site_key id, name, phone, sbc FROM loop WHERE who = ? AND day >= ? AND phone <> '' AND skip = 0").bind(as.username, cairoDay()).all()).results;
    return json({ held, chosen: Object.fromEntries(chosen.map((c) => [c.id, { name: c.name, phone: c.phone, sbc: c.sbc }])), set: await setting(env, 'mail', {}), used: Object.fromEntries(used.map((u) => [u.phone, cairoDay(u.at)])), names: shut ? [] : names?.list || [], namesAt: names?.at || '', count: names?.list.length || 0, shut, me: mine || { name: me.role === 'admin' ? '' : me.display, phone: '', cc: '' }, made: shut ? made.map((m) => ({ ...m, name: '', phone: '' })) : made });
  }
  if (path === '/api/admin/mail' && method === 'POST') {
    const b = await req.json().catch(() => ({})), bad = [];
    if ((b.set || b.names) && me.role !== 'admin') return fail('Only the admin can change this', 403);
    const mailList = (t) => { const a = addresses(String(t || '').slice(0, 6000)); bad.push(...a.bad); return showAddresses(a.list.slice(0, 60)); };
    if (b.set) {
      const set = await setting(env, 'mail', {}), x = b.set, has = (k) => typeof x[k] === 'string';
      for (const k of ['to', 'cc']) if (has(k)) set[k] = mailList(x[k]);
      for (const [k, max] of [['subject', 200], ['company', 80], ['address', 200], ['website', 120]]) if (has(k)) set[k] = cleanText(x[k], max);
      if (has('text')) set.text = x.text.trim().split(/\r?\n/).slice(0, 40).map((l) => cleanText(l, 500)).join('\n');
      if (has('logo')) { if (x.logo && !/^data:image\/(png|jpeg|gif);base64,[A-Za-z0-9+/=]{20,300000}$/.test(x.logo)) return fail('The logo must be a small picture (PNG or JPG)'); set.logo = x.logo; }
      for (const [k] of CASES) if (typeof x.codes?.[k] === 'string') { const c = x.codes[k].trim(); if (!/^[\w./-]{0,20}$/.test(c)) return fail(`This is not a CR number: ${cleanText(c, 30)}`); set.codes = { ...set.codes, [k]: c }; }
      if (bad.length) return fail(`This is not an e-mail address: ${cleanText(bad[0], 60)}`);
      await putSetting(env, 'mail', set);
    }
    if (b.me) {
      const mine = { name: cleanText(b.me.name, 80), phone: cleanText(b.me.phone, 40), cc: mailList(b.me.cc) };
      if (bad.length) return fail(`This is not an e-mail address: ${cleanText(bad[0], 60)}`);
      await putSetting(env, 'mail_me:' + me.username, mine);
    }
    if (Array.isArray(b.names)) { // name, phone and company: whatever else a sheet holds never comes here
      const list = b.names.slice(0, 5000).map((n) => [cleanText(n?.[0], 80), phoneOf(cleanText(n?.[1], 60)).text, cleanText(n?.[2], 60)]).filter(([n, p]) => n && p);
      if (!list.length) return fail('No names were found');
      await putSetting(env, 'mail_names', { at: now(), by: me.username, list });
    }
    return json({ ok: true });
  }
  if (path === '/api/admin/loop') return other && method !== 'GET' ? fail(`This is the loop of ${other.display}. Only ${other.display} can change it`, 403) : loopAdmin(method, req, env, LEND, as, own, me);
  // which sites an e-mail was made for
  if (path === '/api/admin/mails' && method === 'POST') {
    const { items } = await req.json().catch(() => ({}));
    const list = (Array.isArray(items) ? items : []).slice(0, 1000).map((x) => ({ k: cleanText(x?.key, 120), s: cleanText(x?.site, 60), u: cleanText(x?.sbc, 80), c: cleanText(x?.cr, 20), n: cleanText(x?.name, 80), p: cleanText(x?.phone, 40), d: isDay(x?.day) ? x.day : '' })).filter((x) => /^\w+:\S/.test(x.k) && x.s && x.c);
    if (!list.length) return fail('Nothing to note');
    const { list: held, known, last } = await heldOf(env, LEND), taken = (L) => { const c = L.map(({ item, held: h }) => `${item.n || item.p}: ${h.site}${h.display ? ` (${h.display})` : ''}`); return json({ error: `Has a TCR open on another site, not closed yet. ${c.slice(0, 5).join(', ')}${c.length > 5 ? ` and ${c.length - 5} more` : ''}`, held: L.map((c2) => c2.item.p) }, 409); };
    const clash = clashes(list, held); if (clash.length) return taken(clash);
    const at = now(), r = await env.DB.prepare(`INSERT INTO mails (site_key, site_id, supplier, cr, name, phone, day, created_at, created_by)
      SELECT value->>'k', value->>'s', value->>'u', value->>'c', value->>'n', value->>'p', value->>'d', ?2, ?3 FROM json_each(?1)
      WHERE (?4 IS NULL OR NOT EXISTS (SELECT 1 FROM site_owner o WHERE o.site_key = value->>'k' AND o.owner NOT IN (SELECT value FROM json_each(?4))) OR value->>'k' IN (SELECT value FROM json_each(?5)))
      AND NOT EXISTS (SELECT 1 FROM json_each(?1) j WHERE j.value->>'p' <> '' AND NOT (${GUARD("j.value->>'p'", '?6', '?7')}))`).bind(JSON.stringify(list), at, me.username, own, await myKeys(), known, last).run();
    if (!r.meta.changes) { const late = clashes(list, (await heldOf(env, LEND)).list); if (late.length) return taken(late); } // taken in this very moment
    return json({ ok: true, n: r.meta.changes, at, who: me.display, loop: await takeMails(env, LEND, me, own, list) });
  }

  // status of a site that was never in a daily plan
  if (path === '/api/admin/scope' && method === 'POST') {
    const { key, status, text } = await req.json().catch(() => ({}));
    if (!STATUSES.includes(status)) return fail('Pick a status');
    if (!(await allMine([String(key || '')]))) return fail('This site is not yours', 403);
    const r = await env.DB.prepare('UPDATE scope SET status=?, text=?, updated_at=? WHERE site_key=?').bind(status, cleanText(text, 1000), now(), String(key || '')).run();
    return r.meta.changes ? json({ ok: true }) : fail('This site is not in the list', 404);
  }

  // give sites to an owner ('' = back to what the plan says)
  if (path === '/api/admin/owner' && method === 'POST') {
    const { keys, owner } = await req.json().catch(() => ({}));
    const who = people(cleanText(owner, 160)), list = (Array.isArray(keys) ? keys : []).slice(0, 2000).map(String);
    if (!list.length || (owner && !who.length)) return fail('Pick a site and an owner');
    const { stmts, fresh } = await accountStatements(env, new Map(), who);
    const r = await env.DB.batch([...stmts, env.DB.prepare('UPDATE site_owner SET set_owner=?, updated_at=?, updated_by=? WHERE site_key IN (SELECT value FROM json_each(?))').bind(who.join(' / ') || null, now(), me.display, JSON.stringify(list))]);
    return json({ ok: true, n: r.at(-1).meta.changes, newOwners: fresh.map((x) => x[1]) });
  }

  if (path === '/api/admin/export' && method === 'GET') {
    const id = Number(url.searchParams.get('plan')) || (await currentPlan(env, line))?.id;
    const plan = id && await env.DB.prepare('SELECT * FROM plans WHERE id=?').bind(id).first();
    if (!plan) return fail('No plan yet', 404);
    if (me.role !== 'admin' && (!line || JSON.parse(plan.summary).who !== line)) return fail('This is not your plan', 403); // the file of the office holds everybody's sites
    const summary = JSON.parse(plan.summary), base = summary.baseId || id;
    const { results: parts } = await env.DB.prepare('SELECT b64 FROM plan_files WHERE plan_id=? ORDER BY part').bind(id).all();
    const { results: sites } = await env.DB.prepare('SELECT site_key, sheet, kind, site_id, excel_row, progress FROM sites WHERE plan_id=?').bind(id).all();
    // only the feedback of this plan's day: a site nobody reported keeps its Progress cell as it was in the sheet
    // (text that came from the sheet itself is already in its cell)
    const { results: fb } = await env.DB.prepare(`SELECT f.site_key, f.status, f.text, f.created_at, f.plan_id FROM feedback f
      JOIN (SELECT site_key, MAX(id) mid FROM feedback WHERE plan_id=? GROUP BY site_key) x ON f.id = x.mid WHERE f.author <> ?`).bind(base, SHEET).all();
    const fmap = {}; for (const f of fb) fmap[f.site_key] = f;
    return json({ filename: plan.filename, summary, fileB64: parts.map((p) => p.b64).join(''),
      rows: sites.map((s) => ({ sheet: s.sheet, kind: s.kind, key: s.site_key.slice(s.kind.length + 1), siteId: s.site_id, row: s.excel_row, original: s.progress, feedback: fmap[s.site_key] || null, planId: id })) });
  }

  if (path === '/api/admin/settings' && method === 'POST') {
    const { hidden, manager, chief } = await req.json().catch(() => ({}));
    if (typeof chief === 'string') { // whose the office's plans are from now on; '' = as the Owner column says. The admin's e-mail loop is that person's too
      const u = chief && await env.DB.prepare("SELECT username, display FROM users WHERE username=? AND role='owner' AND active=1").bind(loginName(chief)).first();
      if (chief && !u) return fail('There is no such owner', 404);
      if (u && await env.DB.prepare(`SELECT 1 FROM plans WHERE ${LINE}=?1 UNION ALL SELECT 1 FROM removed_plans WHERE ${LINE}=?1 LIMIT 1`).bind(u.username).first()) return fail(`${u.display} has plans of their own already`, 409);
      await putSetting(env, 'chief', u ? u.display : '');
      if (u) await putSetting(env, 'loop:' + me.username, { ...await setting(env, 'loop:' + me.username, {}), owner: u.display });
    }
    if (manager) { // who follows the sites of a supplier that have no owner in the plan ('' = nobody in particular)
      const all = await setting(env, 'managers', {}), u = loginName(manager.supplier), who = people(cleanText(manager.name, 160));
      if (who.length) all[u] = who.join(' / '); else delete all[u];
      await putSetting(env, 'managers', all);
      const { stmts } = await accountStatements(env, new Map(), who);
      await env.DB.batch([...stmts, env.DB.prepare('UPDATE site_owner SET sup_owner=? WHERE supplier=?').bind(who.join(' / '), u)]);
    }
    if (Array.isArray(hidden)) await putSetting(env, 'hidden_columns', hidden.map(String).slice(0, 200));
    return json({ ok: true, hidden: await hiddenColumns(env) });
  }

  if (path === '/api/admin/user' && method === 'POST') {
    const { username, action, role } = await req.json().catch(() => ({}));
    const u = loginName(username);
    if (u === me.username && action !== 'reset') return fail('You cannot change your own account here');
    if (action === 'reset') {
      const salt = randHex(16);
      await env.DB.prepare('UPDATE users SET salt=?, hash=? WHERE username=?').bind(salt, await hashPassword(DEFAULT_PASSWORD, salt), u).run();
    } else if (action === 'disable' || action === 'enable') {
      await env.DB.prepare('UPDATE users SET active=? WHERE username=?').bind(action === 'enable' ? 1 : 0, u).run();
    } else if (action === 'add') {
      if (!u) return fail('Name needed');
      if (await env.DB.prepare('SELECT 1 FROM users WHERE username=?').bind(u).first()) return fail('This name already has an account');
      await createUser(env, u, cleanText(username, 80), role === 'owner' ? 'owner' : 'supplier');
    } else return fail('Unknown action');
    return json({ ok: true });
  }

  return fail('Not found', 404);
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.pathname.startsWith('/api/')) {
      try { return await handle(req, env); } catch (e) { return fail(String(e && e.message || e), 500); }
    }
    if (url.pathname.startsWith('/f/')) return servePhoto(req, env);
    let p = url.pathname === '/' ? '/login.html' : url.pathname;
    if (!STATIC[p] && STATIC[p + '.html']) p += '.html';
    const f = STATIC[p];
    if (!f) return new Response('Not found', { status: 404 });
    const bin = Uint8Array.from(atob(f.b64), (c) => c.charCodeAt(0));
    const cache = p.startsWith('/vendor/') ? 'public, max-age=604800' : 'no-cache';
    return new Response(bin, { headers: { 'content-type': f.type, 'cache-control': cache } });
  },
};
