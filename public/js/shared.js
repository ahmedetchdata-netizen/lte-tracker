// Used by the pages and by the server: plan dates, and reading a status out of free Progress text.
export const SHEET = '(sheet)'; // author of feedback that was read from the Progress column of an uploaded sheet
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

// Before work starts a site needs its CR approved and its access clear. `row` is what the admin set (table clearance), `data` the
// site's row in the plan, whose own CR / Access columns count until the admin says otherwise. `day` is the day of that plan.
const yes = (t) => /\b(done|approved?|clear(ed)?|ok|okay|yes|granted|ready)\b|تم|تمام|جاهز/i.test(t) && !/\b(not|no|mail|pending|waiting|wait|requested?)\b|لسه/i.test(t);
export function gateOf(data, row, day) {
  const read = (re) => { for (const [h, v] of Object.entries(data || {})) if (v && re.test(h.trim())) return String(v).trim(); return ''; };
  const crText = read(/^cr( ?(status|approval))?$/i), accessText = read(/^access( ?(status|approval|permit|permission))?$/i);
  const crSheet = yes(crText) ? 'approved' : 'wait', accessSheet = yes(accessText) ? 'clear' : /problem|issue|refus|reject|denied|مشكل|رفض/i.test(accessText) ? 'problem' : 'wait';
  // a closed CR belongs to the work that was finished: the same site planned on a later day needs a new one
  let cr = row?.cr; if (!cr || (day > row.cr_day && (cr === 'closed' || (cr === 'wait' && crSheet === 'approved')))) cr = crSheet;
  let access = row?.access; if (!access || (day > row.access_day && access !== 'clear' && accessSheet === 'clear')) access = accessSheet;
  return { cr, access, crText, accessText, note: row?.note || '', ready: cr === 'approved' && access === 'clear' };
}

// ---- who follows a site on our side: the owner column of the plan. "Said / Mohamed" is two people, "-" or "N/A" is nobody.
const plainHead = (h) => String(h || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
export const isOwnerHead = (h) => /^((site|plan) )?(owners?( name)?|responsible|implementation managers?|im)$/.test(plainHead(h));
export function people(text) {
  const out = new Map();
  for (const x of String(text || '').replace(/\bn\s*\/\s*a\b/gi, ' ').split(/\s*[/\\&,+;|\n،]\s*|\s+-\s+|\s+and\s+/i)) {
    const n = x.replace(/\s+/g, ' ').trim();
    if ((n.match(/\p{L}/gu) || []).length > 1 && !/^(na|none|no|nil|null|tbd|tbc|no owner)$/i.test(n) && !out.has(n.toLowerCase())) out.set(n.toLowerCase(), n);
  }
  return [...out.values()];
}
export function ownerIn(data) { for (const [h, v] of Object.entries(data || {})) if (v && isOwnerHead(h) && people(v).length) return people(v).join(' / '); return ''; }
