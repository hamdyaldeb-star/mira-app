"""يولّد ملف أسعار CSV من مصادر مرخّصة (feed/prices_auto.csv). لا يكتب في قاعدة البيانات مباشرة؛
يرسله سير العمل إلى /api/admin/import الذي يطبّق درع الـ50%.
قبل إضافة أي مصدر: راجع شروط استخدام المتجر وملف robots.txt، وفضّل API رسمياً أو اتفاقية معه."""
import csv, os, sys, urllib.parse, urllib.robotparser

def allowed(url, agent="MiraBot"):
    rp = urllib.robotparser.RobotFileParser(); rp.set_url(urllib.parse.urljoin(url, "/robots.txt")); rp.read()
    return rp.can_fetch(agent, url)

class SourceBase:
    store = ""          # اسم المتجر كما في قاعدة البيانات (بندة، الدانوب، ...)
    def fetch(self):    # يرجع قائمة (اسم_المنتج_كما_في_الكتالوج, سعر, عرض 0/1)
        raise NotImplementedError

SOURCES = []   # أضف كائنات المصادر هنا بعد التحقق القانوني

def main(out="feed/prices_auto.csv"):
    rows, failed = [], []
    for s in SOURCES:
        try:
            for name, price, offer in s.fetch(): rows.append((name, s.store, price, int(bool(offer))))
        except Exception as e:
            failed.append((s.store, str(e)))   # فشل متجر لا يمسح أسعاره: يبقى آخر سعر معروف بتاريخه
    for st, err in failed: print(f"::warning::فشل جلب {st}: {err}")
    if not rows: print("لا توجد أسعار آلية هذا الأسبوع"); return
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["product", "store", "price", "offer"]); w.writerows(rows)
    print(f"كُتب {len(rows)} سعراً في {out}")

if __name__ == "__main__": main()
