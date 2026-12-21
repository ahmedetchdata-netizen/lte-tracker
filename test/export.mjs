import JSZip from 'jszip';
import * as XLSX from 'xlsx';
import { DOMParser, XMLSerializer } from '@xmldom/xmldom';
import fs from 'fs';
import { parseWorkbook } from '../public/js/parser.js';
import { writeProgress } from '../public/js/export.js';
for (const f of process.argv.slice(2)) {
  const buf = fs.readFileSync(f);
  const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
  const p = parseWorkbook(XLSX, ab);
  const updates = [], headers = {};
  for (const t of p.tabs) {
    headers[t.sheet] = { headerRow: t.headerRow, col: t.progressCol, add: t.progressAdded };
    t.sites.forEach((s, i) => updates.push({ sheet: t.sheet, row: s.excelRow, text: `Working - test ${s.siteId}` }));
  }
  const { bytes, written } = await writeProgress(JSZip, DOMParser, XMLSerializer, buf, updates, headers);
  const out = '/tmp/claude-0/s/321572791825/scratchpad/out_' + f.split('/').pop();
  fs.writeFileSync(out, bytes);
  console.log(f.split('/').pop(), 'written', written, '->', out);
}
