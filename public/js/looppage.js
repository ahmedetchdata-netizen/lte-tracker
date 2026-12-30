// The E-mail loop page: how far every site is from the TCR request to the closed TCR, what waits for an answer and what waits for a person.
// The e-mails themselves are sent and read by the Excel file on the office computer (src/loop.js is what it talks to).
// Every site of a plan gets a TCR of its own for that day, also when the one of the day before is still open.
import { api, esc, latinDigits, toast, when } from './common.js';

const T = { ok: 'var(--good)', wait: 'var(--warn)', bad: 'var(--bad)', none: 'var(--line)', done: 'var(--ink2)', info: 'var(--main)' };
const STEP = {
  tcr: { '': ['Not sent yet', 'none'], later: ['Goes at', 'info'], asked: ['Sent, no answer yet', 'wait'], open: ['Open', 'ok'], problem: ['Problem', 'bad'] },
  access: { '': ['Not asked yet', 'none'], asked: ['Asked, no answer yet', 'wait'], clear: ['Clear', 'ok'], problem: ['Problem', 'bad'] },
  close: { '': ['Not closed', 'none'], asked: ['Asked to close', 'wait'], closed: ['Closed', 'ok'], problem: ['Not closed yet', 'bad'] },
};
const isOpen = (j) => j.tcr === 'open' && j.close !== 'closed';
// what the numbers on top count; each one also filters the list
export const GROUPS = [
  ['need', 'Needs you', 'bad', (j) => !!j.need && !j.skip],
  ['tcrwait', 'TCR: no answer yet', 'wait', (j) => j.tcr === 'asked'],
  ['tcrgo', 'TCR: scheduled, not sent yet', 'info', (j) => j.tcr === 'later'], // it waits in the Outbox: nobody can have answered it
  ['tcrbad', 'TCR problem', 'bad', (j) => j.tcr === 'problem'],
  ['accwait', 'Access: no answer yet', 'wait', (j) => j.access === 'asked'],
  ['accbad', 'Access problem', 'bad', (j) => j.access === 'problem'],
  ['clear', 'Access clear', 'ok', (j) => j.access === 'clear' || !!j.accessBy],
  ['open', 'TCR open, no Close sent', 'info', (j) => isOpen(j) && !j.close],
  ['closed', 'Closed', 'done', (j) => j.close === 'closed' || !!j.closeBy],
];
// a day that is being prepared: nothing left yet, so there is nothing to answer, only what is ready and what is not
const PREP = [
  ['need', 'Needs you', 'bad', (j) => !!j.need && !j.skip],
  ['wait', 'Not sent yet', 'wait', (j) => !j.tcr && !j.need && !j.skip],
  ['later', 'Ready, leaves at 8:00 AM', 'ok', (j) => j.tcr === 'later' && !j.need && !j.skip],
  ['went', 'Sent already', 'info', (j) => !!j.tcr && j.tcr !== 'later' && !j.need && !j.skip],
  ['out', 'Left out', 'done', (j) => !!j.skip],
];
export const countsOf = (jobs, groups = GROUPS) => groups.map(([k, l, c, is]) => ({ k, l, c: T[c], n: jobs.filter(is).length })).filter((g) => g.n || !['went', 'tcrgo'].includes(g.k));

// x = what the panel lends: { $, here, look (the name of somebody else whose loop this is, only to look at), boss, owners, supName, sidHtml, openSite, dayLabel, plural, newPassword, day, now, go, dayName, fullDay }
// The two big buttons of the panel say which day the page shows: x.day() is the day that is being prepared, or '' for today. The days are never in one
// list: what is still open from a day before is only named on top, with a button that asks for it again today. In the list it is when its close was refused.
export function loopPage(x) {
  const { $ } = x; let D = null, show = 'all', q = '', key = '', adding = false, busy = false, people = false;
  let turn = 0; const read = async () => { const t = turn, d = await api('/api/admin/loop'); if (t === turn) D = d; };
  const post = async (body) => { const r = await api('/api/admin/loop', { method: 'POST', body }); await read(); return r; };
  const late = () => (D.seen ? (Date.now() - Date.parse(D.seen.at)) / 60000 : Infinity); // minutes since Excel was here
  const last = () => (x.now() > D.today ? x.now() : D.today), inDay = (j) => (x.day() ? j.day === x.day() : j.day <= last() && (j.day >= D.today || j.close === 'problem')), old = () => (x.day() ? [] : D.jobs.filter((j) => j.day < D.today && isOpen(j) && !j.closeBy && !j.skip)); // last: with nothing but plans of days to come, the nearest one is the current plan
  const groups = () => (x.day() ? PREP : GROUPS), soon = (j) => j.day > last(), dayWord = (d) => (d === D.today ? 'Today' : `${d > D.today ? x.dayName(d) : 'From'} · ${x.fullDay(d)}`);

  function excelHtml() {
    const m = late(), on = D.linked && m < 8 && D.seen.mode !== 'off', mode = { auto: 'Full automatic', review: 'Review first', off: 'Stopped' }[D.seen?.mode];
    const [c, say, more] = !D.linked ? [T.none, 'Excel is not connected yet', x.look() ? `Only ${x.look()} can connect it, from their own login.` : 'Press Connect Excel, copy the key, and paste it on the Settings sheet of the Excel file.']
      : !D.seen ? [T.wait, 'Waiting for Excel', 'Paste the key in the file, then press Start in it.']
        : on ? [T.ok, `Excel is working · ${mode}`, `Last check ${when(D.seen.at)}${D.seen.file ? ` · file CR-tracker-${D.seen.file}` : ''}`] : [T.bad, D.seen.mode === 'off' ? 'Excel is stopped' : 'Excel does not answer', `Last check ${when(D.seen.at)}. Nothing is sent or read until Start is pressed in the Excel file.`];
    return `<div class="lpx"><i style="--c:${c}"></i><div><b>${say}</b><span>${esc(more)}</span>${D.seen?.note ? `<span class="flag">⚠ ${esc(D.seen.note)}</span>` : ''}${Date.now() - Date.parse(D.oldFile || 0) < 6e5 ? '<span class="flag">⚠ An older CR-tracker file is open too. It gets no sites from here any more. Close it and delete it.</span>' : ''}</div>
      <div class="lpb">${x.boss() ? `<label>Sites of <select class="input" id="lpOwn"><option value="">Choose…</option>${[...new Set([...x.owners(), ...(D.owner && D.owner !== '*' ? [D.owner] : [])])].map((o) => `<option ${o === D.owner ? 'selected' : ''}>${esc(o)}</option>`).join('')}<option value="*" ${D.owner === '*' ? 'selected' : ''}>Everybody</option></select></label>` : ''}
      ${x.look() ? '' : `<button class="btn${D.linked ? ' ghost' : ' primary'}" data-link>${D.linked ? 'New key' : 'Connect Excel'}</button>`}</div></div>${fileHtml()}${
      key ? `<div class="lpk"><b>The key for Excel</b> <span class="muted">Shown once. Whoever has it can read this list, so keep it in the Excel file only.</span><div><input class="input num" id="lpKey" readonly value="${key}"><button class="btn primary" data-copy>Copy</button></div></div>` : ''}${
      D.shut && !x.look() ? `<div class="lpk"><b>First choose your own password</b> <span class="muted">The key opens the names and phones of the technicians, so it waits until your password is not 1234.</span><div><input class="input" id="lpPw" dir="ltr" autocomplete="new-password" autocapitalize="off" maxlength="60" placeholder="New password" aria-label="New password"><button class="btn primary" data-pw>Save</button></div></div>` : ''}`;
  }
  // the Excel file, always the newest one. It takes the key, the teams and everything else from the older file by itself
  function fileHtml() {
    const f = D.excel; if (!f || D.shut || x.look()) return '';
    const newer = D.seen?.file && D.seen.file < f.no;
    return `<div class="lpk"><b>${esc(f.name)}</b> <span class="muted">${newer ? `Newer than the one you work with (CR-tracker-${D.seen.file}). ` : ''}Put it in the same folder as the older file and open it: it takes the key, the teams and what was sent from there by itself.</span><div><button class="btn${newer || !D.linked ? ' primary' : ' ghost'}" data-file>⬇ Download the Excel file</button></div></div>`;
  }
  const step = (j, k, name) => {
    let [say, c] = STEP[k][j[k]] || STEP[k][''], at = j[k + '_at'] || '';
    const by = { tcr: j.crBy, access: j.accessBy, close: j.closeBy }[k]; if (by && !['open', 'clear', 'closed'].includes(j[k])) [say, c, at] = [by === 'plan' ? 'Done in the plan' : 'Set by hand', 'ok', ''];
    if (k === 'close' && !j.close && !by) [say, c] = j.tcr === 'open' ? ['Open, no Close sent', 'info'] : ['', 'none'];
    if (k === 'access' && !j.access && !by && !j.share && soon(j)) say = 'On the day itself';
    return `<div class="lps${c === 'none' ? ' off' : ''}" style="--c:${T[c]}"><b>${name}</b><span>${say || '–'}${at ? ` <span class="num">${at.slice(0, 10) === D.today ? '' : x.dayLabel(at.slice(0, 10)) + ' '}${at.slice(11)}</span>` : ''}</span></div>`;
  };
  const rowHtml = (j) => `<div class="card lpr${j.skip ? ' skip' : ''}${j.need && !j.skip ? ' need' : ''}"><div class="lph"><button class="lpsid" data-site="${esc(j.site_key)}" data-of="${esc(j.day)}">${x.sidHtml(j.site_id)}</button>${j.share ? `<span class="pill" style="--c:var(--s8)">Sharing ${esc(j.share === 'SHARING' ? '' : j.share)}</span>` : ''}
      <span class="muted">${esc([j.work, j.supplier && x.supName(j.supplier), D.owner === '*' && j.owner].filter(Boolean).join(' · '))}</span>${x.look() ? '' : `<button class="btn ghost" data-skip="${esc(j.day)}|${esc(j.site_key)}">${j.skip ? 'Put back' : 'Leave out'}</button>`}</div>
      <div class="lpt">${step(j, 'tcr', 'TCR')}${step(j, 'access', 'Access')}${step(j, 'close', 'Close')}</div>
      ${j.ask && !j.skip && !x.look() ? `<div class="lpk" style="margin:10px 0 0"><b>Normal or sharing?</b> <span class="muted">No plan has this site, so nobody is asked for access until you choose.</span><div><select class="input" data-type="${esc(j.day)}|${esc(j.site_key)}" aria-label="Type of ${esc(j.site_id)}"><option value="?">Choose…</option><option value="">Normal</option><option value="ETS">Sharing ETS</option><option value="ORG">Sharing ORG</option><option value="VDF">Sharing VDF</option></select></div></div>` : ''}
      ${j.skip ? '<div class="muted">Left out: no e-mail goes for it.</div>' : j.wait ? `<div class="muted">You made this e-mail yourself. Excel looks for it in Outlook, and sends none of its own.${x.look() ? '' : ` <button class="btn ghost" data-send="${esc(j.day)}|${esc(j.site_key)}">I did not send it: Excel sends it</button>`}</div>` : j.need ? `<div class="lpn" dir="auto">⚠ ${esc(j.need)}</div>` : j.gone ? '<div class="muted">Not in the plan any more.</div>' : ''}</div>`;

  function listHtml() {
    const g = groups().find((y) => y[0] === show), L = D.jobs.filter((j) => (q ? j.site_id.includes(q.toUpperCase()) : inDay(j)) && (!g || g[3](j))); // what is typed is looked for in every day
    L.sort((a, b) => a.day.localeCompare(b.day) || (b.need && !b.skip ? 1 : 0) - (a.need && !a.skip ? 1 : 0) || a.skip - b.skip || a.site_id.localeCompare(b.site_id));
    const heads = q || L.some((j) => j.day < D.today); let was = ''; // days are named when the list holds more than the shown one
    if (L.length) return L.map((j) => { const h = q ? dayWord(j.day) : j.day < D.today ? 'Not closed the day before' : dayWord(j.day), head = heads && h !== was ? `<div class="sec">${h}</div>` : ''; was = h; return head + rowHtml(j); }).join('');
    const next = !x.day() && !q && !D.jobs.some(inDay) && D.jobs.find(soon)?.day;
    return `<div class="muted" style="padding:26px;text-align:center">${!D.owner ? 'Choose above whose sites go in the loop. Nothing is sent before that.' : D.jobs.some(inDay) || q ? 'No site here.' : D.days.includes(x.day() || last()) ? `None of ${D.owner === '*' ? 'the' : 'your'} sites is in this plan.` : 'No plan for this day yet. It fills by itself when the plan is uploaded.'}${
      next ? `<div style="margin-top:14px"><button class="btn" data-next="${next}">Open ${x.dayName(next).replace('Tomorrow', 'tomorrow')} (${x.plural(D.jobs.filter((j) => j.day === next).length, 'site')})</button></div>` : ''}</div>`;
  }
  // the technicians with a TCR that is not closed: nobody of the team can ask for them on another site
  function heldHtml() {
    const H = D.held; if (!H?.list.length) return ''; const who = new Set(H.list.map((h) => h.who)).size > 1, days = [...new Set(H.list.map((h) => h.day))];
    return `<div class="card lph2"><button class="lphb" data-people aria-expanded="${people}"><b>${x.plural(H.list.length, 'technician')} held</b> <span class="muted">Their TCR is not closed yet, so nobody of the team can use them on another site.</span> <b class="${H.free < 30 ? 'flag' : ''}">${H.free} free</b><i>${people ? '▴' : '▾'}</i></button>${!people ? '' : days.map((d) => { const L = H.list.filter((h) => h.day === d && h.can); return `<div class="lphd"><div class="sec">${dayWord(d)}</div>${L.length > 1 ? `<button class="btn ghost" data-freeday="${d}">All ${L.length} are closed</button>` : ''}</div>${H.list.filter((h) => h.day === d).map((h) => `<div class="lphr"><b dir="auto">${esc(h.name || 'A technician')}</b><span>${x.sidHtml(h.site)} <small class="muted">${h.kind === 'mail' ? 'CR e-mails page' : { open: 'TCR open', later: 'Scheduled', asked: 'Asked, no answer', problem: 'Not opened by the NOC' }[h.tcr] || 'Not sent yet'}${who ? ` · ${esc(h.who)}` : ''}</small></span>${h.can ? `<button class="btn ghost" data-free="${esc(h.id)}">It is closed</button>` : ''}</div>`).join('')}`; }).join('')}</div>`;
  }
  // sites that are in this day without being in its plan: added by hand, or left over from a plan that was changed or deleted while their e-mail waits in Outlook
  function extraHtml(J) {
    const A = J.filter((j) => j.added), G = J.filter((j) => j.gone && j.tcr === 'later'), day = x.day() || last(), names = (L) => L.map((j) => esc(j.site_id)).join(', ');
    return (A.length ? `<div class="lpk" style="margin:0 0 12px"><b>${x.plural(A.length, 'site')} added by hand, not in the plan</b> <span class="muted">${names(A)}</span><div><button class="btn" data-out>Take ${A.length === 1 ? 'it' : 'them'} out</button></div></div>` : '')
      + (G.length ? `<div class="lpk" style="margin:0 0 12px"><b class="flag">⚠ ${x.plural(G.length, 'e-mail')} to delete from the Outbox of Outlook</b> <span class="muted">${names(G)}. ${G.length === 1 ? 'This site is' : 'These sites are'} not in the plan, but the TCR e-mail waits there and leaves at 8:00 AM.${D.days.includes(day) ? '' : ' Upload the right plan first: a site that is in it keeps its e-mail.'}</span>${D.days.includes(day) ? '<div><button class="btn" data-emptied>I deleted them</button></div>' : ''}</div>` : '');
  }
  function draw() {
    if (!x.here()) return;
    const d = x.day(), J = D.jobs.filter(inDay); if (!groups().some(([k]) => k === show)) show = 'all'; // the other day has other numbers
    $('view').innerHTML = `<div class="card lpc">${excelHtml()}</div>
      ${d && J.length ? `<div class="lpd">The TCR e-mails of ${x.dayName(d) === 'Tomorrow' ? 'tomorrow' : esc(x.fullDay(d))} leave at <b>8:00 AM on ${esc(x.fullDay(d))}</b>. Today's sites are not touched from here.${D.seen?.mode === 'review' ? ' In "Review first" they wait for you on the Send sheet of Excel.' : ''}</div>` : ''}
      ${J.length ? `<div class="lpg${d ? ' prep' : ''}">${countsOf(J, groups()).map((g) => `<button class="lpq ${g.k === show ? 'on' : ''}${g.n ? '' : ' zero'}" data-g="${g.k}" style="--c:${g.c}"><b class="num">${g.n}</b><span>${g.l}</span></button>`).join('')}</div>` : ''}
      ${D.taken.filter(inDay).length ? `<div class="flag" style="margin-bottom:12px">⚠ Not here, because somebody else's loop has ${D.taken.filter(inDay).length === 1 ? 'it' : 'them'} already: ${D.taken.filter(inDay).map((s) => `${esc(s.site_id)} (${esc(s.who)})`).join(', ')}. One TCR goes out for a site, not two.</div>` : ''}
      ${x.look() ? '' : extraHtml(J)}
      ${old().length ? `<div class="lpk" style="margin:0 0 12px"><b>${x.plural(old().length, 'TCR')} of the days before not closed yet</b> <span class="muted">${old().map((j) => esc(j.site_id)).join(', ')}. Not in today's plan, so no e-mail goes for ${old().length === 1 ? 'it' : 'them'} today. Close on the CRs sheet of Excel${x.look() ? '' : ', or, if somebody goes there today, ask for a new TCR'}.</span>${x.look() ? '' : '<div><button class="btn" data-again>Ask again today</button></div>'}</div>` : ''}
      ${heldHtml()}
      <div class="toolbar"><input class="input" id="lpFind" placeholder="Find a site" value="${esc(q)}" autocapitalize="characters"><button class="chip ${show === 'all' ? 'on' : ''}" data-g="all">All ${J.length}</button>${x.look() ? '' : '<button class="btn ghost" data-adding>+ Add sites</button>'}</div>
      ${adding ? `<div class="card lpa"><b>Sites that are not in the plan</b><textarea class="input" id="lpNew" rows="3" placeholder="LCAIW12345, LDELE12345 …"></textarea><div><select class="input" id="lpKind"><option value="cband">C-Band</option><option value="refarm">Refarming</option></select><select class="input" id="lpDay">${[...new Set([D.today, ...D.days])].map((d) => `<option value="${d}" ${d === (x.day() || last()) ? 'selected' : ''}>${esc(dayWord(d))}</option>`).join('')}</select><button class="btn primary" data-add>Add them</button></div></div>` : ''}
      <div id="lpList" class="lpl">${listHtml()}</div>`;
    wire();
  }
  const openDay = (d) => x.go(d > last() ? d : null);
  const act = async (f) => { if (busy) return; busy = true; try { await f(); } catch (e) { toast(e.message, true); } finally { busy = false; } };
  function wireList() {
    $('lpList').querySelectorAll('[data-site]').forEach((b) => b.onclick = () => x.openSite(b.dataset.site, b.dataset.of));
    $('lpList').querySelectorAll('[data-next]').forEach((b) => b.onclick = () => openDay(b.dataset.next));
    $('lpList').querySelectorAll('[data-type]').forEach((b) => b.onchange = () => act(async () => { if (b.value !== '?') await post({ type: { ...idOf(b.dataset.type), share: b.value } }); draw(); }));
    $('lpList').querySelectorAll('[data-send]').forEach((b) => b.onclick = () => act(async () => { if (confirm('Excel makes and sends a TCR e-mail for this site. Delete the one you made, so that two do not go. Go on?')) await post({ send: idOf(b.dataset.send) }); draw(); }));
    $('lpList').querySelectorAll('[data-skip]').forEach((b) => b.onclick = () => act(async () => { const [d, ...k] = b.dataset.skip.split('|'), j = D.jobs.find((y) => y.day === d && y.site_key === k.join('|')); await post({ skip: { day: d, key: j.site_key, on: !j.skip } }); draw(); }));
  }
  const idOf = (t) => { const [day, ...k] = t.split('|'); return { day, key: k.join('|') }; };
  function wire() {
    const v = $('view'), on = (s, f) => { const b = v.querySelector(s); if (b) b.onclick = () => act(() => f(b)); };
    v.querySelectorAll('[data-g]').forEach((b) => b.onclick = () => { show = show === b.dataset.g ? 'all' : b.dataset.g; draw(); });
    $('lpFind').oninput = () => { q = latinDigits($('lpFind').value).trim(); $('lpList').innerHTML = listHtml(); wireList(); };
    if ($('lpOwn')) $('lpOwn').onchange = () => act(async () => { await post({ owner: $('lpOwn').value }); draw(); });
    on('[data-link]', async () => { if (D.linked && !confirm('Make a new key? The Excel file stops until you paste the new one in it.')) return; key = (await post({ link: 1 })).key; draw(); });
    on('[data-file]', async () => {
      const f = await api('/api/admin/loop?file=1'), a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([Uint8Array.from(atob(f.b64), (c) => c.charCodeAt(0))], { type: 'application/vnd.ms-excel.sheet.macroEnabled.12' }));
      a.download = f.name; document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    });
    on('[data-copy]', async () => { $('lpKey').select(); try { await navigator.clipboard.writeText(key); } catch { document.execCommand('copy'); } toast('Copied'); });
    on('[data-pw]', async () => { await x.newPassword('1234', $('lpPw').value); await read(); toast('Saved'); draw(); });
    on('[data-people]', () => { people = !people; draw(); });
    v.querySelectorAll('[data-free]').forEach((b) => b.onclick = () => act(async () => {
      const h = D.held.list.find((y) => y.id === b.dataset.free); if (!h || !confirm(`Did the NOC close the TCR of ${h.name || 'this technician'} on ${h.site}?\n\nThey can be asked for on another site after this.`)) return;
      await post({ freed: h.id }); draw();
    }));
    v.querySelectorAll('[data-freeday]').forEach((b) => b.onclick = () => act(async () => {
      const L = D.held.list.filter((h) => h.can && h.day === b.dataset.freeday); if (!L.length || !confirm(`Did the NOC close these ${L.length} TCRs?\n\n${L.map((h) => `${h.site} · ${h.name}`).join('\n')}\n\nTheir technicians can be asked for on other sites after this.`)) return;
      await post({ freed: L.map((h) => h.id) }); draw();
    }));
    on('[data-again]', async () => {
      const L = old(); if (!confirm(`Add ${x.plural(L.length, 'older site')} to today?\n\n${L.map((j) => j.site_id).join('\n')}\n\nEach one gets a new TCR e-mail today, beside the ${x.plural(D.jobs.filter((j) => j.day === D.today && !j.gone).length, 'site')} of today. Only for sites somebody goes to today.`)) return;
      const r = await post({ again: L.map((j) => `${j.day}|${j.site_key}`) }); toast(`${x.plural(r.n, 'site')} added to today`); draw();
    });
    on('[data-out]', async () => {
      const day = x.day() || last(), L = D.jobs.filter((j) => j.added && j.day === day); if (!confirm(`Take ${x.plural(L.length, 'site')} out of this day?\n\n${L.map((j) => j.site_id).join('\n')}`)) return;
      const r = await post({ out: day }); toast(r.later ? `Out of the day. Now delete ${x.plural(r.later, 'e-mail')} from the Outbox of Outlook` : `${x.plural(r.n, 'site')} taken out`); draw();
    });
    on('[data-emptied]', async () => {
      const day = x.day() || last(), L = D.jobs.filter((j) => j.gone && j.tcr === 'later' && j.day === day); if (!confirm(`Did you delete the TCR e-mails of these sites from the Outbox of Outlook?\n\n${L.map((j) => j.site_id).join('\n')}`)) return;
      const r = await post({ emptied: day }); toast(`${x.plural(r.n, 'site')} out of the loop`); draw();
    });
    on('[data-adding]', () => { adding = !adding; draw(); });
    on('[data-add]', async () => { const r = await post({ add: { sites: latinDigits($('lpNew').value), kind: $('lpKind').value, day: $('lpDay').value } }); adding = false; toast(`${x.plural(r.n, 'site')} added${r.n < r.of ? ` · ${r.of - r.n} already there` : ''}`); if (r.day === x.day() || (!x.day() && r.day <= last())) draw(); else openDay(r.day); });
    wireList();
  }
  // the page follows Excel by itself, but never under somebody who types or copies the key
  setInterval(async () => { if (!D || !x.here() || document.hidden || busy || key || adding || /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName) || $('shade').classList.contains('open')) return; const was = JSON.stringify(D); await read().catch(() => {}); if (JSON.stringify(D) !== was) draw(); }, 20000);
  return {
    async view() { key = ''; if (!D) $('view').innerHTML = '<div class="card"><div class="muted">Loading…</div></div>'; else draw(); try { await read(); draw(); } catch (e) { if (!D) $('view').innerHTML = `<div class="card"><div class="muted">${esc(e.message)}</div></div>`; } },
    show(k) { show = k; q = ''; },
    reset() { turn++; D = null; key = ''; show = 'all'; q = ''; adding = people = false; }, // somebody else's loop from now on
  };
}

export const LOOP_CSS = `
.lpx { display: flex; align-items: center; gap: 13px; flex-wrap: wrap; } .lpx > i { width: 13px; height: 13px; border-radius: 50%; background: var(--c); flex: none; box-shadow: 0 0 0 5px color-mix(in srgb, var(--c) 20%, transparent); }
.lpx > div:nth-child(2) { flex: 1 1 240px; min-width: 0; display: grid; gap: 2px; } .lpx b { font-size: 15.5px; } .lpx span { font-size: 12.5px; color: var(--ink2); } .lpx .flag { color: var(--warn); }
.lpb { display: flex; gap: 9px; align-items: center; flex-wrap: wrap; } .lpb label { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; } .lpb .input { width: auto; min-width: 150px; min-height: 42px; padding: 8px 12px; }
.lpk { margin-top: 14px; padding-top: 13px; border-top: 1px dashed var(--grid); font-size: 13px; } .lpk > div { display: flex; gap: 8px; margin-top: 9px; } .lpk .input { flex: 1; min-width: 0; }
.lph2 { padding: 0; margin-bottom: 14px; } .lphb { display: flex; align-items: center; gap: 4px 10px; flex-wrap: wrap; width: 100%; min-height: 48px; padding: 12px 18px; border: 0; background: none; color: inherit; font: inherit; font-size: 13.5px; text-align: start; cursor: pointer; } .lphb .muted { flex: 1 1 260px; font-size: 12.5px; } .lphb i { font-style: normal; } .lphb .flag { color: var(--warn); }
.lphd, .lphr { display: flex; align-items: center; gap: 10px; padding: 0 18px; } .lphd .sec { flex: 1; } .lphr { min-height: 50px; padding-block: 6px; border-top: 1px solid var(--grid); font-size: 13.5px; } .lphr > b { flex: 1 1 0; min-width: 0; overflow-wrap: anywhere; } .lphr > span { flex: 1 1 0; min-width: 0; display: grid; gap: 2px; } .lph2 .btn { flex: none; min-height: 38px; padding: 6px 12px; font-size: 12.5px; }
.lpd { margin-top: 14px; font-size: 13.5px; line-height: 1.6; }
.lpg { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 9px; margin: 14px 0; }
.lpq { text-align: left; display: grid; gap: 3px; align-content: start; padding: 11px 13px; border-radius: 14px; border: 1px solid var(--edge-a); border-left: 4px solid var(--c); background: linear-gradient(180deg, var(--card), var(--card2)); cursor: pointer; }
.lpq b { font-size: 25px; line-height: 1.05; color: var(--c); } .lpq span { font-size: 12.5px; color: var(--ink2); } .lpq.zero { opacity: .55; } .lpq.zero b { color: var(--ink2); } .lpq.on { box-shadow: 0 0 0 2px var(--c); opacity: 1; }
.lpl { display: grid; gap: 10px; } .lpl .sec { margin: 8px 0 0; }
.lpr { padding: 12px 14px; border-radius: 15px; box-shadow: none; } .lpr::before, .lpr::after { display: none; } .lpr.need { border-color: color-mix(in srgb, var(--bad) 60%, transparent); } .lpr.skip .lpt { opacity: .4; }
.lph { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 12.5px; } .lph .muted { flex: 1; min-width: 0; } .lpsid { border: 0; background: none; padding: 4px 0; cursor: pointer; font-size: 16px; } .lph .btn { padding: 6px 11px; font-size: 12.5px; }
.lpt { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 7px; margin-top: 9px; } .lps { padding: 8px 10px; border-radius: 11px; background: color-mix(in srgb, var(--c) 15%, var(--card2)); border-top: 3px solid var(--c); display: grid; gap: 2px; align-content: start; }
.lps b { font-size: 11.5px; color: var(--ink2); } .lps span { font-size: 13px; font-weight: 600; } .lps.off { background: var(--card2); } .lps.off > span { font-weight: 400; color: var(--ink2); }
.lpn { margin-top: 9px; font-size: 13.5px; color: var(--bad); font-weight: 600; } .lpr > .muted { margin-top: 8px; font-size: 12.5px; }
.lpa { margin-bottom: 14px; display: grid; gap: 10px; } .lpa > div { display: flex; gap: 8px; flex-wrap: wrap; } .lpa select { width: auto; min-width: 130px; flex: 1; } .lpa textarea { width: 100%; }
.lpstrip { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center; margin-bottom: 14px; padding: 11px 15px; border-radius: 14px; border: 1px solid var(--edge-a); background: linear-gradient(180deg, var(--card), var(--card2)); cursor: pointer; font-size: 13px; width: 100%; text-align: left; } .lpstrip span { display: inline-flex; gap: 6px; align-items: baseline; } .lpstrip .num { font-size: 17px; color: var(--c); }
@media (max-width: 860px) { .lpg { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 7px; } .lpg.prep { grid-template-columns: repeat(2, minmax(0, 1fr)); } .lpq { padding: 9px 10px; } .lpq span { font-size: 11.5px; } .lpb { width: 100%; } .lpb label { flex: 1; } .lpb .input { flex: 1; min-width: 0; } .lps { padding: 7px 8px; } .lps span { font-size: 12.5px; } }
`;
