import sqlite3, os, re, random, config
import psycopg2
from psycopg2.extras import RealDictCursor

URL = os.environ.get("DATABASE_URL", "").strip()
PG = URL.startswith(("postgres://", "postgresql://"))

def norm_text(s):
    s = re.sub(r'[\u064B-\u0652\u0640]', '', str(s or ''))
    return re.sub('[إأآ]', 'ا', s).replace('ى', 'ي').replace('ة', 'ه').strip().lower()

class CurWrap:
    def __init__(self, cur, lid=None): self._cur, self.lastrowid = cur, lid
    def __getattr__(self, k): return getattr(self._cur, k)
    def __iter__(self): return iter(self._cur)

class Wrap:
    def __init__(self, c): self.c, self.lastrowid = c, None
    def execute(self, q, p=()):
        if PG:
            is_ignore = "or ignore" in q.lower()
            q = q.replace("?", "%s").replace("insert or ignore", "insert").replace("INSERT OR IGNORE", "INSERT")
            ql = q.lstrip().lower()
            is_ins = ql.startswith("insert")
            needs_id = is_ins and any(t in ql for t in ("into households", "into users", "into districts", "into products", "into stores", "into flyers"))
            if is_ins and is_ignore and "on conflict" not in ql and not needs_id:
                q = q.rstrip(" ;") + " ON CONFLICT DO NOTHING"
            if needs_id and "returning" not in ql:
                q = q.rstrip(" ;") + " RETURNING id"
            cur = self.c.cursor(cursor_factory=RealDictCursor)
            cur.execute(q, p)
            lid = None
            if needs_id:
                r = cur.fetchone()
                lid = r["id"] if r else None
            self.lastrowid = lid
            return CurWrap(cur, lid)
        cur = self.c.execute(q, p)
        self.lastrowid = cur.lastrowid
        return cur


    def commit(self): self.c.commit()
    def rollback(self): self.c.rollback()
    def close(self): self.c.close()

def conn():
    if PG:
        return Wrap(psycopg2.connect(URL.replace("postgres://", "postgresql://", 1)))
    base = os.path.dirname(os.path.abspath(__file__))
    path = config.DB_PATH if os.path.isabs(config.DB_PATH) else os.path.join(base, config.DB_PATH)
    c = sqlite3.connect(path, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return Wrap(c)
SCHEMA = """
CREATE TABLE IF NOT EXISTS stores(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS districts(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS distances(district_id INTEGER, store_id INTEGER, km REAL NOT NULL CHECK(km>=0),
  PRIMARY KEY(district_id, store_id));
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, unit TEXT,
  kind TEXT NOT NULL CHECK(kind IN('monthly','weekly')), qty_month REAL NOT NULL DEFAULT 1,
  health TEXT NOT NULL DEFAULT 'yellow' CHECK(health IN('green','yellow','red')), alt_id INTEGER);
CREATE TABLE IF NOT EXISTS prices(id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, store_id INTEGER NOT NULL,
  price REAL NOT NULL CHECK(price>=0), offer INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'seed',
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(product_id, store_id));
CREATE TABLE IF NOT EXISTS submissions(id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, store_id INTEGER NOT NULL,
  price REAL NOT NULL CHECK(price>0), nick TEXT, status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS budgets(id INTEGER PRIMARY KEY, month TEXT UNIQUE NOT NULL, amount REAL NOT NULL);
CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY, month TEXT NOT NULL, who TEXT, store_id INTEGER,
  amount REAL NOT NULL CHECK(amount>=0), note TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS inventory(product_id INTEGER PRIMARY KEY, on_hand REAL NOT NULL DEFAULT 0);
"""

MIGRATIONS = [
    "CREATE INDEX IF NOT EXISTS idx_prices_ps ON prices(product_id, store_id)",
    "CREATE INDEX IF NOT EXISTS idx_sub_status ON submissions(status)",
    "CREATE INDEX IF NOT EXISTS idx_pur_month ON purchases(month)",
    "ALTER TABLE products ADD COLUMN category TEXT",
    "ALTER TABLE products ADD COLUMN brand TEXT",
    "ALTER TABLE products ADD COLUMN size TEXT",
    "ALTER TABLE products ADD COLUMN selected INTEGER NOT NULL DEFAULT 1",
    "CREATE TABLE IF NOT EXISTS households(id INTEGER PRIMARY KEY, name TEXT NOT NULL, invite_code TEXT UNIQUE NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
    "CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, salt TEXT NOT NULL, pw_hash TEXT NOT NULL, household_id INTEGER NOT NULL REFERENCES households(id), role TEXT NOT NULL DEFAULT 'owner', created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
    "CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS household_needs(household_id INTEGER NOT NULL, product_id INTEGER NOT NULL, qty REAL NOT NULL, selected INTEGER NOT NULL DEFAULT 1, on_hand REAL NOT NULL DEFAULT 0, PRIMARY KEY(household_id, product_id))",
    "CREATE TABLE IF NOT EXISTS household_budgets(household_id INTEGER NOT NULL, month TEXT NOT NULL, amount REAL NOT NULL, PRIMARY KEY(household_id, month))",
    "CREATE TABLE IF NOT EXISTS reset_codes(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, code_hash TEXT NOT NULL, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
    "CREATE INDEX IF NOT EXISTS idx_reset_user ON reset_codes(user_id)",
    "ALTER TABLE purchases ADD COLUMN household_id INTEGER",
    "CREATE INDEX IF NOT EXISTS idx_pur_h ON purchases(household_id, month)",
    "ALTER TABLE users ADD COLUMN recovery_salt TEXT",
    "ALTER TABLE users ADD COLUMN recovery_hash TEXT",
    "CREATE TABLE IF NOT EXISTS budget_items(household_id INTEGER NOT NULL, month TEXT NOT NULL, category TEXT NOT NULL, amount REAL NOT NULL DEFAULT 0, PRIMARY KEY(household_id, month, category))",
    "ALTER TABLE purchases ADD COLUMN category TEXT DEFAULT 'أخرى'",
    "CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY, household_id INTEGER, user_id INTEGER, action TEXT, detail TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
    # باقات عروض المتاجر (النشرات) وأصنافها
    "CREATE TABLE IF NOT EXISTS flyers(id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL, title TEXT, image_blob TEXT, starts TEXT, expires TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
    "CREATE INDEX IF NOT EXISTS idx_flyers_store ON flyers(store_id, expires)",
    "CREATE TABLE IF NOT EXISTS flyer_items(id INTEGER PRIMARY KEY, flyer_id INTEGER NOT NULL, product_id INTEGER NOT NULL, raw_name TEXT, size TEXT, price REAL NOT NULL, prev_price REAL, prev_offer INTEGER, restored INTEGER NOT NULL DEFAULT 0)",
    "CREATE INDEX IF NOT EXISTS idx_fi_flyer ON flyer_items(flyer_id)",
    # ذاكرة الربط: اسم الصنف كما يظهر في النشرات -> الصنف في مِيرة
    "CREATE TABLE IF NOT EXISTS product_aliases(alias TEXT PRIMARY KEY, product_id INTEGER NOT NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)",
    # تاريخ انتهاء العرض على السعر
    "ALTER TABLE prices ADD COLUMN offer_until TEXT",
]

BUDGET_CATS = [
    "الطازج واللحوم",
    "الألبان والمخبوزات",
    "التموين والأرز",
    "الفواكه والخضار",
    "المنظفات والعناية",
    "المشروبات والقهوة",
    "أخرى"
]

STORES = ["بندة","الدانوب","العثيم","التميمي","لولو"]
DISTRICTS = {
    "النسيم": [2.5, 3.8, 4.5, 6.0, 7.2], "الصفا": [1.8, 4.2, 3.0, 5.5, 6.1],
    "الروضة": [1.2, 2.0, 5.1, 3.4, 4.8], "الحمراء": [2.9, 1.5, 4.0, 2.8, 3.5],
    "أبحر الشمالية": [6.5, 5.0, 8.2, 7.4, 9.0], "أبحر الجنوبية": [5.2, 4.1, 7.0, 6.2, 7.8],
    "الشاطئ": [3.1, 2.4, 6.3, 3.9, 5.2], "السلامة": [1.5, 2.2, 4.1, 3.6, 5.0],
    "المروة": [2.0, 3.5, 2.4, 4.8, 4.2], "الفيصلية": [1.6, 2.8, 3.4, 4.2, 4.5],
    "النعيم": [2.1, 1.9, 3.8, 3.5, 4.6], "المحمدية": [3.4, 2.6, 4.9, 4.1, 5.5],
    "البساتين": [4.0, 3.1, 5.6, 4.7, 6.2], "المرجان": [4.8, 3.8, 6.5, 5.4, 7.0],
    "النهضة": [2.7, 2.0, 4.5, 3.3, 4.9], "الزهراء": [2.3, 1.8, 4.3, 3.1, 4.7],
    "الخالدية": [2.6, 1.7, 4.6, 3.0, 4.4], "العزيزية": [2.4, 3.6, 3.9, 5.2, 5.8],
    "السامر": [3.5, 5.2, 2.8, 6.8, 5.4], "الأجاويد": [4.5, 7.2, 3.8, 8.5, 6.9],
    "الحمدانية": [5.8, 6.9, 4.5, 8.2, 7.5], "طيبة": [6.4, 7.5, 5.1, 8.8, 8.1],
    "الريان": [4.9, 6.1, 3.9, 7.4, 6.7], "المنار": [3.8, 5.4, 3.1, 6.6, 5.2],
    "الواحة": [3.2, 4.8, 2.9, 6.1, 5.0], "السليمانية": [2.8, 4.4, 3.7, 5.8, 6.3],
    "الجامعة": [3.1, 4.9, 4.2, 6.3, 6.8], "الفيحاء": [2.7, 4.3, 3.8, 5.7, 6.2],
    "بني مالك": [2.5, 3.9, 3.6, 5.4, 6.0], "مشرفة": [2.2, 3.4, 3.5, 4.9, 5.5],
    "الرويس": [3.3, 2.5, 4.8, 3.7, 4.6], "البلد": [4.2, 3.8, 5.5, 4.9, 5.1],
}
FR, SP, CF, BB, CN, SN = "الفواكه والخضار","البهارات والتوابل","القهوة والمشروبات الساخنة","مستلزمات الأطفال","معلبات وجاهزة","وجبات خفيفة"
D, G, O, B, F, C, DR = "الألبان والأجبان","التموين والأرز","الزيوت والسمن","المخبوزات","الطازج واللحوم","المنظفات","المشروبات"

CATALOG = [
 ("حليب كامل الدسم","المراعي","1 لتر",D,"weekly",16,"yellow",6.5),("حليب قليل الدسم","المراعي","1 لتر",D,"weekly",0,"green",6.8),
 ("حليب طويل الأجل","نادك","1 لتر",D,"weekly",8,"yellow",6.2),("لبن","المراعي","1 لتر",D,"weekly",8,"green",5.5),
 ("لبن","نادك","1 لتر",D,"weekly",0,"green",5.2),("جبنة شرائح","المراعي","200 جم",D,"weekly",4,"yellow",11),
 ("زبادي طبيعي","الصافي","1 كجم",D,"weekly",4,"green",9),("قشطة","نادك","155 جم",D,"weekly",2,"yellow",5),
 ("أرز بسمتي","أبو كاس","5 كجم",G,"monthly",2,"yellow",42),("أرز بسمتي","الوليمة","5 كجم",G,"monthly",0,"yellow",45),
 ("سكر","الأسرة","2 كجم",G,"monthly",2,"red",9),("دقيق","نادك","2 كجم",G,"monthly",1,"yellow",7.5),
 ("شاي","ربيع","100 كيس",G,"monthly",2,"green",14),("معكرونة","الوليمة","400 جم",G,"monthly",8,"yellow",3.2),
 ("تونة","جود صن","4 علب",G,"monthly",3,"green",16),("عدس","الوليمة","1 كجم",G,"monthly",2,"green",9),
 ("زيت دوار الشمس","عافية","1.5 لتر",O,"monthly",2,"green",18),("زيت نباتي","لوزين","1.5 لتر",O,"monthly",0,"yellow",15),
 ("سمن نباتي","الوليمة","1 كجم",O,"monthly",1,"red",16),("زيت زيتون","عافية","500 مل",O,"monthly",1,"green",32),
 ("خبز توست أبيض","مخبوزات المتجر","600 جم",B,"weekly",8,"yellow",5),("خبز بر أسمر","مخبوزات المتجر","600 جم",B,"weekly",0,"green",6),
 ("خبز صامولي","مخبوزات المتجر","6 حبات",B,"weekly",8,"yellow",4),("كيك","المراعي","كرتون",B,"weekly",4,"red",8),
 ("دجاج طازج","الوطنية","1.2 كجم",F,"weekly",8,"green",19),("بيض","الوطنية","30 حبة",F,"weekly",4,"green",19),
 ("لحم غنم مبرد","طازج","كجم",F,"weekly",4,"yellow",55),("طماطم","طازج","كجم",F,"weekly",12,"green",4),
 ("خيار","طازج","كجم",F,"weekly",8,"green",4),("موز","طازج","كجم",F,"weekly",8,"green",6),
 ("سائل جلي","فيري","1 لتر",C,"monthly",2,"yellow",14),("منظف غسيل","تايد","3 كجم",C,"monthly",2,"yellow",32),
 ("معقم أسطح","ديتول","500 مل",C,"monthly",1,"yellow",18),("مناديل","فاين","كرتون",C,"monthly",2,"yellow",16),
 ("عصير معلب","الصافي","1 لتر",DR,"weekly",4,"red",7.5),("عصير طبيعي بدون سكر","الصافي","1 لتر",DR,"weekly",0,"green",9),
 ("مياه","نوفا","12×600 مل",DR,"weekly",8,"green",9),("مياه","العين","12×600 مل",DR,"weekly",0,"green",8.5),
 ("تفاح","طازج","كجم",FR,"weekly",8,"green",8),("برتقال","طازج","كجم",FR,"weekly",8,"green",5),("تمر سكري","تمور القصيم","3 كجم",FR,"monthly",1,"yellow",45),
 ("ليمون","طازج","كجم",FR,"weekly",4,"green",7),("بطاطس","طازج","كجم",FR,"weekly",8,"green",3.5),("بصل","طازج","كجم",FR,"weekly",8,"green",2.5),
 ("جزر","طازج","كجم",FR,"weekly",4,"green",3),("خس","طازج","حبة",FR,"weekly",4,"green",4),
 ("بهارات كبسة","عطارة المتجر","100 جم",SP,"monthly",2,"green",6),("هيل","عطارة المتجر","50 جم",SP,"monthly",1,"green",22),("كمون","عطارة المتجر","100 جم",SP,"monthly",1,"green",5),
 ("ملح","عطارة المتجر","1 كجم",SP,"monthly",1,"yellow",2),("فلفل أسود","عطارة المتجر","100 جم",SP,"monthly",1,"green",7),("مكعبات مرق","كنور","24 مكعب",SP,"monthly",2,"red",9),
 ("نسكافيه جولد","نسكافيه","200 جم",CF,"monthly",1,"yellow",48),("نسكافيه 3 في 1","نسكافيه","24 كيس",CF,"monthly",1,"red",17),
 ("قهوة عربية بالهيل","قهوة المتجر","500 جم",CF,"monthly",1,"green",35),("شاي أخضر","ليبتون","25 كيس",CF,"monthly",1,"green",11),
 ("حفاضات مقاس 4","بامبرز","58 حفاضة",BB,"monthly",2,"green",75),("حليب أطفال","نان","400 جم",BB,"monthly",2,"green",58),
 ("سيريلاك","نستله","350 جم",BB,"monthly",2,"green",21),("مناديل مبللة","جونسون","80 منديل",BB,"monthly",3,"green",9),("شامبو أطفال","جونسون","300 مل",BB,"monthly",1,"green",17),
 ("فول مدمس","الوليمة","400 جم",CN,"monthly",6,"green",3),("حمص معلب","الوليمة","400 جم",CN,"monthly",4,"green",3.5),("صلصة طماطم","الوليمة","400 جم",CN,"monthly",4,"yellow",3),
 ("كورن فليكس","كيلوجز","500 جم",CN,"monthly",2,"yellow",19),("عسل","عسل المتجر","500 جم",CN,"monthly",1,"yellow",45),
 ("بسكويت ماري","الوليمة","200 جم",SN,"weekly",4,"yellow",3),("شيبس","ليز","170 جم",SN,"weekly",4,"red",7),("شوكولاتة","كيت كات","4 أصابع",SN,"weekly",4,"red",3),
 ("فيليه سمك","طازج","كجم",F,"weekly",4,"green",38),("جبنة كريمي","المراعي","500 جم",D,"weekly",2,"yellow",13),("زبدة","المراعي","200 جم",D,"weekly",2,"red",11),
 ("صابون يدين","ديتول","250 مل",C,"monthly",3,"yellow",9),("أكياس نفايات","فاين","30 كيس",C,"monthly",2,"yellow",8),("معجون أسنان","كولجيت","100 مل",C,"monthly",3,"yellow",9),
]

def full(i): return f"{i[1]} {i[0]} {i[2]}"
ALTS = {("سكر","الأسرة","2 كجم"):None,("حليب كامل الدسم","المراعي","1 لتر"):("حليب قليل الدسم","المراعي","1 لتر"),
        ("خبز توست أبيض","مخبوزات المتجر","600 جم"):("خبز بر أسمر","مخبوزات المتجر","600 جم"),
        ("عصير معلب","الصافي","1 لتر"):("عصير طبيعي بدون سكر","الصافي","1 لتر"),
        ("سمن نباتي","الوليمة","1 كجم"):("زيت زيتون","عافية","500 مل")}

def ensure_catalog(c):
    names = {full(i) for i in CATALOG}
    legacy = [r["id"] for r in c.execute("select id,name from products where category is null") if r["name"] not in names]
    for pid in legacy:
        for t in ("prices","inventory","submissions"): c.execute(f"delete from {t} where product_id=?", (pid,))
        c.execute("delete from products where id=?", (pid,))
    for i in CATALOG:
        n = full(i)
        row = c.execute("select id from products where name=?", (n,)).fetchone()
        if row:
            c.execute("update products set category=?,brand=?,size=?,unit=?,kind=? where id=?", (i[3], i[1], i[2], i[2], i[4], row["id"])); continue
        pid = c.execute("insert into products(name,unit,kind,qty_month,health,category,brand,size) values(?,?,?,?,?,?,?,?)",
                        (n, i[2], i[4], i[5], i[6], i[3], i[1], i[2])).lastrowid
        rnd = random.Random(n)
        for sid in range(1, 6):
            p = round(i[7] * rnd.uniform(0.92, 1.12), 2); off = 1 if rnd.random() < 0.2 else 0
            if off: p = round(p * 0.85, 2)
            c.execute("insert or ignore into prices(product_id,store_id,price,offer) values(?,?,?,?)", (pid, sid, p, off))
    for k, v in ALTS.items():
        if v: c.execute("update products set alt_id=(select id from products where name=?) where name=?", (full((v[0], v[1], v[2])), full((k[0], k[1], k[2]))))
    c.commit()

def init():
    c = conn()
    ddl = SCHEMA.replace("INTEGER PRIMARY KEY", "SERIAL PRIMARY KEY") if PG else SCHEMA
    for stmt in ddl.strip().split(";"):
        if stmt.strip(): c.execute(stmt)
    extra_cols = [
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS name_norm TEXT",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS barcode TEXT",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_prod_barcode ON products(barcode)",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS image_url TEXT",
        "CREATE INDEX IF NOT EXISTS idx_prod_norm ON products(name_norm)",
        "ALTER TABLE products ADD COLUMN IF NOT EXISTS image_blob TEXT",

    ]
    for sql in (MIGRATIONS + extra_cols):
        try:
            s = sql.replace("INTEGER PRIMARY KEY", "SERIAL PRIMARY KEY") if PG else sql
            if PG and "ADD COLUMN " in s and "IF NOT EXISTS" not in s:
                s = s.replace("ADD COLUMN ", "ADD COLUMN IF NOT EXISTS ")
            if not PG:
                s = s.replace("ADD COLUMN IF NOT EXISTS ", "ADD COLUMN ")
            c.execute(s); c.commit()
        except Exception:
            c.rollback()
    for idx, s in enumerate(STORES, 1):
                c.execute("insert into stores(id, name) values(?,?) on conflict do nothing", (idx, s))
    for d, kms in DISTRICTS.items():
        row = c.execute("select id from districts where name=?", (d,)).fetchone()
        if row:
            did = row["id"]
        else:
            did = c.execute("insert into districts(name) values(?)", (d,)).lastrowid
        for i, k in enumerate(kms):
            c.execute("insert into distances(district_id, store_id, km) values(?,?,?) on conflict(district_id, store_id) do nothing", (did, i + 1, k))
    c.commit()

    ensure_catalog(c)
    sids = [r["id"] for r in c.execute("select id from stores order by id").fetchall()]
    for i in CATALOG:
        n = full(i)
        row = c.execute("select id from products where name=?", (n,)).fetchone()
        if not row: continue
        pid = row["id"]
        rnd = random.Random(n)
        for sid in sids:
            p = round(i[7] * rnd.uniform(0.92, 1.12), 2)
            off = 1 if rnd.random() < 0.2 else 0
            if off: p = round(p * 0.85, 2)
            c.execute("insert into prices(product_id,store_id,price,offer) values(?,?,?,?) on conflict(product_id,store_id) do nothing", (pid, sid, p, off))
    c.commit()

    for r in c.execute("select id, name from products").fetchall():
        c.execute("update products set name_norm=? where id=?", (norm_text(r["name"]), r["id"]))
    c.execute("CREATE TABLE IF NOT EXISTS price_history(id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, store_id INTEGER NOT NULL, price REAL NOT NULL, observed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, source TEXT DEFAULT 'seed', confidence REAL DEFAULT 1.0)".replace("INTEGER PRIMARY KEY", "SERIAL PRIMARY KEY" if PG else "INTEGER PRIMARY KEY"))
    c.execute("CREATE INDEX IF NOT EXISTS idx_ph_pso ON price_history(product_id, store_id, observed_at)")
    if c.execute("select count(*) as cnt from price_history").fetchone()["cnt"] == 0:
        c.execute("insert into price_history(product_id, store_id, price, source) select product_id, store_id, price, source from prices")
    c.commit()
    c.close()

