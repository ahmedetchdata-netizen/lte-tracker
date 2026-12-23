// npm test - the e-mail that asks for a CR: its number, the list of names, the text and the draft file. Every address, name and phone is made up.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as XLSX from 'xlsx';
import { addresses, caseOf, isNameHead, isPhoneHead, mailFile, mailHtml, mailLink, mailText, phoneOf, readNames, regionOf, sameFirm, showAddresses, subjectOf } from '../public/js/mail.js';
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

test('the CR number goes by the work, then by the region in the site code', () => {
  assert.deepEqual(['LCAIE20001', 'lcaiw10001', 'LDELM30001', 'LSINN40001', 'LALX50001'].map((x) => regionOf(x)), ['cairo', 'cairo', 'delta', 'sinai', '']);
  assert.equal(regionOf('LALX50001', 'Delta'), 'delta'); assert.equal(regionOf('X1', 'القاهرة'), 'cairo'); assert.equal(regionOf('LCAIE20001', 'Delta'), 'cairo'); // the code is surer than the text
  assert.equal(regionOf('LNSA1000', '', { sinai: 'LNS, LSS' }), 'sinai'); assert.equal(regionOf('LCAIE20001', '', { cairo: '' }), 'cairo'); assert.equal(regionOf('LCANS1000', '', { cairo: 'LCA', sinai: 'LCAN' }), 'sinai'); // the longer start wins
  assert.deepEqual([['refarm', 'LDELE30001'], ['refarm', 'LCAIE20001'], ['refarm', 'ZZZ1'], ['cband', 'LCAIE20001'], ['cband', 'LDELE30001'], ['cband', 'ZZZ1'], ['other', 'LCAIE20001']].map(([k, s]) => caseOf(k, regionOf(s))), ['refarm', 'refarm', 'refarm', 'cairo', 'delta', '', '']);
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
