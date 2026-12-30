CREATE TABLE IF NOT EXISTS users (
  username TEXT PRIMARY KEY,          -- lower-case login name
  display TEXT NOT NULL,              -- supplier name as written in the plan
  role TEXT NOT NULL,                 -- admin | owner (implementation manager) | supplier
  salt TEXT NOT NULL,
  hash TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  last_login TEXT
);
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  filename TEXT NOT NULL,
  uploaded_at TEXT NOT NULL,
  uploaded_by TEXT NOT NULL,
  summary TEXT NOT NULL               -- tabs: headers, header row, progress column...
);
CREATE TABLE IF NOT EXISTS plan_files (
  plan_id INTEGER NOT NULL,
  part INTEGER NOT NULL,
  b64 TEXT NOT NULL,
  PRIMARY KEY (plan_id, part)
);
-- plans that were deleted (src/remove.js): kept as they were, so a wrong press can be undone. Their sites, files and reports stay under the plan's id
CREATE TABLE IF NOT EXISTS removed_plans (
  id INTEGER PRIMARY KEY,
  filename TEXT NOT NULL,
  uploaded_at TEXT NOT NULL,
  uploaded_by TEXT NOT NULL,
  summary TEXT NOT NULL,              -- as in plans; $.over = another plan was uploaded for this day since then
  removed_at TEXT NOT NULL,
  removed_by TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sites (
  plan_id INTEGER NOT NULL,
  site_key TEXT NOT NULL,             -- tab key + ':' + site code
  tab_key TEXT NOT NULL,
  sheet TEXT NOT NULL,
  kind TEXT NOT NULL,
  excel_row INTEGER NOT NULL,
  site_id TEXT NOT NULL,
  last4 TEXT NOT NULL,
  supplier TEXT NOT NULL,             -- lower-case
  data TEXT NOT NULL,                 -- JSON header -> value
  progress TEXT NOT NULL DEFAULT '',  -- Progress already written in the uploaded sheet
  flags TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (plan_id, site_key)
);
CREATE INDEX IF NOT EXISTS sites_supplier ON sites (plan_id, supplier);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  site_key TEXT NOT NULL,
  site_id TEXT NOT NULL,
  supplier TEXT NOT NULL,
  plan_id INTEGER NOT NULL,
  status TEXT NOT NULL,
  text TEXT NOT NULL DEFAULT '',
  author TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS feedback_site ON feedback (site_key, created_at);
CREATE INDEX IF NOT EXISTS feedback_plan ON feedback (plan_id);
CREATE TABLE IF NOT EXISTS settings (
  k TEXT PRIMARY KEY,
  v TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS feedback_time ON feedback (created_at);
CREATE TABLE IF NOT EXISTS login_tries (
  k TEXT PRIMARY KEY,                 -- login name | address
  n INTEGER NOT NULL,
  at INTEGER NOT NULL                 -- time of the last wrong try (ms)
);
CREATE INDEX IF NOT EXISTS plans_day ON plans (json_extract(summary, '$.day'));
CREATE INDEX IF NOT EXISTS feedback_site_plan ON feedback (site_key, plan_id);
-- sites known from outside the daily plans: the whole job as it stood before the first plan (no dates).
-- A report given in a daily plan counts over the status here.
CREATE TABLE IF NOT EXISTS scope (
  site_key TEXT PRIMARY KEY,          -- kind + ':' + site code
  kind TEXT NOT NULL,                 -- cband | refarm
  site_id TEXT NOT NULL,
  supplier TEXT NOT NULL DEFAULT '',  -- lower-case
  region TEXT NOT NULL DEFAULT '',
  owner TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT '',    -- '' = nothing known yet
  text TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);
-- what a supplier asks the office for on a site; the admin answers it
CREATE TABLE IF NOT EXISTS requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  site_key TEXT NOT NULL,
  site_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  supplier TEXT NOT NULL,
  plan_id INTEGER NOT NULL,           -- first upload of the day it was asked on, like feedback
  text TEXT NOT NULL,
  author TEXT NOT NULL,
  created_at TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'open', -- open | solved | rejected
  reply TEXT NOT NULL DEFAULT '',
  closed_at TEXT,
  closed_by TEXT NOT NULL DEFAULT ''  -- who answered
);
CREATE INDEX IF NOT EXISTS requests_state ON requests (state);
CREATE INDEX IF NOT EXISTS requests_supplier ON requests (supplier);
-- what the admin set on a site before and after the work; NULL = not set, the CR / Access columns of the plan count
CREATE TABLE IF NOT EXISTS clearance (
  site_key TEXT PRIMARY KEY,          -- kind + ':' + site code: stays with the site over the days
  cr TEXT,                            -- wait | approved | closed
  cr_day TEXT,                        -- plan day it was set on
  access TEXT,                        -- wait | clear | problem
  access_day TEXT,
  note TEXT,                          -- shown to the supplier
  sent INTEGER,                       -- the "need integration" report that was passed to the integration team
  updated_at TEXT NOT NULL,
  updated_by TEXT NOT NULL DEFAULT ''
);
-- who follows a site on our side, whatever day it is planned on: this decides what an owner's login shows
CREATE TABLE IF NOT EXISTS site_owner (
  site_key TEXT PRIMARY KEY,          -- kind + ':' + site code
  supplier TEXT NOT NULL DEFAULT '',  -- of the latest plan it is in
  plan_owner TEXT NOT NULL DEFAULT '',-- owner column of the latest plan that names one; may be two people: "A / B"
  plan_day TEXT NOT NULL DEFAULT '',  -- latest plan it is in; '' = only in scope
  set_owner TEXT,                     -- chosen by the admin; stands until a later plan names somebody new
  sup_owner TEXT NOT NULL DEFAULT '', -- the owner written for its supplier on the Accounts page
  guess TEXT NOT NULL DEFAULT '',     -- no owner in the sheet: the one of the same site in another tab, or the only owner of its supplier
  updated_at TEXT NOT NULL,
  updated_by TEXT NOT NULL DEFAULT '',
  owner TEXT GENERATED ALWAYS AS (COALESCE(set_owner, NULLIF(plan_owner, ''), NULLIF(sup_owner, ''), guess)) VIRTUAL
);
CREATE INDEX IF NOT EXISTS site_owner_owner ON site_owner (owner);
CREATE INDEX IF NOT EXISTS site_owner_supplier ON site_owner (supplier);
-- photos the office sent with an answer
CREATE TABLE IF NOT EXISTS photos (
  id TEXT PRIMARY KEY,                -- random, part of the signed link
  about TEXT NOT NULL,                -- 'f:' + feedback id (access solved) or 'r:' + request id
  site_key TEXT NOT NULL,             -- kind + ':' + site code
  supplier TEXT NOT NULL,             -- who may see it
  name TEXT NOT NULL,
  type TEXT NOT NULL,
  created_at TEXT NOT NULL,
  created_by TEXT NOT NULL,
  b64 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS photos_about ON photos (about);
CREATE INDEX IF NOT EXISTS photos_supplier ON photos (supplier, about);
-- the e-mails made to ask for a CR (sent by hand from Outlook): a record, to see which sites were asked for, when and with whose name
CREATE TABLE IF NOT EXISTS mails (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  site_key TEXT NOT NULL,             -- kind + ':' + site code; the site may be in no plan
  site_id TEXT NOT NULL,
  supplier TEXT NOT NULL,             -- company, name and phone as written in the e-mail
  cr TEXT NOT NULL,
  name TEXT NOT NULL,
  phone TEXT NOT NULL,
  created_at TEXT NOT NULL,
  created_by TEXT NOT NULL,           -- login name
  day TEXT NOT NULL DEFAULT ''        -- the day of work it is for; '' = made before this was kept
);
CREATE INDEX IF NOT EXISTS mails_site ON mails (site_key);
-- the e-mail loop: every site of a plan day from the TCR request to the closed TCR. Excel on the office computer does it in Outlook and reports here
CREATE TABLE IF NOT EXISTS loop (
  day TEXT NOT NULL,                  -- plan day
  site_key TEXT NOT NULL,             -- kind + ':' + site code
  who TEXT NOT NULL,                  -- login whose Outlook does it
  site_id TEXT NOT NULL,
  cr TEXT NOT NULL DEFAULT '',        -- what goes in the TCR e-mail: CR number, technician, his company
  name TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '',
  sbc TEXT NOT NULL DEFAULT '',
  added INTEGER NOT NULL DEFAULT 0,   -- 1: written in by hand, in no plan. 2: and its TCR e-mail was made by hand too
  skip INTEGER NOT NULL DEFAULT 0,    -- 1: no e-mails for this site
  share TEXT NOT NULL DEFAULT '',     -- ETS | ORG | VDF: a sharing site
  tcr TEXT NOT NULL DEFAULT '',       -- '' | later (in the Outbox) | asked | open | problem
  tcr_at TEXT NOT NULL DEFAULT '',    -- times as the office computer shows them: YYYY-MM-DD HH:MM
  access TEXT NOT NULL DEFAULT '',    -- '' | asked | clear | problem
  access_at TEXT NOT NULL DEFAULT '',
  close TEXT NOT NULL DEFAULT '',     -- '' | asked | closed | problem
  close_at TEXT NOT NULL DEFAULT '',
  need TEXT NOT NULL DEFAULT '',      -- why it stopped and waits for a person
  updated_at TEXT NOT NULL,
  PRIMARY KEY (day, site_key)
);
CREATE INDEX IF NOT EXISTS loop_who ON loop (who, day);
