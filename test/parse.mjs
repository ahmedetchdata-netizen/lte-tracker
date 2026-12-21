import * as XLSX from 'xlsx';
import fs from 'fs';
import { parseWorkbook } from '../public/js/parser.js';
for (const f of process.argv.slice(2)) {
  const buf = fs.readFileSync(f);
  const r = parseWorkbook(XLSX, buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength));
  console.log('###', f.split('/').pop());
  for (const t of r.tabs) {
    console.log(t.sheet, t.kind, t.key, 'hdr', t.headerRow, 'progCol', t.progressCol, t.progressAdded, 'skipped', t.skipped, t.notes);
    for (const s of t.sites) console.log('  ', s.excelRow, s.siteId, s.last4, JSON.stringify(s.supplier), s.flags.join(','), '| plan:', s.data['Plan Date'] ?? s.data['Plan date'], '| prog:', s.progress);
  }
}
