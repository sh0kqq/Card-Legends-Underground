"""Один слой для SQLite (локально) и Postgres (бесплатный хостинг)."""
import re

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id BIGINT PRIMARY KEY, name TEXT, coins BIGINT DEFAULT 0, energy INTEGER DEFAULT 10,
  energy_ts BIGINT DEFAULT 0, dust BIGINT DEFAULT 0, rating INTEGER DEFAULT 1000,
  wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0, pve_stage INTEGER DEFAULT 0,
  last_free BIGINT DEFAULT 0, streak INTEGER DEFAULT 0, last_daily TEXT DEFAULT '',
  vip_until BIGINT DEFAULT 0, pity_epic INTEGER DEFAULT 0, pity_leg INTEGER DEFAULT 0,
  ref_by BIGINT DEFAULT 0, created BIGINT DEFAULT 0, q_date TEXT DEFAULT '',
  q_fights INTEGER DEFAULT 0, q_packs INTEGER DEFAULT 0, q_ups INTEGER DEFAULT 0,
  q_claimed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS inv(
  user_id BIGINT, card_id TEXT, level INTEGER DEFAULT 1, PRIMARY KEY(user_id, card_id));
CREATE TABLE IF NOT EXISTS payments(
  charge_id TEXT PRIMARY KEY, user_id BIGINT, payload TEXT, stars INTEGER, ts BIGINT);
CREATE TABLE IF NOT EXISTS custom_cards(
  id TEXT PRIMARY KEY, creator_id BIGINT, nick TEXT, kind TEXT, rarity INTEGER, power INTEGER,
  bio TEXT, photo TEXT, audio TEXT, active INTEGER DEFAULT 1, consent_ts BIGINT);
CREATE TABLE IF NOT EXISTS creators(
  user_id BIGINT PRIMARY KEY, nick TEXT, earned BIGINT DEFAULT 0);
CREATE TABLE IF NOT EXISTS drafts(
  user_id BIGINT PRIMARY KEY, step TEXT, kind TEXT, nick TEXT, bio TEXT, photo TEXT, audio TEXT);
CREATE TABLE IF NOT EXISTS images(card_id TEXT PRIMARY KEY, data BYTEA);
CREATE TABLE IF NOT EXISTS limited(
  id TEXT PRIMARY KEY, card_id TEXT, price INTEGER, supply INTEGER, sold INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS serials(
  user_id BIGINT, card_id TEXT, edition TEXT, serial INTEGER, PRIMARY KEY(user_id, card_id));
"""

PG = bool(config.DATABASE_URL)
_db = None
_pool = None


def _pg(sql):
    n = 0

    def r(_):
        nonlocal n
        n += 1
        return f"${n}"
    return re.sub(r"\?", r, sql)


async def init():
    global _db, _pool
    if PG:
        import asyncpg
        _pool = await asyncpg.create_pool(config.DATABASE_URL, min_size=1, max_size=3,
                                          statement_cache_size=0)
        async with _pool.acquire() as c:
            await c.execute(SCHEMA)
    else:
        import aiosqlite
        _db = await aiosqlite.connect(config.DB_PATH)
        _db.row_factory = aiosqlite.Row
        await _db.executescript(SCHEMA)
        await _db.commit()


async def all_(sql, args=()):
    if PG:
        async with _pool.acquire() as c:
            return await c.fetch(_pg(sql), *args)
    async with _db.execute(sql, args) as cur:
        return await cur.fetchall()


async def one(sql, args=()):
    if PG:
        async with _pool.acquire() as c:
            return await c.fetchrow(_pg(sql), *args)
    async with _db.execute(sql, args) as cur:
        return await cur.fetchone()


async def run(sql, args=()):
    if PG:
        async with _pool.acquire() as c:
            status = await c.execute(_pg(sql), *args)
        try:
            return int(status.split()[-1])
        except Exception:
            return 0
    cur = await _db.execute(sql, args)
    await _db.commit()
    return cur.rowcount
