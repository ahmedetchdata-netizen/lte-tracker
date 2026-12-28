// npm test - the e-mail that asks for a CR: its number, who goes in it, the text and the file for Outlook. Every address, name and phone is made up.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as XLSX from 'xlsx';
import { addresses, CASES, caseOf, dayText, deal, freeOf, isNameHead, isPhoneHead, mailFile, mailHtml, mailLink, mailParts, mailText, nextMorning, phoneOf, readNames, regionOf, sameFirm, showAddresses, subjectOf, timeText } from '../public/js/mail.js';
import { compound, msgFile } from '../public/js/outlook.js';
import { readList } from '../public/js/parser.js';

const set = { to: 'Help Desk <desk@example.com>; Omar, Nabil Samir <omar.nabil@example.com>', cc: 'team@example.com', subject: '', text: '', company: 'Example Co', address: '1 First St', website: 'www.example.com', logo: '' };
const me = { name: 'Mona Ali', phone: '01000000000' }, m = { site: 'LCAIE20001', cr: '111222', name: 'أحمد على محمد', phone: '1000000001', sbc: 'Afro', region: 'Cairo', work: 'C-Band' };
const PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';
// what an e-mail program reads out of the file
function open(eml) {
  assert.ok(!/[^\r]\n/.test(eml), 'every line ends with CRLF'); assert.ok(/^[\x00-\x7f]*$/.test(eml), 'only plain characters'); assert.ok(eml.split('\r\n').every((l) => l.length < 998));
  const cut = (t) => { const i = t.indexOf('\r\n\r\n'); return [Object.fromEntries(t.slice(0, i).replace(/\r\n[ \t]+/g, ' ').split('\r\n').filter(Boolean).map((l) => [l.slice(0, l.indexOf(':')).toLowerCase(), l.slice(l.indexOf(':') + 2)])), t.slice(i + 4)]; };
  const utf = (b) => Buffer.from(b.replace(/\s/g, ''), 'base64').toString('utf8'), words = (h) => (h || '').replace(/=\?UTF-8\?B\?([^?]*)\?=(?:\s+(?==\?UTF))?/g, (_, b) => utf(b));
  const [h, body] = cut(eml), mark = /boundary="([^"]+)"/.exec(h['content-type'])?.[1], parts = mark ? body.split(`--${mark}`).slice(1, -1).map((p) => cut(p.replace(/^\r\n/, ''))) : [[h, body]];
  return { h, subject: words(h.subject), to: words(h.to), cc: words(h.cc), html: utf(parts[0][1]), parts };
}

test('the CR number: C-Band in Cairo, C-Band everywhere else, Refarming', () => {
  assert.deepEqual(['LCAIE20001', 'lcaiw10001', 'LDELM30001', 'LSINN40001', 'LALX50001', 'X1'].map((x) => regionOf(x)), ['cairo', 'cairo', 'delta', 'sinai', 'other', '']);
  assert.equal(regionOf('LALX50001', 'Delta'), 'delta'); assert.equal(regionOf('X1', 'القاهرة'), 'cairo'); assert.equal(regionOf('X1', 'سيناء'), 'sinai'); assert.equal(regionOf('LCAIE20001', 'Delta'), 'cairo'); // the code is surer than the text
  assert.deepEqual([['refarm', 'LDELE30001'], ['refarm', 'LCAIE20001'], ['refarm', 'X1'], ['cband', 'LCAIE20001'], ['cband', 'LDELE30001'], ['cband', 'LSINN40001'], ['cband', 'LALX50001'], ['cband', 'X1'], ['other', 'LCAIE20001']].map(([k, s]) => caseOf(k, regionOf(s))),
    ['refarm', 'refarm', 'refarm', 'cairo', 'delta', 'delta', 'delta', '', '']);
  assert.deepEqual(CASES.map(([k]) => k), ['cairo', 'delta', 'refarm']);
});
test('a technician for every e-mail, at random and nobody twice', () => {
  const crew = (firm, n, from) => Array.from({ length: n }, (_, i) => [`${firm} ${i + 1}`, String(1000000000 + from + i), firm]), L = [...crew('Afro', 6, 100), ...crew('RED', 3, 200), ...crew('Nokia', 9, 300), ['Short', '10000004', 'Afro'], ['Two', '100000050 / 1000000501', 'Nile']];
  const S = (n, from = 'Afro') => Array.from({ length: n }, (_, i) => ({ id: `${from}${i}`, from })), of = (m) => [...m.values()], seen = new Set();
  for (let i = 0; i < 60; i++) { const d = of(deal(S(6), L)); assert.equal(new Set(d.map((p) => p.phone)).size, 6); assert.ok(d.every((p) => p.firm === 'Afro' && p.name !== 'Short')); seen.add(d.map((p) => p.name).join()); }
  assert.ok(seen.size > 40, 'another order each time'); assert.deepEqual([0, 0.5, 0.999].map((x) => of(deal(S(1), L, {}, () => x))[0].name), ['Afro 1', 'Afro 4', 'Afro 6']);
  // who was never in an e-mail first, then whose turn was longest ago; nobody who is in another e-mail now
  const used = { 1000000100: '2026-12-20', 1000000101: '2026-12-18', 1000000102: '2026-12-21', 1000000103: '2026-12-19' };
  for (let i = 0; i < 20; i++) { const d = of(deal(S(4), L, { used })).map((p) => p.name); assert.deepEqual(d.slice(0, 2).sort(), ['Afro 5', 'Afro 6']); assert.deepEqual(d.slice(2), ['Afro 2', 'Afro 4']); }
  assert.deepEqual(of(deal(S(1), L, { busy: L.slice(0, 5).map((n) => n[1]) })).map((p) => p.name), ['Afro 6']);
  // somebody who has a TCR open is never picked, and nobody is picked twice: a site without a technician is right, one with a held technician is a violation
  const some = deal(S(14), L); assert.equal(some.size, 6); assert.equal(new Set(of(some).map((p) => p.phone)).size, 6); assert.deepEqual([...some.keys()], S(6).map((s) => s.id));
  const held = L.slice(0, 5).map((n) => n[1]); assert.deepEqual(of(deal(S(3), L, { held })).map((p) => p.name), ['Afro 6']); assert.equal(deal(S(2, 'Nile'), L, { held: ['1000000501'] }).size, 0);
  assert.equal(freeOf(L, []), 10); assert.equal(freeOf(L, held), 5); assert.equal(freeOf(L, [...held, '1000000300']), 5); // the office's people are not counted
  // a company for each site; no company, or one that is not in the list: anybody of the contractors, and not the office's people
  assert.deepEqual(of(deal([...S(2), ...S(1, 'red')], L)).map((p) => p.firm), ['Afro', 'Afro', 'RED']); assert.ok(!sameFirm('Afro', 'Afrotel'));
  for (const from of ['', undefined, 'New Co']) { const all = new Set(); for (let i = 0; i < 80; i++) for (const p of deal(S(3, from).map((s) => ({ ...s, from })), L).values()) all.add(p.firm); assert.deepEqual([...all].sort(), ['Afro', 'Nile', 'RED']); }
  const ten = of(deal(S(10, ''), L)); assert.equal(new Set(ten.map((p) => p.phone)).size, 10); assert.equal(new Set(of(deal(S(9, 'Nokia'), L)).map((p) => p.firm)).size, 1); // everybody once; the office's people when they are asked for
  assert.equal(of(deal(S(1, 'Nile'), L))[0].phone, '1000000501'); assert.equal(deal(S(3), []).size, 0); assert.equal(deal([], L).size, 0); // a number that is whole; no list, nobody
});
test('phones as the office writes them', () => {
  for (const [t, want, ok] of [[1000000001, '1000000001', true], ['01000000001', '1000000001', true], ['+20 100 000 0001', '1000000001', true], ['0020-100-000-0001', '1000000001', true], ['٠١٠٠٠٠٠٠٠٠١', '1000000001', true],
    ['1100000001/01200000002', '1100000001 / 1200000002', true], ['100000001', '100000001', false], ['1300000001', '1300000001', false], ['', '', false], ['no phone', '', false], ['1000000001 / 12', '1000000001 / 12', false]]) assert.deepEqual(phoneOf(t), { text: want, ok }, String(t));
});
test('addresses as Outlook shows them', () => {
  const a = addresses(set.to); assert.deepEqual(a, { list: [{ name: 'Help Desk', mail: 'desk@example.com' }, { name: 'Omar, Nabil Samir', mail: 'omar.nabil@example.com' }], bad: [] });
  assert.deepEqual(addresses(showAddresses(a.list)), a); assert.deepEqual(addresses('a@b.co, C@d.eg\nA@B.CO;').list.map((x) => x.mail), ['a@b.co', 'C@d.eg']);
  assert.deepEqual(addresses('Omar; Mona <mona@example.com>; Sami <sami@>').bad, ['Omar', 'Sami <sami@']); assert.deepEqual(addresses(''), { list: [], bad: [] });
  assert.deepEqual(addresses('"Ali, Mona" <mona@example.com>').list, [{ name: 'Ali, Mona', mail: 'mona@example.com' }]);
});
test('the names list: any columns, and never a national ID', () => {
  const id = '2'.repeat(14), file = (rows, name = 'Sheet1') => { const wb = XLSX.utils.book_new(); XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(rows), name); return XLSX.write(wb, { type: 'array', bookType: 'xlsx' }); };
  const a = readNames(XLSX, file([['SN', 'Name', 'Mobile', 'National ID', 'Company'], [1, ' أحمد  على ', 1000000001, id, 'Afro'], [2, 'Sami', '+20 1100000001', id, 'RED'], [3, '', 1000000002, id, 'RED'], [4, 'No phone', '', id, 'RED'], [1, 'أحمد على', '01000000001', id, 'Afro']]));
  assert.deepEqual(a, [['أحمد على', '1000000001', 'Afro'], ['Sami', '1100000001', 'RED']]); assert.ok(!JSON.stringify(a).includes(id));
  assert.deepEqual(readNames(XLSX, file([['كشف الأسماء'], [], ['المقاول', 'رقم الموبايل', 'اسم الفني'], ['Afro', '01000000001', 'سامي']])), [['سامي', '1000000001', 'Afro']]);
  assert.deepEqual(readNames(XLSX, file([['Name', 'Phone'], ['Sami', id], ['Mona', `1000000001 / ${id}`]], 'RED')), [['Mona', '1000000001', 'RED']]); // the company is the tab, an ID in the wrong place is dropped
  assert.throws(() => readNames(XLSX, file([['Site Name', 'SBC'], ['LCAIE20001', 'Afro']])), /No Name and Mobile/);
  for (const h of ['Name', 'Technician Name', 'الاسم', 'اسم الفني', 'Engineer']) assert.ok(isNameHead(h), h); for (const h of ['Site Name', 'ORG Name', 'Gov.Name', 'اسم الموقع', 'اسم المقاول', 'owner', 'SBC']) assert.ok(!isNameHead(h), h);
  for (const h of ['Phone NO.', 'Mobile', 'رقم التليفون']) assert.ok(isPhoneHead(h), h); for (const h of ['Contact', 'Access phone', 'National ID', 'CR']) assert.ok(!isPhoneHead(h), h);
  assert.ok(sameFirm('ECOTEL', 'Eco-Tel ')); assert.ok(!sameFirm('Afro', 'Afrotel')); assert.ok(!sameFirm('', ''));
});
test('the e-mail: subject, text, table and signature', () => {
  assert.equal(subjectOf(m, set), 'Open TCR // Site LCAIE20001'); assert.equal(subjectOf(m, { subject: '{work}  {region}\n{SITE} {cr}' }), 'C-Band Cairo LCAIE20001 111222');
  const h = mailHtml(m, set, me), text = h.replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ');
  assert.match(text, /^ ?Dears, Kindly open TCR for below site and transfer to easy deployment ?\. Site ID CR Name Phone NO\. SBC LCAIE20001 111222 أحمد على محمد 1000000001 Afro Mona Ali 01000000000 www\.example\.com Example Co 1 First St ?$/);
  assert.match(h, /background:yellow[^>]*>transfer to easy deployment</); assert.match(h, /dir=RTL[^>]*><span lang=AR-SA[^>]*>أحمد على محمد/); assert.ok(!mailHtml(m, set, me, { bare: true }).includes('Mona Ali'));
  assert.ok(!mailHtml({ ...m, name: '<b>x</b>', sbc: '"&' }, { ...set, text: '<script>{site}' }, { name: '<i>' }).match(/<script|<b>x|<i>/)); // nothing typed becomes code
  assert.equal(mailText(m, set, me), 'Dears,\n\nKindly open TCR for below site and transfer to easy deployment.\n\nSite ID: LCAIE20001\nCR: 111222\nName: أحمد على محمد\nPhone NO.: 1000000001\nSBC: Afro\n\nMona Ali\n01000000000');
});
test('the draft file opens as an e-mail being written, with everything in it', () => {
  const a = open(mailFile(m, set, me)); assert.equal(a.h['x-unsent'], '1'); assert.equal(a.h.from, undefined); assert.equal(a.h.date, undefined);
  assert.equal(a.to, '"Help Desk" <desk@example.com>, "Omar, Nabil Samir" <omar.nabil@example.com>'); assert.equal(a.cc, 'team@example.com'); assert.equal(a.subject, 'Open TCR // Site LCAIE20001'); assert.ok(a.html.includes('أحمد على محمد')); assert.equal(a.parts.length, 1);
  const b = open(mailFile(m, { ...set, logo: PNG }, { ...me, cc: 'منى على <mona@example.com>' })); assert.equal(b.parts.length, 2); assert.match(b.html, /src="cid:logo@lte\.tracker"/); assert.equal(b.parts[1][0]['content-id'], '<logo@lte.tracker>'); assert.equal(b.parts[1][1].replace(/\s/g, ''), PNG.split(',')[1]);
  assert.equal(b.cc, 'منى على <mona@example.com>'); // my own Cc instead of the shared one
  const long = 'طلب فتح تصريح للموقع رقم LCAIE20001 وتحويله الى النظام الجديد بعد انتهاء الاعمال'; assert.equal(open(mailFile(m, { ...set, subject: long })).subject, long);
  const evil = mailFile({ ...m, site: 'A\r\nBcc: x@example.com' }, { ...set, to: 'a@example.com\r\nBcc: y@example.com' }); assert.ok(!/^Bcc/mi.test(evil)); // a line break cannot add a header
  assert.ok(!mailFile(m, { ...set, logo: 'https://example.com/x.png' }).includes('example.com/x.png')); assert.ok(!/^Cc/m.test(mailFile(m, { ...set, cc: '' })));
});
// the same for the file of Outlook itself: the folders and files in it, the tables of short properties, and the HTML out of the packed RTF
const START = '{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss \\fmodern \\fscript \\fdecor MS Sans SerifSymbolArialTimes New RomanCourier{\\colortbl\\red0\\green0\\blue0\r\n\\par \\pard\\plain\\f0\\fs20\\b\\i\\u\\tab\\tx';
function unpack(b) {
  assert.equal(b.readUInt32LE(0), b.length - 4); assert.equal(b.toString('latin1', 8, 12), 'LZFu'); assert.equal(START.length, 207);
  const book = Buffer.alloc(4096), out = []; book.write(START, 'latin1'); let w = 207, i = 16; const put = (c) => { out.push(c); book[w] = c; w = (w + 1) % 4096; };
  for (;;) for (let k = 0, f = b[i++]; k < 8; k++, f >>= 1) {
    if (!(f & 1)) { put(b[i++]); continue; }
    const x = b.readUInt16BE(i); i += 2; if (x >> 4 === w) { assert.equal(i, b.length); assert.equal(out.length, b.readUInt32LE(4)); return Buffer.from(out).toString('latin1'); }
    for (let j = 0; j < (x & 15) + 2; j++) put(book[((x >> 4) + j) % 4096]);
  }
}
const { CFB } = XLSX.default; // another reader of such files
const htmlOf = (rtf) => rtf.slice(rtf.indexOf('\\fs24 ') + 6, -1).replace(/\r\n/g, '').replace(/\\htmlrtf .*?\\htmlrtf0 /g, '').replace(/\{\\\*\\htmltag\d+ ((?:[^{}\\]|\\.)*)\}/g, '$1').replace(/\\u(-?\d+)\?|\\([\\{}])/g, (_, n, c) => c || String.fromCharCode(n & 0xffff));
const flat = (h) => h.replace(/\s+/g, ' ').replace(/> </g, '><').trim();
function outlook(bytes) {
  const box = CFB.read(Buffer.from(bytes), { type: 'buffer' }), files = {}; box.FullPaths.forEach((p, i) => { files[p.replace(/^Root Entry\//, '')] = Buffer.from(box.FileIndex[i].content || []); });
  const read = (at, head) => { const b = files[`${at}__properties_version1.0`], out = {}; assert.equal((b.length - head) % 16, 0);
    for (let i = head; i < b.length; i += 16) { const tag = b.readUInt32LE(i), id = tag.toString(16).toUpperCase().padStart(8, '0'), kind = tag & 0xffff, f = files[`${at}__substg1.0_${id}`]; if (kind === 0x1f || kind === 0x102) assert.equal(b.readUInt32LE(i + 8), f.length + (kind === 0x1f ? 2 : 0), id); out[id] = kind === 0x1f ? f.toString('utf16le') : kind === 0x102 ? f : kind === 0x40 ? Number(b.readBigUInt64LE(i + 8) - 116444736000000000n) / 1e4 : b.readUInt32LE(i + 8); }
    return out; };
  const part = (name) => Object.keys(files).filter((f) => new RegExp(`^__${name}_version1\\.0_#\\d{8}/__prop`).test(f)).sort().map((f) => read(f.replace(/__prop.*/, ''), 8));
  return { files, count: [8, 12, 16, 20].map((i) => files['__properties_version1.0'].readUInt32LE(i)), mail: read('', 32), people: part('recip'), pics: part('attach') };
}
test('the Outlook file: not sent yet, with the people, the text, the table and the logo', () => {
  const S2 = { ...set, logo: PNG, text: 'Dears,\nOpen {it} \\ now & ==go==.' }, x = { ...m, sbc: '<Afro> {1}' }, a = outlook(msgFile(x, S2, me)), p = a.mail;
  assert.equal(p['001A001F'], 'IPM.Note'); assert.equal(p['0E070003'], 8 | 16); assert.equal(p['0037001F'], 'Open TCR // Site LCAIE20001'); assert.ok(!('0C1A001F' in p) && !('0E060040' in p), 'no sender and no time of sending');
  assert.deepEqual(a.count, [3, 1, 3, 1]); assert.deepEqual(a.people.map((r) => [r['0C150003'], r['3001001F'], r['39FE001F'], r['3002001F']]), [[1, 'Help Desk', 'desk@example.com', 'SMTP'], [1, 'Omar, Nabil Samir', 'omar.nabil@example.com', 'SMTP'], [2, 'team@example.com', 'team@example.com', 'SMTP']]);
  assert.ok(a.people.every((r) => r['0E0F000B'] === 0), 'nobody has delivered it yet'); assert.equal(p['0E04001F'], 'Help Desk; Omar, Nabil Samir'); assert.equal(p['0E03001F'], 'team@example.com'); assert.ok(p['1000001F'].includes('Name: أحمد على محمد\r\n'));
  assert.equal(flat(htmlOf(unpack(p['10090102']))), flat(mailParts(x, S2, me).html)); // the same e-mail as on the page, letter by letter
  assert.equal(a.pics.length, 1); assert.equal(a.pics[0]['3712001F'], 'logo@lte.tracker'); assert.equal(a.pics[0]['7FFE000B'], 1); assert.equal(a.pics[0]['37010102'].toString('base64'), PNG.split(',')[1]);
  const b = outlook(msgFile(m, { ...set, to: 'منى على <mona@example.com>', cc: '' }, me)); assert.equal(b.mail['0E070003'], 8); assert.deepEqual(b.count, [1, 0, 1, 0]); assert.equal(b.people[0]['3001001F'], 'منى على'); assert.equal(b.pics.length, 0);
});
test('Delay Delivery: the next 8 in the morning, in the file the way Outlook keeps it', () => {
  const zone = process.env.TZ; process.env.TZ = 'Africa/Cairo';
  try {
    const at = (day, h, min = 0, month = 11, y = 2026) => new Date(y, month, day, h, min).getTime(), due = at(24, 8);
    assert.deepEqual([at(23, 23, 40), at(24, 0, 30), at(24, 7, 59), at(24, 8), at(31, 21)].map((t) => nextMorning(t)), [due, due, due, at(25, 8), at(1, 8, 0, 0, 2027)]); // after midnight it is the same morning
    assert.deepEqual([nextMorning(at(29, 22, 0, 3, 2027)), nextMorning(at(28, 22, 0, 9, 2027))].map((t) => new Date(t).toISOString()), ['2027-04-30T05:00:00.000Z', '2027-10-29T06:00:00.000Z']); // the nights the clock changes in Egypt
    assert.equal(`${dayText(due, at(23, 22))}, ${timeText(due)}`, 'Thu 24 Dec, 8:00 AM'); assert.equal(dayText(at(1, 8, 0, 0, 2027), due), 'Fri 1 Jan 2027'); assert.equal(timeText(at(24, 21, 5)), '9:05 PM');
    const p = outlook(msgFile(m, set, me, { due })).mail; assert.equal(new Date(p['000F0040']).toISOString(), '2026-12-24T06:00:00.000Z'); assert.equal(p['3FEF0040'], p['000F0040']); assert.equal(p['0E070003'], 8, 'still not sent');
    const none = outlook(msgFile(m, set, me)).mail; assert.ok(!('000F0040' in none) && !('3FEF0040' in none)); assert.deepEqual(Object.keys(p).filter((k) => !(k in none)).sort(), ['000F0040', '3FEF0040']);
    assert.equal(open(mailFile(m, set, me, { due })).h['deferred-delivery'], 'Thu, 24 Dec 2026 06:00:00 +0000'); assert.ok(!/Deferred/i.test(mailFile(m, set, me)));
    process.env.TZ = 'Asia/Shanghai'; assert.equal(timeText(new Date(2026, 11, 24, 8).getTime()), '8:00 AM (2:00 AM in Cairo)'); // a computer on another clock
  } finally { if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone; }
});
test('the container of the Outlook file, small and big', () => {
  const big = (n, k) => Uint8Array.from({ length: n }, (_, i) => (i * k) & 255), F = [['a', big(0, 1)], ['bb', big(1, 3)], ['c', big(64, 5)], ['d', big(4095, 7)], ['e', big(4096, 9)], ['f/x', big(70000, 11)], ['f/yy', big(65, 13)], ['g/x', big(3, 15)], ...Array.from({ length: 40 }, (_, i) => [`h/${i}`, big(i * 40, 17)])];
  for (const more of [0, 1500000]) {
    const L = more ? [...F, ['z', big(more, 19)]] : F, b = Buffer.from(compound(L, new Uint8Array(16))), box = CFB.read(b, { type: 'buffer' }); assert.equal(b.length % 512, 0);
    for (const [name, data] of L) { const f = CFB.find(box, `/${name}`); assert.ok(f, name); assert.ok(Buffer.from(f.content || []).equals(Buffer.from(data)), name); } assert.equal(box.FullPaths.filter((x) => !x.endsWith('/')).length, L.length);
  }
});
test('a link for the mail app of the phone', () => {
  const l = mailLink(m, set, me); assert.ok(l.startsWith('mailto:desk@example.com,omar.nabil@example.com?cc=team@example.com&subject=Open%20TCR%20%2F%2F%20Site%20LCAIE20001&body=Dears%2C%0D%0A')); assert.ok(decodeURIComponent(l).includes('Name: أحمد على محمد'));
  assert.equal(mailLink(m, { ...set, cc: '' }, me, { text: false, sep: ';' }), 'mailto:desk@example.com;omar.nabil@example.com?subject=Open%20TCR%20%2F%2F%20Site%20LCAIE20001');
});
test('sites pasted as text', () => {
  const o = { suppliers: ['Afro', 'RED', 'Ecotel'] }, r = (t) => readList(XLSX, t, o).map((s) => `${s.siteId} ${s.supplier} ${s.kind}`);
  assert.deepEqual(r('LCAIE20001 LDELW30001, lcain-12585\nldele ٣٠٠٠٢'), ['LCAIE20001  other', 'LDELW30001  other', 'LCAIN12585  other', 'LDELE30002  other']);
  assert.deepEqual(r('C-Band\nAfro:\nLCAIE20001\nLCAIN12585\n\nRED refarming\nLDELE30001 / LDELE30002'), ['LCAIE20001 Afro cband', 'LCAIN12585 Afro cband', 'LDELE30001 RED refarm', 'LDELE30002 RED refarm']);
  assert.deepEqual(r('LCAIE20001 afro cband\nLCAIE20001 afro cband\nBBU3910 DEC2026'), ['LCAIE20001 Afro cband']); assert.deepEqual(r('nothing here'), []);
  const [x] = readList(XLSX, 'Site ID\tCR\tName\tPhone NO.\tSBC\nLCAIE20001\t111222\tسامي\t01000000001\tAfro', o); assert.equal(x.supplier, 'Afro'); assert.equal(x.data['Phone NO.'], '01000000001'); assert.equal(x.data.CR, '111222'); assert.equal(x.data.Name, 'سامي');
});
