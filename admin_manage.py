import logging
from datetime import datetime, timedelta, timezone

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import broadcast
import db
import shop
from config import settings
from util import esc, fmt_dt, fmt_minutes, kb, parse_duration, show

log = logging.getLogger(__name__)
router = Router(name="admin_manage")
router.message.filter(F.chat.type == "private", F.from_user.id == settings.owner_id)
router.callback_query.filter(F.from_user.id == settings.owner_id)

TEXT = ~F.text.startswith("/")


# ====================================================================
# PLANS
# ====================================================================
class PlanEdit(StatesGroup):
    value = State()


class PlanNew(StatesGroup):
    name = State()
    desc = State()
    price = State()


async def show_plans(target):
    plans = await db.all_plans()
    lines = ["<b>📦 Plans</b>",
             "<i>All plans currently give access to the same channel.</i>", ""]
    rows = []
    for p in plans:
        icon = "✅" if p["active"] else "⏸"
        lines.append(icon + " #" + str(p["id"]) + " <b>" + esc(p["name"]) + "</b> - " +
                     shop.inr(p["price_stars"]))
        rows.append([("✏️ " + p["name"], "a:pl:" + str(p["id"]))])
    rows.append([("➕ New plan", "a:pln")])
    rows.append([("🏠 Menu", "a:menu")])
    await show(target, "\n".join(lines), kb(rows))


@router.message(Command("manageplans"))
async def cmd_plans(message: Message, state: FSMContext):
    await state.clear()
    await show_plans(message)


@router.callback_query(F.data == "a:plans")
async def cb_plans(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await show_plans(call)


@router.callback_query(F.data.startswith("a:pl:"))
async def cb_plan_detail(call: CallbackQuery):
    p = await db.get_plan(int(call.data.split(":")[2]))
    if not p:
        await call.answer("Not found", show_alert=True)
        return
    pid = str(p["id"])
    text = ("<b>Plan #" + pid + "</b>\nName: " + esc(p["name"]) + "\nDescription: " + esc(p["description"]) +
            "\nPrice: " + shop.inr(p["price_stars"]) +
            "\nStatus: " + ("active" if p["active"] else "disabled"))
    await show(call, text, kb([
        [("Edit name", "a:ple:" + pid + ":name"), ("Edit description", "a:ple:" + pid + ":description")],
        [("Edit price", "a:ple:" + pid + ":price_stars"),
         ("⏸ Disable" if p["active"] else "▶️ Enable", "a:plt:" + pid)],
        [("⬅️ Plans", "a:plans")],
    ]))


@router.callback_query(F.data.startswith("a:plt:"))
async def cb_plan_toggle(call: CallbackQuery):
    p = await db.get_plan(int(call.data.split(":")[2]))
    if p:
        await db.update_plan_field(p["id"], "active", not p["active"])
    await show_plans(call)


@router.callback_query(F.data.startswith("a:ple:"))
async def cb_plan_edit(call: CallbackQuery, state: FSMContext):
    _, _, pid, field = call.data.split(":")
    await state.set_state(PlanEdit.value)
    await state.update_data(pid=int(pid), field=field)
    hint = " in rupees (a whole number, e.g. 299)" if field == "price_stars" else ""
    await call.message.answer("Send the new <b>" + field.replace("_stars", "") + "</b>" + hint + ". (/cancel to stop)")
    await call.answer()


@router.message(PlanEdit.value, F.text, TEXT)
async def plan_edit_value(message: Message, state: FSMContext):
    d = await state.get_data()
    value = message.text.strip()
    if d["field"] == "price_stars":
        if not value.isdigit() or int(value) < 1:
            await message.answer("Please send a whole number of rupees, 1 or more.")
            return
        value = int(value)
    await db.update_plan_field(d["pid"], d["field"], value)
    await state.clear()
    await message.answer("✅ Updated.", reply_markup=kb([[("📦 Plans", "a:plans")]]))


@router.callback_query(F.data == "a:pln")
async def cb_plan_new(call: CallbackQuery, state: FSMContext):
    await state.set_state(PlanNew.name)
    await call.message.answer("New plan - send the <b>name</b> (max 32 characters). (/cancel to stop)")
    await call.answer()


@router.message(PlanNew.name, F.text, TEXT)
async def plan_new_name(message: Message, state: FSMContext):
    if len(message.text) > 32:
        await message.answer("Please keep the name to 32 characters or fewer.")
        return
    await state.update_data(name=message.text.strip())
    await state.set_state(PlanNew.desc)
    await message.answer("Send the <b>description</b> users will see.")


@router.message(PlanNew.desc, F.text, TEXT)
async def plan_new_desc(message: Message, state: FSMContext):
    await state.update_data(desc=message.text.strip()[:250])
    await state.set_state(PlanNew.price)
    await message.answer("Send the <b>price in rupees</b> (whole number).")


@router.message(PlanNew.price, F.text, TEXT)
async def plan_new_price(message: Message, state: FSMContext):
    if not message.text.strip().isdigit() or int(message.text) < 1:
        await message.answer("Please send a whole number of rupees, 1 or more.")
        return
    d = await state.get_data()
    pid = await db.create_plan(d["name"], d["desc"], int(message.text))
    await state.clear()
    await message.answer("✅ Plan #" + str(pid) + " created. Remember it gives access to the same channel.",
                         reply_markup=kb([[("📦 Plans", "a:plans")]]))


# ====================================================================
# SETTINGS
# ====================================================================
SETTING_DEFS = {
    "link_price_stars": ("New-link price (₹)", int, 1),
    "link_expiry_hours": ("Link expiry (hours)", int, 1),
    "free_links_per_user": ("Free replacement links per purchase", int, 0),
    "order_expiry_minutes": ("QR order validity (minutes)", int, 5),
}


class SettingEdit(StatesGroup):
    value = State()


async def show_settings(target):
    lines = ["<b>⚙️ Settings</b>", ""]
    rows = []
    for key, (label, _, _) in SETTING_DEFS.items():
        val = await db.get_setting(key)
        lines.append(label + ": <b>" + esc(val) + "</b>")
        rows.append([("✏️ " + label, "a:sete:" + key)])
    on = await db.get_setting("reminders_enabled", "1") == "1"
    lines.append("Reminders: <b>" + ("ON" if on else "OFF") + "</b>")
    rows.append([("🔔 Reminders: " + ("ON → turn off" if on else "OFF → turn on"), "a:settog")])
    img = await db.get_setting("welcome_image", "")
    lines += ["",
              "Welcome image: <b>" + ("set" if img else "not set") + "</b>. "
              "Change it with /setwelcome (send a photo with the caption starting /setwelcome).",
              "Plan prices are in 📦 Plans."]
    rows.append([("🏠 Menu", "a:menu")])
    await show(target, "\n".join(lines), kb(rows))


@router.message(Command("settings"))
async def cmd_settings(message: Message, state: FSMContext):
    await state.clear()
    await show_settings(message)


@router.callback_query(F.data == "a:set")
async def cb_settings(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await show_settings(call)


@router.callback_query(F.data == "a:settog")
async def cb_setting_toggle(call: CallbackQuery):
    on = await db.get_setting("reminders_enabled", "1") == "1"
    await db.set_setting("reminders_enabled", "0" if on else "1")
    await show_settings(call)


@router.callback_query(F.data.startswith("a:sete:"))
async def cb_setting_edit(call: CallbackQuery, state: FSMContext):
    key = call.data.split(":")[2]
    if key not in SETTING_DEFS:
        await call.answer()
        return
    await state.set_state(SettingEdit.value)
    await state.update_data(key=key)
    await call.message.answer("Send the new value for <b>" + SETTING_DEFS[key][0] + "</b>. (/cancel to stop)")
    await call.answer()


@router.message(SettingEdit.value, F.text, TEXT)
async def setting_value(message: Message, state: FSMContext):
    key = (await state.get_data())["key"]
    _, typ, minimum = SETTING_DEFS[key]
    try:
        val = typ(message.text.strip())
        assert val >= minimum and (typ is int or val > 0)
    except Exception:
        await message.answer("That isn't a valid value. Try again.")
        return
    await db.set_setting(key, str(val))
    await state.clear()
    await message.answer("✅ Saved.", reply_markup=kb([[("⚙️ Settings", "a:set")]]))


# ====================================================================
# OFFERS (apply to plan purchases only)
# ====================================================================
class OfferNew(StatesGroup):
    price = State()
    duration = State()
    uses = State()


async def show_offers(target):
    offers = await db.list_offers()
    now = datetime.now(timezone.utc)
    lines = ["<b>🎁 Offers</b>", "<i>Offers reduce the plan price (new purchases and re-purchases).</i>", ""]
    rows = []
    for o in offers:
        live = o["active"] and o["starts_at"] <= now < o["ends_at"] and (o["max_uses"] is None or o["uses"] < o["max_uses"])
        status = "🟢 live" if live else "⚪ ended"
        cap = "/" + str(o["max_uses"]) if o["max_uses"] else ""
        lines.append("#" + str(o["id"]) + " " + status + " - " + esc(o["plan_name"]) + ": " +
                     shop.inr(o["plan_price"]) + " → <b>" + shop.inr(o["offer_price_stars"]) + "</b>, ends " +
                     fmt_dt(o["ends_at"]) + ", used " + str(o["uses"]) + cap)
        if live:
            rows.append([("⏹ End #" + str(o["id"]), "a:oe:" + str(o["id"])),
                         ("📢 Announce #" + str(o["id"]), "a:oa:" + str(o["id"]))])
    if not offers:
        lines.append("No offers yet.")
    rows.append([("➕ New offer", "a:on")])
    rows.append([("🏠 Menu", "a:menu")])
    await show(target, "\n".join(lines), kb(rows))


@router.message(Command("offers"))
async def cmd_offers(message: Message, state: FSMContext):
    await state.clear()
    await show_offers(message)


@router.callback_query(F.data == "a:offers")
async def cb_offers(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await show_offers(call)


@router.callback_query(F.data.startswith("a:oe:"))
async def cb_offer_end(call: CallbackQuery):
    await db.end_offer(int(call.data.split(":")[2]))
    await call.answer("Offer ended. The normal price is back.")
    await show_offers(call)


@router.callback_query(F.data == "a:on")
async def cb_offer_new(call: CallbackQuery):
    plans = await db.active_plans()
    rows = [[(p["name"] + " (" + shop.inr(p["price_stars"]) + ")", "a:onp:" + str(p["id"]))] for p in plans]
    rows.append([("Cancel", "a:offers")])
    await show(call, "Which plan is the offer for?", kb(rows))


@router.callback_query(F.data.startswith("a:onp:"))
async def cb_offer_plan(call: CallbackQuery, state: FSMContext):
    plan = await db.get_plan(int(call.data.split(":")[2]))
    await state.set_state(OfferNew.price)
    await state.update_data(plan_id=plan["id"], plan_price=plan["price_stars"])
    await call.message.answer("Normal price is " + shop.inr(plan["price_stars"]) +
                              ". Send the <b>offer price in rupees</b> (lower than that). (/cancel to stop)")
    await call.answer()


@router.message(OfferNew.price, F.text, TEXT)
async def offer_price(message: Message, state: FSMContext):
    d = await state.get_data()
    t = message.text.strip()
    if not t.isdigit() or not (1 <= int(t) < d["plan_price"]):
        await message.answer("Send a whole number of rupees, at least 1 and below " + str(d["plan_price"]) + ".")
        return
    await state.update_data(price=int(t))
    await state.set_state(OfferNew.duration)
    await message.answer("How long should the offer run? Examples: <code>6h</code>, <code>2d</code>, <code>7d</code>")


@router.message(OfferNew.duration, F.text, TEXT)
async def offer_duration(message: Message, state: FSMContext):
    mins = parse_duration(message.text)
    if not mins:
        await message.answer("I couldn't read that. Try something like <code>48h</code> or <code>3d</code>.")
        return
    await state.update_data(minutes=mins)
    await state.set_state(OfferNew.uses)
    await message.answer("Limit the number of purchases? Send a number, or <code>0</code> for no limit.")


@router.message(OfferNew.uses, F.text, TEXT)
async def offer_uses(message: Message, state: FSMContext):
    t = message.text.strip()
    if not t.isdigit():
        await message.answer("Send a number (0 = no limit).")
        return
    d = await state.get_data()
    ends = datetime.now(timezone.utc) + timedelta(minutes=d["minutes"])
    oid = await db.create_offer(d["plan_id"], d["price"], ends, int(t) or None)
    await state.clear()
    await message.answer(
        "✅ Offer #" + str(oid) + " is <b>live</b> until " + fmt_dt(ends) + " IST.\n"
        "Users see the crossed-out price and the end time. It ends automatically.",
        reply_markup=kb([[("📢 Announce to users", "a:oa:" + str(oid))], [("🎁 Offers", "a:offers")]]),
    )


@router.callback_query(F.data.startswith("a:oa:"))
async def cb_offer_announce(call: CallbackQuery, state: FSMContext):
    o = await db.get_offer(int(call.data.split(":")[2]))
    await state.clear()
    await broadcast.begin(call, plan_id=o["plan_id"] if o else None)


# ====================================================================
# REMINDERS
# ====================================================================
KIND_LABELS = {
    "unpaid": "Started, not paid (after they started the bot)",
    "unjoined": "Paid, not joined (after payment)",
    "expiring": "Link about to expire (before expiry)",
}
KIND_SHORT = {"unpaid": "not paid", "unjoined": "not joined", "expiring": "expiring"}


class RemEdit(StatesGroup):
    text = State()
    delay = State()


class RemNew(StatesGroup):
    delay = State()
    text = State()


async def show_reminders(target):
    on = await db.get_setting("reminders_enabled", "1") == "1"
    perf = {r["id"]: r for r in await db.reminder_performance()}
    lines = ["<b>⏰ Reminders</b> - global switch: <b>" + ("ON" if on else "OFF") + "</b>", ""]
    rows = []
    current = None
    for r in await db.list_reminders():
        if r["kind"] != current:
            current = r["kind"]
            lines.append("<b>" + KIND_LABELS[current] + "</b>")
        pf = perf.get(r["id"])
        stat = " · sent " + str(pf["sent"]) + ", paid after " + str(pf["paid_after"]) if pf and pf["sent"] else ""
        lines.append(("✅" if r["active"] else "⏸") + " #" + str(r["id"]) + " - " + fmt_minutes(r["delay_minutes"]) + stat)
        rows.append([(("✅" if r["active"] else "⏸") + " #" + str(r["id"]) + " " + KIND_SHORT[r["kind"]] + " " +
                      fmt_minutes(r["delay_minutes"]), "a:rm:" + str(r["id"]))])
    rows.append([("➕ Add reminder", "a:rma")])
    rows.append([("🔕 Turn all OFF" if on else "🔔 Turn all ON", "a:settog2")])
    rows.append([("🏠 Menu", "a:menu")])
    await show(target, "\n".join(lines), kb(rows))


@router.message(Command("reminders"))
async def cmd_reminders(message: Message, state: FSMContext):
    await state.clear()
    await show_reminders(message)


@router.callback_query(F.data == "a:rem")
async def cb_reminders(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await show_reminders(call)


@router.callback_query(F.data == "a:settog2")
async def cb_rem_toggle_all(call: CallbackQuery):
    on = await db.get_setting("reminders_enabled", "1") == "1"
    await db.set_setting("reminders_enabled", "0" if on else "1")
    await show_reminders(call)


@router.callback_query(F.data.startswith("a:rm:"))
async def cb_rem_detail(call: CallbackQuery):
    r = await db.get_reminder(int(call.data.split(":")[2]))
    if not r:
        await call.answer("Not found", show_alert=True)
        return
    rid = str(r["id"])
    when = ("before the link expires" if r["kind"] == "expiring" else
            "after they paid" if r["kind"] == "unjoined" else "after they started the bot")
    text = ("<b>Reminder #" + rid + "</b> - " + KIND_LABELS[r["kind"]] + "\n"
            "Sent <b>" + fmt_minutes(r["delay_minutes"]) + "</b> " + when + "\n"
            "Status: " + ("on" if r["active"] else "off") + "\n\n"
            "<b>Text:</b>\n" + r["text"] + "\n\n<i>Use {name} to insert the user's first name.</i>")
    await show(call, text, kb([
        [("✏️ Edit text", "a:rmt:" + rid), ("⏱ Edit time", "a:rmd:" + rid)],
        [("⏸ Turn off" if r["active"] else "▶️ Turn on", "a:rmo:" + rid), ("🗑 Delete", "a:rmx:" + rid)],
        [("⬅️ Reminders", "a:rem")],
    ]))


@router.callback_query(F.data.startswith("a:rmo:"))
async def cb_rem_toggle(call: CallbackQuery):
    r = await db.get_reminder(int(call.data.split(":")[2]))
    if r:
        await db.update_reminder(r["id"], "active", not r["active"])
    await show_reminders(call)


@router.callback_query(F.data.startswith("a:rmx:"))
async def cb_rem_delete(call: CallbackQuery):
    rid = call.data.split(":")[2]
    await show(call, "Delete reminder #" + rid + "?", kb([[("✅ Yes, delete", "a:rmxy:" + rid), ("Cancel", "a:rm:" + rid)]]))


@router.callback_query(F.data.startswith("a:rmxy:"))
async def cb_rem_delete_do(call: CallbackQuery):
    await db.delete_reminder(int(call.data.split(":")[2]))
    await show_reminders(call)


@router.callback_query(F.data.startswith("a:rmt:"))
async def cb_rem_edit_text(call: CallbackQuery, state: FSMContext):
    await state.set_state(RemEdit.text)
    await state.update_data(rid=int(call.data.split(":")[2]))
    await call.message.answer("Send the new reminder text. You can use formatting and <code>{name}</code>. (/cancel to stop)")
    await call.answer()


@router.message(RemEdit.text, F.text, TEXT)
async def rem_edit_text(message: Message, state: FSMContext):
    rid = (await state.get_data())["rid"]
    await db.update_reminder(rid, "text", message.html_text)
    await state.clear()
    await message.answer("✅ Saved.", reply_markup=kb([[("⏰ Reminders", "a:rem")]]))


@router.callback_query(F.data.startswith("a:rmd:"))
async def cb_rem_edit_delay(call: CallbackQuery, state: FSMContext):
    await state.set_state(RemEdit.delay)
    await state.update_data(rid=int(call.data.split(":")[2]))
    await call.message.answer("Send the new time, e.g. <code>30m</code>, <code>2h</code>, <code>1d</code>. (/cancel to stop)")
    await call.answer()


@router.message(RemEdit.delay, F.text, TEXT)
async def rem_edit_delay(message: Message, state: FSMContext):
    mins = parse_duration(message.text)
    if not mins:
        await message.answer("I couldn't read that. Try <code>30m</code>, <code>2h</code> or <code>1d</code>.")
        return
    rid = (await state.get_data())["rid"]
    await db.update_reminder(rid, "delay_minutes", mins)
    await state.clear()
    await message.answer("✅ Saved.", reply_markup=kb([[("⏰ Reminders", "a:rem")]]))


@router.callback_query(F.data == "a:rma")
async def cb_rem_add(call: CallbackQuery):
    await show(call, "Which kind of reminder?", kb(
        [[(KIND_LABELS[k], "a:rmk:" + k)] for k in KIND_LABELS] + [[("Cancel", "a:rem")]]
    ))


@router.callback_query(F.data.startswith("a:rmk:"))
async def cb_rem_kind(call: CallbackQuery, state: FSMContext):
    kind = call.data.split(":")[2]
    await state.set_state(RemNew.delay)
    await state.update_data(kind=kind)
    when = "before the link expires" if kind == "expiring" else "after payment" if kind == "unjoined" else "after they start the bot"
    await call.message.answer("When should it be sent, " + when + "? e.g. <code>30m</code>, <code>6h</code>, <code>2d</code>. (/cancel to stop)")
    await call.answer()


@router.message(RemNew.delay, F.text, TEXT)
async def rem_new_delay(message: Message, state: FSMContext):
    mins = parse_duration(message.text)
    if not mins:
        await message.answer("I couldn't read that. Try <code>30m</code>, <code>2h</code> or <code>1d</code>.")
        return
    await state.update_data(delay=mins)
    await state.set_state(RemNew.text)
    await message.answer("Now send the reminder text (use <code>{name}</code> for the first name).")


@router.message(RemNew.text, F.text, TEXT)
async def rem_new_text(message: Message, state: FSMContext):
    d = await state.get_data()
    rid = await db.add_reminder(d["kind"], d["delay"], message.html_text)
    await state.clear()
    await message.answer("✅ Reminder #" + str(rid) + " added.", reply_markup=kb([[("⏰ Reminders", "a:rem")]]))