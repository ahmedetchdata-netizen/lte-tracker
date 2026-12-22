// Photos that go with an answer (the e-mail that gives access): picking, pasting or dropping them, showing them, saving them on the phone.
import { api, esc, toast, token } from './common.js';
const MAX = 5, kept = new Map(), words = new Map(); // kept outside the page's html, so a redraw never loses a photo or a half-written message
let into = '', input = null;

// a photo from a phone or a screenshot -> a JPEG of a few hundred KB; a long e-mail keeps its height and stays readable
async function shrink(src, area = 3.2e6, q = .85, most = 700000) {
  const img = new Image(); img.src = src;
  try { await img.decode(); } catch { throw new Error('This file is not a photo · الملف ده مش صورة'); }
  const w = img.naturalWidth || 1, h = img.naturalHeight || 1;
  for (; ; area *= .7, q = Math.max(.5, q - .07)) {
    const k = Math.min(1, Math.sqrt(area / (w * h)), 8000 / Math.max(w, h)), c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(w * k)); c.height = Math.max(1, Math.round(h * k));
    const x = c.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height); x.imageSmoothingQuality = 'high'; x.drawImage(img, 0, 0, c.width, c.height);
    const b64 = c.toDataURL('image/jpeg', q).split(',')[1] || '';
    if (!b64) throw new Error('Could not read this photo · الصورة مش بتتقري');
    if (b64.length < most || area < 5e5) return b64;
  }
}
const bytes = (b64) => { const bin = atob(b64), u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return u; };
// One photo to the server -> its id. Some networks answer instead of our server (their answer is not JSON) or cut the line. Then the
// photo goes once more, much smaller; if that is refused too, the message says it is the network. What answered is kept on the server.
async function upload(b64) {
  let status = 0;
  for (const small of localStorage.getItem('lte_small') ? [true] : [false, true]) {
    const body = bytes(small ? await shrink('data:image/jpeg;base64,' + b64, 1.1e6, .6, 170000) : b64), seen = { what: small ? 'small photo' : 'photo', size: String(body.length), agent: navigator.userAgent };
    try {
      const res = await fetch('/api/my/photo', { method: 'POST', headers: { 'content-type': 'image/jpeg', authorization: `Bearer ${token()}` }, body, credentials: 'same-origin' }), said = await res.text();
      let data = null; try { data = JSON.parse(said); } catch { /* not our server */ }
      if (data?.id) { if (small) localStorage.setItem('lte_small', '1'); return data.id; }
      if (data?.error) throw Object.assign(new Error(data.error), { ours: true });
      status = res.status; Object.assign(seen, { status: String(status), type: res.headers.get('content-type'), server: res.headers.get('server'), ray: res.headers.get('cf-ray'), said: said.replace(/<style[^]*?<\/style>|<script[^]*?<\/script>|<[^>]+>/gi, ' ') });
    } catch (e) { if (e.ours) throw e; Object.assign(seen, { status: 'no answer', said: e.message }); }
    await api('/api/my/trouble', { method: 'POST', body: seen }).catch(() => {});
  }
  throw new Error(`The network you are on does not let photos through${status ? ` (${status})` : ''}. Send it from the phone on mobile data · الشبكة دي مش بتعدي الصور، ابعتها من الموبايل على نت الخط`);
}
// all photos of an answer -> their ids; what already went up is not sent twice
const gone = new Map();
export async function uploadFor(key) {
  const ids = []; for (const b of photosFor(key)) { if (!gone.has(b)) gone.set(b, await upload(b)); ids.push(gone.get(b)); }
  return ids;
}

export const photosFor = (key) => kept.get(key) || [];
export const wordsFor = (key) => words.get(key) || '';
export const sent = (key) => { photosFor(key).forEach((b) => gone.delete(b)); kept.delete(key); words.delete(key); };
export const unsent = () => [...kept.values()].some((l) => l.length) || [...words.values()].some(Boolean);
const inside = (key, label) => `${photosFor(key).map((b, i) => `<span class="ph"><img src="data:image/jpeg;base64,${b}" alt="Photo ${i + 1}"><button type="button" data-delpic="${i}" aria-label="Remove the photo">✕</button></span>`).join('')}
  ${photosFor(key).length < MAX ? `<button type="button" class="btn addpic" data-addpic>${photosFor(key).length ? '＋ Another photo' : '📷 ' + esc(label)}</button>` : ''}`;
export const photoBox = (key, label) => `<div class="pics" data-pics="${esc(key)}" data-label="${esc(label)}">${inside(key, label)}</div>`;
const redraw = (key) => document.querySelectorAll('[data-pics]').forEach((b) => { if (b.dataset.pics !== key) return; b.innerHTML = inside(key, b.dataset.label); if (photosFor(key).length) b.closest('details')?.setAttribute('open', ''); });

async function add(key, files) {
  for (const f of files) {
    if (photosFor(key).length >= MAX) { toast(`At most ${MAX} photos`, true); break; }
    const src = URL.createObjectURL(f);
    try { const b = await shrink(src); kept.set(key, [...photosFor(key), b]); redraw(key); } catch (e) { toast(e.message, true); } finally { URL.revokeObjectURL(src); }
  }
}
// for the pages where the office answers
export function takePhotos() {
  input = document.createElement('input'); input.type = 'file'; input.accept = 'image/*'; input.multiple = true; input.hidden = true; input.id = 'photoIn'; document.body.appendChild(input);
  input.onchange = () => { const f = [...input.files]; input.value = ''; add(into, f); };
  const boxOf = (el) => el?.closest?.('[data-pics]') || el?.closest?.('.rq')?.querySelector('[data-pics]');
  document.addEventListener('click', (e) => {
    const box = boxOf(e.target); if (box) into = box.dataset.pics;
    const del = e.target.closest?.('[data-delpic]');
    if (del) { kept.set(into, photosFor(into).filter((_, i) => i !== Number(del.dataset.delpic))); redraw(into); } else if (e.target.closest?.('[data-addpic]')) input.click();
  });
  document.addEventListener('focusin', (e) => { const box = boxOf(e.target); if (box) into = box.dataset.pics; });
  document.addEventListener('input', (e) => { if (e.target.dataset?.say) words.set(e.target.dataset.say, e.target.value.trim()); });
  const photos = (d) => [...(d?.files || [])].filter((f) => f.type.startsWith('image/'));
  // Ctrl+V of a screenshot: into the site that is open, else the card used last, else the only one there is
  document.addEventListener('paste', (e) => {
    const f = photos(e.clipboardData); if (!f.length) return;
    const all = [...(document.querySelector('.drawer.open') || document).querySelectorAll('[data-pics]')].filter((b) => !b.closest('.drawer:not(.open)')), box = all.find((b) => b.dataset.pics === into) || (all.length === 1 || document.querySelector('.drawer.open') ? all[0] : null);
    if (!box) return void (all.length && toast('Press the card of the site first, then paste', true));
    e.preventDefault(); add(box.dataset.pics, f);
  });
  document.addEventListener('dragover', (e) => { if (boxOf(e.target)) e.preventDefault(); });
  document.addEventListener('drop', (e) => { const box = boxOf(e.target); if (!box) return; e.preventDefault(); add(box.dataset.pics, photos(e.dataTransfer)); });
}

// ---------- photos that were sent ----------
const inApp = () => !!window.AndroidBridge || /LTETrackerApp/.test(navigator.userAgent);
// The Android app opens other addresses in the phone's browser, which saves the photo; `files` is that address (see src/files.js)
export const saveLink = (p, files) => (inApp() && files ? files + p.url : `${p.url}?dl=1`);
export const thumbs = (list, files) => (list?.length ? `<div class="pics sent">${list.map((p) => `<button type="button" class="ph" data-photo="${esc(p.url)}" data-save="${esc(saveLink(p, files))}" data-name="${esc(p.name)}" aria-label="Open ${esc(p.name)}"><img src="${esc(p.url)}" alt="" loading="lazy"></button>`).join('')}</div>` : '');
export function closePhoto() { const v = document.querySelector('.pv'); v?.remove(); return !!v; }
function openPhoto({ photo, save, name }) {
  closePhoto();
  const v = document.createElement('div'); v.className = 'pv';
  v.innerHTML = `<div class="pv-bar"><b class="num">${esc(name)}</b><a class="btn primary" href="${esc(save)}" download="${esc(name)}">⬇ Download · حمّل</a><button class="btn ghost" aria-label="Close">✕</button></div><div class="pv-in"><img src="${esc(photo)}" alt="${esc(name)}"></div>`;
  v.querySelector('button').onclick = () => history.back();
  v.querySelector('img').onclick = (e) => e.target.classList.toggle('big');
  document.body.appendChild(v); history.pushState({ ...history.state, photo: 1 }, ''); // the phone's back button closes the photo
}
document.addEventListener('click', (e) => { const b = e.target.closest?.('[data-photo]'); if (b) { e.preventDefault(); e.stopPropagation(); openPhoto(b.dataset); } }, true);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && document.querySelector('.pv')) history.back(); });
