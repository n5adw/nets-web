#!/usr/bin/env python3
"""nets-web: a live amateur radio net logger.

Standard library only. SQLite for nets, rosters and accounts; Server-Sent
Events for live updates. Chat is kept in memory only and never written to disk.
"""
import csv
import hashlib
import hmac
import html
import io
import json
import logging
import os
import queue
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------
VERSION = "1.1.0"
HERE = os.path.dirname(os.path.abspath(__file__))
HOST = os.environ.get("NETS_HOST", "127.0.0.1")
PORT = int(os.environ.get("NETS_PORT", "8091"))
DB_PATH = os.environ.get("NETS_DB", os.path.join(HERE, "nets.db"))
STATIC_DIR = os.path.join(HERE, "static")


def base_path(v):
    """'/' or '' -> '' (site root); 'nets', '/nets/' -> '/nets'."""
    v = "/" + v.strip().strip("/")
    if v == "/":
        return ""
    if not re.match(r"^(?:/[A-Za-z0-9_-]+)+$", v):
        sys.exit("NETS_BASE_PATH may only contain letters, digits, - _ and /")
    return v


PREFIX = base_path(os.environ.get("NETS_BASE_PATH", "/"))
SITE_NAME = os.environ.get("NETS_SITE_NAME", "").strip() or "Ham Nets"
HOME_URL = os.environ.get("NETS_HOME_URL", "").strip() or PREFIX + "/"
if not re.match(r"^(?:/(?!/)|https?://)", HOME_URL):
    sys.exit("NETS_HOME_URL must start with / or http:// or https://")
COOKIE_SECURE = os.environ.get("NETS_COOKIE_SECURE", "1") != "0"
LOOKUP_URL = os.environ.get("NETS_LOOKUP_URL", "https://callook.info/{}/json")
SESSION_DAYS = 30
STALE_NET_HOURS = 12
CHAT_KEEP = 150
NOTE_MAX = 500
COOKIE = "nets_session"

STATUSES = ["general", "emergency", "short", "mobile", "traffic", "relay", "qrp", "announce"]
PRIORITY = {"emergency": 0, "short": 1}
STATUS_LABELS = {
    "general": "General", "emergency": "Emergency", "short": "Short Time", "mobile": "Mobile",
    "traffic": "Traffic", "relay": "Relay", "qrp": "Portable/QRP", "announce": "Announcement",
}
MODES = ["FM", "LSB", "USB", "AM", "DMR", "D-STAR", "Fusion", "P25", "CW", "Digital", "Other"]
CALL_RE = re.compile(r"^(?:[A-Z0-9]{1,4}/)?(?=[A-Z0-9]*\d)[A-Z0-9]{3,7}(?:/[A-Z0-9]{1,4})?$")

log = logging.getLogger("nets")


def now_ts():
    return time.time()


def iso(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def clean(s, n):
    s = "" if s is None else str(s)
    s = re.sub(r"[\x00-\x1f\x7f]", " ", s).strip()
    return s[:n]


def csv_safe(v):
    """Stop spreadsheets from running text that looks like a formula."""
    return "'" + v if isinstance(v, str) and v.lstrip()[:1] in ("=", "+", "-", "@") else v


def norm_call(s):
    s = clean(s, 16).upper().replace(" ", "")
    return s if CALL_RE.match(s) else None


def norm_statuses(v):
    if not isinstance(v, list):
        v = []
    out = [s for s in STATUSES if s in v]
    if len(out) > 1 and "general" in out:
        out.remove("general")
    return out or ["general"]


# ----------------------------------------------------------------------------
# Database
# ----------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, callsign TEXT UNIQUE NOT NULL, name TEXT, pw TEXT NOT NULL,
  is_admin INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0,
  must_change INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS nets(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, freq TEXT, mode TEXT, offset TEXT, tone TEXT,
  ncs_id INTEGER REFERENCES users(id), ncs_call TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
  started REAL NOT NULL, closed REAL, talking INTEGER);
CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY, net_id INTEGER NOT NULL REFERENCES nets(id) ON DELETE CASCADE,
  callsign TEXT NOT NULL, name TEXT, location TEXT, grid TEXT, opclass TEXT, statuses TEXT NOT NULL,
  note TEXT, state TEXT NOT NULL DEFAULT 'waiting', rechecks INTEGER NOT NULL DEFAULT 0,
  added REAL NOT NULL, queued REAL NOT NULL, done REAL);
CREATE INDEX IF NOT EXISTS entries_net ON entries(net_id);
CREATE TABLE IF NOT EXISTS requests(
  id INTEGER PRIMARY KEY, net_id INTEGER NOT NULL REFERENCES nets(id) ON DELETE CASCADE, token TEXT NOT NULL,
  callsign TEXT NOT NULL, name TEXT, location TEXT, grid TEXT, opclass TEXT, statuses TEXT NOT NULL,
  note TEXT, created REAL NOT NULL, state TEXT NOT NULL DEFAULT 'pending');
CREATE INDEX IF NOT EXISTS requests_net ON requests(net_id);
CREATE TABLE IF NOT EXISTS lookups(callsign TEXT PRIMARY KEY, data TEXT NOT NULL, fetched REAL NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value INTEGER NOT NULL);
"""


class DB:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.executescript(SCHEMA)

    def all(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchone()

    def run(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).lastrowid


db = None  # set in main()

# ----------------------------------------------------------------------------
# Passwords and sessions
# ----------------------------------------------------------------------------
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1


def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${h.hex()}"


def check_pw(pw, stored):
    try:
        _, n, r, p, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(got.hex(), h)
    except Exception:
        return False


_DUMMY_HASH = None


def dummy_check(pw):
    """Spend the same time as a real check so unknown callsigns aren't revealed by timing."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_pw("x")
    check_pw(pw, _DUMMY_HASH)


def tok_hash(t):
    return hashlib.sha256(t.encode()).hexdigest()


def new_session(user_id):
    t = secrets.token_urlsafe(32)
    db.run("INSERT INTO sessions(token,user_id,expires) VALUES(?,?,?)",
           (tok_hash(t), user_id, now_ts() + SESSION_DAYS * 86400))
    return t


def temp_password():
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))


def pw_ok(pw):
    return isinstance(pw, str) and 8 <= len(pw) <= 200


# ----------------------------------------------------------------------------
# FCC lookup (callook.info), cached 30 days
# ----------------------------------------------------------------------------
def _title(s):
    return " ".join(w.capitalize() if len(w) > 1 else w for w in (s or "").split())


def lookup(call):
    """Returns {'valid': bool, ...} or None if the lookup service can't be reached."""
    base = call.split("/")
    base = max(base, key=len)
    row = db.one("SELECT data, fetched FROM lookups WHERE callsign=?", (base,))
    if row and now_ts() - row["fetched"] < 30 * 86400:
        return json.loads(row["data"])
    try:
        req = urllib.request.Request(LOOKUP_URL.format(urllib.parse.quote(base)),
                                     headers={"User-Agent": "nets-web/" + VERSION})
        with urllib.request.urlopen(req, timeout=6) as resp:
            r = json.load(resp)
    except Exception as e:
        log.warning("lookup %s failed: %s", base, e)
        return None
    if r.get("status") == "VALID":
        line2 = (r.get("address") or {}).get("line2") or ""
        m = re.match(r"^(.*?),\s*([A-Z]{2})\b", line2)
        loc = f"{_title(m.group(1))}, {m.group(2)}" if m else _title(line2)
        data = {
            "valid": True,
            "name": _title(r.get("name")),
            "location": loc,
            "grid": ((r.get("location") or {}).get("gridsquare") or "")[:6],
            "opclass": _title((r.get("current") or {}).get("operClass") or ""),
        }
    else:
        data = {"valid": False}
    db.run("INSERT OR REPLACE INTO lookups(callsign,data,fetched) VALUES(?,?,?)", (base, json.dumps(data), now_ts()))
    return data


# ----------------------------------------------------------------------------
# Live fan-out, chat and rate limits (in memory)
# ----------------------------------------------------------------------------
class Broker:
    def __init__(self):
        self.lock = threading.Lock()
        self.subs = {}

    def subscribe(self, net_id):
        q = queue.Queue(maxsize=500)
        with self.lock:
            self.subs.setdefault(net_id, set()).add(q)
        return q

    def unsubscribe(self, net_id, q):
        with self.lock:
            s = self.subs.get(net_id)
            if s:
                s.discard(q)
                if not s:
                    del self.subs[net_id]

    def publish(self, net_id, event, data):
        payload = json.dumps(data, separators=(",", ":"))
        with self.lock:
            targets = list(self.subs.get(net_id, ()))
        for q in targets:
            try:
                q.put_nowait((event, payload))
            except queue.Full:
                pass

    def count(self, net_id):
        with self.lock:
            return len(self.subs.get(net_id, ()))


broker = Broker()
chat_lock = threading.Lock()
chats = {}        # net_id -> deque of messages
mutes = {}        # net_id -> {"calls": set(), "ips": set()}
chat_seq = [0]


class RateLimit:
    def __init__(self):
        self.lock = threading.Lock()
        self.hits = {}

    def allow(self, key, n, per):
        t = now_ts()
        with self.lock:
            d = self.hits.setdefault(key, deque())
            while d and d[0] < t - per:
                d.popleft()
            if len(d) >= n:
                return False
            d.append(t)
            if len(self.hits) > 20000:
                self.hits = {k: v for k, v in self.hits.items() if v and v[-1] > t - 3600}
            return True


rl = RateLimit()
sse_lock = threading.Lock()
sse_per_ip = {}


def public_msg(m):
    return {k: v for k, v in m.items() if not k.startswith("_")}


def is_muted(net_id, call, ip):
    """mutes[net_id] maps a muted callsign to the set of IPs it chatted from. Call with chat_lock held."""
    m = mutes.get(net_id)
    if not m:
        return False
    return call in m or any(ip in ips for ips in m.values())


def changed(net_id):
    broker.publish(net_id, "changed", {"t": now_ts()})
    broker.publish(0, "changed", {"net": net_id})


# ----------------------------------------------------------------------------
# Net state
# ----------------------------------------------------------------------------
def entry_sort_key(e):
    if e["state"] == "done":
        return (1, e["done"] or 0, e["id"])
    pri = min(PRIORITY.get(s, 2) for s in json.loads(e["statuses"]))
    return (0, pri, e["queued"], e["id"])


def entry_json(e):
    return {
        "id": e["id"], "callsign": e["callsign"], "name": e["name"] or "", "location": e["location"] or "",
        "grid": e["grid"] or "", "opclass": e["opclass"] or "", "statuses": json.loads(e["statuses"]),
        "note": e["note"] or "", "state": e["state"], "rechecks": e["rechecks"],
        "added": iso(e["added"]), "done": iso(e["done"]),
    }


def net_json(n):
    return {
        "id": n["id"], "name": n["name"], "freq": n["freq"] or "", "mode": n["mode"] or "",
        "offset": n["offset"] or "", "tone": n["tone"] or "", "ncs": n["ncs_call"], "status": n["status"],
        "started": iso(n["started"]), "closed": iso(n["closed"]), "talking": n["talking"],
    }


def sorted_entries(net_id):
    rows = db.all("SELECT * FROM entries WHERE net_id=?", (net_id,))
    return sorted(rows, key=entry_sort_key)


def is_ncs(user, net):
    return bool(user) and (user["id"] == net["ncs_id"] or user["is_admin"])


def net_state(net, user, req_tokens):
    entries = [entry_json(e) for e in sorted_entries(net["id"])]
    ncs = is_ncs(user, net)
    st = {
        "net": net_json(net),
        "entries": entries,
        "counts": {
            "total": len(entries),
            "waiting": sum(1 for e in entries if e["state"] != "done"),
            "done": sum(1 for e in entries if e["state"] == "done"),
        },
        "watching": broker.count(net["id"]),
        "is_ncs": ncs,
    }
    if net["status"] == "open":
        with chat_lock:
            st["chat"] = [public_msg(x) for x in chats.get(net["id"], ())]
            m = mutes.get(net["id"])
            st["muted"] = sorted(m) if (ncs and m) else []
        if ncs:
            st["requests"] = [
                {"id": r["id"], "callsign": r["callsign"], "name": r["name"] or "", "location": r["location"] or "",
                 "statuses": json.loads(r["statuses"]), "note": r["note"] or "", "created": iso(r["created"])}
                for r in db.all("SELECT * FROM requests WHERE net_id=? AND state='pending' ORDER BY created", (net["id"],))
            ]
        if req_tokens:
            marks = ",".join("?" * len(req_tokens))
            st["my_requests"] = [
                {"token": r["token"], "callsign": r["callsign"], "state": r["state"]}
                for r in db.all(f"SELECT token,callsign,state FROM requests WHERE net_id=? AND token IN ({marks})",
                                (net["id"], *req_tokens))
            ]
    return st


def close_stale_nets():
    cutoff = now_ts() - STALE_NET_HOURS * 3600
    for n in db.all("SELECT id FROM nets WHERE status='open' AND started<?", (cutoff,)):
        close_net(n["id"])


def close_net(net_id):
    db.run("UPDATE nets SET status='closed', closed=?, talking=NULL WHERE id=? AND status='open'", (now_ts(), net_id))
    db.run("UPDATE requests SET state='dismissed' WHERE net_id=? AND state='pending'", (net_id,))
    with chat_lock:
        chats.pop(net_id, None)
        mutes.pop(net_id, None)
    broker.publish(net_id, "closed", {})
    changed(net_id)


def delete_net(net_id):
    """Remove a net and, through the foreign keys, its roster and requests."""
    with db.lock:
        # Remember the highest number ever used so a deleted net's address is never given to a new net.
        db.run("INSERT INTO meta(key,value) VALUES('last_net',?) "
               "ON CONFLICT(key) DO UPDATE SET value=MAX(value,excluded.value)", (net_id,))
        db.run("DELETE FROM nets WHERE id=?", (net_id,))
    with chat_lock:
        chats.pop(net_id, None)
        mutes.pop(net_id, None)
    broker.publish(net_id, "deleted", {})
    broker.publish(0, "changed", {"net": net_id})


# ----------------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------------
class ApiError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status
        self.msg = msg


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
       "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

STATIC_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".html": "text/html; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
                ".ico": "image/x-icon"}

PAGE_RE = re.compile("^" + PREFIX + r"/(?:|net/\d+|log/\d+|login|register|account|admin)$")


class Handler(BaseHTTPRequestHandler):
    server_version = "nets-web"
    sys_version = ""

    def log_message(self, fmt, *args):
        log.info("%s %s", self.client_ip(), fmt % args)

    # --- helpers -----------------------------------------------------------
    def client_ip(self):
        if self.client_address[0] in ("127.0.0.1", "::1"):
            return self.headers.get("X-Real-IP") or self.client_address[0]
        return self.client_address[0]

    def send_body(self, status, body, ctype, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, status, obj, extra=None):
        h = {"Cache-Control": "no-store"}
        h.update(extra or {})
        self.send_body(status, json.dumps(obj).encode(), "application/json", h)

    def cookies(self):
        out = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                out[k] = v
        return out

    def current_user(self):
        if hasattr(self, "_user"):
            return self._user
        self._user = None
        t = self.cookies().get(COOKIE)
        if t:
            row = db.one("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
                         "WHERE s.token=? AND s.expires>? AND u.disabled=0", (tok_hash(t), now_ts()))
            self._user = row
        return self._user

    def need_user(self, allow_temp=False):
        u = self.current_user()
        if not u:
            raise ApiError(401, "Please sign in.")
        if u["must_change"] and not allow_temp:
            raise ApiError(403, "Choose a new password first.")
        return u

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20000:
            raise ApiError(413, "Request too large.")
        raw = self.rfile.read(n) if n else b"{}"
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            raise ApiError(400, "Bad JSON.")
        if not isinstance(data, dict):
            raise ApiError(400, "Bad JSON.")
        return data

    def limit(self, key, n, per):
        if not rl.allow(key, n, per):
            raise ApiError(429, "Too many requests — slow down a little.")

    def session_cookie(self, token, max_age):
        flags = "; Secure" if COOKIE_SECURE else ""
        return f"{COOKIE}={token}; Path={PREFIX or '/'}; HttpOnly; SameSite=Lax; Max-Age={max_age}{flags}"

    def get_net(self, net_id):
        n = db.one("SELECT * FROM nets WHERE id=?", (net_id,))
        if not n:
            raise ApiError(404, "Net not found.")
        return n

    def ncs_net(self, net_id):
        u = self.need_user()
        n = self.get_net(net_id)
        if not is_ncs(u, n):
            raise ApiError(403, "Only net control can do that.")
        if n["status"] != "open":
            raise ApiError(409, "This net is closed.")
        return u, n

    # --- dispatch ----------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def dispatch(self, method):
        url = urllib.parse.urlsplit(self.path)
        path, qs = url.path, urllib.parse.parse_qs(url.query)
        try:
            if method == "POST":
                # CSRF: require our header (forces a CORS preflight cross-site) and a same-origin Origin.
                if self.headers.get("X-Nets") != "1":
                    raise ApiError(403, "Missing request header.")
                origin = self.headers.get("Origin")
                host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host")
                if origin and urllib.parse.urlsplit(origin).netloc != host:
                    raise ApiError(403, "Cross-site request refused.")
            for m, rx, fn in ROUTES:
                if m == method:
                    mt = rx.match(path)
                    if mt:
                        return fn(self, qs, *mt.groups())
            if method == "GET":
                if PREFIX and path == PREFIX:
                    self.send_response(301)
                    self.send_header("Location", PREFIX + "/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if PAGE_RE.match(path):
                    return self.static("index.html", page=True)
                if path.startswith(PREFIX + "/static/"):
                    return self.static(path[len(PREFIX + "/static/"):])
            raise ApiError(404, "Not found.")
        except ApiError as e:
            if path.startswith(PREFIX + "/api/"):
                self.json(e.status, {"error": e.msg})
            else:
                self.send_body(e.status, e.msg.encode(), "text/plain; charset=utf-8")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            log.exception("error on %s %s", method, path)
            try:
                self.json(500, {"error": "Server error."})
            except Exception:
                pass

    def static(self, name, page=False):
        if not re.match(r"^[A-Za-z0-9_.-]+$", name) or name.startswith("."):
            raise ApiError(404, "Not found.")
        fp = os.path.join(STATIC_DIR, name)
        ext = os.path.splitext(name)[1]
        if ext not in STATIC_TYPES or not os.path.isfile(fp):
            raise ApiError(404, "Not found.")
        with open(fp, "rb") as f:
            body = f.read()
        if name == "index.html":
            for key, val in (("BASE", PREFIX), ("SITE", SITE_NAME), ("HOME", HOME_URL), ("VERSION", VERSION)):
                body = body.replace(b"{{" + key.encode() + b"}}", html.escape(val).encode())
        extra = {"Content-Security-Policy": CSP}
        extra["Cache-Control"] = "no-cache" if page or ext == ".html" else "public, max-age=300"
        self.send_body(200, body, STATIC_TYPES[ext], extra)

    # --- account -----------------------------------------------------------
    def api_me(self, qs):
        u = self.current_user()
        if not u:
            return self.json(200, {"user": None})
        self.json(200, {"user": {"callsign": u["callsign"], "name": u["name"] or "", "is_admin": bool(u["is_admin"]),
                                 "must_change": bool(u["must_change"])}})

    def api_register(self, qs):
        ip = self.client_ip()
        self.limit(f"reg:{ip}", 6, 3600)
        d = self.body()
        call = norm_call(d.get("callsign"))
        pw = d.get("password")
        if not call or "/" in call:
            raise ApiError(400, "Enter your callsign without a / suffix.")
        if not pw_ok(pw):
            raise ApiError(400, "Password must be at least 8 characters.")
        if db.one("SELECT 1 FROM users WHERE callsign=?", (call,)):
            raise ApiError(409, "That callsign already has an account. Sign in, or ask the admin to reset it.")
        info = lookup(call)
        if info is None:
            raise ApiError(503, "The FCC lookup service isn't answering. Try again in a few minutes.")
        if not info.get("valid"):
            raise ApiError(400, f"{call} isn't an active US license in the FCC database. "
                                "Non-US operators: ask the site admin to add your account.")
        uid = db.run("INSERT INTO users(callsign,name,pw,created) VALUES(?,?,?,?)",
                     (call, info.get("name"), hash_pw(pw), now_ts()))
        t = new_session(uid)
        self.json(200, {"ok": True, "name": info.get("name")},
                  {"Set-Cookie": self.session_cookie(t, SESSION_DAYS * 86400)})

    def api_login(self, qs):
        ip = self.client_ip()
        d = self.body()
        call = norm_call(d.get("callsign")) or ""
        pw = d.get("password") or ""
        self.limit(f"login-ip:{ip}", 30, 900)
        self.limit(f"login-call:{call}", 10, 900)
        u = db.one("SELECT * FROM users WHERE callsign=?", (call,)) if call else None
        if not u:
            dummy_check(pw)
            raise ApiError(401, "Callsign or password is wrong.")
        if not check_pw(pw, u["pw"]):
            raise ApiError(401, "Callsign or password is wrong.")
        if u["disabled"]:
            raise ApiError(403, "This account is disabled.")
        t = new_session(u["id"])
        db.run("DELETE FROM sessions WHERE expires<?", (now_ts(),))
        self.json(200, {"ok": True, "must_change": bool(u["must_change"])},
                  {"Set-Cookie": self.session_cookie(t, SESSION_DAYS * 86400)})

    def api_logout(self, qs):
        t = self.cookies().get(COOKIE)
        if t:
            db.run("DELETE FROM sessions WHERE token=?", (tok_hash(t),))
        self.json(200, {"ok": True}, {"Set-Cookie": self.session_cookie("", 0)})

    def api_password(self, qs):
        u = self.need_user(allow_temp=True)
        self.limit(f"pw:{u['id']}", 10, 900)
        d = self.body()
        if not check_pw(d.get("old") or "", u["pw"]):
            raise ApiError(400, "Current password is wrong.")
        if not pw_ok(d.get("new")):
            raise ApiError(400, "New password must be at least 8 characters.")
        if d["new"] == d["old"]:
            raise ApiError(400, "Choose a password different from the current one.")
        db.run("UPDATE users SET pw=?, must_change=0 WHERE id=?", (hash_pw(d["new"]), u["id"]))
        t = self.cookies().get(COOKIE)
        db.run("DELETE FROM sessions WHERE user_id=? AND token<>?", (u["id"], tok_hash(t or "")))
        self.json(200, {"ok": True})

    def api_lookup(self, qs, call):
        self.limit(f"lookup:{self.client_ip()}", 40, 300)
        c = norm_call(call)
        if not c:
            raise ApiError(400, "That doesn't look like a callsign.")
        info = lookup(c)
        if info is None:
            return self.json(200, {"callsign": c, "valid": None})
        self.json(200, {"callsign": c, **info})

    # --- admin -------------------------------------------------------------
    def need_admin(self):
        u = self.need_user()
        if not u["is_admin"]:
            raise ApiError(403, "Admins only.")
        return u

    def api_admin_users(self, qs):
        self.need_admin()
        rows = db.all("SELECT u.*, (SELECT COUNT(*) FROM nets WHERE ncs_id=u.id) AS nets FROM users u ORDER BY callsign")
        self.json(200, {"users": [
            {"id": r["id"], "callsign": r["callsign"], "name": r["name"] or "", "is_admin": bool(r["is_admin"]),
             "disabled": bool(r["disabled"]), "must_change": bool(r["must_change"]), "created": iso(r["created"]),
             "nets": r["nets"]} for r in rows]})

    def api_admin_add(self, qs):
        self.need_admin()
        d = self.body()
        call = norm_call(d.get("callsign"))
        if not call or "/" in call:
            raise ApiError(400, "Enter a callsign without a / suffix.")
        if db.one("SELECT 1 FROM users WHERE callsign=?", (call,)):
            raise ApiError(409, "That callsign already has an account.")
        pw = temp_password()
        db.run("INSERT INTO users(callsign,name,pw,must_change,created) VALUES(?,?,?,1,?)",
               (call, clean(d.get("name"), 80), hash_pw(pw), now_ts()))
        self.json(200, {"ok": True, "temp_password": pw})

    def api_admin_user(self, qs, uid):
        me = self.need_admin()
        u = db.one("SELECT * FROM users WHERE id=?", (int(uid),))
        if not u:
            raise ApiError(404, "No such user.")
        action = self.body().get("action")
        if u["id"] == me["id"] and action in ("disable", "unadmin"):
            raise ApiError(400, "You can't do that to your own account.")
        out = {"ok": True}
        if action == "reset":
            pw = temp_password()
            db.run("UPDATE users SET pw=?, must_change=1 WHERE id=?", (hash_pw(pw), u["id"]))
            db.run("DELETE FROM sessions WHERE user_id=?", (u["id"],))
            out["temp_password"] = pw
        elif action == "disable":
            db.run("UPDATE users SET disabled=1 WHERE id=?", (u["id"],))
            db.run("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        elif action == "enable":
            db.run("UPDATE users SET disabled=0 WHERE id=?", (u["id"],))
        elif action == "admin":
            db.run("UPDATE users SET is_admin=1 WHERE id=?", (u["id"],))
        elif action == "unadmin":
            db.run("UPDATE users SET is_admin=0 WHERE id=?", (u["id"],))
        else:
            raise ApiError(400, "Unknown action.")
        self.json(200, out)

    # --- nets --------------------------------------------------------------
    def api_nets(self, qs):
        close_stale_nets()
        active = []
        for n in db.all("SELECT * FROM nets WHERE status='open' ORDER BY started DESC"):
            c = db.one("SELECT COUNT(*) AS total, SUM(state<>'done') AS waiting FROM entries WHERE net_id=?", (n["id"],))
            active.append({**net_json(n), "total": c["total"], "waiting": c["waiting"] or 0,
                           "watching": broker.count(n["id"])})
        recent = []
        for n in db.all("SELECT * FROM nets WHERE status='closed' ORDER BY closed DESC LIMIT 25"):
            c = db.one("SELECT COUNT(*) AS total FROM entries WHERE net_id=?", (n["id"],))
            recent.append({**net_json(n), "total": c["total"]})
        self.json(200, {"active": active, "recent": recent, "modes": MODES})

    def api_net_create(self, qs):
        u = self.need_user()
        self.limit(f"netcreate:{u['id']}", 10, 3600)
        d = self.body()
        name = clean(d.get("name"), 80)
        if not name:
            raise ApiError(400, "Give the net a name.")
        mode = d.get("mode") if d.get("mode") in MODES else "FM"
        nid = db.run("INSERT INTO nets(id,name,freq,mode,offset,tone,ncs_id,ncs_call,started) VALUES("
                     "1+MAX((SELECT COALESCE(MAX(id),0) FROM nets),"
                     "COALESCE((SELECT value FROM meta WHERE key='last_net'),0)),?,?,?,?,?,?,?,?)",
                     (name, clean(d.get("freq"), 24), mode, clean(d.get("offset"), 24), clean(d.get("tone"), 24),
                      u["id"], u["callsign"], now_ts()))
        changed(nid)
        self.json(200, {"ok": True, "id": nid})

    def api_net(self, qs, nid):
        n = self.get_net(int(nid))
        user = self.current_user()
        if user and user["must_change"]:
            user = None  # a temporary password only gets the public view
        toks = [t for t in (qs.get("req", [""])[0].split(",")) if re.match(r"^[A-Za-z0-9_-]{8,64}$", t)][:10]
        self.json(200, net_state(n, user, toks))

    def api_net_close(self, qs, nid):
        _, n = self.ncs_net(int(nid))
        close_net(n["id"])
        self.json(200, {"ok": True})

    def api_net_delete(self, qs, nid):
        u = self.need_admin()
        n = self.get_net(int(nid))
        delete_net(n["id"])
        log.info("net %s (%s) deleted by %s", n["id"], n["name"], u["callsign"])
        self.json(200, {"ok": True})

    def _add_entry(self, net_id, call, name, location, grid, opclass, statuses, note):
        dup = db.one("SELECT state FROM entries WHERE net_id=? AND callsign=?", (net_id, call))
        if dup:
            raise ApiError(409, f"{call} is already on the roster" +
                           (" — use Re-check." if dup["state"] == "done" else "."))
        t = now_ts()
        return db.run("INSERT INTO entries(net_id,callsign,name,location,grid,opclass,statuses,note,added,queued) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (net_id, call, name, location, grid, opclass, json.dumps(statuses), note, t, t))

    def api_entry_add(self, qs, nid):
        _, n = self.ncs_net(int(nid))
        d = self.body()
        call = norm_call(d.get("callsign"))
        if not call:
            raise ApiError(400, "That doesn't look like a callsign.")
        name, loc = clean(d.get("name"), 80), clean(d.get("location"), 80)
        grid, opclass = clean(d.get("grid"), 8), clean(d.get("opclass"), 20)
        if not name and not loc:
            info = lookup(call) or {}
            if info.get("valid"):
                name, loc, grid, opclass = info["name"], info["location"], info["grid"], info["opclass"]
        eid = self._add_entry(n["id"], call, name, loc, grid, opclass, norm_statuses(d.get("statuses")),
                              clean(d.get("note"), 200))
        db.run("UPDATE requests SET state='accepted' WHERE net_id=? AND callsign=? AND state='pending'", (n["id"], call))
        changed(n["id"])
        self.json(200, {"ok": True, "id": eid})

    def api_entry_action(self, qs, nid, eid):
        d = self.body()
        action = d.get("action")
        n = self.get_net(int(nid))
        if action == "remove" and n["status"] != "open":
            self.need_admin()  # past logs: admins only
        else:
            _, n = self.ncs_net(int(nid))
        e = db.one("SELECT * FROM entries WHERE id=? AND net_id=?", (int(eid), n["id"]))
        if not e:
            raise ApiError(404, "That station isn't on the roster.")
        t = now_ts()
        if action == "done":
            db.run("UPDATE entries SET state='done', done=? WHERE id=?", (t, e["id"]))
            if n["talking"] == e["id"]:
                db.run("UPDATE nets SET talking=NULL WHERE id=?", (n["id"],))
        elif action == "recheck":
            if e["state"] != "done":
                raise ApiError(409, "Station hasn't had its turn yet.")
            db.run("UPDATE entries SET state='recheck', rechecks=rechecks+1, queued=?, done=NULL WHERE id=?",
                   (t, e["id"]))
        elif action == "undo":
            # Put a station marked done by mistake back where it was.
            if e["state"] != "done":
                raise ApiError(409, "Nothing to undo.")
            db.run("UPDATE entries SET state=?, done=NULL WHERE id=?",
                   ("recheck" if e["rechecks"] else "waiting", e["id"]))
        elif action == "talking":
            if e["state"] == "done":
                raise ApiError(409, "Station already had its turn.")
            db.run("UPDATE nets SET talking=? WHERE id=?", (e["id"], n["id"]))
        elif action == "untalk":
            db.run("UPDATE nets SET talking=NULL WHERE id=? AND talking=?", (n["id"], e["id"]))
        elif action == "edit":
            db.run("UPDATE entries SET name=?, location=?, statuses=?, note=? WHERE id=?",
                   (clean(d.get("name"), 80), clean(d.get("location"), 80),
                    json.dumps(norm_statuses(d.get("statuses"))),
                    clean(d["note"], NOTE_MAX) if "note" in d else e["note"], e["id"]))
        elif action == "note":
            db.run("UPDATE entries SET note=? WHERE id=?", (clean(d.get("note"), NOTE_MAX), e["id"]))
        elif action == "remove":
            db.run("DELETE FROM entries WHERE id=?", (e["id"],))
            if n["talking"] == e["id"]:
                db.run("UPDATE nets SET talking=NULL WHERE id=?", (n["id"],))
        else:
            raise ApiError(400, "Unknown action.")
        changed(n["id"])
        self.json(200, {"ok": True})

    def api_request_add(self, qs, nid):
        n = self.get_net(int(nid))
        if n["status"] != "open":
            raise ApiError(409, "This net is closed.")
        ip = self.client_ip()
        self.limit(f"req:{ip}", 6, 600)
        d = self.body()
        call = norm_call(d.get("callsign"))
        if not call:
            raise ApiError(400, "That doesn't look like a callsign.")
        if db.one("SELECT 1 FROM entries WHERE net_id=? AND callsign=?", (n["id"], call)):
            raise ApiError(409, f"{call} is already on the roster.")
        if db.one("SELECT 1 FROM requests WHERE net_id=? AND callsign=? AND state='pending'", (n["id"], call)):
            raise ApiError(409, f"{call} already has a request waiting.")
        with chat_lock:
            if is_muted(n["id"], call, ip):
                raise ApiError(403, "Net control has muted you for this net.")
        info = lookup(call) or {}
        tok = secrets.token_urlsafe(12)
        db.run("INSERT INTO requests(net_id,token,callsign,name,location,grid,opclass,statuses,note,created) "
               "VALUES(?,?,?,?,?,?,?,?,?,?)",
               (n["id"], tok, call, info.get("name", ""), info.get("location", ""), info.get("grid", ""),
                info.get("opclass", ""), json.dumps(norm_statuses(d.get("statuses"))), clean(d.get("note"), 200),
                now_ts()))
        changed(n["id"])
        self.json(200, {"ok": True, "token": tok})

    def api_request_action(self, qs, nid, rid):
        _, n = self.ncs_net(int(nid))
        r = db.one("SELECT * FROM requests WHERE id=? AND net_id=? AND state='pending'", (int(rid), n["id"]))
        if not r:
            raise ApiError(404, "That request is gone.")
        action = self.body().get("action")
        if action == "accept":
            self._add_entry(n["id"], r["callsign"], r["name"], r["location"], r["grid"], r["opclass"],
                            json.loads(r["statuses"]), r["note"])
            db.run("UPDATE requests SET state='accepted' WHERE id=?", (r["id"],))
        elif action == "dismiss":
            db.run("UPDATE requests SET state='dismissed' WHERE id=?", (r["id"],))
        else:
            raise ApiError(400, "Unknown action.")
        changed(n["id"])
        self.json(200, {"ok": True})

    # --- chat --------------------------------------------------------------
    def api_chat(self, qs, nid):
        n = self.get_net(int(nid))
        if n["status"] != "open":
            raise ApiError(409, "This net is closed.")
        ip = self.client_ip()
        self.limit(f"chat:{ip}", 12, 30)
        d = self.body()
        text = clean(d.get("text"), 500)
        if not text:
            raise ApiError(400, "Type a message first.")
        u = self.need_user() if self.current_user() else None
        if u:
            call, verified = u["callsign"], True
        else:
            call, verified = norm_call(d.get("callsign")), False
            if not call:
                raise ApiError(400, "Enter your callsign to chat.")
            if db.one("SELECT 1 FROM users WHERE callsign=?", (call.split("/")[0],)):
                raise ApiError(403, f"{call} has an account here — sign in to chat as {call}.")
        with chat_lock:
            if is_muted(n["id"], call, ip):
                raise ApiError(403, "Net control has muted you for this net.")
            chat_seq[0] += 1
            msg = {"id": chat_seq[0], "callsign": call, "verified": verified, "ncs": call == n["ncs_call"],
                   "text": text, "ts": iso(now_ts()), "_ip": ip}
            chats.setdefault(n["id"], deque(maxlen=CHAT_KEEP)).append(msg)
        broker.publish(n["id"], "chat", public_msg(msg))
        self.json(200, {"ok": True})

    def api_chat_delete(self, qs, nid, mid):
        _, n = self.ncs_net(int(nid))
        with chat_lock:
            d = chats.get(n["id"])
            if d:
                keep = [m for m in d if m["id"] != int(mid)]
                d.clear()
                d.extend(keep)
        broker.publish(n["id"], "chatdel", {"id": int(mid)})
        self.json(200, {"ok": True})

    def api_mute(self, qs, nid):
        _, n = self.ncs_net(int(nid))
        d = self.body()
        call = norm_call(d.get("callsign"))
        if not call:
            raise ApiError(400, "Bad callsign.")
        if call == n["ncs_call"]:
            raise ApiError(400, "You can't mute yourself.")
        with chat_lock:
            m = mutes.setdefault(n["id"], {})
            if d.get("mute", True):
                # Remember the IPs a guest chatted from so a new typed callsign doesn't get around the mute.
                ips = {x["_ip"] for x in chats.get(n["id"], ()) if x["callsign"] == call and not x["verified"]}
                m.setdefault(call, set()).update(ips)
                d2 = chats.get(n["id"])
                if d2:
                    keep = [x for x in d2 if x["callsign"] != call]
                    d2.clear()
                    d2.extend(keep)
            else:
                m.pop(call, None)
                if not m:
                    mutes.pop(n["id"], None)
        broker.publish(n["id"], "chatreload", {})
        changed(n["id"])
        self.json(200, {"ok": True})

    # --- export and live stream --------------------------------------------
    def api_export(self, qs, nid):
        n = self.get_net(int(nid))
        tzname = qs.get("tz", ["UTC"])[0]
        tz = timezone.utc
        if ZoneInfo and re.match(r"^[A-Za-z_+\-/0-9]{1,64}$", tzname):
            try:
                tz = ZoneInfo(tzname)
            except Exception:
                tzname = "UTC"
        else:
            tzname = "UTC"

        def fmt(ts):
            return datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d %H:%M:%S") if ts else ""

        buf = io.StringIO()
        out = csv.writer(buf)

        class w:  # every row goes through csv_safe
            @staticmethod
            def writerow(row):
                out.writerow([csv_safe(c) for c in row])

        w.writerow(["Net", n["name"]])
        w.writerow(["Frequency", f"{n['freq']} {n['mode']} {n['offset']} {n['tone']}".strip()])
        w.writerow(["Net control", n["ncs_call"]])
        w.writerow(["Started", fmt(n["started"]), tzname])
        w.writerow(["Closed", fmt(n["closed"]), tzname])
        w.writerow([])
        w.writerow(["#", "Callsign", "Name", "Location", "Grid", "Class", "Check-in type", "Note",
                    f"Checked in ({tzname})", f"Turn done ({tzname})", "Re-checks"])
        rows = db.all("SELECT * FROM entries WHERE net_id=? ORDER BY added, id", (n["id"],))
        for i, e in enumerate(rows, 1):
            w.writerow([i, e["callsign"], e["name"], e["location"], e["grid"], e["opclass"],
                        "; ".join(STATUS_LABELS[s] for s in json.loads(e["statuses"])), e["note"],
                        fmt(e["added"]), fmt(e["done"]), e["rechecks"]])
        fname = re.sub(r"[^A-Za-z0-9]+", "-", n["name"]).strip("-")[:40] or "net"
        day = datetime.fromtimestamp(n["started"], tz).strftime("%Y-%m-%d")
        self.send_body(200, buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8",
                       {"Content-Disposition": f'attachment; filename="{fname}-{day}.csv"', "Cache-Control": "no-store"})

    def api_events(self, qs, nid):
        net_id = int(nid)
        if net_id != 0:
            self.get_net(net_id)
        ip = self.client_ip()
        with sse_lock:
            if sse_per_ip.get(ip, 0) >= 12:
                raise ApiError(429, "Too many open connections.")
            sse_per_ip[ip] = sse_per_ip.get(ip, 0) + 1
        q = broker.subscribe(net_id)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.flush()
            if net_id:
                broker.publish(net_id, "watch", {"n": broker.count(net_id)})
            while True:
                try:
                    ev, data = q.get(timeout=20)
                    self.wfile.write(f"event: {ev}\ndata: {data}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            broker.unsubscribe(net_id, q)
            with sse_lock:
                sse_per_ip[ip] -= 1
                if sse_per_ip[ip] <= 0:
                    del sse_per_ip[ip]
            if net_id:
                broker.publish(net_id, "watch", {"n": broker.count(net_id)})


A = PREFIX + "/api"
ROUTES = [(m, re.compile("^" + p + "$"), f) for m, p, f in [
    ("GET", A + r"/me", Handler.api_me),
    ("POST", A + r"/register", Handler.api_register),
    ("POST", A + r"/login", Handler.api_login),
    ("POST", A + r"/logout", Handler.api_logout),
    ("POST", A + r"/account/password", Handler.api_password),
    ("GET", A + r"/lookup/([A-Za-z0-9/]{1,16})", Handler.api_lookup),
    ("GET", A + r"/admin/users", Handler.api_admin_users),
    ("POST", A + r"/admin/users", Handler.api_admin_add),
    ("POST", A + r"/admin/users/(\d+)", Handler.api_admin_user),
    ("GET", A + r"/nets", Handler.api_nets),
    ("POST", A + r"/nets", Handler.api_net_create),
    ("GET", A + r"/nets/(\d+)", Handler.api_net),
    ("GET", A + r"/nets/(\d+)/events", Handler.api_events),
    ("GET", A + r"/nets/(\d+)/export\.csv", Handler.api_export),
    ("POST", A + r"/nets/(\d+)/close", Handler.api_net_close),
    ("POST", A + r"/nets/(\d+)/delete", Handler.api_net_delete),
    ("POST", A + r"/nets/(\d+)/entries", Handler.api_entry_add),
    ("POST", A + r"/nets/(\d+)/entries/(\d+)", Handler.api_entry_action),
    ("POST", A + r"/nets/(\d+)/requests", Handler.api_request_add),
    ("POST", A + r"/nets/(\d+)/requests/(\d+)", Handler.api_request_action),
    ("POST", A + r"/nets/(\d+)/chat", Handler.api_chat),
    ("POST", A + r"/nets/(\d+)/chat/(\d+)/delete", Handler.api_chat_delete),
    ("POST", A + r"/nets/(\d+)/mute", Handler.api_mute),
]]


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64


def backup(folder, keep):
    """Write a consistent copy of the live database, check it, and keep the newest `keep` copies."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    final = os.path.join(folder, datetime.now().strftime("nets-%Y%m%d-%H%M%S.db"))
    tmp = final + ".partial"
    try:
        dst = sqlite3.connect(tmp)
        with db.lock:
            db.conn.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.close()
        os.chmod(tmp, 0o600)
        check_file(tmp)
        os.replace(tmp, final)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    old = sorted(f for f in os.listdir(folder) if re.match(r"^nets-\d{8}-\d{6}\.db$", f))
    for f in old[:-max(keep, 1)]:
        os.remove(os.path.join(folder, f))
    return final


def check_file(path):
    """Exit unless path is an undamaged nets-web database."""
    try:
        c = sqlite3.connect("file:" + urllib.parse.quote(os.path.abspath(path)) + "?mode=ro", uri=True)
        ok = c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        c.close()
    except sqlite3.Error as e:
        sys.exit(f"{path}: not a usable database ({e})")
    if not ok or not {"users", "nets", "entries"} <= tables:
        sys.exit(f"{path}: damaged, or not a nets-web database")


def cli(argv):
    """Usage: server.py COMMAND
    create-admin CALL [NAME]   make the first admin account; prints a temporary password
    make-admin CALL            give an existing account admin rights
    reset-password CALL        set a temporary password and sign the account out
    list-users                 list accounts
    backup FOLDER [KEEP]       save a copy of the database, keeping the newest KEEP (default 14)"""
    cmd = argv[0]
    if cmd == "list-users":
        for r in db.all("SELECT callsign,name,is_admin,disabled FROM users ORDER BY callsign"):
            print(r["callsign"], r["name"] or "", "admin" if r["is_admin"] else "", "disabled" if r["disabled"] else "")
    elif cmd == "backup" and len(argv) in (2, 3):
        print("Saved", backup(argv[1], int(argv[2]) if len(argv) == 3 else 14))
    elif cmd == "create-admin" and len(argv) >= 2:
        call = norm_call(argv[1])
        if not call or "/" in call:
            sys.exit("That doesn't look like a callsign.")
        if db.one("SELECT 1 FROM users WHERE callsign=?", (call,)):
            sys.exit(f"{call} already has an account. If it isn't yours, run reset-password {call} first. "
                     f"Then run make-admin {call}.")
        pw = temp_password()
        db.run("INSERT INTO users(callsign,name,pw,is_admin,must_change,created) VALUES(?,?,?,1,1,?)",
               (call, clean(" ".join(argv[2:]), 80), hash_pw(pw), now_ts()))
        print(f"Admin account {call} created. Temporary password: {pw}")
    elif cmd in ("reset-password", "make-admin") and len(argv) == 2:
        call = argv[1].upper()
        u = db.one("SELECT id FROM users WHERE callsign=?", (call,))
        if not u:
            sys.exit(f"No account for {call}")
        if cmd == "make-admin":
            db.run("UPDATE users SET is_admin=1 WHERE id=?", (u["id"],))
            print(f"{call} is now an admin")
        else:
            pw = temp_password()
            db.run("UPDATE users SET pw=?, must_change=1 WHERE id=?", (hash_pw(pw), u["id"]))
            db.run("DELETE FROM sessions WHERE user_id=?", (u["id"],))
            print(f"Temporary password for {call}: {pw}")
    else:
        sys.exit(cli.__doc__)


def main():
    global db
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if sys.argv[1:2] == ["check"] and len(sys.argv) == 3:
        check_file(sys.argv[2])
        return print("OK")
    if sys.argv[1:2] == ["backup"] and not os.path.isfile(DB_PATH):
        sys.exit(f"No database at {DB_PATH}")
    db = DB(DB_PATH)
    if len(sys.argv) > 1:
        return cli(sys.argv[1:])
    db.run("UPDATE nets SET talking=talking")  # touch DB early so permission errors show at start
    srv = Server((HOST, PORT), Handler)
    log.info("nets-web %s listening on http://%s:%d%s/ (db %s)", VERSION, HOST, PORT, PREFIX, DB_PATH)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
