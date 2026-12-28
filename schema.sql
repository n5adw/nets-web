-- nets-web database schema (SQLite). Structure only, no data.
-- Generated from SCHEMA in server.py, which creates these tables at startup.
-- The app also sets: PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;

CREATE TABLE users(
  id INTEGER PRIMARY KEY, callsign TEXT UNIQUE NOT NULL, name TEXT, pw TEXT NOT NULL,
  is_admin INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0,
  must_change INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);

CREATE TABLE sessions(
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);

CREATE TABLE nets(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, freq TEXT, mode TEXT, offset TEXT, tone TEXT,
  ncs_id INTEGER REFERENCES users(id), ncs_call TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
  started REAL NOT NULL, closed REAL, talking INTEGER);

CREATE TABLE entries(
  id INTEGER PRIMARY KEY, net_id INTEGER NOT NULL REFERENCES nets(id) ON DELETE CASCADE,
  callsign TEXT NOT NULL, name TEXT, location TEXT, grid TEXT, opclass TEXT, statuses TEXT NOT NULL,
  note TEXT, state TEXT NOT NULL DEFAULT 'waiting', rechecks INTEGER NOT NULL DEFAULT 0,
  added REAL NOT NULL, queued REAL NOT NULL, done REAL);

CREATE INDEX entries_net ON entries(net_id);

CREATE TABLE requests(
  id INTEGER PRIMARY KEY, net_id INTEGER NOT NULL REFERENCES nets(id) ON DELETE CASCADE, token TEXT NOT NULL,
  callsign TEXT NOT NULL, name TEXT, location TEXT, grid TEXT, opclass TEXT, statuses TEXT NOT NULL,
  note TEXT, created REAL NOT NULL, state TEXT NOT NULL DEFAULT 'pending');

CREATE INDEX requests_net ON requests(net_id);

CREATE TABLE lookups(callsign TEXT PRIMARY KEY, data TEXT NOT NULL, fetched REAL NOT NULL);

CREATE TABLE meta(key TEXT PRIMARY KEY, value INTEGER NOT NULL);
