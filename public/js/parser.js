// Reads a daily plan the way a person would, whatever its shape. Nothing is expected at a fixed place:
// 1. where the tables are: header rows by the names in them (any language and spelling), tables without a header, two tables on a tab,
//    two next to each other, or the sites written across instead of down;
// 2. what each column is: by its header, and when that says nothing by what is in it (site codes, names of our suppliers, actions...);
// 3. what each row is: a site, more work for the site above, a title, a total or a note.
// Anything missing is left blank and told to the admin before the upload - never an error.

import { field, guessDay, headAs, headRank, plainHead } from './shared.js';

export const SITE_RE = /^[A-Z]{3,6}\d{4,7}$/;
export const KIND_LABEL = { cband: 'C-Band', refarm: 'Refarming', other: 'Other' };
const cellText = (v) => (v === null || v === undefined ? '' : String(v).replace(/[\u200b-\u200f\u202a-\u202e\ufeff]/g, '').replace(/\s+/g, ' ').trim());
export const normSupplier = cellText;
const uniq = (a) => [...new Set(a)];

// ---------- site codes ----------
// LCAIE20001, also inside "LCAIE20001 - Maadi" or a DU ID. Equipment (BBU3910) and dates (DEC2026) look the same but are not sites.
const NOT_SITE = /^(BBU|RRU|AAU|HAAU|MAAU|MRRU|PSU|DCDU|UBBP|UMPT|UTRP|RFU|EPU|ETP|RTN|ATN|APM|ICC|TMC|MTS|OPTIX|PLAN|WEEK|YEAR|TOTAL|SUM|COUNT|PHASE|LTE|BAND|ROOM|TEL|EXT|MOB|PHONE|DATE|JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|SEPT|OCT|NOV|DEC)$/;
const JUNK = /\b(total|sub ?total|sum|count|note|notes|prepared|approved by|signature|page)\b|اجمال[يى]|المجموع|ملاحظ|توقيع/i;
function codesIn(v) {
  const out = [];
  for (const m of v.toUpperCase().matchAll(/(?<![A-Z0-9])([A-Z]{3,6})(\d{4,7})(?![A-Z0-9])/g)) if (!NOT_SITE.test(m[1]) && !out.includes(m[0])) out.push(m[0]);
  return out;
}
const isCode = (v) => { const m = /^([A-Z]{3,6})\d{4,7}$/.exec(v.toUpperCase()); return !!m && !NOT_SITE.test(m[1]); };
// the sites named in a cell of the site column: codes, "lcaie 30089", "LCAIE-10020", a plain number, "A12 / A13"
function sitesIn(v) {
  if (!v || JUNK.test(v)) return [];
  const inside = codesIn(v), outside = codesIn(v.replace(/\([^)]*\)/g, ' ')); // "LCAIE20001 (old LCAIE10001)" is one site
  if (inside.length) return outside.length ? outside : inside.slice(0, 1);
  const parts = v.split(/\s*[\/,+&،;]\s*/);
  if (parts.length > 1 && parts.every((x) => /\d{3,}/.test(x))) return uniq(parts.flatMap(sitesIn));
  const t = v.replace(/\s+/g, '').toUpperCase(), tight = t.replace(/[-_]/g, '');
  if (isCode(tight)) return [tight];
  return /\d{3,}/.test(t) && t.length <= 20 && v.split(' ').length <= 2 && !NOT_SITE.test(t.replace(/[^A-Z].*$/, '')) ? [t] : [];
}

// ---------- kinds of work ----------
function kindIn(text) {
  const t = String(text || ''), c = /(^|[^a-z])c[\s\-_.]?band/i.test(t), r = /ref(ar|ra|or)m|ريفارم/i.test(t);
  return c === r ? '' : c ? 'cband' : 'refarm';
}
const kindOfDu = (t) => kindIn(t) || (/bbu/i.test(t) ? 'refarm' : '');
const kindOfWork = (t) => (/\baau/i.test(t) ? 'cband' : /ubbp|\bbbu/i.test(t) ? 'refarm' : '');
export const tabKind = (sheetName, du = []) => kindIn(sheetName) || (du.some((x) => kindIn(x) === 'cband') ? 'cband' : du.some((x) => /bbu|ref(ar|ra|or)m/i.test(x)) ? 'refarm' : 'other');

// ---------- names of suppliers and owners ----------
const BAD_NAME = /^(|na|n a|tbd|tbc|done|no|yes|ok|none|nil|not yet|pending|new|mod|total|huawei|nokia|ericsson|zte|samsung)$/;
const COMPANY = /^(شركه|مكتب|موسسه|مؤسسه) | (company|co|ltd|llc|est|contracting|شركه)$/g;
const squash = (v) => plainHead(v).replace(COMPANY, '').replace(/ /g, ''); // "Egy-Tel" = "EGYTEL" = "Egytel Co."
const isName = (v) => /\p{L}/u.test(v) && v.length <= 40 && !BAD_NAME.test(plainHead(v)) && !/[A-Z]{3,6}\d{4,7}/i.test(v) && !/^\d{1,4}[\/.-]/.test(v);
function nameBook(names) { const m = new Map(); for (const n of names || []) { const k = squash(n); if (k && !m.has(k)) m.set(k, cellText(n)); } return m; }
// a name we know, written somewhere in a title or a tab name; two of them say nothing
function mentioned(text, book) {
  if (book.has(squash(text))) return book.get(squash(text));
  const t = ` ${plainHead(text)} `, hit = uniq([...book.values()].filter((n) => plainHead(n).length > 1 && t.includes(` ${plainHead(n)} `)));
  return hit.length === 1 ? hit[0] : '';
}

// ---------- what a column holds, when its header does not say ----------
const REGION = /^(greater )?(cairo|giza|alex(andria)?|delta|upper( egypt)?|canal|sinai|red ?sea|north coast|east|west|north|south|القاهر[هة]|الجيز[هة]|الاسكندري[هة]|الإسكندرية|الدلتا|الصعيد|القنا[هة]|سيناء)( (east|west|north|south|cairo|delta|upper|egypt|coast|region))*$/i;
const WORK = /\b(swap|add|dismantle|install(ation)?|replace|upgrade|remove|expand|expansion|modif|relocat|commission|integrat|migrat|aau|rru|ubbp\w*|bbu)\b|تركيب|فك|تغيير|اضاف|إضاف|استبدال|صيان/i;
const isDay = (v) => v.length <= 20 && !!guessDay(v) && !/^0\d{9,}/.test(v);
const NAMED = { site: 'Site Name', sbc: 'SBC', owner: 'owner', region: 'Region', action: 'Action', du: 'DU ID', date: 'Plan Date', progress: 'Progress' };

export function colLetter(i) {
  let s = ''; i += 1;
  while (i > 0) { const m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); }
  return s;
}

// ---------- a tab: its cells, with merged cells filled all over ----------
function gridOf(rows, merges) {
  const grid = rows.map((r) => Array.from(r || [], cellText)), top = new Map(); // "row,col" -> the row a merged cell began on
  for (const m of merges || []) {
    const v = grid[m.s.r]?.[m.s.c]; if (!v || (m.e.r - m.s.r + 1) * (m.e.c - m.s.c + 1) > 5000) continue;
    for (let r = m.s.r; r <= m.e.r && r < grid.length; r++) for (let c = m.s.c; c <= m.e.c; c++) { grid[r][c] = v; if (r > m.s.r) top.set(`${r},${c}`, m.s.r); }
  }
  const width = grid.reduce((a, r) => Math.max(a, r.length), 0);
  for (const r of grid) for (let c = 0; c < width; c++) r[c] ??= '';
  return { grid, top, width };
}
const filled = (row) => row.filter(Boolean);
const oneText = (row) => { const u = uniq(filled(row)); return u.length === 1 ? u[0] : ''; }; // a title, also when merged over the table
const CORE = ['sbc', 'owner', 'region', 'action', 'du', 'progress', 'date'];
function isHead(grid, r) {
  const row = grid[r]; if (!row || row.some(isCode)) return false;
  const kinds = new Set(CORE.filter((k) => row.some((h) => h.length <= 40 && headRank(k, h) >= 0)));
  if (row.some((h, c) => h.length <= 40 && headRank('site', h) >= 0 && (kinds.size || grid.slice(r + 1, r + 12).some((x) => x[c])))) return true;
  return kinds.size >= 2 && row.every((h) => !/^\d{5,}$/.test(h));
}
// the second line of a header: words only, under empty or merged header cells, and the site comes below it
function isHeadTail(g, r) {
  const a = g.grid[r], b = g.grid[r + 1]; if (!b || !filled(b).length || b.some((x) => codesIn(x).length || /^\d+$/.test(x) || x.length > 30)) return false;
  if (isHead(g.grid, r + 1)) return true;
  const site = a.findIndex((h) => headRank('site', h) >= 0), own = b.map((x, c) => (x && x !== a[c] ? c : -1)).filter((c) => c >= 0);
  if (!own.length || (site >= 0 && own.includes(site)) || !g.grid.slice(r + 2, r + 6).some((x) => x.some((v) => codesIn(v).length))) return false;
  return own.some((c) => !a[c] || (c > 0 && a[c] === a[c - 1]) || a[c] === a[c + 1]);
}

// ---------- where the tables are ----------
function cut(g) {
  const { grid } = g, heads = [], out = [];
  for (let r = 0; r < grid.length; r++) if (isHead(grid, r)) { const end = isHeadTail(g, r) ? r + 1 : r; heads.push({ top: r, end }); r = end; }
  const names = ({ top, end }) => grid[top].map((a, c) => { const b = grid[end][c]; return !b || a === b ? a : !a ? b : `${a} ${b}`; });
  // rows with sites above the first header (or no header at all): the row over the first site may be a header with names nobody knows
  const upTo = heads[0]?.top ?? grid.length, first = grid.slice(0, upTo).findIndex((row) => row.some((v) => codesIn(v).length === 1 && v.length <= 60 && !guessDay(v)));
  if (first >= 0 && (heads.length === 0 || grid.slice(0, upTo).filter((row) => row.some(isCode)).length > 1)) {
    let p = first - 1; while (p >= 0 && !filled(grid[p]).length) p--;
    const n = p >= 0 ? filled(grid[p]) : [], like = n.length >= 2 && uniq(n).length === n.length && n.every((x) => x.length <= 40 && /\p{L}/u.test(x) && !/\d{4,}/.test(x)) && n.length * 2 >= filled(grid[first]).length;
    out.push(like ? { hr: p, names: grid[p], from: p + 1, to: upTo } : { hr: -1, names: null, from: first, to: upTo });
  }
  heads.forEach((h, i) => {
    const t = { hr: h.top, names: names(h), from: h.end + 1, to: heads[i + 1]?.top ?? grid.length }, last = out.at(-1);
    // the same header again (printed on every page): the same table goes on
    if (last && last.names && last.to === h.top && last.names.join('|') === t.names.join('|') && !grid.slice(last.from, h.top).some((r) => oneText(r) && kindIn(oneText(r)))) last.to = t.to;
    else out.push(t);
  });
  return out.flatMap((t) => sides(g, t));
}
// two tables next to each other: a second site column with codes of its own, after an empty column or under the same headers again
function sides(g, t) {
  if (!t.names) return [t];
  const col = (c) => g.grid.slice(t.from, t.to).map((r) => r[c]), codes = (c) => col(c).filter((v) => sitesIn(v).length).length;
  const at = t.names.map((h, c) => (headRank('site', h) >= 0 && codes(c) ? c : -1)).filter((c) => c >= 0), cuts = [0];
  for (let i = 1; i < at.length; i++) {
    const a = at[i - 1], b = at[i]; let gap = -1;
    for (let c = b - 1; c > a; c--) if (!t.names[c] && !col(c).some(Boolean)) { gap = c; break; }
    const again = plainHead(t.names[a]) === plainHead(t.names[b]) && t.names.slice(a + 1, b).some((h) => h && t.names.slice(b + 1).includes(h));
    if (gap > 0) cuts.push(gap); else if (again) cuts.push(b);
  }
  return cuts.length === 1 ? [t] : cuts.map((c, i) => ({ ...t, left: c, right: cuts[i + 1] ?? g.width, beside: true }));
}
// sites written across: the names of the fields go down one column and every site is a column (or one card for each site)
function across(g) {
  const { grid, width } = g, out = [];
  for (let c = 0; c < Math.min(width, 6); c++) {
    const at = grid.map((row, r) => (headRank('site', row[c]) >= 0 && row.slice(c + 1).some((v) => sitesIn(v).length) ? r : -1)).filter((r) => r >= 0);
    if (!at.length) continue;
    at.forEach((r, i) => {
      let end = r; const stop = at[i + 1] ?? grid.length;
      while (end + 1 < stop && grid[end + 1][c]) end++;
      if (CORE.some((k) => grid.slice(r + 1, end + 1).some((row) => headRank(k, row[c]) >= 0))) out.push({ r, end, c, room: end + 1 < stop && !filled(grid[end + 1]).length || end + 1 >= grid.length });
    });
    if (out.length) return out;
  }
  return out;
}

// ---------- one table ----------
// grid: the cells, t: { hr, names, from, to, left, right }, ctx: { sheet, book, owners, kind, supplier, force }
function readTable(g, t, ctx) {
  const { top } = g, left = t.left || 0, right = t.right ?? g.width, body = g.grid.slice(t.from, t.to);
  const grid = left || right < g.width ? body.map((r) => r.map((v, c) => (c >= left && c < right ? v : ''))) : body;
  const col = (c) => grid.map((r) => r[c]).filter(Boolean), force = ctx.force || {};
  const names = (t.names || []).map((h, c) => (c >= left && c < right ? h : ''));
  let lastNamed = -1; for (let c = 0; c < g.width; c++) if (names[c] || (c >= left && c < right && col(c).length)) lastNamed = c;
  const R = {}, taken = new Set(), notes = [], worked = new Set();
  const take = (role, c) => { if (c >= 0) { R[role] = c; taken.add(c); } };
  const by = (role) => names.map((h, c) => [headRank(role, h), c]).filter(([r]) => r >= 0).sort((a, b) => a[0] - b[0] || a[1] - b[1]);

  // the site column: of the columns named so the one with codes in it; else the column with codes; else the named one with whatever it holds
  const score = (c) => col(c).reduce((a, v) => a + (isCode(v) ? 3 : v.length <= 60 && codesIn(v).length ? (codesIn(v.slice(0, 14)).length ? 2 : 1) : 0) * (v.length >= 9 ? 1.2 : 1), 0);
  const best = (list) => list.map((c) => [score(c), c]).filter(([s]) => s > 0).sort((a, b) => b[0] - a[0] || a[1] - b[1])[0]?.[1] ?? -1;
  const named = by('site').map((x) => x[1]), all = Array.from({ length: right - left }, (_, i) => i + left);
  if (force.site >= 0) take('site', force.site);
  else {
    let c = best(named);
    if (c < 0) { c = best(all.filter((x) => headRank('action', names[x]) < 0 && headRank('progress', names[x]) < 0 && !/comment|remark|note|ملاحظ/i.test(names[x]))); if (c >= 0 && score(c) < grid.filter((r) => filled(r).length > 1).length / 2 && named.length) c = -1; }
    if (c < 0 && named.length) c = named.find((x) => col(x).some((v) => sitesIn(v).length)) ?? named[0];
    take('site', c);
    if (c >= 0 && !named.includes(c) && (headRank('du', names[c]) >= 0 || col(c).every((v) => v.length > 14))) R.du = c; // the code was read out of the DU ID
  }
  for (const role of ['sbc', 'owner', 'region', 'action', 'du', 'date', 'progress']) {
    if (R[role] !== undefined) continue;
    if (force[role] !== undefined) { take(role, force[role]); continue; } // -1: the admin said it is not there
    let list = by(role).filter(([, c]) => !taken.has(c));
    if (role === 'sbc' && list.length > 1) { // "Vendor: Huawei" next to "SBC: Afro": the one that holds names of suppliers
      const good = (c) => { const v = col(c); return v.length ? v.filter((x) => ctx.book.has(squash(x)) || isName(x)).length / v.length : 0; };
      list = [...list.filter(([, c]) => good(c) >= 0.5), ...list.filter(([, c]) => good(c) < 0.5)];
    }
    if (role === 'progress' && list.length > 1) list = [...list.filter(([r]) => r === list[0][0])].reverse(); // "Feedback 21/12", "Feedback 22/12": the last one
    if (role === 'sbc' && list.length && col(list[0][1]).length && !col(list[0][1]).some((x) => ctx.book.has(squash(x)) || isName(x))) list = []; // only "Huawei" in it
    if (list.length) take(role, list[0][1]);
  }
  // no header says it: the column whose cells look like it
  const holds = { sbc: (v) => ctx.book.has(squash(v)), owner: (v) => ctx.owners.has(squash(v)), du: (v) => v.length > 14 && codesIn(v).length > 0, date: isDay, region: (v) => REGION.test(v), action: (v) => WORK.test(v) };
  for (const [role, test] of Object.entries(holds)) {
    if (R[role] !== undefined || force[role] !== undefined) continue;
    const c = all.filter((x) => !taken.has(x) && col(x).length).map((x) => [col(x).filter(test).length / col(x).length, x]).sort((a, b) => b[0] - a[0] || a[1] - b[1])[0];
    // some names we know and the rest names too: new suppliers stand next to old ones
    const enough = c && (role === 'sbc' || role === 'owner') && c[0] >= 0.25 && col(c[1]).every((v) => isName(v) && v.length <= 30) ? 0.25 : 0.6;
    if (c && c[0] >= enough && (role !== 'action' || !names[c[1]] || !/comment|remark|note/i.test(names[c[1]]))) { take(role, c[1]); if (names[c[1]]) worked.add(role); }
  }
  // names of the columns; a column we worked out ourselves says so: "Crew Company (SBC)"
  const seen = new Map(), headers = [], roleAt = Object.fromEntries(Object.entries(R).map(([k, c]) => [c, k]));
  for (let c = 0; c <= lastNamed; c++) {
    const role = roleAt[c];
    let h = names[c] ? (worked.has(role) || (force[role] === c && headRank(role, names[c]) < 0 && role !== 'site' && role !== 'progress') ? headAs(role, names[c]) : names[c])
      : t.hr < 0 && c >= left && c < right && col(c).length ? NAMED[role] || (col(c).every((v) => /^[+\d][\d\s-]{7,}$/.test(v)) ? 'Contact' : 'Details') : `Column ${colLetter(c)}`;
    const k = h.toLowerCase(), n = (seen.get(k) || 0) + 1; seen.set(k, n); if (n > 1) h = `${h} (${n})`;
    headers.push(h);
  }
  const out = { sheet: ctx.sheet, kind: 'other', label: ctx.sheet, headerRow: t.hr + 1, headers, roles: R, progressCol: R.progress ?? -1, progressAdded: false, sites: [], skipped: 0, left: [], notes };
  if (out.progressCol < 0) {
    out.progressCol = Math.max(lastNamed + 1, 0); out.progressAdded = true; headers.push('Progress');
    notes.push('No Progress column - one is added at the end on export');
  }

  // first pass: what each row is
  const pre = [], codes = R.site !== undefined && col(R.site).some((v) => sitesIn(v).length && !JUNK.test(v)), cell = (row, role) => (R[role] !== undefined && row[R[role]]) || '';
  let last = null, section = ctx.section || '', group = '';
  grid.forEach((row, i) => {
    const excelRow = t.from + i + 1, at = R.site !== undefined ? row[R.site] : '';
    if (!filled(row).length) { last = null; return; }
    const add = (site, flags, r = row) => { const p = { excelRow, row: [...r], site, sbc: cell(r, 'sbc'), flags, section, group, lines: 1 }; pre.push(p); return p; };
    const begun = top.get(`${excelRow - 1},${R.site}`); // the site cell is merged from a row above: more lines of that site
    if (last && begun !== undefined && begun >= t.from && at) { more(last, row); return; }
    const one = oneText(row);
    if (one && !sitesIn(at).length && !codesIn(one).length) { // a title between the rows: "Refarming", "Afro"
      const k = kindIn(one), s = ctx.book.get(squash(one));
      if ((k || s) && (one.length <= 40)) { if (k) section = k; if (s) group = s; last = null; return; }
    }
    let sites = sitesIn(at);
    const flags = [];
    if (!sites.length) {
      // a slid row: the longest match wins, a site code (LDELE34001) over an operator's short code (DEL0989)
      const whole = row.filter((c, x) => x !== R.site && isCode(c)).sort((a, b) => b.length - a.length)[0], du = cell(row, 'du');
      const hit = whole?.toUpperCase() || codesIn(du)[0];
      if (hit) { sites = [hit]; if (!codes || at || !codesIn(du).length || whole) flags.push('site_moved'); }
    }
    if (sites.length) { last = null; for (const s of sites) { const p = add(s, [...flags]); last ||= p; } if (sites.length > 1) last = null; return; }
    // more work under the site above: the site cell is empty and nothing says it is another supplier's
    if (last && !at && last.excelRow + last.lines === excelRow && !row.some((c) => JUNK.test(c)) && (!cell(row, 'sbc') || squash(cell(row, 'sbc')) === squash(last.sbc))) { more(last, row); return; }
    // a site with a name but no code
    if (at && /\p{L}/u.test(at) && at.length <= 60 && !JUNK.test(row.join(' ')) && headRank('site', names[R.site]) >= 0 && filled(row).length > 1
      && (codes ? ctx.book.has(squash(cell(row, 'sbc'))) : !(oneText(row)))) { last = add(at.toUpperCase(), codes ? ['no_code'] : []); return; }
    last = null; out.skipped++; if (out.left.length < 6) out.left.push({ row: excelRow, text: uniq(filled(row)).join(' | ').slice(0, 80) });
  });
  function more(p, row) { // the same site goes on: put what is new next to what it had
    p.lines++;
    row.forEach((v, c) => { if (!v || c === R.site || p.row[c].split(' + ').includes(v)) return; p.row[c] = p.row[c] ? `${p.row[c]} + ${v}` : v; });
  }
  if (!codes && pre.length) out.byName = pre.some((p) => !codesIn(p.site).length && !/\d{3,}/.test(p.site));

  // second pass: whose site it is. Owners are people on our side: in a slid row either name can stand in the other's column,
  // so a name belongs to the column it stands in most often
  const owners = new Set([...ctx.owners.keys()].filter((k) => !ctx.book.has(k))), tally = {};
  if (R.owner !== undefined && R.sbc !== undefined) {
    for (const p of pre) { const o = squash(p.row[R.owner]), s = squash(p.sbc); if (o) tally[o] = (tally[o] || 0) + 1; if (s) tally[s] = (tally[s] || 0) - 1; }
    for (const [n, k] of Object.entries(tally)) if (k > 0 && !ctx.book.has(n)) owners.add(n); else if (k < 0) owners.delete(n);
  }
  const parts = (v) => v.split(/\s*[\/,+&،\n]\s*|\s+(?:and|و)\s+/).filter(Boolean), here = new Map(), spell = new Map();
  for (const p of pre) {
    const k = squash(p.sbc); if (!k || !isName(p.sbc) || owners.has(k)) continue;
    if (parts(p.sbc).length > 1 && !ctx.book.has(k)) continue;
    here.set(k, (here.get(k) || 0) + 1); const s = `${k}|${p.sbc}`; spell.set(s, (spell.get(s) || 0) + 1);
  }
  const shown = (k) => ctx.book.get(k) || [...spell].filter(([s]) => s.startsWith(k + '|')).sort((a, b) => b[1] - a[1])[0]?.[0].slice(k.length + 1) || '';
  const isSup = (v) => { const k = squash(v); return !!k && (here.has(k) || ctx.book.has(k)); };
  // the name once and empty cells under it: a list grouped by supplier, when the supplier stands before the site
  const grouped = R.sbc !== undefined && R.sbc < R.site && pre.length > 1 && isSup(pre[0].sbc);
  const count = {}; let above = '';
  for (const p of pre) {
    let supplier = '';
    if (force.whole) supplier = force.whole; // the admin named one supplier for the whole table
    else if (isSup(p.sbc)) supplier = shown(squash(p.sbc));
    else {
      const two = parts(p.sbc).length > 1 && parts(p.sbc).find(isSup), at = p.row.findIndex((c, i) => i !== R.site && isSup(c));
      if (two) { supplier = shown(squash(two)); p.flags.push('two_suppliers'); }
      else if (R.sbc === undefined || (!p.sbc && (at < 0 || p.group))) { // no such column, or an empty cell: the title over the rows, the name above, the tab
        supplier = p.group || (grouped && !p.sbc ? above : '') || ctx.supplier || (at >= 0 ? shown(squash(p.row[at])) : '');
        if (supplier && !p.group && supplier === above && grouped) p.flags.push('supplier_above');
        if (!supplier) p.flags.push('no_supplier');
      } else if (at >= 0) {
        supplier = shown(squash(p.row[at])); p.flags.push('supplier_moved');
        // the row slid left: when the DU ID slid by the same distance, put the cells back under their headers
        const by = R.sbc - at;
        if (by > 0 && R.du !== undefined && (p.row[R.du - by] || '').toUpperCase().includes(p.site)) {
          p.row = [...p.row.slice(0, at), ...Array(by).fill(''), ...p.row.slice(at)]; p.flags.push('columns_shifted');
        }
      } else if (isName(p.sbc)) supplier = shown(squash(p.sbc)) || p.sbc; // named like an owner
      else { supplier = ctx.supplier || ''; if (!supplier) p.flags.push('no_supplier'); }
    }
    above = supplier || above;
    // the same site on two rows: both are kept, each with its own feedback and its own Excel row
    count[p.site] = (count[p.site] || 0) + 1; if (count[p.site] > 1) p.flags.push('duplicate');
    // a DU ID that does not carry the site code is a sign the row slid sideways
    const du = cell(p.row, 'du').toUpperCase();
    if (du && isCode(p.site) && !du.includes(p.site) && p.row.some((c) => c.toUpperCase().includes(p.site) && c.length > p.site.length + 4)) p.flags.push('columns_shifted');
    if (p.flags.includes('supplier_moved') && !p.flags.includes('columns_shifted')) p.flags.push('columns_shifted');
    const data = {};
    headers.forEach((h, c) => { if (!(out.progressAdded && c === out.progressCol)) data[h] = p.row[c] || ''; });
    p.out = { excelRow: p.excelRow, siteId: p.site, key: p.site + (count[p.site] > 1 ? `#${count[p.site]}` : ''), last4: p.site.slice(-4), supplier, data, progress: p.row[out.progressCol] || '', flags: uniq(p.flags) };
  }

  // the kind of work: what the row says itself, the title over it, the name of the tab, then what the DU ID or the action looks like
  const projects = names.map((h, c) => (/^(project|technology|tech|scope|phase|program|rollout|category|solution|band|(activity|work|project|action|plan|site)? ?type|type of work|activity|plan|المشروع|نوع .*)( (name|type))?$/.test(plainHead(h)) ? c : -1)).filter((c) => c >= 0);
  const own = (p) => { for (const c of projects) { const k = kindIn(p.row[c]); if (k) return k; } for (const v of p.row) if (v.length <= 16 && /^([45]g )?(c ?band|ref(ar|ra|or)m\w*)$/i.test(plainHead(v))) return kindIn(v); return ''; };
  const looks = pre.map((p) => kindOfDu(cell(p.row, 'du')) || ''), work = pre.map((p) => kindOfWork(p.out.data ? Object.entries(p.out.data).filter(([h]) => headRank('action', h) >= 0).map((x) => x[1]).join(' ') : ''));
  const most = (a) => { const c = {}; for (const k of a) if (k) c[k] = (c[k] || 0) + 1; return Object.entries(c).sort((x, y) => y[1] - x[1])[0]?.[0] || ''; };
  const usual = most(looks) || most(work) || 'other', byKind = {};
  pre.forEach((p, i) => { (byKind[own(p) || p.section || ctx.kind || looks[i] || (most(looks) ? '' : work[i]) || usual] ||= []).push(p.out); });
  const kinds = Object.keys(byKind).sort((a, b) => byKind[b].length - byKind[a].length);
  return (kinds.length ? kinds : [ctx.kind || section || 'other']).map((kind, i) => ({ ...out, kind, label: kind === 'other' ? ctx.sheet : KIND_LABEL[kind], sites: byKind[kind] || [], ...(i ? { skipped: 0, left: [], notes: [] } : {}) }));
}

// ---------- one tab: all its tables ----------
function readSheet(sheet, rows, { merges, book = new Map(), owners = new Map(), force = {} } = {}) {
  const g = gridOf(rows, merges), kind = kindIn(sheet), tab = mentioned(sheet, book), out = [];
  const base = { sheet, book, owners, kind };
  const cards = across(g);
  if (cards.length) {
    for (const k of cards) { // turned over, it is a table like any other
      const turned = Array.from({ length: g.width - k.c }, (_, j) => Array.from({ length: k.end - k.r + 1 }, (_, i) => g.grid[k.r + i][k.c + j]));
      const titles = g.grid.slice(0, k.r).map(oneText).filter(Boolean).reverse();
      const [t] = readTable({ grid: turned, top: new Map(), width: k.end - k.r + 1 }, { hr: 0, names: turned[0], from: 1, to: turned.length }, { ...base, section: titles.map(kindIn).find(Boolean), supplier: titles.map((x) => mentioned(x, book)).find(Boolean) || tab, force: force[`${sheet}|${k.r + 1}`] });
      const row = k.r + t.progressCol; // 0-based: the row the feedback goes in
      t.cells = {}; for (const s of t.sites) { t.cells[s.key] = [row + 1, k.c + s.excelRow - 1]; s.excelRow = k.r + 1; }
      if (t.progressAdded) { if (!k.room) { t.cells = {}; t.notes = ['The sites go across this tab and there is no empty row for Progress - the export leaves this tab as it is']; } else { t.head = [row + 1, k.c]; t.notes = ['The sites go across this tab - a Progress row is added under them on export']; } }
      t.headerRow = k.r + 1; t.across = true; out.push(t);
    }
  } else {
    let end = 0; const used = new Set();
    for (const t of cut(g)) {
      // titles over the table: the nearest one first
      const titles = [];
      const over = t.hr >= 0 ? t.hr : t.from;
      for (let r = over - 1, n = 0; r >= (out.length && !t.beside ? Math.max(end, over - 6) : 0) && n < 40; r--, n++) { const x = oneText(g.grid[r]) || (out.length ? '' : filled(g.grid[r]).join(' ')); if (x && codesIn(x).length) break; if (x) titles.push(x); }
      const said = t.beside ? uniq(g.grid.slice(Math.max(0, over - 3), over).reverse().flatMap((r) => filled(r.slice(t.left, t.right)))) : titles;
      const got = readTable(g, t, { ...base, section: said.map(kindIn).find(Boolean), supplier: said.map((x) => mentioned(x, book)).find(Boolean) || tab, force: force[`${sheet}|${t.hr + 1}${t.beside ? '|' + t.left : ''}`] });
      if (!t.beside) end = t.to;
      for (const x of got) {
        x.titles = titles.slice(0, 12);
        if (t.beside) { // each side keeps a Progress column of its own
          if (x.progressAdded) { let c = x.progressCol; while (used.has(c) || g.grid.slice(Math.max(t.hr, 0), t.to).some((r) => r[c])) c++; x.progressCol = c; }
          x.cells = Object.fromEntries(x.sites.map((s) => [s.key, [s.excelRow, x.progressCol]])); x.side = t.left; if (x.progressAdded) x.head = [t.hr + 1, x.progressCol];
        }
      }
      if (t.beside) used.add(got[0].progressCol);
      if (t.hr < 0) { for (const x of got) { x.notes = ['No header row - the columns were recognised by what is in them', ...x.notes.map((n) => n.replace('at the end', 'after the last column'))]; } }
      out.push(...got);
    }
  }
  return out;
}

// rows: array of arrays of cell text (row 0 = Excel row 1). The biggest table of the tab
export function parseSheet(sheetName, rows, opts = {}) {
  const known = { ...opts, book: nameBook(opts.suppliers), owners: nameBook(opts.owners) };
  return readSheet(sheetName, rows, known).sort((a, b) => b.sites.length - a.sites.length)[0]
    || { sheet: sheetName, kind: 'other', label: sheetName, headerRow: -1, headers: [], roles: {}, progressCol: -1, progressAdded: false, sites: [], skipped: 0, left: [], notes: ['No header row with a site column - tab ignored'] };
}

// The cells really used: a tab coloured down to its last row says it has a million rows
function usedRange(XLSX, ws) {
  let r = -1, c = -1;
  for (const k of Object.keys(ws)) { if (k[0] === '!') continue; const v = ws[k]; if (v?.v === undefined || v.v === '') continue; const a = XLSX.utils.decode_cell(k); if (a.r > r) r = a.r; if (a.c > c) c = a.c; }
  return r < 0 ? null : { s: { r: 0, c: 0 }, e: { r, c: Math.min(c, 400) } };
}

// XLSX = SheetJS module; buf = ArrayBuffer of the file
// opts: { suppliers, owners } = names that have accounts, { day } = the date in the file name, { force } = columns the admin picked in the preview
export function parseWorkbook(XLSX, buf, opts = {}) {
  const b = new Uint8Array(buf), known = { book: nameBook(opts.suppliers), owners: nameBook(opts.owners), force: opts.force || {} };
  const text = !(b[0] === 0x50 && b[1] === 0x4B) && !(b[0] === 0xD0 && b[1] === 0xCF) && !b.subarray(0, 400).includes(0); // a .csv: Arabic in it is UTF-8
  const wb = text ? XLSX.read(new TextDecoder().decode(b), { type: 'string', cellDates: true }) : XLSX.read(buf, { type: 'array', cellDates: true, dense: false, cellStyles: true });
  const read = (more = {}) => wb.SheetNames.flatMap((name, i) => {
    const ws = wb.Sheets[name], range = ws && usedRange(XLSX, ws); if (!range) return [];
    const rows = XLSX.utils.sheet_to_json(ws, { header: 1, raw: false, defval: '', blankrows: true, dateNF: 'dd-mmm-yyyy', range });
    const hidden = wb.Workbook?.Sheets?.[i]?.Hidden ? 'a hidden tab' : '', rowsOff = new Set((ws['!rows'] || []).map((r, x) => (r?.hidden ? x + 1 : 0)).filter(Boolean));
    return readSheet(name, rows, { ...known, ...more, merges: ws['!merges'] }).map((t) => ({ ...t, hiddenTab: hidden, hiddenRows: t.across ? 0 : t.sites.filter((s) => rowsOff.has(s.excelRow)).length }));
  });
  let tabs = read().filter((t) => t.sites.length);
  // a name that one tab gives away helps with the others: "Afro" in the SBC column here, a tab called Afro there
  const more = nameBook([...known.book.values(), ...tabs.flatMap((t) => (t.roles.sbc !== undefined ? t.sites.map((s) => s.supplier) : [])).filter(Boolean)]);
  if (more.size > known.book.size && tabs.some((t) => t.sites.some((s) => !s.supplier))) tabs = read({ book: more }).filter((t) => t.sites.length);
  choose(tabs, opts.day);
  const days = tabs.filter((t) => t.use).flatMap((t) => [t.sheet, ...(t.titles || [])]).map(nearDay).filter(Boolean), cells = {};
  for (const s of tabs.filter((t) => t.use).flatMap((t) => t.sites)) { const d = guessDay(field(s.data, 'date')); if (d) cells[d] = (cells[d] || 0) + 1; }
  return { tabs: numbered(tabs), day: days[0] || '', cellDay: Object.entries(cells).sort((x, y) => y[1] - x[1])[0]?.[0] || '', xlsx: b[0] === 0x50 && new TextDecoder('latin1').decode(b).includes('xl/workbook.xml') };
}

// ---------- sites pasted as text ----------
// Rows copied from a sheet are read like a sheet. Anything else ("Afro: lcaie 20035, LCAIN-12585") is read line by line: what a line without a
// site says (a company, C-Band) goes for the lines under it. Gives the same sites as a tab does, each with its kind ('other' = not said).
export function readList(XLSX, text, opts = {}) {
  const latin = String(text || '').replace(/[٠-٩]/g, (d) => d.charCodeAt(0) - 0x660).replace(/[۰-۹]/g, (d) => d.charCodeAt(0) - 0x6F0), book = nameBook(opts.suppliers), out = [];
  if (latin.includes('\t')) {
    const L = parseWorkbook(XLSX, new TextEncoder().encode(latin).buffer, opts).tabs.filter((t) => t.use).flatMap((t) => t.sites.map((s) => ({ ...s, kind: t.kind })));
    if (L.length) return L;
  }
  let kind = '', supplier = '';
  for (const line of latin.split(/\r?\n/).map(cellText).filter(Boolean)) {
    const tight = line.replace(/(?<![a-z0-9])([a-z]{3,6})[ _-]+(\d{4,7})(?![a-z0-9])/gi, '$1$2'), codes = codesIn(tight), k = kindIn(line), who = mentioned(line.replace(/[a-z]{3,6}[ _-]?\d{4,7}/gi, ' '), book);
    if (!codes.length) { kind = k || kind; supplier = who || supplier; continue; }
    for (const siteId of codes) out.push({ siteId, supplier: who || supplier, kind: k || kind || 'other', data: {}, flags: [] });
  }
  const seen = new Set();
  return out.filter((s) => { const id = `${s.kind}:${s.siteId}`; return !seen.has(id) && seen.add(id); }).map((s) => ({ ...s, key: s.siteId }));
}

// a date in a title or a tab name; "Rev 1-2" is not a day of this plan
const nearDay = (x) => { const d = guessDay(x); return d && Math.abs(Date.parse(d) - Date.now()) < 60 * 864e5 ? d : ''; };

// Which tabs are today's plan. The admin sees the choice and can change it.
function choose(tabs, fileDay) {
  tabs.forEach((t, i) => { t.id = i; t.use = !t.hiddenTab; t.why = t.hiddenTab; });
  const on = () => tabs.filter((t) => t.use), off = (t, why) => { t.use = false; t.why = why; };
  // one tab for each day: the day of the file, or the latest one
  const near = (t) => nearDay(t.sheet), days = uniq(on().map(near).filter(Boolean)).sort();
  if (days.length > 1) { const d = days.includes(fileDay) ? fileDay : days.at(-1); for (const t of on()) if (near(t) && near(t) !== d) off(t, 'the tab of another day'); }
  if (on().some((t) => !t.byName)) for (const t of on()) if (t.byName) off(t, 'no site codes in it');
  // a tab that only repeats sites of other tabs (a summary, a list for one supplier) must not count them twice
  const id = (s) => `${s.siteId}|${squash(s.supplier)}`;
  for (const t of [...on()].sort((a, b) => (b.kind === 'other') - (a.kind === 'other') || a.sites.length - b.sites.length)) {
    const rest = new Set(on().filter((x) => x.sheet !== t.sheet && (t.kind === 'other' || x.kind === t.kind)).flatMap((x) => x.sites.flatMap((s) => [id(s), ...(t.sites.some((y) => !y.supplier) ? [`${s.siteId}|`] : [])])));
    if (rest.size && t.sites.every((s) => rest.has(id(s)))) off(t, 'its sites are all on another tab');
  }
  if (!on().length && tabs.length) { const t = [...tabs].sort((a, b) => b.sites.length - a.sites.length)[0]; t.use = true; }
}
// a site keeps the same key whatever tab it stands on, so a corrected plan with other tabs keeps its feedback: cband:LCAIE20001, and #2 for a second row
export function numbered(tabs) {
  const count = new Map(), other = new Set(tabs.filter((t) => t.use !== false && t.kind === 'other').map((t) => t.sheet));
  for (const t of tabs) {
    t.key = t.kind === 'other' && other.size > 1 ? `other:${t.sheet}` : t.kind;
    if (t.use === false) continue;
    for (const s of t.sites) {
      const k = `${t.kind}:${s.siteId}`, n = (count.get(k) || 0) + 1, was = s.key; count.set(k, n); s.key = s.siteId + (n > 1 ? `#${n}` : '');
      if (t.cells && t.cells[was] && was !== s.key) { t.cells[s.key] = t.cells[was]; if (!t.sites.some((x) => x !== s && x.key === was)) delete t.cells[was]; }
      s.flags = s.flags.filter((f) => f !== 'duplicate'); if (n > 1) s.flags.push('duplicate');
    }
  }
  return tabs;
}
