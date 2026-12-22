// npm test - reading a plan and writing Progress back into it
import test from 'node:test';
import assert from 'node:assert/strict';
import JSZip from 'jszip';
import * as XLSX from 'xlsx';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import { parseSheet, tabKind } from '../public/js/parser.js';
import { writeProgress } from '../public/js/export.js';
import { gateOf, guessDay, guessStatus, ownerIn, people } from '../public/js/shared.js';
import { makePlan, parse, cband } from './plan.mjs';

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
  const buf = makePlan(), tabs = parse(buf).tabs, headers = {};
  for (const t of tabs) headers[t.sheet] = { headerRow: t.headerRow, col: t.progressCol, add: t.progressAdded };
  const { bytes, written } = await writeProgress(JSZip, DOMParser, XMLSerializer, buf, [
    { sheet: 'C-Band', row: 2, text: 'Done - <ok> & "تمام"' }, { sheet: 'Reframing', row: 4, text: 'Working' }], headers);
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
  assert.equal(g({ CR: 'Mail Ready' }, { cr: 'approved', cr_day: d, access: 'clear', access_day: d }, later), 'approved clear true');
  assert.equal(g({ CR: 'Done' }, { cr: 'closed', cr_day: d }), 'closed wait false');
  assert.equal(g({ CR: 'Done' }, { cr: 'closed', cr_day: d }, later), 'approved wait false');
  assert.equal(g({ Access: 'Clear' }, { access: 'problem', access_day: d }), 'wait problem false');
  assert.equal(g({ Access: 'Clear' }, { access: 'problem', access_day: d }, later), 'wait clear false');
});
test('owner names', () => {
  assert.deepEqual(people('Said /  Mohamed  Elsayed'), ['Said', 'Mohamed Elsayed']); assert.deepEqual(people('said, Said and Ali'), ['said', 'Ali']);
  for (const x of ['', '-', 'N/A', 'n / a', 'TBD', '12', null]) assert.deepEqual(people(x), []);
  assert.equal(ownerIn({ 'Site Name': 'x', 'Site Owner ': 'Hesham' }), 'Hesham'); assert.equal(ownerIn({ Owners: 'A. Ali & هشام' }), 'A. Ali / هشام'); assert.equal(ownerIn({ 'Owner phone': 'Ali' }), '');
});
