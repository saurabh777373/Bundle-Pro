@router.message(Command("setwelcome"), F.from_user.id == OWNER)
async def set_welcome_cmd(message: Message):
    cap = re.sub(r"^/setwelcome(@\w+)?\s*", "", message.html_text or "").strip()
    if cap:
        await db.set_setting("welcome_caption", cap)
        await message.answer("✅ Welcome caption updated. Send /start to preview.")
        return
    await db.set_setting("await_welcome_photo", "1")
    await message.answer(
        "📸 Now send the welcome <b>photo</b> (as a normal photo, not a file).\n"
        "If you add a caption to it, that caption becomes the welcome text.\n"
        "Use {name} for the user's first name."
    )


@router.message(F.photo, F.from_user.id == OWNER)
async def owner_photo(message: Message):
    log.info("Owner photo received, caption=%r", message.caption)
    cap_raw = message.caption or ""
    waiting = await db.get_setting("await_welcome_photo", "") == "1"
    if not cap_raw.startswith("/setwelcome") and not waiting:
        await message.answer("ℹ️ To change the welcome image, send /setwelcome first, then the photo.")
        return
    cap = re.sub(r"^/setwelcome(@\w+)?\s*", "", message.html_text or "").strip()
    if len(cap) > 1000:
        await message.answer("❌ Caption is too long. Please keep it under about 1000 characters.")
        return
    await db.set_setting("welcome_image", message.photo[-1].file_id)
    await db.set_setting("await_welcome_photo", "")
    if cap:
        await db.set_setting("welcome_caption", cap)
    await message.answer(
        "✅ Welcome image saved" + (" with the new caption." if cap else ". Caption unchanged.") +
        "\nSend /start to preview."
    )