import asyncpg
from config import settings

pool: asyncpg.Pool | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    telegram_id BIGINT PRIMARY KEY,
    first_name  TEXT,
    last_name   TEXT,
    username    TEXT,
    joined_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen   TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_blocked  BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS plans (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    price_stars INTEGER NOT NULL,
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "link_price_stars": "25",      # placeholder for the Rs 49 link, set after testing
    "link_expiry_hours": "24",
    "free_links_per_user": "1",
}


async def init() -> None:
    global pool
    pool = await asyncpg.create_pool(settings.database_url, min_size=1, max_size=5)
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)
        count = await conn.fetchval("SELECT COUNT(*) FROM plans")
        if count == 0:
            # price_stars is a PLACEHOLDER for Rs 299. Change it after you
            # check the Stars price on your phone.
            await conn.execute(
                "INSERT INTO plans (name, description, price_stars) VALUES ($1, $2, $3)",
                "Lifetime Access",
                "One-time payment. Lifetime access to our private channel.",
                150,
            )
        for k, v in DEFAULT_SETTINGS.items():
            await conn.execute(
                "INSERT INTO settings (key, value) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                k, v,
            )


async def upsert_user(u) -> None:
    await pool.execute(
        """
        INSERT INTO users (telegram_id, first_name, last_name, username)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (telegram_id) DO UPDATE
        SET first_name = EXCLUDED.first_name,
            last_name  = EXCLUDED.last_name,
            username   = EXCLUDED.username,
            last_seen  = now(),
            is_blocked = FALSE
        """,
        u.id, u.first_name, u.last_name, u.username,
    )


async def set_blocked(telegram_id: int, blocked: bool) -> None:
    await pool.execute(
        "UPDATE users SET is_blocked = $2 WHERE telegram_id = $1", telegram_id, blocked
    )


async def active_plans():
    return await pool.fetch("SELECT * FROM plans WHERE active ORDER BY id")


async def get_plan(plan_id: int):
    return await pool.fetchrow("SELECT * FROM plans WHERE id = $1", plan_id)


async def basic_stats() -> dict:
    row = await pool.fetchrow(
        """
        SELECT
          COUNT(*)                                            AS total,
          COUNT(*) FILTER (WHERE joined_at >= date_trunc('day', now())) AS today,
          COUNT(*) FILTER (WHERE is_blocked)                  AS blocked
        FROM users
        """
    )
    return dict(row)
