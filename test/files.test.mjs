// npm test - reading a plan and writing Progress back into it
import test from 'node:test';
import assert from 'node:assert/strict';
import JSZip from 'jszip';
import * as XLSX from 'xlsx';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import { parseSheet, tabKind } from '../public/js/parser.js';
import { placesFor, writeProgress } from '../public/js/export.js';
import { field, gateOf, guessDay, guessStatus, headRank, infoOf, isHidden, ownerIn, people } from '../public/js/shared.js';
import { parseWorkbook } from '../public/js/parser.js';
import { ab, makePlan, parse, cband } from './plan.mjs';
import { SHAPES, book, check, known } from './shapes.mjs';

test('tab names', () => {
  for (const n of ['Refarming', 'Reframing', 'refarming ']) assert.equal(tabKind(n), 'refarm');
  for (const n of ['C-Band', 'C Band', 'cband']) assert.equal(tabKind(n), 'cband');
});
test('sites, suppliers and the slid row', () => {
  const [c, r] = parse(makePlan()).tabs;
  assert.deepEqual(c.sites.map((s) => s.siteId + ' ' + s.supplier), ['LCAIE20001 Afro', 'LCAIE20002 RED', 'LCAIE20004 Afro', 'LCAIW20003 Afro']);
  const slid = c.sites[3];
  assert.ok(slid.flags.includes('columns_shifted'));
  assert.equal(slid.data.owner, ''); assert.equal(slid.data['Plan Date'], '21/Dec'); assert.match(slid.data['DU ID'], /C-Band/);
  assert.equal(c.progressAdded, true); assert.equal(r.progressAdded, false); assert.equal(r.headerRow, 2);
});
test('columns in any order, some missing', () => {
  const order = [7, 3, 0, 8], rows = cband.slice(0, 3).map((x) => order.map((i) => x[i]));
  assert.deepEqual(parseSheet('C-Band', rows).sites.map((s) => s.siteId + ' ' + s.supplier), ['LCAIE20001 Afro', 'LCAIE20002 RED']);
  assert.equal(parseSheet('C-Band', [['Site Name', 'Region'], ['LCAIE20001', 'Cairo']]).sites.length, 1); // no SBC column at all
  assert.equal(parseSheet('C-Band', []).sites.length, 0);
  assert.equal(parseSheet('C-Band', [['Site Name', 'Region', 'SBC'], ['LCAIE20001'], ['LCAIE20002', 'Cairo', '21/Dec']]).sites.every((s) => !s.supplier), true); // short row, date under SBC
});
test('the same site on two rows keeps both', () => {
  const s = parseSheet('C-Band', [['Site Name', 'SBC'], ['LCAIE20001', 'Afro'], ['LCAIE20001', 'RED']]).sites;
  assert.deepEqual(s.map((x) => x.key), ['LCAIE20001', 'LCAIE20001#2']);
});
test('export fills only the reported rows', async () => {
  const buf = makePlan(), { updates, heads } = placesFor(parse(buf).tabs, [{ sheet: 'C-Band', row: 2, key: 'LCAIE20001', text: 'Done - <ok> & "تمام"' }, { sheet: 'Reframing', row: 4, key: 'LDELE30002', text: 'Working' }]);
  const { bytes, written } = await writeProgress(JSZip, DOMParser, XMLSerializer, buf, updates, heads);
  assert.equal(written, 2);
  const wb = XLSX.read(bytes), c = wb.Sheets['C-Band'], r = wb.Sheets.Reframing;
  assert.equal(c.J1.v, 'Progress'); assert.equal(c.J2.v, 'Done - <ok> & "تمام"'); assert.ok(!c.J3?.v);
  assert.equal(r.D3.v, 'as sent'); assert.equal(r.D4.v, 'Working'); assert.equal(r.E4.v, 'Delta');
});
test('plan date from a file name or a cell', () => {
  const ref = Date.parse('2026-12-22T08:00Z');
  for (const [text, day] of [['plan 22-12.xlsx', '2026-12-22'], ['plan 22-12 (1).xlsx', '2026-12-22'], ['21/Dec', '2026-12-21'], ['plan 2026-12-05.xlsx', '2026-12-05'],
    ['Plan 3 Nov 2025', '2025-11-03'], ['plan 27-12', '2026-12-27'], ['plan 31-12', '2025-12-31'], ['plan 12-22', '2026-12-22'], ['LTE plan.xlsx', ''], ['plan 31-02.xlsx', '']]) assert.equal(guessDay(text, ref), day, text);
});
test('status from free Progress text', () => {
  for (const [text, st] of [['Done', 'done'], ['not done yet', 'not_started'], ['installation ongoing', 'working'], ['need xml on progress with integration', 'integration'], ['integration done', 'done'], ['not integrated yet', 'integration'], ['integrated', 'done'],
    ['issue in matreial pass', 'material'], ['no key for the site', 'access'], ['site down', 'hold'], ['تم التركيب', 'done'], ['اتأجل', 'hold'],
    ['Access solved', 'access_ok'], ['Access solved - mail sent', 'access_ok'], ['access clear, installation ongoing', 'working'], ['access issue', 'access'], ['access not clear', 'access'], ['الأكسس اتحل', 'access_ok']]) assert.equal(guessStatus(text), st, text);
});
test('CR and access: from the sheet, over what the admin set', () => {
  const d = '2026-12-22', later = '2026-12-25', g = (data, row, day = d) => { const x = gateOf(data, row, day); return `${x.cr} ${x.access} ${x.ready}`; };
  assert.equal(g({}), 'wait wait false');
  assert.equal(g({ CR: 'Mail Ready', Access: 'need fiber splicing', 'Access Spoc': 'Done' }), 'wait wait false');
  assert.equal(g({ CR: 'Done', Access: 'Clear' }), 'approved clear true');
  assert.equal(g({ CR: 'Mail Ready' }, { cr: 'approved', cr_day: d, access: 'clear', access_day: d }), 'approved clear true');
  assert.equal(g({ CR: 'Mail Ready' }, { cr: 'approved', cr_day: d, access: 'clear', access_day: d }, later), 'wait wait false', 'both are asked for again every day');
  assert.equal(g({}, { cr: 'approved', cr_day: later, access: 'clear', access_day: later }, later), 'approved clear true');
  assert.equal(g({ CR: 'Done' }, { cr: 'closed', cr_day: d }), 'closed wait false');
  assert.equal(g({ CR: 'Done' }, { cr: 'closed', cr_day: d }, later), 'approved wait false');
  assert.equal(g({ Access: 'Clear' }, { access: 'problem', access_day: d }), 'wait problem false');
  assert.equal(g({ Access: 'Clear' }, { access: 'problem', access_day: d }, later), 'wait clear false');
  assert.equal(g({}, { access: 'problem', access_day: d }, later), 'wait problem false', 'a problem stays until it is solved');
});
test('owner names', () => {
  assert.deepEqual(people('Said /  Mohamed  Elsayed'), ['Said', 'Mohamed Elsayed']); assert.deepEqual(people('said, Said and Ali'), ['said', 'Ali']);
  for (const x of ['', '-', 'N/A', 'n / a', 'TBD', '12', null]) assert.deepEqual(people(x), []);
  assert.equal(ownerIn({ 'Site Name': 'x', 'Site Owner ': 'Hesham' }), 'Hesham'); assert.equal(ownerIn({ Owners: 'A. Ali & هشام' }), 'A. Ali / هشام'); assert.equal(ownerIn({ 'Owner phone': 'Ali' }), '');
});

// ---- plans of any shape (test/shapes.mjs)
for (const s of SHAPES) test('plan: ' + s.name, async () => {
  assert.deepEqual(await check(s, parseWorkbook(XLSX, ab(book(s)), { ...known, day: s.fileDay }), { field, gateOf, ownerIn }), []);
});
test('the same shapes as an old .xls and as .csv', async () => {
  for (const s of SHAPES.filter((x) => !x.hide)) assert.deepEqual(await check(s, parseWorkbook(XLSX, ab(book(s, 'biff8')), { ...known, day: s.fileDay }), { field, gateOf, ownerIn }), [], s.name);
  const csv = Buffer.from('كود الموقع,المقاول,المطلوب\nLCAIE20001,شركة النور,تركيب\n'), p = parseWorkbook(XLSX, ab(csv), known);
  assert.equal(p.xlsx, false); assert.deepEqual(p.tabs[0].sites.map((x) => [x.siteId, x.supplier, field(x.data, 'action')]), [['LCAIE20001', 'شركة النور', 'تركيب']]);
});
test('each report lands on its site in the export, in every shape', async () => {
  for (const s of SHAPES) {
    const buf = book(s), tabs = parseWorkbook(XLSX, ab(buf), { ...known, day: s.fileDay }).tabs.filter((t) => t.use), rows = tabs.flatMap((t) => t.sites.map((x) => ({ sheet: t.sheet, kind: t.kind, row: x.excelRow, key: x.key, siteId: x.siteId, text: `R:${x.key}` })));
    const { updates, heads } = placesFor(tabs, rows), { bytes, written } = await writeProgress(JSZip, DOMParser, XMLSerializer, buf, updates, heads);
    assert.equal(written, rows.length, s.name);
    // nothing the sheet had is lost, except Progress cells
    const after = XLSX.read(bytes), was = XLSX.read(buf), put = new Set(updates.map((u) => `${u.sheet}|${XLSX.utils.encode_cell({ r: u.row - 1, c: u.col })}`));
    for (const n of was.SheetNames) for (const [a, c] of Object.entries(was.Sheets[n])) if (a[0] !== '!' && c.v !== '' && !put.has(`${n}|${a}`)) assert.equal(after.Sheets[n][a]?.v, c.v, `${s.name} ${n} ${a}`);
    // and each report is in the row (or, for sites written across, the column) of its site
    for (const r of rows) {
      const [a] = Object.entries(after.Sheets[r.sheet]).find(([, c]) => String(c?.v ?? '').split(' | ').some((x) => x === r.text || x.endsWith(`: ${r.text}`))) || []; assert.ok(a, `${s.name} ${r.key}`);
      const at = XLSX.utils.decode_cell(a), near = Object.entries(was.Sheets[r.sheet]).filter(([k, c]) => k[0] !== '!' && (XLSX.utils.decode_cell(k).r === at.r || XLSX.utils.decode_cell(k).c === at.c) && String(c.v).toUpperCase().replace(/[\s-]/g, '').includes(r.siteId.replace(/[\s-]/g, '')));
      assert.ok(near.length, `${s.name}: ${r.key} landed on ${a}`);
    }
  }
});
test('what the admin corrects by hand wins', () => {
  const rows = [['Site', 'Who', 'Thing'], ['LCAIE20001', 'Nile', 'x'], ['LCAIN12001', 'Tel', 'y']], s = book({ tabs: { P: rows } }), read = (f) => parseWorkbook(XLSX, ab(s), { ...known, force: { 'P|1': f } }).tabs[0];
  assert.deepEqual(read({}).sites.map((x) => x.supplier), ['', '']); assert.deepEqual(read({ sbc: 1 }).sites.map((x) => x.supplier), ['Nile', 'Tel']);
  assert.deepEqual(read({ whole: 'Afro', sbc: -1 }).sites.map((x) => x.supplier), ['Afro', 'Afro']); assert.equal(field(read({ action: 2 }).sites[0].data, 'action'), 'x'); assert.equal(read({ progress: 2 }).sites[1].progress, 'y');
});
test('a tab coloured down to the last row is read quickly', () => {
  const wb = XLSX.read(book({ tabs: { 'C-Band': [['Site', 'SBC'], ['LCAIE20001', 'Afro']] } })), t = Date.now(); wb.Sheets['C-Band']['!ref'] = 'A1:XFD1048576';
  const p = parseWorkbook({ ...XLSX, read: () => wb }, ab(book({ tabs: { x: [['a']] } }))); assert.equal(p.tabs[0].sites.length, 1); assert.ok(Date.now() - t < 1500);
});
test('type, governorate, site type, access contact and SE are found in both tabs of a plan', () => {
  const tabs = { 'C-Band': [['Site Name', 'Region', 'Target Sector #', 'Type', 'Gov.Name', 'Site Type', 'Structure', 'Access Spoc', 'Contact', 'RAN action', 'SBC', 'DU ID', 'owner'], ['LCAIE20001', 'Cairo', 'S1', 'New', 'Giza', 'Indoor', 'Roof', 'Ali Test', '01000000001', 'Swap 3 AAU', 'Afro', 'LCAIE20001_C-Band', 'Owner1']],
    Refarming: [['Site_ID', 'Region', 'Type', 'Acess Contact', 'Cluster #', 'SBC', 'DU ID', 'PO', 'Plan date', 'Action', 'SE'], ['LDELE30001', 'Delta', 'ETS', 'Omar Test', 'CL-4', 'Afro', 'LDELE30001_x', '1', '21/Dec', 'Add UBBPg', 'Mona Test'], ['LDELE30002', 'Delta', 'ORG', '-', 'CL-4', 'Afro', 'LDELE30002_x', '1', '21/Dec', 'Add UBBPg', '']] };
  const [c, r] = parseWorkbook(XLSX, ab(book({ tabs })), known).tabs.map((t) => t.sites.map((s) => [infoOf(s.data), field(s.data, 'region'), s.supplier]));
  assert.deepEqual(c, [[{ type: 'New', gov: 'Giza', place: 'Indoor', contact: 'Ali Test · 01000000001' }, 'Cairo', 'Afro']]);
  assert.deepEqual(r, [[{ type: 'ETS', contact: 'Omar Test', se: 'Mona Test' }, 'Delta', 'Afro'], [{ type: 'ORG' }, 'Delta', 'Afro']]);
  assert.deepEqual(infoOf({ 'Gov. Name': 'Giza', 'Access contact': 'Ali', 'Site Type': 'Indoor', Type: 'New', SE: 'Mona' }), { gov: 'Giza', contact: 'Ali', place: 'Indoor', type: 'New', se: 'Mona' }); // under the names of the panel too
  assert.deepEqual(infoOf({ Contact: '0100', Access: 'Done', 'Access Status': 'Clear', 'Plan type': 'x', Sector: '3' }), {}); // a phone without a name may be anybody's
});
test('columns kept from the supplier are found under other names too', () => {
  const h = isHidden(['owner', 'sbc', 'du id', 'progress', 'po']); for (const x of ['Owner', 'Implementation Manager', 'المقاول', 'DU_Name', 'PO', 'Daily Feedback']) assert.ok(h(x), x);
  for (const x of ['Region', 'RAN action', 'Site Name', 'Contact', 'Access']) assert.ok(!h(x), x); assert.ok(!isHidden(['po'])('Owner')); assert.equal(headRank('site', 'Site Type'), -1);
});
