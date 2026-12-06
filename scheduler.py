import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter

import db
import links
import shop
from util import esc, kb

log = logging.getLogger(__name__)
TICK_SECONDS = 60


def personalise(text: str, first_name) -> str:
    return text.replace("{name}", esc(first_name or "there"))


async def _send(bot: Bot, user_id: int, text: str, markup) -> bool:
    """Returns True if the reminder should be marked as handled."""
    try:
        await bot.send_message(user_id, text, reply_markup=markup)
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after + 1)
        return False                       # try again on the next tick
    except TelegramForbiddenError:
        await db.set_blocked(user_id, True)
    except Exception as e:
        log.warning("Reminder to %s failed: %s", user_id, e)
    await asyncio.sleep(0.05)
    return True


async def tick(bot: Bot) -> None:
    if await db.get_setting("reminders_enabled", "1") != "1":
        return
    reminders = [r for r in await db.list_reminders() if r["active"]]
    if not reminders:
        return
    views = await shop.plan_views()
    pay_kb = shop.pay_keyboard(views)
    link_kb = kb([[("🔗 Get my access link", "getlink")]])

    for r in reminders:
        rid, delay = r["id"], r["delay_minutes"]

        if r["kind"] == "unpaid":
            if not pay_kb:
                continue
            for u in await db.due_unpaid(rid, delay):
                if await _send(bot, u["user_id"], personalise(r["text"], u["first_name"]), pay_kb):
                    await db.log_reminder(u["user_id"], rid)

        elif r["kind"] == "unjoined":
            for u in await db.due_unjoined(rid, delay):
                if await links.is_member(bot, u["user_id"]):       # already joined: skip for good
                    await db.mark_joined(u["user_id"])
                    continue
                if await _send(bot, u["user_id"], personalise(r["text"], u["first_name"]), link_kb):
                    await db.log_reminder(u["user_id"], rid)

        elif r["kind"] == "expiring":
            for u in await db.due_expiring(rid, delay):
                if await links.is_member(bot, u["user_id"]):
                    await db.mark_joined(u["user_id"])
                    continue
                markup = kb([[("✅ Join the channel", u["invite_link"])]])
                if await _send(bot, u["user_id"], personalise(r["text"], u["first_name"]), markup):
                    await db.log_reminder(u["user_id"], rid, u["link_id"])


async def run_forever(bot: Bot) -> None:
    log.info("Reminder scheduler started")
    while True:
        try:
            await tick(bot)
        except Exception:
            log.exception("Scheduler tick failed")
        await asyncio.sleep(TICK_SECONDS)
