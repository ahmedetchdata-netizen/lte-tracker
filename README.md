# LTE Tracker

Daily site feedback from suppliers (C-Band / Refarming), with a Cyber Notch admin dashboard and export back to the same plan sheet.

## Parts
- `src/worker.js` - Cloudflare Worker: API, login, database (D1).
- `public/` - pages: `login.html`, `app.html` (supplier, mobile), `admin.html` (dashboard).
- `public/js/parser.js` - reads the plan by column names (site, SBC, Progress...). Missing columns are ignored; a Progress column is added on export when there is none.
- `public/js/export.js` - writes feedback into the Progress column of the original file (formatting kept).
- `android/` - WebView APK. Build: `android/build-apk.sh https://<your-worker-url>`. Keep `android/lte.keystore`: updates must be signed with it.

## Supplier app
`LTE-Tracker.apk` (repository root) - install on Android, allow installing from unknown sources. Rebuild after a server URL change with `android/build-apk.sh <url>`, signed with your own `lte.keystore` (kept out of the repository).

## Logins
- Admin: `admin` / `1234`.
- Supplier: its name as written in the SBC column (any case) / `1234`. Accounts are created when a plan with a new name is uploaded.
- Everyone can change their own password; the admin can reset a supplier to `1234`.

## Daily use
1. Admin → Upload plan → check the preview (tabs, sites, rows to check) → Make this today's plan.
2. Suppliers open the app, search a site by its last 4 digits, pick a status and write the details.
3. Admin → Export: the same file, with today's feedback in Progress. A site nobody reported keeps its Progress cell as it was.

A new plan starts a new day: every site waits for new feedback, and the earlier feedback stays in the history. To fix a mistake in
today's plan, upload it again and tick "This is a corrected copy of the current plan" (ticked by itself when the file name is the same):
today's feedback is kept. Earlier plans can be exported from the Upload page.

After 8 wrong passwords for one name from one address, that name waits 10 minutes.

## Deploy
```
npx wrangler d1 create lte-tracker          # once; put the database_id in wrangler.toml
npx wrangler d1 execute lte-tracker --remote --file schema.sql   # safe to repeat: only adds what is missing
npm run deploy        # packs public/ into the Worker, then deploys
```
Changes to pages or the server reach the app at once. A new APK is needed only when `android/` or the server address changes.

## Tests
```
npm test                                    # reading plans and writing Progress, with a made-up plan
rm -rf .wrangler/state && npx wrangler d1 execute lte-tracker --local --file schema.sql && npm run dev   # local copy on port 8787
npm run test:api                            # the whole server flow, against that local copy
node test/parse.mjs plan.xlsx               # shows how a real plan is read
```
