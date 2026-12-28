// The e-mail that asks for the TCR of a site to be opened: which CR number goes with a site, the e-mail the way the office writes it, and a draft
// file that Outlook opens ready to send. Used by the CR e-mails page, and by the server to check what is saved.
// No address, name or phone is written here: they are kept in the database.
import { plainHead } from './shared.js';

// ---------- which CR number ----------
// There are three: C-Band has one for Cairo and one for everywhere else (Delta and Sinai), Refarming has one for all of them
export const CASES = [['cairo', 'C-Band · Cairo', 'LCAI…'], ['delta', 'C-Band · Delta and Sinai', 'LDEL… and the rest'], ['refarm', 'Refarming', 'any region']];
export const REGION = { cairo: 'Cairo', delta: 'Delta', sinai: 'Sinai', other: 'outside Cairo' };
const SAID = { cairo: /cairo|giza|قاهر|جيز/i, delta: /delta|دلتا/i, sinai: /sinai|سينا/i };
// the region is in the letters of the site code; the Region column of the plan only says it for letters we do not know
export function regionOf(site, said = '') {
  const code = /[A-Z]{3,}/.exec(String(site || '').toUpperCase())?.[0] || '';
  return (/CAI/.test(code) && 'cairo') || (/DEL/.test(code) && 'delta') || Object.keys(SAID).find((k) => SAID[k].test(said)) || (/^L?S[IN]/.test(code) && 'sinai') || (code && 'other');
}
// one of CASES, or '' when the work or the region is not known: then a person writes the number
export const caseOf = (kind, region) => (kind === 'refarm' ? 'refarm' : kind !== 'cband' || !region ? '' : region === 'cairo' ? 'cairo' : 'delta');

// ---------- phones, addresses and the list of names ----------
const digits = (t) => String(t ?? '').replace(/[٠-٩]/g, (d) => d.charCodeAt(0) - 0x660).replace(/[۰-۹]/g, (d) => d.charCodeAt(0) - 0x6F0);
// an Egyptian mobile as the office writes it, ten digits: "+20 100 000 0001", "0100 000 0001" and 1000000001 are one number. ok = no digit is missing
export function phoneOf(text) {
  const all = digits(text).split(/[/\\,;|&\n]+|\s-\s/).map((x) => x.replace(/\D/g, '')).filter((x) => x && !/^[23]\d{13}$/.test(x)) // 14 digits: a national ID, never kept
    .map((x) => { const y = x.replace(/^(00)?20(?=1\d{9}$)/, '').replace(/^0(?=1)/, ''); return [y, /^1[0125]\d{8}$/.test(y)]; });
  return { text: all.map(([x]) => x).join(' / '), ok: all.length > 0 && all.every(([, ok]) => ok) };
}

const MAIL = /[^\s<>()[\]\\,;:"'|]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/g;
// "Name <a@b.c>; Omar, Nasser <d@e.f>, g@h.i" - copied from Outlook or typed. bad = text with no address in it
export function addresses(text) {
  const t = String(text || '').replace(/[\r\n\t]+/g, ' '), list = [], bad = []; let from = 0;
  const clean = (x) => x.replace(/^[\s,;<>"']+|[\s,;<>"']+$/g, '').replace(/\s+/g, ' ');
  for (const m of t.matchAll(MAIL)) {
    const before = t.slice(from, m.index).split(';'), name = clean(before.pop()); bad.push(...before.map(clean).filter(Boolean));
    if (!list.some((x) => x.mail.toLowerCase() === m[0].toLowerCase())) list.push({ name: name.includes('@') ? '' : name, mail: m[0] });
    if (name.includes('@')) bad.push(name);
    from = m.index + m[0].length;
  }
  const rest = clean(t.slice(from)); if (rest) bad.push(rest);
  return { list, bad };
}
export const showAddresses = (list) => list.map((x) => (x.name ? `${x.name} <${x.mail}>` : x.mail)).join('; ');

// The sheet of the people allowed on site: name, mobile and company, whatever the columns are called and wherever they are. Nothing else is read
// from it: a national ID number never leaves the computer.
const NAME_HEAD = /^((full|employee|engineer|eng|technician|tech|person|member|team leader|tl) )?names?( (ar|arabic|en|english))?$|^(technician|engineer|team leader)$|^(ال)?(اسم|فني|مهندس)(?!.*(موقع|سايت|مقاول|شركه|محطه|منطقه|مشروع))( .*)?$/;
const PHONE_HEAD = /^(?!.*\b(access|spoc|owner)\b).*(\b(mobiles?|phones?|tel|telephone)\b|موبايل|تليفون|محمول|هاتف)/, FIRM_HEAD = /\b(company|sbc|sub ?con\w*|contractor|supplier|vendor|firm)\b|شركه|مقاول/;
export const isNameHead = (h) => NAME_HEAD.test(plainHead(h)), isPhoneHead = (h) => PHONE_HEAD.test(plainHead(h));
export function readNames(XLSX, buf) {
  const wb = XLSX.read(buf, { type: 'array' }), out = new Map(); let found = false;
  for (const tab of wb.SheetNames) {
    const rows = XLSX.utils.sheet_to_json(wb.Sheets[tab], { header: 1, raw: true, defval: '' }), at = (r, re) => r.findIndex((h) => re.test(plainHead(h)));
    const top = rows.slice(0, 40).findIndex((r) => at(r, NAME_HEAD) >= 0 && at(r, PHONE_HEAD) >= 0); if (top < 0) continue;
    const [n, p, c] = [NAME_HEAD, PHONE_HEAD, FIRM_HEAD].map((re) => at(rows[top], re)); found = true;
    for (const r of rows.slice(top + 1)) {
      const name = String(r[n] ?? '').replace(/\s+/g, ' ').trim(), phone = phoneOf(r[p]).text, firm = c < 0 ? tab : String(r[c] ?? '').replace(/\s+/g, ' ').trim();
      if (/\p{L}/u.test(name) && phone && !out.has(name + phone)) out.set(name + phone, [name, phone, firm]);
    }
  }
  if (!found) throw new Error('No Name and Mobile columns were found in this file');
  return [...out.values()];
}
const firmKey = (t) => plainHead(t).replace(/ /g, '');
export const sameFirm = (a, b) => !!firmKey(a) && firmKey(a) === firmKey(b);

// ---------- a technician for every e-mail ----------
const OFFICE = /^(we|te|telecom egypt|nokia|huawei|ericsson|zte)$/; // on the list too, but they are not a contractor's technicians
// Picked at random, and never anybody twice: somebody who has a TCR open cannot be asked for on another site before it is closed. First who was never in
// an e-mail, then whose turn was longest ago. When nobody is free the site gets nobody. held = phones of people who have a TCR open.
// sites = [{ id, from }]. from = the company to take somebody of, or nothing for any contractor. It is not the company that does the site in the plan: the
// CR is only a permit, and anybody on the list will do. used = { phone: the last day it was in an e-mail }, busy = phones to take only when there are no others
const callable = (names) => names.map(([name, phone, firm]) => ({ name, firm, phone: phoneOf(phone).text.split(' / ').find((p) => phoneOf(p).ok) })).filter((p) => p.phone); // a number with a digit missing is never picked
export const freeOf = (names, held) => { const gone = new Set(held); return new Set(callable(names).filter((p) => !OFFICE.test(plainHead(p.firm)) && !gone.has(p.phone)).map((p) => p.phone)).size; }; // how many contractors' technicians can be asked for now
export function deal(sites, names, { used = {}, busy = [], held = [] } = {}, random = Math.random) {
  const all = callable(names), crews = all.filter((p) => !OFFICE.test(plainHead(p.firm))), times = {}, gone = new Set(held), out = new Map(), turn = (p) => `${String(times[p.phone] || 0).padStart(6, '0')} ${used[p.phone] || ''}`;
  for (const p of busy) times[p] = (times[p] || 0) + 1;
  for (const s of sites) {
    const pool = [s.from ? all.filter((p) => sameFirm(p.firm, s.from)) : [], crews, all].find((L) => L.length)?.filter((p) => !gone.has(p.phone)) || [];
    const next = pool.reduce((a, p) => (a === null || turn(p) < a ? turn(p) : a), null), L = pool.filter((p) => turn(p) === next), p = L[Math.floor(random() * L.length)];
    if (p) { gone.add(p.phone); out.set(s.id, p); }
  }
  return out;
}

// ---------- when it leaves ----------
// "Delay Delivery" of Outlook: after Send the e-mail waits in the Outbox until this time. The office wants 8 in the morning: the next one to come
export function nextMorning(now = Date.now(), hour = 8) { const d = new Date(now); d.setHours(hour, 0, 0, 0); if (d <= now) d.setDate(d.getDate() + 1); return d.getTime(); }
export const morningOf = (day, hour = 8) => { const [y, m, d] = day.split('-').map(Number); return new Date(y, m - 1, d, hour).getTime(); }; // 8 in the morning of a day
// "Thu 24 Dec" and "8:00 AM", by the clock of this computer, the way its Outlook shows them
export const dayText = (due, now = Date.now()) => { const d = new Date(due); return d.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', ...(d.getFullYear() === new Date(now).getFullYear() ? {} : { year: 'numeric' }) }).replace(',', ''); };
export function timeText(due) {
  const say = (zone) => new Date(due).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', ...zone }).replace(/\s/g, ' '), here = say(), cairo = say({ timeZone: 'Africa/Cairo' });
  return here === cairo ? here : `${here} (${cairo} in Cairo)`; // a computer that is not on the time of Egypt
}

// ---------- the e-mail ----------
export const SUBJECT = 'Open TCR // Site {site}';
export const TEXT = 'Dears,\nKindly open TCR for below site and ==transfer to easy deployment==.';
export const COLUMNS = [['Site ID', 'site'], ['CR', 'cr'], ['Name', 'name'], ['Phone NO.', 'phone'], ['SBC', 'sbc']];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// {site}, {cr}, {name}, {phone}, {sbc}, {region} and {work} in the subject and the text
export const fillIn = (t, m) => String(t || '').replace(/\{(site|cr|name|phone|sbc|region|work)\}/gi, (_, k) => m[k.toLowerCase()] ?? '');
export const subjectOf = (m, set) => fillIn(set.subject || SUBJECT, m).replace(/\s+/g, ' ').trim();
const linesOf = (m, set) => fillIn(set.text || TEXT, m).split(/\r?\n/);

const FONT = 'font-family:"Calibri",sans-serif', ARIAL = 'font-family:"Arial",sans-serif', TAHOMA = 'font-family:"Tahoma",sans-serif';
const para = (html, css = '', attr = '') => `<p class=MsoNormal${attr} style='margin:0in;font-size:12.0pt;${FONT}${css && ';' + css}'>${html}</p>`;
const span = (css, html) => `<span style='${css}'>${html}</span>`;
const GAP = para('&nbsp;');
// how each column is written: its header, then its value
const LOOK = { site: [ARIAL, `font-size:8.0pt;${FONT};color:black`], cr: [ARIAL, `font-size:12.0pt;${FONT};color:black`], name: [FONT, `font-size:11.0pt;${ARIAL};color:black`], phone: [FONT, `font-size:11.0pt;${ARIAL};color:black`], sbc: [FONT, `font-size:12.0pt;${FONT};color:black`] };
function tableOf(m) {
  const cell = (html, css, attr = '') => `<td nowrap style='border:solid windowtext 1.0pt;${css};padding:0in 5.4pt 0in 5.4pt;height:13.1pt'>${para(html, 'text-align:center', ` align=center${attr}`)}</td>`;
  const value = (k) => (/[\u0590-\u08ff]/.test(m[k]) ? cell(`<span lang=AR-SA style='${LOOK[k][1]}'>${esc(m[k])}</span>`, 'background:white', ' dir=RTL') : cell(span(LOOK[k][1], esc(m[k])), 'background:white'));
  return `<table class=MsoNormalTable border=0 cellspacing=0 cellpadding=0 width=595 style='width:446.45pt;border-collapse:collapse'>
<tr style='height:13.1pt'>${COLUMNS.map(([h, k]) => cell(`<b>${span(`${LOOK[k][0]};color:white`, h)}</b>`, 'background:#4472C4')).join('')}</tr>
<tr style='height:13.1pt'>${COLUMNS.map(([, k]) => value(k)).join('')}</tr></table>`;
}
// name and logo on the left; phone, website and address on the right of a grey line
export function signOf(set, me, logo) {
  if (!me.name && !me.phone && !set.company && !logo) return '';
  const t = (css, html) => span(`${TAHOMA};color:#010101;${css}`, html), side = 'border:none;border-left:solid #CCCCCC 1.5pt;padding:0in 0in 0in 11.25pt', web = String(set.website || '').trim();
  const link = web && `<a href="${esc(/^https?:/i.test(web) ? web : 'http://' + web)}" style='color:#010101'><b>${t('font-size:9.0pt', esc(web))}</b></a>`;
  return `<table class=MsoNormalTable border=0 cellspacing=0 cellpadding=0 width=525 style='width:393.75pt;border-collapse:collapse'>
<tr><td width=170 valign=top style='width:127.5pt;padding:0in 7.5pt 0in 0in'>${para(`<b>${span(`font-size:11.0pt;${TAHOMA};color:#CB2121`, esc(me.name))}</b>`, 'margin-bottom:12.0pt')}${
    logo ? para(`${span(`font-size:9.0pt;${TAHOMA}`, '&nbsp;'.repeat(7) + ' ')}<img border=0 width=117 height=113 style='width:1.2187in;height:1.177in' src="${logo}" alt="${esc(set.company)}">`, 'margin-bottom:18.75pt') : ''}</td>
<td valign=top style='${side}'>${para([me.phone && t('font-size:9.0pt', esc(me.phone)), link].filter(Boolean).join('<br>') || '&nbsp;', 'margin-bottom:15.0pt')}</td></tr>${
    set.company || set.address ? `\n<tr><td></td><td valign=top style='${side}'>${para([set.company && `<b>${t('font-size:8.5pt', esc(set.company))}</b>`, set.address && t('font-size:8.5pt', esc(set.address))].filter(Boolean).join(' '), 'margin-top:3.75pt')}</td></tr>` : ''}</table>`;
}
// m = { site, cr, name, phone, sbc, region, work }, set = what is the same in every e-mail, me = { name, phone } of the sender.
// logo = where the picture is read from ('' = none); bare = without the signature, to paste into an e-mail that already has one
export function mailHtml(m, set, me = {}, { logo = '', bare = false } = {}) {
  const blue = (l) => esc(l).replace(/==(.+?)==/g, (_, x) => span('background:yellow;mso-highlight:yellow', x)), lines = linesOf(m, set);
  const text = lines.map((l, i) => (!l.trim() ? GAP : para(i ? span('color:#002060', blue(l.trim())) : `<b>${span('color:#002060', blue(l.trim()))}</b>`, i ? 'text-indent:.5in;margin-bottom:6.0pt' : 'margin-bottom:12.0pt'))).join('\n');
  return `${text}\n${GAP}\n${tableOf(m)}\n${bare ? '' : `${GAP}\n${GAP}\n${signOf(set, me, logo)}`}`;
}
const page = (html) => `<html><head><meta http-equiv="Content-Type" content="text/html; charset=utf-8"></head><body lang=EN-US style='word-wrap:break-word'><div>${html}</div></body></html>`;
export const preview = (m, set, me) => page(mailHtml(m, set, me, { logo: set.logo || '' }));
// for a phone's mail app, which takes plain text only
export function mailText(m, set, me = {}) {
  return [...linesOf(m, set).map((l) => l.replace(/==(.+?)==/g, '$1').trim()).flatMap((l, i) => (i ? [l] : [l, ''])), '', ...COLUMNS.map(([h, k]) => `${h}: ${m[k]}`), '', me.name, me.phone].filter((l) => l !== undefined).join('\n').trim();
}

// What goes in the file of an e-mail, whatever kind of file it is; the picture is called by this name inside the HTML
export const LOGO_ID = 'logo@lte.tracker';
export function mailParts(m, set, me = {}) {
  const [, type, b64] = /^data:(image\/(?:png|jpeg|gif));base64,([A-Za-z0-9+/=]+)$/.exec(set.logo || '') || [];
  return { subject: subjectOf(m, set), to: addresses(set.to).list, cc: addresses(me.cc || set.cc).list, html: page(mailHtml(m, set, me, { logo: type ? `cid:${LOGO_ID}` : '' })), text: mailText(m, set, me), pic: type ? { type, b64, name: `logo.${type.slice(6)}` } : null };
}

// ---------- the draft file ----------
const bytesOf = (t) => new TextEncoder().encode(t);
function b64(bytes) { let s = ''; for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000)); return btoa(s); }
const rows = (t) => t.replace(/.{76}(?=.)/g, '$&\r\n');
const plain = (t) => /^[\x20-\x7e]*$/.test(t);
// other letters than English in a header: words of at most 75 characters
function word(t) {
  const out = []; let part = '';
  for (const c of t) { if (bytesOf(part + c).length > 42) { out.push(part); part = ''; } part += c; }
  return [...out, part].map((x) => `=?UTF-8?B?${b64(bytesOf(x))}?=`).join('\r\n ');
}
const person = ({ name, mail }) => (!name ? mail : `${plain(name) ? `"${name.replace(/["\\]/g, '\\$&')}"` : word(name)} <${mail}>`);
// An .eml file. X-Unsent makes Outlook open it as an e-mail being written, with its Send button; with no sender in it, it goes from the person's own account.
// due = the time to wait for in the Outbox. Outlook is not known to read it out of this kind of file: the page says so
export function mailFile(m, set, me = {}, { due } = {}) {
  const { subject, to, cc, html: body, pic } = mailParts(m, set, me), mark = 'lte_tracker_part', head = (name, L) => (L.length ? [`${name}: ${L.map(person).join(',\r\n ')}`] : []);
  const html = ['Content-Type: text/html; charset="utf-8"', 'Content-Transfer-Encoding: base64', '', rows(b64(bytesOf(body)))];
  return ['X-Unsent: 1', ...(due ? [`Deferred-Delivery: ${new Date(due).toUTCString().replace('GMT', '+0000')}`] : []), ...head('To', to), ...head('Cc', cc), `Subject: ${plain(subject) ? subject : word(subject)}`, 'MIME-Version: 1.0',
    ...(!pic ? html : [`Content-Type: multipart/related; type="text/html"; boundary="${mark}"`, '', `--${mark}`, ...html, `--${mark}`,
      `Content-Type: ${pic.type}; name="${pic.name}"`, 'Content-Transfer-Encoding: base64', `Content-ID: <${LOGO_ID}>`, `Content-Disposition: inline; filename="${pic.name}"`, '', rows(pic.b64), `--${mark}--`]), ''].join('\r\n');
}
// a new e-mail in the mail app of the phone or the computer; Outlook on a computer wants ; between addresses, phones want ,
export function mailLink(m, set, me = {}, { text = true, sep = ',' } = {}) {
  const to = (t) => addresses(t).list.map((x) => x.mail.replace(/[%?&#=+]/g, encodeURIComponent)).join(sep), cc = to(me.cc || set.cc);
  return `mailto:${to(set.to)}?${cc ? `cc=${cc}&` : ''}subject=${encodeURIComponent(subjectOf(m, set))}${text ? `&body=${encodeURIComponent(mailText(m, set, me).replace(/\n/g, '\r\n'))}` : ''}`;
}
