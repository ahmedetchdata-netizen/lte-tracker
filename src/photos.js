// Photos the office sends with an answer (the e-mail that gives access to a site). They are kept in the database and opened through
// links that are signed and run out, so an <img> or the phone's own browser can show them without signing in.
const enc = new TextEncoder();
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
const EXT = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp' };
const MAX = 5, MAX_B64 = 1400000; // the database takes 2 MB a row; the page makes the photos smaller than this

async function signer(env) {
  const secret = env.SESSION_SECRET || JSON.parse((await env.DB.prepare("SELECT v FROM settings WHERE k='session_secret'").first())?.v || 'null');
  if (!secret) return null;
  const key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return async (id, until) => hex(await crypto.subtle.sign('HMAC', key, enc.encode(`photo|${id}|${until}`)));
}

// what a page sent -> rows to store; a text when something is wrong with it. The type is read from the bytes, not believed.
export function readPhotos(list, prefix) {
  if (!Array.isArray(list) || !list.length) return [];
  if (list.length > MAX) return `At most ${MAX} photos`;
  const out = [];
  for (const [i, p] of list.entries()) {
    const b64 = String(p || ''), type = b64.startsWith('/9j/') ? 'image/jpeg' : b64.startsWith('iVBORw0KGgo') ? 'image/png' : /^UklGR[A-Za-z0-9+/]{11}/.test(b64) && atob(b64.slice(0, 16)).slice(8) === 'WEBP' ? 'image/webp' : '';
    if (!type || !/^[A-Za-z0-9+/]+={0,2}$/.test(b64)) return 'This file is not a photo';
    if (b64.length > MAX_B64) return 'This photo is too big';
    out.push({ id: hex(crypto.getRandomValues(new Uint8Array(16))), type, b64, name: `${prefix}${i ? '_' + (i + 1) : ''}.${EXT[type]}` });
  }
  return out;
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
