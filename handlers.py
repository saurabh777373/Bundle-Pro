import html
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import (
    Message, CallbackQuery, ChatMemberUpdated,
    InlineKeyboardMarkup, InlineKeyboardButton,
)
from config import settings
import db

router = Router()
router.message.filter(F.chat.type == "private")

OWNER = F.from_user.id == settings.owner_id


def plan_card(plan) -> str:
    return (
        f"<b>{html.escape(plan['name'])}</b>\n"
        f"{html.escape(plan['description'])}\n"
        f"Price: <b>{plan['price_stars']} ⭐ Stars</b>"
    )


def pay_keyboard(plans) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text=f"💳 Pay {p['price_stars']} ⭐ - {p['name']}",
            callback_data=f"pay:{p['id']}",
        )]
        for p in plans
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("start"))
async def cmd_start(message: Message):
    await db.upsert_user(message.from_user)
    plans = await db.active_plans()
    name = html.escape(message.from_user.first_name or "there")
    if not plans:
        await message.answer(f"Hi {name}! No plans are available right now. Please check back soon.")
        return
    text = f"👋 Welcome, {name}!\n\nHere is what you get:\n\n" + "\n\n".join(plan_card(p) for p in plans)
    text += "\n\nTap <b>Pay</b> below to get started. Need help? Send /help."
    await message.answer(text, reply_markup=pay_keyboard(plans))


@router.message(Command("plans"))
async def cmd_plans(message: Message):
    await db.upsert_user(message.from_user)
    plans = await db.active_plans()
    if not plans:
        await message.answer("No plans are available right now.")
        return
    await message.answer("\n\n".join(plan_card(p) for p in plans), reply_markup=pay_keyboard(plans))


@router.message(Command("myplan"))
async def cmd_myplan(message: Message):
    await db.upsert_user(message.from_user)
    plans = await db.active_plans()
    # Stage 3 will show real purchase details here.
    await message.answer(
        "You don't have an active plan yet.\nTap below to get lifetime access.",
        reply_markup=pay_keyboard(plans) if plans else None,
    )


@router.message(Command("help"))
async def cmd_help(message: Message):
    await db.upsert_user(message.from_user)
    text = (
        "<b>How to pay with Telegram Stars</b>\n"
        "1. Tap <b>Pay</b>. Telegram shows the payment screen.\n"
        "2. If you don't have enough Stars, tap <b>Buy Stars</b> and choose an amount.\n"
        "3. Complete the purchase with a payment method shown on your screen.\n"
        "4. Tap <b>Pay</b> again to spend your Stars.\n"
        "5. Your private access link arrives here in the chat.\n\n"
        "⚠️ <b>Your access link works only once</b> and expires after a limited time. "
        "Don't share it."
    )
    kb = None
    if settings.support_username:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="💬 Contact support", url=f"https://t.me/{settings.support_username}")
        ]])
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("pay:"))
async def cb_pay(call: CallbackQuery):
    # Stage 2 replaces this with the real Stars invoice.
    await call.answer("Payments will be switched on in the next stage.", show_alert=True)


@router.message(Command("admin"), OWNER)
async def cmd_admin(message: Message):
    s = await db.basic_stats()
    await message.answer(
        "<b>Owner panel (Stage 1)</b>\n"
        f"Total users: <b>{s['total']}</b>\n"
        f"New today: <b>{s['today']}</b>\n"
        f"Blocked the bot: <b>{s['blocked']}</b>\n\n"
        f"Channel ID in use: <code>{settings.channel_id}</code>"
    )


@router.my_chat_member()
async def on_block_change(event: ChatMemberUpdated):
    if event.chat.type != "private":
        return
    status = event.new_chat_member.status
    if status in ("kicked", "left"):
        await db.set_blocked(event.from_user.id, True)
    elif status == "member":
        await db.set_blocked(event.from_user.id, False)
