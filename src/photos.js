// Photos the office sends with an answer (the e-mail that gives access to a site). They are kept in the database and opened through
// links that are signed and run out, so an <img> or the phone's own browser can show them without signing in.
const enc = new TextEncoder();
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
const EXT = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp' };
const MAX = 5, MAX_BYTES = 1050000; // the database takes 2 MB a row; the page makes the photos smaller than this

async function signer(env) {
  const secret = env.SESSION_SECRET || JSON.parse((await env.DB.prepare("SELECT v FROM settings WHERE k='session_secret'").first())?.v || 'null');
  if (!secret) return null;
  const key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return async (id, until) => hex(await crypto.subtle.sign('HMAC', key, enc.encode(`photo|${id}|${until}`)));
}

// The bytes a page sent -> { type, b64 }; a text when something is wrong with them. The type is read from the bytes, not believed.
export function readPhoto(buf) {
  const u = new Uint8Array(buf), head = String.fromCharCode(...u.subarray(0, 12));
  const type = head.startsWith('\xff\xd8\xff') ? 'image/jpeg' : head.startsWith('\x89PNG\r\n') ? 'image/png' : /^RIFF[^]{4}WEBP/.test(head) ? 'image/webp' : '';
  if (!type) return 'This file is not a photo';
  if (u.length > MAX_BYTES) return 'This photo is too big';
  let bin = ''; for (let i = 0; i < u.length; i += 0x8000) bin += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
  return { type, b64: btoa(bin) };
}
// A photo is uploaded first, on its own, and waits (about = 'new') until the answer it belongs to is sent.
export async function keepPhoto(env, buf, by) {
  const p = readPhoto(buf); if (typeof p === 'string') return { error: p };
  const id = hex(crypto.getRandomValues(new Uint8Array(16))), at = new Date();
  await env.DB.batch([env.DB.prepare("DELETE FROM photos WHERE about='new' AND created_at < ?").bind(new Date(at - 864e5).toISOString()), // uploaded, never sent
    env.DB.prepare("INSERT INTO photos (id, about, site_key, supplier, name, type, created_at, created_by, b64) VALUES (?,'new','','','',?,?,?,?)").bind(id, p.type, at.toISOString(), by, p.b64)]);
  return { id };
}
// the uploaded photos that go with an answer, named after the site; a text when one is not there
export async function takeWaiting(env, ids, by, prefix) {
  if (!Array.isArray(ids) || !ids.length) return [];
  if (ids.length > MAX) return `At most ${MAX} photos`;
  if (!ids.every((x) => /^[0-9a-f]{32}$/.test(x))) return 'The page is old: refresh it and send again · اعمل ريفريش للصفحة وابعت تاني';
  const { results } = await env.DB.prepare("SELECT id, type FROM photos WHERE about='new' AND created_by=? AND id IN (SELECT value FROM json_each(?))").bind(by, JSON.stringify(ids)).all();
  const type = Object.fromEntries(results.map((r) => [r.id, r.type]));
  if (!ids.every((x) => type[x])) return 'A photo did not arrive, add it again · الصورة موصلتش، ضيفها تاني';
  return ids.map((id, i) => ({ id, name: `${prefix}${i ? '_' + (i + 1) : ''}.${EXT[type[id]]}` }));
}

// [{ id, name, ... }] -> the same with `url` instead of `id`. The link works until the end of tomorrow, and stays the same all day so a phone keeps the picture.
export async function withLinks(env, rows) {
  if (!rows.length) return [];
  const sign = await signer(env), until = Math.floor(Date.now() / 864e5) + 2;
  return Promise.all(rows.map(async ({ id, ...r }) => ({ ...r, url: `/f/${id}.${until}.${await sign(id, until)}/${encodeURIComponent(r.name)}` })));
}

export async function servePhoto(req, env, download) {
  const no = () => new Response('This link has run out. Open the photo from the app again.\nاللينك انتهى، افتح الصورة من التطبيق تاني', { status: 404, headers: { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' } });
  const url = new URL(req.url), [, id, until, sig] = url.pathname.match(/^\/f\/([0-9a-f]{32})\.(\d{5})\.([0-9a-f]{64})\/[^/]*$/) || [];
  if (!id || !['GET', 'HEAD'].includes(req.method) || Number(until) * 864e5 < Date.now()) return no();
  const sign = await signer(env); if (!sign || (await sign(id, until)) !== sig) return no();
  const p = await env.DB.prepare('SELECT name, type, b64 FROM photos WHERE id=?').bind(id).first(); if (!p) return no();
  const bin = atob(p.b64), bytes = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Response(req.method === 'HEAD' ? null : bytes, { headers: { 'content-type': p.type, 'content-length': String(bytes.length), 'cache-control': 'private, max-age=86400', 'x-content-type-options': 'nosniff',
    'content-disposition': `${download || url.searchParams.has('dl') ? 'attachment' : 'inline'}; filename="${p.name.replace(/[^\w.-]/g, '_')}"` } });
}
