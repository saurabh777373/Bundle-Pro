import csv
import io
import logging

from aiogram import Router, F, Bot
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message

import db
import links
import shop
from config import settings
from util import esc, fmt_dt, kb, show, since_for, user_label

log = logging.getLogger(__name__)
router = Router(name="admin")
router.message.filter(F.chat.type == "private", F.from_user.id == settings.owner_id)
router.callback_query.filter(F.from_user.id == settings.owner_id)

PAGE = 8
PERIODS = [("today", "Today"), ("week", "7 days"), ("month", "30 days"), ("all", "All")]
STATUS_ICON = {"paid": "✅", "refunded": "↩️", "proof": "🕒", "pending": "⏳",
               "rejected": "❌", "expired": "⌛"}


class Find(StatesGroup):
    query = State()


class Msg(StatesGroup):
    text = State()


# ================= menu =================
def menu_kb(pending: int = 0):
    return kb([
        [("📊 Statistics", "a:stats"), ("💳 Payments", "a:pay:today:0")],
        [("🧾 Pending payments" + (" (" + str(pending) + ")" if pending else ""), "a:pend")],
        [("🔍 Find user", "a:find"), ("📢 Broadcast", "a:bc")],
        [("🎁 Offers", "a:offers"), ("📦 Plans", "a:plans")],
        [("⏰ Reminders", "a:rem"), ("⚙️ Settings", "a:set")],
    ])


async def show_menu(target, bot: Bot):
    try:
        me = await bot.get_me()
        cm = await bot.get_chat_member(settings.channel_id, me.id)
        ok = cm.status == "administrator" and getattr(cm, "can_invite_users", False)
        chan = "✅ admin, can invite" if ok else "❌ status: " + cm.status + " (needs admin with 'Invite users')"
    except Exception as e:
        chan = "❌ cannot access channel (" + esc(e) + ")"
    pending = len(await db.pending_payments(50))
    await show(target, "<b>👑 Owner panel</b>\nChannel <code>" + str(settings.channel_id) +
               "</code>: " + chan + "\n\nChoose a section:", menu_kb(pending))


@router.message(Command("admin"))
async def cmd_admin(message: Message, bot: Bot, state: FSMContext):
    await state.clear()
    await show_menu(message, bot)


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Cancelled. Send /admin to open the panel.")


@router.callback_query(F.data == "a:menu")
async def cb_menu(call: CallbackQuery, bot: Bot, state: FSMContext):
    await state.clear()
    await show_menu(call, bot)


# ================= statistics =================
async def stats_text() -> str:
    s = await db.stats_overview()
    money = shop.inr

    conv = (s["paid_users"] / s["total"] * 100) if s["total"] else 0
    lines = [
        "<b>📊 Statistics</b>",
        "",
        "<b>Users</b>",
        "Total: <b>" + str(s["total"]) + "</b>   New today: <b>" + str(s["today"]) + "</b>   Last 7 days: " + str(s["week"]),
        "Active (last 7 days): " + str(s["active7"]) + "   Blocked the bot: " + str(s["blocked"]),
        "Paid users: <b>" + str(s["paid_users"]) + "</b>   Conversion: <b>" + format(conv, ".1f") + "%</b>",
        "Paid but never joined: <b>" + str(s["never_joined"]) + "</b>",
        "",
        "<b>Revenue</b>",
        "Total: <b>" + money(s["revenue"]) + "</b>",
        "Today: " + money(s["today_rev"]),
        "Last 7 days: " + money(s["week_rev"]),
        "Last 30 days: " + money(s["month_rev"]),
        "",
        "Plan sales: " + str(s["plan_n"]) + " - " + money(s["plan_rev"]),
        "Re-purchases: " + str(s["rebuy_n"]) + " - " + money(s["rebuy_rev"]),
        "New links: " + str(s["link_n"]) + " (" + str(s["link_buyers"]) + " buyers) - " + money(s["link_rev"]),
        "Refunded: " + str(s["refunded_n"]) + " - " + money(s["refunded"]),
        "🕒 Awaiting your approval: <b>" + str(s["awaiting_n"]) + "</b>",
    ]
    perf = await db.reminder_performance()
    rows = [r for r in perf if r["sent"]]
    if rows:
        lines += ["", "<b>Reminder results</b> (sent → paid afterwards)"]
        for r in rows:
            lines.append("#" + str(r["id"]) + " " + r["kind"] + ": " + str(r["sent"]) + " → " + str(r["paid_after"]))
    return "\n".join(lines)


async def show_stats(target):
    await show(target, await stats_text(), kb([
        [("📅 Daily (14 days)", "a:daily"), ("🔄 Refresh", "a:stats")],
        [("📥 Export users CSV", "a:csvu"), ("🏠 Menu", "a:menu")],
    ]))


@router.message(Command("stats"))
async def cmd_stats(message: Message):
    await show_stats(message)


@router.callback_query(F.data == "a:stats")
async def cb_stats(call: CallbackQuery):
    await show_stats(call)


@router.callback_query(F.data == "a:daily")
async def cb_daily(call: CallbackQuery):
    rows = await db.daily_stats(14)
    lines = ["Date     New  Sales  Rupees"]
    for r in rows:
        lines.append(r["day"].strftime("%d %b").ljust(8) + str(r["new_users"]).rjust(4) +
                     str(r["sales"]).rjust(7) + str(r["stars"]).rjust(8))
    await show(call, "<b>📅 Last 14 days</b> (IST)\n<pre>" + "\n".join(lines) + "</pre>",
               kb([[("⬅️ Back", "a:stats")]]))


# ================= pending payments (waiting for approval) =================
async def show_pending(target):
    rows = await db.pending_payments(20)
    lines = ["<b>🧾 Waiting for your approval</b> (" + str(len(rows)) + ")", ""]
    btns = []
    for p in rows:
        lines.append("#" + str(p["id"]) + " " + esc(user_label(p)) + " · " + p["kind"] + " · " +
                     shop.inr(p["amount_stars"]) + " · sent " + fmt_dt(p["submitted_at"]))
        btns.append([("🔎 #" + str(p["id"]) + " " + user_label(p) + " " + shop.inr(p["amount_stars"]),
                      "a:pd:" + str(p["id"]))])
    if not rows:
        lines.append("Nothing waiting. 🎉")
    btns.append([("🔄 Refresh", "a:pend"), ("🏠 Menu", "a:menu")])
    await show(target, "\n".join(lines), kb(btns))


@router.message(Command("pending"))
async def cmd_pending(message: Message):
    await show_pending(message)


@router.callback_query(F.data == "a:pend")
async def cb_pending(call: CallbackQuery):
    await show_pending(call)


@router.callback_query(F.data.startswith("a:ps:"))
async def cb_show_proof(call: CallbackQuery):
    p = await db.get_payment(int(call.data.split(":")[2]))
    if not p or not p["proof_file_id"]:
        await call.answer("No screenshot saved for this payment.", show_alert=True)
        return
    await call.message.answer_photo(
        p["proof_file_id"],
        caption="Screenshot for #" + str(p["id"]) + " - " + shop.inr(p["amount_stars"]) +
                (" - UTR " + p["utr"] if p["utr"] else ""),
    )
    await call.answer()


# ================= payments =================
def pay_row(p) -> str:
    return ("#" + str(p["id"]) + " " + STATUS_ICON.get(p["status"], "•") + " " + esc(user_label(p)) +
            " · " + p["kind"] + " · " + shop.inr(p["amount_stars"]) + " · " + fmt_dt(p["created_at"]))


async def show_payments(target, period: str, page: int):
    since = since_for(period)
    total = await db.count_payments(since)
    pages = max(1, -(-total // PAGE))
    page = max(0, min(page, pages - 1))
    rows = await db.list_payments(PAGE, page * PAGE, since)
    label = dict(PERIODS)[period]
    lines = ["<b>💳 Payments - " + label + "</b> (" + str(total) + ")", ""]
    lines += [pay_row(p) for p in rows] or ["No payments in this period."]
    lines += ["", "Page " + str(page + 1) + "/" + str(pages) + ". Tap a number for details or a refund."]

    kbrows = [[(label2 if key != period else "• " + label2, "a:pay:" + key + ":0") for key, label2 in PERIODS]]
    for i in range(0, len(rows), 4):
        kbrows.append([("#" + str(p["id"]), "a:pd:" + str(p["id"])) for p in rows[i:i + 4]])
    nav = []
    if page > 0:
        nav.append(("⬅️ Prev", "a:pay:" + period + ":" + str(page - 1)))
    if page < pages - 1:
        nav.append(("Next ➡️", "a:pay:" + period + ":" + str(page + 1)))
    if nav:
        kbrows.append(nav)
    kbrows.append([("📥 Export CSV", "a:csv:" + period), ("🏠 Menu", "a:menu")])
    await show(target, "\n".join(lines), kb(kbrows))


@router.message(Command("payments"))
async def cmd_payments(message: Message):
    await show_payments(message, "today", 0)


@router.callback_query(F.data.startswith("a:pay:"))
async def cb_payments(call: CallbackQuery):
    _, _, period, page = call.data.split(":")
    await show_payments(call, period, int(page))


@router.callback_query(F.data.startswith("a:pd:"))
async def cb_payment_detail(call: CallbackQuery):
    p = await db.get_payment(int(call.data.split(":")[2]))
    if not p:
        await call.answer("Not found", show_alert=True)
        return
    pid = str(p["id"])
    text = (
        "<b>Payment #" + pid + "</b>\n"
        "User: " + esc(user_label(p)) + " (<code>" + str(p["user_id"]) + "</code>)\n"
        "Type: " + p["kind"] + "   Plan: " + esc(p["plan_name"]) + "\n"
        "Amount: <b>" + shop.inr(p["amount_stars"]) + "</b>\n"
        "Status: " + STATUS_ICON.get(p["status"], "") + " " + p["status"] + "\n"
        "Date: " + fmt_dt(p["created_at"]) + " IST\n"
        "Order code: <code>" + esc(p["charge_id"]) + "</code>\n"
        "UTR: " + ("<code>" + esc(p["utr"]) + "</code>" if p["utr"] else "not given")
    )
    rows = []
    if p["status"] == "proof":
        rows.append([("✅ Approve", "upi_ok:" + pid), ("❌ Reject", "upi_no:" + pid)])
    if p["proof_file_id"]:
        rows.append([("🖼 View screenshot", "a:ps:" + pid)])
    if p["status"] == "paid":
        rows.append([("💸 Refund this payment", "a:rf:" + pid)])
    rows.append([("👤 View user", "a:u:" + str(p["user_id"])), ("⬅️ Payments", "a:pay:all:0")])
    await show(call, text, kb(rows))


# ================= refunds (manual: you return the money yourself) =================
async def do_refund(bot: Bot, payment_id: int) -> str:
    p = await db.get_payment(payment_id)
    if not p:
        return "Payment not found."
    if p["status"] != "paid":
        return "That payment is not in a refundable state (already refunded, or never approved)."
    await db.mark_refunded(payment_id)
    amount = shop.inr(p["amount_stars"])
    msg = "✅ Payment #" + str(payment_id) + " marked as refunded (" + amount + ")."
    user_note = "💸 Your payment of " + amount + " was refunded."
    if p["kind"] in ("plan", "rebuy") and not await db.owned_plans_list(p["user_id"]):
        if await links.remove_access(bot, p["user_id"]):
            msg += "\nAccess removed from the channel."
        else:
            msg += "\n⚠️ Could not remove them from the channel automatically. Remove them manually."
        user_note += "\nYour channel access has been removed."
    try:
        await bot.send_message(p["user_id"], user_note)
    except Exception:
        pass
    return msg


@router.callback_query(F.data.startswith("a:rf:"))
async def cb_refund_confirm(call: CallbackQuery):
    pid = int(call.data.split(":")[2])
    p = await db.get_payment(pid)
    if not p or p["status"] != "paid":
        await call.answer("Not refundable.", show_alert=True)
        return
    extra = "\n⚠️ This also removes the user's channel access." if p["kind"] in ("plan", "rebuy") else ""
    await show(
        call,
        "Refund payment <b>#" + str(pid) + "</b> (" + shop.inr(p["amount_stars"]) + ") to " +
        esc(user_label(p)) + "?\n\n"
        "1️⃣ First send the money back from your own UPI app. The bot cannot move money.\n"
        "2️⃣ Then tap the button below to mark it refunded." + extra,
        kb([[("✅ I've sent the money, mark refunded", "a:rfy:" + str(pid))],
            [("Cancel", "a:pd:" + str(pid))]]),
    )


@router.callback_query(F.data.startswith("a:rfy:"))
async def cb_refund_do(call: CallbackQuery, bot: Bot):
    result = await do_refund(bot, int(call.data.split(":")[2]))
    await show(call, result, kb([[("💳 Payments", "a:pay:all:0"), ("🏠 Menu", "a:menu")]]))


@router.message(Command("refund"))
async def cmd_refund(message: Message, command: CommandObject, bot: Bot):
    try:
        pid = int(command.args)
    except Exception:
        await message.answer("Usage: /refund &lt;payment_id&gt;  (ids are in the Payments screen)\n"
                             "Return the money from your UPI app first, then run this to mark it refunded.")
        return
    await message.answer(await do_refund(bot, pid))


# ================= quick tools =================
@router.message(Command("setprice"))
async def cmd_setprice(message: Message, command: CommandObject):
    try:
        plan_id, price = (int(x) for x in command.args.split())
        assert price > 0
    except Exception:
        await message.answer("Usage: /setprice &lt;plan_id&gt; &lt;rupees&gt;\nExample: /setprice 1 299")
        return
    ok = await db.set_plan_price(plan_id, price)
    await message.answer("Plan " + str(plan_id) + " price set to " + shop.inr(price) + "." if ok else "Plan not found.")


@router.message(Command("sendlink"))
async def cmd_sendlink(message: Message, command: CommandObject, bot: Bot):
    try:
        uid = int(command.args)
    except Exception:
        await message.answer("Usage: /sendlink &lt;user_id&gt;  (sends a free link)")
        return
    await message.answer(await send_free_link(bot, uid))


async def send_free_link(bot: Bot, uid: int) -> str:
    if not await db.user_exists(uid):
        return "That user has never started the bot."
    try:
        await links.send_link(bot, uid, "manual")
    except Exception as e:
        return "Could not send: " + esc(e)
    return "✅ Free link sent to " + str(uid) + "."


# ================= CSV export =================
def _csv(headers, rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode("utf-8-sig")


@router.callback_query(F.data.startswith("a:csv:"))
async def cb_csv(call: CallbackQuery):
    period = call.data.split(":")[2]
    rows = await db.export_payments(since_for(period))
    data = _csv(
        ["id", "date_ist", "user_id", "username", "name", "plan_id", "type", "rupees", "status",
         "order_code", "utr"],
        [[r["id"], fmt_dt(r["created_at"]), r["user_id"], r["username"] or "", r["first_name"] or "",
          r["plan_id"], r["kind"], r["amount_stars"], r["status"], r["charge_id"], r["utr"] or ""]
         for r in rows],
    )
    await call.message.answer_document(BufferedInputFile(data, filename="payments_" + period + ".csv"))
    await call.answer()


@router.callback_query(F.data == "a:csvu")
async def cb_csv_users(call: CallbackQuery):
    rows = await db.export_users()
    data = _csv(
        ["user_id", "username", "first_name", "last_name", "joined_ist", "last_seen_ist",
         "blocked_bot", "ever_joined_channel", "plans_owned"],
        [[r["telegram_id"], r["username"] or "", r["first_name"] or "", r["last_name"] or "",
          fmt_dt(r["joined_at"]), fmt_dt(r["last_seen"]), r["is_blocked"], r["ever_joined"], r["plans_owned"]]
         for r in rows],
    )
    await call.message.answer_document(BufferedInputFile(data, filename="users.csv"))
    await call.answer()


# ================= user search =================
async def ask_find(target, state: FSMContext):
    await state.set_state(Find.query)
    await show(target, "🔍 Send a <b>name</b>, <b>@username</b> or <b>Telegram ID</b>.\n(/cancel to stop)",
               kb([[("🏠 Menu", "a:menu")]]))


@router.message(Command("finduser"))
async def cmd_find(message: Message, state: FSMContext):
    await ask_find(message, state)


@router.callback_query(F.data == "a:find")
async def cb_find(call: CallbackQuery, state: FSMContext):
    await ask_find(call, state)


@router.message(Find.query, F.text, ~F.text.startswith("/"))
async def got_query(message: Message, state: FSMContext, bot: Bot):
    rows = await db.search_users(message.text)
    await state.clear()
    if not rows:
        await message.answer("No user found. Try another name, @username or ID.",
                             reply_markup=kb([[("🔍 Search again", "a:find"), ("🏠 Menu", "a:menu")]]))
    elif len(rows) == 1:
        await show_profile(message, bot, rows[0]["telegram_id"])
    else:
        btns = [[(user_label(r) + " · " + str(r["telegram_id"]), "a:u:" + str(r["telegram_id"]))] for r in rows]
        btns.append([("🏠 Menu", "a:menu")])
        await message.answer("Found " + str(len(rows)) + " users:", reply_markup=kb(btns))


async def show_profile(target, bot: Bot, uid: int):
    u = await db.get_user(uid)
    if not u:
        await show(target, "User not found.", kb([[("🏠 Menu", "a:menu")]]))
        return
    owned = await db.owned_plans_list(uid)
    pays = await db.payments_for_user(uid, 6)
    ls = await db.link_stats(uid)
    in_channel = await links.is_member(bot, uid)
    used = await db.replacements_since_purchase(uid)
    free_left = max(0, int(await db.get_setting("free_links_per_user", "1")) - used) if owned else 0

    lines = [
        "<b>👤 " + esc(" ".join(x for x in (u["first_name"], u["last_name"]) if x) or "No name") + "</b>",
        "Username: " + ("@" + esc(u["username"]) if u["username"] else "-") + "   ID: <code>" + str(uid) + "</code>",
        "Started bot: " + fmt_dt(u["joined_at"]) + "   Last seen: " + fmt_dt(u["last_seen"]),
        "Blocked the bot: " + ("yes" if u["is_blocked"] else "no"),
        "",
        "Plan: " + (", ".join(esc(o["plan_name"]) for o in owned) if owned else "none"),
        "In channel now: " + ("✅ yes" if in_channel else "no") +
        ("   (ever joined: yes)" if u["ever_joined"] else "   (ever joined: no)"),
        "Links made: " + str(ls["total"]) + ", used: " + str(ls["used"]) + "   Free replacements left: " + str(free_left),
        "",
        "<b>Payments</b>",
    ]
    lines += [pay_row({**dict(p), "first_name": u["first_name"], "last_name": u["last_name"],
                       "username": u["username"]}) for p in pays] or ["None"]

    rows = [[("🔗 Send free link", "a:ul:" + str(uid)), ("✉️ Message", "a:um:" + str(uid))]]
    for p in pays:
        if p["status"] == "paid":
            rows.append([("💸 Refund #" + str(p["id"]) + " (" + shop.inr(p["amount_stars"]) + ")", "a:rf:" + str(p["id"]))])
        elif p["status"] == "proof":
            rows.append([("🕒 Review #" + str(p["id"]) + " (" + shop.inr(p["amount_stars"]) + ")", "a:pd:" + str(p["id"]))])
    rows.append([("🚫 Revoke access", "a:ur:" + str(uid)), ("🏠 Menu", "a:menu")])
    await show(target, "\n".join(lines), kb(rows))


@router.callback_query(F.data.startswith("a:u:"))
async def cb_profile(call: CallbackQuery, bot: Bot):
    await show_profile(call, bot, int(call.data.split(":")[2]))


@router.callback_query(F.data.startswith("a:ul:"))
async def cb_user_link(call: CallbackQuery, bot: Bot):
    result = await send_free_link(bot, int(call.data.split(":")[2]))
    await call.answer(result.replace("<", "").replace(">", "")[:190], show_alert=True)


@router.callback_query(F.data.startswith("a:ur:"))
async def cb_revoke_confirm(call: CallbackQuery):
    uid = call.data.split(":")[2]
    await show(call, "Remove user <code>" + uid + "</code> from the channel and cancel their open links?\n"
               "(Their payment record stays. Use Refund if you also want to mark the money as returned.)",
               kb([[("✅ Yes, remove", "a:ury:" + uid), ("Cancel", "a:u:" + uid)]]))


@router.callback_query(F.data.startswith("a:ury:"))
async def cb_revoke_do(call: CallbackQuery, bot: Bot):
    uid = int(call.data.split(":")[2])
    ok = await links.remove_access(bot, uid)
    await show(call, "✅ Removed from the channel." if ok else "⚠️ Could not remove automatically (are they an admin, or not in the channel?).",
               kb([[("👤 Profile", "a:u:" + str(uid)), ("🏠 Menu", "a:menu")]]))


@router.callback_query(F.data.startswith("a:um:"))
async def cb_message_user(call: CallbackQuery, state: FSMContext):
    uid = int(call.data.split(":")[2])
    await state.set_state(Msg.text)
    await state.update_data(uid=uid)
    await call.message.answer("✉️ Type the message to send to <code>" + str(uid) + "</code>. (/cancel to stop)")
    await call.answer()


@router.message(Msg.text, F.text, ~F.text.startswith("/"))
async def got_message_text(message: Message, state: FSMContext, bot: Bot):
    uid = (await state.get_data())["uid"]
    await state.clear()
    try:
        await bot.send_message(uid, "📩 <b>Message from support</b>\n\n" + message.html_text)
        await message.answer("✅ Sent.", reply_markup=kb([[("👤 Profile", "a:u:" + str(uid))]]))
    except Exception as e:
        await message.answer("Could not send: " + esc(e))