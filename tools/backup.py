"""نسخ احتياطي آمن لقاعدة البيانات. شغّله يومياً عبر cron أو Task Scheduler."""
import sqlite3, os, sys, time, glob
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db
os.makedirs("backups", exist_ok=True)
dst = f"backups/mira-{time.strftime('%Y%m%d-%H%M')}.db"
src = sqlite3.connect(db.PATH); out = sqlite3.connect(dst)
src.backup(out); out.close(); src.close()
for old in sorted(glob.glob("backups/mira-*.db"))[:-14]: os.remove(old)
print("backup:", dst)
