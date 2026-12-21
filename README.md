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
1. Admin → Upload plan → check the preview (date, tabs, sites, rows to check) → Make this today's plan.
2. Suppliers open the app, search a site by its last 4 digits, pick a status and write the details.
3. Admin → Export: the same file, with that day's feedback in Progress. A site nobody reported keeps its Progress cell as it was.

## Days and history
Every plan has a date, read from the file name (or a cell) and shown in the preview, where it can be changed.
- Latest date: the plan suppliers see. Every site waits for new feedback.
- Same date as an uploaded plan: a correction of it; its feedback is kept.
- Earlier date: goes into the history only. The text already in its Progress column can be counted as feedback.

The day strip and the calendar on the dashboard open any day as it was. "Overall" puts all days together: sites done out of all
sites, with each site counted once and its last report deciding. A past report is corrected from the site itself.

Sites known from before the first daily plan, with no date, live in the `scope` table (one row a site; `status` is `done` or empty).
They count in Overall only.

## Requests
Inside a site a supplier can write a request and submit it. It shows on the admin panel (badge, banner, and an optional browser alert,
checked every 30 seconds while the panel is open) under the implementation manager of that site, who marks it Solved or Not solved
with an optional reply. The supplier sees the answer in the app.

All implementation managers use the same admin login. Each one picks their name once on their own device; from then on that device counts
and alerts for their suppliers only. The manager of a site is the one written for its supplier on the Suppliers page, else the plan's
owner column, else the owner the same supplier has on its other sites. This sorts the requests, it does not hide them: every admin can
pick "Everyone".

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
