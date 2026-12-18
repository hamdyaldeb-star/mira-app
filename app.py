import json, csv, io, math, os, mimetypes, datetime, time, collections, hashlib, hmac, secrets, re, urllib.request, smtplib, base64
from email.message import EmailMessage
import gzip
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import config, db, matching

BASE = os.path.dirname(os.path.abspath(__file__))
HITS = collections.defaultdict(list)

def limited(key, limit):
    now = time.time(); h = [t for t in HITS[key] if now - t < 60]
    h.append(now); HITS[key] = h
    return len(h) > limit

def rows(sql, a=()):
    c = db.conn()
    try: return [dict(r) for r in c.execute(sql, a).fetchall()]
    finally: c.close()

def run(sql, a=()):
    c = db.conn()
    try:
        cur = c.execute(sql, a); c.commit(); return cur.lastrowid
    finally: c.close()

def log_price(c, pid, sid, price, src):
    """يسجّل السعر في التاريخ إذا اختلف عن آخر سعر مسجّل (بنفس الاتصال)."""
    last = c.execute("select price from price_history where product_id=? and store_id=? order by id desc limit 1", (pid, sid)).fetchone()
    if not last or abs(float(last["price"]) - float(price)) > 0.004:
        c.execute("insert into price_history(product_id,store_id,price,source) values(?,?,?,?)", (pid, sid, float(price), src))

def month_now(): return datetime.date.today().strftime("%Y-%m")

def audit(hid, uid, action, detail=""):
    try: run("insert into audit_log(household_id,user_id,action,detail) values(?,?,?,?)", (hid, uid, action, str(detail)[:200]))
    except Exception: pass

def hash_pw(pw, salt): return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
def tok_hash(t): return hashlib.sha256(t.encode()).hexdigest()
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
WEAK = {"1234567890", "0123456789", "password12", "qwerty1234", "1111111111", "1234123412", "aaaaaaaaaa"}

def check_pw(pw):
    if len(pw) < 10: raise ValueError("كلمة المرور 10 أحرف على الأقل")
    if pw.lower() in WEAK: raise ValueError("كلمة المرور شائعة جداً، اختر غيرها")

def create_session(uid):
    t = secrets.token_urlsafe(32)
    run("delete from sessions where expires<?", (time.time(),))
    run("insert into sessions(token_hash,user_id,expires) values(?,?,?)", (tok_hash(t), uid, time.time() + 30 * 86400))
    return t

def user_from_token(t):
    if not t: return None
    r = rows("select u.id,u.name,u.email,u.household_id,u.role from sessions s join users u on u.id=s.user_id where s.token_hash=? and s.expires>?", (tok_hash(t), time.time()))
    return r[0] if r else None

def me(u):
    h = rows("select id,name,invite_code from households where id=?", (u["household_id"],))[0]
    return {"id": u["id"], "name": u["name"], "email": u["email"], "role": u.get("role", "member"), "household": h,
            "members": [m["name"] for m in rows("select name from users where household_id=? order by id", (u["household_id"],))]}

ALPHA = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
def norm_code(c): return re.sub(r"[^A-Z0-9]", "", (c or "").upper())
def set_recovery(uid):
    raw = "".join(secrets.choice(ALPHA) for _ in range(16)); salt = secrets.token_hex(16)
    run("update users set recovery_salt=?, recovery_hash=? where id=?", (salt, hash_pw(raw, salt), uid))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))
def send_reset_mail(to, code):
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    resend_key = os.environ.get("RESEND_KEY", "").strip()
    subject = f"رمز استعادة كلمة المرور - {config.APP_NAME}"
    text = f"رمز استعادة كلمة المرور الخاص بك هو: {code}\nصالح لمدة 15 دقيقة. لا تشاركه مع أحد."
    if smtp_user and smtp_pass:
        host = os.environ.get("SMTP_HOST", "https://gmail.com").strip()
        port = int(os.environ.get("SMTP_PORT", "465"))
        msg = EmailMessage()
        msg["Subject"] = subject; msg["From"] = smtp_user; msg["To"] = to
        msg.set_content(text)
        with smtplib.SMTP_SSL(host, port, timeout=15) as s:
            s.login(smtp_user, smtp_pass)
            s.send_message(msg)
        return
    if resend_key:
        body = json.dumps({"from": "onboarding@resend.dev", "to": [to], "subject": subject, "text": text}).encode()
        req = urllib.request.Request("https://resend.com", data=body, headers={"Authorization": f"Bearer {resend_key}", "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15)
        return
    raise ValueError("خدمة البريد غير مهيّأة بعد، استخدم رمز الاستعادة الاحتياطي")

def forgot_send(d):
    email = (d.get("email") or "").strip().lower()
    if not EMAIL.match(email): raise ValueError("أدخل بريداً إلكترونياً صحيحاً")
    r = rows("select id,email from users where email=?", (email,))
    if r:
        uid = r[0]["id"]
        recent = rows("select count(*) c from reset_codes where user_id=? and expires>?", (uid, time.time() - 2700))[0]["c"]
        if recent >= 3: raise ValueError("تجاوزت الحد المسموح للطلبات، انتظر ساعة")
        code = f"{secrets.randbelow(900000) + 100000}"
        run("insert into reset_codes(user_id,code_hash,expires) values(?,?,?)", (uid, tok_hash(code), time.time() + 900))
        send_reset_mail(email, code)
    return {"ok": True, "msg": "إن كان البريد مسجلاً فقد أرسلنا رمز التحقق من 6 أرقام"}

def code_reset(d):
    email = (d.get("email") or "").strip().lower()
    code = re.sub(r"\D", "", str(d.get("code") or ""))
    pw = d.get("password") or ""
    check_pw(pw)
    r = rows("select id from users where email=?", (email,))
    if not r or len(code) != 6:
        time.sleep(1); raise ValueError("الرمز أو البريد غير صحيح")
    uid = r[0]["id"]
    rc = rows("select * from reset_codes where user_id=? and used=0 and expires>? order by id desc limit 1", (uid, time.time()))
    if not rc or rc[0]["attempts"] >= 5:
        time.sleep(1); raise ValueError("الرمز منتهي الصلاحية أو غير صحيح")
    row = rc[0]
    if not hmac.compare_digest(tok_hash(code), row["code_hash"]):
        run("update reset_codes set attempts=attempts+1 where id=?", (row["id"],))
        time.sleep(1); raise ValueError("الرمز غير صحيح")
    salt = secrets.token_hex(16)
    run("update reset_codes set used=1 where id=?", (row["id"],))
    run("update users set salt=?, pw_hash=? where id=?", (salt, hash_pw(pw, salt), uid))
    run("delete from sessions where user_id=?", (uid,))
    return uid
def reset_password(d):
    email = (d.get("email") or "").strip().lower(); pw = d.get("password") or ""
    check_pw(pw)
    r = rows("select * from users where email=?", (email,))
    u = r[0] if r else None
    ok = hmac.compare_digest(hash_pw(norm_code(d.get("recovery")), (u or {}).get("recovery_salt") or "00" * 16), (u or {}).get("recovery_hash") or "x")
    if not (u and ok):
        time.sleep(1); raise ValueError("البريد أو رمز الاستعادة غير صحيح")
    salt = secrets.token_hex(16)
    run("update users set salt=?, pw_hash=? where id=?", (salt, hash_pw(pw, salt), u["id"]))
    run("delete from sessions where user_id=?", (u["id"],))
    return u["id"], set_recovery(u["id"])

def register(d):
    name = (d.get("name") or "").strip()[:60]; email = (d.get("email") or "").strip().lower()[:120]; pw = d.get("password") or ""
    if len(name) < 2: raise ValueError("اكتب اسمك (حرفان على الأقل)")
    if not EMAIL.match(email): raise ValueError("البريد الإلكتروني غير صحيح")
    check_pw(pw)
    if rows("select 1 from users where email=?", (email,)): raise ValueError("هذا البريد مسجّل مسبقاً، سجّل الدخول")
    code = (d.get("invite") or "").strip().upper()
    if code:
        h = rows("select id from households where invite_code=?", (code,))
        if not h: raise ValueError("رمز الدعوة غير صحيح")
        hid, role = h[0]["id"], "member"
    else:
        hid = run("insert into households(name,invite_code) values(?,?)", ("أسرة " + name, secrets.token_hex(3).upper())); role = "owner"
    salt = secrets.token_hex(16)
    uid = run("insert into users(name,email,salt,pw_hash,household_id,role) values(?,?,?,?,?,?)", (name, email, salt, hash_pw(pw, salt), hid, role))
    return uid, set_recovery(uid)

def login(d):
    email = (d.get("email") or "").strip().lower(); pw = d.get("password") or ""
    r = rows("select * from users where email=?", (email,))
    salt = r[0]["salt"] if r else "00" * 16
    ok = hmac.compare_digest(hash_pw(pw, salt), r[0]["pw_hash"] if r else "x")
    if not (r and ok):
        time.sleep(1); raise ValueError("البريد أو كلمة المرور غير صحيحة")
    return r[0]["id"]

MERGED = """select p.*, coalesce(h.qty,p.qty_month) q, coalesce(h.selected,1) sel, coalesce(h.on_hand,0) oh
 from products p left join household_needs h on h.product_id=p.id and h.household_id=?"""

def _num(v, lo, hi, default):
    try: x = float(v)
    except (TypeError, ValueError): return default
    return default if not (lo <= x <= hi) else x
def plan(hid, district_id, fuel=None, km_over=None):
    fuel = config.FUEL_SAR_PER_KM if fuel is None else fuel
    stores = rows("select * from stores")
    km = {r["store_id"]: r["km"] for r in rows("select * from distances where district_id=?", (district_id,))}
    default_km = dict(km)
    for k, v in (km_over or {}).items(): km[k] = v
    prices = {(r["product_id"], r["store_id"]): r for r in rows("select * from prices")}
    pname = {p["id"]: p["name"] for p in rows("select id,name from products")}
    items, remind = [], {2: [], 3: [], 4: []}
    for p in rows(MERGED + " order by p.category, p.id", (hid,)):
        if p["sel"] != 1 or p["q"] <= 0: continue
        need = max(0, p["q"] - p["oh"])
        if need <= 0: continue
        qty = need if p["kind"] == "monthly" else math.ceil(need / 4)
        items.append({"id": p["id"], "name": p["name"], "qty": qty, "kind": p["kind"], "health": p["health"], "alt": pname.get(p["alt_id"])})
        if p["kind"] == "weekly":
            for w in remind: remind[w].append({"name": p["name"], "qty": qty})
    trip = {s["id"]: round((km.get(s["id"]) or 0) * 2 * fuel, 2) for s in stores}
    sname = {s["id"]: s["name"] for s in stores}
    def price(pid, sid):
        r = prices.get((pid, sid)); return r["price"] if r else None
    singles = []
    for s in stores:
        tot, miss = 0.0, []
        for it in items:
            pr = price(it["id"], s["id"])
            if pr is None: miss.append(it["name"])
            else: tot += pr * it["qty"]
        singles.append({"store_id": s["id"], "store": s["name"], "items_total": round(tot, 2), "trip": trip[s["id"]], "km": km.get(s["id"]),
                        "grand": round(tot + trip[s["id"]], 2), "missing": miss})
    singles.sort(key=lambda x: (len(x["missing"]) > 0, x["grand"]))
    best_single = singles[0] if items else None
    dual = None
    ids = [s["id"] for s in stores]
    for x in range(len(ids)):
        for y in range(x + 1, len(ids)):
            a_, b_ = ids[x], ids[y]; tot, miss, assign = 0.0, [], {a_: [], b_: []}
            for it in items:
                cand = [(price(it["id"], s), s) for s in (a_, b_) if price(it["id"], s) is not None]
                if not cand: miss.append(it["name"]); continue
                pr, s = min(cand); tot += pr * it["qty"]
                assign[s].append({"product_id": it["id"], "name": it["name"], "qty": it["qty"], "price": pr, "line": round(pr * it["qty"], 2)})

            t = round(tot + trip[a_] + trip[b_], 2)
            key = (len(miss), t)
            if dual is None or key < dual["key"]:
                dual = {"key": key, "ids": (a_, b_), "assign": assign, "items_total": round(tot, 2), "trip": round(trip[a_] + trip[b_], 2), "grand": t, "missing": miss}
    out_dual = None
    if dual and best_single:
        bs = best_single["store_id"]
        groups = []
        for sid in dual["ids"]:
            lst = dual["assign"][sid]
            for l in lst:
                it = next(i for i in items if i["name"] == l["name"]); sp = price(it["id"], bs)
                l["saves_vs_best"] = round((sp - l["price"]) * l["qty"], 2) if sp is not None else None
            groups.append({"store": sname[sid], "km": km.get(sid), "trip": trip[sid], "items": lst, "sum": round(sum(l["line"] for l in lst), 2)})
        extra = round(dual["trip"] - best_single["trip"], 2)
        saving = round(best_single["grand"] - dual["grand"], 2)
        out_dual = {"groups": groups, "items_total": dual["items_total"], "trip": dual["trip"], "grand": dual["grand"], "missing": dual["missing"],
                    "extra_trip_vs_single": extra, "net_saving": saving}
        if saving >= 1: verdict = f"توزيع السلة على {groups[0]['store']} و{groups[1]['store']} يوفّر لك {saving} ر.س صافياً بعد تكلفة المشوار الإضافي ({extra} ر.س)."
        else: verdict = f"الأفضل متجر واحد: {best_single['store']}. التوزيع على متجرين لا يعوّض تكلفة المشوار الإضافي."
        out_dual["verdict"] = verdict; out_dual["recommend_dual"] = saving >= 1
    return {"count": len(items), "fuel_per_km": fuel, "stores_km": [{"store_id": s["id"], "store": s["name"], "default_km": default_km.get(s["id"]), "km": km.get(s["id"])} for s in stores],
            "singles": singles, "best_single": best_single, "dual": out_dual,
            "reminders": [{"week": w, "items": remind[w]} for w in (2, 3, 4)],
            "note": "أسعار هذا الأسبوع فقط. العروض تتغير أسبوعياً، لذلك لا تُسعَّر الأسابيع القادمة."}

def needs(hid, district_id):
    km = {r["store_id"]: r["km"] for r in rows("select * from distances where district_id=?", (district_id,))}
    stores = {s["id"]: s["name"] for s in rows("select * from stores")}
    pr = {}
    for r in rows("select * from prices"): pr.setdefault(r["product_id"], []).append(r)
    out = []
    for p in rows(MERGED + " order by p.category, p.brand, p.id", (hid,)):
        lst = sorted([{"store_id": r["store_id"], "store": stores[r["store_id"]], "price": r["price"], "offer": r["offer"], "offer_until": r.get("offer_until"),
                         "km": km.get(r["store_id"]), "source": r["source"], "updated": (r["updated_at"] or "")[:10], "status": price_status(r["updated_at"], r["source"]), "unit_info": unit_price_info(r["price"], p["size"])} for r in pr.get(p["id"], [])], key=lambda x: (x["price"], x["km"] or 99))
        near = min(lst, key=lambda x: x["km"] if x["km"] is not None else 99) if lst else None
        item = p["name"].replace((p["brand"] or "") + " ", "", 1).replace(" " + (p["size"] or "\0"), "", 1)
        out.append({"id": p["id"], "name": p["name"], "item": item, "brand": p["brand"] or "أخرى", "size": p["size"],
                    "category": p["category"] or "أخرى", "kind": p["kind"], "qty": p["q"], "on_hand": p["oh"], "selected": p["sel"],
                   "health": p["health"], "image_url": p["image_url"], "best": lst[0] if lst else None, "nearest": near, "prices": lst})
    return out
def unit_price_info(price, size_str):
    s = str(size_str or "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:×\s*(\d+(?:\.\d+)?))?\s*(كجم|جم|لتر|مل)", s)
    if not m or not price: return None
    q = float(m.group(1)) * (float(m.group(2)) if m.group(2) else 1.0)
    u = m.group(3)
    if u == "جم": q, u = q / 1000.0, "كجم"
    elif u == "مل": q, u = q / 1000.0, "لتر"
    if q <= 0: return None
    return {"unit_price": round(float(price) / q, 2), "unit": u}

def price_status(updated_str, source="seed", days_stale=14):
    raw = str(updated_str or "")[:19]
    try:
        dt = datetime.datetime.fromisoformat(raw.replace(" ", "T"))
        age = max(0, (datetime.datetime.utcnow() - dt).days)
    except Exception:
        age = 0
    stale = age > days_stale
    label = "يحتاج مراجعة" if source == "seed" and stale else ("قديم" if stale else "محدّث")
    return {"age_days": age, "stale": stale, "label": label, "source": source or "seed"}

def save_needs(hid, changes):
    if not isinstance(changes, list) or len(changes) > 600: raise ValueError("تغييرات غير صالحة")
    c = db.conn()
    try:
        cur = {r["id"]: r for r in c.execute(MERGED, (hid,)).fetchall()}
        for ch in changes:
            pid = int(ch["product_id"]); p = cur[pid]
            q = max(0, min(999, float(ch.get("qty", p["q"])))); oh = max(0, min(999, float(ch.get("on_hand", p["oh"]))))
            sel = 1 if ch.get("selected", p["sel"]) else 0
            c.execute("insert into household_needs(household_id,product_id,qty,selected,on_hand) values(?,?,?,?,?) on conflict(household_id,product_id) do update set qty=excluded.qty,selected=excluded.selected,on_hand=excluded.on_hand", (hid, pid, q, sel, oh))
        c.commit()
    finally: c.close()
    return len(changes)
def search_items(q_str):
    term = f"%{db.norm_text(q_str)}%"
    prods = rows("SELECT id, name, unit, category, image_url FROM products WHERE name_norm LIKE ? OR barcode=? LIMIT 15",

                 (term, q_str.strip()))
    for p in prods:
        p["offers"] = rows("""SELECT s.name AS store, pr.price, pr.offer
                              FROM prices pr JOIN stores s ON s.id=pr.store_id
                              WHERE pr.product_id=? ORDER BY pr.price ASC""", (p["id"],))
    return prods

    return rows(sql, (term, q_str.strip()))

def do_checkout(hid, who, items):
    if not items:
        return {"total": 0.0, "remaining": budget_status(hid, month_now()).get("remaining", 0)}
    c = db.conn()
    total = 0.0
    m = month_now()
    try:
        pids = [int(i["product_id"]) for i in items]
        marks = ",".join("?" * len(pids))
        pr_map = {(r["product_id"], r["store_id"]): float(r["price"])
                  for r in rows(f"SELECT product_id,store_id,price FROM prices WHERE product_id IN ({marks})", pids)}
        cats = {r["id"]: r["category"] for r in rows(f"SELECT id,category FROM products WHERE id IN ({marks})", pids)}
        for it in items:
            pid, qty = int(it["product_id"]), float(it["qty"])
            sid = int(it["store_id"]) if it.get("store_id") is not None else None
            if pid <= 0 or qty <= 0 or qty > 500 or sid is None:
                raise ValueError(f"كمية غير صالحة للصنف {pid}")
            pr = pr_map.get((pid, sid))
            if pr is None or pr <= 0 or pr >= 5000:
                raise ValueError(f"سعر الصنف {pid} غير متوفر لهذا المتجر")
            line = round(qty * pr, 2)
            total += line
            cat = cats.get(pid) if cats.get(pid) in db.BUDGET_CATS else "أخرى"
            c.execute("INSERT INTO purchases(household_id,month,who,store_id,category,amount,note) VALUES(?,?,?,?,?,?,?)",
                      (hid, m, who, sid, cat, line, "شراء من الخطة"))
            c.execute("UPDATE household_needs SET on_hand = on_hand + ? WHERE household_id=? AND product_id=?",
                      (qty, hid, pid))
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
    st = budget_status(hid, m)
    return {"total": round(total, 2), "remaining": st.get("remaining", 0)}

def budget_status(hid, month):
    b = rows("select amount from household_budgets where household_id=? and month=?", (hid, month))
    cat_alloc = {r["category"]: r["amount"] for r in rows("select category, amount from budget_items where household_id=? and month=?", (hid, month))}
    cat_spent = {r["category"]: r["s"] for r in rows("select coalesce(category,'أخرى') category, coalesce(sum(amount),0) s from purchases where household_id=? and month=? group by coalesce(category,'أخرى')", (hid, month))}
    items_out = []
    for cat in db.BUDGET_CATS:
        alloc = round(cat_alloc.get(cat, 0.0), 2)
        sp = round(cat_spent.get(cat, 0.0), 2)
        rem = round(alloc - sp, 2)
        pct = round(sp / alloc * 100, 1) if alloc > 0 else (100.0 if sp > 0 else 0.0)
        items_out.append({"category": cat, "allocated": alloc, "spent": sp, "remaining": rem, "pct": pct, "warn80": alloc > 0 and pct >= 80, "over": alloc > 0 and rem < 0})
    spent = round(sum(x["spent"] for x in items_out), 2)
    items_total = round(sum(x["allocated"] for x in items_out), 2)
    amount = items_total if items_total > 0 else (b[0]["amount"] if b else None)
    today = datetime.date.today()
    nxt = (today.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    days_left = max(1, (nxt - today).days)
    out = {"month": month, "budget": amount, "spent": spent, "categories": db.BUDGET_CATS, "items": items_out}
    if amount is not None:
        rem = amount - spent
        out.update(remaining=round(rem, 2), daily=round(max(rem, 0) / days_left, 2), pct=round(spent / amount * 100, 1) if amount else 0, over=rem < 0)
    out["by_member"] = rows("select coalesce(who,'-') who, sum(amount) total from purchases where household_id=? and month=? group by who", (hid, month))
    out["recent"] = rows("select p.*, s.name store from purchases p left join stores s on s.id=p.store_id where p.household_id=? and month=? order by p.id desc limit 15", (hid, month))
    return out

def copy_prev_budget(hid, month):
    prev_row = rows("select month from budget_items where household_id=? and month<? order by month desc limit 1", (hid, month))
    if not prev_row:
        prev_row = rows("select month from household_budgets where household_id=? and month<? order by month desc limit 1", (hid, month))
    if not prev_row: raise ValueError("لا توجد ميزانية في شهر سابق لنسخها")
    pm = prev_row[0]["month"]
    c = db.conn()
    try:
        items = c.execute("select category, amount from budget_items where household_id=? and month=?", (hid, pm)).fetchall()
        for it in items:
            c.execute("insert into budget_items(household_id,month,category,amount) values(?,?,?,?) on conflict(household_id,month,category) do update set amount=excluded.amount", (hid, month, it["category"], it["amount"]))
        b = c.execute("select amount from household_budgets where household_id=? and month=?", (hid, pm)).fetchone()
        if b:
            c.execute("insert into household_budgets(household_id,month,amount) values(?,?,?) on conflict(household_id,month) do update set amount=excluded.amount", (hid, month, b["amount"]))
        c.commit()
    finally: c.close()
    return pm

def backup(hid):
    h = rows("select name from households where id=?", (hid,))[0]
    return {"app": "mira", "version": 1, "exported_at": datetime.datetime.now().isoformat(timespec="seconds"), "household": h["name"],
            "needs": rows("select p.name product, n.qty, n.selected, n.on_hand from household_needs n join products p on p.id=n.product_id where n.household_id=?", (hid,)),
            "budgets": rows("select month, amount from household_budgets where household_id=?", (hid,)),
            "budget_items": rows("select month, category, amount from budget_items where household_id=?", (hid,)),
            "purchases": rows("select month, who, (select name from stores where id=store_id) store, coalesce(category,'أخرى') category, amount, note, created_at from purchases where household_id=? order by id", (hid,))}

def restore(hid, d):
    if not isinstance(d, dict) or d.get("app") != "mira" or d.get("version") != 1: raise ValueError("ملف النسخة الاحتياطية غير صالح")
    needs_, buds, bitems, purs = d.get("needs", []), d.get("budgets", []), d.get("budget_items", []), d.get("purchases", [])
    if not all(isinstance(x, list) for x in (needs_, buds, bitems, purs)) or len(needs_) > 1000 or len(buds) > 120 or len(purs) > 5000: raise ValueError("محتوى النسخة غير صالح")
    pm = {r["name"]: r["id"] for r in rows("select id,name from products")}; sm = {r["name"]: r["id"] for r in rows("select id,name from stores")}
    c = db.conn(); skipped = 0
    try:
        c.execute("delete from household_needs where household_id=?", (hid,)); c.execute("delete from household_budgets where household_id=?", (hid,))
        c.execute("delete from budget_items where household_id=?", (hid,)); c.execute("delete from purchases where household_id=?", (hid,))
        for n in needs_:
            if n.get("product") in pm:
                c.execute("insert into household_needs values(?,?,?,?,?)", (hid, pm[n["product"]], max(0, min(999, float(n["qty"]))), 1 if n.get("selected", 1) else 0, max(0, min(999, float(n.get("on_hand", 0))))))
            else: skipped += 1
        for b in buds: c.execute("insert into household_budgets values(?,?,?)", (hid, str(b["month"])[:7], max(0, float(b["amount"]))))
        for bi in bitems: c.execute("insert into budget_items values(?,?,?,?)", (hid, str(bi["month"])[:7], str(bi["category"])[:50], max(0, float(bi["amount"]))))
        for p in purs: c.execute("insert into purchases(household_id,month,who,store_id,category,amount,note,created_at) values(?,?,?,?,?,?,?,?)",
                                 (hid, str(p["month"])[:7], str(p.get("who") or "")[:40], sm.get(p.get("store")), str(p.get("category") or "أخرى")[:50], max(0, float(p["amount"])), str(p.get("note") or "")[:200], p.get("created_at")))
        c.commit()
    except Exception:
        c.rollback(); raise ValueError("تعذّر استعادة النسخة، لم يتغير شيء")
    finally: c.close()
    return {"needs": len(needs_) - skipped, "skipped": skipped, "budgets": len(buds), "purchases": len(purs)}

def prices_csv():
    out = io.StringIO(); w = csv.writer(out); w.writerow(["product", "store", "price", "offer"])
    for r in rows("select p.name pn, s.name sn, pr.price, pr.offer from prices pr join products p on p.id=pr.product_id join stores s on s.id=pr.store_id order by p.id, s.id"):
        w.writerow([r["pn"], r["sn"], r["price"], r["offer"]])
    return ("\ufeff" + out.getvalue()).encode("utf-8")

ALLOWED_IMG_HOSTS = {"images.openfoodfacts.org"}

def safe_update_image(c, pid, raw_url):
    img = (raw_url or "").strip()
    if not img:
        return False
    if img.startswith("/static/img/"):
        valid = ".." not in img
    elif img.startswith("https://"):
        valid = (urlparse(img).hostname or "") in ALLOWED_IMG_HOSTS
    else:
        valid = False
    if not valid:
        return False
    cur = c.execute(
        "UPDATE products SET image_url=? WHERE id=? AND (image_url IS NULL OR image_url='')",
        (img, pid),
    )
    return getattr(cur, "rowcount", 0) > 0


def import_csv(text):
    text = text.lstrip("\ufeff")
    first = text.split("\n")[0]
    delim = "\t" if "\t" in first else (";" if ";" in first and "," not in first else ",")

    rd = csv.DictReader(io.StringIO(text), delimiter=delim)
    if not rd.fieldnames:
        raise ValueError("الملف فارغ أو بدون رؤوس أعمدة")

    rd.fieldnames = [f.strip() for f in rd.fieldnames]
    if not {"product", "store", "price"}.issubset(set(rd.fieldnames)):
        raise ValueError("الأعمدة المطلوبة: product, store, price")

    pm = {db.norm_text(r["name"]): r["id"] for r in rows("select id,name from products")}
    sm = {db.norm_text(r["name"]): r["id"] for r in rows("select id,name from stores")}
    cur = {(r["product_id"], r["store_id"]): r["price"] for r in rows("select product_id,store_id,price from prices")}
    pend = {(r["product_id"], r["store_id"], r["price"]) for r in rows("select product_id,store_id,price from submissions where status='pending'")}

    ok, held, bad, imgs = 0, [], [], 0
    c = db.conn()

    try:
        for i, r in enumerate(rd, 2):
            c.execute("SAVEPOINT row_import")
            try:
                product = (r.get("product") or "").strip()
                store = (r.get("store") or "").strip()
                pid, sid = pm[db.norm_text(product)], sm[db.norm_text(store)]
                price = float(str(r["price"]).replace(",", ".").strip())
                if not (0 < price < 5000):
                    raise ValueError("السعر خارج النطاق المسموح")

                off = 1 if str(r.get("offer", "0")).strip() in ("1", "true", "نعم") else 0
                old = cur.get((pid, sid))

                if old and abs(price - old) / old > 0.5:
                    if (pid, sid, price) not in pend:
                        c.execute(
                            "insert into submissions(product_id,store_id,price,nick) values(?,?,?,?)",
                            (pid, sid, price, "استيراد آلي"),
                        )
                        pend.add((pid, sid, price))
                    held.append({"line": i, "product": product, "store": store, "old": old, "new": price})
                    c.execute("RELEASE SAVEPOINT row_import")
                    continue

                c.execute(
                    """
                    insert into prices(product_id,store_id,price,offer,source)
                    values(?,?,?,?,'csv')
                    on conflict(product_id,store_id) do update set
                        price=excluded.price,
                        offer=excluded.offer,
                        source='csv',
                        updated_at=CURRENT_TIMESTAMP
                    """,
                    (pid, sid, price, off),
                )
                if old is None or round(float(old), 2) != round(price, 2):
                    c.execute(
                        "insert into price_history(product_id,store_id,price,source) values(?,?,?,'csv')",
                        (pid, sid, price),
                    )
                    cur[(pid, sid)] = price

                if safe_update_image(c, pid, r.get("image_url")):
                    imgs += 1

                c.execute("RELEASE SAVEPOINT row_import")
                ok += 1
            except Exception as exc:
                c.execute("ROLLBACK TO SAVEPOINT row_import")
                c.execute("RELEASE SAVEPOINT row_import")
                bad.append({"line": i, "error": str(exc)})

        c.commit()
    finally:
        c.close()

    return {
        "imported": ok,
        "images_updated": imgs,
        "held_for_review": len(held),
        "held": held[:50],
        "bad_lines": bad,
    }

def fetch_off_image(barcode="", name=""):
    import json
    import urllib.parse
    import urllib.request

    headers = {"User-Agent": "MiraApp/1.0 (contact: your-email@example.com)"}
    base = "https://world.openfoodfacts.org"

    def read_json(url):
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=6) as resp:
            return json.loads(resp.read().decode("utf-8", "ignore"))

    if barcode and barcode.strip():
        try:
            code = urllib.parse.quote(barcode.strip())
            url = f"{base}/api/v0/product/{code}.json?fields=image_front_url,image_front_small_url"
            product = read_json(url).get("product") or {}
            img = product.get("image_front_url") or product.get("image_front_small_url")
            if img:
                return img
        except Exception:
            pass

    if name and name.strip():
        try:
            short_name = " ".join(name.strip().split()[:3])
            q = urllib.parse.quote(short_name)
            url = (
                f"{base}/cgi/search.pl?search_terms={q}"
                "&search_simple=1&action=process&json=1&page_size=5"
                "&fields=image_front_url,image_front_small_url"
            )
            for product in read_json(url).get("products", []):
                img = product.get("image_front_url") or product.get("image_front_small_url")
                if img:
                    return img
        except Exception:
            pass

    return ""


# ===================== باقات عروض المتاجر (النشرات) =====================
MAX_FLYER_IMG = 1_500_000   # حجم صورة النشرة بعد الضغط (حروف base64)
MAX_CROP_IMG = 200_000      # حجم صورة الصنف المقصوصة
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

def alias_key(raw_name, size=""):
    """مفتاح موحّد لاسم الصنف كما يظهر في النشرة، لتذكّر ربطه بالصنف في مِيرة."""
    return matching.alias_raw(raw_name, size)

def catalog_categories():
    cats = [r["category"] for r in rows("select distinct category from products where category is not null and category<>'' order by category")]
    return cats or ["أخرى"]

def category_kind(cat):
    r = rows("select kind, count(*) n from products where category=? group by kind order by n desc limit 1", (cat,))
    return r[0]["kind"] if r else "monthly"

def clean_date(v):
    v = str(v or "").strip()[:10]
    return v if DATE_RE.match(v) else ""

def clean_box(b):
    """إحداثيات الصنف داخل النشرة [ymin, xmin, ymax, xmax] من 0 إلى 1000."""
    try:
        b = [max(0, min(1000, int(round(float(x))))) for x in b][:4]
    except Exception:
        return None
    if len(b) != 4 or b[2] <= b[0] or b[3] <= b[1]:
        return None
    return b

_LAST_EXPIRE = [0.0]
def expire_offers(force=False):
    """يُنهي العروض التي انتهى تاريخها ويعيد السعر السابق إن لم يتغير منذ النشرة. يعمل مرة كل 10 دقائق على الأكثر."""
    if not force and time.time() - _LAST_EXPIRE[0] < 600:
        return 0
    _LAST_EXPIRE[0] = time.time()
    today = datetime.date.today().isoformat()
    c = db.conn(); n = 0
    try:
        items = c.execute(
            "select fi.id, fi.product_id, fi.price, fi.prev_price, fi.prev_offer, f.store_id from flyer_items fi "
            "join flyers f on f.id=fi.flyer_id where fi.restored=0 and f.expires is not null and f.expires<>'' and f.expires<? "
            "order by fi.id", (today,)).fetchall()
        for it in items:
            cur = c.execute("select price, offer from prices where product_id=? and store_id=?", (it["product_id"], it["store_id"])).fetchone()
            if cur and cur["offer"] and abs(float(cur["price"]) - float(it["price"])) < 0.005:
                if it["prev_price"] is not None:
                    c.execute("update prices set price=?, offer=?, offer_until=NULL, updated_at=CURRENT_TIMESTAMP where product_id=? and store_id=?",
                              (it["prev_price"], it["prev_offer"] or 0, it["product_id"], it["store_id"]))
                    log_price(c, it["product_id"], it["store_id"], it["prev_price"], "restore")
                else:
                    c.execute("update prices set offer=0, offer_until=NULL where product_id=? and store_id=?", (it["product_id"], it["store_id"]))
                n += 1
            c.execute("update flyer_items set restored=1 where id=?", (it["id"],))
        # عروض لها تاريخ انتهاء بدون نشرة مرتبطة
        c.execute("update prices set offer=0, offer_until=NULL where offer=1 and offer_until is not null and offer_until<>'' and offer_until<?", (today,))
        c.commit()
    finally:
        c.close()
    return n

def list_flyers(include_expired=False):
    today = datetime.date.today().isoformat()
    cond = "" if include_expired else "where (f.expires is null or f.expires='' or f.expires>=?)"
    args = () if include_expired else (today,)
    fl = rows("select f.id, f.store_id, s.name store, f.title, f.starts, f.expires, f.created_at, "
              "case when f.image_blob is null or f.image_blob='' then 0 else 1 end has_img "
              f"from flyers f join stores s on s.id=f.store_id {cond} order by f.id desc limit 50", args)
    for f in fl:
        f["image_url"] = f"/api/flyer_img/{f['id']}" if f.pop("has_img") else ""
        f["items"] = rows("select fi.product_id, p.name, p.brand, p.size, p.image_url, fi.raw_name, fi.price, fi.prev_price "
                          "from flyer_items fi join products p on p.id=fi.product_id where fi.flyer_id=? order by fi.id", (f["id"],))
    return fl

def apply_flyer(d):
    raw_sid = str(d.get("store_id") or "").strip()
    if not raw_sid.isdigit():
        raise ValueError("اختر المتجر من القائمة أولاً")
    sid = int(raw_sid)
    if not rows("select 1 from stores where id=?", (sid,)):
        raise ValueError("المتجر غير موجود")
    starts, expires = clean_date(d.get("starts")), clean_date(d.get("expires"))
    if starts and expires and expires < starts:
        raise ValueError("تاريخ الانتهاء قبل تاريخ البداية")
    flyer_img = str(d.get("flyer_image") or "").strip()
    if flyer_img and (not flyer_img.startswith("data:image/") or len(flyer_img) > MAX_FLYER_IMG):
        flyer_img = ""
    title = str(d.get("title") or "").strip()[:80]
    c = db.conn(); saved = imgs = 0
    try:
        fid = c.execute("insert into flyers(store_id, title, image_blob, starts, expires) values(?,?,?,?,?)",
                        (sid, title, flyer_img or None, starts or None, expires or None)).lastrowid
        cats = catalog_categories(); created = 0
        for it in (d.get("items") or [])[:300]:
            try:
                pr = round(float(it.get("price") or 0), 2)
            except Exception:
                continue
            if pr <= 0 or pr > 100000: continue
            raw_name, size = str(it.get("raw_name") or "")[:120], str(it.get("size") or "")[:40]
            pid = str(it.get("product_id") or "").strip()
            nw = it.get("new") if pid == "new" else None
            if nw:
                # إضافة صنف جديد بتنسيق مِيرة: «الماركة النوع الحجم»
                nb, ni, nz = str(nw.get("brand") or "").strip()[:50], str(nw.get("item") or "").strip()[:80], str(nw.get("size") or "").strip()[:40]
                ncat = str(nw.get("category") or "").strip()
                if ncat not in cats: ncat = "أخرى"
                if len(ni) < 2: continue
                pname = matching.full_name(nb, ni, nz)
                ex = c.execute("select id from products where name=? or name_norm=?", (pname, db.norm_text(pname))).fetchone()
                if ex:
                    pid = ex["id"]
                else:
                    pid = c.execute("insert into products(name,unit,kind,qty_month,health,category,brand,size) values(?,?,?,1,'yellow',?,?,?)",
                                    (pname, nz, category_kind(ncat), ncat, nb or None, nz or None)).lastrowid
                    c.execute("update products set name_norm=? where id=?", (db.norm_text(pname), pid))
                    created += 1
            elif pid.isdigit():
                pid = int(pid)
            else:
                continue
            if not c.execute("select 1 from products where id=?", (pid,)).fetchone(): continue
            old = c.execute("select price, offer from prices where product_id=? and store_id=?", (pid, sid)).fetchone()
            # لا نحفظ سعر عرض سابق كسعر أصلي
            prev = old["price"] if old and not old["offer"] else None
            try:
                op = round(float(it.get("old_price") or 0), 2)
            except Exception:
                op = 0
            if prev is None and op > pr:
                prev = op   # السعر قبل العرض كما هو مكتوب في النشرة
            if old and old["offer"]:
                last = c.execute("select fi.prev_price from flyer_items fi join flyers f on f.id=fi.flyer_id "
                                 "where fi.product_id=? and f.store_id=? and fi.prev_price is not null order by fi.id desc limit 1", (pid, sid)).fetchone()
                prev = last["prev_price"] if last else None
            c.execute("insert into flyer_items(flyer_id, product_id, raw_name, size, price, prev_price, prev_offer) values(?,?,?,?,?,?,?)",
                      (fid, pid, raw_name, size, pr, prev, 0))
            c.execute("""insert into prices(product_id,store_id,price,offer,source,offer_until) values(?,?,?,1,'flyer',?)
                      on conflict(product_id,store_id) do update set price=excluded.price, offer=1, source='flyer',
                      offer_until=excluded.offer_until, updated_at=CURRENT_TIMESTAMP""", (pid, sid, pr, expires or None))
            log_price(c, pid, sid, pr, "flyer")
            if raw_name:
                keys = {alias_key(raw_name, size)}
                mi = matching.build_item(raw_name, size, str(it.get("brand") or ""), str(it.get("name") or ""))
                if mi["tokens"]:
                    keys.add(matching.signature(mi["brand"], mi["tokens"], mi["z"]))
                for k in keys:
                    c.execute("""insert into product_aliases(alias, product_id) values(?,?)
                              on conflict(alias) do update set product_id=excluded.product_id, updated_at=CURRENT_TIMESTAMP""", (k, pid))
            crop = str(it.get("crop") or "").strip()
            if crop.startswith("data:image/") and len(crop) <= MAX_CROP_IMG:
                force = bool(it.get("replace_img"))
                cond = "" if force else " and (image_url is null or image_url='' or image_url='none')"
                cur = c.execute(f"update products set image_blob=?, image_url=? where id=?{cond}",
                                (crop, f"/api/img/{pid}?v={int(time.time())}", pid))
                if getattr(cur, "rowcount", 0) > 0: imgs += 1
            saved += 1
        if not saved:
            raise ValueError("لم يُحدَّد أي صنف صالح للحفظ")
        c.commit()
    except Exception:
        c.rollback(); raise
    finally:
        c.close()
    return {"saved": saved, "images": imgs, "created": created, "flyer_id": fid}

def product_detail(pid):
    pr = rows("select id,name,brand,size,category,unit,image_url from products where id=?", (pid,))
    if not pr: return None
    p = pr[0]
    p["image_url"] = p["image_url"] if p.get("image_url") not in (None, "none") else ""
    offers = rows("""select s.id AS store_id, s.name AS store, pr.price, pr.offer, pr.offer_until, pr.source, pr.updated_at
                     from prices pr join stores s on s.id=pr.store_id where pr.product_id=? order by pr.price, s.name""", (pid,))
    for o in offers:
        o["updated"] = (o.pop("updated_at") or "")[:10]
        o["status"] = price_status(o["updated"], o["source"]) if o["updated"] else ""
    hist = rows("""select h.store_id, s.name AS store, h.price, substr(h.observed_at,1,10) AS day from price_history h
                   join stores s on s.id=h.store_id where h.product_id=? order by h.id desc limit 120""", (pid,))
    hist.reverse()
    vals = [o["price"] for o in offers]
    p.update({"offers": offers, "history": hist,
              "min": min(vals) if vals else None, "max": max(vals) if vals else None,
              "saving": round(max(vals) - min(vals), 2) if len(vals) > 1 else 0})
    return p

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None, cookie=None):
        if not isinstance(body, (bytes, bytearray)): body = json.dumps(body, ensure_ascii=False).encode()
        gz = len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or "") and ctype.split(";")[0] in ("application/json", "text/html", "text/javascript", "text/css", "application/manifest+json", "image/svg+xml")
        if gz: body = gzip.compress(bytes(body), 5)
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        if gz: self.send_header("Content-Encoding", "gzip"); self.send_header("Vary", "Accept-Encoding")
        self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("X-Frame-Options", "DENY"); self.send_header("Referrer-Policy", "same-origin")
        if ctype.startswith("application/json"): self.send_header("Cache-Control", "no-store")
        if config.PRODUCTION: self.send_header("Strict-Transport-Security", "max-age=31536000")
        if cookie is not None:
            self.send_header("Set-Cookie", f"mira_s={cookie}; Path=/; HttpOnly; SameSite=Lax; Max-Age={30*86400 if cookie else 0}" + ("; Secure" if config.PRODUCTION else ""))
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def fill(self, t):
        for k, v in (("APP", config.APP_NAME), ("OWNER", config.OWNER), ("PHONE", config.OWNER_PHONE), ("TAG", config.TAGLINE)): t = t.replace("{{%s}}" % k, v)
        return t
    def token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "mira_s": return v
    def user(self):
        u = user_from_token(self.token())
        if not u: self.send(401, {"error": "سجّل الدخول أولاً"})
        return u
    def admin(self):
        u = user_from_token(self.token())
        ok = u and u.get("role") == "owner" and hmac.compare_digest(self.headers.get("X-Admin-Key") or "", config.ADMIN_KEY)
        if not ok: self.send(403, {"error": "غير مصرح"})
        return ok
    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        limit = 6_000_000 if self.path.startswith("/api/admin/") else 2_000_000
        if n > limit: raise ValueError("الملف كبير")
        return self.rfile.read(n).decode("utf-8", "replace")
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query); p = u.path
        try:
            if p == "/healthz": return self.send(200, {"status": "ok", "app": config.APP_NAME})
            if p in ("/privacy", "/terms"):
                return self.send(200, self.fill(open(os.path.join(BASE, "templates", p[1:] + ".html"), encoding="utf-8").read()).encode(), "text/html; charset=utf-8")
            if p in ("/manifest.json", "/sw.js"):
                return self.send(200, open(os.path.join(BASE, "static", p[1:]), "rb").read(), "application/manifest+json" if p.endswith("json") else "text/javascript")
            if p == "/":
                return self.send(200, self.fill(open(os.path.join(BASE, "templates", "index.html"), encoding="utf-8").read()).encode(), "text/html; charset=utf-8")
            if p.startswith("/static/"):
                f = os.path.normpath(os.path.join(BASE, p.lstrip("/")))
                if not f.startswith(os.path.join(BASE, "static")) or not os.path.isfile(f): return self.send(404, {"error": "404"})
                return self.send(200, open(f, "rb").read(), mimetypes.guess_type(f)[0] or "application/octet-stream", {"Cache-Control": "max-age=3600"})
            if p == "/api/meta":
                return self.send(200, {"app": config.APP_NAME, "stores": rows("select * from stores"), "districts": rows("select * from districts"),
                                        "budget_cats": db.BUDGET_CATS, "products": rows("select id,name from products order by category, brand, id")})
            if p == "/api/product":
                try: pid = int((q.get("id", [""])[0]))
                except ValueError: return self.send(400, {"error": "رقم الصنف غير صالح"})
                d = product_detail(pid)
                return self.send(200, d) if d else self.send(404, {"error": "الصنف غير موجود"})
            if p == "/api/search":
                term = (q.get("q", [""])[0]).strip()
                return self.send(200, search_items(term) if term else [])




            if p == "/api/flyers":
                expire_offers()
                return self.send(200, list_flyers())
            if p.startswith("/api/flyer_img/"):
                fid = p.rsplit("/", 1)[-1]
                if not fid.isdigit(): return self.send(400, {"error": "معرّف غير صالح"})
                r = rows("SELECT image_blob FROM flyers WHERE id=?", (int(fid),))
                b = r[0]["image_blob"] if r else None
                if not b or "," not in b: return self.send(404, {"error": "لا صورة"})
                head, data = b.split(",", 1)
                ctype = head.split(";")[0].replace("data:", "") or "image/jpeg"
                if not ctype.startswith("image/"): ctype = "image/jpeg"
                return self.send(200, base64.b64decode(data), ctype, {"Cache-Control": "public, max-age=86400"})
            if p == "/api/auth/me":
                us = user_from_token(self.token())
                return self.send(200, me(us)) if us else self.send(401, {"error": "غير مسجّل"})
            if p.startswith("/api/img/"):
                pid_str = p.rsplit("/", 1)[-1]
                if not pid_str.isdigit():
                    return self.send(400, {"error": "معرّف غير صالح"})
                r = rows("SELECT image_blob FROM products WHERE id=?", (int(pid_str),))
                b = r[0]["image_blob"] if r else None
                if not b or "," not in b:
                    return self.send(404, {"error": "لا صورة"})
                head, data = b.split(",", 1)
                ctype = head.split(";")[0].replace("data:", "") or "image/jpeg"
                return self.send(200, base64.b64decode(data), ctype, {"Cache-Control": "public, max-age=86400"})

            if p.startswith("/api/admin/"):
                if not self.admin(): return
                if p == "/api/admin/submissions": return self.send(200, rows("select s.*, p.name product, st.name store from submissions s join products p on p.id=s.product_id join stores st on st.id=s.store_id where s.status='pending' order by s.id"))
                if p == "/api/admin/flyers": return self.send(200, list_flyers(include_expired=True))
                if p == "/api/admin/prices.csv": return self.send(200, prices_csv(), "text/csv; charset=utf-8", {"Content-Disposition": "attachment; filename=prices.csv"})
                if p == "/api/admin/prices": return self.send(200, rows("select pr.id, p.name product, s.name store, pr.price, pr.offer, pr.source, pr.updated_at from prices pr join products p on p.id=pr.product_id join stores s on s.id=pr.store_id order by p.id, s.id"))
            if p in ("/api/needs", "/api/plan", "/api/budget", "/api/backup"):
                us = self.user()
                if not us: return
                h = us["household_id"]
                expire_offers()
                if p == "/api/needs": return self.send(200, needs(h, int(q.get("district", ["1"])[0])))
                if p == "/api/plan":
                    km_over = {}
                    for part in (q.get("km", [""])[0]).split(","):
                        k, _, v = part.partition(":")
                        if k.isdigit() and _num(v, 0, 300, None) is not None: km_over[int(k)] = float(v)
                    return self.send(200, plan(h, int(q["district"][0]), _num(q.get("fuel", [None])[0], 0, 20, None), km_over))
                if p == "/api/backup":
                    body = json.dumps(backup(h), ensure_ascii=False, indent=1).encode()
                    return self.send(200, body, "application/json; charset=utf-8", {"Content-Disposition": "attachment; filename=mira-backup.json"})
                return self.send(200, budget_status(h, q.get("month", [month_now()])[0]))
            self.send(404, {"error": "غير موجود"})
        except Exception as e: self.send(400, {"error": str(e)})
    def do_POST(self):
        p = urlparse(self.path).path; ip = self.client_address[0]
        if limited(ip, config.RATE_LIMIT_PER_MIN): return self.send(429, {"error": "طلبات كثيرة، حاول بعد قليل"})
        try:
            raw = self.body()
            if p == "/api/admin/import":
                if not self.admin(): return
                return self.send(200, import_csv(raw))
            if "application/json" not in (self.headers.get("Content-Type") or ""): return self.send(415, {"error": "نوع الطلب غير مدعوم"})
            d = json.loads(raw or "{}")
            if p == "/api/admin/img_suggest":
                if not self.admin(): return
                img = fetch_off_image(d.get("barcode", ""), d.get("name", ""))
                return self.send(200, {"image_url": img or ""})
            if p == "/api/admin/img_save":
                if not self.admin(): return
                pid = int(d["product_id"])
                img = (d.get("image_url") or "").strip()
                if img and not (img.startswith("https://") or (img.startswith("/static/img/") and ".." not in img) or img.startswith("/api/img/")):
                    return self.send(400, {"error": "رابط صورة غير صالح"})
                run("UPDATE products SET image_url=?, image_blob=NULL WHERE id=?", (img or None, pid))
                return self.send(200, {"ok": True})

            if p == "/api/admin/img_upload":
                if not self.admin(): return
                pid = int(d["product_id"])
                url = (d.get("image_b64") or "").strip()
                if not url.startswith("data:image/"):
                    return self.send(400, {"error": "صيغة الصورة غير مدعومة"})
                if len(url) > 200_000:
                    return self.send(400, {"error": "حجم الصورة كبير، اختر صورة أصغر"})
                short_url = f"/api/img/{pid}?v={int(time.time())}"
                run("UPDATE products SET image_blob=?, image_url=? WHERE id=?", (url, short_url, pid))
                return self.send(200, {"ok": True, "image_url": short_url})

            if p == "/api/admin/add_store":
                if not self.admin(): return
                sname = (d.get("name") or "").strip()[:60]
                if len(sname) < 2: return self.send(400, {"error": "اكتب اسم المحل"})
                if rows("SELECT 1 FROM stores WHERE name=?", (sname,)):
                    return self.send(400, {"error": "المحل موجود مسبقاً"})
                def_km = max(0.1, min(100.0, float(d.get("default_km") or 5.0)))
                sid = run("INSERT INTO stores(name) VALUES(?)", (sname,))
                if not sid:
                    r_st = rows("SELECT id FROM stores WHERE name=?", (sname,))
                    sid = r_st[0]["id"] if r_st else None
                if sid:
                    for dist in rows("SELECT id FROM districts"):
                        run("INSERT INTO distances(district_id,store_id,km) VALUES(?,?,?)", (dist["id"], sid, def_km))
                return self.send(200, {"ok": True, "id": sid, "name": sname})

            if p == "/api/admin/add_product":
                if not self.admin(): return
                pname = (d.get("name") or "").strip()[:100]
                cat = (d.get("category") or "أخرى").strip()[:50]
                brand = (d.get("brand") or "").strip()[:50]
                size = (d.get("size") or "").strip()[:40]
                kind = d.get("kind") if d.get("kind") in ("monthly", "weekly") else "monthly"
                bc = (d.get("barcode") or "").strip()[:30]
                norm = db.norm_text(pname)
                if len(pname) < 2: return self.send(400, {"error": "اكتب اسم الصنف"})
                if rows("SELECT 1 FROM products WHERE name_norm=? OR name=?", (norm, pname)):
                    return self.send(400, {"error": "الصنف موجود مسبقاً"})
                pid = run("INSERT INTO products(name,unit,kind,qty_month,health,category,brand,size) VALUES(?,?,?,1,'yellow',?,?,?)",
                          (pname, size, kind, cat, brand, size))
                if not pid:
                    r_pr = rows("SELECT id FROM products WHERE name=?", (pname,))
                    pid = r_pr[0]["id"] if r_pr else None
                if pid:
                    try:
                        run("UPDATE products SET barcode=?, name_norm=? WHERE id=?", (bc or None, norm, pid))
                    except Exception:
                        pass
                    sid = str(d.get("store_id") or "").strip()
                    pr = float(d.get("price") or 0)
                    if sid.isdigit() and 0 < pr < 5000:
                        run("INSERT INTO prices(product_id,store_id,price,offer,source) VALUES(?,?,?,0,'admin')", (pid, int(sid), pr))
                        _c = db.conn()
                        try: log_price(_c, pid, int(sid), pr, "admin"); _c.commit()
                        finally: _c.close()
                return self.send(200, {"ok": True, "id": pid})
            if p == "/api/admin/del_store":
                if not self.admin(): return
                sid = int(d["store_id"])
                run("DELETE FROM prices WHERE store_id=?", (sid,))
                run("DELETE FROM distances WHERE store_id=?", (sid,))
                run("DELETE FROM submissions WHERE store_id=?", (sid,))
                run("UPDATE purchases SET store_id=NULL WHERE store_id=?", (sid,))
                run("DELETE FROM stores WHERE id=?", (sid,))
                return self.send(200, {"ok": True})

            if p == "/api/admin/del_product":
                if not self.admin(): return
                pid = int(d["product_id"])
                run("DELETE FROM prices WHERE product_id=?", (pid,))
                run("DELETE FROM household_needs WHERE product_id=?", (pid,))
                run("DELETE FROM submissions WHERE product_id=?", (pid,))
                run("DELETE FROM price_history WHERE product_id=?", (pid,))
                run("UPDATE products SET alt_id=NULL WHERE alt_id=?", (pid,))
                run("DELETE FROM products WHERE id=?", (pid,))
                return self.send(200, {"ok": True})

            
            if p == "/api/admin/auto_images":
                if not self.admin(): return
                missing = rows("SELECT id, name, barcode FROM products WHERE image_url IS NULL OR image_url='' LIMIT 10")
                updated = 0
                for r in missing:
                    img = fetch_off_image(r.get("barcode") or "", r.get("name") or "")
                    if img:
                        run("UPDATE products SET image_url=? WHERE id=?", (img, r["id"]))
                        updated += 1
                    time.sleep(0.4)
                rem = rows("SELECT COUNT(*) c FROM products WHERE image_url IS NULL OR image_url=''")[0]["c"]
                return self.send(200, {"updated": updated, "remaining": rem})

            if p == "/api/admin/scan_flyer":
                if not self.admin(): return
                key = os.environ.get("GEMINI_API_KEY", "").strip()
                if not key: return self.send(400, {"error": "أضف GEMINI_API_KEY في إعدادات Render أولاً"})
                b64 = (d.get("image_b64") or "").split(",")[-1]
                mime = d.get("mime") or "image/jpeg"
                if not b64: return self.send(400, {"error": "اختر صورة النشرة أولاً"})
                prods = rows("SELECT id, name, brand, size, category FROM products ORDER BY id")
                catalog = matching.prepare_catalog(prods)
                cats = catalog_categories()
                aliases = {r["alias"]: r["product_id"] for r in rows("SELECT alias, product_id FROM product_aliases")}
                brands = sorted({p["brand"] for p in prods if p.get("brand")})
                cat_lines = "\n".join(f'{p["id"]}|{p["brand"] or ""}|{p["name"]}|{p["size"] or ""}' for p in prods)[:30000]
                prompt = (
                    "You read Saudi supermarket offer flyers. Extract EVERY product with a price. "
                    "Return ONLY a JSON array. Each object has keys: "
                    "raw_name (full product text as written, Arabic preferred), "
                    "brand (Arabic; if it is one of KNOWN_BRANDS use that exact spelling; empty if store/unbranded), "
                    "name (product type and variant WITHOUT brand and WITHOUT size, Arabic, e.g. 'حليب كامل الدسم'), "
                    "size (e.g. '1 لتر', '500 جم', '12×600 مل', '30 حبة'; empty if not shown), "
                    "price (number, offer price), old_price (number, price before discount if shown, else 0), "
                    "category (one of CATEGORIES exactly), "
                    "match_id (id from CATALOG only if it is EXACTLY the same product: same brand, same type/variant, same size; else 0), "
                    "confidence (0-1), expires (YYYY-MM-DD or empty), "
                    "box_2d ([ymin,xmin,ymax,xmax] of the product photo only, normalized 0-1000, or [] if none).\n"
                    "KNOWN_BRANDS: " + "، ".join(brands) + "\n"
                    "CATEGORIES: " + "، ".join(cats) + "\n"
                    "CATALOG (id|brand|name|size):\n" + cat_lines
                )
                payload = json.dumps({
                    "contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": mime, "data": b64}}]}],
                    "generationConfig": {"response_mime_type": "application/json", "temperature": 0.1}
                }).encode("utf-8")
                url = "".join(["https://", "generativelanguage", ".", "googleapis", ".com", "/v1beta/models/gemini-3.5-flash-lite:generateContent"])
                req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json", "x-goog-api-key": key})
                try:
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        raw_resp = json.loads(resp.read().decode("utf-8"))
                    txt = raw_resp["candidates"][0]["content"]["parts"][0]["text"]
                    extracted = json.loads(txt)
                except Exception as ex:
                    return self.send(502, {"error": f"تعذر تحليل الصورة: {ex}"})
                results = []
                for item in (extracted if isinstance(extracted, list) else []):
                    rn = str(item.get("raw_name") or "").strip()
                    sz = str(item.get("size") or "").strip()
                    try:
                        pr = round(float(item.get("price")), 2)
                    except Exception:
                        continue
                    if pr <= 0:
                        continue
                    mi = matching.build_item(rn, sz, str(item.get("brand") or ""), str(item.get("name") or ""), catalog)
                    m = matching.match_item(mi, catalog, aliases, item.get("match_id") or None)
                    try:
                        op = round(float(item.get("old_price") or 0), 2)
                    except Exception:
                        op = 0
                    results.append({
                        "raw_name": rn, "size": sz, "brand": mi["brand"], "name": str(item.get("name") or "")[:80],
                        "price": pr, "old_price": op if op > pr else 0,
                        "confidence": round(float(item.get("confidence") or 0.8), 2),
                        "expires": clean_date(item.get("expires")),
                        "box": clean_box(item.get("box_2d") or []),
                        "status": m["status"], "product_id": m["product_id"], "score": m["score"],
                        "reasons": m["reasons"], "candidates": m["candidates"][:3],
                        "new": matching.suggest_new(mi, item, cats),
                    })
                return self.send(200, {"items": results, "categories": cats})

            if p == "/api/admin/apply_flyer":
                if not self.admin(): return
                return self.send(200, apply_flyer(d))
            if p == "/api/admin/del_flyer":
                if not self.admin(): return
                fid = int(d.get("flyer_id") or 0)
                run("delete from flyer_items where flyer_id=?", (fid,))
                run("delete from flyers where id=?", (fid,))
                return self.send(200, {"ok": True})
            if p == "/api/admin/expire_offers":
                if not self.admin(): return
                return self.send(200, {"restored": expire_offers(force=True)})



            if p == "/api/auth/forgot":
                if limited("fg" + ip, 5): return self.send(429, {"error": "محاولات كثيرة، انتظر دقيقة"})
                return self.send(200, forgot_send(d))
            if p == "/api/auth/code_reset":
                if limited("fg" + ip, 5): return self.send(429, {"error": "محاولات كثيرة، انتظر دقيقة"})
                return self.send(200, {"ok": True}, cookie=create_session(code_reset(d)))
            if p in ("/api/auth/register", "/api/auth/login", "/api/auth/reset"):
                if limited("auth" + ip, config.AUTH_LIMIT_PER_MIN): return self.send(429, {"error": "محاولات كثيرة، انتظر دقيقة"})
                if p.endswith("register"): uid, rc = register(d)
                elif p.endswith("reset"): uid, rc = reset_password(d)
                else: uid, rc = login(d), None
                return self.send(200, {"ok": True, "recovery": rc}, cookie=create_session(uid))
            if p == "/api/auth/logout":
                if self.token(): run("delete from sessions where token_hash=?", (tok_hash(self.token()),))
                return self.send(200, {"ok": True}, cookie="")
            if p.startswith("/api/admin/review"):
                if not self.admin(): return
                s = rows("select * from submissions where id=?", (int(d["id"]),))[0]
                if d["approve"]:
                    old = rows("select price from prices where product_id=? and store_id=?", (s["product_id"], s["store_id"]))
                    if old and abs(s["price"] - old[0]["price"]) / old[0]["price"] > 0.5 and not d.get("force"):
                        return self.send(409, {"error": "السعر يبتعد أكثر من 50% عن الحالي. هل تريد قبوله رغم ذلك؟"})
                    run("""insert into prices(product_id,store_id,price,source) values(?,?,?,'community')
                      on conflict(product_id,store_id) do update set price=excluded.price, source='community', updated_at=CURRENT_TIMESTAMP""", (s["product_id"], s["store_id"], s["price"]))
                    _c = db.conn()
                    try: log_price(_c, s["product_id"], s["store_id"], s["price"], "community"); _c.commit()
                    finally: _c.close()
                run("update submissions set status=? where id=?", ("approved" if d["approve"] else "rejected", s["id"]))
                return self.send(200, {"ok": True})
            us = self.user()
            if not us: return
            h = us["household_id"]
            if p == "/api/auth/delete_account":
                if (us.get("email") or "").lower() == "demo@misbartuwaiq.sa":
                    return self.send(400, {"error": "لا يمكن حذف الحساب التجريبي العام"})
                run("delete from sessions where user_id=?", (us["id"],))
                run("delete from users where id=?", (us["id"],))
                rem_users = rows("select count(*) c from users where household_id=?", (h,))[0]["c"]
                if rem_users == 0:
                    for tbl in ("needs", "budget_items", "household_budgets", "purchases"):
                        try:
                            run(f"delete from {tbl} where household_id=?", (h,))
                        except Exception:
                            pass
                    try:
                        run("delete from households where id=?", (h,))
                    except Exception:
                        pass
                return self.send(200, {"ok": True}, cookie="")

            if p == "/api/auth/recovery_new":
                if limited("rc" + ip, 5): return self.send(429, {"error": "محاولات كثيرة، انتظر دقيقة"})
                r = rows("select * from users where id=?", (us["id"],))[0]
                if not hmac.compare_digest(hash_pw(d.get("password") or "", r["salt"]), r["pw_hash"]): raise ValueError("كلمة المرور غير صحيحة")
                return self.send(200, {"recovery": set_recovery(us["id"])})
            if p == "/api/restore": return self.send(200, restore(h, d))
            if p == "/api/needs_save": return self.send(200, {"saved": save_needs(h, d.get("changes"))})
            if p == "/api/budget":
                if rows("select role from users where id=?", (us["id"],))[0]["role"] != "owner":
                    raise ValueError("تعديل الميزانية لصاحب الحساب فقط")
                m = d.get("month") or month_now()
                if isinstance(d.get("items"), dict):
                    tot = 0.0
                    c = db.conn()
                    try:
                        for cat, val in d["items"].items():
                            if cat not in db.BUDGET_CATS: continue
                            v = float(val or 0); assert 0 <= v < 10_000_000
                            tot += v
                            c.execute("insert into budget_items(household_id,month,category,amount) values(?,?,?,?) on conflict(household_id,month,category) do update set amount=excluded.amount", (h, m, cat, v))
                        c.execute("insert into household_budgets(household_id,month,amount) values(?,?,?) on conflict(household_id,month) do update set amount=excluded.amount", (h, m, tot))
                        c.commit()
                    finally:
                        c.close()
                    audit(h, us["id"], "budget_items", f"{m}:{tot}")
                    return self.send(200, {"ok": True, "total": tot})
                amt = float(d["amount"]); assert 0 <= amt < 10_000_000
                run("insert into household_budgets(household_id,month,amount) values(?,?,?) on conflict(household_id,month) do update set amount=excluded.amount", (h, m, amt))
                audit(h, us["id"], "budget", f"{m}:{amt}")
                return self.send(200, {"ok": True})
            if p == "/api/budget_copy":
                if rows("select role from users where id=?", (us["id"],))[0]["role"] != "owner":
                    raise ValueError("تعديل الميزانية لصاحب الحساب فقط")
                pm = copy_prev_budget(h, d.get("month") or month_now())
                return self.send(200, {"ok": True, "copied_from": pm})
            if p == "/api/purchase":
                amt = float(d["amount"]); assert 0 <= amt < 10_000_000
                cat = d.get("category") if d.get("category") in db.BUDGET_CATS else "أخرى"
                run("insert into purchases(household_id,month,who,store_id,category,amount,note) values(?,?,?,?,?,?,?)", (h, d.get("month") or month_now(), (d.get("who") or us["name"])[:40], d.get("store_id"), cat, amt, (d.get("note") or "")[:200]))
                return self.send(200, {"ok": True})
            if p == "/api/checkout":
                return self.send(200, do_checkout(h, us["name"], d.get("items") or []))
            if p == "/api/family/rotate-code":
                if us.get("role") != "owner": return self.send(403, {"error": "للمالك فقط"})
                nc = secrets.token_hex(3).upper()
                run("UPDATE households SET invite_code=? WHERE id=?", (nc, h))
                return self.send(200, {"code": nc})

            if p == "/api/submit":
                pr = float(d["price"]); assert 0 < pr < 5000
                run("insert into submissions(product_id,store_id,price,nick) values(?,?,?,?)", (int(d["product_id"]), int(d["store_id"]), pr, us["name"]))
                return self.send(200, {"ok": True, "msg": "تم الاستلام وهو قيد المراجعة"})
            self.send(404, {"error": "غير موجود"})
        except (KeyError, ValueError, AssertionError, IndexError, json.JSONDecodeError, TypeError) as e:
            self.send(400, {"error": str(e) if isinstance(e, ValueError) else "بيانات غير صالحة"})

def main():
    db.init()
    for kw in ("طماطم", "خيار", "موز"):
        run("update products set category='الخضار والفواكه' where name like ? and category!='الخضار والفواكه'", (f"%{kw}%",))

    if config.PRODUCTION and config.ADMIN_KEY == "change-me-now": raise SystemExit("غيّر MIRA_ADMIN_KEY قبل التشغيل في وضع الإنتاج")
    srv = ThreadingHTTPServer((config.HOST, config.PORT), H)
    print(f"{config.APP_NAME} يعمل على http://{config.HOST}:{config.PORT}")
    try: srv.serve_forever()
    except KeyboardInterrupt: pass

if __name__ == "__main__": main()
