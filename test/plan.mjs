// A made-up plan with the odd things real ones have: a slid row, a title row, a missing Progress column, a total line.
import * as XLSX from 'xlsx';
import { parseWorkbook } from '../public/js/parser.js';
export const cband = [
  ['Site Name', 'Region', 'Type', 'RAN action', 'Contact', 'Plan Date', 'owner', 'SBC', 'DU ID'],
  ['LCAIE20001', 'Cairo', 'New', 'Swap 3 AAU', '0100', '21/Dec', 'Owner1', 'Afro', 'LCAIE20001_C-Band'],
  ['LCAIE20002', 'Cairo', 'MOD', 'Add 1 AAU', '0100', '21/Dec', 'Owner1', 'RED', 'LCAIE20002_C-Band'],
  ['LCAIE20004', 'Cairo', 'MOD', 'Add 1 AAU', '0100', '21/Dec', 'Owner1', 'Afro', 'LCAIE20004_C-Band'],
  ['LCAIW20003', 'Cairo', 'New', 'Add 4 AAU', '0100', '21/Dec', 'Afro', 'LCAIW20003_C-Band'], // the owner is missing: the rest slid left
  ['Total', '3'],
  ['Note: check the access for 2026'],
];
export const refarm = [
  ['Daily plan'],
  ['Site Name', 'SBC', 'Action', 'Progress', 'Region'],
  ['LDELE30001', 'Afro', 'Add UBBPg', 'as sent', 'Delta'],
  ['LDELE30002', 'ecotel', 'Add UBBPg', '', 'Delta'],
];
export function makePlan(tabs = { 'C-Band': cband, Reframing: refarm }) {
  const wb = XLSX.utils.book_new();
  for (const [n, rows] of Object.entries(tabs)) XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(rows), n);
  return XLSX.write(wb, { type: 'buffer', bookType: 'xlsx' });
}
export const ab = (b) => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);
export const parse = (b) => parseWorkbook(XLSX, ab(b));
