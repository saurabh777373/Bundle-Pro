import asyncio
import logging

from aiogram import Router, F, Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import db
from config import settings
from util import esc, fmt_dt, kb, show

log = logging.getLogger(__name__)
router = Router(name="broadcast")
router.message.filter(F.chat.type == "private", F.from_user.id == settings.owner_id)
router.callback_query.filter(F.from_user.id == settings.owner_id)

AUDIENCES = {"all": "Everyone", "paid": "Paid users", "unpaid": "Not paid yet"}
_tasks: set = set()      # keeps running broadcasts from being garbage-collected


class BC(StatesGroup):
    content = State()


def buy_markup(plan_id):
    return kb([[("💳 Buy now", "pay:" + str(plan_id))]]) if plan_id else None


# ---------- step 1: audience ----------
async def begin(target, plan_id=None):
    """Entry point. plan_id preselects the Buy button (used by 'Announce offer')."""
    preset = str(plan_id) if plan_id else "x"
    rows = []
    for key, label in AUDIENCES.items():
        n = len(await db.audience_ids(key))
        rows.append([(label + " (" + str(n) + ")", "a:bca:" + key + ":" + preset)])
    rows.append([("🏠 Menu", "a:menu")])
    lines = ["<b>📢 Broadcast</b>", "Who should receive it? (Users who blocked the bot are skipped.)"]
    recent = await db.recent_broadcasts(3)
    if recent:
        lines += ["", "<b>Recent</b>"]
        for b in recent:
            lines.append(fmt_dt(b["created_at"]) + " - " + AUDIENCES.get(b["audience"], b["audience"]) +
                         ": sent " + str(b["sent"]) + "/" + str(b["total"]) +
                         ", blocked " + str(b["blocked"]) + ", failed " + str(b["failed"]))
    await show(target, "\n".join(lines), kb(rows))


@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message, state: FSMContext):
    await state.clear()
    await begin(message)


@router.callback_query(F.data == "a:bc")
async def cb_broadcast(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await begin(call)


# ---------- step 2: Buy button ----------
@router.callback_query(F.data.startswith("a:bca:"))
async def cb_audience(call: CallbackQuery, state: FSMContext):
    _, _, audience, preset = call.data.split(":")
    await state.update_data(audience=audience)
    if preset != "x":
        await state.update_data(plan_id=int(preset))
        await ask_content(call, state)
        return
    plans = await db.active_plans()
    rows = [[("Buy button: " + p["name"], "a:bcp:" + str(p["id"]))] for p in plans]
    rows.append([("No button", "a:bcp:0")])
    await show(call, "Add a <b>Buy</b> button to the message?", kb(rows))


@router.callback_query(F.data.startswith("a:bcp:"))
async def cb_plan_button(call: CallbackQuery, state: FSMContext):
    await state.update_data(plan_id=int(call.data.split(":")[2]) or None)
    await ask_content(call, state)


# ---------- step 3: content ----------
async def ask_content(call: CallbackQuery, state: FSMContext):
    await state.set_state(BC.content)
    await call.message.answer(
        "Now send the message to broadcast:\n"
        "• a <b>photo with a caption</b>, or\n• plain <b>text</b>.\n\n(/cancel to stop)"
    )
    await call.answer()


@router.message(BC.content, F.photo | (F.text & ~F.text.startswith("/")))
async def got_content(message: Message, state: FSMContext, bot: Bot):
    photo = message.photo[-1].file_id if message.photo else None
    text = message.html_text or ""
    if photo and len(text) > 1000:
        await message.answer("Photo captions are limited to about 1000 characters. Please shorten it and resend.")
        return
    if not photo and not text.strip():
        await message.answer("Please send some text or a photo.")
        return
    d = await state.get_data()
    await state.update_data(photo=photo, text=text)
    ids = await db.audience_ids(d["audience"])
    markup = buy_markup(d.get("plan_id"))

    await message.answer("👇 <b>Preview</b>")
    try:
        if photo:
            await bot.send_photo(message.chat.id, photo, caption=text or None, reply_markup=markup)
        else:
            await bot.send_message(message.chat.id, text, reply_markup=markup)
    except Exception as e:
        await message.answer("Telegram rejected this message: " + esc(e) + "\nPlease send it again.")
        return
    await message.answer(
        "Send this to <b>" + str(len(ids)) + "</b> users (" + AUDIENCES[d["audience"]] + ")?",
        reply_markup=kb([[("✅ Send now", "a:bcgo"), ("❌ Cancel", "a:bcx")]]),
    )


@router.callback_query(F.data == "a:bcx")
async def cb_cancel(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await show(call, "Broadcast cancelled.", kb([[("🏠 Menu", "a:menu")]]))


# ---------- step 4: send ----------
@router.callback_query(F.data == "a:bcgo")
async def cb_go(call: CallbackQuery, state: FSMContext, bot: Bot):
    d = await state.get_data()
    if "text" not in d:
        await call.answer("Nothing to send. Start again.", show_alert=True)
        return
    await state.clear()
    ids = await db.audience_ids(d["audience"])
    await show(call, "📤 Sending to " + str(len(ids)) + " users... I'll message you the report when it's done.")
    task = asyncio.create_task(run_broadcast(bot, ids, d))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def send_one(bot: Bot, uid: int, d: dict) -> str:
    markup = buy_markup(d.get("plan_id"))
    for attempt in range(2):
        try:
            if d.get("photo"):
                await bot.send_photo(uid, d["photo"], caption=d.get("text") or None, reply_markup=markup)
            else:
                await bot.send_message(uid, d["text"], reply_markup=markup)
            return "sent"
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            await db.set_blocked(uid, True)
            return "blocked"
        except Exception as e:
            log.warning("Broadcast to %s failed: %s", uid, e)
            return "failed"
    return "failed"


async def run_broadcast(bot: Bot, ids: list, d: dict) -> None:
    counts = {"sent": 0, "blocked": 0, "failed": 0}
    for uid in ids:
        counts[await send_one(bot, uid, d)] += 1
        await asyncio.sleep(0.05)          # ~20 messages/second, under Telegram's limit
    await db.save_broadcast(d["audience"], len(ids), counts["sent"], counts["failed"], counts["blocked"], d.get("text") or "[photo]")
    try:
        await bot.send_message(
            settings.owner_id,
            "📢 <b>Broadcast finished</b>\nAudience: " + AUDIENCES[d["audience"]] + " (" + str(len(ids)) + ")\n"
            "✅ Delivered: " + str(counts["sent"]) + "\n🚫 Blocked the bot: " + str(counts["blocked"]) +
            "\n❌ Failed: " + str(counts["failed"]),
        )
    except Exception:
        pass
