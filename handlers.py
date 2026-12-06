import html
import logging
from datetime import timezone, timedelta

from aiogram import Router, F, Bot
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    Message, CallbackQuery, ChatMemberUpdated, PreCheckoutQuery, LabeledPrice,
    InlineKeyboardMarkup, InlineKeyboardButton,
)
from config import settings
import db
import links

log = logging.getLogger(__name__)
router = Router()
router.message.filter(F.chat.type == "private")

OWNER = F.from_user.id == settings.owner_id
IST = timezone(timedelta(hours=5, minutes=30))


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


def fmt_date(dt) -> str:
    return dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


# ---------------- user commands ----------------
@router.message(Command("start"))
async def cmd_start(message: Message):
    await db.upsert_user(message.from_user)
    name = html.escape(message.from_user.first_name or "there")

    paid = await db.current_plan_payment(message.from_user.id)
    if paid:
        await message.answer(
            f"👋 Welcome back, {name}!\n\nYou already have <b>{html.escape(paid['plan_name'])}</b>. "
            "Send /myplan to see your details."
        )
        return

    plans = await db.active_plans()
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
async def cmd_myplan(message: Message, bot: Bot):
    await db.upsert_user(message.from_user)
    paid = await db.current_plan_payment(message.from_user.id)
    if paid:
        joined = await links.is_member(bot, message.from_user.id)
        kb = None
        if not joined:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🔗 Get my access link", callback_data="getlink")
            ]])
        await message.answer(
            "<b>Your plan</b>\n"
            f"Plan: {html.escape(paid['plan_name'])}\n"
            "Status: ✅ <b>Lifetime, Active</b>\n"
            f"Purchased: {fmt_date(paid['created_at'])}\n"
            f"Paid: {paid['amount_stars']} ⭐\n"
            f"Channel: {'✅ Joined' if joined else '⏳ Not joined yet'}",
            reply_markup=kb,
        )
        return
    plans = await db.active_plans()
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


# ---------------- payments ----------------
@router.callback_query(F.data.startswith("pay:"))
async def cb_pay(call: CallbackQuery, bot: Bot):
    await db.upsert_user(call.from_user)
    plan = await db.get_plan(int(call.data.split(":")[1]))
    if not plan or not plan["active"]:
        await call.answer("This plan is no longer available.", show_alert=True)
        return
    if await db.current_plan_payment(call.from_user.id):
        await call.answer("You already have this plan. Send /myplan to see it.", show_alert=True)
        return

    await bot.send_invoice(
        chat_id=call.from_user.id,
        title=plan["name"],
        description=(plan["description"] or plan["name"])[:255],
        payload=f"plan:{plan['id']}",
        currency="XTR",                    # Telegram Stars
        prices=[LabeledPrice(label=plan["name"], amount=plan["price_stars"])],
        provider_token="",                 # always empty for Stars
    )
    await call.answer()


@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    """Telegram asks us to approve the payment before charging. Must answer fast."""
    try:
        kind, plan_id = q.invoice_payload.split(":")
        plan = await db.get_plan(int(plan_id))
    except Exception:
        await q.answer(ok=False, error_message="Invalid order. Please start again with /start.")
        return

    if kind != "plan" or not plan or not plan["active"]:
        await q.answer(ok=False, error_message="This plan is no longer available.")
    elif q.total_amount != plan["price_stars"]:
        await q.answer(ok=False, error_message="The price changed. Please tap Pay again.")
    elif await db.current_plan_payment(q.from_user.id):
        await q.answer(ok=False, error_message="You already have this plan.")
    else:
        await q.answer(ok=True)


@router.message(F.successful_payment)
async def on_paid(message: Message, bot: Bot):
    sp = message.successful_payment
    user = message.from_user
    await db.upsert_user(user)
    plan_id = int(sp.invoice_payload.split(":")[1])

    payment_id = await db.record_payment(
        user.id, plan_id, "plan", sp.total_amount, sp.telegram_payment_charge_id
    )
    if payment_id is None:   # duplicate delivery, already saved
        return

    await message.answer(
        "✅ <b>Payment successful!</b>\n\n"
        f"Receipt #{payment_id} - {sp.total_amount} ⭐\n"
        "Send /myplan any time to see your plan."
    )

    try:
        await links.send_link(bot, user.id, "initial")
    except Exception as e:
        log.exception("Could not create invite link for %s", user.id)
        await message.answer(
            "We received your payment, but could not create your link automatically. "
            "Our team has been alerted. Please send /help and contact support."
        )
        try:
            await bot.send_message(
                settings.owner_id,
                f"⚠️ Link creation FAILED for user <code>{user.id}</code> after payment #{payment_id}.\n"
                f"Error: {html.escape(str(e))}\n"
                "Check the bot is a channel admin with 'Invite users' permission, "
                f"then run /sendlink {user.id}",
            )
        except Exception:
            pass
        return

    try:
        uname = f"@{user.username}" if user.username else "no username"
        await bot.send_message(
            settings.owner_id,
            f"💰 New payment #{payment_id}\n{html.escape(user.full_name)} ({uname}, <code>{user.id}</code>)\n"
            f"{sp.total_amount} ⭐",
        )
    except Exception:
        pass


@router.callback_query(F.data == "getlink")
async def cb_getlink(call: CallbackQuery, bot: Bot):
    uid = call.from_user.id
    if not await db.current_plan_payment(uid):
        await call.answer("You need to buy the plan first.", show_alert=True)
        return
    if await links.is_member(bot, uid):
        await call.answer("You're already a member of the channel.", show_alert=True)
        return
    await call.answer()
    try:
        # Stage 4 adds the free / paid replacement rules. For now: re-send a valid link, or make a new one.
        await links.send_link(bot, uid, "replacement", reuse=True)
    except Exception as e:
        log.exception("Link creation failed for %s", uid)
        await call.message.answer("Sorry, we couldn't create your link right now. Please contact support via /help.")
        try:
            await bot.send_message(settings.owner_id, f"⚠️ Link creation failed for <code>{uid}</code>: {html.escape(str(e))}")
        except Exception:
            pass


# ---------------- owner ----------------
@router.message(Command("admin"), OWNER)
async def cmd_admin(message: Message, bot: Bot):
    s = await db.basic_stats()
    try:
        me = await bot.get_me()
        cm = await bot.get_chat_member(settings.channel_id, me.id)
        ok = cm.status == "administrator" and getattr(cm, "can_invite_users", False)
        chan = "✅ admin, can invite" if ok else f"❌ status: {cm.status} (needs admin with 'Invite users')"
    except Exception as e:
        chan = f"❌ cannot access channel ({html.escape(str(e))})"
    lines = [
        "<b>Owner panel</b>",
        f"Total users: <b>{s['total']}</b>  (new today: {s['today']})",
        f"Paid users: <b>{s['paid_users']}</b>",
        f"Revenue: <b>{s['revenue']} ⭐</b>",
        f"Blocked the bot: {s['blocked']}",
        f"Channel ID in use: <code>{settings.channel_id}</code>",
        f"Bot channel access: {chan}",
        "",
        "<b>Last 5 payments</b>",
    ]
    recent = await db.recent_payments(5)
    if not recent:
        lines.append("None yet.")
    for p in recent:
        who = f"@{p['username']}" if p["username"] else html.escape(p["first_name"] or str(p["telegram_id"]))
        lines.append(f"#{p['id']} - {who} - {p['amount_stars']} ⭐ - {p['status']} - {fmt_date(p['created_at'])}")
    lines += ["", "Testing tools:", "/setprice &lt;plan_id&gt; &lt;stars&gt;", "/refund &lt;payment_id&gt;", "/sendlink &lt;user_id&gt;"]
    await message.answer("\n".join(lines))


@router.message(Command("setprice"), OWNER)
async def cmd_setprice(message: Message, command: CommandObject):
    try:
        plan_id, price = (int(x) for x in command.args.split())
        assert price > 0
    except Exception:
        await message.answer("Usage: /setprice &lt;plan_id&gt; &lt;stars&gt;\nExample: /setprice 1 150")
        return
    ok = await db.set_plan_price(plan_id, price)
    await message.answer(f"Plan {plan_id} price set to {price} ⭐." if ok else "Plan not found.")


@router.message(Command("refund"), OWNER)
async def cmd_refund(message: Message, command: CommandObject, bot: Bot):
    try:
        payment_id = int(command.args)
    except Exception:
        await message.answer("Usage: /refund &lt;payment_id&gt;  (ids are in /admin)")
        return
    p = await db.get_payment(payment_id)
    if not p:
        await message.answer("Payment not found.")
        return
    if p["status"] != "paid":
        await message.answer("That payment is already refunded.")
        return
    try:
        await bot.refund_star_payment(user_id=p["user_id"], telegram_payment_charge_id=p["charge_id"])
    except Exception as e:
        await message.answer(f"Telegram refused the refund: {html.escape(str(e))}")
        return
    await db.mark_refunded(payment_id)
    await message.answer(f"✅ Payment #{payment_id} refunded ({p['amount_stars']} ⭐ returned to the user).")


@router.message(Command("sendlink"), OWNER)
async def cmd_sendlink(message: Message, command: CommandObject, bot: Bot):
    try:
        uid = int(command.args)
    except Exception:
        await message.answer("Usage: /sendlink &lt;user_id&gt;  (sends a free link)")
        return
    if not await db.user_exists(uid):
        await message.answer("That user has never started the bot.")
        return
    try:
        await links.send_link(bot, uid, "manual")
    except Exception as e:
        await message.answer(f"Could not send: {html.escape(str(e))}")
        return
    await message.answer(f"✅ Free link sent to <code>{uid}</code>.")


@router.chat_member(F.chat.id == settings.channel_id)
async def on_channel_member(event: ChatMemberUpdated, bot: Bot):
    """Fires when someone joins the channel. Marks which of our links was used."""
    if event.new_chat_member.status != "member" or not event.invite_link:
        return
    joiner = event.new_chat_member.user
    row = await db.mark_link_used(event.invite_link.invite_link, joiner.id)
    if row and row["user_id"] != joiner.id:
        try:
            await bot.send_message(
                settings.owner_id,
                f"⚠️ A link made for <code>{row['user_id']}</code> was used by "
                f"{html.escape(joiner.full_name)} (<code>{joiner.id}</code>). The link may have been shared.",
            )
        except Exception:
            pass


@router.my_chat_member()
async def on_block_change(event: ChatMemberUpdated):
    if event.chat.type != "private":
        return
    status = event.new_chat_member.status
    if status in ("kicked", "left"):
        await db.set_blocked(event.from_user.id, True)
    elif status == "member":
        await db.set_blocked(event.from_user.id, False)