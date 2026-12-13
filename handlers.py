import logging
import re
from datetime import datetime, timezone

import asyncpg
from aiogram import Router, F, Bot
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery, ChatMemberUpdated

import db
import links
import shop
from config import settings
from util import esc, fmt_dt, kb

log = logging.getLogger(__name__)
router = Router(name="user")
router.message.filter(F.chat.type == "private")

UTR_RE = re.compile(r"\b(\d{12})\b")
OWNER = settings.owner_id
_awaiting_welcome_photo = False      # True after the owner sends /setwelcome with no text


async def link_price() -> int:
    return int(await db.get_setting("link_price_stars", "49"))


async def free_allowance() -> int:
    return int(await db.get_setting("free_links_per_user", "1"))


async def expiry_minutes() -> int:
    return int(await db.get_setting("order_expiry_minutes", "1440"))


def support_kb():
    if settings.support_username:
        return kb([[("📞 Contact", "https://t.me/" + settings.support_username.lstrip("@"))]])
    return None


async def notify_owner(bot: Bot, text: str) -> None:
    try:
        await bot.send_message(settings.owner_id, text)
    except Exception:
        pass


def is_owner(user_id: int) -> bool:
    return user_id == settings.owner_id


# ================= welcome =================
async def send_welcome(bot: Bot, chat_id: int, user) -> None:
    name = esc(user.first_name or "there")
    owned = {r["plan_id"] for r in await db.owned_plans_list(user.id)}
    views = await shop.plan_views()
    available = [v for v in views if v["plan"]["id"] not in owned]

    if owned and not available:
        await bot.send_message(chat_id, "👋 Welcome back, " + name + "!\n\nYou already have your plan. Send /myplan for details.")
        return
    if not views:
        await bot.send_message(chat_id, "Hi " + name + "! No plans are available right now. Please check back soon.")
        return

    caption = (await db.get_setting("welcome_caption", db.DEFAULT_WELCOME)).replace("{name}", name)
    offers = [shop.offer_line(v) for v in available if v["offer"]]
    if offers:
        caption += "\n\n" + "\n".join(offers)
    markup = shop.pay_keyboard(available)

    image = await db.get_setting("welcome_image", "")
    if image:
        try:
            if len(caption) <= 1024:
                await bot.send_photo(chat_id, image, caption=caption, reply_markup=markup)
            else:                       # caption too long for a photo: photo first, text + button below
                await bot.send_photo(chat_id, image)
                await bot.send_message(chat_id, caption, reply_markup=markup)
            return
        except Exception:
            log.exception("Welcome image failed, falling back to text")
    await bot.send_message(chat_id, caption, reply_markup=markup)


@router.message(Command("start"))
async def cmd_start(message: Message, bot: Bot):
    await db.upsert_user(message.from_user)
    await send_welcome(bot, message.chat.id, message.from_user)


@router.callback_query(F.data == "plans")
async def cb_plans_back(call: CallbackQuery, bot: Bot):
    await db.upsert_user(call.from_user)
    await call.answer()
    await send_welcome(bot, call.from_user.id, call.from_user)


# ---- owner: welcome image / caption / backup link (no code needed) ----
@router.message(Command("setwelcome"), F.from_user.id == OWNER)
async def set_welcome_cmd(message: Message):
    global _awaiting_welcome_photo
    cap = re.sub(r"^/setwelcome(@\w+)?\s*", "", message.html_text or "").strip()
    if cap:
        await db.set_setting("welcome_caption", cap)
        await message.answer("✅ Welcome caption updated. Send /start to preview.")
        return
    _awaiting_welcome_photo = True
    await message.answer(
        "📸 Now send the welcome <b>photo</b> (as a normal photo, not a file).\n"
        "If you add a caption to it, that caption becomes the welcome text.\n"
        "Use {name} for the user's first name."
    )


@router.message(F.photo, F.from_user.id == OWNER)
async def owner_photo(message: Message):
    global _awaiting_welcome_photo
    log.info("Owner photo received, caption=%r", message.caption)
    cap_raw = message.caption or ""
    if not cap_raw.startswith("/setwelcome") and not _awaiting_welcome_photo:
        return                                           # not setting a welcome image
    cap = re.sub(r"^/setwelcome(@\w+)?\s*", "", message.html_text or "").strip()
    if len(cap) > 1000:
        await message.answer("❌ Caption is too long. Please keep it under about 1000 characters.")
        return
    await db.set_setting("welcome_image", message.photo[-1].file_id)
    _awaiting_welcome_photo = False
    if cap:
        await db.set_setting("welcome_caption", cap)
    await message.answer(
        "✅ Welcome image saved" + (" with the new caption." if cap else ". Caption unchanged.") +
        "\nSend /start to preview."
    )


@router.message(Command("delwelcome"), F.from_user.id == OWNER)
async def del_welcome(message: Message):
    await db.set_setting("welcome_image", "")
    await message.answer("✅ Welcome image removed. /start will show text only.")


@router.message(Command("setbackup"), F.from_user.id == OWNER)
async def set_backup(message: Message, command: CommandObject):
    arg = (command.args or "").strip()
    current = (await db.get_setting("backup_link", links.DEFAULT_BACKUP_LINK)).strip()
    if not arg:
        await message.answer(
            "<b>Backup channel link</b>\nCurrent: " + (esc(current) if current else "none (hidden)") +
            "\n\nChange: <code>/setbackup https://t.me/+xxxx</code>\nHide it: <code>/setbackup off</code>"
        )
        return
    if arg.lower() == "off":
        await db.set_setting("backup_link", "")
        await message.answer("✅ Backup link removed from purchase messages.")
        return
    if not arg.startswith("https://t.me/"):
        await message.answer("❌ The link must start with https://t.me/")
        return
    await db.set_setting("backup_link", arg)
    await message.answer("✅ Backup link updated.")


# ================= basic commands =================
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
    order = await db.open_order(uid)
    review_line = ""
    if order and order["status"] == "proof":
        review_line = ("⏳ <b>Payment under review</b> - order <code>" + order["charge_id"] + "</code> (" +
                       shop.inr(order["amount_stars"]) + "). You'll be notified once it's approved.\n\n")

    if not owned:
        views = await shop.plan_views()
        await message.answer(
            review_line + "You don't have an active plan yet.\nTap below to get lifetime access.",
            reply_markup=shop.pay_keyboard(views) if views else None,
        )
        return

    state = await links.access_state(bot, uid)
    lines = [review_line + "<b>Your plan</b>"]
    for o in owned:
        lines.append(
            "• " + esc(o["plan_name"]) + " - ✅ <b>Lifetime, Active</b>\n"
            "  Purchased: " + fmt_dt(o["created_at"]) + " IST (" + shop.inr(o["amount_stars"]) + ")"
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
        lines.append("To get back in, buy the plan again (" + shop.inr(price) + ").")
        buttons.append([("💳 Buy again - " + shop.inr(price), "rebuy:" + str(owned[0]["plan_id"]))])

    if state in ("member", "never"):
        used = await db.replacements_since_purchase(uid)
        left = max(0, await free_allowance() - used)
        lp = await link_price()
        if left > 0:
            lines.append("Free replacement links left: <b>" + str(left) + "</b>")
        else:
            lines.append("Your next new link costs <b>" + shop.inr(lp) + "</b>")
    await message.answer("\n".join(lines), reply_markup=kb(buttons))


@router.message(Command("help"))
async def cmd_help(message: Message):
    await db.upsert_user(message.from_user)
    contact = ("📞 For any query, contact admin @" + settings.support_username.lstrip("@")
               if settings.support_username else "📞 Use the Contact button below for any query.")
    text = (
        "💳 <b>How to pay with UPI</b>\n\n"
        "1️⃣ Tap <b>Pay</b>. You'll get a UPI QR code. 📲\n\n"
        "2️⃣ Scan it with GPay, PhonePe, Paytm or any UPI app, and pay the exact amount shown. ✅\n"
        "   (On one phone? Take a screenshot of the QR, open your UPI app and scan from the gallery, "
        "or pay to the UPI ID shown.)\n\n"
        "3️⃣ Tap <b>“I have made the payment”</b> and send the <b>payment screenshot</b> "
        "(or the 12-digit <b>UTR</b> number). 🧾\n\n"
        "4️⃣ We verify it, and your private access link arrives here in the chat. 🔗\n\n"
        "🔗 <b>About links</b>\n"
        "• Each link works <b>once</b> and expires, so don't share it.\n"
        "• A new replacement link costs ₹49. Contact support if you need help.\n"
        "• If you leave the channel, you must buy the plan again.\n\n"
        + contact
    )
    await message.answer(text, reply_markup=support_kb())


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


# ================= buying (UPI) =================
async def start_order(bot: Bot, uid: int, kind: str, plan_id: int, price: int, offer_id: int, title: str):
    """Create (or reuse) a UPI order and send the QR."""
    await db.expire_stale_orders()
    cur = await db.open_order(uid)
    if cur and cur["status"] == "proof":
        await bot.send_message(
            uid,
            "⏳ Your payment for order <code>" + cur["charge_id"] + "</code> is already under review.\n"
            "You'll get your access as soon as it's approved.",
            reply_markup=support_kb(),
        )
        return
    if cur and (cur["kind"], cur["plan_id"], cur["amount_stars"]) == (kind, plan_id, price):
        order = cur                                   # same order, just show the QR again
    else:
        if cur:
            await db.expire_order(cur["id"])
        order = await db.create_order(uid, plan_id, kind, price, offer_id, await expiry_minutes())
    await shop.send_order_qr(bot, uid, order, title)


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
    await call.answer()
    await start_order(bot, uid, "plan", plan_id, price, offer["id"] if offer else 0, plan["name"])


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
    await call.answer()
    await start_order(bot, uid, "rebuy", plan_id, price, offer["id"] if offer else 0, plan["name"])


@router.callback_query(F.data.startswith("paid:"))
async def cb_paid(call: CallbackQuery):
    """User tapped 'I have made the payment'."""
    pid = int(call.data.split(":")[1])
    p = await db.get_payment(pid)
    if not p or p["user_id"] != call.from_user.id:
        await call.answer("Order not found.", show_alert=True)
        return
    await call.answer()
    st = p["status"]
    if st == "paid":
        await call.message.answer("✅ This order is already approved. Send /myplan to see your plan.")
    elif st == "proof":
        await call.message.answer(
            "⏳ We already have your proof for order <code>" + p["charge_id"] + "</code> and are verifying it.\n"
            "You can send another screenshot or the UTR if you want to add more details.",
            reply_markup=support_kb(),
        )
    elif st == "pending" and p["expires_at"] > datetime.now(timezone.utc):
        await call.message.answer(
            "📸 Please send your <b>payment screenshot</b> here now.\n"
            "You can also type the 12-digit <b>UTR / transaction ID</b>.\n\n"
            "Order: <code>" + p["charge_id"] + "</code> - " + shop.inr(p["amount_stars"])
        )
    else:
        await call.message.answer(
            "This order is closed or has expired.\n"
            "• To pay again, tap Pay in /start.\n"
            "• If you already paid, contact support with your screenshot.",
            reply_markup=support_kb(),
        )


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
            "To rejoin, buy the plan again: <b>" + shop.inr(price) + "</b>",
            reply_markup=kb([[("💳 Buy again - " + shop.inr(price), "rebuy:" + str(owned[0]["plan_id"]))]]),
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
            note = ("ℹ️ This was your free replacement link. Any further new link costs <b>" +
                    shop.inr(lp) + "</b>.")
            await links.send_link(bot, uid, "replacement", extra=note)
        else:
            lp = await link_price()
            rows = [[("💳 Pay " + shop.inr(lp) + " for a new link", "buylink")]]
            if settings.support_username:
                rows.append([("📞 Contact support", "https://t.me/" + settings.support_username.lstrip("@"))])
            await call.message.answer(
                "🔗 A new single-use access link costs <b>" + shop.inr(lp) + "</b>.\n\n"
                "Tap below to pay, or contact support if you need help.",
                reply_markup=kb(rows),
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
    await call.answer()
    await start_order(bot, uid, "link", owned[0]["plan_id"], await link_price(), 0, "New access link")


# ================= payment proof (user side) =================
async def submit_proof(message: Message, bot: Bot, utr: str | None, file_id: str | None):
    user = message.from_user
    await db.upsert_user(user)
    order = await db.open_order(user.id)
    if not order:
        await message.answer(
            "I couldn't find an active order for you (it may have expired).\n"
            "• To pay, tap Pay in /start.\n"
            "• If you already paid, contact support with your screenshot and UTR.",
            reply_markup=support_kb(),
        )
        return

    if utr and await db.utr_taken(utr, order["id"]):
        await message.answer(
            "⚠️ This UTR was already used for another order. Please check it and send the correct one, "
            "or contact support.",
            reply_markup=support_kb(),
        )
        await notify_owner(
            bot, "🚨 Duplicate UTR <code>" + utr + "</code> sent by " + esc(user.full_name) +
            " (<code>" + str(user.id) + "</code>) for order <code>" + order["charge_id"] + "</code>.",
        )
        return

    try:
        row = await db.set_proof(order["id"], utr, file_id)
    except asyncpg.UniqueViolationError:
        await message.answer("⚠️ This UTR was already used for another order. Please contact support.",
                             reply_markup=support_kb())
        return
    if not row:
        await message.answer("This order is no longer open. Tap Pay in /start to create a new one.")
        return

    first = order["status"] == "pending"
    tip = ""
    if file_id and not row["utr"]:
        tip = "\n💡 Sending the 12-digit UTR as well helps us approve faster."
    elif utr and not row["proof_file_id"]:
        tip = "\n💡 You can also send the payment screenshot."
    await message.answer(
        ("✅ <b>Payment proof received!</b>" if first else "✅ <b>Updated.</b>") +
        "\nOrder <code>" + row["charge_id"] + "</code> - " + shop.inr(row["amount_stars"]) +
        "\nWe're verifying it now. Your access link will arrive here once approved." + tip
    )
    await send_owner_review(bot, row, user)


def review_kb(payment_id: int):
    return kb([[("✅ Approve", "upi_ok:" + str(payment_id)), ("❌ Reject", "upi_no:" + str(payment_id))]])


async def send_owner_review(bot: Bot, row, user):
    labels = {"plan": "New plan payment", "rebuy": "Re-purchase", "link": "New link payment"}
    uname = "@" + user.username if user.username else "no username"
    text = (
        "🧾 <b>" + labels.get(row["kind"], row["kind"]) + " - needs review</b>\n"
        "Order: <code>" + row["charge_id"] + "</code> (#" + str(row["id"]) + ")\n"
        "User: " + esc(user.full_name) + " (" + uname + ", <code>" + str(user.id) + "</code>)\n"
        "Amount: <b>" + shop.inr(row["amount_stars"]) + "</b>\n"
        "UTR: " + ("<code>" + row["utr"] + "</code>" if row["utr"] else "not given") + "\n\n"
        "Check your UPI app / bank for this payment, then decide."
    )
    try:
        if row["proof_file_id"]:
            await bot.send_photo(settings.owner_id, row["proof_file_id"], caption=text,
                                 reply_markup=review_kb(row["id"]))
        else:
            await bot.send_message(settings.owner_id, text, reply_markup=review_kb(row["id"]))
    except Exception:
        log.exception("Could not alert owner about payment %s", row["id"])


@router.message(F.photo, F.from_user.id != OWNER)
async def on_proof_photo(message: Message, bot: Bot):
    m = UTR_RE.search(message.caption or "")
    await submit_proof(message, bot, m.group(1) if m else None, message.photo[-1].file_id)


@router.message(F.document, F.from_user.id != OWNER)
async def on_proof_document(message: Message):
    await message.answer(
        "Please send the screenshot as a normal <b>photo</b> (not as a file), "
        "or type the 12-digit UTR number."
    )


@router.message(F.text.regexp(r"^\s*\d{12}\s*$"), F.from_user.id != OWNER)
async def on_proof_utr(message: Message, bot: Bot):
    await submit_proof(message, bot, message.text.strip(), None)


# ================= payment decision (owner side) =================
async def _mark_alert(call: CallbackQuery, note: str):
    try:
        base = call.message.html_text or ""
        if call.message.photo:
            await call.message.edit_caption(caption=base + "\n\n" + note, reply_markup=None)
        else:
            await call.message.edit_text(base + "\n\n" + note, reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data.startswith("upi_ok:"))
async def cb_approve(call: CallbackQuery, bot: Bot):
    if not is_owner(call.from_user.id):
        await call.answer("Not allowed.", show_alert=True)
        return
    pid = int(call.data.split(":")[1])
    row = await db.approve_payment(pid)
    if not row:
        await call.answer("Already handled.", show_alert=True)
        return
    await call.answer("Approved ✅")
    await _mark_alert(call, "✅ <b>Approved</b>")
    await finalize_payment(bot, row)


@router.callback_query(F.data.startswith("upi_no:"))
async def cb_reject(call: CallbackQuery, bot: Bot):
    if not is_owner(call.from_user.id):
        await call.answer("Not allowed.", show_alert=True)
        return
    pid = int(call.data.split(":")[1])
    row = await db.reject_payment(pid)
    if not row:
        await call.answer("Already handled.", show_alert=True)
        return
    await call.answer("Rejected")
    await _mark_alert(call, "❌ <b>Rejected</b>")
    try:
        await bot.send_message(
            row["user_id"],
            "❌ <b>We couldn't verify your payment</b> (order <code>" + row["charge_id"] + "</code>).\n\n"
            "If you did pay, please contact support with your screenshot and UTR.\n"
            "To try again, tap Pay in /start.",
            reply_markup=support_kb(),
        )
    except Exception:
        pass


async def finalize_payment(bot: Bot, row):
    """Runs once, right after the owner approves an order."""
    uid, kind = row["user_id"], row["kind"]
    amount = shop.inr(row["amount_stars"])
    if row["offer_id"]:
        await db.use_offer(row["offer_id"])
    if kind in ("plan", "rebuy"):
        await db.reset_channel_state(uid)

    try:
        if kind == "link":
            await bot.send_message(
                uid, "✅ <b>Payment approved!</b>\n\nReceipt #" + str(row["id"]) + " - " + amount
            )
            await links.send_link(bot, uid, "paid")
        else:
            plan = await db.get_plan(row["plan_id"])
            await links.send_purchase_message(
                bot, uid, plan["name"] if plan else "Lifetime Access", amount, rebuy=(kind == "rebuy")
            )
    except Exception as e:
        log.exception("Could not create/send invite link for %s", uid)
        try:
            await bot.send_message(
                uid,
                "✅ Your payment is approved, but we could not send your link automatically. "
                "Our team has been alerted. Please send /help and contact support.",
            )
        except Exception:
            pass
        await notify_owner(
            bot,
            "⚠️ Link creation/sending FAILED for user <code>" + str(uid) + "</code> after payment #" +
            str(row["id"]) + ".\nError: " + esc(e) + "\nCheck the bot is a channel admin with 'Invite users', "
            "then run /sendlink " + str(uid),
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