"""End-to-end tests. Run from the project folder:  python3 -m unittest discover tests

Each test class starts the real server with a temporary database and a fake callsign lookup.
"""
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "server.py")


class Client:
    def __init__(self, base):
        self.base, self.cookie, self.set_cookie = base, "", ""

    def __call__(self, path, body=None, headers=None):
        h = {"X-Nets": "1", "Cookie": self.cookie, **(headers or {})}
        data = None if body is None else json.dumps(body).encode()
        try:
            r = urllib.request.urlopen(urllib.request.Request(self.base + path, data, h), timeout=5)
        except urllib.error.HTTPError as e:
            r = e
        with r:
            raw = r.read().decode("utf-8-sig")
            c = r.headers.get("Set-Cookie")
            if c:
                self.set_cookie, self.cookie = c, c.split(";")[0]
            isjson = "json" in r.headers.get("Content-Type", "")
            return r.status, json.loads(raw) if isjson else raw


class Base(unittest.TestCase):
    path = "/"
    prefix = ""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = cls.tmp.name
        for call in ("T1AA", "T2BB", "T6FF"):
            with open(os.path.join(t, call + ".json"), "w") as f:
                json.dump({"status": "VALID", "name": "TEST OPERATOR", "address": {"line2": "TESTVILLE, TX 00000"},
                           "location": {"gridsquare": "AA00aa"}, "current": {"operClass": "EXTRA"}}, f)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        cls.db = os.path.join(t, "nets.db")
        cls.env = {**os.environ, "NETS_PORT": str(port), "NETS_HOST": "127.0.0.1", "NETS_DB": cls.db,
                   "NETS_BASE_PATH": cls.path, "NETS_SITE_NAME": "Club <A&B>", "NETS_HOME_URL": "",
                   "NETS_COOKIE_SECURE": "1", "NETS_LOOKUP_URL": f"file://{t}/{{}}.json",
                   "PYTHONDONTWRITEBYTECODE": "1"}
        cls.log = open(os.path.join(t, "log"), "w")
        cls.proc = subprocess.Popen([sys.executable, SERVER], env=cls.env, stderr=cls.log)
        cls.url = f"http://127.0.0.1:{port}{cls.prefix}"
        for _ in range(50):
            try:
                urllib.request.urlopen(cls.url + "/api/me", timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait()
        cls.log.close()
        cls.tmp.cleanup()

    def cli(self, *args, ok=True):
        r = subprocess.run([sys.executable, SERVER, *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        return r.stdout + r.stderr


class AtRoot(Base):
    def test_page_uses_settings(self):
        status, page = Client(self.url)("/")
        self.assertEqual(status, 200)
        self.assertNotIn("{{", page)
        self.assertIn(f'src="{self.prefix}/static/app.js', page)
        self.assertIn("Club &lt;A&amp;B&gt;", page)
        self.assertEqual(Client(self.url)("/static/app.js")[0], 200)
        self.assertEqual(Client(self.url)("/net/1")[0], 200)

    def test_full_flow(self):
        out = self.cli("create-admin", "t9zz", "Admin", "Op")
        temp = re.search(r"password: (\S+)", out).group(1)
        self.cli("create-admin", "T9ZZ", ok=False)

        adm = Client(self.url)
        self.assertTrue(adm("/api/login", {"callsign": "T9ZZ", "password": temp})[1]["must_change"])
        self.assertIn(f"Path={self.prefix or '/'};", adm.set_cookie)
        self.assertIn("Secure", adm.set_cookie)
        # A temporary password can't be used for anything but choosing a new one.
        self.assertEqual(adm("/api/admin/users")[0], 403)
        self.assertEqual(adm("/api/nets", {"name": "x"})[0], 403)
        self.assertEqual(adm("/api/account/password", {"old": temp, "new": temp})[0], 400)
        self.assertEqual(adm("/api/account/password", {"old": temp, "new": "a-new-password"})[0], 200)
        self.assertEqual(adm("/api/admin/users")[0], 200)

        # Registering never gives admin rights.
        ncs = Client(self.url)
        self.assertEqual(ncs("/api/register", {"callsign": "T1AA", "password": "long-enough"})[0], 200)
        self.assertFalse(ncs("/api/me")[1]["user"]["is_admin"])
        self.assertEqual(ncs("/api/admin/users")[0], 403)

        nid = ncs("/api/nets", {"name": "=1+1", "freq": "146.520"})[1]["id"]
        events = []

        def listen():
            with urllib.request.urlopen(f"{self.url}/api/nets/{nid}/events", timeout=10) as s:
                for line in s:
                    if line.startswith(b"event:"):
                        events.append(line.decode().split()[1])

        threading.Thread(target=listen, daemon=True).start()
        time.sleep(0.3)
        guest = Client(self.url)
        self.assertEqual(guest(f"/api/nets/{nid}/entries", {"callsign": "T2BB"})[0], 401)
        self.assertEqual(guest(f"/api/nets/{nid}/requests", {"callsign": "T2BB", "note": "@SUM(A1)"})[0], 200)
        req = ncs(f"/api/nets/{nid}")[1]["requests"][0]
        self.assertEqual(ncs(f"/api/nets/{nid}/requests/{req['id']}", {"action": "accept"})[0], 200)
        self.assertEqual(guest(f"/api/nets/{nid}/chat", {"callsign": "T2BB", "text": "hello"})[0], 200)

        csv = guest(f"/api/nets/{nid}/export.csv")[1]
        self.assertIn("'=1+1", csv)
        self.assertIn("'@SUM(A1)", csv)
        self.assertIn("Testville, TX", csv)

        # Notes can be changed after the station's turn is done; edit leaves them alone.
        eid = ncs(f"/api/nets/{nid}")[1]["entries"][0]["id"]
        entry = f"/api/nets/{nid}/entries/{eid}"
        self.assertEqual(ncs(entry, {"action": "done"})[0], 200)
        self.assertEqual(guest(entry, {"action": "note", "note": "x"})[0], 401)
        self.assertEqual(ncs(entry, {"action": "note", "note": "late\nnote"})[0], 200)
        self.assertEqual(ncs(entry, {"action": "edit", "name": "New", "statuses": []})[0], 200)
        got = guest(f"/api/nets/{nid}")[1]["entries"][0]
        self.assertEqual((got["note"], got["name"], got["state"]), ("late note", "New", "done"))

        # Net control can remove a station from their own live net.
        extra = ncs(f"/api/nets/{nid}/entries", {"callsign": "T3CC"})[1]["id"]
        self.assertEqual(ncs(f"/api/nets/{nid}/entries/{extra}", {"action": "remove"})[0], 200)

        ncs(f"/api/nets/{nid}/close", {})
        time.sleep(0.3)
        self.assertLessEqual({"changed", "chat", "closed"}, set(events))

    def test_delete_is_admin_only(self):
        temp = re.search(r"password: (\S+)", self.cli("create-admin", "T8YY")).group(1)
        adm, ncs, guest = Client(self.url), Client(self.url), Client(self.url)
        adm("/api/login", {"callsign": "T8YY", "password": temp})
        adm("/api/account/password", {"old": temp, "new": "a-new-password"})
        self.assertEqual(ncs("/api/register", {"callsign": "T6FF", "password": "long-enough"})[0], 200)
        nid = ncs("/api/nets", {"name": "Old"})[1]["id"]
        one, two = (ncs(f"/api/nets/{nid}/entries", {"callsign": c})[1]["id"] for c in ("T4DD", "T5EE"))
        ncs(f"/api/nets/{nid}/close", {})

        # Past logs: not even the net's own net control can change them.
        for who, status in ((guest, 401), (ncs, 403)):
            self.assertEqual(who(f"/api/nets/{nid}/delete", {})[0], status)
            self.assertEqual(who(f"/api/nets/{nid}/entries/{one}", {"action": "remove"})[0], status)
        self.assertEqual(adm(f"/api/nets/{nid}/entries/{one}", {"action": "done"})[0], 409)
        self.assertEqual(adm(f"/api/nets/{nid}/entries/{one}", {"action": "remove"})[0], 200)
        self.assertEqual([e["id"] for e in guest(f"/api/nets/{nid}")[1]["entries"]], [two])

        self.assertEqual(adm(f"/api/nets/{nid}/delete", {})[0], 200)
        self.assertEqual(guest(f"/api/nets/{nid}")[0], 404)
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM entries WHERE net_id=?", (nid,)).fetchone()[0], 0)
        c.close()
        # The number isn't reused, so old links can't open a different net. Live nets can be deleted too.
        new = ncs("/api/nets", {"name": "New"})[1]["id"]
        self.assertGreater(new, nid)
        self.assertEqual(adm(f"/api/nets/{new}/delete", {})[0], 200)

    def test_cross_site_post_refused(self):
        c = Client(self.url)
        self.assertEqual(c("/api/logout", {}, {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(c("/api/logout", {}, {"X-Nets": ""})[0], 403)

    def test_backup(self):
        folder = os.path.join(self.tmp.name, "backups")
        os.makedirs(folder)
        for day in "123":
            open(os.path.join(folder, f"nets-2020010{day}-000000.db"), "w").close()
        saved = self.cli("backup", folder, "2").split()[-1]
        self.assertEqual(sorted(os.listdir(folder)), ["nets-20200103-000000.db", os.path.basename(saved)])
        self.assertIn("OK", self.cli("check", saved))
        self.cli("check", os.path.join(folder, "nets-20200103-000000.db"), ok=False)

    def test_schema_file_is_current(self):
        def tables(c):
            return sorted(r[0] for r in c.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"))
        mem = sqlite3.connect(":memory:")
        with open(os.path.join(ROOT, "schema.sql")) as f:
            mem.executescript(f.read())
        live = sqlite3.connect(self.db)
        self.assertEqual(tables(mem), tables(live))
        mem.close()
        live.close()


class AtPath(AtRoot):
    path = "nets/"
    prefix = "/nets"

    def test_outside_path_is_404(self):
        self.assertEqual(Client(self.url[:-5])("/")[0], 404)


if __name__ == "__main__":
    unittest.main()
