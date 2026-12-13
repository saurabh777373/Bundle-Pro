import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot

import db
from config import settings
from util import esc, fmt_dt, kb

log = logging.getLogger(__name__)

# Used until you change it with /setbackup in the bot.
DEFAULT_BACKUP_LINK = "https://t.me/+D0Cha7-9F2IzMjgx"


async def is_member(bot: Bot, user_id: int) -> bool:
    """Asks Telegram whether the user is really in the channel right now."""
    try:
        m = await bot.get_chat_member(settings.channel_id, user_id)
    except Exception:
        return False
    if m.status in ("member", "administrator", "creator"):
        return True
    if m.status == "restricted":
        return bool(getattr(m, "is_member", False))
    return False


async def access_state(bot: Bot, user_id: int) -> str:
    """
    none   - no active plan
    member - has a plan and is in the channel now
    never  - has a plan, has not joined yet
    left   - has a plan, joined before, but is not in the channel now (must buy again)
    """
    if not await db.owned_plans_list(user_id):
        return "none"
    if await is_member(bot, user_id):
        await db.mark_joined(user_id)
        return "member"
    u = await db.get_user(user_id)
    return "left" if (u and u["ever_joined"]) else "never"


async def create_link(bot: Bot, user_id: int, kind: str):
    hours = int(await db.get_setting("link_expiry_hours", "24"))
    expires = datetime.now(timezone.utc) + timedelta(hours=hours)
    link = await bot.create_chat_invite_link(
        chat_id=settings.channel_id,
        name=("user " + str(user_id))[:32],
        expire_date=expires,
        member_limit=1,                      # single use
    )
    await db.save_link(user_id, link.invite_link, kind, expires)
    return link.invite_link, expires


def link_text(expires, extra: str = "") -> str:
    text = (
        "🔗 <b>Your private access link</b>\n\n"
        "Tap the button below to join the channel.\n\n"
        "⚠️ <b>Important - please read</b>\n"
        "• This link works <b>only once</b>. The moment you join, it expires.\n"
        "• It also expires on <b>" + fmt_dt(expires) + " IST</b>.\n"
        "• Don't share it, and open it only on the Telegram account you want to join with.\n"
        "• Replacement links are limited: the first replacement is free, further ones are paid."
    )
    if extra:
        text += "\n\n" + extra
    return text


async def send_link(bot: Bot, user_id: int, kind: str, reuse: bool = False, extra: str = "") -> None:
    """Creates (or re-sends a still-valid) link and messages it to the user."""
    row = await db.active_link(user_id) if reuse else None
    if row:
        url, expires = row["invite_link"], row["expires_at"]
    else:
        url, expires = await create_link(bot, user_id, kind)
    await bot.send_message(
        user_id, link_text(expires, extra), reply_markup=kb([[("✅ Join the channel", url)]])
    )


async def send_purchase_message(bot: Bot, user_id: int, plan_name: str, amount_text: str,
                                rebuy: bool = False) -> None:
    """The 'Payment approved' message: private link + backup link + two Join buttons."""
    url, expires = await create_link(bot, user_id, "initial")
    backup = (await db.get_setting("backup_link", DEFAULT_BACKUP_LINK)).strip()

    title = "Welcome back! Payment approved — thank you!" if rebuy else "Payment approved — thank you!"
    text = (
        "✅ <b>" + title + "</b>\n\n"
        "📦 Plan: <b>" + esc(plan_name) + "</b>\n"
        "💰 Paid: <b>" + amount_text + "</b>\n"
        "📅 Valid till: <b>Lifetime — no expiry</b>\n\n"
        "🔗 <b>Your private link</b>\n" + url + "\n"
    )
    buttons = [[("🔐 Join Private Channel", url)]]
    if backup:
        text += "\n📎 <b>Backup link</b>\n" + backup + "\n"
        buttons.append([("📎 Join Backup Channel", backup)])
    text += (
        "\n⚠️ This link works for <b>ONE person only</b> — please don't share it.\n"
        "⏰ The private link expires on <b>" + fmt_dt(expires) + " IST</b>, so join soon."
    )
    await bot.send_message(user_id, text, reply_markup=kb(buttons))


async def remove_access(bot: Bot, user_id: int) -> bool:
    """Revoke the user's open links and remove them from the channel (without a permanent ban)."""
    for row in await db.active_links_for(user_id):
        try:
            await bot.revoke_chat_invite_link(settings.channel_id, row["invite_link"])
        except Exception:
            pass
    try:
        await bot.ban_chat_member(settings.channel_id, user_id)
        await bot.unban_chat_member(settings.channel_id, user_id, only_if_banned=True)
        return True
    except Exception as e:
        log.warning("Could not remove %s from channel: %s", user_id, e)
        return False