CREATE TABLE IF NOT EXISTS users (
  username TEXT PRIMARY KEY,          -- lower-case login name
  display TEXT NOT NULL,              -- supplier name as written in the plan
  role TEXT NOT NULL,                 -- admin | supplier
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
