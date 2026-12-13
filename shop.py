import asyncio
import io
from urllib.parse import urlencode, quote

import qrcode
from aiogram.types import (
    BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
)

import db
from config import settings
from util import esc, fmt_dt


def inr(n) -> str:
    return "₹" + format(int(n), ",")


async def approx_inr(_amount=0) -> str:
    """Kept only so older code that still calls it doesn't crash. Prices are rupees now."""
    return ""


async def price_for(plan_id: int):
    """(plan, price_to_charge, active_offer_or_None). Offers apply to plan purchases only."""
    plan = await db.get_plan(plan_id)
    if not plan:
        return None, None, None
    offer = await db.active_offer(plan_id)
    return plan, (offer["offer_price_stars"] if offer else plan["price_stars"]), offer


async def plan_views():
    out = []
    for p in await db.active_plans():
        offer = await db.active_offer(p["id"])
        out.append({"plan": p, "offer": offer,
                    "price": offer["offer_price_stars"] if offer else p["price_stars"]})
    return out


def offer_line(v) -> str:
    """Crossed-out price + end time, or '' when there is no offer."""
    offer = v["offer"]
    if not offer:
        return ""
    return ("🔥 <b>Special offer:</b> <s>" + inr(v["plan"]["price_stars"]) + "</s> → <b>" +
            inr(v["price"]) + "</b>\n⏳ Ends " + fmt_dt(offer["ends_at"]) + " IST")


async def plan_card(v) -> str:
    p, offer, price = v["plan"], v["offer"], v["price"]
    text = "<b>" + esc(p["name"]) + "</b>\n" + esc(p["description"]) + "\n"
    if offer:
        text += ("Price: <s>" + inr(p["price_stars"]) + "</s> → <b>" + inr(price) + "</b>\n"
                 "🔥 <b>Special offer</b> - ends " + fmt_dt(offer["ends_at"]) + " IST")
    else:
        text += "Price: <b>" + inr(price) + "</b>"
    return text


def _support_url() -> str | None:
    name = (settings.support_username or "").lstrip("@")
    return "https://t.me/" + name if name else None


def pay_keyboard(views, skip_ids=()):
    rows = [
        [InlineKeyboardButton(
            text="💳 Pay " + inr(v["price"]),
            callback_data="pay:" + str(v["plan"]["id"]),
        )]
        for v in views if v["plan"]["id"] not in skip_ids
    ]
    if not rows:
        return None
    url = _support_url()
    if url:
        rows.append([InlineKeyboardButton(text="📞 Contact", url=url)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ---------------- UPI QR ----------------
def upi_uri(amount: int, order_code: str) -> str:
    params = {
        "pa": settings.upi_id,
        "pn": settings.upi_name,
        "am": str(int(amount)),
        "cu": "INR",
        "tn": order_code,
    }
    return "upi://pay?" + urlencode(params, quote_via=quote)


def _make_qr_png(data: str) -> bytes:
    qr = qrcode.QRCode(box_size=10, border=3, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def order_caption(order, title: str, access: str) -> str:
    amount = inr(order["amount_stars"])
    return (
        "💳 <b>" + esc(title) + "</b>\n"
        "⏳ Access: <b>" + esc(access) + "</b>\n"
        "💰 Price: <b>" + amount + "</b>\n\n"
        "1️⃣ Scan this QR with any UPI app\n\n"
        "2️⃣ Pay exactly <b>" + amount + "</b>.\n\n"
        "3️⃣ Come back here, tap <b>“I have made the payment”</b> and send your payment screenshot.\n\n"
        "UPI ID (if the QR doesn't scan): <code>" + esc(settings.upi_id) + "</code>"
    )


def order_keyboard(order) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="✅ I have made the payment",
                                  callback_data="paid:" + str(order["id"]))]]
    url = _support_url()
    if url:
        rows.append([InlineKeyboardButton(text="📞 Contact support", url=url)])
    rows.append([InlineKeyboardButton(text="⬅️ Back to plans", callback_data="plans")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_order_qr(bot, user_id: int, order, title: str) -> None:
    access = "1 new single-use link" if order["kind"] == "link" else "Lifetime (no expiry)"
    png = await asyncio.to_thread(_make_qr_png, upi_uri(order["amount_stars"], order["charge_id"]))
    await bot.send_photo(
        chat_id=user_id,
        photo=BufferedInputFile(png, filename="upi_qr.png"),
        caption=order_caption(order, title, access),
        reply_markup=order_keyboard(order),
    )