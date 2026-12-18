"""نسخ احتياطي/استعادة لقاعدة PostgreSQL بصيغة JSON مضغوطة، مستقل عن إصدار الخادم.
النسخ:    DATABASE_URL=... python tools/backup_pg.py dump  out.json.gz
الاستعادة: DATABASE_URL=... python tools/backup_pg.py restore in.json.gz   (على قاعدة جديدة بعد db.init())"""
import os, sys, json, gzip, datetime
import psycopg2, psycopg2.extras

def tables(cur):
    cur.execute("select table_name from information_schema.tables where table_schema='public' and table_type='BASE TABLE' order by 1")
    return [r["table_name"] for r in cur.fetchall()]

def dump(url, out):
    con = psycopg2.connect(url); cur = con.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    data = {"_meta": {"at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "format": 1}}
    for t in tables(cur):
        cur.execute(f'select * from "{t}"'); data[t] = [dict(r) for r in cur.fetchall()]
    with gzip.open(out, "wt", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, default=str)
    print("tables:", len(data) - 1, "rows:", sum(len(v) for k, v in data.items() if k != "_meta"))

def restore(url, src):
    data = json.load(gzip.open(src, "rt", encoding="utf-8")); con = psycopg2.connect(url); cur = con.cursor()
    for t, rows in data.items():
        if t == "_meta" or not rows: continue
        cols = list(rows[0].keys()); q = f'insert into "{t}"({",".join(chr(34)+c+chr(34) for c in cols)}) values({",".join(["%s"]*len(cols))}) on conflict do nothing'
        for r in rows: cur.execute(q, [r[c] for c in cols])
        if "id" in cols:
            cur.execute("select pg_get_serial_sequence(%s,'id')", (t,)); seq = cur.fetchone()[0]
            if seq: cur.execute(f"select setval(%s, coalesce((select max(id) from \"{t}\"),1))", (seq,))
    con.commit(); print("restored")

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("dump", "restore"): sys.exit(__doc__)
    url = os.environ.get("DATABASE_URL", "").strip() or sys.exit("DATABASE_URL غير مضبوط")
    (dump if sys.argv[1] == "dump" else restore)(url, sys.argv[2])
