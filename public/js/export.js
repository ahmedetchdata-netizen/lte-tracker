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
// updates: [{ sheet, row, col, text }], heads: [{ sheet, row, col }] = the cells that get the word Progress (rows count from 1, columns from 0)
export async function writeProgress(JSZip, Parser, Serializer, fileBuf, updates, heads) {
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
  const bySheet = new Map(), put = (sheet, j) => bySheet.set(sheet, [...(bySheet.get(sheet) || []), j]);
  for (const u of updates) put(u.sheet, { ...u });
  for (const h of heads) put(h.sheet, { ...h, text: 'Progress', header: true });
  let written = 0;
  for (const [sheet, jobs] of bySheet) {
    const path = sheetPath[sheet]; if (!path || !zip.file(path)) continue;
    const doc = parse(await zip.file(path).async('string'));
    const sd = doc.getElementsByTagNameNS(NS, 'sheetData')[0]; if (!sd) continue;
    let maxCol = 0, maxRow = 0;
    for (const j of jobs) {
      setCell(doc, sd, j.row, j.col, j.text, j.header);
      maxCol = Math.max(maxCol, j.col); maxRow = Math.max(maxRow, j.row);
      if (!j.header) written += j.sites || 1;
    }
    for (const c of new Set(jobs.filter((j) => j.header && !j.across).map((j) => j.col))) widenColumn(doc, sd, c, 42);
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

// Where each report goes in the uploaded file. summary.tabs: the tables that were read; rows: { sheet, row, key, siteId, text } of the reported sites
export function placesFor(tabs, rows) {
  const cells = new Map(), heads = new Map();
  for (const t of tabs) if (t.progressAdded) {
    const at = t.head || (!t.across && !t.cells && t.headerRow > 0 ? [t.headerRow, t.progressCol] : null);
    if (at) heads.set(`${t.sheet}|${at}`, { sheet: t.sheet, row: at[0], col: at[1], across: !!t.across });
  }
  for (const r of rows) {
    const mine = tabs.filter((t) => t.sheet === r.sheet), own = mine.find((t) => t.cells?.[r.key] && t.kind === (r.kind ?? t.kind));
    const t = mine.filter((x) => !x.cells && x.headerRow < r.row).sort((a, b) => b.headerRow - a.headerRow)[0];
    const at = own ? own.cells[r.key] : t ? [r.row, t.progressCol] : null; if (!at) continue;
    const k = `${r.sheet}|${at}`; if (!cells.has(k)) cells.set(k, { sheet: r.sheet, row: at[0], col: at[1], said: [] });
    cells.get(k).said.push(r);
  }
  // two sites written in one cell of the plan share one Progress cell: each report is there under its code
  return { heads: [...heads.values()], updates: [...cells.values()].map(({ said, ...c }) => ({ ...c, sites: said.length, text: said.length > 1 ? said.map((r) => `${r.siteId}: ${r.text}`).join(' | ') : said[0].text })) };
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
