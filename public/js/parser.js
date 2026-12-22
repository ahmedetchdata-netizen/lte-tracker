// Reads a daily plan workbook. Works on anchors, never on fixed positions:
// a header row (the one holding the site column), the site code, the supplier (SBC)
// and the Progress column. Anything missing is skipped or left blank - never an error.

import { isOwnerHead } from './shared.js';

export const SITE_RE = /^[A-Z]{3,6}\d{4,7}$/;

// letters and digits of any language, so Arabic names and headers survive
const norm = (s) => String(s ?? '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();

const ROLE_TESTS = {
  site: (h) => /^(site|site name|site id|siteid|site code|site no|site number)$/.test(h),
  sbc: (h) => /^(sbc|supplier|subcontractor|sub contractor|contractor|vendor)$/.test(h),
  progress: (h) => /^(progress|feedback|daily progress)$/.test(h),
  owner: isOwnerHead,
  region: (h) => /^region$/.test(h),
  type: (h) => /^type$/.test(h),
  du: (h) => /^du id$/.test(h),
};

export function tabKind(sheetName, duValues = []) {
  const n = norm(sheetName).replace(/\s/g, '');
  if (/cband/.test(n)) return 'cband';
  if (/ref(ar|ra|or)m/.test(n)) return 'refarm'; // Refarming, Reframing
  const du = duValues.join(' ').toLowerCase();
  if (/c-?band/.test(du)) return 'cband';
  if (/bbu/.test(du)) return 'refarm';
  return 'other';
}

export const KIND_LABEL = { cband: 'C-Band', refarm: 'Refarming', other: 'Other' };

function cellText(v) {
  if (v === null || v === undefined) return '';
  return String(v).replace(/\s+/g, ' ').trim();
}

function findHeaderRow(rows) {
  const limit = Math.min(rows.length, 20);
  for (let r = 0; r < limit; r++) {
    if ((rows[r] || []).some((c) => ROLE_TESTS.site(norm(c)))) return r;
  }
  // fallback: a row with an SBC or DU ID header
  for (let r = 0; r < limit; r++) {
    if ((rows[r] || []).some((c) => ROLE_TESTS.sbc(norm(c)) || ROLE_TESTS.du(norm(c)))) return r;
  }
  return -1;
}

// what the site column may hold: a code with digits, not "Total" or a note under the table
function siteCode(v) {
  const t = cellText(v).replace(/\s+/g, '').toUpperCase();
  return SITE_RE.test(t) || (/\d{3,}/.test(t) && t.length <= 20 && cellText(v).split(' ').length <= 2) ? t : '';
}

const BAD_SUPPLIER = new Set(['', '-', 'na', 'n a', 'tbd', 'done', 'no', 'yes']);
// could this be a company name? In a slid row the SBC cell may hold a DU ID, a date or a phone number
const isName = (v) => /\p{L}/u.test(v) && v.length <= 40 && !BAD_SUPPLIER.has(norm(v)) && !/[A-Z]{3,6}\d{4,7}/i.test(v) && !/^\d{1,4}[\/.-]/.test(v);

// rows: array of arrays of cell text (row 0 = Excel row 1)
export function parseSheet(sheetName, rows) {
  const out = { sheet: sheetName, kind: 'other', label: sheetName, headerRow: -1, headers: [],
    roles: {}, progressCol: -1, progressAdded: false, sites: [], skipped: 0, notes: [] };
  const hr = findHeaderRow(rows);
  if (hr < 0) { out.notes.push('No header row with a site column - tab ignored'); return out; }
  out.headerRow = hr + 1; // Excel row number
  const head = rows[hr] || [];
  // trailing empty headers beyond the last named header are dropped
  let lastNamed = -1;
  head.forEach((h, i) => { if (cellText(h)) lastNamed = i; });
  const headers = [];
  const seen = {};
  for (let i = 0; i <= lastNamed; i++) {
    let h = cellText(head[i]) || `Column ${colLetter(i)}`;
    if (seen[h]) { seen[h]++; h = `${h} (${seen[h]})`; } else seen[h] = 1;
    headers.push(h);
  }
  out.headers = headers;
  headers.forEach((h, i) => {
    const n = norm(h);
    for (const [role, test] of Object.entries(ROLE_TESTS)) {
      if (out.roles[role] === undefined && test(n)) out.roles[role] = i;
    }
  });
  if (out.roles.progress !== undefined) out.progressCol = out.roles.progress;
  else {
    out.progressCol = Math.max(lastNamed + 1, 0);
    out.progressAdded = true;
    out.headers.push('Progress');
    out.notes.push('No Progress column - one is added at the end on export');
  }
  const R = out.roles;
  const duVals = R.du !== undefined ? rows.slice(hr + 1, hr + 30).map((r) => cellText((r || [])[R.du])) : [];
  out.kind = tabKind(sheetName, duVals);
  out.label = out.kind === 'other' ? sheetName : KIND_LABEL[out.kind];


  // first pass: site code and the SBC value of each row
  const pre = [];
  for (let r = hr + 1; r < rows.length; r++) {
    const row = (rows[r] || []).map(cellText);
    if (!row.some((c) => c)) continue;
    const flags = [];
    let site = R.site !== undefined ? siteCode(row[R.site]) : '';
    if (!site) {
      // the longest match wins: a site code (LDELE34416) over an operator's short code (DEL0989)
      const hit = row.filter((c) => SITE_RE.test(c.toUpperCase())).sort((a, b) => b.length - a.length)[0];
      if (hit) { site = hit.toUpperCase(); if (R.site !== undefined) flags.push('site_moved'); }
    }
    if (!site) { out.skipped++; continue; }
    const sbc = (R.sbc !== undefined && row[R.sbc]) || '';
    pre.push({ excelRow: r + 1, row, site, sbc, flags });
  }
  // owners are people on our side, not suppliers. A slid row can put either name in the other's column,
  // so a name belongs to the column it stands in most often.
  const owners = new Set(), tally = {};
  if (R.owner !== undefined) {
    for (const p of pre) {
      const o = (p.row[R.owner] || '').toLowerCase(), s = p.sbc.toLowerCase();
      if (o) tally[o] = (tally[o] || 0) + 1;
      if (s) tally[s] = (tally[s] || 0) - 1;
    }
    for (const [name, n] of Object.entries(tally)) if (n > 0) owners.add(name);
  }
  // suppliers we trust: SBC values that are not owners and not junk
  const known = new Map();
  for (const p of pre) {
    const v = p.sbc; const k = v.toLowerCase();
    if (isName(v) && !owners.has(k)) known.set(k, (known.get(k) || 0) + 1);
  }
  const seen2 = {};
  for (const p of pre) {
    let supplier = '';
    const k = p.sbc.toLowerCase();
    if (known.has(k)) supplier = p.sbc;
    else {
      const at = p.row.findIndex((c) => known.has(c.toLowerCase()));
      if (at >= 0) {
        supplier = p.row[at]; p.flags.push('supplier_moved');
        // the row slid left: when the DU ID slid by the same distance, put the cells back under their headers
        const by = R.sbc - at;
        if (by > 0 && R.du !== undefined && (p.row[R.du - by] || '').toUpperCase().includes(p.site)) {
          p.row = [...p.row.slice(0, at), ...Array(by).fill(''), ...p.row.slice(at)];
          p.flags.push('columns_shifted');
        }
      } else if (isName(p.sbc)) supplier = p.sbc; // named like an owner
      else p.flags.push('no_supplier');
    }
    // the same site on two rows of a tab: both are kept, each with its own feedback and its own Excel row
    seen2[p.site] = (seen2[p.site] || 0) + 1;
    if (seen2[p.site] > 1) p.flags.push('duplicate');
    // a DU ID that does not carry the site code is a sign the row slid sideways
    if (R.du !== undefined && p.row[R.du] && !p.row[R.du].toUpperCase().includes(p.site)) {
      if (p.row.some((c) => c.toUpperCase().includes(p.site) && c.length > p.site.length + 4)) p.flags.push('columns_shifted');
    }
    if (p.flags.includes('supplier_moved') && !p.flags.includes('columns_shifted')) p.flags.push('columns_shifted');
    const data = {};
    headers.forEach((h, i) => { if (!(out.progressAdded && i === out.progressCol)) data[h] = p.row[i] || ''; });
    const progress = p.row[out.progressCol] || '';
    out.sites.push({ excelRow: p.excelRow, siteId: p.site, key: p.site + (seen2[p.site] > 1 ? `#${seen2[p.site]}` : ''), last4: p.site.slice(-4), supplier: normSupplier(supplier),
      data, progress, flags: [...new Set(p.flags)] });
  }
  return out;
}

export function normSupplier(s) {
  return cellText(s);
}

export function colLetter(i) {
  let s = ''; i += 1;
  while (i > 0) { const m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); }
  return s;
}

// XLSX = SheetJS module; buf = ArrayBuffer of the file
export function parseWorkbook(XLSX, buf) {
  const wb = XLSX.read(buf, { type: 'array', cellDates: true, dense: false });
  const tabs = [];
  for (const name of wb.SheetNames) {
    const ws = wb.Sheets[name];
    if (!ws || !ws['!ref']) continue;
    const rows = XLSX.utils.sheet_to_json(ws, { header: 1, raw: false, defval: '', blankrows: true, dateNF: 'dd-mmm-yyyy' });
    const t = parseSheet(name, rows);
    if (t.headerRow > 0) tabs.push(t);
  }
  // the same kind twice (two C-Band tabs): keep them apart by sheet name
  const count = {};
  tabs.forEach((t) => { count[t.kind] = (count[t.kind] || 0) + 1; });
  tabs.forEach((t) => { t.key = count[t.kind] > 1 || t.kind === 'other' ? `${t.kind}:${t.sheet}` : t.kind; });
  return { tabs };
}
