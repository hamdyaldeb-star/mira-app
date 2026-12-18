"""مطابقة أصناف النشرات مع أصناف مِيرة بدقة.

كل صنف في النشرة يُفكَّك إلى: الماركة + النوع + الحجم، ثم يُقارن كل جزء على حدة
مع أصناف مِيرة. الربط التلقائي لا يتم إلا إذا اتفقت الماركة والحجم والنوع معاً،
وإلا يُقترح للمراجعة أو يُقترح كصنف جديد.
"""
import re

import db

# ---------- تطبيع النص ----------
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")
STOP = {"عرض", "عروض", "جديد", "حجم", "عبوه", "عبوات", "سعر", "فقط", "ريال", "رس", "ر.س", "مع", "من", "في", "و",
        "توفير", "خصم", "اشتر", "مجانا", "مجاني", "هديه", "special", "offer", "new"}
# أصناف لها ماركة عامة (المتجر نفسه) فلا تُشترط مطابقة الماركة
GENERIC_BRANDS = {"طازج", "مخبوزات المتجر", "عطاره المتجر", "قهوه المتجر", "عسل المتجر", "المتجر", "عام", "اخري"}
# كلمات متعارضة: وجود كلمة مختلفة من المجموعة نفسها يعني صنفاً مختلفاً
CONFLICTS = [
    {"كامل", "قليل", "خالي"},
    {"ابيض", "اسمر", "بر"},
    {"اخضر", "احمر", "اسود"},
    {"طازج", "مجمد", "مبرد"},
    {"دجاج", "لحم", "غنم", "بقر", "سمك", "تونه"},
    {"بسمتي", "مزه", "مصري", "امريكي"},
    {"زيتون", "دوار", "ذره", "نباتي"},
]
UNIT_MAP = {
    "مل": ("ml", 1), "ملل": ("ml", 1), "ml": ("ml", 1), "مللتر": ("ml", 1), "ملليلتر": ("ml", 1),
    "لتر": ("ml", 1000), "ل": ("ml", 1000), "l": ("ml", 1000), "ltr": ("ml", 1000), "litre": ("ml", 1000), "liter": ("ml", 1000), "لترات": ("ml", 1000),
    "جم": ("g", 1), "غ": ("g", 1), "غم": ("g", 1), "جرام": ("g", 1), "غرام": ("g", 1), "g": ("g", 1), "gm": ("g", 1), "جمم": ("g", 1),
    "كجم": ("g", 1000), "كغ": ("g", 1000), "كيلو": ("g", 1000), "كيلوجرام": ("g", 1000), "كيلوغرام": ("g", 1000), "kg": ("g", 1000), "كلغ": ("g", 1000),
}
COUNT_UNITS = {
    "حبه": "حبه", "حبات": "حبه", "pcs": "حبه", "pc": "حبه", "قطعه": "حبه", "قطع": "حبه",
    "كيس": "كيس", "اكياس": "كيس", "bags": "كيس",
    "علبه": "علبه", "علب": "علبه", "can": "علبه", "cans": "علبه",
    "مكعب": "مكعب", "مكعبات": "مكعب",
    "حفاضه": "حفاضه", "حفاضات": "حفاضه",
    "منديل": "منديل", "مناديل": "منديل",
    "اصابع": "اصبع", "اصبع": "اصبع",
    "رول": "رول", "رولات": "رول", "لفه": "رول",
}


def norm(s):
    s = db.norm_text(str(s or "").translate(AR_DIGITS))
    s = re.sub(r"[^\w\s.×x*]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def strip_al(w):
    for pre in ("بال", "وال", "لل"):
        if w.startswith(pre) and len(w) > len(pre) + 2:
            return w[len(pre):]
    return w[2:] if w.startswith("ال") and len(w) > 4 else w


def stem(w):
    w = strip_al(w)
    if len(w) > 3 and w.endswith("ه"):
        w = w[:-1]
    return w


# ---------- الحجم ----------
SIZE_RE = re.compile(r"(?:(\d+(?:\.\d+)?)\s*[×x*]\s*)?(\d+(?:\.\d+)?)?\s*([a-z\u0600-\u06FF]+)")


def parse_size(s):
    """يرجع (نوع الوحدة، الكمية للوحدة الواحدة، عدد الوحدات) أو None."""
    t = norm(s)
    if not t:
        return None
    for m in SIZE_RE.finditer(t):
        pack, val, unit = m.group(1), m.group(2), m.group(3)
        u = unit
        if u in UNIT_MAP or u in COUNT_UNITS:
            pass
        elif u.startswith("و") and u[1:] in UNIT_MAP:   # "ولتر"
            u = u[1:]
        else:
            continue
        v = float(val) if val else 1.0
        n = float(pack) if pack else 1.0
        if u in UNIT_MAP:
            kind, mul = UNIT_MAP[u]
            return (kind, round(v * mul, 3), n)
        return ("n:" + COUNT_UNITS[u], 1.0, v * n)
    return None


def size_text_tokens(s):
    """كلمات الحجم لحذفها من اسم النوع."""
    return set(norm(s).split())


def same_size(a, b):
    if not a or not b:
        return None          # غير معروف
    if a[0] != b[0]:
        return False
    if abs(a[2] - b[2]) > 0.01:
        return False
    return abs(a[1] - b[1]) <= max(0.03 * max(a[1], b[1]), 0.5)


def fmt_size(z):
    if not z:
        return ""
    kind, v, n = z
    if kind.startswith("n:"):
        return f"{int(n) if n == int(n) else n} {kind[2:]}"
    if kind == "ml":
        txt = f"{v / 1000:g} لتر" if v >= 1000 else f"{v:g} مل"
    else:
        txt = f"{v / 1000:g} كجم" if v >= 1000 else f"{v:g} جم"
    return f"{int(n)}×{txt}" if n > 1 else txt


# ---------- الماركة والنوع ----------
def brand_key(b):
    return " ".join(strip_al(w) for w in norm(b).split())


def is_generic(b):
    nb = norm(b)
    return (not nb) or nb in GENERIC_BRANDS or nb.endswith("المتجر")


def type_tokens(name, brand="", size=""):
    drop = set(norm(brand).split()) | {strip_al(w) for w in norm(brand).split()} | size_text_tokens(size)
    out = []
    for w in norm(name).split():
        if w in drop or strip_al(w) in drop or w in STOP or re.fullmatch(r"[\d.×x*]+", w):
            continue
        if w in UNIT_MAP or w in COUNT_UNITS:
            continue
        out.append(stem(w))
    return out


def tok_match(a, b):
    return a == b or (len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a)))


def type_sim(ta, tb):
    if not ta or not tb:
        return 0.0
    hits = sum(1 for a in ta if any(tok_match(a, b) for b in tb))
    hits_b = sum(1 for b in tb if any(tok_match(a, b) for a in ta))
    dice = (hits + hits_b) / (len(ta) + len(tb))
    sa, sb = set(ta), set(tb)
    for g in CONFLICTS:
        x, y = sa & g, sb & g
        if x and y and not (x & y):
            return dice * 0.3
    return dice


# ---------- تجهيز كتالوج مِيرة ----------
def prepare_catalog(prods):
    cat = []
    for p in prods:
        brand = p.get("brand") or ""
        size = p.get("size") or ""
        cat.append({
            "id": p["id"], "name": p["name"], "brand": brand, "size": size, "category": p.get("category") or "",
            "bkey": brand_key(brand), "generic": is_generic(brand),
            "tokens": type_tokens(p["name"], brand, size), "z": parse_size(size or p["name"]),
        })
    return cat


def signature(brand, tokens, z):
    """مفتاح ثابت للصنف بغض النظر عن ترتيب الكلمات، لربط النشرات بين المتاجر."""
    b = "" if is_generic(brand) else brand_key(brand)
    return "sig:" + b + "|" + " ".join(sorted(set(tokens))) + "|" + (fmt_size(z) if z else "")


# ---------- المطابقة ----------
AUTO, REVIEW = 0.82, 0.5


def score_one(item, c):
    reasons = []
    # الماركة
    fb = item["bkey"]
    if c["generic"] or not fb:
        b = 0.6
    elif fb == c["bkey"] or (len(fb) >= 3 and (fb in c["bkey"] or c["bkey"] in fb)):
        b = 1.0
    else:
        b = 0.0
        reasons.append(f"الماركة مختلفة ({item['brand'] or '—'} ≠ {c['brand']})")
    # الحجم
    ss = same_size(item["z"], c["z"])
    if ss is None:
        s = 0.5
        if item["z"] and not c["z"]:
            pass
    elif ss:
        s = 1.0
    else:
        s = 0.0
        reasons.append(f"الحجم مختلف ({fmt_size(item['z'])} ≠ {fmt_size(c['z'])})")
    # النوع (إن لم يذكر في النشرة إلا الماركة والحجم، نكتفي بتطابقهما)
    if not item["tokens"] and b == 1.0 and s == 1.0:
        t = 0.75
    else:
        t = type_sim(item["tokens"], c["tokens"])
    if t < 0.5:
        reasons.append("النوع غير متطابق")
    score = 0.5 * t + 0.3 * b + 0.2 * s
    # شرط أساسي: لا ربط تلقائي مع ماركة أو حجم مختلفين
    hard_fail = (b == 0.0 and not c["generic"]) or s == 0.0 or t < 0.5
    return round(score, 3), hard_fail, reasons


def detect_brand(raw_name, catalog):
    """إن لم تُذكر الماركة: نبحث عن أطول ماركة معروفة في مِيرة داخل اسم الصنف."""
    words = [strip_al(w) for w in norm(raw_name).split()]
    text = " " + " ".join(words) + " "
    best = ""
    for c in catalog:
        if c["generic"] or not c["bkey"]:
            continue
        if f" {c['bkey']} " in text and len(c["bkey"]) > len(brand_key(best)):
            best = c["brand"]
    return best


def build_item(raw_name, size="", brand="", name="", catalog=None):
    raw_name, size, brand = str(raw_name or ""), str(size or ""), str(brand or "")
    if not brand and catalog:
        brand = detect_brand(raw_name, catalog)
    z = parse_size(size) or parse_size(raw_name)
    base = name or raw_name
    toks = type_tokens(base, brand, size)
    if not toks:
        toks = type_tokens(raw_name, brand, size)
    return {"raw_name": raw_name, "size": size, "brand": brand, "bkey": brand_key(brand), "z": z, "tokens": toks}


def match_item(item, catalog, aliases, ai_id=None):
    """يرجع قرار الربط: status = alias | auto | review | new."""
    from_alias = aliases.get(alias_raw(item["raw_name"], item["size"])) or aliases.get(signature(item["brand"], item["tokens"], item["z"]))
    scored = []
    for c in catalog:
        sc, fail, why = score_one(item, c)
        if ai_id and str(c["id"]) == str(ai_id) and not fail:
            sc = min(1.0, sc + 0.1)
        scored.append((sc, fail, why, c))
    scored.sort(key=lambda x: (-x[0], x[1]))
    cands = [{"id": c["id"], "name": c["name"], "score": sc, "ok": not fail, "why": why} for sc, fail, why, c in scored[:5]]
    if from_alias and any(c["id"] == from_alias for c in catalog):
        return {"status": "alias", "product_id": from_alias, "score": 1.0, "reasons": ["ربط سابق اعتمدته"], "candidates": cands}
    if scored:
        sc, fail, why, c = scored[0]
        second = scored[1][0] if len(scored) > 1 else 0
        if not fail and sc >= AUTO and sc - second >= 0.05:
            return {"status": "auto", "product_id": c["id"], "score": sc, "reasons": ["الماركة والنوع والحجم متطابقة"], "candidates": cands}
        if not fail and sc >= REVIEW:
            return {"status": "review", "product_id": c["id"], "score": sc,
                    "reasons": ["تطابق جزئي، يحتاج تأكيدك"] + (["يوجد صنفان متقاربان"] if sc - second < 0.05 else []), "candidates": cands}
        near = [x for x in scored if x[0] >= 0.6]
        reasons = near[0][2] if near else ["لا يوجد صنف مشابه في مِيرة"]
    else:
        reasons = ["الكتالوج فارغ"]
    return {"status": "new", "product_id": "", "score": scored[0][0] if scored else 0, "reasons": reasons, "candidates": cands}


def alias_raw(raw_name, size=""):
    return re.sub(r"\s+", " ", db.norm_text(f"{raw_name or ''} {size or ''}")).strip()[:200]


def suggest_new(item, ai, categories, default_cat="أخرى"):
    """اقتراح بيانات صنف جديد بتنسيق مِيرة: «الماركة النوع الحجم»."""
    brand = (ai.get("brand") or item["brand"] or "").strip()[:50]
    name = (ai.get("name") or "").strip()[:80]
    if not name:
        drop = set(norm(brand).split()) | size_text_tokens(item["size"])
        name = " ".join(w for w in str(item["raw_name"]).split() if norm(w) not in drop)[:80] or item["raw_name"][:80]
    size = fmt_size(item["z"]) or (item["size"] or "").strip()[:40]
    cat = (ai.get("category") or "").strip()
    if cat not in categories:
        cat = default_cat if default_cat in categories else (categories[0] if categories else "أخرى")
    return {"brand": brand, "item": name, "size": size, "category": cat}


def full_name(brand, item, size):
    return re.sub(r"\s+", " ", f"{brand} {item} {size}").strip()[:100]
