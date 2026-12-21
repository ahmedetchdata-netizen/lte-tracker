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
  if (/not (yet )?(start|done|finish|complete)|n[o']?t start|did ?n.?t|لم يبد|مبدأ|لسه/.test(t)) return 'not_started';
  if (/access|permission|permit|no key|owner refus|refus|دخول|تصريح|مفتاح/.test(t)) return 'access';
  if (/mat[a-z]{0,3}r[a-z]*al|missing|short|need sf|batt|bett|psu|power|cable|cabel|مواد|خامات|باور|كهرب|بطاري/.test(t)) return 'material';
  if (/hold|stop|cancel|postpon|down|pending|wait|متوقف|تأجيل|اتأجل/.test(t)) return 'hold';
  if (/\bon ?going\b|working|progress|install|integrat(?!ed)|start|dismantl|swap|شغال|جاري/.test(t) && !/\b(done|completed?|finished)\b/.test(t)) return 'working';
  if (/\bdone\b|complet|finish|integrated|on ?air|closed|خلص|تم/.test(t)) return 'done';
  if (/on ?site|arriv|team|في الموقع|في السايت/.test(t)) return 'team_on_site';
  return 'hold';
}
