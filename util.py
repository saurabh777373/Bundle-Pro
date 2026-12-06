import html
import re
from datetime import datetime, timedelta, timezone

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

IST = timezone(timedelta(hours=5, minutes=30))


def esc(x) -> str:
    return html.escape("" if x is None else str(x))


def fmt_dt(dt) -> str:
    if dt is None:
        return "-"
    return dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p")


def user_label(u) -> str:
    """Short readable name for a user/payment row."""
    username = u.get("username")
    if username:
        return "@" + username
    name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x)
    return name or str(u.get("telegram_id") or u.get("user_id") or "?")


_DUR = re.compile(r"^\s*(\d+)\s*(m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)?\s*$", re.I)


def parse_duration(text):
    """'30m', '2h', '1d', '90' (minutes) -> minutes, or None."""
    m = _DUR.match(text or "")
    if not m:
        return None
    n = int(m.group(1))
    unit = (m.group(2) or "m").lower()
    if unit.startswith("d"):
        n *= 1440
    elif unit.startswith("h"):
        n *= 60
    return n if n > 0 else None


def fmt_minutes(m: int) -> str:
    if m % 1440 == 0:
        return str(m // 1440) + "d"
    if m % 60 == 0:
        return str(m // 60) + "h"
    return str(m) + "m"


def since_for(period: str):
    now = datetime.now(IST)
    if period == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        return now - timedelta(days=7)
    if period == "month":
        return now - timedelta(days=30)
    return None


def kb(rows) -> InlineKeyboardMarkup:
    """rows = [[(text, callback_data_or_url), ...], ...]"""
    out = []
    for row in rows:
        out.append([
            InlineKeyboardButton(text=t, url=d) if d.startswith("http")
            else InlineKeyboardButton(text=t, callback_data=d)
            for t, d in row
        ])
    return InlineKeyboardMarkup(inline_keyboard=out)


async def show(target, text, markup=None):
    """Edit the message when a button was tapped, otherwise send a new one."""
    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as e:
            if "not modified" not in str(e).lower():
                await target.message.answer(text, reply_markup=markup)
        try:
            await target.answer()
        except Exception:
            pass
    else:
        await target.answer(text, reply_markup=markup)
