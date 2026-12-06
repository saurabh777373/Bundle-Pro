# Telegram Stars Bot - complete (Stages 1-10)

## Update your repo (same as before)
1. Copy ALL files from this folder into your repo folder (replace the old ones; new files: util.py, shop.py,
   admin.py, admin_manage.py, broadcast.py, scheduler.py).
2. In Command Prompt inside the repo folder:
       git add .
       git commit -m "Complete bot: stages 4-10"
       git push
3. Render redeploys. Environment variables stay the same (BOT_TOKEN, OWNER_ID, CHANNEL_ID, DATABASE_URL,
   PYTHON_VERSION, optional SUPPORT_USERNAME). The database updates itself; old data is kept.

## First things to do after it is live
- Send /start to the bot once from your owner account, then /admin (the "/" menu gains your owner commands).
- /admin must show: "Channel ...: ✅ admin, can invite". If not, fix the bot's admin rights in the channel.
- Set real prices (Stars): plan  -> /setprice 1 183     (about Rs 299 at Rs 1.64 per Star)
                           link  -> Settings -> New-link price: 30   (about Rs 49)
  Check what Stars really cost on your phone and adjust. Settings also holds the Rs-per-Star rate (estimates only).
- Test free links: your earlier test links count against the free allowance. Raise "Free replacement links"
  in Settings temporarily, or use /sendlink <user_id>.

## What is inside
User:   /start /plans /myplan /help, Stars payment, single-use time-limited link, replacement-link rules,
        re-buy after leaving, offers shown with crossed-out price.
Owner:  /admin panel (Statistics, Payments + refunds + CSV, Find user, Broadcast, Offers, Plans, Reminders,
        Settings). Error alerts are sent to you in Telegram.
Background: reminder scheduler (unpaid users, paid-but-not-joined, link-expiring), runs every minute.

## Rules implemented
- Plan: lifetime access, one-time Stars payment. First link comes with the purchase.
- Replacement links: 1 free per purchase, then paid (default 30 Stars, about Rs 49).
- Left the channel: must buy the plan again (re-purchase resets the free replacement).
- Refunding a plan payment also removes the user from the channel.
- Offers apply to plan purchases only (not to the link price).
