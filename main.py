import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeChat

import db
from config import settings
from handlers import router

USER_COMMANDS = [
    BotCommand(command="start", description="Start the bot"),
    BotCommand(command="myplan", description="View your plan"),
    BotCommand(command="plans", description="See available plans"),
    BotCommand(command="help", description="How to pay and get support"),
]
OWNER_COMMANDS = USER_COMMANDS + [
    BotCommand(command="admin", description="Owner panel"),
    BotCommand(command="setprice", description="Set a plan price (Stars)"),
    BotCommand(command="refund", description="Refund a payment"),
    BotCommand(command="sendlink", description="Send a free access link"),
]


async def set_commands(bot: Bot) -> None:
    await bot.set_my_commands(USER_COMMANDS)
    try:
        await bot.set_my_commands(OWNER_COMMANDS, scope=BotCommandScopeChat(chat_id=settings.owner_id))
    except Exception as e:  # owner must press /start in the bot once
        logging.warning("Could not set owner commands yet: %s", e)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    await db.init()
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    await bot.delete_webhook()
    await set_commands(bot)
    me = await bot.get_me()
    logging.info("Bot online as @%s", me.username)
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())