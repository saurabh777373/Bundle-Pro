# Telegram Stars Bot - Stage 1

## Put it on GitHub
1. Open your private GitHub repository -> **Add file -> Upload files**.
2. Upload everything in this folder (main.py, config.py, db.py, handlers.py, requirements.txt, .gitignore, README.md).
3. Commit.

## Deploy on Render
1. **New -> PostgreSQL.** Pick a paid plan, create it, and copy the **Internal Database URL**.
2. **New -> Background Worker.** Connect your GitHub repository.
   - Build command: `pip install -r requirements.txt`
   - Start command: `python main.py`
   - Instance type: a paid one (always on)
3. Under **Environment**, add:
   - `BOT_TOKEN`  = token from @BotFather (paste it ONLY here)
   - `OWNER_ID`   = 2125889619
   - `CHANNEL_ID` = -1006077838089
   - `DATABASE_URL` = the Internal Database URL from step 1
   - `PYTHON_VERSION` = 3.12.7
   - `SUPPORT_USERNAME` = (optional) your username for the support button
4. Deploy. In the logs you should see `Bot online as @yourbot`.

## Test
- Send /start to the bot: welcome message with the plan and a Pay button.
- Try /plans, /myplan, /help.
- As owner, send /admin: user counts appear.
- Tapping Pay shows "next stage" for now (payments come in Stage 2).
