import asyncio
import html
import time

from aiogram import BaseMiddleware, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           LabeledPrice, Message, PreCheckoutQuery, WebAppInfo)

import cards
import config
import db
import game
from cards import CARD_BY_ID, KIND, RAR, SEED_IDS, card_power, label

dp = Dispatcher()
LOCK = asyncio.Lock()


class LockMw(BaseMiddleware):
    """Один апдейт за раз: защита от гонок при списании монет/энергии."""
    async def __call__(self, handler, event, data):
        async with LOCK:
            return await handler(event, data)


dp.update.outer_middleware(LockMw())


def mk(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


BACK = [("🏠 Меню", "menu")]
DEPTHS = [(0, "Верхушка"), (5, "Мелководье"), (15, "Глубина"), (30, "Бездна"), (50, "Дно айсберга")]


def depth_name(stage):
    return [n for s, n in DEPTHS if stage >= s][-1]


def td(sec):
    sec = int(sec)
    h, m = sec // 3600, sec % 3600 // 60
    return f"{h}ч {m}м" if h else f"{max(m, 1)}м"


async def show(ev, text, markup=None):
    if isinstance(ev, CallbackQuery):
        try:
            await ev.message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as e:
            if "not modified" not in str(e):
                await ev.message.answer(text, reply_markup=markup)
        await ev.answer()
    else:
        await ev.answer(text, reply_markup=markup)


def fmt_cards(res, dust):
    lines = [f"{label(c)} {'🆕' if new else '(дубль)'}" for c, new in res]
    if dust:
        lines.append(f"\n✨ Пыль за дубли: +{dust}")
    return "\n".join(lines)


async def send_extras(bot, chat_id, res):
    """Фото карт авторов, которые выпали впервые."""
    n = 0
    for c, new in res:
        if new and c["photo"] and n < 3:
            try:
                await bot.send_photo(chat_id, c["photo"], caption=f"{label(c)}\n<i>{html.escape(c['bio'])}</i>")
                n += 1
            except Exception:
                pass


async def play_track(bot, chat_id, *decks):
    """Битва битов: играем трек битмейкера из колоды."""
    for deck in decks:
        for _, c in deck:
            if c["kind"] == "producer" and c["audio"]:
                try:
                    await bot.send_audio(chat_id, c["audio"], caption=f"🎧 В бою играет: {label(c)}")
                except Exception:
                    pass
                return


async def menu_text(uid):
    u = await game.fresh(uid)
    info = await game.deck_info(uid)
    free_cd = config.FREE_PACK_CD_VIP if game.is_vip(u) else config.FREE_PACK_CD
    left = u["last_free"] + free_cd - int(time.time())
    free = "готов! 🎁" if left <= 0 else f"через {td(left)}"
    en = f"{u['energy']}/{config.MAX_ENERGY}"
    if u["energy"] < config.MAX_ENERGY:
        en += f" (+1 через {td(game.next_energy_in(u))})"
    vip = "  ⭐VIP" if game.is_vip(u) else ""
    return (f"<b>🧊 Card Legends: Underground</b>{vip}\n\n"
            f"🪙 {u['coins']}   ✨ {u['dust']}   ⚡ {en}\n"
            f"⚔️ Сила колоды: <b>{info['power']}</b> (🔗 пар: {info['pairs']}, серий: {info['done']})\n"
            f"🌊 Погружение: {depth_name(u['pve_stage'])} (этап {u['pve_stage']})  •  🏆 {u['rating']}\n"
            f"🗂 Карт: {info['owned']}/{len(CARD_BY_ID)}\n"
            f"🎁 Бесплатный пак: {free}")


MENU = mk([
    [("🎁 Беспл. пак", "free"), ("📋 Задания и бонус", "quests")],
    [("📦 Паки", "packs"), ("🗂 Коллекция", "col")],
    [("🎧 Битва битов", "pvp"), ("🌊 Погружение", "pve")],
    [("🎡 Колесо", "wheel"), ("🏆 Топ", "top")],
    [("⭐ Магазин", "shop"), ("👥 Друзья", "ref")],
    [("🎤 Я артист / битмейкер", "creator")],
])


async def send_menu(ev, uid):
    kb = MENU
    if config.BASE_URL:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text="🎮 Открыть игру", web_app=WebAppInfo(url=f"{config.BASE_URL}/app"))]] + MENU.inline_keyboard)
    await show(ev, await menu_text(uid), kb)


# ---------- старт ----------
@dp.message(CommandStart())
async def start(m: Message, command: CommandObject):
    uid = m.from_user.id
    u, new = await game.get_user(uid, html.escape(m.from_user.first_name or "Игрок"))
    if new and command.args and command.args.startswith("ref_"):
        try:
            ref = int(command.args[4:])
        except ValueError:
            ref = 0
        if ref and ref != uid and await db.one("SELECT 1 FROM users WHERE id=?", (ref,)):
            await db.run("UPDATE users SET coins=coins+?, ref_by=? WHERE id=?", (config.REF_BONUS, ref, uid))
            await db.run("UPDATE users SET coins=coins+?, dust=dust+50 WHERE id=?", (config.REF_BONUS, ref))
            try:
                await m.bot.send_message(ref, f"👥 По твоей ссылке пришёл игрок! +{config.REF_BONUS} 🪙 и 50 ✨")
            except Exception:
                pass
    if new:
        res, dust = await game.open_pack(uid, "welcome")
        await m.answer("Добро пожаловать в андеграунд! 🧊\nСобирай <b>артистов 🎤</b> и <b>битмейкеров 🎧</b>: "
                       "чем глубже в айсберге карта, тем она реже. Пара артист+битмейкер даёт бонус к силе!\n\n"
                       "Твой стартовый пак:\n\n" + fmt_cards(res, dust))
    await send_menu(m, uid)


@dp.message(Command("menu"))
async def cmd_menu(m: Message):
    await game.get_user(m.from_user.id, html.escape(m.from_user.first_name or "Игрок"))
    await send_menu(m, m.from_user.id)


@dp.callback_query(F.data == "menu")
async def cb_menu(c: CallbackQuery):
    await send_menu(c, c.from_user.id)


# ---------- паки, задания, колесо ----------
@dp.callback_query(F.data == "free")
async def cb_free(c: CallbackQuery):
    r, left = await game.claim_free(c.from_user.id)
    if r is None:
        return await c.answer(f"Следующий бесплатный пак через {td(left)}", show_alert=True)
    res, dust = r
    await show(c, "🎁 <b>Бесплатный пак</b>\n\n" + fmt_cards(res, dust), mk([BACK]))
    await send_extras(c.bot, c.from_user.id, res)


@dp.callback_query(F.data == "quests")
async def cb_quests(c: CallbackQuery):
    q = await game.quests(c.from_user.id)
    done = q["fights"] >= 3 and q["packs"] >= 1 and q["ups"] >= 1
    tick = lambda ok: "✅" if ok else "▫️"
    txt = (f"<b>📋 Задания дня</b>\n\n{tick(q['fights'] >= 3)} Сыграть 3 боя ({min(q['fights'], 3)}/3)\n"
           f"{tick(q['packs'] >= 1)} Открыть пак ({min(q['packs'], 1)}/1)\n"
           f"{tick(q['ups'] >= 1)} Прокачать карту ({min(q['ups'], 1)}/1)\n\n"
           f"Награда: {config.QUEST_REWARD[0]} 🪙 + {config.QUEST_REWARD[1]} ✨\n\n"
           f"📅 Серия входов: {q['streak']} (бонус растёт до 700 🪙)")
    rows = []
    if done and not q["claimed"]:
        rows.append([("🎁 Забрать награду", "qclaim")])
    if not q["daily"]:
        rows.append([("📅 Ежедневный бонус", "daily")])
    await show(c, txt, mk(rows + [BACK]))


@dp.callback_query(F.data == "qclaim")
async def cb_qclaim(c: CallbackQuery):
    if await game.claim_quests(c.from_user.id):
        await c.answer(f"+{config.QUEST_REWARD[0]} 🪙 и +{config.QUEST_REWARD[1]} ✨", show_alert=True)
    await cb_quests(c)


@dp.callback_query(F.data == "daily")
async def cb_daily(c: CallbackQuery):
    r = await game.claim_daily(c.from_user.id)
    if r is None:
        return await c.answer("Сегодня бонус уже получен.", show_alert=True)
    streak, coins, extra = r
    await c.answer(f"День {streak}: +{coins} 🪙{extra}", show_alert=True)
    await cb_quests(c)


@dp.callback_query(F.data == "packs")
async def cb_packs(c: CallbackQuery):
    p = config.PACKS["basic"]
    txt = (f"<b>📦 Паки</b>\n\n{p['title']} — {p['price']} 🪙: {p['n']} карт\n\n"
           f"Гарантии: «глубина» или выше минимум раз в {config.PITY_EPIC} карт, «бездна» — раз в {config.PITY_LEG}.\n"
           "Дубли превращаются в ✨ пыль для прокачки.")
    await show(c, txt, mk([[(f"Купить за {p['price']} 🪙", "buy:basic")],
                           [("💎 Премиум и 👑 Элитный за ⭐", "shop")], BACK]))


@dp.callback_query(F.data.startswith("buy:"))
async def cb_buy(c: CallbackQuery):
    key = c.data.split(":")[1]
    if key not in config.PACKS or "price" not in config.PACKS[key]:
        return await c.answer()
    r = await game.buy_coin_pack(c.from_user.id, key)
    if r is None:
        return await c.answer("Не хватает монет. Бои и задания дают монеты!", show_alert=True)
    res, dust = r
    await show(c, f"{config.PACKS[key]['title']}\n\n" + fmt_cards(res, dust), mk([[("Ещё один", f"buy:{key}")], BACK]))
    await send_extras(c.bot, c.from_user.id, res)


@dp.callback_query(F.data == "wheel")
async def cb_wheel(c: CallbackQuery):
    await show(c, f"<b>🎡 Колесо андеграунда</b>\nВращение — {config.WHEEL_COST} 🪙.\n"
                  "Призы: монеты, пыль, энергия, паки и… 1% шанс на легендарную карту «Бездны»!",
               mk([[(f"Крутить за {config.WHEEL_COST} 🪙", "spin")], BACK]))


@dp.callback_query(F.data == "spin")
async def cb_spin(c: CallbackQuery):
    r = await game.spin(c.from_user.id)
    if r is None:
        return await c.answer("Не хватает монет.", show_alert=True)
    text, res, dust = r
    body = f"<b>🎡 {text}</b>"
    if res:
        body += "\n\n" + fmt_cards(res, dust)
    await show(c, body, mk([[(f"Ещё раз ({config.WHEEL_COST} 🪙)", "spin")], BACK]))
    if res:
        await send_extras(c.bot, c.from_user.id, res)


# ---------- коллекция ----------
@dp.callback_query(F.data == "col")
async def cb_col(c: CallbackQuery):
    inv = await game.inventory(c.from_user.id)
    rows = []
    for k, (em, title) in KIND.items():
        have = sum(1 for cid in inv if CARD_BY_ID[cid]["kind"] == k)
        total = sum(1 for x in CARD_BY_ID.values() if x["kind"] == k)
        rows.append([(f"{em} {title} {have}/{total}", f"ser:{k}")])
    rows.append([("🃏 Моя колода", "deck")])
    await show(c, "<b>🗂 Коллекция</b>\nСобери все карты базовой серии артистов или битмейкеров: "
                  f"+{int(config.SET_BONUS * 100)}% к силе за каждую!", mk(rows + [BACK]))


@dp.callback_query(F.data == "deck")
async def cb_deck(c: CallbackQuery):
    info = await game.deck_info(c.from_user.id)
    lim = await game.limited_map(c.from_user.id)
    lines = [f"{label(x)}  ⚔️{int(p)}" for p, x in info["deck"]] or ["Колода пуста — открой пак!"]
    await show(c, f"<b>🃏 Лучшая колода</b> (собирается сама)\n\n" + "\n".join(lines) +
               f"\n\n🔗 Пар артист+битмейкер: {info['pairs']} → +{int(config.SYNERGY_PAIR * 100)}% за каждую\n"
               f"⚔️ Итоговая сила: <b>{info['power']}</b>\n\n"
               "Совет: держи и артистов, и битмейкеров — пары усиливают колоду.", mk([[("◀️ Коллекция", "col")], BACK]))


async def series_page(c, kind, note=""):
    uid = c.from_user.id
    inv = await game.inventory(uid)
    lim = await game.limited_map(uid)
    u = await game.fresh(uid)
    em, title = KIND[kind]
    owned = sorted([CARD_BY_ID[i] for i in inv if CARD_BY_ID[i]["kind"] == kind],
                   key=lambda x: -card_power(x, inv[x["id"]]))
    lines, btns = [], []
    for card in owned:
        lvl = inv[card["id"]]
        badge = f" 🔥#{lim[card['id']][0]}/{lim[card['id']][1]}" if card["id"] in lim else ""
        lines.append(f"{label(card)} · ур.{lvl} · ⚔️{card_power(card, lvl)}{badge}")
        if lvl < config.MAX_LEVEL and len(btns) < 8:
            btns.append((f"⬆️ {card['name'][:14]} ({game.upgrade_cost(card, lvl)}✨)", f"up:{card['id']}"))
    missing = [x for x in CARD_BY_ID.values() if x["kind"] == kind and x["id"] not in inv]
    if missing:
        lines.append(f"\n▫️ Ещё не найдено: {len(missing)}")
    rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
    txt = f"<b>{em} {title}</b>  ✨ {u['dust']}\n\n" + ("\n".join(lines) if lines else "Пока пусто")
    if note:
        txt = note + "\n\n" + txt
    await show(c, txt, mk(rows + [[("◀️ Коллекция", "col")], BACK]))


@dp.callback_query(F.data.startswith("ser:"))
async def cb_ser(c: CallbackQuery):
    await series_page(c, c.data.split(":")[1])


@dp.callback_query(F.data.startswith("up:"))
async def cb_up(c: CallbackQuery):
    cid = c.data[3:]
    msg = await game.upgrade(c.from_user.id, cid)
    await series_page(c, CARD_BY_ID[cid]["kind"], msg)


# ---------- бои ----------
def battle_text(r, title):
    head = "🏆 <b>Победа!</b>" if r["win"] else "💀 <b>Поражение</b>"
    syn = f"\n🔗 Пар в колоде: {r['pairs']}" if r["pairs"] else ""
    deck = "\n".join(f"  {label(x)}" for _, x in r["deck"])
    return f"{title}\n\n{head}\nТвоя сила: {r['mine']}  vs  {r['enemy']}{syn}\n\nТвоя колода:\n{deck}"


@dp.callback_query(F.data == "pve")
async def cb_pve(c: CallbackQuery):
    u = await game.fresh(c.from_user.id)
    stage = u["pve_stage"] + 1
    await show(c, f"<b>🌊 Погружение</b>\nСлой: <b>{depth_name(u['pve_stage'])}</b>, этап {stage}\n"
                  f"⚡ Энергия: {u['energy']}/{config.MAX_ENERGY}\nЧем глубже — тем сильнее противники и богаче награда.",
               mk([[("⚔️ Нырнуть (1⚡)", "pve_go")], BACK]))


@dp.callback_query(F.data == "pve_go")
async def cb_pve_go(c: CallbackQuery):
    r = await game.pve(c.from_user.id)
    if r is None:
        return await c.answer("Нет энергии. Подожди или восстанови в магазине ⭐", show_alert=True)
    extra = f"\n\n+{r['coins']} 🪙" + (f", +{r['dust']} ✨" if r["dust"] else "")
    await show(c, battle_text(r, f"🌊 {depth_name(r['stage'] - 1)} · этап {r['stage']}") + extra,
               mk([[("⚔️ Ещё", "pve_go")], BACK]))
    await play_track(c.bot, c.from_user.id, r["deck"])


@dp.callback_query(F.data == "pvp")
async def cb_pvp(c: CallbackQuery):
    r = await game.pvp(c.from_user.id)
    if r is None:
        return await c.answer("Нет энергии. Подожди или восстанови в магазине ⭐", show_alert=True)
    extra = f"\n\n+{r['coins']} 🪙, рейтинг {r['rating']:+d}"
    await show(c, battle_text(r, f"🎧 Битва битов: ты vs {r['opp']}") + extra, mk([[("🎧 Ещё битва", "pvp")], BACK]))
    await play_track(c.bot, c.from_user.id, r["deck"], r["opp_deck"])


@dp.callback_query(F.data == "top")
async def cb_top(c: CallbackQuery):
    rows = await db.all_("SELECT name, rating, wins FROM users ORDER BY rating DESC LIMIT 10")
    lines = [f"{i}. {r['name']} — 🏆{r['rating']} (побед: {r['wins']})" for i, r in enumerate(rows, 1)]
    await show(c, "<b>🏆 Топ-10</b>\n\n" + "\n".join(lines), mk([BACK]))


@dp.callback_query(F.data == "ref")
async def cb_ref(c: CallbackQuery):
    me = await c.bot.me()
    link = f"https://t.me/{me.username}?start=ref_{c.from_user.id}"
    n = (await db.one("SELECT COUNT(*) n FROM users WHERE ref_by=?", (c.from_user.id,)))["n"]
    await show(c, f"<b>👥 Друзья</b>\nЗа каждого друга вы оба получаете {config.REF_BONUS} 🪙, ты ещё +50 ✨.\n\n"
                  f"Приглашено: {n}\nТвоя ссылка:\n{link}", mk([BACK]))


# ---------- магазин Stars ----------
@dp.callback_query(F.data == "shop")
async def cb_shop(c: CallbackQuery):
    rows = [[(f"{t} — {p}⭐", f"pay:{k}")] for k, (p, t, d) in config.STARS.items()]
    desc = "\n".join(f"{t}: {d}" for k, (p, t, d) in config.STARS.items())
    cr = await db.all_("SELECT DISTINCT creator_id, nick FROM custom_cards WHERE active=1 AND creator_id>0 LIMIT 6")
    for r in cr:
        rows.append([(f"🎤 Пак «{r['nick'][:16]}» — {config.CREATOR_PACK_PRICE}⭐", f"pay:cp:{r['creator_id']}")])
    lim = await db.all_("SELECT * FROM limited WHERE sold<supply LIMIT 6")
    for r in lim:
        card = CARD_BY_ID.get(r["card_id"])
        if card:
            rows.append([(f"🔥 {card['name'][:14]} #{r['sold'] + 1}/{r['supply']} — {r['price']}⭐", f"pay:lim:{r['id']}")])
    txt = f"<b>⭐ Магазин (Telegram Stars)</b>\n\n{desc}"
    if cr:
        txt += "\n\n🎤 Creator-пак: гарантированная карта этого автора, автор получает долю."
    if lim:
        txt += "\n🔥 Лимитки: нумерованные карты (#k/N), сила +25%."
    await show(c, txt, mk(rows + [BACK]))


async def invoice_for(key):
    if key in config.STARS:
        p, t, d = config.STARS[key]
        return p, t, d
    if key.startswith("cp:"):
        cr = await db.one("SELECT nick FROM creators WHERE user_id=?", (int(key[3:]),))
        if cr:
            return config.CREATOR_PACK_PRICE, f"🎤 Creator-пак: {cr['nick']}", "5 карт, первая — карта этого автора"
    if key.startswith("lim:"):
        r = await db.one("SELECT * FROM limited WHERE id=? AND sold<supply", (key[4:],))
        if r and r["card_id"] in CARD_BY_ID:
            return r["price"], f"🔥 {CARD_BY_ID[r['card_id']]['name']} #{r['sold'] + 1}/{r['supply']}", \
                "Нумерованная лимитированная карта, сила +25%"
    return None


@dp.callback_query(F.data.startswith("pay:"))
async def cb_pay(c: CallbackQuery):
    key = c.data[4:]
    inv = await invoice_for(key)
    if not inv:
        return await c.answer("Товар недоступен (возможно, распродан).", show_alert=True)
    price, title, desc = inv
    await c.bot.send_invoice(chat_id=c.from_user.id, title=title[:32], description=desc[:255], payload=key,
                             currency="XTR", prices=[LabeledPrice(label=title[:32], amount=price)])
    await c.answer()


@dp.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    await q.answer(ok=bool(await invoice_for(q.invoice_payload)),
                   error_message="Товар недоступен или распродан")


@dp.message(F.successful_payment)
async def paid(m: Message):
    sp = m.successful_payment
    new = await db.run("INSERT INTO payments(charge_id,user_id,payload,stars,ts) VALUES(?,?,?,?,?) "
                       "ON CONFLICT DO NOTHING",
                       (sp.telegram_payment_charge_id, m.from_user.id, sp.invoice_payload,
                        sp.total_amount, int(time.time())))
    if not new:
        return
    r = await game.apply_purchase(m.from_user.id, sp.invoice_payload)
    if r is None:
        await m.bot.refund_star_payment(user_id=m.from_user.id, telegram_payment_charge_id=sp.telegram_payment_charge_id)
        return await m.answer("Лимитка успела разойтись — звёзды возвращены. Извини! 🙏")
    msg, res, dust = r
    if res:
        msg += "\n\n" + fmt_cards(res, dust)
    await m.answer("Спасибо за поддержку! 💛\n" + msg, reply_markup=mk([BACK]))
    if res:
        await send_extras(m.bot, m.from_user.id, res)
    if sp.invoice_payload.startswith("cp:"):
        try:
            share = int(config.CREATOR_PACK_PRICE * config.CREATOR_SHARE)
            await m.bot.send_message(int(sp.invoice_payload[3:]), f"🎤 Купили твой Creator-пак! Тебе +{share}⭐ в заработок.")
        except Exception:
            pass


# ---------- программа для авторов ----------
@dp.callback_query(F.data == "creator")
async def cb_creator(c: CallbackQuery):
    cr = await db.one("SELECT * FROM creators WHERE user_id=?", (c.from_user.id,))
    earned = f"\n\n💰 Твой заработок с паков: <b>{cr['earned']}⭐</b> (выплачиваю вручную по запросу)" if cr else ""
    await show(c, "<b>🎤 Хочешь свою карту в игре?</b>\n\n"
                  "Артисты и битмейкеры попадают в игру <b>только сами и бесплатно</b>: присылаешь имя, "
                  "фото и 30-секундный отрывок своего трека — игроки открывают твою карту в паках, а в «Битве битов» "
                  "играет твой бит.\n\n"
                  f"• Ты даёшь согласие и можешь убрать карту в любой момент\n• Ты получаешь {int(config.CREATOR_SHARE * 100)}% "
                  f"с каждого твоего Creator-пака ({config.CREATOR_PACK_PRICE}⭐)\n• Редкость карте назначает модерация" + earned,
               mk([[("🎤 Я артист", "ck:artist"), ("🎧 Я битмейкер", "ck:producer")],
                   [("🗑 Убрать мою карту из игры", "cdel")], BACK]))


@dp.callback_query(F.data.startswith("ck:"))
async def cb_ck(c: CallbackQuery):
    kind = c.data[3:]
    await db.run("INSERT INTO drafts(user_id,step,kind,nick,bio,photo,audio) VALUES(?,?,?,?,?,?,?) "
                 "ON CONFLICT(user_id) DO UPDATE SET step=excluded.step, kind=excluded.kind, nick='', bio='', "
                 "photo='', audio=''", (c.from_user.id, "nick", kind, "", "", "", ""))
    await c.message.answer("Шаг 1/4. Пришли <b>сценическое имя</b> (до 32 символов).")
    await c.answer()


@dp.callback_query(F.data == "cdel")
async def cb_cdel(c: CallbackQuery):
    n = await db.run("UPDATE custom_cards SET active=0 WHERE creator_id=?", (c.from_user.id,))
    await cards.load()
    await c.answer("Твои карты убраны из паков." if n else "У тебя нет карт в игре.", show_alert=True)


@dp.callback_query(F.data.startswith("cc:"))
async def cb_consent(c: CallbackQuery):
    d = await db.one("SELECT * FROM drafts WHERE user_id=?", (c.from_user.id,))
    if not d or d["step"] != "consent":
        return await c.answer()
    if c.data == "cc:no":
        await db.run("DELETE FROM drafts WHERE user_id=?", (c.from_user.id,))
        await c.message.answer("Заявка отменена.")
        return await c.answer()
    await db.run("UPDATE drafts SET step='pending' WHERE user_id=?", (c.from_user.id,))
    kind = d["kind"]
    caption = (f"🆕 Заявка от {c.from_user.id} (@{c.from_user.username})\n{KIND[kind][0]} {html.escape(d['nick'])}\n"
               f"{html.escape(d['bio'])}\n\nНазначь редкость:")
    rows = [[(f"{RAR[r]['emoji']} {RAR[r]['name']}", f"ap:{c.from_user.id}:{r}") for r in range(5)],
            [("❌ Отклонить", f"rj:{c.from_user.id}")]]
    try:
        await c.bot.send_photo(config.ADMIN_ID, d["photo"], caption=caption, reply_markup=mk(rows))
        await c.bot.send_audio(config.ADMIN_ID, d["audio"])
    except Exception:
        pass
    await c.message.answer("✅ Заявка отправлена на модерацию. Напишу, когда карта появится в игре!")
    await c.answer()


@dp.callback_query(F.data.startswith("ap:"))
async def cb_approve(c: CallbackQuery):
    if c.from_user.id != config.ADMIN_ID:
        return await c.answer()
    _, uid, r = c.data.split(":")
    uid, r = int(uid), int(r)
    d = await db.one("SELECT * FROM drafts WHERE user_id=?", (uid,))
    if not d or d["step"] != "pending":
        return await c.answer("Заявка уже обработана", show_alert=True)
    lo, hi = RAR[r]["pw"]
    cid = f"c{uid}{d['kind'][0]}"
    await db.run("INSERT INTO custom_cards(id,creator_id,nick,kind,rarity,power,bio,photo,audio,active,consent_ts) "
                 "VALUES(?,?,?,?,?,?,?,?,?,1,?) ON CONFLICT(id) DO UPDATE SET nick=excluded.nick, rarity=excluded.rarity, "
                 "bio=excluded.bio, photo=excluded.photo, audio=excluded.audio, active=1",
                 (cid, uid, d["nick"], d["kind"], r, lo + uid % (hi - lo + 1), d["bio"], d["photo"], d["audio"], int(time.time())))
    await db.run("INSERT INTO creators(user_id,nick,earned) VALUES(?,?,0) ON CONFLICT DO NOTHING", (uid, d["nick"]))
    await db.run("DELETE FROM drafts WHERE user_id=?", (uid,))
    await cards.load()
    try:
        await c.bot.send_message(uid, f"🎉 Твоя карта <b>{html.escape(d['nick'])}</b> ({RAR[r]['emoji']} {RAR[r]['name']}) "
                                      "теперь в игре! Делись ссылкой на бота — игроки смогут купить Creator-пак с твоей картой.")
    except Exception:
        pass
    await c.message.answer(f"Одобрено: {d['nick']} → {RAR[r]['name']}. ID карты: {cid}")
    await c.answer()


@dp.callback_query(F.data.startswith("rj:"))
async def cb_reject(c: CallbackQuery):
    if c.from_user.id != config.ADMIN_ID:
        return await c.answer()
    uid = int(c.data[3:])
    await db.run("DELETE FROM drafts WHERE user_id=?", (uid,))
    try:
        await c.bot.send_message(uid, "К сожалению, заявка отклонена. Можно подать новую.")
    except Exception:
        pass
    await c.message.answer("Отклонено.")
    await c.answer()


# ---------- админ ----------
def admin_only(m):
    return m.from_user.id == config.ADMIN_ID


@dp.message(Command("stats"))
async def stats(m: Message):
    if not admin_only(m):
        return
    u = await db.one("SELECT COUNT(*) n FROM users")
    p = await db.one("SELECT COUNT(*) n, CAST(COALESCE(SUM(stars),0) AS BIGINT) s FROM payments")
    pay = await db.one("SELECT COUNT(DISTINCT user_id) n FROM payments")
    cr = await db.one("SELECT COUNT(*) n FROM creators")
    await m.answer(f"Игроков: {u['n']}\nПлатящих: {pay['n']}\nПокупок: {p['n']}\n⭐ всего: {p['s']}\nАвторов: {cr['n']}")


@dp.message(Command("refund"))
async def refund(m: Message, command: CommandObject):
    if not admin_only(m) or not command.args:
        return
    try:
        uid, charge = command.args.split()
        await m.bot.refund_star_payment(user_id=int(uid), telegram_payment_charge_id=charge)
        await m.answer("Возврат выполнен.")
    except Exception as e:
        await m.answer(f"Ошибка: {e}")


@dp.message(Command("limited"))
async def limited(m: Message, command: CommandObject):
    """/limited <id> <card_id> <цена⭐> <тираж>"""
    if not admin_only(m):
        return
    try:
        eid, card_id, price, supply = command.args.split()
        assert card_id in CARD_BY_ID
        await db.run("INSERT INTO limited(id,card_id,price,supply,sold) VALUES(?,?,?,?,0)",
                     (eid, card_id, int(price), int(supply)))
        await m.answer("Лимитка создана, она в магазине.")
    except Exception:
        await m.answer("Формат: /limited <id> <card_id> <цена⭐> <тираж>\nID карт: a0..a10, p0..p10 или c<userid>a/p")


@dp.message(Command("give"))
async def give(m: Message, command: CommandObject):
    """/give <user_id> <монеты>"""
    if not admin_only(m):
        return
    try:
        uid, n = command.args.split()
        await db.run("UPDATE users SET coins=coins+? WHERE id=?", (int(n), int(uid)))
        await m.answer("Готово.")
    except Exception:
        await m.answer("Формат: /give <user_id> <монеты>")


@dp.message(Command("broadcast"))
async def broadcast(m: Message, command: CommandObject):
    if not admin_only(m) or not command.args:
        return
    ids = [r["id"] for r in await db.all_("SELECT id FROM users")]

    async def go():
        ok = 0
        for i in ids:
            try:
                await m.bot.send_message(i, command.args)
                ok += 1
            except Exception:
                pass
            await asyncio.sleep(0.05)
        await m.answer(f"Рассылка: доставлено {ok}/{len(ids)}")
    asyncio.create_task(go())
    await m.answer("Рассылка запущена.")


@dp.message(Command("hide"))
async def hide(m: Message, command: CommandObject):
    """/hide <card_id> — убрать карту из паков (например, по просьбе артиста)."""
    if not admin_only(m) or not command.args:
        return
    n = await db.run("UPDATE custom_cards SET active=0 WHERE id=?", (command.args.strip(),))
    await cards.load()
    await m.answer("Карта убрана из паков." if n else "Такой карты нет.")


@dp.message(Command("cards"))
async def list_cards(m: Message):
    if not admin_only(m):
        return
    rows = [f"{c['id']} — {c['name']} ({RAR[c['rarity']]['name']})" + (" 📷" if c["photo"] else "") + (" 🎵" if c["audio"] else "")
            for c in CARD_BY_ID.values() if c["custom"]]
    await m.answer("\n".join(rows[:80]) or "Пока нет карт из artists.txt")


@dp.message(F.caption.startswith("/photo"))
async def set_photo(m: Message):
    """Фото с подписью /photo <card_id>"""
    if not admin_only(m) or not m.photo:
        return
    parts = m.caption.split()
    if len(parts) < 2 or parts[1] not in CARD_BY_ID:
        return await m.answer("Подпись: /photo <card_id> (список: /cards)")
    await db.run("UPDATE custom_cards SET photo=? WHERE id=?", (m.photo[-1].file_id, parts[1]))
    await cards.load()
    await m.answer("Фото сохранено.")


@dp.message(F.caption.startswith("/audio"))
async def set_audio(m: Message):
    """Аудио с подписью /audio <card_id> (для битмейкеров — играет в боях)"""
    if not admin_only(m) or not (m.audio or m.voice):
        return
    parts = m.caption.split()
    if len(parts) < 2 or parts[1] not in CARD_BY_ID:
        return await m.answer("Подпись: /audio <card_id> (список: /cards)")
    await db.run("UPDATE custom_cards SET audio=? WHERE id=?",
                 (m.audio.file_id if m.audio else m.voice.file_id, parts[1]))
    await cards.load()
    await m.answer("Аудио сохранено.")


# ---------- ввод заявки автора (шаги хранятся в БД: переживает сон сервера) ----------
@dp.message(F.text | F.photo | F.audio | F.voice)
async def draft_input(m: Message):
    d = await db.one("SELECT * FROM drafts WHERE user_id=?", (m.from_user.id,))
    if not d:
        return
    step, uid = d["step"], m.from_user.id
    if step == "nick" and m.text and not m.text.startswith("/"):
        await db.run("UPDATE drafts SET nick=?, step='bio' WHERE user_id=?", (m.text.strip()[:32], uid))
        await m.answer("Шаг 2/4. Пришли <b>короткое описание</b> (до 150 символов): стиль, город, ссылки.")
    elif step == "bio" and m.text and not m.text.startswith("/"):
        await db.run("UPDATE drafts SET bio=?, step='photo' WHERE user_id=?", (m.text.strip()[:150], uid))
        await m.answer("Шаг 3/4. Пришли <b>фото или арт</b> для карты (только своё!).")
    elif step == "photo" and m.photo:
        await db.run("UPDATE drafts SET photo=?, step='audio' WHERE user_id=?", (m.photo[-1].file_id, uid))
        await m.answer("Шаг 4/4. Пришли <b>отрывок своего трека</b> (аудио до ~30 секунд, только свой материал).")
    elif step == "audio" and (m.audio or m.voice):
        fid = m.audio.file_id if m.audio else m.voice.file_id
        await db.run("UPDATE drafts SET audio=?, step='consent' WHERE user_id=?", (fid, uid))
        await m.answer("Последнее: подтверждаешь, что <b>фото и трек — твои</b> (или у тебя есть права), и разрешаешь "
                       "показывать их в игре? Карту можно убрать в любой момент.",
                       reply_markup=mk([[("✅ Подтверждаю", "cc:yes"), ("Отмена", "cc:no")]]))
