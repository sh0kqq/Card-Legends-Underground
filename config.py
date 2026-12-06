import hashlib
import os

BOT_TOKEN = os.getenv("BOT_TOKEN", "9210883484:AAGTENnzzN7ZLNXsGMMCqFbpOXmqsz7QeFw")
ADMIN_ID = int(os.getenv("ADMIN_ID", "8231740312"))
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://neondb_owner:npg_MSnErvV28cQL@ep-hidden-night-bdkmdgth-pooler.c-8.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require")          # есть -> Postgres, нет -> SQLite
DB_PATH = os.getenv("DB_PATH", "game.db")
BASE_URL = (os.getenv("BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
PORT = int(os.getenv("PORT", "8080"))
PROXY = os.getenv("PROXY", "")                        # только для локального запуска
WEBHOOK_SECRET = hashlib.sha256(BOT_TOKEN.encode()).hexdigest()[:40]

START_COINS = 1000
MAX_ENERGY = 10
ENERGY_REGEN_SEC = 20 * 60
FREE_PACK_CD = 8 * 3600
FREE_PACK_CD_VIP = 4 * 3600
VIP_COIN_BONUS = 1.5
MAX_LEVEL = 10
PITY_EPIC = 10
PITY_LEG = 40
REF_BONUS = 1000
SYNERGY_PAIR = 0.15       # +15% к силе колоды за каждую пару артист+битмейкер
SET_BONUS = 0.10          # +10% за каждую собранную серию
LIMITED_BONUS = 1.25      # лимитированная карта (#k/N) на 25% сильнее
CREATOR_SHARE = 0.30      # доля автора от Creator-пака
CREATOR_PACK_PRICE = 100
WHEEL_COST = 100
QUEST_REWARD = (500, 20)  # монеты, пыль

PACKS = {
    "welcome": dict(title="🎁 Стартовый пак", n=4, w=[500, 350, 120, 30, 0], min_last=1),
    "free":    dict(title="🎁 Бесплатный пак", n=3, w=[700, 220, 60, 18, 2], min_last=0),
    "basic":   dict(title="📦 Базовый пак", n=5, w=[600, 250, 100, 40, 10], min_last=0, price=600),
    "prem":    dict(title="💎 Премиум-пак", n=5, w=[0, 520, 310, 130, 40], min_last=1),
    "elite":   dict(title="👑 Элитный пак", n=10, w=[0, 300, 400, 230, 70], min_last=2),
    "creator": dict(title="🎤 Creator-пак", n=5, w=[0, 520, 310, 130, 40], min_last=1),
}

STARS = {
    "prem":   (100, "💎 Премиум-пак", "5 карт без «верхушки», высокий шанс редких глубин"),
    "elite":  (400, "👑 Элитный пак", "10 карт, минимум одна из глубины или выше"),
    "energy": (25, "⚡ Полная энергия", "Мгновенно восстановить всю энергию"),
    "coins":  (50, "🪙 6000 монет", "Монеты для паков и прокачки"),
    "vip":    (300, "⭐ VIP на 30 дней", "Пак каждые 4ч (+1 карта), +50% монет с боёв"),
}
