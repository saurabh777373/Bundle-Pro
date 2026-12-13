import asyncio
import logging
import time

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeChat, ErrorEvent


import admin
import admin_manage
import broadcast
import db
import handlers
import scheduler
from config import settings
from util import esc

USER_COMMANDS = [
    BotCommand(command="start", description=" 🔥 Start "),
    BotCommand(command="contact", description="📞 Contact "),
    BotCommand(command="myplan", description=" 📦 My Plans"),
    BotCommand(command="plans", description=" 🎁Memberships"),
    BotCommand(command="help", description=" 📢How to get membership"),
]
OWNER_COMMANDS = USER_COMMANDS + [
    BotCommand(command="admin", description="👑 Owner panel"),
    BotCommand(command="pending", description="🧾 Payments waiting for approval"),
    BotCommand(command="stats", description="📊 Statistics"),
    BotCommand(command="payments", description="💳 Recent payments"),
    BotCommand(command="finduser", description="🔍 Find a user"),
    BotCommand(command="broadcast", description="📢 Send a broadcast"),
    BotCommand(command="offers", description="🎁 Manage offers"),
    BotCommand(command="manageplans", description="📦 Manage plans"),
    BotCommand(command="reminders", description="⏰ Edit reminders"),
    BotCommand(command="settings", description="⚙️ Settings"),
    BotCommand(command="setwelcome", description="🖼 Set welcome image / caption"),
    BotCommand(command="delwelcome", description="🗑 Remove welcome image"),
    BotCommand(command="setbackup", description="📎 Set backup channel link"),
    BotCommand(command="setprice", description="Set a plan price (₹)"),
    BotCommand(command="sendlink", description="Send a free access link"),
    BotCommand(command="refund", description="Mark a payment as refunded"),
    BotCommand(command="cancel", description="Cancel the current step"),
]


async def set_commands(bot: Bot) -> None:
    await bot.set_my_commands(USER_COMMANDS)
    try:
        await bot.set_my_commands(OWNER_COMMANDS, scope=BotCommandScopeChat(chat_id=settings.owner_id))
    except Exception as e:  # owner must press /start in the bot once
        logging.warning("Could not set owner commands yet: %s", e)


_last_alert = 0.0


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    await db.init()
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()

    # Owner routers first so their multi-step conversations take priority.
    dp.include_router(admin.router)
    dp.include_router(admin_manage.router)
    dp.include_router(broadcast.router)
    dp.include_router(handlers.router)

    @dp.error()
    async def on_error(event: ErrorEvent):
        """Tell the owner when something breaks (at most one alert per minute)."""
        global _last_alert
        logging.exception("Unhandled error", exc_info=event.exception)
        if time.time() - _last_alert > 60:
            _last_alert = time.time()
            try:
                await bot.send_message(
                    settings.owner_id,
                    "🚨 <b>Bot error</b>\n<code>" + esc(type(event.exception).__name__) + ": " +
                    esc(str(event.exception)[:300]) + "</code>",
                )
            except Exception:
                pass
        return True

    await bot.delete_webhook()
    await set_commands(bot)
    me = await bot.get_me()
    logging.info("Bot online as @%s", me.username)

    reminder_task = asyncio.create_task(scheduler.run_forever(bot))
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        reminder_task.cancel()


if __name__ == "__main__":
    asyncio.run(main())