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

CREATE TABLE IF NOT EXISTS payments (
    id           SERIAL PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(telegram_id),
    plan_id      INTEGER NOT NULL REFERENCES plans(id),
    kind         TEXT NOT NULL DEFAULT 'plan',      -- plan | link
    amount_stars INTEGER NOT NULL,
    charge_id    TEXT NOT NULL UNIQUE,              -- Telegram's payment id (blocks duplicates)
    status       TEXT NOT NULL DEFAULT 'paid',      -- paid | refunded
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS payments_user_idx ON payments(user_id);

CREATE TABLE IF NOT EXISTS invite_links (
    id          SERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(telegram_id),
    invite_link TEXT NOT NULL UNIQUE,
    kind        TEXT NOT NULL DEFAULT 'initial',   -- initial | replacement | manual | paid
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    used_by     BIGINT,
    used_at     TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS invite_links_user_idx ON invite_links(user_id);
"""

DEFAULT_SETTINGS = {
    "link_price_stars": "25",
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


# ---------- users ----------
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


# ---------- plans ----------
async def active_plans():
    return await pool.fetch("SELECT * FROM plans WHERE active ORDER BY id")


async def get_plan(plan_id: int):
    return await pool.fetchrow("SELECT * FROM plans WHERE id = $1", plan_id)


async def set_plan_price(plan_id: int, price: int) -> bool:
    res = await pool.execute("UPDATE plans SET price_stars = $2 WHERE id = $1", plan_id, price)
    return res.endswith("1")


# ---------- payments ----------
async def current_plan_payment(user_id: int):
    """The user's active (paid, not refunded) plan purchase, if any."""
    return await pool.fetchrow(
        """
        SELECT p.*, pl.name AS plan_name
        FROM payments p JOIN plans pl ON pl.id = p.plan_id
        WHERE p.user_id = $1 AND p.kind = 'plan' AND p.status = 'paid'
        ORDER BY p.created_at DESC LIMIT 1
        """,
        user_id,
    )


async def record_payment(user_id, plan_id, kind, amount, charge_id):
    """Returns the new payment id, or None if this charge was already saved."""
    return await pool.fetchval(
        """
        INSERT INTO payments (user_id, plan_id, kind, amount_stars, charge_id)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (charge_id) DO NOTHING
        RETURNING id
        """,
        user_id, plan_id, kind, amount, charge_id,
    )


async def get_payment(payment_id: int):
    return await pool.fetchrow("SELECT * FROM payments WHERE id = $1", payment_id)


async def mark_refunded(payment_id: int) -> None:
    await pool.execute("UPDATE payments SET status = 'refunded' WHERE id = $1", payment_id)


async def recent_payments(limit: int = 5):
    return await pool.fetch(
        """
        SELECT p.id, p.kind, p.amount_stars, p.status, p.created_at,
               u.first_name, u.username, u.telegram_id
        FROM payments p JOIN users u ON u.telegram_id = p.user_id
        ORDER BY p.created_at DESC LIMIT $1
        """,
        limit,
    )


# ---------- stats ----------
async def basic_stats() -> dict:
    row = await pool.fetchrow(
        """
        SELECT
          (SELECT COUNT(*) FROM users) AS total,
          (SELECT COUNT(*) FROM users WHERE joined_at >= date_trunc('day', now())) AS today,
          (SELECT COUNT(*) FROM users WHERE is_blocked) AS blocked,
          (SELECT COUNT(DISTINCT user_id) FROM payments
             WHERE kind = 'plan' AND status = 'paid') AS paid_users,
          (SELECT COALESCE(SUM(amount_stars), 0) FROM payments
             WHERE status = 'paid') AS revenue
        """
    )
    return dict(row)


# ---------- settings ----------
async def get_setting(key: str, default: str = "") -> str:
    v = await pool.fetchval("SELECT value FROM settings WHERE key = $1", key)
    return v if v is not None else default


# ---------- invite links ----------
async def save_link(user_id, invite_link, kind, expires_at) -> None:
    await pool.execute(
        "INSERT INTO invite_links (user_id, invite_link, kind, expires_at) VALUES ($1, $2, $3, $4)",
        user_id, invite_link, kind, expires_at,
    )


async def active_link(user_id: int):
    """Latest link for this user that is not used and not expired."""
    return await pool.fetchrow(
        """
        SELECT * FROM invite_links
        WHERE user_id = $1 AND used_by IS NULL AND expires_at > now()
        ORDER BY created_at DESC LIMIT 1
        """,
        user_id,
    )


async def mark_link_used(invite_link: str, joined_user_id: int):
    """Returns the link row (with its owner) if we know this link, else None."""
    return await pool.fetchrow(
        """
        UPDATE invite_links SET used_by = $2, used_at = now()
        WHERE invite_link = $1 AND used_by IS NULL
        RETURNING *
        """,
        invite_link, joined_user_id,
    )


async def user_exists(user_id: int) -> bool:
    return bool(await pool.fetchval("SELECT 1 FROM users WHERE telegram_id = $1", user_id))