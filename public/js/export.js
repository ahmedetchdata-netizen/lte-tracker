// Writes feedback into the Progress column of the ORIGINAL workbook, touching nothing else:
// colours, widths, formulas and other tabs stay exactly as uploaded.
import { colLetter } from './parser.js';

const NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';

function colIndex(ref) {
  const m = /^([A-Z]+)/.exec(ref); let n = 0;
  for (const ch of m[1]) n = n * 26 + (ch.charCodeAt(0) - 64);
  return n - 1;
}

// JSZip: the JSZip class; Parser/Serializer: DOMParser and XMLSerializer
// updates: [{ sheet, row, text }], headers: { [sheet]: { headerRow, col, add } }
export async function writeProgress(JSZip, Parser, Serializer, fileBuf, updates, headers) {
  const zip = await JSZip.loadAsync(fileBuf);
  const parse = (s) => new Parser().parseFromString(s, 'application/xml');
  const wb = parse(await zip.file('xl/workbook.xml').async('string'));
  const rels = parse(await zip.file('xl/_rels/workbook.xml.rels').async('string'));
  const relMap = {};
  for (const r of Array.from(rels.getElementsByTagName('Relationship'))) relMap[r.getAttribute('Id')] = r.getAttribute('Target');
  const sheetPath = {};
  for (const s of Array.from(wb.getElementsByTagNameNS(NS, 'sheet'))) {
    const id = s.getAttributeNS(REL, 'id') || s.getAttribute('r:id');
    let t = relMap[id]; if (!t) continue;
    t = t.startsWith('/') ? t.slice(1) : 'xl/' + t.replace(/^\.\//, '');
    sheetPath[s.getAttribute('name')] = t;
  }
  const bySheet = {};
  for (const u of updates) (bySheet[u.sheet] ||= []).push(u);
  let written = 0;
  for (const sheet of new Set([...Object.keys(bySheet), ...Object.keys(headers)])) {
    const path = sheetPath[sheet]; if (!path || !zip.file(path)) continue;
    const doc = parse(await zip.file(path).async('string'));
    const sd = doc.getElementsByTagNameNS(NS, 'sheetData')[0]; if (!sd) continue;
    const h = headers[sheet];
    const col = h ? h.col : null;
    const jobs = (bySheet[sheet] || []).map((u) => ({ row: u.row, col: col ?? u.col, text: u.text }));
    if (h && h.add) jobs.push({ row: h.headerRow, col: h.col, text: 'Progress', header: true });
    let maxCol = 0, maxRow = 0;
    for (const j of jobs) {
      setCell(doc, sd, j.row, j.col, j.text, j.header);
      maxCol = Math.max(maxCol, j.col); maxRow = Math.max(maxRow, j.row);
      if (!j.header) written++;
    }
    if (h && h.add) widenColumn(doc, sd, h.col, 42);
    const dim = doc.getElementsByTagNameNS(NS, 'dimension')[0];
    if (dim) {
      const m = /^([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?$/.exec(dim.getAttribute('ref') || '');
      if (m) {
        const c2 = Math.max(colIndex(m[3] || m[1]), maxCol), r2 = Math.max(Number(m[4] || m[2]), maxRow);
        dim.setAttribute('ref', `${m[1]}${m[2]}:${colLetter(c2)}${r2}`);
      }
    }
    zip.file(path, new Serializer().serializeToString(doc));
  }
  const out = await zip.generateAsync({ type: 'uint8array', compression: 'DEFLATE', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
  return { bytes: out, written };
}

function setCell(doc, sd, rowNum, col, text, header) {
  const rows = Array.from(sd.getElementsByTagNameNS(NS, 'row'));
  let row = rows.find((r) => Number(r.getAttribute('r')) === rowNum);
  if (!row) {
    row = doc.createElementNS(NS, 'row'); row.setAttribute('r', String(rowNum));
    const after = rows.find((r) => Number(r.getAttribute('r')) > rowNum);
    sd.insertBefore(row, after || null);
  }
  row.removeAttribute('spans');
  const ref = colLetter(col) + rowNum;
  const cells = Array.from(row.getElementsByTagNameNS(NS, 'c'));
  let c = cells.find((x) => x.getAttribute('r') === ref);
  if (!c) {
    c = doc.createElementNS(NS, 'c'); c.setAttribute('r', ref);
    const after = cells.find((x) => colIndex(x.getAttribute('r')) > col);
    // a new cell borrows the look of the cell on its left (header colour, borders)
    const left = [...cells].reverse().find((x) => colIndex(x.getAttribute('r')) < col);
    if (left && left.getAttribute('s') && (header || colIndex(left.getAttribute('r')) === col - 1)) c.setAttribute('s', left.getAttribute('s'));
    row.insertBefore(c, after || null);
  }
  while (c.firstChild) c.removeChild(c.firstChild);
  c.setAttribute('t', 'inlineStr');
  const is = doc.createElementNS(NS, 'is'); const t = doc.createElementNS(NS, 't');
  t.setAttribute('xml:space', 'preserve'); t.appendChild(doc.createTextNode(text));
  is.appendChild(t); c.appendChild(is);
}

function widenColumn(doc, sd, col, width) {
  let cols = doc.getElementsByTagNameNS(NS, 'cols')[0];
  if (!cols) { cols = doc.createElementNS(NS, 'cols'); sd.parentNode.insertBefore(cols, sd); }
  const n = col + 1;
  for (const c of Array.from(cols.getElementsByTagNameNS(NS, 'col'))) {
    const min = Number(c.getAttribute('min')), max = Number(c.getAttribute('max'));
    if (min > n || max < n) continue;
    // one entry covers many columns: cut it around ours so only Progress gets wider
    if (min < n) { const l = c.cloneNode(true); l.setAttribute('max', String(n - 1)); cols.insertBefore(l, c); }
    if (max > n) { const r = c.cloneNode(true); r.setAttribute('min', String(n + 1)); cols.insertBefore(r, c.nextSibling); }
    c.setAttribute('min', String(n)); c.setAttribute('max', String(n)); c.setAttribute('width', String(width)); c.setAttribute('customWidth', '1');
    c.removeAttribute('hidden');
    return;
  }
  const c = doc.createElementNS(NS, 'col');
  c.setAttribute('min', String(n)); c.setAttribute('max', String(n)); c.setAttribute('width', String(width)); c.setAttribute('customWidth', '1');
  const after = Array.from(cols.getElementsByTagNameNS(NS, 'col')).find((x) => Number(x.getAttribute('min')) > n);
  cols.insertBefore(c, after || null);
}
