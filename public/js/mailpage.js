// The CR e-mails page. It opens with everything filled in: the CR number of each site, a technician picked at random with his phone, the company.
// One press takes the e-mails, and Outlook opens each one ready to send. Nothing is sent from here. What the e-mail says and looks like is in mail.js,
// the file that Outlook opens in outlook.js.
import { api, cairoDay, esc, field, headRank, latinDigits, toast, when } from './common.js';
import { addresses, CASES, caseOf, dayText, deal, isNameHead, isPhoneHead, mailFile, mailHtml, mailLink, mailText, morningOf, nextMorning, phoneOf, preview, readNames, REGION, regionOf, sameFirm, SUBJECT, subjectOf, TEXT, timeText } from './mail.js';
import { msgFile } from './outlook.js';
import { KIND_LABEL, parseWorkbook, readList } from './parser.js';
import { plainHead } from './shared.js';

const SHEETS = '.xlsx,.xlsm,.xls,.xlsb,.ods,.csv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel';
const WORKS = { cband: KIND_LABEL.cband, refarm: KIND_LABEL.refarm };
const firmKey = (t) => plainHead(t).replace(/ /g, '');
const FILE = 'lte_mail_file'; // kept on this computer: which kind of file its Outlook opens
const both = (L) => (L.length > 1 ? `${L.slice(0, -1).join(', ')} and ${L[L.length - 1]}` : L.join(''));
const FREE = 'person who is free';
const inApp = () => !!window.AndroidBridge; // the Android app cannot keep an e-mail file: it opens the phone's mail app instead

// x = what the admin panel lends: { $, here, nav, sites, known, gate, over, clear, jobKey, supName, region, sidHtml, plural, phone, boss, names, newPassword, openOver, closeOver, day, today, dayName, fullDay, planName }
// The plan it writes for is the one of the day picked in the panel: x.day() is a day that is being prepared, or '' for the current plan (x.today()).
export function mailPage(x) {
  const { $ } = x;
  // what the server keeps: { set, me, names, held: phone -> the sites this person has a TCR open for, [site key, site, who asked], used: phone -> the last day it was in an e-mail, made: site -> its e-mails, the last one first, each with the day it is for, shut: the names are closed to this login }
  let D = null, readAt = 0;
  let at = '', src = 'plan', other = null, pasting = false; // the picked day, and the sites of its plan, or { name, rows } out of a sheet or pasted
  let from = '', given = new Map(), by = {}, open = '', all = false; // the company picked on top for the technicians ('' = any), who each site got, what was changed on a row, the row that is open, sites that need no CR shown too

  let late = '', lateAt = ''; // Delay Delivery, for every e-mail: 'next' = 8 in the morning, 'pick' = the day and time in lateAt, 'no' = none, '' = what fits the day (usual)

  async function read() { const d = await api('/api/admin/mail'), made = new Map(); for (const m of d.made) made.set(m.key, [...(made.get(m.key) || []), m]); D = { ...d, made }; readAt = Date.now(); }

  // ---------- the sites, and what goes in the e-mail of each ----------
  const col = (data, is) => { for (const [h, v] of Object.entries(data || {})) if (String(v ?? '').trim() && is(h)) return String(v).trim(); return ''; };
  // a sheet may name the person of each site itself
  const person = (data) => { const name = col(data, isNameHead), phone = phoneOf(col(data, isPhoneHead)).text; return name && phone ? { name, phone } : {}; };
  const rows = () => (src === 'other' ? other?.rows || [] : planRows());
  function planRows() {
    const seen = new Set(), d = x.day(); // the same site on two days is two e-mails: what is ticked or changed on one is not on the other
    return x.sites().filter((s) => { const k = x.jobKey(s); return !seen.has(k) && seen.add(k); })
      .map((s) => { const g = x.gate(s); return { id: d ? `${d}|${s.site_key}` : s.site_key, day: d || x.today(), site: s.site_id, kind: s.kind, sbc: s.supplier ? x.supName(s.supplier) : '', said: x.region(s), cr: g.cr === 'wait' && x.over(s) ? 'over' : g.cr, note: g.crText, ...person(s.data) }; });
  }
  const shown = () => rows().filter((r) => all || r.cr === 'wait' || src === 'other');
  const firmOf = (phone) => (phone && D.names.find((n) => phoneOf(n[1]).text === phoneOf(phone).text)?.[2]) || '';
  // The person: who was typed or picked on the row, else who the sheet says, else who came at random, else who was in its last e-mail, else who the e-mail loop has chosen for it. The company in the
  // e-mail (SBC) is the company of that person. Who does the site in the plan has no say in it: the CR is only a permit, for anybody on the list
  function val(r) {
    const e = by[r.id] || {}, kind = e.kind || (r.kind in WORKS ? r.kind : ''), key = `${kind || 'other'}:${r.site}`, day = x.day() || x.today(), was = (D.made.get(key) || []).find((y) => (r.day ? y.day === r.day : y.day >= day)), c = x.clear(key); // the CR is asked for again every day: only an e-mail for this day counts
    const reg = regionOf(r.site, r.said) || e.reg || '', k = caseOf(kind, reg);
    // an e-mail made before the CR was closed was for earlier work
    const made = was && !(c?.cr === 'closed' && c.cr_day && was.day <= c.cr_day) ? was : null;
    const hand = e.random ? null : e.name !== undefined ? e : r.name ? r : null, who = hand || given.get(r.id) || made || D.chosen?.[`${r.day || day}|${key}`] || {}, sbc = (e.sbc ?? (who.firm || who.sbc || firmOf(who.phone) || r.sbc || '')).trim();
    const cr = ((e.no || '').trim() || r.no || D.set.codes?.[k] || '').trim(), p = phoneOf(who.phone), name = (who.name || '').trim();
    const taken = p.text.split(' / ').flatMap((n) => D.held?.[n] || []).find(([k2]) => k2 !== key); // a TCR open on another site: nobody can be asked for twice before it is closed
    const ok = r.cr !== 'wait' || (src === 'other' && c?.cr === 'approved' && c.cr_day >= day); // it has its CR of this day already
    const lack = [!sbc && 'company', !cr && (!kind ? 'type of work' : kind === 'cband' && !reg ? 'region' : 'CR number'), !name && 'name', !p.text && 'phone', taken && FREE].filter(Boolean);
    return { r, key, kind, k, reg, made, taken, lack, badPhone: p.text && !p.ok, auto: !hand, shut: D.shut && !hand && !name, ok, on: e.on ?? (!made && !ok),
      site: r.site, cr, name, phone: p.text, sbc, region: (reg !== 'other' && REGION[reg]) || r.said || '', work: KIND_LABEL[kind] || '' };
  }
  // somebody at random for these sites: of the company picked on the row, else of the one on top, else of any company
  function give(V) {
    const ids = new Set(V.map(({ r }) => r.id)), now = shown().map(val).filter((v) => v.phone), its = (L) => L.map((v) => v.phone); // the people of the other rows stay theirs; the ones of these rows only when there are no others
    const got = deal(V.map(({ r }) => ({ id: r.id, from: by[r.id]?.from ?? from })), D.names, { used: D.used, busy: its(now.filter((v) => ids.has(v.r.id))), held: [...Object.keys(D.held || {}), ...its(now.filter((v) => !ids.has(v.r.id)))] });
    for (const { r } of V) if (got.has(r.id)) given.set(r.id, got.get(r.id)); else given.delete(r.id);
  }
  // for every site that has nobody yet; again = other people, except in the e-mails that were made
  const fill = (again) => give(shown().map(val).filter((v) => v.auto && (again ? v.on || !v.made : !v.name || (v.taken && !v.made))));
  const picked = () => shown().map(val).filter((v) => v.on); // the ticked ones
  // an e-mail that was made before stays out of the next download, so nobody is asked twice. The page says which ones, and one press takes them too
  const before = (V) => V.filter((v) => !v.on && v.made && !v.ok && !v.lack.length);
  const whole = () => { const V = shown().map(val), B = before(V); return V.filter((v) => B.includes(v) || (v.on && !v.lack.length)); };
  const change = (id, x2) => { by[id] = { ...by[id], ...x2 }; };
  // something else in an e-mail that was made: it is to be made again
  const edit = (id, x2) => change(id, { ...x2, ...(val(rowBy(id)).made ? { on: true } : {}) });
  // a company for one site: somebody of it goes in its e-mail
  function firmFor(id, firm) { edit(id, { from: firm, random: true, name: undefined, phone: undefined, sbc: undefined }); give([val(rowBy(id))]); }
  // other names, or another company, when every e-mail was made already: the person wants them made again, so they are ticked again
  function others() { const V = shown().map(val); if (!V.some((v) => v.on)) for (const v of before(V)) change(v.r.id, { on: true }); fill(true); draw(); }
  const mails = (n) => x.plural(n, 'e-mail');

  // ---------- when they leave ----------
  // What is for a day to come leaves at 8 in the morning of that day. What is for today leaves at 8 too, and at once when it is later than that
  const dayOf = () => x.day() || x.today(), toCome = () => dayOf() > cairoDay(), sameDay = (ms, n = 0) => new Date(ms).toDateString() === new Date(Date.now() + n * 864e5).toDateString();
  const eight = () => (toCome() ? morningOf(dayOf()) : nextMorning()), usual = () => (src === 'plan' && dayOf() && !toCome() && !sameDay(eight()) ? 'no' : 'next'), how = () => late || usual();
  const due = () => (how() === 'no' ? 0 : how() === 'next' ? eight() : new Date(lateAt).getTime()), dueSay = (d = due()) => `${dayText(d)}, ${timeText(d)}`; // 0 = no delay
  const lateBad = () => (how() === 'pick' && !(due() > Date.now()) ? (lateAt ? 'This time is over. Pick a later one' : 'Pick the day and the time') : '');
  const local = (ms) => new Date(ms - new Date(ms).getTimezoneOffset() * 60000).toISOString().slice(0, 16); // as a date box of the browser writes it
  const lateOpts = () => { const d = eight(), next = ['next', `${sameDay(d) ? 'Today ' : sameDay(d, 1) ? 'Tomorrow ' : ''}${timeText(d)} · ${dayText(d)}`], pick = ['pick', 'Another day and time…'], no = usual() === 'no' ? ['no', 'No delay: they go at once'] : ['no', 'No delay'];
    return (usual() === 'no' ? [no, next, pick] : [next, pick, no]).map(([k, l]) => `<option value="${k}" ${k === how() ? 'selected' : ''}>${l}</option>`).join(''); };
  const lateHtml = () => (lateBad() ? `<span class="flag">⚠ ${lateBad()}.</span>` : x.phone.matches ? (how() === 'no' ? 'What you download has no delay in it.' : `What you download leaves <b>${dueSay()}</b>, from Outlook on a computer. What you write in your mail app goes at once.`)
    : how() === 'no' ? 'Open each file and press Send: it goes at once.' : `Open each file and press Send: it waits in your Outbox and leaves <b>${dueSay()}</b>. Outlook must be open at that time.${asEml() ? ' <span class="flag">⚠ An .eml file may open without this time: look at Options, Delay Delivery.</span>' : ''}`);
  // these texts follow the clock: tomorrow becomes today, and a time that was picked passes
  function later() {
    const say = $('mails')?.querySelector('[data-late]'), box = $('mdue'); if (!say) return; const h = lateHtml(), o = lateOpts();
    $('mat').hidden = how() !== 'pick'; if (box.said !== o) { box.said = o; box.innerHTML = o; } if (say.dataset.v !== h) { say.dataset.v = h; say.innerHTML = h; }
  }
  setInterval(later, 20000);

  // ---------- drawing ----------
  const lackOf = (v) => (v.shut ? v.lack.filter((w) => !['company', 'name', 'phone'].includes(w)) : v.lack); // names that are closed are not missing
  const heldSay = (v) => `${esc(v.name || 'This person')} has a TCR open on ${esc(v.taken[1])}${v.taken[2] ? ` (${esc(v.taken[2])})` : ''}: choose somebody else`;
  const sumHtml = (v) => [v.cr ? `<span>CR <b class="num">${esc(v.cr)}</b></span>` : '', v.name ? `<span dir="auto">${esc(v.name)}</span>` : '', v.phone ? `<span class="num${v.badPhone ? ' flag' : ''}">${esc(v.phone)}${v.badPhone ? ' ⚠ check the number' : ''}</span>` : ''].filter(Boolean).join('<i>·</i>')
    + (lackOf(v).some((w) => w !== FREE) ? `<span class="flag">⚠ ${both(lackOf(v).filter((w) => w !== FREE))} missing${v.auto && !v.name && !v.shut && D.names.length ? ': nobody is free, everybody has a TCR open' : ''}</span>` : '') + (v.taken ? `<span class="flag">⚠ ${heldSay(v)}</span>` : '') + (v.shut ? '<small>🔒 name and phone: after the new password</small>' : '');
  const lineHtml = (v) => [`${v.work || 'Type?'}${v.kind === 'cband' ? ` · ${REGION[v.reg] || 'region?'}` : v.region ? ` · ${v.region}` : ''}`, src === 'plan' && v.r.sbc && `plan: ${v.r.sbc}`, v.r.note && `sheet: ${v.r.note}`, v.ok && ({ closed: 'CR closed', over: 'work finished' }[v.r.cr] || 'CR approved')].filter(Boolean).map(esc).join(' · ')
    + (v.made ? ` <span class="made">✓ e-mail made ${esc(when(v.made.at))}${v.made.who ? ` by ${esc(v.made.who)}` : ''}</span>` : '');
  // the company of the technician, which is the SBC of the e-mail. Another one brings somebody of it
  const firmsHtml = (v) => { const L = crews().map(([c]) => c), at = L.find((c) => sameFirm(c, v.sbc)); return `${at ? '' : `<option value="" selected>${esc(v.sbc) || 'Company'}</option>`}${L.map((c) => `<option value="${esc(c)}" ${c === at ? 'selected' : ''}>${esc(c)}</option>`).join('')}`; };
  const rowHtml = (r) => { const v = val(r), o = open === r.id, small = x.phone.matches;
    return `<div class="mrow${o ? ' open' : ''}" data-row="${esc(r.id)}"><label class="mtick"><input type="checkbox" data-on ${v.on ? 'checked' : ''} aria-label="Make the e-mail of ${esc(r.site)}"></label>
      <div class="mmain">${x.sidHtml(r.site)}<span class="msub" data-line>${lineHtml(v)}</span><span class="msum" data-sum>${sumHtml(v)}</span>${D.names.length ? `<select class="input mfirm" data-firm data-v="${esc(v.sbc)}" title="The technician is from this company" aria-label="Company of the technician for ${esc(r.site)}">${firmsHtml(v)}</select>` : ''}</div>
      <div class="mbtn"><button type="button" class="btn${small ? '' : ' ghost'}" data-see>${small ? 'See the e-mail' : 'See it'}</button><button type="button" class="btn ghost" data-open aria-expanded="${o}">${o ? 'Close' : 'Change'}</button>${small ? '' : `<button type="button" class="btn" data-one title="Download this e-mail" aria-label="Download the e-mail of ${esc(r.site)}">⇩</button>`}</div>${o ? editHtml(r, v) : ''}</div>`; };
  const editHtml = (r, v) => `<div class="medit"><div class="mtwo"><label>Type of work<select class="input" data-kind>${v.kind ? '' : '<option value="">Choose</option>'}${Object.entries(WORKS).map(([k, l]) => `<option value="${k}" ${k === v.kind ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      ${regionOf(r.site, r.said) ? '' : `<label>Region<select class="input" data-reg><option value="">Choose</option>${['cairo', 'delta', 'sinai'].map((k) => `<option value="${k}" ${k === v.reg ? 'selected' : ''}>${REGION[k]}</option>`).join('')}</select></label>`}
      <label>CR number<input class="input num" data-no inputmode="numeric" maxlength="20" value="${esc(v.cr)}"></label></div>
      <label class="lab">Another person for this site</label>
      <div class="mwho" data-of="${esc(v.sbc)}"><div class="mpick"><input class="input" data-name dir="auto" autocomplete="off" maxlength="80" placeholder="Name: search or type" value="${esc(v.name)}"><div class="mlist" hidden></div></div>
      <input class="input num" data-phone dir="ltr" inputmode="tel" maxlength="40" placeholder="Phone" value="${esc(v.phone)}">
      <input class="input" data-sbc list="mfirms" autocomplete="off" maxlength="80" placeholder="Company (SBC)" aria-label="Company (SBC)" value="${esc(v.sbc)}"></div></div>`;
  const firms = () => { const m = new Map(); for (const f of [...x.names().suppliers, ...D.names.map((n) => n[2])]) if (f && !m.has(firmKey(f))) m.set(firmKey(f), f); return [...m.values()].sort((a, b) => a.localeCompare(b)); };
  const crews = () => { if (D.crews) return D.crews; const m = {}; for (const [, p, c] of D.names) if (c && phoneOf(p).ok) m[c] = (m[c] || 0) + 1; return (D.crews = Object.entries(m).sort((a, b) => b[1] - a[1])); };
  // the three numbers: open on top until each one is written, then with the other things that are written once
  const codes = () => D.set.codes || {}, allCodes = () => CASES.every(([k]) => codes()[k]);
  const codesHtml = () => `<details class="card mset" id="mcodes" ${allCodes() ? '' : 'open'}><summary><span class="card-title">CR numbers</span><span class="card-sub">${allCodes() ? CASES.map(([k]) => esc(codes()[k])).join(' · ') : x.boss() ? '<span class="flag">⚠ write each one once: it goes in the e-mails by itself</span>' : 'the admin writes them'}</span></summary><div class="mgrid">${
    CASES.map(([k, l, sub]) => `<label><span>${l} <small>${sub}</small></span><input class="input num" data-code="${k}" inputmode="numeric" maxlength="20" placeholder="not written yet" value="${esc(codes()[k] || '')}" ${x.boss() ? '' : 'readonly'}><small class="flag" data-need="${k}"></small></label>`).join('')}</div></details>`;
  const barText = (V) => { const P = V.filter((v) => v.on), n = P.filter((v) => !v.lack.length).length, left = P.filter((v) => v.lack.length), bad = P.filter((v) => !v.lack.length && v.badPhone).length;
    const was = before(V), all = n + was.length, full = all > 1 && all === V.filter((v) => !v.ok).length ? 'all ' : '', one = was.length === 1, has = src === 'other' ? V.filter((v) => !v.on && v.ok).length : 0; // has: a sheet may hold sites that have their CR
    const why = [...new Set(left.flatMap((v) => v.lack.map((w) => (w === 'CR number' && v.k ? `the CR number of ${CASES.find(([k]) => k === v.k)[1]}` : `the ${w}`))))];
    const out = [P.length && was.length && `${was.length > 4 ? `${was.length} others` : both(was.map((v) => esc(v.site)))} ${one ? 'was' : 'were'} made before${inApp() ? '' : `, so ${one ? 'it is' : 'they are'} not in this download`}.`, has && `${x.plural(has, 'site')} ${has === 1 ? 'has its' : 'have their'} CR already.`].filter(Boolean);
    return { n, none: !P.length && !!was.length, more: !was.length ? '' : all === 1 ? '⇩ Download it again' : `⇩ Download ${full || 'the '}${all}${n ? '' : ' again'}`, html: (!P.length ? (was.length ? `<b class="made">✓</b> ${one ? 'The e-mail is' : `${full ? 'All ' : ''}${all} e-mails are`} made` : 'No site is ticked')
      : `<b class="num">${n}</b> ${n === 1 ? 'e-mail' : 'e-mails'} ready${left.length ? ` <span class="flag">${x.plural(left.length, 'site')} ${left.length === 1 ? 'waits' : 'wait'} for ${both(why)}</span>` : ''}${bad ? ` <span class="flag">${x.plural(bad, 'phone number')} to check</span>` : ''}`) + (out.length ? ` <small class="mwas"><span class="made">✓</span> ${out.join(' ')}</small>` : '') }; };
  const getText = (n) => (n > 1 ? `⇩ Download ${mails(n)}` : '⇩ Download the e-mail');
  // everything a person needs is here: how many are ready, the button, and where the names come from
  const topHtml = (V) => `<div class="card mtop"><div class="mgo"><div class="msay" data-bar>${barText(V).html}</div>${inApp() ? '' : '<button class="btn primary" data-get></button><button class="btn" data-getall hidden></button>'}</div>
      ${D.names.length || !inApp() ? `<div class="mfrom">${D.names.length ? `<label for="mfrom">Technicians from</label><select class="input" id="mfrom"><option value="">Any company</option>${crews().map(([c, n]) => `<option value="${esc(c)}" ${c === from ? 'selected' : ''}>${esc(c)} (${n})</option>`).join('')}</select><button class="btn" data-other>↻ Other names</button>` : ''}${
        inApp() ? '' : `<label for="mdue">Delay Delivery</label><select class="input" id="mdue">${lateOpts()}</select><input type="datetime-local" class="input" id="mat" aria-label="The day and time they leave" value="${esc(lateAt)}" min="${local(Date.now())}" ${how() === 'pick' ? '' : 'hidden'}>`}</div>` : ''}${inApp() ? '' : `<div class="mlate" data-late>${lateHtml()}</div>`}
      <div class="muted mtip">${x.phone.matches ? `Names are picked at random. Press "See the e-mail", then write it in your mail app and press Send. The table${inApp() ? ', the logo and Delay Delivery' : ' and the logo'} come out from a computer only.`
        : `Names are picked at random, nobody twice. The SBC in the e-mail is the technician's company, not the one in the plan. <button class="mlink" data-filekind>${asEml() ? 'Go back to Outlook files (.msg)' : 'The files do not open? Make .eml files'}</button>`}</div></div>`;
  // the names are closed to a login that still has the first password. One step opens them: in the middle of the page, and in Arabic too
  const shutHtml = () => `<div class="card mshut"><b dir="rtl">خطوة واحدة وأسامي الفنيين تفتح</b>
      <p dir="rtl">الأسامي موجودة كلها (${D.count})، بس مقفولة لأن باسورد دخولك على الموقع ده لسه 1234. اكتب باسورد جديد مرة واحدة، والأسامي والتليفونات هتنزل لوحدها، وتختار الشركة اللي تعجبك.</p>
      <div class="mset1"><input class="input" id="mpw" dir="ltr" autocomplete="new-password" autocapitalize="off" spellcheck="false" maxlength="60" placeholder="New password" aria-label="New password"><button class="btn primary" data-pw>افتح الأسامي</button></div>
      <small>The names are here, but closed while your password for this site is still 1234: they have people's phone numbers. Write a new one and they open.</small></div>`;
  const askPw = () => { toast('اكتب باسورد جديد في الخانة اللي فوق، والأسامي هتنزل لوحدها', true); $('mpw').scrollIntoView({ block: 'center', behavior: 'smooth' }); $('mpw').focus({ preventScroll: true }); };

  // a form being filled in, and what is open, stay as they are when the page is drawn again
  const held = (saved) => ['mcodes', 'mme', 'mset', 'mlist'].filter((id) => $(id)).map((id) => [id, $(id).open, id === saved ? [] : [...$(id).querySelectorAll('[data-f]')].filter((i) => i.value !== i.defaultValue).map((i) => [i.dataset.f, i.value])]);
  const planSay = () => { const n = dayOf() ? x.planName(dayOf()) : "today's plan"; return n[0].toUpperCase() + n.slice(1); };
  function draw(saved) {
    if (!D) { $('view').innerHTML = '<div class="card"><div class="muted">Loading…</div></div>'; return; }
    fill();
    const plan = planRows(), wait = plan.filter((r) => r.cr === 'wait').length, R = shown(), V = R.map(val), lost = V.filter((v) => !v.kind && !v.cr), top = scrollY, kept = held(saved);
    const chip = (k, l, n, on) => `<button class="chip ${on ? 'on' : ''}" data-src="${k}">${l}${n === '' ? '' : ` <span class="num">${n}</span>`}</button>`;
    $('view').innerHTML = `<div id="mails"><input type="file" id="mfile" accept="${SHEETS}" hidden><input type="file" id="mnames" accept="${SHEETS}" hidden><input type="file" id="mlogo" accept="image/png,image/jpeg,image/gif" hidden>
      ${addresses(D.set.to).list.length ? '' : `<div class="banner"><span>${x.boss() ? 'Write who the e-mails go to first.' : 'The admin has not written who the e-mails go to yet.'}</span>${x.boss() ? '<button class="btn" data-goset>Write it</button>' : ''}</div>`}
      ${D.shut ? shutHtml() : D.names.length ? '' : `<div class="banner"><span>There is no names list yet.${x.boss() ? ' Upload it once, and the names come by themselves.' : ' The admin uploads it.'}</span>${x.boss() ? '<button class="btn" data-newnames>⇪ Upload the list</button>' : ''}</div>`}
      ${allCodes() ? '' : codesHtml()}
      ${V.length ? topHtml(V) : ''}
      <div class="toolbar"><div class="chips" style="display:flex;gap:8px">${chip('plan', esc(planSay()), wait, src === 'plan' && !pasting)}${other ? chip('other', esc(other.name), other.rows.length, src === 'other' && !pasting) : ''}${chip('file', '⇪ Upload a sheet', '', false)}${chip('paste', 'Paste site codes', '', pasting)}</div></div>
      ${pasting ? `<div class="card"><textarea class="input" id="mpaste" rows="6" dir="auto" placeholder="Paste the site codes, or rows copied from Excel"></textarea><div class="sbtns"><button class="btn primary" data-readpaste>Read the sites</button><button class="btn ghost" data-src="${other ? 'other' : 'plan'}">Cancel</button></div></div>` : ''}
      ${lost.length ? `<div class="banner"><span>${lost.length === 1 ? `${esc(lost[0].site)}: what type of work is it?` : `${lost.length} sites have no type of work. What are they?`}</span>${Object.entries(WORKS).map(([k, l]) => `<button class="btn" data-allkind="${k}">${l}</button>`).join('')}</div>` : ''}
      ${R.length ? `<div class="card mco"><label class="check mhead"><input type="checkbox" data-every><b>${x.plural(R.length, 'site')}</b></label>${R.map(rowHtml).join('')}</div>`
        : pasting ? '' : `<div class="card"><div class="muted">${src === 'other' ? 'No sites here.' : plan.length ? 'No site here waits for a CR ✓' : `No sites in ${esc(dayOf() ? x.planName(dayOf()) : "today's plan")}. Upload a sheet or paste the codes.`}</div></div>`}
      ${src === 'plan' && plan.length > wait ? `<button class="btn ghost more" data-all>${all ? 'Hide the sites that need no CR now' : `Show ${x.plural(plan.length - wait, 'more site')}: CR approved, or work finished`}</button>` : ''}
      ${allCodes() ? codesHtml() : ''}${setHtml()}<datalist id="mfirms">${firms().map((f) => `<option value="${esc(f)}">`).join('')}</datalist></div>`;
    const el = $('mails');
    el.onclick = click; el.oninput = typed; el.onchange = changed; el.onkeydown = keys;
    el.addEventListener('focusin', (e) => { const t = e.target; if (!t.matches('[data-name]')) return; t.select(); names(t, true); if (x.phone.matches) setTimeout(() => document.activeElement === t && t.scrollIntoView({ block: 'start', behavior: 'smooth' }), 300); });
    el.addEventListener('focusout', (e) => { if (e.target.matches('[data-name]')) e.target.nextElementSibling.hidden = true; });
    el.addEventListener('mousedown', (e) => { if (e.target.closest('.mlist')) e.preventDefault(); }); // the box keeps the focus while a name is picked
    el.ondragover = (e) => e.preventDefault(); el.ondrop = (e) => { e.preventDefault(); if (e.dataTransfer.files[0]) fromFile(e.dataTransfer.files[0]); };
    for (const [id, was, F] of kept) if ($(id)) { $(id).open = was; for (const [f, v] of F) { const i = $(id).querySelector(`[data-f="${f}"]`); if (i) i.value = v; } }
    if (!allCodes()) $('mcodes').open = true; logoBox(); patch(); scrollTo(0, top);
  }
  // what changes while somebody types: only texts, so a button pressed right after typing is still the same button
  function patch() {
    const L = shown().map(val), V = new Map(L.map((v) => [v.r.id, v]));
    $('mails').querySelectorAll('[data-row]').forEach((el) => { const v = V.get(el.dataset.row); if (!v) return; el.querySelector('[data-sum]').innerHTML = sumHtml(v); el.querySelector('[data-line]').innerHTML = lineHtml(v); el.classList.toggle('lack', !!v.lack.length); el.querySelector('[data-on]').checked = v.on; const f = el.querySelector('[data-firm]'); if (f && f.dataset.v !== v.sbc) { f.dataset.v = v.sbc; f.innerHTML = firmsHtml(v); } });
    const every = $('mails').querySelector('[data-every]'); if (every) { every.checked = L.every((v) => v.on); every.indeterminate = !every.checked && L.some((v) => v.on); }
    $('mails').querySelectorAll('[data-need]').forEach((el) => { const n = L.filter((v) => v.on && v.k === el.dataset.need && !v.cr).length; el.textContent = n ? `⚠ needed for ${x.plural(n, 'site')}` : ''; });
    const b = barText(L), bar = $('mails').querySelector('[data-bar]'), get = $('mails').querySelector('[data-get]'), more = $('mails').querySelector('[data-getall]');
    if (bar) { bar.innerHTML = b.html; bar.closest('.mtop').hidden = D.shut && !b.n; } if (get) { get.textContent = getText(b.n); get.disabled = !b.n; get.hidden = b.none; more.textContent = b.more; more.hidden = !b.more; }
  }
  const rowEl = (id) => [...$('mails').querySelectorAll('[data-row]')].find((e) => e.dataset.row === id), rowBy = (id) => rows().find((r) => r.id === id);
  const redraw = (id) => { const el = rowEl(id), r = rowBy(id); if (el && r) { el.outerHTML = rowHtml(r); patch(); } };
  function toggle(id) { const was = open; open = was === id ? '' : id; if (was && was !== id) redraw(was); redraw(id); }

  // ---------- names ----------
  const wordsOf = (t) => plainHead(latinDigits(t)).split(' ').filter(Boolean);
  const match = (q) => { const W = wordsOf(q).map((w) => w.replace(/^0(?=1\d)/, '')); return ([n, p, c]) => { const t = `${plainHead(n)} ${p} ${plainHead(c)}`; return W.every((w) => t.includes(w)); }; };
  function names(input, whole) {
    const of = input.closest('.mwho').dataset.of, q = whole ? '' : input.value, ours = (n) => sameFirm(n[2], of), fit = match(q);
    const key = val(rowBy(rowOf(input))).key, busyAt = (n) => phoneOf(n[1]).text.split(' / ').flatMap((p) => D.held?.[p] || []).find(([k]) => k !== key), mine = D.names.filter((n) => ours(n) && fit(n)).sort((a, b) => !!busyAt(a) - !!busyAt(b)), rest = q.trim() ? D.names.filter((n) => !ours(n) && fit(n)) : [], A = [...mine, ...rest], L = A.slice(0, 80), el = input.nextElementSibling;
    el.innerHTML = L.map((n) => `<button type="button" dir="auto" data-pick="${D.names.indexOf(n)}" ${busyAt(n) ? 'class="off"' : ''}><b>${esc(n[0])}</b><span class="num" dir="ltr">${esc(n[1])}${phoneOf(n[1]).ok ? '' : ' ⚠'}${ours(n) ? '' : ` · ${esc(n[2])}`}${busyAt(n) ? ` · open on ${esc(busyAt(n)[1])}` : ''}</span></button>`).join('') + (A.length > 80 ? `<div class="muted">${A.length - 80} more: type some letters</div>` : '')
      || `<div class="muted">${D.shut ? 'The names open with a new password, on top of the page. Or type the name here.' : !D.names.length ? 'There is no names list yet: type the name.' : q.trim() ? 'Not in the list: the name goes as you typed it.' : `${esc(of || 'This company')} is not in the names list. Type some letters to search everybody, or write the name.`}</div>`;
    el.hidden = false; el.scrollTop = 0;
  }
  // auto = the phone came out of the list with its name: another name must not keep it
  const getWho = (id) => { const e = by[id] || {}, v = val(rowBy(id)); return e.name !== undefined ? e : { name: v.name, phone: v.phone, auto: true }; };
  function pick(btn) {
    const box = btn.closest('.mwho'), [name, phone, firm] = D.names[btn.dataset.pick], input = box.querySelector('[data-name]');
    input.value = name; box.querySelector('[data-phone]').value = phone; box.querySelector('[data-sbc]').value = box.dataset.of = firm; edit(rowOf(box), { name, phone, sbc: firm, auto: true, random: false }); input.nextElementSibling.hidden = true; input.blur(); patch();
  }
  function keys(e) {
    const t = e.target; if (e.key === 'Enter' && t.id === 'mpw') setPassword($('mails').querySelector('[data-pw]')); if (!t.matches('[data-name]')) return;
    const el = t.nextElementSibling, L = [...el.querySelectorAll('[data-pick]')], i = L.findIndex((b) => b.classList.contains('at'));
    if (e.key === 'Escape') { el.hidden = true; } else if (e.key === 'Enter' && !el.hidden && L.length) { e.preventDefault(); if (i >= 0 || t.value.trim()) pick(L[Math.max(i, 0)]); }
    else if (['ArrowDown', 'ArrowUp'].includes(e.key) && L.length) { e.preventDefault(); const j = (i + (e.key === 'ArrowDown' ? 1 : -1) + L.length) % L.length; L[i]?.classList.remove('at'); L[j].classList.add('at'); L[j].scrollIntoView({ block: 'nearest' }); }
  }

  // ---------- typing and pressing ----------
  const rowOf = (t) => t.closest('[data-row]')?.dataset.row;
  function typed(e) {
    const t = e.target, box = t.closest('.mwho'), id = rowOf(t);
    if (box && t.matches('[data-name]')) {
      const was = getWho(id), name = t.value, exact = D.names.filter((n) => plainHead(n[0]) === plainHead(name)), hit = exact.find((n) => sameFirm(n[2], box.dataset.of)) || (exact.length === 1 ? exact[0] : null), ph = box.querySelector('[data-phone]'), co = box.querySelector('[data-sbc]');
      const phone = hit ? hit[1] : was.auto ? '' : ph.value; ph.value = phone; if (hit) co.value = box.dataset.of = hit[2]; edit(id, { name, phone, sbc: co.value, auto: !!hit || (was.auto && !phone), random: false }); names(t); patch();
    } else if (box && t.matches('[data-phone]')) { edit(id, { name: box.querySelector('[data-name]').value, phone: latinDigits(t.value), sbc: box.querySelector('[data-sbc]').value, auto: false, random: false }); patch(); }
    else if (t.dataset.code) { D.set.codes = { ...D.set.codes, [t.dataset.code]: latinDigits(t.value).trim() }; patch(); }
    else if (t.id === 'mat') { lateAt = t.value; later(); }
    else if (t.matches('[data-no]')) { edit(id, { no: latinDigits(t.value) }); patch(); }
    else if (t.matches('[data-sbc]')) { edit(id, { sbc: t.value }); box.dataset.of = t.value; patch(); }
  }
  async function changed(e) {
    const t = e.target, id = rowOf(t);
    if (t.id === 'mfile' || t.id === 'mnames' || t.id === 'mlogo') { const f = t.files[0]; t.value = ''; if (f) await ({ mfile: fromFile, mnames: newNames, mlogo: newLogo })[t.id](f); }
    else if (t.id === 'mfrom') { from = t.value; for (const e2 of Object.values(by)) delete e2.from; others(); } // for all of them, whatever was picked on a row before
    else if (t.id === 'mdue') {
      late = t.value; $('mat').min = local(Date.now()); if (lateBad()) $('mat').value = lateAt = local(eight()); later();
      if (late === 'pick') { $('mat').focus(); try { $('mat').showPicker(); } catch { /* this browser opens it with a press */ } }
    }
    else if (t.matches('[data-firm]')) { firmFor(id, t.value); if (open === id) redraw(id); else patch(); }
    else if (t.matches('[data-on]')) { change(id, { on: t.checked }); patch(); }
    else if (t.matches('[data-every]')) { for (const r of shown()) change(r.id, { on: t.checked }); patch(); }
    else if (t.matches('[data-sbc]')) { const firm = crews().find(([c]) => sameFirm(c, t.value))?.[0]; if (firm && val(rowBy(id)).auto) { firmFor(id, firm); redraw(id); } } // nobody was typed: somebody of that company
    else if (t.matches('[data-kind]')) { edit(id, { kind: t.value }); delete by[id].no; redraw(id); }
    else if (t.matches('[data-reg]')) { edit(id, { reg: t.value }); redraw(id); }
    else if (t.dataset.code) { t.value = latinDigits(t.value).trim(); const ok = await save({ set: { codes: { [t.dataset.code]: t.value } } }, 'CR number saved ✓'); if (!ok) { await read(); draw(); } }
  }
  async function setPassword(b) {
    const t = latinDigits($('mpw').value).trim(); if (!t) return $('mpw').focus();
    if (t.length < 4 || t === '1234') return toast(t === '1234' ? 'اختار باسورد غير 1234 · Pick another one than 1234' : 'الباسورد 4 حروف أو أرقام على الأقل · At least 4 characters', true);
    b.disabled = true; try { await x.newPassword('1234', t); await read(); draw(); toast(`الأسامي اتفتحت ✓ باسوردك من دلوقتي: ${t}`); } catch (e) { toast(e.message, true); if (b.isConnected) b.disabled = false; }
  }
  async function save(body, said) { try { await api('/api/admin/mail', { method: 'POST', body }); if (said) toast(said); return true; } catch (e) { toast(e.message, true); return false; } }
  const reveal = (id) => { const d = $(id); d.open = true; d.scrollIntoView({ block: 'start', behavior: 'smooth' }); };
  // the e-mail is only made when everything is in it: what is missing opens
  function complete(v) {
    if (!addresses(D.set.to).list.length) { toast(x.boss() ? 'Write who the e-mails go to first' : 'The admin has not written who the e-mails go to yet', true); if (x.boss()) reveal('mset'); return false; }
    if (!v.lack.length) return true; if (v.shut) { askPw(); return false; }
    toast(v.taken ? `${v.site}: ${v.name || 'this person'} has a TCR open on ${v.taken[1]}. Choose somebody else` : `${v.site}: ${both(v.lack)} missing`, true); if (open !== v.r.id) toggle(v.r.id);
    rowEl(v.r.id)?.scrollIntoView({ block: 'center', behavior: 'smooth' }); return false;
  }
  async function click(e) {
    const b = e.target.closest('button, a'); if (!b) return; const d = b.dataset, id = rowOf(b);
    if ('open' in d) toggle(id);
    else if ('see' in d) { const r = rowBy(id); if (!r) return draw(); const v = val(r); if (complete(v)) see(v); }
    else if ('one' in d) { const v = val(rowBy(id)); if (complete(v)) await download([v]).catch((err) => toast(err.message, true)); }
    else if ('pick' in d) pick(b);
    else if ('other' in d) { others(); toast('Other names ✓'); }
    else if ('filekind' in d) { try { localStorage.setItem(FILE, asEml() ? 'msg' : 'eml'); } catch { /* this browser keeps nothing */ } draw(); toast(asEml() ? 'The next files are .eml' : 'The next files are Outlook files (.msg)'); }
    else if ('get' in d || 'getall' in d) { b.disabled = true; try { await download('get' in d ? picked().filter((v) => !v.lack.length) : whole()); } catch (err) { toast(err.message, true); } if (b.isConnected) { b.disabled = false; patch(); } }
    else if (d.src === 'file') $('mfile').click();
    else if (d.src === 'paste') { pasting = true; draw(); $('mpaste').focus(); }
    else if (d.src) { src = d.src; pasting = false; open = ''; x.nav(); draw(); }
    else if ('readpaste' in d) take(readList(window.XLSX, $('mpaste').value, x.names()), 'Pasted');
    else if ('allkind' in d) { for (const v of shown().map(val)) if (!v.kind && !v.cr) change(v.r.id, { kind: d.allkind }); draw(); }
    else if ('all' in d) { all = !all; draw(); }
    else if ('goset' in d) reveal('mset');
    else if ('pw' in d) setPassword(b);
    else if ('saveset' in d) saveSet(b);
    else if ('saveme' in d) saveMe(b);
    else if ('newlogo' in d) $('mlogo').click();
    else if ('nologo' in d) { D.set.logo = ''; logoBox(); }
    else if ('newnames' in d) $('mnames').click();
  }

  // ---------- sites out of a sheet or pasted ----------
  async function fromFile(f) {
    try { const p = parseWorkbook(window.XLSX, await f.arrayBuffer(), x.names()); take(p.tabs.filter((t) => t.use).flatMap((t) => t.sites.map((s) => ({ ...s, kind: t.kind }))), f.name); }
    catch (e) { toast(/password|encrypt/i.test(e.message) ? 'This file is locked with a password. Save it without one and choose it again' : 'Could not read this file: ' + e.message, true); }
  }
  function take(list, name) {
    if (!list.length) return toast('No site was found. A site is a code like LCAIE20001', true);
    const known = x.known(), seen = new Set();
    const L = list.map((s, i) => {
      // what is not written is taken from what we know of the site, when there is one answer
      const J = (known.get(s.siteId) || []).filter((j) => !(s.kind in WORKS) || j.kind === s.kind), j = J.length === 1 ? J[0] : null, cr = Object.entries(s.data || {}).find(([h, v]) => headRank('cr', h) >= 0 && String(v).trim())?.[1] || '', no = /^(?:cr|tcr)?[\s:#-]*(\d{4,12})$/i.exec(String(cr).trim())?.[1] || '';
      return { id: `o${i}:${s.siteId}`, site: s.siteId, kind: s.kind in WORKS ? s.kind : j?.kind || '', sbc: s.supplier || (j?.supplier ? x.supName(j.supplier) : ''), said: field(s.data, 'region') || (j ? x.region(j) : ''), cr: 'wait', note: no ? '' : cr, no, ...person(s.data) };
    }).filter((r) => { const k = `${r.kind}|${r.site}|${r.phone || ''}`; return !seen.has(k) && seen.add(k); });
    for (const k of Object.keys(by)) if (/^o\d+:/.test(k)) delete by[k];
    from = ''; given = new Map(); other = { name, rows: L }; src = 'other'; pasting = false; open = ''; x.nav(); draw(); toast(`${x.plural(L.length, 'site')} read ✓`);
  }

  // ---------- the e-mails ----------
  const logo = () => D.set.logo || '', asEml = () => { try { return localStorage.getItem(FILE) === 'eml'; } catch { return false; } };
  function keep(name, data, type) { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([data], { type })); a.download = name; document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 60000); }
  const fileName = (v, twice) => `Open TCR - ${v.site}${twice ? ` ${v.work || v.sbc}` : ''}`.replace(/[\\/:*?"<>|\s]+/g, ' ').trim();
  async function download(L) {
    if (!L.length || !complete(L[0])) return; if (lateBad()) { toast(lateBad(), true); $('mat').scrollIntoView({ block: 'center', behavior: 'smooth' }); $('mat').focus({ preventScroll: true }); return; }
    const at = due(), goes = at ? `${L.length > 1 ? '. They leave' : '. It leaves'} ${dueSay(at)}` : ''; const said = await noted(L, at); if (!said) return; const used = new Map(), kind = asEml() ? '.eml' : '.msg', files = L.map((v) => { let n = fileName(v, L.some((w) => w !== v && w.site === v.site)); const k = (used.get(n) || 0) + 1; used.set(n, k); if (k > 1) n += ` (${k})`; return [n + kind, (kind === '.eml' ? mailFile : msgFile)(v, D.set, D.me, { due: at })]; });
    if (files.length === 1) keep(files[0][0], files[0][1], kind === '.eml' ? 'message/rfc822' : 'application/vnd.ms-outlook');
    else { const z = new window.JSZip(); for (const [n, t] of files) z.file(n, t); const d = toCome() ? dayOf() : cairoDay(); keep(`CR e-mails ${d.slice(8)}-${d.slice(5, 7)}.zip`, await z.generateAsync({ type: 'blob', compression: 'DEFLATE' }), 'application/zip'); }
    toast((files.length === 1 ? 'Open the file: Outlook shows the e-mail, press Send' : `${files.length} e-mails in one ZIP ✓ Open each one and press Send`) + goes + said[1]); if ($('mails')) draw();
  }
  // a record of what was made, so nobody asks for the same site twice, or for a person who has a TCR open. False: it is not to be made
  async function noted(L, at = 0) { // at: when they leave, 0 = at once
    try {
      const items = L.map((v) => ({ key: v.key, site: v.site, sbc: v.sbc, cr: v.cr, name: v.name, phone: v.phone, day: v.r.day || x.day() || cairoDay(at || Date.now()) })), r = await api('/api/admin/mails', { method: 'POST', body: { items } });
      for (const [i, v] of L.entries()) { const m = { ...items[i], at: r.at, who: r.who, day: items[i].day }; D.made.set(v.key, [m, ...(D.made.get(v.key) || [])]); D.used[v.phone] = cairoDay(r.at); for (const n of v.phone.split(' / ')) ((D.held ||= {})[n] ||= []).push([v.key, v.site, r.who]); if (by[v.r.id]) delete by[v.r.id].on; }
      if (r.loop?.length) return [true, ` · ${x.plural(r.loop.length, 'site')} added to Excel for ${[...new Set(r.loop.map((y) => y.day))].map((d) => (d === cairoDay() ? 'today' : dayText(Date.parse(d)))).join(', ')}${r.loop.some((y) => y.ask) ? '. Choose Normal or Sharing on the E-mail loop page' : ''}`];
    } catch (e) {
      if (e.status === 409) { await read().catch(() => {}); if ($('mails')) draw(); toast(e.message, true); return false; } // somebody of the team took this person a moment ago: other names are in now, and nothing was made
      toast(`The e-mail is made, but it could not be noted here: ${e.message}`, true);
    }
    return [true, ''];
  }
  // the e-mail with its table on the clipboard; a new e-mail opens with the addresses and the subject, and Ctrl+V puts it in
  async function copy(v) {
    const html = mailHtml(v, D.set, D.me, { bare: true }), text = mailText(v, D.set);
    try { await navigator.clipboard.write([new ClipboardItem({ 'text/html': new Blob([html], { type: 'text/html' }), 'text/plain': new Blob([text], { type: 'text/plain' }) })]); }
    catch { // older browsers
      const el = document.createElement('div'); el.innerHTML = html; el.style.cssText = 'position:fixed;left:-9999px;background:#fff'; document.body.appendChild(el);
      const r = document.createRange(); r.selectNodeContents(el); const s = getSelection(); s.removeAllRanges(); s.addRange(r); const ok = document.execCommand('copy'); s.removeAllRanges(); el.remove(); if (!ok) throw new Error('Could not copy the e-mail');
    }
  }
  function see(v) {
    const small = x.phone.matches, A = (t) => esc(addresses(t).list.map((p) => p.name || p.mail).join('; ')) || '-', full = (t) => esc(addresses(t).list.map((p) => p.mail).join('; '));
    $('drawer').innerHTML = `<div class="dh" style="display:flex;align-items:center;gap:10px"><h2 style="margin:0;flex:1;font-size:22px">${x.sidHtml(v.site)}</h2><button class="btn ghost" id="dx" aria-label="Close">✕</button></div>
      <div class="fields"><div><span>To</span><b title="${full(D.set.to)}">${A(D.set.to)}</b></div><div><span>Cc</span><b title="${full(D.me.cc || D.set.cc)}">${A(D.me.cc || D.set.cc)}</b></div><div><span>Subject</span><b>${esc(subjectOf(v, D.set))}</b></div>${small ? '' : `<div><span>Delay Delivery</span><b>${lateBad() ? `<span class="flag">⚠ ${lateBad()}</span>` : how() === 'no' ? 'No delay' : dueSay()}</b></div>`}</div>
      <div class="mshow"><iframe sandbox="allow-same-origin" title="The e-mail"></iframe></div>${v.badPhone ? '<div class="flag" style="margin-top:10px">⚠ This phone number is not complete. Check it before you send.</div>' : ''}
      ${D.me.name && D.me.phone ? '' : '<div class="flag" style="margin-top:10px">Your name or phone is missing in the signature: write them once in "My signature" at the end of the page.</div>'}
      <div class="sbtns">${small ? `<a class="btn primary" id="mgo" href="${esc(mailLink(v, D.set, D.me))}">✉ Write it in my mail app</a>` : ''}${inApp() ? '' : `<button class="btn ${small ? '' : 'primary'}" id="mdl">⇩ ${small ? 'Download the file' : 'Open in Outlook'}</button>`}${small ? '' : '<button class="btn" id="mcp">Copy it instead</button>'}</div>
      <div class="muted" style="font-size:12.5px;margin-top:12px;line-height:1.6">${small ? 'A mail app on the phone takes the text only, without the table and the logo.' : '<b>Open in Outlook</b> downloads the e-mail: open the file and press Send.<br><b>Copy it instead</b> if the file does not open ready to send: a new e-mail opens with the addresses and the subject, press Ctrl+V in it.' + (how() === 'no' ? '' : ' Delay Delivery is not in that one: set it yourself.')}</div>`;
    const f = $('drawer').querySelector('iframe'); f.srcdoc = preview(v, D.set, D.me);
    f.onload = () => { const k = Math.min(1, f.parentElement.clientWidth / 640), h = f.contentDocument.documentElement.scrollHeight; f.style.cssText = `width:640px;height:${h}px;transform:scale(${k})`; f.parentElement.style.height = `${Math.ceil(h * k)}px`; };
    $('drawer').scrollTop = 0; x.openOver($('drawer')); $('dx').onclick = x.closeOver;
    const done = async () => { await noted([v]); if ($('mails')) draw(); };
    if ($('mgo')) $('mgo').onclick = () => { done(); };
    if ($('mdl')) $('mdl').onclick = () => download([v]).catch((e) => toast(e.message, true));
    if ($('mcp')) $('mcp').onclick = async () => { try { if (!(await noted([v], due()))) return; await copy(v); toast('Copied ✓ Press Ctrl+V in the new e-mail'); location.href = mailLink(v, D.set, D.me, { text: false, sep: ';' }); if ($('mails')) draw(); } catch (e) { toast(e.message, true); } };
  }

  // ---------- what is the same in every e-mail, my signature, the names list ----------
  function setHtml() {
    const s = D.set, me = D.me, box = (k, l, v, rows = 0, tip = '') => `<label class="lab">${l}${tip ? ` <small>${tip}</small>` : ''}${rows ? `<textarea class="input" data-f="${k}" rows="${rows}" dir="auto">${esc(v)}</textarea>` : `<input class="input" data-f="${k}" dir="auto" value="${esc(v)}">`}</label>`;
    const co = {}; for (const [, , c] of D.names) co[c || '-'] = (co[c || '-'] || 0) + 1; const bad = D.names.filter(([, p]) => !phoneOf(p).ok);
    return `<details class="card mset" id="mme"><summary><span class="card-title">My signature</span><span class="card-sub">${me.name && me.phone ? `${esc(me.name)} · ${esc(me.phone)}` : '<span class="flag">⚠ write your name and phone once</span>'}</span></summary>
        <div class="mtwo">${box('name', 'My name', me.name)}${box('phone', 'My phone', me.phone)}</div>${box('cc', 'My own Cc', me.cc, 2, 'leave it empty to use the shared Cc')}<div class="sbtns"><button class="btn primary" data-saveme>Save my signature</button></div></details>
      ${x.boss() ? `<details class="card mset" id="mset"><summary><span class="card-title">What the e-mail says</span><span class="card-sub">To, Cc, subject, text, company</span></summary>
        ${box('to', 'To', s.to || '', 3, 'copy the addresses from Outlook as they are')}${box('ccAll', 'Cc', s.cc || '', 3)}${box('subject', 'Subject', s.subject || SUBJECT)}${box('text', 'Text', s.text || TEXT, 4, 'the table comes under it · {site} is the site code · ==between these== is yellow')}
        <div class="mtwo">${box('company', 'Company', s.company || '')}${box('website', 'Website', s.website || '')}</div>${box('address', 'Address', s.address || '')}
        <div class="mlogo" id="mlogoBox"></div>
        <div class="sbtns"><button class="btn primary" data-saveset>Save</button></div></details>` : ''}
      <details class="card mset" id="mlist"><summary><span class="card-title">Names list</span><span class="card-sub">${D.names.length ? `${x.plural(D.names.length, 'name')}${D.namesAt ? ` · ${esc(when(D.namesAt))}` : ''}` : D.shut ? 'closed: your password is still 1234' : 'no list yet'}</span></summary>
        ${D.names.length ? `<div class="mfirms">${Object.entries(co).sort((a, b) => b[1] - a[1]).map(([c, n]) => `<span class="pill" style="--c:var(--ink2)">${esc(c)} <b class="num">${n}</b></span>`).join('')}</div>` : ''}
        ${bad.length ? `<div class="flag" style="margin-top:10px">⚠ ${bad.length === 1 ? 'One phone number is' : `${bad.length} phone numbers are`} not right in the sheet:</div>${bad.map(([n, p, c]) => `<div class="mbad"><span dir="auto">${esc(n)}</span> · ${esc(c)} · <span class="num">${esc(p)}</span></div>`).join('')}` : ''}
        ${x.boss() && !D.shut ? `<div class="sbtns"><button class="btn" data-newnames>⇪ ${D.names.length ? 'Upload a newer list' : 'Upload the list'}</button></div><div class="muted" style="font-size:12.5px;margin-top:10px">Any sheet with Name, Mobile and Company columns. Only these three are read: national ID numbers never leave your computer.</div>` : ''}</details>`;
  }
  const fieldsIn = (id) => Object.fromEntries([...$(id).querySelectorAll('[data-f]')].map((i) => [i.dataset.f, i.value]));
  const again = async (id) => { const d = D.set.logo; await read(); if (id !== 'mset') D.set.logo = d; draw(id); };
  async function saveSet(b) {
    const f = fieldsIn('mset'); b.disabled = true;
    const body = { set: { to: f.to, cc: f.ccAll, subject: f.subject, text: f.text, company: f.company, website: f.website, address: f.address, logo: logo() } };
    if (await save(body, 'Saved ✓ It is used from the next e-mail')) await again('mset'); else b.disabled = false;
  }
  async function saveMe(b) { const f = fieldsIn('mme'); b.disabled = true; if (await save({ me: { ...f, phone: latinDigits(f.phone) } }, 'Your signature is saved ✓')) await again('mme'); else b.disabled = false; }
  async function newNames(f) {
    try {
      const L = readNames(window.XLSX, await f.arrayBuffer()); if (!L.length) throw new Error('No names were found in this file');
      if (D.names.length && !confirm(`Replace the ${D.names.length} names with the ${L.length} in this file?`)) return;
      if (await save({ names: L }, `${L.length} names saved ✓`)) {
        await read(); const has = (firm) => crews().some(([c]) => sameFirm(c, firm)); // nobody of the older list stays in an e-mail that was not made yet
        given = new Map(); if (!has(from)) from = ''; for (const e of Object.values(by)) if (!has(e.from)) delete e.from; draw(); reveal('mlist');
      }
    } catch (e) { toast(e.message, true); }
  }
  function logoBox() { const el = $('mlogoBox'); if (el) el.innerHTML = `${logo() ? `<img src="${esc(logo())}" alt="Logo">` : '<span class="muted">No logo</span>'}<button type="button" class="btn ghost" data-newlogo>${logo() ? 'Another logo' : 'Add a logo'}</button>${logo() ? '<button type="button" class="btn ghost" data-nologo>Remove it</button>' : ''}`; }
  async function newLogo(f) { // small enough to go inside every e-mail
    const src2 = URL.createObjectURL(f), img = new Image(); img.src = src2;
    try {
      await img.decode(); const k = Math.min(1, 240 / Math.max(img.naturalWidth, img.naturalHeight)), c = document.createElement('canvas'); c.width = Math.round(img.naturalWidth * k); c.height = Math.round(img.naturalHeight * k);
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height); D.set.logo = c.toDataURL('image/png'); logoBox(); toast('Press Save to keep the new logo');
    } catch { toast('This file is not a picture', true); } finally { URL.revokeObjectURL(src2); }
  }

  return {
    usesPlan: () => src === 'plan',
    // read again when the page is opened after a while; not under somebody who has started to type
    view() { if (x.day() !== at) { at = x.day(); src = 'plan'; pasting = all = false; open = late = ''; } draw(); if (!D || D.shut || Date.now() - readAt > 60000) read().then(() => { if (x.here() && !$('mails')?.contains(document.activeElement)) draw(); }).catch((e) => toast(e.message, true)); },
  };
}

export const MAIL_CSS = `
.mtop, .mco { margin-bottom: 14px; } #mails .flag { font-size: 12.5px; } #mails small { font-weight: 400; font-size: 12px; color: var(--ink2); } #mails small.flag { color: var(--warn); font-weight: 600; min-height: 15px; } #mails .made { color: var(--good); display: inline-block; }
.mgo { display: flex; align-items: center; justify-content: space-between; gap: 14px 20px; flex-wrap: wrap; } .msay { font-size: 17px; font-weight: 600; flex: 1 1 260px; line-height: 1.5; } .msay b { font-size: 30px; line-height: 1; } .msay .flag { display: block; font-weight: 500; } .mgo .btn { min-height: 52px; padding: 0 22px; font-size: 15px; } .mgo .btn.primary { padding: 0 26px; font-size: 16px; } .mgo .btn[hidden] { display: none; } #mails .mwas { display: block; font-size: 13.5px; line-height: 1.6; margin-top: 4px; }
.mfrom { display: grid; grid-template-columns: max-content minmax(0, 310px) max-content; align-items: center; gap: 10px 14px; margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--grid); } .mfrom label { font-size: 13.5px; color: var(--ink2); } .mfrom .input { min-width: 0; padding: 9px 12px; } .mfrom .input[hidden] { display: none; } .mfrom .btn { justify-self: start; } .mlate { font-size: 13.5px; line-height: 1.6; margin-top: 10px; }
.mtip { font-size: 12.5px; line-height: 1.6; margin-top: 12px; } .mlink { padding: 0; border: 0; background: none; color: var(--main-l); text-decoration: underline; cursor: pointer; font-size: inherit; } .light .mlink, [data-theme="light"] .mlink { color: var(--main); }
.mgrid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin-top: 12px; } .mgrid label { display: grid; gap: 6px; font-size: 13.5px; font-weight: 600; align-content: start; } .mgrid .input { font-size: 16px; } .mgrid .input[readonly] { opacity: .75; } #mcodes:first-child { margin: 0 0 14px; }
.check.mhead { display: flex; align-items: center; gap: 12px; margin: 0; padding: 2px 0 10px; font-size: 14.5px; cursor: pointer; } .mhead input { width: 20px; height: 20px; margin: 0; }
.mwho { display: grid; grid-template-columns: minmax(0, 1.7fr) minmax(0, 1fr) minmax(0, 1fr); gap: 8px; max-width: 760px; min-width: 0; margin-top: 5px; } .mwho .input { padding: 9px 12px; } .mpick { position: relative; min-width: 0; } .mpick .input { scroll-margin-top: 16px; }
.mlist { position: absolute; z-index: 20; top: calc(100% + 5px); left: 0; right: 0; min-width: 260px; max-height: 292px; overflow-y: auto; overscroll-behavior: contain; padding: 6px; border-radius: 13px; background: var(--card); border: 1px solid var(--edge-a); box-shadow: var(--shadow); font-size: 13px; text-align: start; } .mlist .muted { padding: 8px 10px; line-height: 1.5; }
.mlist button { display: grid; gap: 1px; justify-items: start; width: 100%; min-height: 46px; align-content: center; padding: 6px 10px; border: 0; border-radius: 9px; background: none; cursor: pointer; text-align: start; } .mlist button span { color: var(--ink2); font-size: 12.5px; } .mlist button:hover, .mlist button.at { background: var(--surface); } .mlist button.off b { font-weight: 400; color: var(--ink2); } .mlist button.off span { color: var(--warn); }
.mrow { display: grid; grid-template-columns: 30px minmax(0, 1fr) auto; gap: 4px 8px; align-items: center; padding: 9px 0; border-top: 1px solid var(--grid); } .mtick { display: grid; min-height: 44px; align-items: center; cursor: pointer; } .mtick input { width: 20px; height: 20px; margin: 0; }
.mmain { display: grid; grid-template-columns: minmax(170px, .75fr) minmax(0, 1.25fr) auto; gap: 2px 14px; align-items: center; min-height: 44px; min-width: 0; } .mmain .sid { font-size: 15.5px; align-self: end; } .msub { grid-row: 2; align-self: start; font-size: 12.5px; color: var(--ink2); }
.msum { grid-column: 2; grid-row: 1 / 3; font-size: 13.5px; display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; } .msum i { color: var(--ink2); font-style: normal; } .mfirm { grid-column: 3; grid-row: 1 / 3; width: 128px; min-height: 40px; padding: 7px 10px; font-size: 13.5px; text-overflow: ellipsis; } .mrow.lack .msum .flag { font-size: 13px; }
.mset1 { display: flex; gap: 8px; flex: 0 1 400px; min-width: 0; } .mset1 .input { flex: 1; min-width: 0; padding: 9px 12px; }
.mshut { display: grid; justify-items: center; gap: 12px; text-align: center; padding: 28px 18px 24px; margin-bottom: 14px; border-color: color-mix(in srgb, var(--warn) 60%, transparent); } .mshut b { font-size: 21px; } .mshut p { margin: 0; max-width: 560px; font-size: 15px; line-height: 1.8; } .mshut .mset1 { flex: none; width: 100%; max-width: 470px; } .mshut .input { font-size: 16px; } #mails .mshut small { max-width: 560px; line-height: 1.6; } .mtop[hidden] { display: none; }
.mbtn { display: flex; gap: 8px; } .medit { grid-column: 1 / -1; padding: 12px 14px 14px; margin: 4px 0 6px; border-radius: 14px; background: var(--card2); border: 1px solid var(--grid); }
.mtwo { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 14px; } .medit .mtwo { grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); } .mtwo label, .lab { display: grid; gap: 5px; font-size: 12.5px; color: var(--ink2); margin-top: 10px; align-content: start; } .mtwo label { margin-top: 0; } .mset .mtwo { margin-top: 10px; } .mtwo .input, .lab .input { color: var(--ink); font-size: 14px; }
.mset { margin-top: 14px; } .mset summary { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 30px; cursor: pointer; list-style: none; } .mset summary::-webkit-details-marker { display: none; } .mset summary .card-title::after { content: " ▾"; } .mset[open] summary .card-title::after { content: " ▴"; } .mset textarea { resize: vertical; line-height: 1.5; }
.mlogo { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-top: 12px; } .mlogo img { width: 66px; padding: 5px; border-radius: 10px; background: #fff; } .mfirms { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 12px; } .mbad { font-size: 13px; margin-top: 5px; }
.mshow { background: #fff; border-radius: 12px; overflow: hidden; margin-top: 12px; min-height: 120px; } .mshow iframe { display: block; border: 0; width: 640px; transform-origin: 0 0; } #mails .more { white-space: normal; line-height: 1.4; } #mails .chip { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
@media (max-width: 1180px) { .mmain { grid-template-columns: minmax(150px, .75fr) minmax(0, 1.25fr); } .mfirm { grid-column: 2; grid-row: 3; } }
@media (max-width: 860px) {
  .mfirm { grid-column: 1; grid-row: 4; width: 100%; max-width: 260px; min-height: 44px; margin-top: 4px; font-size: 16px; }
  .mwho { grid-template-columns: minmax(0, 1fr); max-width: none; } .mwho .input { padding: 11px 13px; } .mlist { max-height: 240px; } .mtwo .input, .lab .input { font-size: 16px; } .mgrid { grid-template-columns: minmax(0, 1fr); }
  .mgo .btn { flex: 1 1 100%; } .mfrom { grid-template-columns: minmax(0, 1fr); gap: 6px; } .mfrom .btn { margin: 4px 0 8px; justify-self: stretch; } .mfrom .input { font-size: 16px; } #mails .banner:has(.mset1) { display: grid; } .mset1 { flex: none; }
  .mrow { grid-template-columns: 32px minmax(0, 1fr); align-items: start; } .mmain { grid-template-columns: minmax(0, 1fr); } .mmain .sid { font-size: 16.5px; } .msum { grid-column: 1; grid-row: 3; } .mbtn { grid-column: 2; display: grid; grid-template-columns: 1fr auto; margin-top: 4px; } .msum i { display: none; } .mset summary { min-height: 40px; }
}`;
