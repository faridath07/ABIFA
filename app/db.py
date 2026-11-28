import sqlite3, pathlib

DB_PATH = pathlib.Path(__file__).resolve().parent.parent / "banquier.db"

def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

SCHEMA = """
CREATE TABLE IF NOT EXISTS merchants (
  id TEXT PRIMARY KEY,
  phone TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  trade TEXT,
  language TEXT NOT NULL DEFAULT 'fr',
  consent_mfi INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS transactions (
  id TEXT PRIMARY KEY,
  merchant_id TEXT NOT NULL REFERENCES merchants(id),
  occurred_on TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('sale','purchase','expense')),
  label TEXT NOT NULL,
  amount INTEGER NOT NULL CHECK (amount > 0),
  quantity REAL,
  source TEXT NOT NULL DEFAULT 'voice' CHECK (source IN ('voice','demo')),
  transcript TEXT,
  confirmed INTEGER NOT NULL DEFAULT 0,
  proof TEXT NOT NULL DEFAULT 'declared' CHECK (proof IN ('declared','sms_matched')),
  sms_text TEXT,
  is_correction INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS tx_merchant_day ON transactions (merchant_id, occurred_on);
CREATE TABLE IF NOT EXISTS statements (
  id TEXT PRIMARY KEY,
  token TEXT NOT NULL UNIQUE,
  merchant_id TEXT NOT NULL REFERENCES merchants(id),
  period_start TEXT NOT NULL,
  period_end TEXT NOT NULL,
  summary TEXT NOT NULL,
  generated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  expires_at TEXT,
  consented_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  revoked_at TEXT,
  optional_sections TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS processed_messages (
  wamid TEXT PRIMARY KEY,
  received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

def init_db():
    conn = get_conn()
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()