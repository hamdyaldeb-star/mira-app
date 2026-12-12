import os
def env(k, d): return os.environ.get(k, d)
APP_NAME = "ميرة"
APP_NAME_EN = "Meerah"
TAGLINE = "تموينك أذكى"
OWNER = "مسبار طويق للابتكار"
OWNER_EN = "Tuwaiq Misbar Innovation"
OWNER_PHONE = "0539233591"
HOST = env("MIRA_HOST", "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1")   # Render يحدد PORT
PORT = int(env("MIRA_PORT", env("PORT", "8000")))
DB_PATH = env("MIRA_DB", "data/app.db")
ADMIN_KEY = env("MIRA_ADMIN_KEY", "change-me-now")
FUEL_SAR_PER_KM = float(env("MIRA_FUEL_PER_KM", "0.9"))
RATE_LIMIT_PER_MIN = int(env("MIRA_RATE_LIMIT", "20"))
AUTH_LIMIT_PER_MIN = int(env("MIRA_AUTH_LIMIT", "8"))
PRODUCTION = env("MIRA_ENV", "dev") == "prod"
