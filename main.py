"""Точка входа. На хостинге — webhook (aiohttp), локально без BASE_URL — polling."""
import asyncio
import logging

from aiohttp import web
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

import api
import cards
import config
import db
from handlers import dp


def make_bot():
    session = AiohttpSession(proxy=config.PROXY) if config.PROXY else None
    return Bot(config.BOT_TOKEN, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


async def poll():
    await db.init()
    await cards.import_roster()
    await cards.load()
    bot = make_bot()
    await bot.delete_webhook()
    await dp.start_polling(bot)


def serve():
    bot = make_bot()
    app = web.Application()

    async def health(_):
        return web.Response(text="ok")

    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=config.WEBHOOK_SECRET).register(
        app, path=f"/wh/{config.WEBHOOK_SECRET}")
    setup_application(app, dp, bot=bot)
    api.setup(app, bot)

    async def on_start(_):
        await db.init()
        await cards.import_roster()
        await cards.load()
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Играть", web_app=WebAppInfo(url=f"{config.BASE_URL}/app")))
        await bot.set_webhook(f"{config.BASE_URL}/wh/{config.WEBHOOK_SECRET}", secret_token=config.WEBHOOK_SECRET,
                              allowed_updates=dp.resolve_used_update_types())

    async def on_stop(_):
        await bot.session.close()

    app.on_startup.append(on_start)
    app.on_cleanup.append(on_stop)
    web.run_app(app, host="0.0.0.0", port=config.PORT)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if config.BASE_URL:
        serve()
    else:
        asyncio.run(poll())
