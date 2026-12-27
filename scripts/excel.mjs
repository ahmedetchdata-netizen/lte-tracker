// Puts the Excel file of the e-mail loop on the website, where its page offers it for download:   node scripts/excel.mjs path/CR-tracker-12.xlsm [--local]
// The file itself never goes into this repository: it holds real addresses. It is kept in the settings of the database, in pieces that one statement can carry.
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path'; import { execFileSync } from 'node:child_process';
const [file, where = '--remote'] = process.argv.slice(2), name = path.basename(file || ''), no = +(/^CR-tracker-(\d+)\.xlsm$/.exec(name)?.[1] || 0);
if (!no || !['--local', '--remote'].includes(where)) { console.error('Usage: node scripts/excel.mjs path/CR-tracker-<number>.xlsm [--local]'); process.exit(1); }
const b64 = fs.readFileSync(file).toString('base64'), put = (k, v) => `INSERT INTO settings (k, v) VALUES ('${k}', '${v}') ON CONFLICT(k) DO UPDATE SET v=excluded.v;`;
const sql = [put('loop_xlsm:next', '"'), ...b64.match(/.{1,80000}/g).map((p) => `UPDATE settings SET v = v || '${p}' WHERE k='loop_xlsm:next';`), `UPDATE settings SET v = v || '"' WHERE k='loop_xlsm:next';`,
  `INSERT INTO settings (k, v) SELECT 'loop_xlsm:data', v FROM settings WHERE k='loop_xlsm:next' ON CONFLICT(k) DO UPDATE SET v=excluded.v;`, `DELETE FROM settings WHERE k='loop_xlsm:next';`,
  put('loop_xlsm', JSON.stringify({ no, name, at: new Date().toISOString() }))];
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'excel-')), tmp = path.join(dir, 'put.sql'); fs.writeFileSync(tmp, sql.join('\n'));
try { execFileSync('npx', ['wrangler', 'd1', 'execute', 'lte-tracker', where, '--yes', '--file', tmp], { stdio: 'inherit' }); } finally { fs.rmSync(dir, { recursive: true }); }
console.log(`${name}: ${b64.length} letters`);
