import hashlib
import html
import os
import random

import db

RAR = [
    dict(emoji="⚪", name="Верхушка", pw=(10, 30), dust=5, up=20),
    dict(emoji="🔵", name="Мелководье", pw=(30, 55), dust=15, up=50),
    dict(emoji="🟣", name="Глубина", pw=(55, 100), dust=50, up=150),
    dict(emoji="🟡", name="Бездна", pw=(100, 200), dust=150, up=400),
    dict(emoji="🔴", name="Дно айсберга", pw=(200, 400), dust=400, up=1000),
]
KIND = {"artist": ("🎤", "Артисты"), "producer": ("🎧", "Битмейкеры")}

# Стартовый набор — вымышленные персонажи. Реальные артисты попадают в игру
# только сами, через заявку (кнопка «Я артист / битмейкер»), с согласием.
SEED = {
    "artist": [("Тихий Джо", 0), ("Рифма №3", 0), ("Сосед с гитарой", 0), ("Школьный MC", 0),
               ("Neon Vox", 1), ("Крик Сквера", 1), ("Лил Туман", 1),
               ("Хор Подъезда", 2), ("Вирусный Кид", 2),
               ("Голос Метро", 3), ("Последний Куплет", 4)],
    "producer": [("Бит из подвала", 0), ("FL-новичок", 0), ("Сэмпл-кот", 0), ("Лупер", 0),
                 ("Басс-инженер", 1), ("808-мастер", 1), ("Сайдчейн", 1),
                 ("Мастер студии", 2), ("Винил-крот", 2),
                 ("Архитектор звука", 3), ("Первый Бит", 4)],
}

CARD_BY_ID = {}
BY_RAR = [[] for _ in RAR]
SEED_IDS = {"artist": [], "producer": []}
_SEED = []
for _k, _items in SEED.items():
    for _i, (_n, _r) in enumerate(_items):
        lo, hi = RAR[_r]["pw"]
        _c = dict(id=f"{_k[0]}{_i}", name=_n, kind=_k, rarity=_r, power=lo + (_i * 37) % (hi - lo + 1),
                  photo="", audio="", bio="", creator=0, custom=False)
        _SEED.append(_c)
        SEED_IDS[_k].append(_c["id"])


async def load():
    """Пересобрать каталог: seed + одобренные карты авторов."""
    CARD_BY_ID.clear()
    for lst in BY_RAR:
        lst.clear()
    rows = await db.all_("SELECT * FROM custom_cards")
    imgs = {r["card_id"] for r in await db.all_("SELECT card_id FROM images")}
    over = {r["id"] for r in rows}
    for c in _SEED:
        if c["id"] not in over:
            CARD_BY_ID[c["id"]] = c
            BY_RAR[c["rarity"]].append(c)
    for r in rows:
        c = dict(id=r["id"], name=r["nick"], kind=r["kind"], rarity=r["rarity"], power=r["power"],
                 photo="db" if r["id"] in imgs else (r["photo"] or ""), audio=r["audio"] or "", bio=r["bio"] or "",
                 creator=r["creator_id"], custom=True)
        CARD_BY_ID[c["id"]] = c
        if r["active"]:
            BY_RAR[c["rarity"]].append(c)


def card_power(card, level):
    return int(card["power"] * (1 + 0.15 * (level - 1)))


def roll_rarity(weights):
    return random.choices(range(len(RAR)), weights=weights)[0]


def label(card):
    return f"{RAR[card['rarity']]['emoji']}{KIND[card['kind']][0]} {html.escape(card['name'])}"


async def import_roster(path=None):
    """Подтянуть реальных артистов из artists.txt (id стабильный, фото/аудио не затираются)."""
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "artists.txt")
    if not os.path.exists(path):
        return 0
    n = 0
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 3 or parts[0] not in KIND or not parts[2].isdigit() or int(parts[2]) > 4:
            continue
        kind, name, r = parts[0], parts[1][:32], int(parts[2])
        bio = (parts[3] if len(parts) > 3 else "")[:150]
        cid = f"r{kind[0]}{hashlib.md5(name.lower().encode()).hexdigest()[:8]}"
        lo, hi = RAR[r]["pw"]
        power = lo + int(hashlib.md5(cid.encode()).hexdigest(), 16) % (hi - lo + 1)
        await db.run(
            "INSERT INTO custom_cards(id,creator_id,nick,kind,rarity,power,bio,photo,audio,active,consent_ts) "
            "VALUES(?,0,?,?,?,?,?,'','',1,0) ON CONFLICT(id) DO UPDATE SET nick=excluded.nick, "
            "kind=excluded.kind, rarity=excluded.rarity, bio=excluded.bio, power=excluded.power",
            (cid, name, kind, r, power, bio))
        n += 1
    return n
