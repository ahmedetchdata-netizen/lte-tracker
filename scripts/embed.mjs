// Packs every file of /public into src/static.js so the Worker serves the pages itself.
import fs from 'fs'; import path from 'path';
const root = new URL('../public/', import.meta.url).pathname;
const TYPES = { '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json' };
const files = {};
(function walk(d) { for (const f of fs.readdirSync(d)) { const p = path.join(d, f); if (fs.statSync(p).isDirectory()) walk(p); else {
  const rel = '/' + path.relative(root, p).split(path.sep).join('/'); const ext = path.extname(p);
  files[rel] = { type: TYPES[ext] || 'application/octet-stream', b64: fs.readFileSync(p).toString('base64') }; } } })(root);
fs.writeFileSync(new URL('../src/static.js', import.meta.url), 'export default ' + JSON.stringify(files) + ';\n');
console.log('embedded', Object.keys(files).length, 'files');
