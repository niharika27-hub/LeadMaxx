CREATE TABLE IF NOT EXISTS contacts (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  company TEXT NOT NULL,
  industry TEXT NOT NULL,
  job_role TEXT NOT NULL,
  owner TEXT NOT NULL DEFAULT 'rep',
  added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS campaigns (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL,
  code TEXT NOT NULL,
  industry TEXT NOT NULL,
  channel_type TEXT NOT NULL CHECK(channel_type IN ('ATL','BTL','TTL')),
  UNIQUE(source,code)
);
CREATE TABLE IF NOT EXISTS imports (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL,
  file_name TEXT NOT NULL,
  file_hash TEXT NOT NULL,
  started_at TEXT NOT NULL,
  accepted INTEGER NOT NULL DEFAULT 0,
  duplicates INTEGER NOT NULL DEFAULT 0,
  rejected INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS touches (
  id INTEGER PRIMARY KEY,
  contact_id INTEGER NOT NULL REFERENCES contacts(id),
  campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
  source TEXT NOT NULL,
  external_id TEXT NOT NULL,
  occurred_at TEXT NOT NULL,
  stage TEXT NOT NULL CHECK(stage IN ('TOFU','MOFU','BOFU')),
  event_type TEXT NOT NULL,
  import_id INTEGER REFERENCES imports(id),
  UNIQUE(source,external_id)
);
CREATE INDEX IF NOT EXISTS touches_contact_time ON touches(contact_id,occurred_at,id);
CREATE TABLE IF NOT EXISTS spend (
  campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
  spend_date TEXT NOT NULL,
  amount_minor INTEGER NOT NULL CHECK(amount_minor >= 0),
  import_id INTEGER REFERENCES imports(id),
  PRIMARY KEY(campaign_id,spend_date)
);
CREATE TABLE IF NOT EXISTS deals (
  id INTEGER PRIMARY KEY,
  stage TEXT NOT NULL CHECK(stage IN ('open','won','lost')),
  amount_minor INTEGER NOT NULL CHECK(amount_minor >= 0),
  created_at TEXT NOT NULL,
  closed_at TEXT,
  owner TEXT NOT NULL DEFAULT 'rep',
  external_id TEXT UNIQUE,
  crm_updated_at TEXT
);
CREATE TABLE IF NOT EXISTS deal_contacts (
  deal_id INTEGER NOT NULL REFERENCES deals(id),
  contact_id INTEGER NOT NULL REFERENCES contacts(id),
  PRIMARY KEY(deal_id,contact_id)
);
CREATE TABLE IF NOT EXISTS sessions (
  digest TEXT PRIMARY KEY,
  role TEXT NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS crm_requests (
  id INTEGER PRIMARY KEY,
  contact_id INTEGER NOT NULL REFERENCES contacts(id),
  actor TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  remote_id TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(actor,idempotency_key),
  UNIQUE(contact_id)
);
CREATE TABLE IF NOT EXISTS activities (
  actor TEXT NOT NULL,
  day TEXT NOT NULL,
  meetings INTEGER NOT NULL,
  cost_minor INTEGER,
  evidence TEXT NOT NULL,
  PRIMARY KEY(actor,day)
);
CREATE TABLE IF NOT EXISTS learning (
  id INTEGER PRIMARY KEY,
  fingerprint TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL,
  rates TEXT NOT NULL,
  skill TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT NOT NULL,
  created_at TEXT NOT NULL
);
