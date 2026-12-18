import unittest, threading, json, os, tempfile, urllib.request, urllib.error, http.cookiejar, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["MIRA_DB"] = os.path.join(tempfile.mkdtemp(), "t.db"); os.environ["MIRA_RATE_LIMIT"] = "500"; os.environ["MIRA_AUTH_LIMIT"] = "500"
import config, db, app
from http.server import ThreadingHTTPServer
U = "http://127.0.0.1:8766"

def client():
    jar = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    def call(path, data=None, headers=None):
        h = {"Content-Type": "application/json"} if data is not None else {}
        h.update(headers or {})
        r = urllib.request.Request(U + path, json.dumps(data).encode() if data is not None else None, h)
        try:
            x = op.open(r); return x.status, json.loads(x.read() or b"null")
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"null")
    call.op = op
    return call

class T(unittest.TestCase):
    @classmethod
    def setUpClass(c):
        db.init(); c.srv = ThreadingHTTPServer(("127.0.0.1", 8766), app.H)
        threading.Thread(target=c.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(c): c.srv.shutdown()
    def test_requires_login(self):
        a = client(); self.assertEqual(a("/api/needs?district=1")[0], 401); self.assertEqual(a("/api/budget")[0], 401)
    def test_register_validation(self):
        a = client()
        self.assertEqual(a("/api/auth/register", {"name": "س", "email": "bad", "password": "123"})[0], 400)
        self.assertEqual(a("/api/auth/login", {"email": "no@x.com", "password": "12345678"})[0], 400)
    def test_flow_and_isolation(self):
        a, b = client(), client()
        self.assertEqual(a("/api/auth/register", {"name": "أحمد", "email": "a@x.com", "password": "password1234"})[0], 200)
        me = a("/api/auth/me")[1]; code = me["household"]["invite_code"]
        self.assertEqual(b("/api/auth/register", {"name": "سارة", "email": "b@x.com", "password": "password2345"})[0], 200)
        n = a("/api/needs?district=1")[1]; self.assertGreater(len(n), 30); pid = n[0]["id"]
        self.assertEqual(a("/api/needs_save", {"changes": [{"product_id": pid, "selected": False, "on_hand": 3, "qty": 9}]})[0], 200)
        x = [i for i in a("/api/needs?district=1")[1] if i["id"] == pid][0]; self.assertEqual((x["selected"], x["on_hand"], x["qty"]), (0, 3, 9))
        y = [i for i in b("/api/needs?district=1")[1] if i["id"] == pid][0]; self.assertEqual(y["selected"], 1)
        c = client(); self.assertEqual(c("/api/auth/register", {"name": "خالد", "email": "c@x.com", "password": "password3456", "invite": code})[0], 200)
        z = [i for i in c("/api/needs?district=1")[1] if i["id"] == pid][0]; self.assertEqual(z["on_hand"], 3)
        self.assertEqual(len(c("/api/auth/me")[1]["members"]), 2)
        pl = a("/api/plan?district=1&fuel=1.2&km=1:9")[1]
        self.assertGreater(pl["count"], 20); self.assertEqual(len(pl["reminders"]), 3); self.assertEqual(pl["fuel_per_km"], 1.2)
        self.assertEqual([s for s in pl["stores_km"] if s["store_id"] == 1][0]["km"], 9)
        self.assertTrue(pl["dual"]["verdict"]); self.assertLessEqual(pl["dual"]["grand"], pl["best_single"]["grand"] + pl["dual"]["extra_trip_vs_single"] + 1000)
        self.assertNotIn("price", pl["reminders"][0]["items"][0] if pl["reminders"][0]["items"] else {})
        self.assertEqual(a("/api/auth/logout", {})[0], 200); self.assertEqual(a("/api/auth/me")[0], 401)
        self.assertEqual(a("/api/auth/login", {"email": "a@x.com", "password": "password1234"})[0], 200)
    def test_catalog_size(self): self.assertGreaterEqual(len(db.CATALOG), 65)
    def test_recovery_and_backup(self):
        a = client(); s, r = a("/api/auth/register", {"name": "منى", "email": "m@x.com", "password": "password1234"}); self.assertEqual(s, 200)
        code = r["recovery"]; self.assertRegex(code, r"^[A-Z0-9]{4}(-[A-Z0-9]{4}){3}$")
        n = a("/api/needs?district=1")[1]; pid = n[3]["id"]
        a("/api/needs_save", {"changes": [{"product_id": pid, "qty": 7, "on_hand": 2}]}); a("/api/budget", {"amount": 1500}); a("/api/purchase", {"amount": 120, "who": "منى", "store_id": 1})
        bk = a("/api/backup")[1]; self.assertEqual(bk["app"], "mira"); self.assertEqual(len(bk["purchases"]), 1)
        a("/api/needs_save", {"changes": [{"product_id": pid, "qty": 1, "on_hand": 0}]}); a("/api/budget", {"amount": 5})
        self.assertEqual(a("/api/restore", bk)[0], 200)
        x = [i for i in a("/api/needs?district=1")[1] if i["id"] == pid][0]; self.assertEqual((x["qty"], x["on_hand"]), (7, 2)); self.assertEqual(a("/api/budget")[1]["budget"], 1500)
        self.assertEqual(a("/api/restore", {"app": "x"})[0], 400)
        b = client(); self.assertEqual(b("/api/auth/reset", {"email": "m@x.com", "recovery": "AAAA-AAAA-AAAA-AAAA", "password": "newpass12345"})[0], 400)
        s, r2 = b("/api/auth/reset", {"email": "m@x.com", "recovery": code.lower(), "password": "newpass12345"}); self.assertEqual(s, 200); self.assertNotEqual(r2["recovery"], code)
        self.assertEqual(client()("/api/auth/login", {"email": "m@x.com", "password": "password1234"})[0], 400)
        self.assertEqual(client()("/api/auth/login", {"email": "m@x.com", "password": "newpass12345"})[0], 200)
        self.assertEqual(b("/api/auth/reset", {"email": "m@x.com", "recovery": code, "password": "zzzzzzzz123"})[0], 400)
    def test_import_guard_holds_big_jumps(self):
        a = client(); self.assertEqual(a("/api/auth/register", {"name": "مالك", "email": "own@x.com", "password": "ownerpass123"})[0], 200)
        K = {"X-Admin-Key": config.ADMIN_KEY}; n = a("/api/admin/prices", None, K)
        row = n[1][0]; p = row["price"]
        csvtxt = f"product,store,price,offer\n{row['product']},{row['store']},{p*0.1:.2f},0\n".encode()
        r = urllib.request.Request(U + "/api/admin/import", csvtxt, {**K, "Content-Type": "text/csv"}, method="POST")
        res = json.loads(a.op.open(r).read()); self.assertEqual((res["imported"], res["held_for_review"]), (0, 1))
        now = [x for x in a("/api/admin/prices", None, K)[1] if x["product"] == row["product"] and x["store"] == row["store"]][0]; self.assertEqual(now["price"], p)
        sub = a("/api/admin/submissions", None, K)[1]; self.assertTrue(any(s["nick"] == "استيراد آلي" for s in sub))
        ok = f"product,store,price,offer\n{row['product']},{row['store']},{p*1.1:.2f},0\n".encode()
        r = urllib.request.Request(U + "/api/admin/import", ok, {**K, "Content-Type": "text/csv"}, method="POST")
        self.assertEqual(json.loads(a.op.open(r).read())["imported"], 1)
    def test_product_detail_and_gzip(self):
        a = client(); st, d = a("/api/product?id=1"); self.assertEqual(st, 200)
        self.assertIn("offers", d); self.assertGreaterEqual(len(d["offers"]), 1)
        self.assertEqual(d["min"], d["offers"][0]["price"])
        self.assertEqual(a("/api/product?id=999999")[0], 404); self.assertEqual(a("/api/product?id=x")[0], 400)
        import gzip
        r = urllib.request.Request(U + "/api/meta", headers={"Accept-Encoding": "gzip"})
        x = urllib.request.urlopen(r); self.assertEqual(x.headers.get("Content-Encoding"), "gzip")
        self.assertIn("stores", json.loads(gzip.decompress(x.read())))
        y = urllib.request.urlopen(U + "/api/meta"); self.assertIsNone(y.headers.get("Content-Encoding")); self.assertIn("stores", json.loads(y.read()))
    def test_admin_requires_key(self): self.assertEqual(client()("/api/admin/prices")[0], 403)
    def test_health(self): self.assertEqual(client()("/healthz")[1]["status"], "ok")
if __name__ == "__main__": unittest.main()
