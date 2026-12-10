import logging

from aiogram import Router, F, Bot
from aiogram.filters import Command
from aiogram.types import (
    Message, CallbackQuery, ChatMemberUpdated, PreCheckoutQuery,
)

import db
import links
import shop
from config import settings
from util import esc, fmt_dt, kb

log = logging.getLogger(__name__)
router = Router(name="user")
router.message.filter(F.chat.type == "private")


async def link_price() -> int:
    return int(await db.get_setting("link_price_stars", "30"))


async def free_allowance() -> int:
    return int(await db.get_setting("free_links_per_user", "1"))


def support_kb():
    if settings.support_username:
        return kb([[("💬 Contact support", "https://t.me/" + settings.support_username)]])
    return None


# ================= basic commands =================
@router.message(Command("start"))
async def cmd_start(message: Message):
    await db.upsert_user(message.from_user)
    name = esc(message.from_user.first_name or "there")
    owned = {r["plan_id"] for r in await db.owned_plans_list(message.from_user.id)}
    views = await shop.plan_views()
    available = [v for v in views if v["plan"]["id"] not in owned]
    
    if owned and not available:
        await message.answer("👋 Welcome back, " + name + "!\n\nYou already have your plan. Send /myplan for details.")
        return
    if not views:
        await message.answer("Hi " + name + "! No plans are available right now. Please check back soon.")
        return

    cards = [await shop.plan_card(v) for v in available]
    text = (
        "👋 Welcome, " + name + "!\n"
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
        "• ♾️ Lifetime Membership\n\n"
        + "\n\n".join(cards)
    )
    text += "\n\nTap <b>Pay</b> below to get started. Need help? Send /help."
    await message.answer(text, reply_markup=shop.pay_keyboard(available))


@router.message(Command("plans"))
async def cmd_plans(message: Message):
    await db.upsert_user(message.from_user)
    owned = {r["plan_id"] for r in await db.owned_plans_list(message.from_user.id)}
    views = await shop.plan_views()
    if not views:
        await message.answer("No plans are available right now.")
        return
    cards = []
    for v in views:
        card = await shop.plan_card(v)
        if v["plan"]["id"] in owned:
            card += "\n✅ <i>You own this plan</i>"
        cards.append(card)
    await message.answer("\n\n".join(cards), reply_markup=shop.pay_keyboard(views, skip_ids=owned))


@router.message(Command("myplan"))
async def cmd_myplan(message: Message, bot: Bot):
    uid = message.from_user.id
    await db.upsert_user(message.from_user)
    owned = await db.owned_plans_list(uid)
    if not owned:
        views = await shop.plan_views()
        await message.answer(
            "You don't have an active plan yet.\nTap below to get lifetime access.",
            reply_markup=shop.pay_keyboard(views) if views else None,
        )
        return

    state = await links.access_state(bot, uid)
    lines = ["<b>Your plan</b>"]
    for o in owned:
        lines.append(
            "• " + esc(o["plan_name"]) + " - ✅ <b>Lifetime, Active</b>\n"
            "  Purchased: " + fmt_dt(o["created_at"]) + " IST (" + str(o["amount_stars"]) + " ⭐)"
        )

    buttons = []
    if state == "member":
        lines.append("\nChannel: ✅ Joined")
        buttons.append([("🔗 Get a new link", "getlink")])
    elif state == "never":
        lines.append("\nChannel: ⏳ Not joined yet")
        buttons.append([("🔗 Get my access link", "getlink")])
    else:  # left
        plan, price, _ = await shop.price_for(owned[0]["plan_id"])
        lines.append("\nChannel: ❌ You have left the channel.")
        lines.append("To get back in, buy the plan again (" + str(price) + " ⭐ " + await shop.approx_inr(price) + ").")
        buttons.append([("💳 Buy again - " + str(price) + " ⭐", "rebuy:" + str(owned[0]["plan_id"]))])

    if state in ("member", "never"):
        used = await db.replacements_since_purchase(uid)
        left = max(0, await free_allowance() - used)
        lp = await link_price()
        if left > 0:
            lines.append("Free replacement links left: <b>" + str(left) + "</b>")
        else:
            lines.append("Your next new link costs <b>" + str(lp) + " ⭐</b> " + await shop.approx_inr(lp))
    await message.answer("\n".join(lines), reply_markup=kb(buttons))


@router.message(Command("help"))
async def cmd_help(message: Message):
    await db.upsert_user(message.from_user)
    hours = await db.get_setting("link_expiry_hours", "24")
    lp = await link_price()
    text = (
        "<b>How to pay with Telegram Stars</b>\n"
        "1. Tap <b>Pay</b>. Telegram shows the payment screen.\n"
        "2. If you don't have enough Stars, tap <b>Buy Stars</b> and choose an amount.\n"
        "3. Complete the purchase with a payment method shown on your screen.\n"
        "4. Tap <b>Pay</b> again to spend your Stars.\n"
        "5. Your private access link arrives here in the chat.\n"
        "💡 Buying Stars works best in the Telegram app on your phone.\n\n"
        "<b>Paying with UPI</b>\n"
        "Telegram decides which payment methods appear. If <b>UPI</b> is shown in the list, select it, "
        "finish the payment in your UPI app, return to Telegram, and tap <b>Pay</b> again once your Stars "
        "are added. If you don't see UPI, choose another option shown on your screen.\n\n"
        "<b>About your access link</b>\n"
        "• It works <b>only once</b>: when you join, it expires.\n"
        "• It also expires after <b>" + hours + " hours</b>.\n"
        "• Lost it or it expired? Send /myplan and tap the link button. Your first replacement is free; "
        "after that a new link costs <b>" + str(lp) + " ⭐</b> " + await shop.approx_inr(lp) + ".\n"
        "• If you have left the channel, you need to buy the plan again.\n\n"
        "Need a person? Use the button below."
    )
    await message.answer(text, reply_markup=support_kb())


# ================= buying =================

@router.message(Command("contact"))
async def cmd_contact(message: Message):
    await db.upsert_user(message.from_user)
    markup = support_kb()
    if not markup:
        await message.answer("Support is not available right now. Please try again later.")
        return
    await message.answer(
        "Need help with payment, links or access?\nTap the button below to message support 👇",
        reply_markup=markup,
    )

def parse_payload(payload: str):
    parts = payload.split(":")
    parts += ["0"] * (3 - len(parts))
    return parts[0], int(parts[1]), int(parts[2])


@router.callback_query(F.data.startswith("pay:"))
async def cb_pay(call: CallbackQuery, bot: Bot):
    uid = call.from_user.id
    await db.upsert_user(call.from_user)
    plan_id = int(call.data.split(":")[1])
    plan, price, offer = await shop.price_for(plan_id)
    if not plan or not plan["active"]:
        await call.answer("This plan is no longer available.", show_alert=True)
        return
    if await db.current_plan_payment(uid, plan_id):
        await call.answer("You already have this plan. Send /myplan to see it.", show_alert=True)
        return
    await shop.send_invoice(bot, uid, plan["name"], plan["description"],
                            "plan:" + str(plan_id) + ":" + str(offer["id"] if offer else 0), price)
    await call.answer()


@router.callback_query(F.data.startswith("rebuy:"))
async def cb_rebuy(call: CallbackQuery, bot: Bot):
    uid = call.from_user.id
    plan_id = int(call.data.split(":")[1])
    if not await db.current_plan_payment(uid, plan_id):
        await call.answer("Plan not found on your account.", show_alert=True)
        return
    state = await links.access_state(bot, uid)
    if state != "left":
        await call.answer("You can only buy again after leaving the channel. Send /myplan.", show_alert=True)
        return
    plan, price, offer = await shop.price_for(plan_id)
    await shop.send_invoice(bot, uid, plan["name"], plan["description"],
                            "rebuy:" + str(plan_id) + ":" + str(offer["id"] if offer else 0), price)
    await call.answer()


@router.callback_query(F.data == "getlink")
async def cb_getlink(call: CallbackQuery, bot: Bot):
    uid = call.from_user.id
    state = await links.access_state(bot, uid)
    if state == "none":
        await call.answer("You need to buy a plan first.", show_alert=True)
        return
    if state == "left":
        await call.answer()
        owned = await db.owned_plans_list(uid)
        plan, price, _ = await shop.price_for(owned[0]["plan_id"])
        await call.message.answer(
            "You have left the channel, so we can't re-issue a link.\n"
            "To rejoin, buy the plan again: <b>" + str(price) + " ⭐</b> " + await shop.approx_inr(price),
            reply_markup=kb([[("💳 Buy again - " + str(price) + " ⭐", "rebuy:" + str(owned[0]["plan_id"]))]]),
        )
        return

    await call.answer()
    try:
        if await db.active_link(uid):                      # a valid link already exists: just re-send it
            await links.send_link(bot, uid, "replacement", reuse=True)
            return
        used = await db.replacements_since_purchase(uid)
        if used < await free_allowance():
            lp = await link_price()
            note = ("ℹ️ This was your free replacement link. Any further new link costs <b>" + str(lp) +
                    " ⭐</b> " + await shop.approx_inr(lp) + ".")
            await links.send_link(bot, uid, "replacement", extra=note)
        else:
            lp = await link_price()
            await call.message.answer(
                "You've used your free replacement link.\n"
                "A new single-use link costs <b>" + str(lp) + " ⭐</b> " + await shop.approx_inr(lp) + ".",
                reply_markup=kb([[("💳 Pay " + str(lp) + " ⭐ for a new link", "buylink")]]),
            )
    except Exception as e:
        log.exception("Link creation failed for %s", uid)
        await call.message.answer("Sorry, we couldn't create your link right now. Please contact support via /help.")
        await notify_owner(bot, "⚠️ Link creation failed for <code>" + str(uid) + "</code>: " + esc(e))


@router.callback_query(F.data == "buylink")
async def cb_buylink(call: CallbackQuery, bot: Bot):
    uid = call.from_user.id
    state = await links.access_state(bot, uid)
    if state == "none":
        await call.answer("You need to buy a plan first.", show_alert=True)
        return
    if state == "left":
        await call.answer("You have left the channel, please buy the plan again via /myplan.", show_alert=True)
        return
    owned = await db.owned_plans_list(uid)
    await shop.send_invoice(bot, uid, "New access link", "One new single-use channel link.",
                            "link:" + str(owned[0]["plan_id"]) + ":0", await link_price())
    await call.answer()


@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery, bot: Bot):
    """Telegram asks us to approve the payment before charging. Must answer fast."""
    uid = q.from_user.id
    try:
        kind, plan_id, offer_id = parse_payload(q.invoice_payload)
        plan, price, offer = await shop.price_for(plan_id)
    except Exception:
        await q.answer(ok=False, error_message="Invalid order. Please start again with /start.")
        return
    if not plan:
        await q.answer(ok=False, error_message="This plan is no longer available.")
        return

    if kind in ("plan", "rebuy"):
        if not plan["active"] and kind == "plan":
            await q.answer(ok=False, error_message="This plan is no longer available.")
        elif (offer["id"] if offer else 0) != offer_id or q.total_amount != price:
            await q.answer(ok=False, error_message="The price changed. Please tap Pay again.")
        elif kind == "plan" and await db.current_plan_payment(uid, plan_id):
            await q.answer(ok=False, error_message="You already have this plan.")
        elif kind == "rebuy" and await links.access_state(bot, uid) != "left":
            await q.answer(ok=False, error_message="You can only buy again after leaving the channel.")
        else:
            await q.answer(ok=True)
    elif kind == "link":
        state = await links.access_state(bot, uid)
        if state not in ("member", "never"):
            await q.answer(ok=False, error_message="A new link isn't available for your account right now.")
        elif q.total_amount != await link_price():
            await q.answer(ok=False, error_message="The price changed. Please tap Pay again.")
        else:
            await q.answer(ok=True)
    else:
        await q.answer(ok=False, error_message="Invalid order.")


async def notify_owner(bot: Bot, text: str) -> None:
    try:
        await bot.send_message(settings.owner_id, text)
    except Exception:
        pass


@router.message(F.successful_payment)
async def on_paid(message: Message, bot: Bot):
    sp = message.successful_payment
    user = message.from_user
    await db.upsert_user(user)
    kind, plan_id, offer_id = parse_payload(sp.invoice_payload)

    payment_id = await db.record_payment(
        user.id, plan_id, kind, sp.total_amount, sp.telegram_payment_charge_id
    )
    if payment_id is None:   # duplicate delivery, already saved
        return
    if offer_id:
        await db.use_offer(offer_id)
    if kind in ("plan", "rebuy"):
        await db.reset_channel_state(user.id)

    title = {"plan": "Payment successful!", "rebuy": "Welcome back! Payment successful!",
             "link": "Payment successful!"}.get(kind, "Payment successful!")
    await message.answer(
        "✅ <b>" + title + "</b>\n\nReceipt #" + str(payment_id) + " - " + str(sp.total_amount) + " ⭐\n"
        "Send /myplan any time to see your plan."
    )

    try:
        await links.send_link(bot, user.id, "paid" if kind == "link" else "initial")
    except Exception as e:
        log.exception("Could not create invite link for %s", user.id)
        await message.answer(
            "We received your payment, but could not create your link automatically. "
            "Our team has been alerted. Please send /help and contact support."
        )
        await notify_owner(
            bot,
            "⚠️ Link creation FAILED for user <code>" + str(user.id) + "</code> after payment #" + str(payment_id) +
            ".\nError: " + esc(e) + "\nCheck the bot is a channel admin with 'Invite users', "
            "then run /sendlink " + str(user.id),
        )
        return

    uname = "@" + user.username if user.username else "no username"
    labels = {"plan": "Plan sale", "rebuy": "Re-purchase", "link": "New link"}
    await notify_owner(
        bot,
        "💰 " + labels.get(kind, kind) + " #" + str(payment_id) + "\n" + esc(user.full_name) +
        " (" + uname + ", <code>" + str(user.id) + "</code>)\n" + str(sp.total_amount) + " ⭐",
    )


# ================= channel tracking =================
@router.chat_member(F.chat.id == settings.channel_id)
async def on_channel_member(event: ChatMemberUpdated, bot: Bot):
    """Fires when someone joins or leaves the channel."""
    user = event.new_chat_member.user
    status = event.new_chat_member.status
    if status in ("left", "kicked"):
        await db.mark_left(user.id)
        return
    if status != "member":
        return
    await db.mark_joined(user.id)
    if not event.invite_link:
        return
    row = await db.mark_link_used(event.invite_link.invite_link, user.id)
    if row and row["user_id"] != user.id:
        await notify_owner(
            bot,
            "⚠️ A link made for <code>" + str(row["user_id"]) + "</code> was used by " + esc(user.full_name) +
            " (<code>" + str(user.id) + "</code>). The link may have been shared.",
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
