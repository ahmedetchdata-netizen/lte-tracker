// local tests only: the same Worker with a clock that can be moved (GET /__clock?at=2026-12-25T21:59:50Z)
import worker from '../src/worker.js';
const Real = Date; let off = 0;
globalThis.Date = class extends Real { constructor(...a) { if (a.length) super(...a); else super(Real.now() + off); } static now() { return Real.now() + off; } };
export default { ...worker, async fetch(req, env, ctx) {
  const u = new URL(req.url); if (u.pathname !== '/__clock') return worker.fetch(req, env, ctx);
  if (u.searchParams.get('at')) off = Real.parse(u.searchParams.get('at')) - Real.now(); return new Response(new Date().toISOString());
} };
