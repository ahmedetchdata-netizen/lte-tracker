// Photos that go with an answer (the e-mail that gives access): picking, pasting or dropping them, showing them, saving them on the phone.
import { esc, toast } from './common.js';
const MAX = 5, kept = new Map(), words = new Map(); // kept outside the page's html, so a redraw never loses a photo or a half-written message
let into = '', input = null;

// a photo from a phone or a screenshot -> a JPEG of a few hundred KB; a long e-mail keeps its height and stays readable
async function shrink(file) {
  const src = URL.createObjectURL(file), img = new Image();
  try {
    img.src = src;
    try { await img.decode(); } catch { throw new Error('This file is not a photo · الملف ده مش صورة'); }
    const w = img.naturalWidth || 1, h = img.naturalHeight || 1;
    for (let area = 3.2e6, q = .85; ; area *= .7, q = Math.max(.6, q - .07)) {
      const k = Math.min(1, Math.sqrt(area / (w * h)), 8000 / Math.max(w, h)), c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(w * k)); c.height = Math.max(1, Math.round(h * k));
      const x = c.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height); x.imageSmoothingQuality = 'high'; x.drawImage(img, 0, 0, c.width, c.height);
      const b64 = c.toDataURL('image/jpeg', q).split(',')[1] || '';
      if (b64 && (b64.length < 700000 || area < 5e5)) return b64;
      if (!b64) throw new Error('Could not read this photo · الصورة مش بتتقري');
    }
  } finally { URL.revokeObjectURL(src); }
}

export const photosFor = (key) => kept.get(key) || [];
export const wordsFor = (key) => words.get(key) || '';
export const sent = (key) => { kept.delete(key); words.delete(key); };
export const unsent = () => [...kept.values()].some((l) => l.length) || [...words.values()].some(Boolean);
const inside = (key, label) => `${photosFor(key).map((b, i) => `<span class="ph"><img src="data:image/jpeg;base64,${b}" alt="Photo ${i + 1}"><button type="button" data-delpic="${i}" aria-label="Remove the photo">✕</button></span>`).join('')}
  ${photosFor(key).length < MAX ? `<button type="button" class="btn addpic" data-addpic>${photosFor(key).length ? '＋ Another photo' : '📷 ' + esc(label)}</button>` : ''}`;
export const photoBox = (key, label) => `<div class="pics" data-pics="${esc(key)}" data-label="${esc(label)}">${inside(key, label)}</div>`;
const redraw = (key) => document.querySelectorAll('[data-pics]').forEach((b) => { if (b.dataset.pics === key) b.innerHTML = inside(key, b.dataset.label); });

async function add(key, files) {
  for (const f of files) {
    if (photosFor(key).length >= MAX) { toast(`At most ${MAX} photos`, true); break; }
    try { const b = await shrink(f); kept.set(key, [...photosFor(key), b]); redraw(key); } catch (e) { toast(e.message, true); }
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
