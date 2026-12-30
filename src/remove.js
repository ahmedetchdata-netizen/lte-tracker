// Deleting the plan of a day: a wrong sheet, or the right one under a wrong date. The day goes with every sheet that was uploaded for it, for everybody. Nothing
// is thrown away: the plans move to removed_plans, and come back from there as long as no other plan was uploaded for that day.
import { cairoDay, isDay, SHEET } from '../public/js/shared.js';

const GONE = (x) => `${x.LINE} = ?1 AND ${x.DAY} = ?2 AND json_extract(summary, '$.over') IS NULL`;
export const removedOf = async (env, x, line) => (await env.DB.prepare(`SELECT MAX(id) id, ${x.DAY} day, filename, removed_at at, (SELECT COUNT(*) FROM sites s WHERE s.plan_id = r.id) n
  FROM removed_plans r WHERE ${x.LINE} = ? AND json_extract(summary, '$.over') IS NULL GROUP BY ${x.DAY} ORDER BY 2`).bind(line).all()).results;

// a plan is uploaded for a day that was deleted: what the companies reported and asked for on that day belongs to the new one
export async function takeOver(env, x, line, day, planId) {
  const { results } = await env.DB.prepare(`SELECT id, json_extract(summary, '$.baseId') base FROM removed_plans WHERE ${GONE(x)}`).bind(line, day).all(); if (!results.length) return [];
  const ids = JSON.stringify([...new Set(results.flatMap((r) => [r.id, r.base]).filter(Boolean))]);
  return [env.DB.prepare('DELETE FROM feedback WHERE author = ?2 AND plan_id IN (SELECT value FROM json_each(?1))').bind(ids, SHEET), ...['feedback', 'requests'].map((t) => env.DB.prepare(`UPDATE ${t} SET plan_id = ?2 WHERE plan_id IN (SELECT value FROM json_each(?1))`).bind(ids, planId)),
    env.DB.prepare(`UPDATE removed_plans SET summary = json_set(summary, '$.over', 1) WHERE ${GONE(x)}`).bind(line, day)];
}

// what the admin chose by hand, written back after the plans were read again. of = rows { site_key, set_owner }
const chosen = (env, of) => env.DB.prepare("UPDATE site_owner SET set_owner = (SELECT v.value->>'set_owner' FROM json_each(?1) v WHERE v.value->>'site_key' = site_owner.site_key) WHERE site_key IN (SELECT value->>'site_key' FROM json_each(?1))").bind(JSON.stringify(of));

// Who follows the sites of the plan that goes: what the plans before it said, as if it had never been there. What the admin chose by hand stays
async function ownersBefore(env, x, day, ids) {
  const { results: of } = await env.DB.prepare("SELECT site_key, set_owner FROM site_owner WHERE plan_day = ?1 AND site_key IN (SELECT kind || ':' || site_id FROM sites WHERE plan_id IN (SELECT value FROM json_each(?2)))").bind(day, JSON.stringify(ids)).all(); if (!of.length) return;
  const mine = new Set(of.map((o) => o.site_key)), keys = JSON.stringify([...mine]), managers = await x.setting(env, 'managers', {}), cur = await x.planOf(env, null, '');
  const { results: plans } = await env.DB.prepare(`SELECT MAX(id) id, ${x.DAY} day FROM plans WHERE ${x.LINE} = '' GROUP BY ${x.DAY} ORDER BY day`).all();
  const st = [env.DB.prepare("UPDATE site_owner SET plan_day = '', guess = '', plan_owner = COALESCE((SELECT c.owner FROM scope c WHERE c.site_key = site_owner.site_key), '') WHERE site_key IN (SELECT value FROM json_each(?))").bind(keys)];
  const early = new Set(); // sites of the current plan: the plan of a day to come says nothing about them yet
  for (const p of plans) {
    const rows = await x.ownerRows(env, p.id), later = cur && p.day > cur.day && p.day > cairoDay();
    st.push(...x.ownerStatements(env, rows, p.day, managers, new Set(rows.map((r) => r.j).filter((j) => !mine.has(j) || (later && early.has(j))))));
    if (p.id === cur?.id) for (const r of rows) early.add(r.j);
  }
  await env.DB.batch([...st, chosen(env, of)]);
}

// line = whose plans. Without `sure` it only says what hangs on the plan, for the question that is asked first
export async function removePlan(env, x, me, line, b) {
  const day = String(b.day || ''); if (!isDay(day)) return x.fail('Pick the plan');
  const who = line ? 'l.who = ?2' : "l.who IN (SELECT username FROM users WHERE role = 'admin')", plan = await x.planOf(env, day, line);
  if (b.restore) {
    if (plan) return x.fail(`There is another plan for this day already`, 409);
    const { results: back } = await env.DB.prepare(`SELECT id, summary FROM removed_plans WHERE ${GONE(x)} ORDER BY id`).bind(line, day).all(); if (!back.length) return x.fail('This plan is not here any more', 404);
    const cur = await x.planOf(env, null, line), last = back.at(-1), added = JSON.parse(last.summary).added || [];
    await env.DB.batch([env.DB.prepare(`INSERT INTO plans (id, filename, uploaded_at, uploaded_by, summary) SELECT id, filename, uploaded_at, uploaded_by, json_remove(summary, '$.added') FROM removed_plans WHERE ${GONE(x)}`).bind(line, day),
      env.DB.prepare(`DELETE FROM removed_plans WHERE ${GONE(x)}`).bind(line, day),
      env.DB.prepare(`UPDATE loop AS l SET added = 1 WHERE l.day = ?1 AND ${who.replace('?2', '?3')} AND l.site_key IN (SELECT value FROM json_each(?2))`).bind(...[day, JSON.stringify(added), line].slice(0, line ? 3 : 2))]);
    if (!line) { const rows = await x.ownerRows(env, last.id), wait = cur && day > cur.day && day > cairoDay() ? new Set((await x.ownerRows(env, cur.id)).map((r) => r.j)) : new Set(), st = x.ownerStatements(env, rows, day, await x.setting(env, 'managers', {}), wait);
      const { results: of } = await env.DB.prepare('SELECT site_key, set_owner FROM site_owner WHERE set_owner IS NOT NULL AND site_key IN (SELECT value FROM json_each(?))').bind(JSON.stringify(rows.map((r) => r.j))).all(); if (st.length) await env.DB.batch([...st, chosen(env, of)]); }
    return x.json({ ok: true, day });
  }
  if (!plan) return x.fail('This plan is deleted already', 404);
  const L = (await env.DB.prepare(`SELECT l.site_key, l.site_id, l.tcr, l.close, l.added FROM loop l WHERE l.day = ?1 AND ${who} ORDER BY l.site_id`).bind(...[day, line].slice(0, line ? 2 : 1)).all()).results, of = (f) => L.filter(f).map((r) => r.site_id);
  if (!b.sure) {
    const n = await env.DB.prepare('SELECT (SELECT COUNT(*) FROM sites WHERE plan_id = ?1) sites, (SELECT COUNT(DISTINCT site_key) FROM feedback WHERE plan_id = ?2 AND author <> ?3) reports').bind(plan.id, plan.base, SHEET).first();
    const cur = await x.planOf(env, null, line), before = cur?.id === plan.id ? await env.DB.prepare(`SELECT MAX(${x.DAY}) day FROM plans WHERE ${x.LINE} = ? AND ${x.DAY} < ?`).bind(line, day).first() : null;
    return x.json({ id: plan.id, day, file: plan.filename, ...n, current: cur?.id === plan.id, before: before?.day || '', later: of((r) => r.tcr === 'later'), open: of((r) => ['asked', 'open'].includes(r.tcr) && r.close !== 'closed'), added: of((r) => r.added === 1) });
  }
  if (b.sure !== plan.id) return x.fail('Another sheet was uploaded for this day a moment ago. Look again', 409); // what was asked about is what goes
  const { results: ids } = await env.DB.prepare(`SELECT id FROM plans WHERE ${x.LINE} = ?1 AND ${x.DAY} = ?2`).bind(line, day).all();
  // sites that were written in by hand go with the day; one whose e-mail is in the Outbox or sent stays in the loop, which says that it is not planned any more
  await env.DB.batch([env.DB.prepare(`INSERT INTO removed_plans (id, filename, uploaded_at, uploaded_by, summary, removed_at, removed_by)
      SELECT id, filename, uploaded_at, uploaded_by, json_set(summary, '$.added', json(?3)), ?4, ?5 FROM plans WHERE ${x.LINE} = ?1 AND ${x.DAY} = ?2`).bind(line, day, JSON.stringify(L.filter((r) => r.added === 1).map((r) => r.site_key)), x.now(), me.username),
    env.DB.prepare(`DELETE FROM plans WHERE ${x.LINE} = ?1 AND ${x.DAY} = ?2 AND id IN (SELECT id FROM removed_plans)`).bind(line, day),
    ...(day >= cairoDay() ? [env.DB.prepare(`UPDATE loop AS l SET added = 0 WHERE l.day = ?1 AND ${who} AND l.added = 1`).bind(...[day, line].slice(0, line ? 2 : 1))] : [])]);
  if (!line) await ownersBefore(env, x, day, ids.map((r) => r.id));
  return x.json({ ok: true, day, later: of((r) => r.tcr === 'later') });
}
