"""Telegram photo publisher for the football step."""
import os
import requests

def publish_photo(path, caption):
    token = os.environ.get("BOT_TOKEN", "").strip()
    channel = os.environ.get("CHANNEL_ID", "").strip()
    if not token or not channel:
        raise RuntimeError("Для публикации шага 5 нужны BOT_TOKEN и CHANNEL_ID.")
    try:
        with open(path, "rb") as photo:
            result = requests.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={"chat_id": channel, "caption": caption[:900], "parse_mode": "HTML"},
                files={"photo": photo}, timeout=90,
            ).json()
        if not result.get("ok"):
            print(f"Telegram sendPhoto вернул ошибку: {result}")
        return bool(result.get("ok"))
    except (OSError, requests.RequestException, ValueError) as exc:
        print(f"Не удалось отправить фото в Telegram: {exc}")
        return False
