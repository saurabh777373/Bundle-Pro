import secrets

import asyncpg
from config import settings

pool: asyncpg.Pool | None = None

IST_TODAY = "(date_trunc('day', now() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata')"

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
ALTER TABLE users ADD COLUMN IF NOT EXISTS ever_joined BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS left_at TIMESTAMPTZ;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS owner_nudged_at TIMESTAMPTZ;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS user_nudged_at TIMESTAMPTZ;

-- NOTE: price_stars / amount_stars / offer_price_stars now hold RUPEES (names kept for compatibility)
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
    kind         TEXT NOT NULL DEFAULT 'plan',      -- plan | rebuy | link
    amount_stars INTEGER NOT NULL,                  -- rupees
    charge_id    TEXT NOT NULL UNIQUE,              -- order code, e.g. ORD1A2B3C4D
    status       TEXT NOT NULL DEFAULT 'paid',      -- pending | proof | paid | rejected | expired | refunded
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS payments_user_idx ON payments(user_id);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS utr TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS proof_file_id TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS offer_id INTEGER NOT NULL DEFAULT 0;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMPTZ;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS decided_at TIMESTAMPTZ;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;
CREATE UNIQUE INDEX IF NOT EXISTS payments_utr_uq ON payments(utr) WHERE utr IS NOT NULL;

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

CREATE TABLE IF NOT EXISTS offers (
    id                SERIAL PRIMARY KEY,
    plan_id           INTEGER NOT NULL REFERENCES plans(id),
    offer_price_stars INTEGER NOT NULL,
    starts_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    ends_at           TIMESTAMPTZ NOT NULL,
    max_uses          INTEGER,
    uses              INTEGER NOT NULL DEFAULT 0,
    active            BOOLEAN NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS reminders (
    id            SERIAL PRIMARY KEY,
    kind          TEXT NOT NULL,            -- unpaid | unjoined | expiring
    delay_minutes INTEGER NOT NULL,
    text          TEXT NOT NULL,
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS reminder_log (
    id          SERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL,
    reminder_id INTEGER NOT NULL REFERENCES reminders(id) ON DELETE CASCADE,
    ref_id      INTEGER NOT NULL DEFAULT 0,
    sent_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, reminder_id, ref_id)
);

CREATE TABLE IF NOT EXISTS broadcasts (
    id         SERIAL PRIMARY KEY,
    audience   TEXT NOT NULL,
    total      INTEGER NOT NULL,
    sent       INTEGER NOT NULL,
    failed     INTEGER NOT NULL,
    blocked    INTEGER NOT NULL,
    preview    TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE OR REPLACE VIEW owned_plans AS
SELECT * FROM (
    SELECT DISTINCT ON (user_id, plan_id)
           id AS payment_id, user_id, plan_id, kind, amount_stars, status, created_at
    FROM payments
    WHERE kind IN ('plan', 'rebuy')
    ORDER BY user_id, plan_id, created_at DESC, id DESC
) t
WHERE status = 'paid';
"""

DEFAULT_WELCOME = (
    "👋 Welcome, {name}!\n\n"
    "👑 <b>Premium Album Collection</b>\n\n"
    "✨ Premium content in one place.\n\n"
    "• 🎬 50,000+ Videos\n"
    "• 📂 323+ Categories\n"
    "• 🔥 Viral Videos\n"
    "• 🇮🇳 Desi Content\n"
    "• 🎧 Best Audio Quality\n"
    "• 📺 HD Quality Videos\n"
    "• ⚡ Instant Access\n"
    "• ✅ One-Time Payment\n"
    "• ✅ No Monthly Subscription\n"
    "• ♾️ Lifetime Membership"
)

DEFAULT_SETTINGS = {
    "link_price_stars": "49",          # rupees, price of a new link after the free one
    "link_expiry_hours": "24",
    "free_links_per_user": "1",
    "inr_per_star": "1.64",            # no longer used, kept so old Settings screens don't break
    "reminders_enabled": "1",
    "order_expiry_minutes": "60",      # how long a UPI QR order stays valid
    "welcome_caption": DEFAULT_WELCOME,
    "welcome_image": "",               # Telegram file_id, set with /setwelcome
}

DEFAULT_REMINDERS = [
    ("unpaid", 60, "Hi {name} 👋 Still thinking? Lifetime access to our private channel is one tap away."),
    ("unpaid", 1440, "{name}, a quick reminder: your lifetime access is still waiting. Pay once, keep it forever. 💎"),
    ("unpaid", 4320, "Hi {name}, tap Pay below whenever you're ready for lifetime access. Stuck on payment? Send /help."),
    ("unpaid", 10080, "Final reminder, {name}. If you'd like lifetime access, the button below is all you need."),
    ("unjoined", 60, "Hi {name}! You've paid but haven't joined the channel yet. Tap the button below to get your link."),
    ("unjoined", 1440, "{name}, your access is paid for but unused. Tap below to get your link and join."),
    ("expiring", 360, "⏰ Your access link expires in a few hours and works only once. Tap Join below before it expires."),
]


async def init() -> None:
    global pool
    pool = await asyncpg.create_pool(settings.database_url, min_size=1, max_size=5)
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)
        if await conn.fetchval("SELECT COUNT(*) FROM plans") == 0:
            await conn.execute(
                "INSERT INTO plans (name, description, price_stars) VALUES ($1, $2, $3)",
                "Lifetime Access",
                "One-time payment. Lifetime access to our private channel.",
                299,
            )
        for k, v in DEFAULT_SETTINGS.items():
            await conn.execute(
                "INSERT INTO settings (key, value) VALUES ($1, $2) ON CONFLICT DO NOTHING", k, v
            )
        # one-time move from Stars prices to rupee prices
        if not await conn.fetchval("SELECT 1 FROM settings WHERE key = 'upi_migrated'"):
            await conn.execute("UPDATE plans SET price_stars = 299 WHERE price_stars = 183")
            await conn.execute(
                "UPDATE settings SET value = '49' WHERE key = 'link_price_stars' AND value = '30'"
            )
            await conn.execute("INSERT INTO settings (key, value) VALUES ('upi_migrated', '1')")
        if await conn.fetchval("SELECT COUNT(*) FROM reminders") == 0:
            for kind, delay, text in DEFAULT_REMINDERS:
                await conn.execute(
                    "INSERT INTO reminders (kind, delay_minutes, text) VALUES ($1, $2, $3)",
                    kind, delay, text,
                )


# ================= users =================
async def upsert_user(u) -> None:
    await pool.execute(
        """
        INSERT INTO users (telegram_id, first_name, last_name, username)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (telegram_id) DO UPDATE
        SET first_name = EXCLUDED.first_name, last_name = EXCLUDED.last_name,
            username = EXCLUDED.username, last_seen = now(), is_blocked = FALSE
        """,
        u.id, u.first_name, u.last_name, u.username,
    )


async def set_blocked(telegram_id: int, blocked: bool) -> None:
    await pool.execute("UPDATE users SET is_blocked = $2 WHERE telegram_id = $1", telegram_id, blocked)


async def get_user(user_id: int):
    return await pool.fetchrow("SELECT * FROM users WHERE telegram_id = $1", user_id)


async def user_exists(user_id: int) -> bool:
    return bool(await pool.fetchval("SELECT 1 FROM users WHERE telegram_id = $1", user_id))


async def search_users(q: str, limit: int = 8):
    q = q.strip()
    if q.lstrip("-").isdigit():
        rows = await pool.fetch("SELECT * FROM users WHERE telegram_id = $1", int(q))
        if rows:
            return rows
    like = "%" + q.lstrip("@") + "%"
    return await pool.fetch(
        """
        SELECT * FROM users
        WHERE username ILIKE $1 OR first_name ILIKE $1 OR last_name ILIKE $1
           OR (COALESCE(first_name,'') || ' ' || COALESCE(last_name,'')) ILIKE $1
        ORDER BY last_seen DESC LIMIT $2
        """,
        like, limit,
    )


async def mark_joined(user_id: int) -> None:
    await pool.execute(
        """UPDATE users SET ever_joined = TRUE, left_at = NULL
           WHERE telegram_id = $1 AND (NOT ever_joined OR left_at IS NOT NULL)""",
        user_id,
    )


async def mark_left(user_id: int) -> None:
    await pool.execute("UPDATE users SET left_at = now() WHERE telegram_id = $1", user_id)


async def reset_channel_state(user_id: int) -> None:
    """A fresh purchase starts a fresh join cycle."""
    await pool.execute("UPDATE users SET ever_joined = FALSE, left_at = NULL WHERE telegram_id = $1", user_id)


# ================= settings =================
async def get_setting(key: str, default: str = "") -> str:
    v = await pool.fetchval("SELECT value FROM settings WHERE key = $1", key)
    return v if v is not None else default


async def set_setting(key: str, value: str) -> None:
    await pool.execute(
        "INSERT INTO settings (key, value) VALUES ($1, $2) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        key, value,
    )


# ================= plans =================
async def active_plans():
    return await pool.fetch("SELECT * FROM plans WHERE active ORDER BY id")


async def all_plans():
    return await pool.fetch("SELECT * FROM plans ORDER BY id")


async def get_plan(plan_id: int):
    return await pool.fetchrow("SELECT * FROM plans WHERE id = $1", plan_id)


async def create_plan(name: str, description: str, price: int) -> int:
    return await pool.fetchval(
        "INSERT INTO plans (name, description, price_stars) VALUES ($1, $2, $3) RETURNING id",
        name, description, price,
    )


async def update_plan_field(plan_id: int, field: str, value) -> bool:
    assert field in ("name", "description", "price_stars", "active")
    res = await pool.execute(f"UPDATE plans SET {field} = $2 WHERE id = $1", plan_id, value)
    return res.endswith("1")


async def set_plan_price(plan_id: int, price: int) -> bool:
    return await update_plan_field(plan_id, "price_stars", price)


# ================= offers =================
async def active_offer(plan_id: int):
    return await pool.fetchrow(
        """
        SELECT * FROM offers
        WHERE plan_id = $1 AND active AND starts_at <= now() AND ends_at > now()
          AND (max_uses IS NULL OR uses < max_uses)
        ORDER BY offer_price_stars ASC LIMIT 1
        """,
        plan_id,
    )


async def create_offer(plan_id, price, ends_at, max_uses) -> int:
    return await pool.fetchval(
        "INSERT INTO offers (plan_id, offer_price_stars, ends_at, max_uses) VALUES ($1,$2,$3,$4) RETURNING id",
        plan_id, price, ends_at, max_uses,
    )


async def list_offers(limit: int = 12):
    return await pool.fetch(
        """
        SELECT o.*, p.name AS plan_name, p.price_stars AS plan_price
        FROM offers o JOIN plans p ON p.id = o.plan_id
        ORDER BY o.active DESC, o.ends_at DESC LIMIT $1
        """,
        limit,
    )


async def get_offer(offer_id: int):
    return await pool.fetchrow(
        "SELECT o.*, p.name AS plan_name, p.price_stars AS plan_price "
        "FROM offers o JOIN plans p ON p.id = o.plan_id WHERE o.id = $1",
        offer_id,
    )


async def end_offer(offer_id: int) -> None:
    await pool.execute("UPDATE offers SET active = FALSE WHERE id = $1", offer_id)


async def use_offer(offer_id: int) -> None:
    await pool.execute("UPDATE offers SET uses = uses + 1 WHERE id = $1", offer_id)


# ================= payments / orders =================
async def owned_plans_list(user_id: int):
    return await pool.fetch(
        """
        SELECT o.*, pl.name AS plan_name
        FROM owned_plans o JOIN plans pl ON pl.id = o.plan_id
        WHERE o.user_id = $1 ORDER BY o.created_at DESC
        """,
        user_id,
    )


async def current_plan_payment(user_id: int, plan_id: int | None = None):
    rows = await owned_plans_list(user_id)
    for r in rows:
        if plan_id is None or r["plan_id"] == plan_id:
            return r
    return None


async def create_order(user_id, plan_id, kind, amount, offer_id, expiry_minutes):
    """New UPI order, waiting for the user to pay and send proof."""
    code = "ORD" + secrets.token_hex(4).upper()
    return await pool.fetchrow(
        """
        INSERT INTO payments (user_id, plan_id, kind, amount_stars, charge_id, status, offer_id, expires_at)
        VALUES ($1, $2, $3, $4, $5, 'pending', $6, now() + make_interval(mins => $7::int))
        RETURNING *
        """,
        user_id, plan_id, kind, amount, code, offer_id, expiry_minutes,
    )


async def open_order(user_id: int):
    """The user's latest live order: proof waiting for review, or a QR that hasn't expired."""
    return await pool.fetchrow(
        """
        SELECT * FROM payments
        WHERE user_id = $1
          AND (status = 'proof' OR (status = 'pending' AND expires_at > now()))
        ORDER BY id DESC LIMIT 1
        """,
        user_id,
    )


async def expire_stale_orders() -> None:
    await pool.execute(
        "UPDATE payments SET status = 'expired' WHERE status = 'pending' AND expires_at <= now()"
    )


async def expire_order(payment_id: int) -> None:
    await pool.execute(
        "UPDATE payments SET status = 'expired' WHERE id = $1 AND status = 'pending'", payment_id
    )


async def utr_taken(utr: str, exclude_id: int = 0) -> bool:
    return bool(await pool.fetchval(
        "SELECT 1 FROM payments WHERE utr = $1 AND id <> $2", utr, exclude_id
    ))


async def set_proof(payment_id: int, utr, file_id):
    return await pool.fetchrow(
        """
        UPDATE payments
        SET utr = COALESCE($2, utr), proof_file_id = COALESCE($3, proof_file_id),
            status = 'proof', submitted_at = now()
        WHERE id = $1 AND status IN ('pending', 'proof')
        RETURNING *
        """,
        payment_id, utr, file_id,
    )


async def approve_payment(payment_id: int):
    """Owner approved. Returns the row only the first time (protects against double taps)."""
    return await pool.fetchrow(
        """
        UPDATE payments SET status = 'paid', decided_at = now(), created_at = now()
        WHERE id = $1 AND status IN ('pending', 'proof')
        RETURNING *
        """,
        payment_id,
    )


async def reject_payment(payment_id: int):
    return await pool.fetchrow(
        """
        UPDATE payments SET status = 'rejected', decided_at = now()
        WHERE id = $1 AND status IN ('pending', 'proof')
        RETURNING *
        """,
        payment_id,
    )


async def pending_payments(limit: int = 20):
    """Proofs waiting for the owner's decision."""
    return await pool.fetch(
        """
        SELECT p.*, u.first_name, u.last_name, u.username
        FROM payments p JOIN users u ON u.telegram_id = p.user_id
        WHERE p.status = 'proof'
        ORDER BY p.submitted_at ASC LIMIT $1
        """,
        limit,
    )


async def get_payment(payment_id: int):
    return await pool.fetchrow(
        """SELECT p.*, u.first_name, u.last_name, u.username, pl.name AS plan_name
           FROM payments p JOIN users u ON u.telegram_id = p.user_id
           JOIN plans pl ON pl.id = p.plan_id WHERE p.id = $1""",
        payment_id,
    )


async def mark_refunded(payment_id: int) -> None:
    await pool.execute("UPDATE payments SET status = 'refunded' WHERE id = $1", payment_id)


async def list_payments(limit: int, offset: int, since):
    return await pool.fetch(
        """
        SELECT p.*, u.first_name, u.last_name, u.username
        FROM payments p JOIN users u ON u.telegram_id = p.user_id
        WHERE ($3::timestamptz IS NULL OR p.created_at >= $3)
          AND p.status NOT IN ('pending', 'expired')
        ORDER BY p.created_at DESC, p.id DESC LIMIT $1 OFFSET $2
        """,
        limit, offset, since,
    )


async def count_payments(since) -> int:
    return await pool.fetchval(
        """SELECT COUNT(*) FROM payments
           WHERE ($1::timestamptz IS NULL OR created_at >= $1)
             AND status NOT IN ('pending', 'expired')""",
        since,
    )


async def payments_for_user(user_id: int, limit: int = 6):
    return await pool.fetch(
        "SELECT * FROM payments WHERE user_id = $1 ORDER BY created_at DESC, id DESC LIMIT $2",
        user_id, limit,
    )


async def replacements_since_purchase(user_id: int) -> int:
    """Replacement links (free or paid) issued since the user's latest plan purchase."""
    return await pool.fetchval(
        """
        SELECT COUNT(*) FROM invite_links l
        WHERE l.user_id = $1 AND l.kind IN ('replacement', 'paid')
          AND l.created_at > COALESCE(
                (SELECT MAX(created_at) FROM payments
                 WHERE user_id = $1 AND kind IN ('plan','rebuy') AND status = 'paid'),
                'epoch'::timestamptz)
        """,
        user_id,
    )


# ================= invite links =================
async def save_link(user_id, invite_link, kind, expires_at) -> None:
    await pool.execute(
        "INSERT INTO invite_links (user_id, invite_link, kind, expires_at) VALUES ($1, $2, $3, $4)",
        user_id, invite_link, kind, expires_at,
    )


async def active_link(user_id: int):
    return await pool.fetchrow(
        """SELECT * FROM invite_links
           WHERE user_id = $1 AND used_by IS NULL AND expires_at > now()
           ORDER BY created_at DESC LIMIT 1""",
        user_id,
    )


async def active_links_for(user_id: int):
    return await pool.fetch(
        "SELECT invite_link FROM invite_links WHERE user_id = $1 AND used_by IS NULL AND expires_at > now()",
        user_id,
    )


async def mark_link_used(invite_link: str, joined_user_id: int):
    return await pool.fetchrow(
        """UPDATE invite_links SET used_by = $2, used_at = now()
           WHERE invite_link = $1 AND used_by IS NULL RETURNING *""",
        invite_link, joined_user_id,
    )


async def link_stats(user_id: int):
    r = await pool.fetchrow(
        "SELECT COUNT(*) AS total, COUNT(used_by) AS used FROM invite_links WHERE user_id = $1", user_id
    )
    return dict(r)


# ================= stats =================
async def stats_overview() -> dict:
    users = await pool.fetchrow(
        f"""
        SELECT
          COUNT(*) AS total,
          COUNT(*) FILTER (WHERE joined_at >= {IST_TODAY}) AS today,
          COUNT(*) FILTER (WHERE joined_at >= now() - interval '7 days') AS week,
          COUNT(*) FILTER (WHERE last_seen >= now() - interval '7 days') AS active7,
          COUNT(*) FILTER (WHERE is_blocked) AS blocked,
          COUNT(*) FILTER (WHERE NOT ever_joined AND EXISTS
              (SELECT 1 FROM owned_plans o WHERE o.user_id = users.telegram_id)) AS never_joined
        FROM users
        """
    )
    pay = await pool.fetchrow(
        f"""
        SELECT
          COALESCE(SUM(amount_stars) FILTER (WHERE status='paid'), 0) AS revenue,
          COALESCE(SUM(amount_stars) FILTER (WHERE status='paid' AND kind='plan'), 0)  AS plan_rev,
          COUNT(*) FILTER (WHERE status='paid' AND kind='plan')  AS plan_n,
          COALESCE(SUM(amount_stars) FILTER (WHERE status='paid' AND kind='rebuy'), 0) AS rebuy_rev,
          COUNT(*) FILTER (WHERE status='paid' AND kind='rebuy') AS rebuy_n,
          COALESCE(SUM(amount_stars) FILTER (WHERE status='paid' AND kind='link'), 0)  AS link_rev,
          COUNT(*) FILTER (WHERE status='paid' AND kind='link')  AS link_n,
          COUNT(DISTINCT user_id) FILTER (WHERE status='paid' AND kind='link') AS link_buyers,
          COALESCE(SUM(amount_stars) FILTER (WHERE status='refunded'), 0) AS refunded,
          COUNT(*) FILTER (WHERE status='refunded') AS refunded_n,
          COALESCE(SUM(amount_stars) FILTER (WHERE status='paid' AND created_at >= {IST_TODAY}), 0) AS today_rev,
          COALESCE(SUM(amount_stars) FILTER (WHERE status='paid' AND created_at >= now() - interval '7 days'), 0) AS week_rev,
          COALESCE(SUM(amount_stars) FILTER (WHERE status='paid' AND created_at >= now() - interval '30 days'), 0) AS month_rev,
          COUNT(*) FILTER (WHERE status='proof') AS awaiting_n
        FROM payments
        """
    )
    paid_users = await pool.fetchval("SELECT COUNT(DISTINCT user_id) FROM owned_plans")
    out = dict(users)
    out.update(dict(pay))
    out["paid_users"] = paid_users
    return out


async def daily_stats(days: int = 14):
    return await pool.fetch(
        """
        SELECT d::date AS day,
          (SELECT COUNT(*) FROM users
             WHERE (joined_at AT TIME ZONE 'Asia/Kolkata')::date = d::date) AS new_users,
          (SELECT COUNT(*) FROM payments
             WHERE status='paid' AND kind IN ('plan','rebuy')
               AND (created_at AT TIME ZONE 'Asia/Kolkata')::date = d::date) AS sales,
          (SELECT COALESCE(SUM(amount_stars), 0) FROM payments
             WHERE status='paid'
               AND (created_at AT TIME ZONE 'Asia/Kolkata')::date = d::date) AS stars
        FROM generate_series(
               (now() AT TIME ZONE 'Asia/Kolkata')::date - ($1::int - 1),
               (now() AT TIME ZONE 'Asia/Kolkata')::date,
               interval '1 day') d
        ORDER BY day DESC
        """,
        days,
    )


# ================= reminders =================
async def list_reminders():
    return await pool.fetch("SELECT * FROM reminders ORDER BY kind, delay_minutes, id")


async def get_reminder(rid: int):
    return await pool.fetchrow("SELECT * FROM reminders WHERE id = $1", rid)


async def add_reminder(kind: str, delay: int, text: str) -> int:
    return await pool.fetchval(
        "INSERT INTO reminders (kind, delay_minutes, text) VALUES ($1,$2,$3) RETURNING id", kind, delay, text
    )


async def update_reminder(rid: int, field: str, value) -> None:
    assert field in ("delay_minutes", "text", "active")
    await pool.execute(f"UPDATE reminders SET {field} = $2 WHERE id = $1", rid, value)


async def delete_reminder(rid: int) -> None:
    await pool.execute("DELETE FROM reminders WHERE id = $1", rid)


async def log_reminder(user_id: int, reminder_id: int, ref_id: int = 0) -> None:
    await pool.execute(
        "INSERT INTO reminder_log (user_id, reminder_id, ref_id) VALUES ($1,$2,$3) ON CONFLICT DO NOTHING",
        user_id, reminder_id, ref_id,
    )


async def due_unpaid(reminder_id: int, delay: int, limit: int = 40):
    """Started the bot, never bought anything, delay passed, not reminded yet (48h grace window).
    Unapproved orders (pending/proof/rejected/expired) do not count as a purchase."""
    return await pool.fetch(
        """
        SELECT u.telegram_id AS user_id, u.first_name FROM users u
        WHERE NOT u.is_blocked
          AND NOT EXISTS (SELECT 1 FROM payments p
                          WHERE p.user_id = u.telegram_id AND p.kind IN ('plan','rebuy')
                            AND p.status IN ('paid','refunded','proof'))
          AND u.joined_at + make_interval(mins => $2::int) <= now()
          AND u.joined_at + make_interval(mins => $2::int) > now() - interval '2 days'
          AND NOT EXISTS (SELECT 1 FROM reminder_log l
                          WHERE l.user_id = u.telegram_id AND l.reminder_id = $1 AND l.ref_id = 0)
        LIMIT $3
        """,
        reminder_id, delay, limit,
    )


async def due_unjoined(reminder_id: int, delay: int, limit: int = 40):
    """Paid, never joined the channel, delay since payment passed."""
    return await pool.fetch(
        """
        SELECT u.telegram_id AS user_id, u.first_name
        FROM users u
        JOIN (SELECT user_id, MAX(created_at) AS paid_at FROM owned_plans GROUP BY user_id) o
          ON o.user_id = u.telegram_id
        WHERE NOT u.is_blocked AND NOT u.ever_joined
          AND o.paid_at + make_interval(mins => $2::int) <= now()
          AND o.paid_at + make_interval(mins => $2::int) > now() - interval '2 days'
          AND NOT EXISTS (SELECT 1 FROM reminder_log l
                          WHERE l.user_id = u.telegram_id AND l.reminder_id = $1 AND l.ref_id = 0)
        LIMIT $3
        """,
        reminder_id, delay, limit,
    )


async def due_expiring(reminder_id: int, minutes_before: int, limit: int = 40):
    """Unused links that will expire within `minutes_before` minutes."""
    return await pool.fetch(
        """
        SELECT l.id AS link_id, l.user_id, l.invite_link, l.expires_at, u.first_name
        FROM invite_links l JOIN users u ON u.telegram_id = l.user_id
        WHERE l.used_by IS NULL AND l.expires_at > now()
          AND l.expires_at <= now() + make_interval(mins => $2::int)
          AND NOT u.is_blocked AND NOT u.ever_joined
          AND NOT EXISTS (SELECT 1 FROM reminder_log g
                          WHERE g.user_id = l.user_id AND g.reminder_id = $1 AND g.ref_id = l.id)
        LIMIT $3
        """,
        reminder_id, minutes_before, limit,
    )


async def reminder_performance():
    return await pool.fetch(
        """
        SELECT r.id, r.kind, r.delay_minutes, COUNT(l.id) AS sent,
               COALESCE(SUM(CASE WHEN EXISTS (
                   SELECT 1 FROM payments p
                   WHERE p.user_id = l.user_id AND p.status = 'paid'
                     AND p.kind IN ('plan','rebuy') AND p.created_at > l.sent_at)
                 THEN 1 ELSE 0 END), 0) AS paid_after
        FROM reminders r LEFT JOIN reminder_log l ON l.reminder_id = r.id
        GROUP BY r.id ORDER BY r.kind, r.delay_minutes, r.id
        """
    )

async def proofs_needing_owner_nudge(minutes: int):
    return await pool.fetch(
        """
        SELECT p.*, u.first_name, u.last_name, u.username
        FROM payments p JOIN users u ON u.telegram_id = p.user_id
        WHERE p.status = 'proof' AND p.owner_nudged_at IS NULL
          AND p.submitted_at <= now() - make_interval(mins => $1::int)
        ORDER BY p.submitted_at LIMIT 20
        """,
        minutes,
    )


async def mark_owner_nudged(ids) -> None:
    await pool.execute("UPDATE payments SET owner_nudged_at = now() WHERE id = ANY($1::int[])", list(ids))


async def proofs_needing_user_nudge(minutes: int):
    return await pool.fetch(
        """
        SELECT * FROM payments
        WHERE status = 'proof' AND user_nudged_at IS NULL
          AND submitted_at <= now() - make_interval(mins => $1::int)
        ORDER BY submitted_at LIMIT 20
        """,
        minutes,
    )


async def mark_user_nudged(payment_id: int) -> None:
    await pool.execute("UPDATE payments SET user_nudged_at = now() WHERE id = $1", payment_id)

# ================= broadcast =================
async def audience_ids(audience: str):
    base = "SELECT u.telegram_id FROM users u WHERE NOT u.is_blocked"
    owned = "EXISTS (SELECT 1 FROM owned_plans o WHERE o.user_id = u.telegram_id)"
    if audience == "paid":
        q = f"{base} AND {owned}"
    elif audience == "unpaid":
        q = f"{base} AND NOT {owned}"
    else:
        q = base
    return [r["telegram_id"] for r in await pool.fetch(q)]


async def save_broadcast(audience, total, sent, failed, blocked, preview) -> None:
    await pool.execute(
        "INSERT INTO broadcasts (audience,total,sent,failed,blocked,preview) VALUES ($1,$2,$3,$4,$5,$6)",
        audience, total, sent, failed, blocked, preview[:120],
    )


async def recent_broadcasts(limit: int = 5):
    return await pool.fetch("SELECT * FROM broadcasts ORDER BY id DESC LIMIT $1", limit)


# ================= exports =================
async def export_payments(since):
    return await pool.fetch(
        """
        SELECT p.id, p.created_at, p.user_id, u.username, u.first_name, p.plan_id,
               p.kind, p.amount_stars, p.status, p.charge_id, p.utr
        FROM payments p JOIN users u ON u.telegram_id = p.user_id
        WHERE ($1::timestamptz IS NULL OR p.created_at >= $1)
          AND p.status NOT IN ('pending', 'expired')
        ORDER BY p.created_at DESC
        """,	
        since,
    )


async def export_users():
    return await pool.fetch(
        """
        SELECT u.telegram_id, u.username, u.first_name, u.last_name, u.joined_at, u.last_seen,
               u.is_blocked, u.ever_joined,
               (SELECT COUNT(*) FROM owned_plans o WHERE o.user_id = u.telegram_id) AS plans_owned
        FROM users u ORDER BY u.joined_at DESC
        """
    )