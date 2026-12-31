# LTE Tracker

Daily site feedback from suppliers (C-Band / Refarming), with a Cyber Notch admin dashboard and export back to the same plan sheet.

## Parts
- `src/worker.js` - Cloudflare Worker: API, login, database (D1).
- `public/` - pages: `login.html`, `app.html` (supplier, mobile), `admin.html` (dashboard).
- `public/js/parser.js` - reads a plan of any shape (see Plans). What a header can be called is in `HEADS` in `public/js/shared.js`.
- `public/js/export.js` - writes feedback into the Progress column of the original file (formatting kept).
- `public/js/mailpage.js`, `public/js/mail.js` - the CR e-mails page, and the e-mail itself (see CR e-mails).
- `android/` - WebView APK. Build: `android/build-apk.sh https://<your-worker-url>`. Keep `android/lte.keystore`: updates must be signed with it.

## Supplier app
`LTE-Tracker.apk` (repository root) - install on Android, allow installing from unknown sources. Rebuild after a server URL change with `android/build-apk.sh <url>`, signed with your own `lte.keystore` (kept out of the repository).

## Logins
- Admin: `admin` / `1234`.
- Supplier: its name as written in the SBC column (any case) / `1234`. Accounts are created when a plan with a new name is uploaded.
- Everyone can change their own password; the admin can reset a supplier to `1234`.

## Daily use
1. Admin → Upload plan → check the preview (date, tabs, sites, rows to check) → Make this today's plan. The plan of tomorrow can be uploaded while
   today's is still running: it waits beside it (see Today and tomorrow).
2. Suppliers open the app, search a site by its last 4 digits, pick a status and write the details.
3. Admin → Export: the same file, with that day's feedback in Progress. A site nobody reported keeps its Progress cell as it was.

## Plans
No fixed form is needed. Tables are found wherever they are, columns by their header in English or Arabic, or by what is in them when the header says
nothing (site codes, names that have an account, actions, regions). It copes with: other names and order of columns, no header, a header over two rows,
merged cells, a supplier written once over its sites, a tab for each supplier or each day, several tables on a tab, two next to each other, sites
written across, several sites in a cell, rows that slid sideways, totals and notes, `.xls` and `.csv`. `test/shapes.mjs` has an example of each.

The preview shows what was read before anything is uploaded: the column each thing came from, the first rows, rows to check, new names. A tab can be
left out or added, any column can be picked by hand, and a table with no supplier can be given to one. Hidden tabs, tabs of another day and tabs that
only repeat sites of others are not counted unless ticked. A site keeps the same key (`cband:<code>`) whatever tab it is on, so a corrected plan in
another layout keeps its feedback.

## Days and history
Every plan has a date, read from the file name (or a cell) and shown in the preview, where it can be changed.
- Today: the plan suppliers work on. Every site waits for new feedback. With no plan for today, the last one before it stays the current plan.
- A day to come: waits in preparation until that day starts.
- Same date as an uploaded plan: a correction of it; its feedback is kept.
- Earlier date: goes into the history only. The text already in its Progress column can be counted as feedback.

### Today and tomorrow
Two buttons on top of the panel, **Today** and **Tomorrow**, pick the plan every page shows, and the two are never mixed. At 12 at night, Cairo time,
the plan of tomorrow becomes today's by itself (`currentPlan` in `src/worker.js`: the latest plan whose day is not after today); nothing is copied or
pressed. An open page notices the new day within half a minute.

- Tomorrow has a page of its own: how many sites, a list "Before the day starts" (sites with no owner, rows to check, TCR e-mails, requests), and its sites.
- Nobody can report on a day before it starts. Suppliers see it under "Tomorrow · بكرة" to prepare for it, and can already ask for what a site needs.
- A site that is in both plans keeps today's owner, CR and access until its new day starts. What its next sheet says about its owner is taken then.
- CR e-mails are kept per day: one that was made for today's plan does not count for tomorrow's. Those of tomorrow leave at 8:00 of that morning, those of
  today at once when it is past 8:00.
- A CR e-mail made by hand on the CR e-mails page for a site that is in no plan of its day brings the site into the loop (`takeMails` in `src/loop.js`,
  `loop.added = 2`), so the Excel file follows it. Its TCR is never sent by the loop: Excel is told to leave the row out until it finds the e-mail in Outlook.
  The type comes from the last plan that had the site; with no such plan a person chooses it on the loop page before anybody is asked for access.
- The e-mail loop shows today, or the day in preparation. TCRs still open from earlier days are only named on top; "Ask again today" adds them to today.

What the sheet says about a site is shown with it: Type, Gov. Name, Site Type, Access contact and SE, beside its region and supplier. They are columns of
"All sites" (one that nobody filled in is left out), a line under the site on phones and in the lists, tiles on top of an open site, and the search finds them.
The headers may be written another way ("Gov.Name", "Acess Contact", or a name in "Access Spoc" and its phone in "Contact"): `infoOf` in `public/js/shared.js`.

The day strip and the calendar on the dashboard open any day as it was. "Overall" puts all days together: sites done out of all
sites, with each site counted once and its last report deciding. A past report is corrected from the site itself.

Sites known from before the first daily plan, with no date, live in the `scope` table (one row a site; `status` is `done` or empty).
They count in Overall only.

## A site from start to end
1. Before work the site needs its **CR approved** and its **access clear**. The admin sets both (To do → CR & access, or inside the site), and
   the plan's own CR / Access columns are read too ("Done", "Approved", "Clear"... count; "Mail ready" does not). The supplier sees
   "Ready to work" or "Do not start yet". An access issue reported by the supplier turns the access into a problem by itself.
2. The supplier reports the work. Its last step is **Need integration**; it has no Done button, and the server turns a Done from a supplier into this.
3. The admin gets an alert, copies the site (or all of them) for the integration team, and marks it **Done** when they confirm.
4. A Done site waits under **Close CR** until its CR is closed.

CR and access are asked for again every day, also when nobody closed the CR of the day before: asking renews the permission. So what was set for one
day does not count on the next (`gateOf` in `public/js/shared.js`); only a problem with the access stays until it is solved. No page leaves a site out
because its older CR is still open.

CR, access, the note and "sent to the team" are kept per site in the `clearance` table, whatever day it is planned on. Text read out of an old sheet
is history: it never puts a site on the To do page. The rules are in `gateOf` (`public/js/shared.js`) and `todoAll` (`public/admin.html`).

## Access issues
An access issue from a supplier shows under To do → **Access issues** and inside the site. The owner or the admin adds the photo of the e-mail that gives
access (picked, dropped or pasted, up to 5) and sends it: the site is reported **Access solved**, its access turns clear, and the supplier opens and
downloads the photo in the app. A request can be answered with a photo in the same way, and every site has "Send the access e-mail" inside it for
when there is no issue yet (the day's report then stays as it is).

A photo is uploaded on its own as an image (`/api/my/photo`) before the answer it belongs to. Some office networks answer in place of the server
(a 404 page) or cut the line: the page then tries a much smaller photo, and if that is refused too it says so. What answered is kept in the
setting `trouble` (the last 20).

The page shrinks a photo to a few hundred KB; it is kept in the `photos` table (a free D1 database holds 500 MB: the panel says so when it gets near).
Photos open through signed links that run out after a day or two (`src/photos.js`). The Android app cannot save a file from its own address, so
its download links go to a second small Worker, `lte-files` (`src/files.js`, `wrangler.files.toml`), which opens in the phone's browser and saves
the photo. Its address is `FILES_URL` in `wrangler.toml`; `npm run deploy` deploys both.

## Requests and the To do page
Inside a site a supplier can write a request, or send a quick one ("Need to revoke license"; the list is `QUICK` in `public/app.html`). Requests, sites
that need integration and CRs to close show on the admin panel (badge, banner, and an optional browser alert, checked every 30 seconds while the
panel is open) to the owner of the site and to the admin. Requests are answered Solved or Not solved with an optional reply, which the supplier sees.

## CR e-mails
Admin panel → **CR e-mails** makes the e-mail that asks for the TCR of a site, one for each site, the way the office writes it. The page opens with
every e-mail ready: one press downloads them (several come in one ZIP), and Outlook opens each file with its Send button. Nothing is sent from here.
On a phone it opens the mail app, with text only.

1. The sites: those of the picked day's plan whose CR still waits, a sheet of sites, or pasted codes. A sheet uploaded here never becomes the plan.
2. The CR number follows the work and the region. There are three: C-Band in Cairo, C-Band everywhere else (Delta and Sinai), and Refarming. The region
   comes from the letters of the site code (`regionOf` in `public/js/mail.js`), then from the Region column. The admin writes each number once.
3. The technician: picked at random out of the names list (`deal` in `public/js/mail.js`), from any contractor. Who does the site in the plan has no say
   in it: the CR is only a permit. A company picked on top of the page gives the people of every site, one picked on a site gives that site's, and the
   SBC in the e-mail is the company of the person. Nobody comes twice while there are others: first who was never in an e-mail, then whose turn was
   longest ago. A phone number with a digit missing is never picked. A sheet with Name and Mobile columns gives the person itself, and any site can be
   changed by hand.

An e-mail that was made once, alone or in a ZIP, is unticked and stays out of the next download, so nobody is asked twice. The page says which sites
those are, and "Download all" puts the whole list in one ZIP again, with the same people in it.

The files are Outlook's own kind, `.msg`, written by `public/js/outlook.js`: an e-mail that was not sent yet, without a sender, so it goes from the
account of the person who opens it. Under the button there is a switch to `.eml` files (kept in that browser), and "Copy it instead" inside an e-mail
puts it on the clipboard and opens a new one, for an Outlook that opens neither as a draft.

Each file also carries Outlook's **Delay Delivery** ("Do not deliver before"): 8 in the morning of the plan's day by itself, or one day and time picked on
top of the page for all of them, or none (which is what today's plan starts with once it is past 8:00). After Send the e-mail waits in the Outbox until then, so Outlook must be open at that time (an account in Cached
Exchange Mode, the usual kind, sends it from the computer and not from the server). The time goes by the clock of the computer. In the file it is two
properties with the same value, `PidTagDeferredDeliveryTime` and `PidTagDeferredSendTime`. An `.eml` file has it as a `Deferred-Delivery` line, which
Outlook is not known to read, and the page says so. A phone's mail app and "Copy it instead" have no delay.

What is the same in every e-mail is kept in the database and not in the code: the setting `mail` (To, Cc, subject, text, company, logo, CR numbers),
`mail_names` (the people allowed on site: name, phone and company; the sheet is read in the browser and nothing else of it is sent, so no national ID
is kept) and `mail_me:<login>` (the signature and own Cc of each person). The names list holds phone numbers, so it stays closed to a login that still
has the first password (1234): the page then asks for a new one, on the spot. The table `mails` notes which e-mails were made, for which day, by whom and when. The
admin changes what is shared; an owner makes the e-mails of their own sites, with their own signature.

## E-mail loop
Admin panel -> **E-mail loop** shows how far each site of one owner is: TCR asked, open, access asked, clear, close asked, closed, and what waits for
a person. The e-mails themselves are written, sent and read by an Excel file with macros on the owner's own computer, beside Outlook; it is not in this
repository. This server never sends or reads an e-mail. The two talk every few minutes:

`POST /api/loop/sync` with `Authorization: Bearer <key>`, plain text, one record a line, parts split by tabs (`src/loop.js`).
- Excel sends `LTE1 <auto|review|off> <note>` and a line `S` for each site: day, key, the state and time of TCR, access and close, what it needs, sharing.
- The answer is `LTE1 <on|off>`, `T` (To, Cc, the form with `@@SITE@@` and the like, a signature), a line `J` for each site, and `END`. A cut answer has no `END` and
  is thrown away.

Rules worth knowing:
- The key is made on the page (Connect Excel), shown once, kept as a hash, and opens nothing but this one address. A new key ends the one before.
- "open" sets the CR to approved and "clear" sets the access to clear, once, when the state changes. What a person sets afterwards stays.
- Every site of a plan gets a TCR of its own for that day, whatever became of the one before. The row of an earlier day is only given while its TCR is
  open and nothing took its place: no later TCR was opened, and the site is not in today's plan again. When the site is Done, that one is closed.
- A site marked Done tells Excel to ask for the close. A site can be left out, or written in by hand without a plan.
- A corrected plan takes away the sites that have no e-mail yet. The others stay and are marked as not planned any more.
- Sharing (ETS, ORG, VDF) comes from the plan's Type column; Excel fills in the rest from its own list. National IDs never come here, and phone
  numbers inside an answer are blanked on both sides.
- The page offers the newest Excel file for download, to who has a password of one's own. `node scripts/excel.mjs path/CR-tracker-<number>.xlsm` puts it there: it is kept in
  the database and never in this repository, because it holds real addresses.

## Who sees what
| Login | Name | Sees |
|---|---|---|
| admin | `admin` | everything; picks a company or an owner on top of the page, or all of it. Uploads plans, manages accounts, chooses owners |
| owner (implementation manager) | the name in the plan's Owner column | the sites under their name only, of any company, with their requests, alerts, history and export |
| supplier | the name in the SBC column | its own sites, in the supplier app |

**Several people side by side.** An owner who uploads a plan (with a password of their own, not 1234) gets a panel of their own: their plans, history, export,
e-mail loop and Excel key. Such a plan has `summary.who` (the login); plans without it are the office's, the admin's. The two never mix: a day can have one plan
in each line (`LINE`, `linesOf`, `planOf` in `src/worker.js`), and in a line of one's own every site is that person's, whatever the Owner column says. Until the
first upload an owner sees their sites in the office's plans. The office's plans can all be one person's as well (Settings → "Whose are the plans I upload?", setting
`chief`): then the Owner column counts for nothing there either, no logins are made from it, and the admin's loop is that person's. The owner whose sites the admin runs in the loop is the same person as the admin and uploads to the
office's line. The admin looks into another panel with "Plans of" (`?of=<login>`); that person's loop can only be looked at. A company that works for both sees its
sites of both in one list. CR and access are kept once per site, and a site is in one person's loop on a day, so one TCR goes out for it. Test: `npm run test:two`.

Nobody has two TCRs open. A technician is held (`src/held.js`) from the moment they are chosen until the TCR on their name is closed, whoever of the team asked for it: no loop and no e-mail of the CR e-mails page takes them for another site, and the server refuses it. When nobody is free the site waits without a name. "Technicians held" on the loop page lists them; one whose TCR was closed without Excel hearing of it is freed there. Test: `npm run test:held`.

A plan is deleted on the Upload page (`src/remove.js`): the day goes with every sheet uploaded for it, and the plan of the day before is the current one until another is uploaded. The plans move to `removed_plans` and can be put back until the day gets another plan, which takes over the reports and requests of that day. A TCR e-mail that waits in the Outbox cannot be taken out from here: the loop page names the sites. Test: `npm run test:remove`.

New names in a plan get an account on upload (default password 1234). The limit is on the server: an owner's login is never sent another owner's site.

The owner belongs to the site, not to the company, and stays with it over the days (table `site_owner`). In order: the owner the admin chose for the
site (until a later plan names somebody new), the Owner column of the latest plan that names one ("A / B" is two people, both see it), the owner
set for its company on the Accounts page, the only owner that company has in the plan. A site that gets none of these shows to the admin only, who is told about it.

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
npm test                                    # reading plans, writing Progress and making CR e-mails, all with made-up data
rm -rf .wrangler/state && npx wrangler d1 execute lte-tracker --local --file schema.sql && npm run dev   # local copy on port 8787
npm run test:api                            # the whole server flow, against that local copy
npm run test:loop                           # the e-mail loop, against another clean local copy. Its last part needs a clock that can be moved:
                                            # start that copy with `npx wrangler dev -c test/clock.toml --persist-to .wrangler/state`
node test/parse.mjs plan.xlsx               # shows how a real plan is read
```
