#!/usr/bin/env python3
import sys
import email
import requests
import datetime

TELEGRAM_BOT_TOKEN = "YOUR_BOT_TOKEN_HERE"
TELEGRAM_CHAT_ID   = "YOUR_CHAT_ID_HERE"
BODY_PREVIEW_CHARS = 300

def send_telegram(message: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML"
    }
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        sys.stderr.write(f"Telegram error: {e}\n")

def extract_body(msg):
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            cd = str(part.get("Content-Disposition", ""))
            if ct == "text/plain" and "attachment" not in cd:
                try:
                    body = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                    break
                except Exception:
                    pass
    else:
        try:
            body = msg.get_payload(decode=True).decode(
                msg.get_content_charset() or "utf-8", errors="replace"
            )
        except Exception:
            body = "(unable to decode body)"
    return body.strip()

def main():
    raw = sys.stdin.buffer.read()
    msg = email.message_from_bytes(raw)

    sender  = msg.get("From", "(unknown sender)")
    subject = msg.get("Subject", "(no subject)")
    now     = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    body    = extract_body(msg)
    preview = body[:BODY_PREVIEW_CHARS] + ("…" if len(body) > BODY_PREVIEW_CHARS else "")

    notification = (
        f"📬 <b>New Email</b>\n\n"
        f"🕐 <b>Time:</b> {now}\n"
        f"👤 <b>From:</b> {sender}\n"
        f"📝 <b>Subject:</b> {subject}\n\n"
        f"💬 <b>Preview:</b>\n{preview}"
    )
    send_telegram(notification)

if __name__ == "__main__":
    main()
