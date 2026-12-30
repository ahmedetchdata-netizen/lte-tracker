// Used by the pages and by the server: plan dates, and reading a status out of free Progress text.
export const SHEET = '(sheet)'; // author of feedback that was read from the Progress column of an uploaded sheet
export const KINDS = { cband: 'C-Band', refarm: 'Refarming' }; // the two kinds of work
export const cairoDay = (d = Date.now()) => new Date(d).toLocaleDateString('en-CA', { timeZone: 'Africa/Cairo' });
export const dayLabel = (day, opts = { day: '2-digit', month: 'short' }) => new Date(day + 'T12:00:00Z').toLocaleDateString('en-GB', { ...opts, timeZone: 'UTC' });
export const isDay = (s) => /^\d{4}-\d\d-\d\d$/.test(s || '') && !Number.isNaN(Date.parse(s)) && new Date(s).toISOString().slice(0, 10) === s;

const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
// "plan 22-12.xlsx", "22/Dec", "2026-12-22" -> 2026-12-22. Without a year: the latest such date up to a week ahead of `ref`.
export function guessDay(text, ref = Date.now()) {
  const t = String(text || '').toLowerCase();
  const make = (y, m, d) => { const s = `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`; return isDay(s) ? s : ''; };
  let m = t.match(/(?<!\d)(20\d\d)[-_./ ](\d{1,2})[-_./ ](\d{1,2})(?!\d)/);
  if (m) return make(m[1], m[2], m[3]);
  let d, mo, y;
  m = t.match(new RegExp(`(?<!\\d)(\\d{1,2})[-_./ ]*(${MONTHS.join('|')})[a-z]*(?:[-_./ ]*(20\\d\\d|\\d\\d)(?!\\d))?`));
  if (m) [d, mo, y] = [+m[1], MONTHS.indexOf(m[2]) + 1, m[3]];
  else {
    m = t.match(/(?<!\d)(\d{1,2})[-_./ ](\d{1,2})(?:[-_./ ](20\d\d|\d\d))?(?!\d)/);
    if (!m) return '';
    [d, mo, y] = [+m[1], +m[2], m[3]];
    if (mo > 12 && d <= 12) [d, mo] = [mo, d];
  }
  if (y) return make(y.length === 2 ? '20' + y : y, mo, d);
  const limit = cairoDay(ref + 7 * 864e5), year = +limit.slice(0, 4);
  const now = make(year, mo, d);
  return now && now <= limit ? now : make(year - 1, mo, d);
}

// "installation ongoing" -> working. The words themselves are always kept next to the status.
export function guessStatus(text) {
  const t = String(text || '').toLowerCase();
  // installed, and waiting for the integration team ("need xml on progress with integration")
  if (/integrat|\bxml\b|انتجريشن|انتيجريشن/.test(t) && (/\bnot\b|لسه/.test(t) || !/\bintegrated\b|integration (is )?(done|ok|completed?|finished)\b|\b(done|completed?|finished) (the )?integration/.test(t))) return 'integration';
  // "access solved" is what the office wrote; what comes after it says more ("access clear, installation ongoing")
  const solved = /\b(site )?access (is |was |now )*(solved|clear(ed)?|granted|approved|confirmed|done|ok)\b|(ال)?[اأ]كسس (تمام|اتحل|خلص)/;
  if (solved.test(t)) { const rest = t.replace(solved, ' '), more = /\p{L}/u.test(rest) ? guessStatus(rest) : 'hold'; return more === 'hold' && !/hold|stop|cancel|postpon|متوقف/.test(rest) ? 'access_ok' : more; }
  if (/not (yet )?(start|done|finish|complete)|n[o']?t start|did ?n.?t|لم يبد|مبدأ|لسه/.test(t)) return 'not_started';
  if (/access|permission|permit|no key|owner refus|refus|دخول|تصريح|مفتاح/.test(t)) return 'access';
  if (/mat[a-z]{0,3}r[a-z]*al|missing|short|need sf|batt|bett|psu|power|cable|cabel|مواد|خامات|باور|كهرب|بطاري/.test(t)) return 'material';
  if (/hold|stop|cancel|postpon|down|pending|wait|متوقف|تأجيل|اتأجل/.test(t)) return 'hold';
  if (/\bon ?going\b|working|progress|install|integrat(?!ed)|start|dismantl|swap|شغال|جاري/.test(t) && !/\b(done|completed?|finished)\b/.test(t)) return 'working';
  if (/\bdone\b|complet|finish|integrated|on ?air|closed|خلص|تم/.test(t)) return 'done';
  if (/on ?site|arriv|team|في الموقع|في السايت/.test(t)) return 'team_on_site';
  return 'hold';
}

// Before work starts a site needs its CR approved and its access clear. `row` is what was set on it (table clearance), `data` the
// site's row in the plan, whose own CR / Access columns count until somebody says otherwise. `day` is the day of that plan.
// Both are asked for again every day, also when nobody closed the CR of the day before: what was said on an earlier day does not count.
// Only a problem with the access stays, until it is solved.
const yes = (t) => /\b(done|approved?|clear(ed)?|ok|okay|yes|granted|ready)\b|تم|تمام|جاهز/i.test(t) && !/\b(not|no|mail|pending|waiting|wait|requested?)\b|لسه/i.test(t);
export function gateOf(data, row, day) {
  const crText = field(data, 'cr'), accessText = field(data, 'access');
  const crSheet = yes(crText) ? 'approved' : 'wait', accessSheet = yes(accessText) ? 'clear' : /problem|issue|refus|reject|denied|مشكل|رفض/i.test(accessText) ? 'problem' : 'wait';
  let cr = row?.cr; if (!cr || day > row.cr_day) cr = crSheet;
  let access = row?.access; if (!access || (day > row.access_day && (access !== 'problem' || accessSheet === 'clear'))) access = accessSheet;
  return { cr, access, crText, accessText, note: row?.note || '', ready: cr === 'approved' && access === 'clear' };
}
// for a day that is still being prepared: a problem of the days before it does not count either
export const fromDay = (row, day) => (row ? { ...row, cr: row.cr_day >= day ? row.cr : null, access: row.access_day >= day ? row.access : null } : row);

// ---- what a column of the plan is, by its header. Each kind of column has a few tests, the surest first: when two columns fit, the surer wins.
// Headers come in any language and spelling: "Site_ID", "SITE NAME ", "كود الموقع", "Sub-contractor".
export const plainHead = (h) => String(h || '').toLowerCase().replace(/ \(\d+\)$/, '').replace(/[\u064b-\u0652\u0640]/g, '').replace(/[أإآ]/g, 'ا').replace(/ة/g, 'ه').replace(/ى/g, 'ي')
  .replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
const NOT_THE_NAME = /\b(phones?|contacts?|mobiles?|tel|numbers?|date|po|price|cost|status|feed ?back|comments?|remarks?|engineer|access|email|mail|type|count|qty|team|address)\b|تليفون|موبايل|رقم|تاريخ|ملاحظ/;
const HEADS = {
  site: [/^sites?( ?(names?|ids?|codes?|no|num|number|ref|reference|key|and|or))*( (lte|[45]g|nr|enm|huawei))?$/, /^((ال)?(كود|رقم|اسم|معرف) )?(ال)?(موقع|مواقع|سايت|سايتات)$/, /^(lte|[45]g|nr|enodeb|enb|gnb|node ?b|ne|physical|logical|station|location|cell|bts|huawei|our|new)( site)?( (name|id|code|no|ref))$/, /^(station|location|bts|enodeb|gnodeb)$/],
  sbc: [/^(sbcs?|sub ?con(s|tractors?)?)( (name|company))?$/, /^(ال)?(مقاول|مقاولين)( (ال)?(باطن|فرعي|منفذ))?$/, /^(suppliers?|contractors?|(implementation|installation|execution) (partner|contractor|company|supplier)|partner|service provider)( (name|company))?$/, /^(ال)?(مورد|شركه|شركات)( (ال)?(منفذه|تنفيذ))?$/,
    (h) => /\b(sbc|sub ?con(tractor)?|contractor|supplier)\b|مقاول/.test(h) && !NOT_THE_NAME.test(h), /^(vendor|company|team|crew|executor)( name)?$/, /^(ال)?(تيم|فريق)$/],
  owner: [/^((site|plan) )?(owners?( name)?|responsible|implementation managers?|im)$/, /^((responsible|follow(ed)? ?up|followed|handled|managed) (by|person|engineer|name)|follow ?up|im name|implementation (engineer|manager name|owner)|(huawei|our|project|task|implementation) owners?)$/, /^(ال)?(مسوول|مسءول|مسيول|مسؤول|مسئول|متابع|مشرف|متابعه مع)( .*)?$/],
  region: [/^region$/, /^(regions?|sub region|region name|area|zone|area name|site region)$/, /^(ال)?(منطقه|مناطق|محافظه|قطاع)$/, /^(governorate|gov|gov name|governorate name|city)$/],
  action: [/^(ran action|action)$/, /\bactions?\b/, /^(scope|scope of work|sow|work scope|works?|work required|required|required work|work description|work details|tasks?|task name|activity|activities|job|job description|description|description of work|what to do|solution)$/, /^(ال)?(مطلوب|شغل|اعمال|عمل|مهمه|نوع العمل|نوع الشغل|نطاق العمل)( .*)?$/],
  progress: [/^(progress|daily progress)$/, /^((daily|todays?|latest|last|site|sbc|work|supplier|current) )?(feed ?back|feedbacks|progress|updates?)( (today|status|update|comments?|[\d a-z]*\d[\d a-z]*))?$/, /^(ال)?(فيدباك|فيد باك|متابعه|تقدم|موقف اليومي|موقف التنفيذ)$/],
  du: [/^du ?id$/, /^(du|dus|du ?name|deployment unit( id| name)?)$/],
  date: [/^plan ?date$/, /^(date|(planned|planning|installation|work|execution|target|visit) (date|day)|day|plan day)$/, /^(ال)?(تاريخ|يوم)( .*)?$/],
  cr: [/^(cr|crs|change request)( ?(status|approval|state|approved))?$/, /^(حاله )?(ال)?(cr|سي ار)$/],
  access: [/^(site )?access( ?(status|approval|permit|permission|clearance|state|clear|approved))?$/, /^(حاله )?(ال)?(اكسس|تصريح|تصاريح|دخول)( الموقع)?$/],
};
// how surely a header names this kind of column: 0 is the surest, -1 is not at all. "Crew name (SBC)" is a header the parser worked out by itself
const SURE = { site: 'site', sbc: 'sbc', owner: 'owner', region: 'region', action: 'action', du: 'du id', date: 'plan date' };
const ranks = new Map(); // the same few headers are asked about for every site
export function headRank(role, h) {
  const k = role + '|' + h; let at = ranks.get(k);
  if (at === undefined) {
    const n = plainHead(h);
    at = !n ? -1 : SURE[role] && String(h).toLowerCase().endsWith(`(${SURE[role]})`) ? 0 : HEADS[role].findIndex((t) => (typeof t === 'function' ? t(n) : t.test(n)));
    if (ranks.size > 5000) ranks.clear(); ranks.set(k, at);
  }
  return at;
}
export const headAs = (role, h) => `${h} (${SURE[role] === 'sbc' ? 'SBC' : SURE[role]})`;
// what the row says in this kind of column; the surest column that is filled in
export function field(data, role) {
  let best = '', at = 99;
  for (const [h, v] of Object.entries(data || {})) {
    const t = String(v ?? '').trim(); if (!t) continue;
    const r = headRank(role, h); if (r >= 0 && r < at) { best = t; at = r; }
  }
  return best;
}
// ---- what kind of site it is, where, and who to call there: the columns the office follows, shown beside the region and the supplier.
// The names are those of the panel; a header may be written another way ("Gov.Name", "Acess Contact")
export const INFO = { type: 'Type', gov: 'Gov. Name', place: 'Site Type', contact: 'Access contact', se: 'SE' };
const INFO_HEADS = { type: /^type$/, gov: /^(gov(ernorate)?( name)?|(ال)?محافظه)$/, place: /^(site type|نوع (ال)?(موقع|سايت))$/, contact: /^(site )?acc?ess? (contacts?|person)( (names?|numbers?|no|phones?|details?))?$/, se: /^se( name)?$/,
  spoc: /^((site )?access )?spoc( name)?$/, phone: /^contacts?( (no|numbers?|phone))?$/ }; // a sheet with the name in one column and the phone in the next
const infoKinds = new Map();
export function infoKind(h) {
  if (!infoKinds.has(h)) { const n = plainHead(h); if (infoKinds.size > 5000) infoKinds.clear(); infoKinds.set(h, Object.keys(INFO_HEADS).find((k) => INFO_HEADS[k].test(n)) || ''); }
  return infoKinds.get(h);
}
// { type: 'ETS', contact: 'Ali · 010...' }: only what is filled in
export function infoOf(data) {
  const got = {};
  for (const [h, v] of Object.entries(data || {})) { const t = String(v ?? '').trim(), k = t && !/^[-–—.]+$/.test(t) && infoKind(h); if (k) got[k] ||= t; }
  const { spoc, phone, ...out } = got;
  if (!out.contact && spoc) out.contact = phone && phone !== spoc ? `${spoc} · ${phone}` : spoc;
  return out;
}

// the columns kept from the supplier are remembered by name; owner, SBC, DU ID and Progress also under any other name they have in a later plan
export function isHidden(hidden) {
  const names = new Set(hidden.map(plainHead)), roles = ['owner', 'sbc', 'du', 'progress'].filter((r) => hidden.some((h) => headRank(r, h) >= 0));
  return (h) => names.has(plainHead(h)) || roles.some((r) => headRank(r, h) >= 0);
}

// ---- who follows a site on our side: the owner column of the plan. "Said / Mohamed" is two people, "-" or "N/A" is nobody.
export const isOwnerHead = (h) => headRank('owner', h) >= 0;
export function people(text) {
  const out = new Map();
  for (const x of String(text || '').replace(/\bn\s*\/\s*a\b/gi, ' ').split(/\s*[/\\&,+;|\n،]\s*|\s+-\s+|\s+and\s+/i)) {
    const n = x.replace(/\s+/g, ' ').trim();
    if ((n.match(/\p{L}/gu) || []).length > 1 && !/^(na|none|no|nil|null|tbd|tbc|no owner)$/i.test(n) && !out.has(n.toLowerCase())) out.set(n.toLowerCase(), n);
  }
  return [...out.values()];
}
export const ownerIn = (data) => people(field(Object.fromEntries(Object.entries(data || {}).filter(([, v]) => people(v).length)), 'owner')).join(' / ');
