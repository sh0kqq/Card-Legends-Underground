"""API для Telegram Mini App. Проверка initData по HMAC, дальше те же функции game.py, что и у бота."""
import hashlib
import hmac
import io
import json
import os
import time
from urllib.parse import parse_qsl

from aiohttp import web
from aiogram.types import LabeledPrice

import config
import game
from cards import CARD_BY_ID, card_power
from handlers import LOCK, invoice_for

HERE = os.path.dirname(os.path.abspath(__file__))
_img = {}


def auth(req):
    d = dict(parse_qsl(req.headers.get("X-Init", "")))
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
    return dict(coins=u["coins"], dust=u["dust"], energy=u["energy"], max_energy=config.MAX_ENERGY,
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
    if c["id"] not in _img:
        bot = req.app["bot"]
        f = await bot.get_file(c["photo"])
        buf = io.BytesIO()
        await bot.download_file(f.file_path, buf)
        _img[c["id"]] = buf.getvalue()
    return web.Response(body=_img[c["id"]], content_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


def setup(app, bot):
    app["bot"] = bot
    app.router.add_get("/app", lambda r: web.FileResponse(os.path.join(HERE, "static", "index.html")))
    app.router.add_static("/static", os.path.join(HERE, "static"))
    app.router.add_get("/photo/{cid}", photo)
    for name, fn in dict(state=a_state, free=a_free, buy=a_buy, upgrade=a_up, daily=a_daily,
                         fight=a_fight, invoice=a_invoice).items():
        app.router.add_post(f"/api/{name}", wrap(fn))
