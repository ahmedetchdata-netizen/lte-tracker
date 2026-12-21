// Reads a daily plan workbook. Works on anchors, never on fixed positions:
// a header row (the one holding the site column), the site code, the supplier (SBC)
// and the Progress column. Anything missing is skipped or left blank - never an error.

export const SITE_RE = /^[A-Z]{3,6}\d{4,7}$/;

const norm = (s) => String(s ?? '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();

const ROLE_TESTS = {
  site: (h) => /^(site|site name|site id|siteid|site code|site no|site number)$/.test(h),
  sbc: (h) => /^(sbc|supplier|subcontractor|sub contractor|contractor|vendor)$/.test(h),
  progress: (h) => /^(progress|feedback|daily progress)$/.test(h),
  owner: (h) => /^(owner|responsible)$/.test(h),
  region: (h) => /^region$/.test(h),
  type: (h) => /^type$/.test(h),
  du: (h) => /^du id$/.test(h),
};

export function tabKind(sheetName, duValues = []) {
  const n = norm(sheetName).replace(/\s/g, '');
  if (/cband/.test(n)) return 'cband';
  if (/ref[ao]rm|reframe|refarm/.test(n)) return 'refarm';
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

const BAD_SUPPLIER = new Set(['', '-', 'na', 'n a', 'tbd', 'done', 'no', 'yes']);

// rows: array of arrays of cell text (row 0 = Excel row 1)
export function parseSheet(sheetName, rows) {
  const out = { sheet: sheetName, kind: 'other', label: sheetName, headerRow: -1, headers: [],
    roles: {}, progressCol: -1, progressAdded: false, sites: [], skipped: 0, notes: [] };
  const hr = findHeaderRow(rows);
  if (hr < 0) { out.notes.push('No header row with a site column - tab ignored'); return out; }
  out.headerRow = hr + 1; // Excel row number
  const head = rows[hr] || [];
  let width = head.length;
  for (const r of rows) width = Math.max(width, (r || []).length);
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

  // owners are people on our side, never a supplier
  const owners = new Set();
  if (R.owner !== undefined) rows.slice(hr + 1).forEach((r) => { const v = cellText((r || [])[R.owner]); if (v) owners.add(v.toLowerCase()); });

  // first pass: site code and the SBC value of each row
  const pre = [];
  for (let r = hr + 1; r < rows.length; r++) {
    const row = (rows[r] || []).map(cellText);
    if (!row.some((c) => c)) continue;
    const flags = [];
    let site = R.site !== undefined ? row[R.site] : '';
    if (!site || (!SITE_RE.test(site.toUpperCase()) && site.length < 4)) {
      const hit = row.find((c) => SITE_RE.test(c.toUpperCase()));
      if (hit) { site = hit; if (R.site !== undefined) flags.push('site_moved'); }
      else site = '';
    }
    if (!site) { out.skipped++; continue; }
    site = site.toUpperCase();
    const sbc = R.sbc !== undefined ? row[R.sbc] : '';
    pre.push({ excelRow: r + 1, row, site, sbc, flags });
  }
  // suppliers we trust: SBC values that are not owners and not junk
  const known = new Map();
  for (const p of pre) {
    const v = p.sbc; const k = v.toLowerCase();
    if (!BAD_SUPPLIER.has(norm(v)) && !owners.has(k) && v.length <= 40 && !SITE_RE.test(v.toUpperCase())) known.set(k, (known.get(k) || 0) + 1);
  }
  for (const p of pre) {
    let supplier = '';
    const k = p.sbc.toLowerCase();
    if (known.has(k)) supplier = p.sbc;
    else {
      const hit = p.row.find((c) => known.has(c.toLowerCase()));
      if (hit) { supplier = hit; p.flags.push('supplier_moved'); }
      else p.flags.push('no_supplier');
    }
    // a DU ID that does not carry the site code is a sign the row slid sideways
    if (R.du !== undefined && p.row[R.du] && !p.row[R.du].toUpperCase().includes(p.site)) {
      if (p.row.some((c) => c.toUpperCase().includes(p.site) && c.length > p.site.length + 4)) p.flags.push('columns_shifted');
    }
    if (p.flags.includes('supplier_moved') && !p.flags.includes('columns_shifted')) p.flags.push('columns_shifted');
    const data = {};
    headers.forEach((h, i) => { if (!(out.progressAdded && i === out.progressCol)) data[h] = p.row[i] || ''; });
    const progress = out.progressAdded ? '' : (p.row[out.progressCol] || '');
    out.sites.push({ excelRow: p.excelRow, siteId: p.site, last4: p.site.slice(-4), supplier: normSupplier(supplier),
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
