from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

import db
from config import settings

IST = timezone(timedelta(hours=5, minutes=30))


def _fmt(dt) -> str:
    return dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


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


async def create_link(bot: Bot, user_id: int, kind: str):
    hours = int(await db.get_setting("link_expiry_hours", "24"))
    expires = datetime.now(timezone.utc) + timedelta(hours=hours)
    link = await bot.create_chat_invite_link(
        chat_id=settings.channel_id,
        name=f"user {user_id}"[:32],
        expire_date=expires,
        member_limit=1,                      # single use
    )
    await db.save_link(user_id, link.invite_link, kind, expires)
    return link.invite_link, expires


def link_text(expires) -> str:
    return (
        "🔗 <b>Your private access link</b>\n\n"
        "Tap the button below to join the channel.\n\n"
        "⚠️ <b>Important - please read</b>\n"
        "• This link works <b>only once</b>. The moment you join, it expires.\n"
        f"• It also expires on <b>{_fmt(expires)}</b>.\n"
        "• Don't share it, and open it only on the Telegram account you want to join with.\n"
        "• Replacement links are limited, so keep this one safe."
    )


def link_keyboard(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Join the channel", url=url)
    ]])


async def send_link(bot: Bot, user_id: int, kind: str, reuse: bool = False) -> None:
    """Creates (or re-sends a still-valid) link and messages it to the user."""
    row = await db.active_link(user_id) if reuse else None
    if row:
        url, expires = row["invite_link"], row["expires_at"]
    else:
        url, expires = await create_link(bot, user_id, kind)
    await bot.send_message(user_id, link_text(expires), reply_markup=link_keyboard(url))