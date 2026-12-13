import os


def _require(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing environment variable: {name}")
    return value


def _normalize_channel_id(raw: str) -> int:
    """Telegram channel IDs look like -100XXXXXXXXXX. If the -100 prefix
    was left out, add it."""
    n = int(raw)
    if n > 0:
        n = int(f"-100{n}")
    return n


class Settings:
    bot_token: str = _require("BOT_TOKEN")
    owner_id: int = int(_require("OWNER_ID"))
    channel_id: int = _normalize_channel_id(_require("CHANNEL_ID"))
    database_url: str = _require("DATABASE_URL")
    support_username: str = os.getenv("SUPPORT_USERNAME", "").lstrip("@")
    upi_id: str = _require("UPI_ID")
    upi_name: str = os.getenv("UPI_NAME", "Premium Access")


settings = Settings()