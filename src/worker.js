// LTE Site Tracker - Cloudflare Worker (API) + static pages from /public (packed by scripts/embed.mjs)
import STATIC from './static.js';
const DEFAULT_PASSWORD = '1234';
const SESSION_DAYS = 30;
const PART = 900000; // characters of base64 per stored file part

export const STATUSES = ['not_started', 'team_on_site', 'working', 'done', 'access', 'material', 'hold'];
const DEFAULT_HIDDEN = ['owner', 'po', 'du id', 'mno id', 'base line', 'org name', 'sbc', 'progress'];

const json = (data, status = 200, headers = {}) =>
  new Response(JSON.stringify(data), { status, headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', ...headers } });
const fail = (msg, status = 400) => json({ error: msg }, status);
const now = () => new Date().toISOString();
const loginName = (s) => String(s || '').toLowerCase().replace(/\s+/g, ' ').trim();
const normHead = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();

const enc = new TextEncoder();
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
  schemaReady = true;
}

async function createUser(env, display, shown, role) {
  const salt = randHex(16);
  const hash = await hashPassword(DEFAULT_PASSWORD, salt);
  await env.DB.prepare('INSERT OR IGNORE INTO users (username, display, role, salt, hash, created_at) VALUES (?,?,?,?,?,?)')
    .bind(loginName(display), shown, role, salt, hash, now()).run();
}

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
  const body = btoa(JSON.stringify({ u: user.username, r: user.role, e: Date.now() + SESSION_DAYS * 864e5, h: user.hash.slice(0, 8) }));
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
  let p; try { p = JSON.parse(atob(body)); } catch { return null; }
  if (p.e < Date.now()) return null;
  const user = await env.DB.prepare('SELECT username, display, role, hash, active FROM users WHERE username=?').bind(p.u).first();
  // a password change ends older sessions
  if (!user || !user.active || user.hash.slice(0, 8) !== p.h) return null;
  return user;
}

const cookie = (token, maxAge) => `lte_s=${encodeURIComponent(token)}; Path=/; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Lax`;

async function currentPlan(env) {
  return env.DB.prepare('SELECT id, filename, uploaded_at, uploaded_by, summary FROM plans ORDER BY id DESC LIMIT 1').first();
}

async function hiddenColumns(env) {
  return setting(env, 'hidden_columns', DEFAULT_HIDDEN);
}

// latest feedback per site, for the sites of one plan
async function latestFeedback(env, planId, supplier) {
  const q = supplier
    ? env.DB.prepare(`SELECT f.* FROM feedback f JOIN (SELECT site_key, MAX(id) mid FROM feedback WHERE supplier=? GROUP BY site_key) x ON f.id = x.mid`).bind(supplier)
    : env.DB.prepare(`SELECT f.* FROM feedback f JOIN (SELECT site_key, MAX(id) mid FROM feedback GROUP BY site_key) x ON f.id = x.mid`);
  const { results } = await q.all();
  const map = {};
  for (const f of results) map[f.site_key] = f;
  return map;
}

async function handle(req, env) {
  const url = new URL(req.url);
  const path = url.pathname.replace(/\/+$/, '');
  const method = req.method;
  await ensureSchema(env);

  if (path === '/api/login' && method === 'POST') {
    const { username, password } = await req.json().catch(() => ({}));
    const u = await env.DB.prepare('SELECT * FROM users WHERE username=?').bind(loginName(username)).first();
    if (!u || !u.active || (await hashPassword(String(password || ''), u.salt)) !== u.hash) return fail('Wrong name or password', 401);
    await env.DB.prepare('UPDATE users SET last_login=? WHERE username=?').bind(now(), u.username).run();
    const token = await makeToken(env, u);
    return json({ ok: true, role: u.role, display: u.display, token, mustChange: String(password) === DEFAULT_PASSWORD },
      200, { 'set-cookie': cookie(token, SESSION_DAYS * 86400) });
  }
  if (path === '/api/logout') return json({ ok: true }, 200, { 'set-cookie': cookie('', 0) });

  const me = await readSession(env, req);
  if (!me) return fail('Please log in', 401);

  if (path === '/api/me') return json({ username: me.username, display: me.display, role: me.role });

  if (path === '/api/password' && method === 'POST') {
    const { oldPassword, newPassword } = await req.json().catch(() => ({}));
    const u = await env.DB.prepare('SELECT * FROM users WHERE username=?').bind(me.username).first();
    if ((await hashPassword(String(oldPassword || ''), u.salt)) !== u.hash) return fail('Current password is wrong', 403);
    if (!newPassword || String(newPassword).length < 4) return fail('New password: at least 4 characters');
    const salt = randHex(16);
    const hash = await hashPassword(String(newPassword), salt);
    await env.DB.prepare('UPDATE users SET salt=?, hash=? WHERE username=?').bind(salt, hash, me.username).run();
    const token = await makeToken(env, { ...u, hash });
    return json({ ok: true, token }, 200, { 'set-cookie': cookie(token, SESSION_DAYS * 86400) });
  }

  // ---------------- supplier ----------------
  if (path === '/api/my/sites' && method === 'GET') {
    const plan = await currentPlan(env);
    if (!plan) return json({ plan: null, sites: [] });
    const sup = me.role === 'admin' ? loginName(url.searchParams.get('supplier')) : me.username;
    const { results } = await env.DB.prepare('SELECT site_key, tab_key, kind, site_id, last4, data, flags FROM sites WHERE plan_id=? AND supplier=? ORDER BY kind, site_id')
      .bind(plan.id, sup).all();
    const hidden = new Set((await hiddenColumns(env)).map(normHead));
    const last = await latestFeedback(env, plan.id, sup);
    const tabs = JSON.parse(plan.summary).tabs.map((t) => ({ key: t.key, label: t.label }));
    const sites = results.map((s) => {
      const data = JSON.parse(s.data);
      const fields = Object.entries(data).filter(([h, v]) => v && !hidden.has(normHead(h)) && !/^column [a-z]+$/i.test(h));
      const f = last[s.site_key];
      return { key: s.site_key, tab: s.tab_key, kind: s.kind, siteId: s.site_id, last4: s.last4, fields,
        last: f ? { status: f.status, text: f.text, at: f.created_at, today: f.plan_id === plan.id } : null };
    });
    return json({ plan: { id: plan.id, filename: plan.filename, uploadedAt: plan.uploaded_at }, tabs, sites });
  }

  if (path === '/api/my/history' && method === 'GET') {
    const key = url.searchParams.get('key') || '';
    const sup = me.role === 'admin' ? null : me.username;
    const q = sup
      ? env.DB.prepare('SELECT status, text, author, created_at FROM feedback WHERE site_key=? AND supplier=? ORDER BY id DESC LIMIT 30').bind(key, sup)
      : env.DB.prepare('SELECT status, text, author, created_at FROM feedback WHERE site_key=? ORDER BY id DESC LIMIT 30').bind(key);
    return json({ history: (await q.all()).results });
  }

  if (path === '/api/my/feedback' && method === 'POST') {
    const { key, status, text } = await req.json().catch(() => ({}));
    if (!STATUSES.includes(status)) return fail('Pick a status');
    const plan = await currentPlan(env);
    if (!plan) return fail('No plan yet');
    const site = await env.DB.prepare('SELECT site_key, site_id, supplier FROM sites WHERE plan_id=? AND site_key=?').bind(plan.id, String(key || '')).first();
    if (!site) return fail('This site is not in today\'s plan', 404);
    if (me.role !== 'admin' && site.supplier !== me.username) return fail('This site is not yours', 403);
    const clean = String(text || '').replace(/\s+/g, ' ').trim().slice(0, 1000);
    await env.DB.prepare('INSERT INTO feedback (site_key, site_id, supplier, plan_id, status, text, author, created_at) VALUES (?,?,?,?,?,?,?,?)')
      .bind(site.site_key, site.site_id, site.supplier, plan.id, status, clean, me.username, now()).run();
    return json({ ok: true });
  }

  // ---------------- admin ----------------
  if (!path.startsWith('/api/admin/')) return fail('Not found', 404);
  if (me.role !== 'admin') return fail('Admins only', 403);

  if (path === '/api/admin/plan' && method === 'POST') {
    const body = await req.json().catch(() => null);
    if (!body || !Array.isArray(body.tabs) || !body.fileB64) return fail('Upload is missing the file or its tabs');
    const summary = { tabs: body.tabs.map((t) => ({ key: t.key, sheet: t.sheet, kind: t.kind, label: t.label, headerRow: t.headerRow,
      headers: t.headers, progressCol: t.progressCol, progressAdded: t.progressAdded, skipped: t.skipped, notes: t.notes, count: t.sites.length })) };
    const ins = await env.DB.prepare('INSERT INTO plans (filename, uploaded_at, uploaded_by, summary) VALUES (?,?,?,?)')
      .bind(String(body.filename || 'plan.xlsx').slice(0, 200), now(), me.username, JSON.stringify(summary)).run();
    const planId = ins.meta.last_row_id;
    const stmts = [];
    for (let i = 0, p = 0; i < body.fileB64.length; i += PART, p++) {
      stmts.push(env.DB.prepare('INSERT INTO plan_files (plan_id, part, b64) VALUES (?,?,?)').bind(planId, p, body.fileB64.slice(i, i + PART)));
    }
    const suppliers = new Map();
    const seen = new Set();
    for (const t of body.tabs) {
      for (const s of t.sites) {
        const key = `${t.key}:${s.siteId}`;
        if (seen.has(key)) continue; // a site twice in one tab: the first row wins
        seen.add(key);
        const sup = loginName(s.supplier);
        if (sup) suppliers.set(sup, s.supplier);
        stmts.push(env.DB.prepare(`INSERT INTO sites (plan_id, site_key, tab_key, sheet, kind, excel_row, site_id, last4, supplier, data, progress, flags)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?)`).bind(planId, key, t.key, t.sheet, t.kind, s.excelRow, s.siteId, s.last4, sup,
          JSON.stringify(s.data || {}), String(s.progress || ''), (s.flags || []).join(',')));
      }
    }
    for (let i = 0; i < stmts.length; i += 50) await env.DB.batch(stmts.slice(i, i + 50));
    const created = [];
    for (const [u, shown] of suppliers) {
      const ex = await env.DB.prepare('SELECT username FROM users WHERE username=?').bind(u).first();
      if (!ex) { await createUser(env, u, shown, 'supplier'); created.push(shown); }
    }
    return json({ ok: true, planId, sites: seen.size, newSuppliers: created });
  }

  if (path === '/api/admin/overview' && method === 'GET') {
    const plan = await currentPlan(env);
    if (!plan) return json({ plan: null });
    const { results: sites } = await env.DB.prepare('SELECT site_key, tab_key, sheet, kind, excel_row, site_id, last4, supplier, data, progress, flags FROM sites WHERE plan_id=?').bind(plan.id).all();
    const last = await latestFeedback(env, plan.id, null);
    const { results: users } = await env.DB.prepare("SELECT username, display, role, active, last_login FROM users ORDER BY role, display").all();
    // feedback per day (Cairo time), last 30 days
    const { results: daily } = await env.DB.prepare(`SELECT substr(datetime(created_at, '+2 hours'), 1, 10) d, status, COUNT(DISTINCT site_key) n
      FROM feedback WHERE created_at >= ? GROUP BY d, status ORDER BY d`).bind(new Date(Date.now() - 30 * 864e5).toISOString()).all();
    const { results: plans } = await env.DB.prepare('SELECT id, filename, uploaded_at FROM plans ORDER BY id DESC LIMIT 30').all();
    return json({
      plan: { id: plan.id, filename: plan.filename, uploadedAt: plan.uploaded_at, uploadedBy: plan.uploaded_by, ...JSON.parse(plan.summary) },
      sites: sites.map((s) => ({ ...s, data: JSON.parse(s.data), flags: s.flags ? s.flags.split(',') : [], last: last[s.site_key] || null })),
      users, daily, plans, hidden: await hiddenColumns(env),
    });
  }

  if (path === '/api/admin/export' && method === 'GET') {
    const id = Number(url.searchParams.get('plan')) || (await currentPlan(env))?.id;
    if (!id) return fail('No plan yet', 404);
    const plan = await env.DB.prepare('SELECT * FROM plans WHERE id=?').bind(id).first();
    const { results: parts } = await env.DB.prepare('SELECT b64 FROM plan_files WHERE plan_id=? ORDER BY part').bind(id).all();
    const { results: sites } = await env.DB.prepare('SELECT site_key, sheet, excel_row, progress FROM sites WHERE plan_id=?').bind(id).all();
    // the feedback given while this plan was the live one, else the latest one before it
    const { results: fb } = await env.DB.prepare(`SELECT f.site_key, f.status, f.text, f.created_at, f.plan_id FROM feedback f
      JOIN (SELECT site_key, MAX(id) mid FROM feedback WHERE plan_id <= ? GROUP BY site_key) x ON f.id = x.mid`).bind(id).all();
    const fmap = {}; for (const f of fb) fmap[f.site_key] = f;
    return json({ filename: plan.filename, summary: JSON.parse(plan.summary), fileB64: parts.map((p) => p.b64).join(''),
      rows: sites.map((s) => ({ sheet: s.sheet, row: s.excel_row, original: s.progress, feedback: fmap[s.site_key] || null, planId: id })) });
  }

  if (path === '/api/admin/settings' && method === 'POST') {
    const { hidden } = await req.json().catch(() => ({}));
    if (Array.isArray(hidden)) await putSetting(env, 'hidden_columns', hidden.map(String).slice(0, 200));
    return json({ ok: true, hidden: await hiddenColumns(env) });
  }

  if (path === '/api/admin/user' && method === 'POST') {
    const { username, action } = await req.json().catch(() => ({}));
    const u = loginName(username);
    if (u === me.username && action !== 'reset') return fail('You cannot change your own account here');
    if (action === 'reset') {
      const salt = randHex(16);
      await env.DB.prepare('UPDATE users SET salt=?, hash=? WHERE username=?').bind(salt, await hashPassword(DEFAULT_PASSWORD, salt), u).run();
    } else if (action === 'disable' || action === 'enable') {
      await env.DB.prepare('UPDATE users SET active=? WHERE username=?').bind(action === 'enable' ? 1 : 0, u).run();
    } else if (action === 'add') {
      if (!u) return fail('Name needed');
      await createUser(env, u, String(username).trim(), 'supplier');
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
    let p = url.pathname === '/' ? '/login.html' : url.pathname;
    if (!STATIC[p] && STATIC[p + '.html']) p += '.html';
    const f = STATIC[p];
    if (!f) return new Response('Not found', { status: 404 });
    const bin = Uint8Array.from(atob(f.b64), (c) => c.charCodeAt(0));
    const cache = p.startsWith('/vendor/') ? 'public, max-age=604800' : 'no-cache';
    return new Response(bin, { headers: { 'content-type': f.type, 'cache-control': cache } });
  },
};
