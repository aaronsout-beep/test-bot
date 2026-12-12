"""Telegram photo publisher for the football step."""
import html
import os
import requests


def _signature():
    hashtag = os.environ.get("SIGNATURE_HASHTAG", "").strip().lstrip("#")
    url = os.environ.get("SIGNATURE_URL", "").strip()
    url_text = os.environ.get("SIGNATURE_URL_TEXT", "Follow us").strip() or "Follow us"
    parts = []
    if hashtag:
        parts.append(f"#{html.escape(hashtag)}")
    if url:
        parts.append(f'<a href="{html.escape(url, quote=True)}">{html.escape(url_text)}</a>')
    if not parts:
        parts.append('#KenanYildiz | <a href="https://t.me/+6mqOQu0luT0yNzMy">Follow us</a>')
    return "\n\n" + " | ".join(parts)


def _caption_with_signature(caption, limit=900):
    caption = (caption or "").strip()
    signature = _signature()
    if signature.strip() not in caption:
        caption = caption + signature
    if len(caption) <= limit:
        return caption

    body_limit = max(0, limit - len(signature))
    body = caption[:-len(signature)].rstrip()[:body_limit]
    last_open = body.rfind("<")
    if last_open > body.rfind(">"):
        body = body[:last_open]
    if body.count("<b>") > body.count("</b>"):
        body += "</b>"
    if body.count("<i>") > body.count("</i>"):
        body += "</i>"
    return body + signature


def publish_photo(path, caption):
    token = os.environ.get("BOT_TOKEN", "").strip()
    channel = os.environ.get("CHANNEL_ID", "").strip()
    if not token or not channel:
        raise RuntimeError("Для публикации шага 5 нужны BOT_TOKEN и CHANNEL_ID.")
    try:
        with open(path, "rb") as photo:
            result = requests.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={"chat_id": channel, "caption": _caption_with_signature(caption), "parse_mode": "HTML"},
                files={"photo": photo}, timeout=90,
            ).json()
        if not result.get("ok"):
            print(f"Telegram sendPhoto вернул ошибку: {result}")
        return bool(result.get("ok"))
    except (OSError, requests.RequestException, ValueError) as exc:
        print(f"Не удалось отправить фото в Telegram: {exc}")
        return False
