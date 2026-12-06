"""API для Telegram Mini App. Проверка initData по HMAC, дальше те же функции game.py, что и у бота."""
import asyncio
import base64
import hashlib
import hmac
import io
import json
import os
import random
import time
from urllib.parse import parse_qsl

from aiohttp import web
from aiogram.types import LabeledPrice

import cards
import config
import db
import game
from cards import BY_RAR, CARD_BY_ID, RAR, card_power
from handlers import LOCK, invoice_for

HERE = os.path.dirname(os.path.abspath(__file__))
_img = {}


def auth(req):
    return auth_raw(req.headers.get("X-Init", ""))


def auth_raw(raw):
    d = dict(parse_qsl(raw))
    h = d.pop("hash", "")
    chk = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
    key = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not h or not hmac.compare_digest(hmac.new(key, chk.encode(), hashlib.sha256).hexdigest(), h):
        raise web.HTTPUnauthorized()
    if time.time() - int(d.get("auth_date", 0)) > 86400:
        raise web.HTTPUnauthorized()
    u = json.loads(d["user"])
    return u["id"], u.get("first_name", "Игрок")


def cj(c, lvl=1, lim=None, new=None):
    p = card_power(c, lvl) * (config.LIMITED_BONUS if lim else 1)
    r = dict(id=c["id"], name=c["name"], kind=c["kind"], rarity=c["rarity"], p=int(p), level=lvl,
             photo=bool(c["photo"]), bio=c["bio"])
    if lim:
        r.update(serial=lim[0], supply=lim[1])
    if new is not None:
        r["new"] = new
    return r


async def state(uid):
    u = await game.fresh(uid)
    inv, lim = await game.inventory(uid), await game.limited_map(uid)
    info, q = await game.deck_info(uid), await game.quests(uid)
    cd = config.FREE_PACK_CD_VIP if game.is_vip(u) else config.FREE_PACK_CD
    return dict(admin=uid == config.ADMIN_ID, coins=u["coins"], dust=u["dust"], energy=u["energy"], max_energy=config.MAX_ENERGY,
                rating=u["rating"], stage=u["pve_stage"], power=info["power"], pairs=info["pairs"],
                free_in=max(0, u["last_free"] + cd - int(time.time())), daily=q["daily"], streak=q["streak"],
                deck=[c["id"] for _, c in info["deck"]], basic=config.PACKS["basic"]["price"],
                cards=[cj(CARD_BY_ID[i], l, lim.get(i)) for i, l in inv.items()],
                total=len(CARD_BY_ID), stars={k: [v[0], v[1]] for k, v in config.STARS.items()})


def reveal(res):
    return [cj(c, new=n) for c, n in res]


async def a_state(uid, b, req):
    return await state(uid)


async def a_free(uid, b, req):
    r, left = await game.claim_free(uid)
    return dict(err="Пак ещё не готов") if r is None else dict(reveal=reveal(r[0]), dust=r[1])


async def a_buy(uid, b, req):
    r = await game.buy_coin_pack(uid, "basic")
    return dict(err="Не хватает монет") if r is None else dict(reveal=reveal(r[0]), dust=r[1])


async def a_up(uid, b, req):
    return dict(msg=await game.upgrade(uid, str(b.get("id", ""))))


async def a_daily(uid, b, req):
    r = await game.claim_daily(uid)
    return dict(err="Уже получено") if r is None else dict(msg=f"+{r[1]} 🪙 (день {r[0]})")


async def a_fight(uid, b, req):
    r = await (game.pvp(uid) if b.get("mode") == "pvp" else game.pve(uid))
    if r is None:
        return dict(err="Нет энергии")
    return dict(win=r["win"], mine=r["mine"], enemy=r["enemy"], coins=r["coins"], opp=r.get("opp", ""),
                dust=r.get("dust", 0), rating=r.get("rating", 0), stage=r.get("stage", 0))


async def a_invoice(uid, b, req):
    inv = await invoice_for(str(b.get("key", "")))
    if not inv:
        return dict(err="Товар недоступен")
    price, title, desc = inv
    link = await req.app["bot"].create_invoice_link(title=title[:32], description=desc[:255], payload=b["key"],
                                                    currency="XTR", prices=[LabeledPrice(label=title[:32], amount=price)])
    return dict(link=link)


def wrap(fn):
    async def w(req):
        uid, name = auth(req)
        b = await req.json() if req.can_read_body else {}
        async with LOCK:
            await game.get_user(uid, name)
            return web.json_response(await fn(uid, b, req))
    return w


async def photo(req):
    c = CARD_BY_ID.get(req.match_info["cid"])
    if not c or not c["photo"]:
        raise web.HTTPNotFound()
    if c["photo"] == "db":
        row = await db.one("SELECT data FROM images WHERE card_id=?", (c["id"],))
        return web.Response(body=bytes(row["data"]), content_type="image/jpeg", headers={"Cache-Control": "max-age=60"})
    if c["id"] not in _img:
        bot = req.app["bot"]
        f = await bot.get_file(c["photo"])
        buf = io.BytesIO()
        await bot.download_file(f.file_path, buf)
        _img[c["id"]] = buf.getvalue()
    return web.Response(body=_img[c["id"]], content_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


async def a_top(uid, b, req):
    rows = await db.all_("SELECT name, rating, wins FROM users ORDER BY rating DESC LIMIT 20")
    return dict(top=[dict(n=r["name"], r=r["rating"], w=r["wins"]) for r in rows])


def adm(fn):
    async def f(uid, b, req):
        return await fn(uid, b, req) if uid == config.ADMIN_ID else dict(err="Нет доступа")
    return f


async def a_adm_cards(uid, b, req):
    return dict(cards=[dict(cj(c), active=c in BY_RAR[c["rarity"]]) for c in CARD_BY_ID.values()])


async def a_adm_stats(uid, b, req):
    u = await db.one("SELECT COUNT(*) n FROM users")
    p = await db.one("SELECT COUNT(*) n, CAST(COALESCE(SUM(stars),0) AS BIGINT) s FROM payments")
    return dict(users=u["n"], buys=p["n"], stars=p["s"], online=len(_online))


async def a_adm_save(uid, b, req):
    cid = b.get("id") or f"x{int(time.time())}"
    r = max(0, min(4, int(b.get("rarity", 0))))
    kind = b.get("kind") if b.get("kind") in ("artist", "producer") else "artist"
    await db.run("INSERT INTO custom_cards(id,creator_id,nick,kind,rarity,power,bio,photo,audio,active,consent_ts) "
                 "VALUES(?,0,?,?,?,?,?,'','',?,0) ON CONFLICT(id) DO UPDATE SET nick=excluded.nick, kind=excluded.kind, "
                 "rarity=excluded.rarity, power=excluded.power, bio=excluded.bio, active=excluded.active",
                 (cid, str(b.get("name", "?"))[:32], kind, r, int(b.get("power") or RAR[r]["pw"][0]),
                  str(b.get("bio", ""))[:150], 1 if b.get("active", True) else 0))
    if b.get("photo"):
        data = base64.b64decode(b["photo"].split(",")[-1])[:1_500_000]
        await db.run("INSERT INTO images(card_id,data) VALUES(?,?) ON CONFLICT(card_id) DO UPDATE SET data=excluded.data",
                     (cid, data))
    await cards.load()
    return dict(ok=1, id=cid)


# ---------- онлайн-битва по WebSocket: 5 раундов, в каждом выбираешь карту из колоды ----------
waiting = None
_online = set()


async def pump(p):
    async for m in p["ws"]:
        if m.type == web.WSMsgType.TEXT:
            p["q"].put_nowait(json.loads(m.data))
    p["gone"] = True


async def getpick(p, used):
    if p.get("bot"):
        return random.choice([i for i in range(len(p["deck"])) if i not in used])
    while True:
        try:
            m = await asyncio.wait_for(p["q"].get(), 20)
        except asyncio.TimeoutError:
            break
        i = m.get("i")
        if m.get("t") == "pick" and isinstance(i, int) and 0 <= i < len(p["deck"]) and i not in used:
            return i
    return next(i for i in range(len(p["deck"])) if i not in used)


async def send(p, data):
    if not p.get("bot") and not p.get("gone"):
        try:
            await p["ws"].send_json(data)
        except Exception:
            p["gone"] = True


async def run(a, b):
    n = min(len(a["deck"]), len(b["deck"]), 5)
    sc, used, last = {id(a): 0, id(b): 0}, {id(a): set(), id(b): set()}, {id(a): None, id(b): None}
    for p, o in ((a, b), (b, a)):
        await send(p, dict(t="start", opp=o["name"], n=n, deck=p["deck"], opp_deck=[dict(kind=c["kind"], rarity=c["rarity"]) for c in o["deck"]]))
    for r in range(n):
        for p in (a, b):
            await send(p, dict(t="round", n=r + 1))
        ia, ib = await asyncio.gather(getpick(a, used[id(a)]), getpick(b, used[id(b)]))
        used[id(a)].add(ia)
        used[id(b)].add(ib)
        ca, cb = a["deck"][ia], b["deck"][ib]
        va = ca["p"] * random.uniform(.9, 1.1) * (1.1 if last[id(a)] and last[id(a)] != ca["kind"] else 1)
        vb = cb["p"] * random.uniform(.9, 1.1) * (1.1 if last[id(b)] and last[id(b)] != cb["kind"] else 1)
        last[id(a)], last[id(b)] = ca["kind"], cb["kind"]
        w = va >= vb
        sc[id(a)] += w
        sc[id(b)] += not w
        for p, me, op, v1, v2, win, i in ((a, ca, cb, va, vb, w, ia), (b, cb, ca, vb, va, not w, ib)):
            await send(p, dict(t="res", i=i, me=me, op=op, v1=int(v1), v2=int(v2), win=win,
                               s1=sc[id(p)], s2=sc[id(b if p is a else a)]))
        await asyncio.sleep(2.2)
    for p, o in ((a, b), (b, a)):
        win = sc[id(p)] > sc[id(o)]
        coins, rt = (200, 25) if win else (40, -15)
        if not p.get("bot"):
            async with LOCK:
                await db.run("UPDATE users SET coins=coins+?, rating=CASE WHEN rating+?>0 THEN rating+? ELSE 0 END, "
                             "wins=wins+?, losses=losses+? WHERE id=?", (coins, rt, rt, int(win), int(not win), p["uid"]))
        await send(p, dict(t="end", win=win, coins=coins, rating=rt))
        if not p.get("bot"):
            p["done"].set_result(1)


async def battle(req):
    global waiting
    uid, name = auth_raw(req.query.get("i", ""))
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(req)
    async with LOCK:
        await game.get_user(uid, name)
        info = await game.deck_info(uid)
    deck = [dict(cj(c), p=int(p)) for p, c in info["deck"]]
    if not deck:
        await ws.send_json(dict(t="err", m="Сначала открой пак"))
        return ws
    loop = asyncio.get_event_loop()
    me = dict(ws=ws, uid=uid, name=name, deck=deck, q=asyncio.Queue(), paired=loop.create_future(), done=loop.create_future())
    _online.add(uid)
    task = asyncio.create_task(pump(me))
    try:
        if waiting and not waiting["ws"].closed and waiting["uid"] != uid:
            opp, waiting = waiting, None
            opp["paired"].set_result(1)
            await run(me, opp)
        else:
            waiting = me
            await send(me, dict(t="wait"))
            try:
                await asyncio.wait_for(asyncio.shield(me["paired"]), 8)
            except asyncio.TimeoutError:
                if waiting is me:
                    waiting = None
                    bot_deck = [dict(c, p=int(c["p"] * random.uniform(.8, 1.05))) for c in deck]
                    await run(me, dict(bot=True, name="Тень", deck=bot_deck))
                    me["done"].set_result(1)
            await me["done"]
    finally:
        if waiting is me:
            waiting = None
        _online.discard(uid)
        task.cancel()
    return ws


def setup(app, bot):
    app["bot"] = bot
    app.router.add_get("/app", lambda r: web.FileResponse(os.path.join(HERE, "static", "index.html")))
    app.router.add_static("/static", os.path.join(HERE, "static"))
    app.router.add_get("/photo/{cid}", photo)
    app.router.add_get("/ws", battle)
    for name, fn in dict(top=a_top, adm_cards=adm(a_adm_cards), adm_stats=adm(a_adm_stats), adm_save=adm(a_adm_save),
                         state=a_state, free=a_free, buy=a_buy, upgrade=a_up, daily=a_daily,
                         fight=a_fight, invoice=a_invoice).items():
        app.router.add_post(f"/api/{name}", wrap(fn))
