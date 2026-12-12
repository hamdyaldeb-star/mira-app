# النشر
1. خادم Linux صغير (VPS) في منطقة قريبة، ونطاق موجّه إليه.
2. `cp .env.example .env` ثم ضع `MIRA_ADMIN_KEY` قوياً. عدّل النطاق في Caddyfile.
3. `docker compose up -d --build` (HTTPS تلقائي عبر Caddy).
4. نسخ احتياطي يومي: `python tools/backup.py` عبر cron، وانسخ مجلد backups خارج الخادم.
5. اختبار: `python -m unittest discover tests`.
6. المراقبة: افحص `/healthz` بخدمة مراقبة مجانية.
عند تجاوز بضع مئات من المستخدمين المتزامنين انتقل إلى PostgreSQL بالهيكل في docs/wafer_v5_schema.sql.

## ملاحظة Render المجاني
القرص المحلي في الباقة المجانية مؤقت: يُمسح عند إعادة النشر أو التشغيل بعد السكون. للإنتاج استخدم قرصاً دائماً (Persistent Disk مدفوع) وضع MIRA_DB على مساره، أو انتقل إلى PostgreSQL مُدار. وفي الأثناء يستطيع كل مستخدم تنزيل نسخة JSON من تبويب «حسابي».
