import random
import time
from datetime import datetime, timezone

import config
import db
from cards import BY_RAR, CARD_BY_ID, RAR, SEED_IDS, card_power, roll_rarity


def is_vip(u):
    return u["vip_until"] > time.time()


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


async def get_user(uid, name):
    u = await db.one("SELECT * FROM users WHERE id=?", (uid,))
    if u:
        if u["name"] != name:
            await db.run("UPDATE users SET name=? WHERE id=?", (name, uid))
        return u, False
    now = int(time.time())
    await db.run("INSERT INTO users(id,name,coins,energy,energy_ts,created) VALUES(?,?,?,?,?,?)",
                 (uid, name, config.START_COINS, config.MAX_ENERGY, now, now))
    return await db.one("SELECT * FROM users WHERE id=?", (uid,)), True


async def fresh(uid):
    u = await db.one("SELECT * FROM users WHERE id=?", (uid,))
    e, ts, now = u["energy"], u["energy_ts"], int(time.time())
    if e < config.MAX_ENERGY:
        gain = (now - ts) // config.ENERGY_REGEN_SEC
        if gain > 0:
            e = min(config.MAX_ENERGY, e + gain)
            ts = now if e >= config.MAX_ENERGY else ts + gain * config.ENERGY_REGEN_SEC
            await db.run("UPDATE users SET energy=?, energy_ts=? WHERE id=?", (e, ts, uid))
            u = await db.one("SELECT * FROM users WHERE id=?", (uid,))
    return u


async def spend_energy(uid):
    u = await fresh(uid)
    if u["energy"] < 1:
        return False
    ts = int(time.time()) if u["energy"] >= config.MAX_ENERGY else u["energy_ts"]
    await db.run("UPDATE users SET energy=energy-1, energy_ts=? WHERE id=?", (ts, uid))
    return True


def next_energy_in(u):
    if u["energy"] >= config.MAX_ENERGY:
        return 0
    return max(0, config.ENERGY_REGEN_SEC - (int(time.time()) - u["energy_ts"]))


# ---------- задания ----------
async def bump(uid, field):
    assert field in ("q_fights", "q_packs", "q_ups")
    u = await db.one("SELECT q_date FROM users WHERE id=?", (uid,))
    if u["q_date"] != today():
        await db.run("UPDATE users SET q_date=?, q_fights=0, q_packs=0, q_ups=0, q_claimed=0 WHERE id=?",
                     (today(), uid))
    await db.run(f"UPDATE users SET {field}={field}+1 WHERE id=?", (uid,))


async def quests(uid):
    u = await fresh(uid)
    if u["q_date"] != today():
        return dict(fights=0, packs=0, ups=0, claimed=0, daily=u["last_daily"] == today(), streak=u["streak"])
    return dict(fights=u["q_fights"], packs=u["q_packs"], ups=u["q_ups"], claimed=u["q_claimed"],
                daily=u["last_daily"] == today(), streak=u["streak"])


async def claim_quests(uid):
    q = await quests(uid)
    if q["claimed"] or q["fights"] < 3 or q["packs"] < 1 or q["ups"] < 1:
        return False
    await db.run("UPDATE users SET q_claimed=1, coins=coins+?, dust=dust+? WHERE id=?",
                 (config.QUEST_REWARD[0], config.QUEST_REWARD[1], uid))
    return True


async def claim_daily(uid):
    u = await fresh(uid)
    if u["last_daily"] == today():
        return None
    yday = datetime.fromtimestamp(time.time() - 86400, timezone.utc).strftime("%Y-%m-%d")
    streak = u["streak"] + 1 if u["last_daily"] == yday else 1
    coins = 100 * min(streak, 7)
    extra = ""
    if streak % 7 == 0:
        await db.run("UPDATE users SET energy=?, energy_ts=? WHERE id=?",
                     (config.MAX_ENERGY, int(time.time()), uid))
        extra = "\n⚡ 7 дней подряд: энергия полностью восстановлена!"
    await db.run("UPDATE users SET coins=coins+?, streak=?, last_daily=? WHERE id=?", (coins, streak, today(), uid))
    return streak, coins, extra


# ---------- карты и паки ----------
async def give_card(uid, card):
    have = await db.one("SELECT level FROM inv WHERE user_id=? AND card_id=?", (uid, card["id"]))
    if have:
        d = RAR[card["rarity"]]["dust"]
        await db.run("UPDATE users SET dust=dust+? WHERE id=?", (d, uid))
        return False, d
    await db.run("INSERT INTO inv(user_id,card_id,level) VALUES(?,?,1)", (uid, card["id"]))
    return True, 0


async def open_pack(uid, key, creator_id=None):
    u = await fresh(uid)
    p = config.PACKS[key]
    n = p["n"] + (1 if key == "free" and is_vip(u) else 0)
    pe, pl, dust, out = u["pity_epic"], u["pity_leg"], 0, []
    force = ["artist", "producer"] if key == "welcome" else []
    for i in range(n):
        r = roll_rarity(p["w"])
        if i == n - 1 and r < p["min_last"]:
            r = p["min_last"]
        if pl >= config.PITY_LEG - 1 and r < 3:
            r = 3
        if pe >= config.PITY_EPIC - 1 and r < 2:
            r = 2
        pe = 0 if r >= 2 else pe + 1
        pl = 0 if r >= 3 else pl + 1
        pool = BY_RAR[r]
        if i < len(force):
            pool = [c for c in pool if c["kind"] == force[i]] or pool
        if key == "creator" and i == 0 and creator_id:
            mine = [c for c in CARD_BY_ID.values() if c["creator"] == creator_id and c["custom"]
                    and c in BY_RAR[c["rarity"]]]
            if mine:
                pool = mine
        card = random.choice(pool)
        new, d = await give_card(uid, card)
        dust += 0 if new else d
        out.append((card, new))
    await db.run("UPDATE users SET pity_epic=?, pity_leg=? WHERE id=?", (pe, pl, uid))
    await bump(uid, "q_packs")
    return out, dust


async def claim_free(uid):
    u = await fresh(uid)
    cd = config.FREE_PACK_CD_VIP if is_vip(u) else config.FREE_PACK_CD
    left = u["last_free"] + cd - int(time.time())
    if left > 0:
        return None, left
    await db.run("UPDATE users SET last_free=? WHERE id=?", (int(time.time()), uid))
    return await open_pack(uid, "free"), 0


async def buy_coin_pack(uid, key):
    price = config.PACKS[key]["price"]
    u = await fresh(uid)
    if u["coins"] < price:
        return None
    await db.run("UPDATE users SET coins=coins-? WHERE id=?", (price, uid))
    return await open_pack(uid, key)


PRIZES = [(30, "c50"), (25, "c200"), (20, "d30"), (10, "e1"), (10, "basic"), (4, "prem"), (1, "leg")]


async def spin(uid):
    u = await fresh(uid)
    if u["coins"] < config.WHEEL_COST:
        return None
    await db.run("UPDATE users SET coins=coins-? WHERE id=?", (config.WHEEL_COST, uid))
    p = random.choices([x[1] for x in PRIZES], weights=[x[0] for x in PRIZES])[0]
    if p == "c50":
        await db.run("UPDATE users SET coins=coins+50 WHERE id=?", (uid,))
        return "🪙 +50 монет", None, 0
    if p == "c200":
        await db.run("UPDATE users SET coins=coins+200 WHERE id=?", (uid,))
        return "🪙 +200 монет", None, 0
    if p == "d30":
        await db.run("UPDATE users SET dust=dust+30 WHERE id=?", (uid,))
        return "✨ +30 пыли", None, 0
    if p == "e1":
        await db.run("UPDATE users SET energy=MIN(?, energy+1) WHERE id=?" if not db.PG else
                     "UPDATE users SET energy=LEAST(?, energy+1) WHERE id=?", (config.MAX_ENERGY, uid))
        return "⚡ +1 энергия", None, 0
    if p in ("basic", "prem"):
        res, dust = await open_pack(uid, p)
        return f"{config.PACKS[p]['title']}!", res, dust
    card = random.choice(BY_RAR[3])
    new, d = await give_card(uid, card)
    return "🎰 ДЖЕКПОТ — легендарная карта!", [(card, new)], d


# ---------- коллекция и колода ----------
async def inventory(uid):
    rows = await db.all_("SELECT card_id, level FROM inv WHERE user_id=?", (uid,))
    return {r["card_id"]: r["level"] for r in rows if r["card_id"] in CARD_BY_ID}


async def limited_map(uid):
    rows = await db.all_("SELECT s.card_id, s.serial, l.supply FROM serials s "
                         "JOIN limited l ON l.id=s.edition WHERE s.user_id=?", (uid,))
    return {r["card_id"]: (r["serial"], r["supply"]) for r in rows}


def best_deck(inv, lim):
    items = []
    for cid, lvl in inv.items():
        c = CARD_BY_ID[cid]
        p = card_power(c, lvl) * (config.LIMITED_BONUS if cid in lim else 1)
        items.append((p, c))
    items.sort(key=lambda x: -x[0])
    A = [x for x in items if x[1]["kind"] == "artist"]
    P = [x for x in items if x[1]["kind"] == "producer"]
    size = min(5, len(items))
    best = (0, [], 0)
    for a in range(size + 1):
        b = size - a
        if a > len(A) or b > len(P):
            continue
        deck = A[:a] + P[:b]
        pairs = min(a, b)
        score = sum(x[0] for x in deck) * (1 + config.SYNERGY_PAIR * pairs)
        if score > best[0]:
            best = (score, deck, pairs)
    return best


async def deck_info(uid):
    inv = await inventory(uid)
    lim = await limited_map(uid)
    score, deck, pairs = best_deck(inv, lim)
    done = sum(1 for ids in SEED_IDS.values() if all(i in inv for i in ids))
    return dict(power=int(score * (1 + config.SET_BONUS * done)), deck=deck, pairs=pairs, done=done, owned=len(inv))


def upgrade_cost(card, level):
    return RAR[card["rarity"]]["up"] * level


async def upgrade(uid, card_id):
    inv = await inventory(uid)
    card = CARD_BY_ID.get(card_id)
    if not card or card_id not in inv:
        return "Карты нет в коллекции."
    lvl = inv[card_id]
    if lvl >= config.MAX_LEVEL:
        return "Максимальный уровень."
    cost = upgrade_cost(card, lvl)
    u = await fresh(uid)
    if u["dust"] < cost:
        return f"Не хватает пыли: нужно {cost}, есть {u['dust']}."
    await db.run("UPDATE users SET dust=dust-? WHERE id=?", (cost, uid))
    await db.run("UPDATE inv SET level=level+1 WHERE user_id=? AND card_id=?", (uid, card_id))
    await bump(uid, "q_ups")
    return f"✅ {card['name']} теперь ур.{lvl + 1}!"


# ---------- битвы ----------
def _roll(power):
    return power * random.uniform(0.8, 1.2)


async def pve(uid):
    u = await fresh(uid)
    if u["energy"] < 1:
        return None
    await spend_energy(uid)
    stage = u["pve_stage"] + 1
    enemy = 40 * 1.12 ** (stage - 1)
    me = await deck_info(uid)
    win = _roll(me["power"]) >= _roll(enemy)
    mult = config.VIP_COIN_BONUS if is_vip(u) else 1
    if win:
        coins, dust = int((100 + stage * 15) * mult), 5 + stage
        await db.run("UPDATE users SET coins=coins+?, dust=dust+?, pve_stage=pve_stage+1, wins=wins+1 WHERE id=?",
                     (coins, dust, uid))
    else:
        coins, dust = int(20 * mult), 0
        await db.run("UPDATE users SET coins=coins+?, losses=losses+1 WHERE id=?", (coins, uid))
    await bump(uid, "q_fights")
    return dict(win=win, stage=stage, mine=me["power"], enemy=int(enemy), coins=coins, dust=dust,
                deck=me["deck"], opp_deck=[], pairs=me["pairs"])


async def pvp(uid):
    u = await fresh(uid)
    if u["energy"] < 1:
        return None
    await spend_energy(uid)
    cand = await db.all_(
        "SELECT id,name,rating FROM users WHERE id!=? AND id IN (SELECT user_id FROM inv) "
        "ORDER BY ABS(rating-?), RANDOM() LIMIT 5", (uid, u["rating"]))
    me = await deck_info(uid)
    if cand:
        opp = random.choice(cand)
        od = await deck_info(opp["id"])
        opp_name, opp_power, opp_deck = opp["name"], od["power"], od["deck"]
    else:
        opp_name, opp_power, opp_deck = "Тень", int(me["power"] * random.uniform(0.8, 1.1)), []
    win = _roll(me["power"]) >= _roll(opp_power)
    mult = config.VIP_COIN_BONUS if is_vip(u) else 1
    if win:
        coins, d = int(150 * mult), 25
        await db.run("UPDATE users SET coins=coins+?, rating=rating+25, wins=wins+1 WHERE id=?", (coins, uid))
    else:
        coins, d = int(30 * mult), -20
        await db.run("UPDATE users SET coins=coins+?, losses=losses+1, "
                     "rating=CASE WHEN rating>20 THEN rating-20 ELSE 0 END WHERE id=?", (coins, uid))
    await bump(uid, "q_fights")
    return dict(win=win, opp=opp_name, mine=me["power"], enemy=opp_power, coins=coins, rating=d,
                deck=me["deck"], opp_deck=opp_deck, pairs=me["pairs"])


# ---------- Stars ----------
async def apply_purchase(uid, key):
    """-> (текст, [(card,new)] | None, dust) или None, если надо вернуть звёзды."""
    if key in ("prem", "elite"):
        res, dust = await open_pack(uid, key)
        return config.PACKS[key]["title"] + " открыт!", res, dust
    if key == "energy":
        await db.run("UPDATE users SET energy=?, energy_ts=? WHERE id=?",
                     (config.MAX_ENERGY, int(time.time()), uid))
        return "⚡ Энергия полностью восстановлена!", None, 0
    if key == "coins":
        await db.run("UPDATE users SET coins=coins+6000 WHERE id=?", (uid,))
        return "🪙 +6000 монет!", None, 0
    if key == "vip":
        u = await fresh(uid)
        start = max(int(time.time()), u["vip_until"])
        await db.run("UPDATE users SET vip_until=? WHERE id=?", (start + 30 * 86400, uid))
        return "⭐ VIP активирован на 30 дней!", None, 0
    if key.startswith("cp:"):
        cid = int(key[3:])
        res, dust = await open_pack(uid, "creator", cid)
        share = int(config.CREATOR_PACK_PRICE * config.CREATOR_SHARE)
        await db.run("UPDATE creators SET earned=earned+? WHERE user_id=?", (share, cid))
        return "🎤 Creator-пак открыт!", res, dust
    if key.startswith("lim:"):
        eid = key[4:]
        ok = await db.run("UPDATE limited SET sold=sold+1 WHERE id=? AND sold<supply", (eid,))
        if not ok:
            return None
        row = await db.one("SELECT card_id, sold, supply FROM limited WHERE id=?", (eid,))
        card = CARD_BY_ID[row["card_id"]]
        await db.run("INSERT INTO serials(user_id,card_id,edition,serial) VALUES(?,?,?,?) "
                     "ON CONFLICT DO NOTHING", (uid, card["id"], eid, row["sold"]))
        new, d = await give_card(uid, card)
        return f"🔥 Лимитка #{row['sold']}/{row['supply']} твоя! Сила карты +25%.", [(card, new)], d
    return "Неизвестный товар.", None, 0
