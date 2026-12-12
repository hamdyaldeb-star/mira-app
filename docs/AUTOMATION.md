# التحديث الأسبوعي الآلي
1. في GitHub: Settings ← Secrets and variables ← Actions ← New repository secret.
   - `MIRA_URL`: عنوان تطبيقك على Render بدون شرطة في النهاية، مثل https://mira-app.onrender.com
   - `MIRA_ADMIN_KEY`: نفس قيمة MIRA_ADMIN_KEY في إعدادات Render.
2. عدّل `feed/prices.csv` أسبوعياً من نشرات العروض (أو أضف مصادر مرخّصة في tools/scraper.py).
3. جرّب يدوياً: Actions ← weekly-prices ← Run workflow.
4. الحماية: أي سعر يبتعد أكثر من 50% عن الحالي لا يُطبَّق، ويظهر في «مساهمات بانتظار المراجعة» بتبويب الإدارة باسم «استيراد آلي».
5. إن فشل متجر لا تُحذف أسعاره: يبقى آخر سعر معروف وتظهر بجانبه تاريخ آخر تحديث.
