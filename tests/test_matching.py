"""اختبارات مطابقة أصناف النشرات مع أصناف مِيرة."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import matching as M

PRODUCTS = [
    (1, "المراعي", "حليب كامل الدسم", "1 لتر"), (2, "المراعي", "حليب قليل الدسم", "1 لتر"),
    (3, "نادك", "حليب طويل الأجل", "1 لتر"), (5, "نادك", "لبن", "1 لتر"), (6, "المراعي", "جبنة شرائح", "200 جم"),
    (7, "الصافي", "زبادي طبيعي", "1 كجم"), (9, "أبو كاس", "أرز بسمتي", "5 كجم"), (10, "الوليمة", "أرز بسمتي", "5 كجم"),
    (17, "عافية", "زيت دوار الشمس", "1.5 لتر"), (21, "مخبوزات المتجر", "خبز توست أبيض", "600 جم"),
    (25, "الوطنية", "دجاج طازج", "1.2 كجم"), (30, "طازج", "موز", "كجم"), (37, "نوفا", "مياه", "12×600 مل"),
    (69, "كيت كات", "شوكولاتة", "4 أصابع"), (73, "ديتول", "صابون يدين", "250 مل"),
]
CAT = M.prepare_catalog([{"id": i, "brand": b, "name": f"{b} {n} {z}", "size": z, "category": ""} for i, b, n, z in PRODUCTS])

def decide(raw, size="", brand="", name="", aliases=None):
    m = M.match_item(M.build_item(raw, size, brand, name, CAT), CAT, aliases or {})
    return m["product_id"] if m["status"] in ("auto", "alias") else m["status"]

class T(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(decide("حليب المراعي كامل الدسم", "1 لتر"), 1)
        self.assertEqual(decide("مراعي حليب قليل الدسم ١ لتر"), 2)
        self.assertEqual(decide("ارز ابو كاس بسمتي", "5كجم"), 9)
        self.assertEqual(decide("دجاج الوطنية طازج", "1200 جم"), 25)
        self.assertEqual(decide("مياه نوفا", "12×600 مل"), 37)
        self.assertEqual(decide("موز", "كجم"), 30)
        self.assertEqual(decide("خبز توست أبيض", "600 جم"), 21)
        self.assertEqual(decide("كيت كات", "4 أصابع"), 69)

    def test_different_size_is_new(self):
        self.assertEqual(decide("حليب المراعي كامل الدسم", "2 لتر"), "new")
        self.assertEqual(decide("أرز الوليمة بسمتي", "10 كجم"), "new")
        self.assertEqual(decide("مياه نوفا", "40×330 مل"), "new")

    def test_different_brand_or_variant_is_new(self):
        self.assertEqual(decide("جبنة كرافت شرائح", "200 جم", "كرافت"), "new")
        self.assertEqual(decide("حليب المراعي طويل الأجل", "1 لتر"), "new")
        self.assertEqual(decide("زيت عافية ذرة", "1.5 لتر"), "new")
        self.assertEqual(decide("زبادي المراعي", "1 كجم"), "new")

    def test_alias_signature_across_stores(self):
        it = M.build_item("عافية زيت ذرة", "1.5 لتر", "عافية", "زيت ذرة")
        al = {M.signature(it["brand"], it["tokens"], it["z"]): 99}
        CAT.append(M.prepare_catalog([{"id": 99, "brand": "عافية", "name": "عافية زيت ذرة 1.5 لتر", "size": "1.5 لتر"}])[0])
        try:
            self.assertEqual(decide("زيت الذرة عافية", "1500 مل", "عافية", "زيت الذرة", al), 99)
        finally:
            CAT.pop()

    def test_sizes(self):
        self.assertTrue(M.same_size(M.parse_size("1 لتر"), M.parse_size("1000 مل")))
        self.assertTrue(M.same_size(M.parse_size("1.2 كجم"), M.parse_size("1200غ")))
        self.assertFalse(M.same_size(M.parse_size("6×200 مل"), M.parse_size("200 مل")))
        self.assertEqual(M.fmt_size(M.parse_size("12x600ml")), "12×600 مل")

if __name__ == "__main__": unittest.main()
