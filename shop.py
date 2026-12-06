import db
from aiogram.types import LabeledPrice
from util import esc, fmt_dt, kb


async def approx_inr(stars: int) -> str:
    try:
        rate = float(await db.get_setting("inr_per_star", "0") or 0)
    except ValueError:
        rate = 0
    return ("≈ ₹" + format(round(stars * rate), ",")) if rate else ""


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


async def plan_card(v) -> str:
    p, offer, price = v["plan"], v["offer"], v["price"]
    text = "<b>" + esc(p["name"]) + "</b>\n" + esc(p["description"]) + "\n"
    inr = await approx_inr(price)
    if offer:
        text += ("Price: <s>" + str(p["price_stars"]) + " ⭐</s> → <b>" + str(price) + " ⭐</b> " + inr +
                 "\n🔥 <b>Special offer</b> - ends " + fmt_dt(offer["ends_at"]) + " IST")
    else:
        text += "Price: <b>" + str(price) + " ⭐ Stars</b> " + inr
    return text


def pay_keyboard(views, skip_ids=()):
    rows = [
        [("💳 Pay " + str(v["price"]) + " ⭐ - " + v["plan"]["name"], "pay:" + str(v["plan"]["id"]))]
        for v in views if v["plan"]["id"] not in skip_ids
    ]
    return kb(rows) if rows else None


async def send_invoice(bot, user_id: int, title: str, description: str, payload: str, price: int):
    await bot.send_invoice(
        chat_id=user_id,
        title=title[:32],
        description=(description or title)[:255],
        payload=payload,
        currency="XTR",                    # Telegram Stars
        prices=[LabeledPrice(label=title[:32], amount=price)],
        provider_token="",                 # always empty for Stars
    )
