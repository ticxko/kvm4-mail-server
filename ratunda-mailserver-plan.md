# Ratunda Mail Server — Project Plan & Conversation Summary

> **Domain:** `ratunda.id`
> **VPS Provider:** Hostinger (Ubuntu 22.04/24.04)
> **Goal:** Self-hosted mail server for `oliver@ratunda.id`, with `hello@ratunda.id` remaining on Hostinger mail, plus Telegram notifications on incoming mail.

---

## Context & Decisions Made

| Question | Decision |
|---|---|
| OS | Ubuntu 22.04/24.04 |
| Mail stack | Full stack: Postfix + Dovecot + Roundcube webmail |
| Domain ready? | Yes — `ratunda.id` with DNS access |
| `hello@ratunda.id` | Stay on Hostinger mail |
| `oliver@ratunda.id` | Self-hosted on VPS |
| Address format | Must be `@ratunda.id` (not subdomain) |
| VPS as MX gateway | Accepted — VPS will be in critical path for all `@ratunda.id` mail |
| Telegram bot token | Already have one |
| Notification fields | From (sender), Subject, Body preview (300 chars) |

---

## Final Architecture

```
Internet
    ↓
MX record: ratunda.id → VPS (Postfix on mail.ratunda.id)
    ↓
Postfix receives all @ratunda.id mail
    ↓
    ├── hello@ratunda.id  → relay to Hostinger SMTP (smtp.hostinger.com:587)
    └── oliver@ratunda.id → deliver to local Dovecot mailbox
                                ↓
                          Sieve filter
                                ↓
                          Python notify script
                                ↓
                          Telegram Bot API → Lastiko's Telegram
```

---

## Full Stack Components

| Component | Role |
|---|---|
| **Postfix** | SMTP — receives inbound, relays `hello@` to Hostinger, delivers `oliver@` locally |
| **Dovecot** | IMAP/POP3 — serves `oliver@` mailbox to mail clients |
| **Roundcube** | Webmail UI for `oliver@ratunda.id` |
| **SpamAssassin** | Spam filtering before delivery |
| **Nginx** | Reverse proxy for Roundcube |
| **Certbot** | Let's Encrypt TLS for `mail.ratunda.id` |
| **Sieve** | Dovecot plugin — triggers Telegram script on delivery |
| **Python script** | Parses email, sends Telegram notification |

---

## Implementation Phases

### Phase 1 — Base System Setup
- Set hostname: `mail.ratunda.id`
- `sudo hostnamectl set-hostname mail.ratunda.id`
- Update system: `sudo apt update && sudo apt upgrade -y`
- Install dependencies

### Phase 2 — Postfix
Configure `/etc/postfix/main.cf`:

```ini
myhostname = mail.ratunda.id
mydomain = ratunda.id
myorigin = $mydomain

virtual_mailbox_domains = ratunda.id
virtual_mailbox_base = /var/mail/vhosts
virtual_mailbox_maps = hash:/etc/postfix/vmailbox
virtual_minimum_uid = 100
virtual_uid_maps = static:5000
virtual_gid_maps = static:5000

transport_maps = hash:/etc/postfix/transport

# SASL relay to Hostinger
smtp_sasl_auth_enable = yes
smtp_sasl_password_maps = hash:/etc/postfix/sasl_passwd
smtp_sasl_security_options = noanonymous
smtp_tls_security_level = encrypt
```

`/etc/postfix/vmailbox`:
```
oliver@ratunda.id    ratunda.id/oliver/
```

`/etc/postfix/transport`:
```
hello@ratunda.id     relay:[smtp.hostinger.com]:587
oliver@ratunda.id    virtual:
```

`/etc/postfix/sasl_passwd`:
```
[smtp.hostinger.com]:587    hello@ratunda.id:HOSTINGER_PASSWORD
```

```bash
sudo postmap /etc/postfix/vmailbox
sudo postmap /etc/postfix/transport
sudo postmap /etc/postfix/sasl_passwd
sudo chmod 600 /etc/postfix/sasl_passwd /etc/postfix/sasl_passwd.db
sudo systemctl reload postfix
```

> ⚠️ **TODO:** Get Hostinger SMTP server address from hPanel → Email → Email Accounts → Configure

### Phase 3 — Dovecot

Install:
```bash
sudo apt install dovecot-core dovecot-imapd dovecot-sieve dovecot-managesieved -y
```

`/etc/dovecot/conf.d/auth-passwdfile.conf.ext`:
```ini
passdb {
  driver = passwd-file
  args = /etc/dovecot/users
}
userdb {
  driver = passwd-file
  args = /etc/dovecot/users
}
```

`/etc/dovecot/users`:
```
oliver@ratunda.id:{PLAIN}OLIVER_PASSWORD:5000:5000::/var/mail/vhosts/ratunda.id/oliver::
```

```bash
sudo mkdir -p /var/mail/vhosts/ratunda.id/oliver
sudo chown -R 5000:5000 /var/mail/vhosts
sudo systemctl restart dovecot
```

### Phase 4 — SSL/TLS (Let's Encrypt)
```bash
sudo apt install certbot -y
sudo certbot certonly --standalone -d mail.ratunda.id
```
Wire certs into Postfix and Dovecot configs.

### Phase 5 — Spam Filtering
```bash
sudo apt install spamassassin -y
```
Configure Postfix to pipe through SpamAssassin before delivery.

### Phase 6 — Roundcube Webmail
```bash
sudo apt install roundcube roundcube-core roundcube-mysql nginx php-fpm -y
```
Configure Nginx to serve Roundcube at `https://mail.ratunda.id`.

### Phase 7 — DNS Switch

Update DNS records:

| Type | Name | Value | Priority |
|---|---|---|---|
| A | `mail` | `YOUR_VPS_IP` | — |
| MX | `@` | `mail.ratunda.id` | 10 |
| MX | `@` | `hostinger-mx-server` | 20 (fallback during transition) |
| SPF TXT | `@` | `v=spf1 ip4:YOUR_VPS_IP include:hostinger.com ~all` | — |
| DMARC TXT | `_dmarc` | `v=DMARC1; p=none; rua=mailto:oliver@ratunda.id` | — |

> ⚠️ SPF must include **both** VPS IP and Hostinger since both servers send `@ratunda.id` mail.

---

## Telegram Notification Setup

### Dependencies
```bash
sudo apt install python3 python3-pip -y
pip3 install requests --break-system-packages
```

### Script — `/usr/local/bin/mail_notify.py`
```python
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
```

```bash
sudo chmod +x /usr/local/bin/mail_notify.py
```

### Sieve Filter — `/etc/dovecot/sieve/notify_telegram.sieve`
```sieve
require ["vnd.dovecot.pipe", "copy", "imapsieve"];
pipe :copy "mail_notify.py";
```

```bash
sievec /etc/dovecot/sieve/notify_telegram.sieve
```

### Dovecot Sieve Config — `/etc/dovecot/conf.d/90-sieve.conf`
```ini
plugin {
  sieve = /etc/dovecot/sieve/notify_telegram.sieve
  sieve_global_path = /etc/dovecot/sieve/notify_telegram.sieve
  sieve_extensions = +vnd.dovecot.pipe
  sieve_pipe_bin_dir = /usr/local/bin
}
```

### Get Your Telegram Chat ID
Visit in browser (after sending any message to your bot):
```
https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates
```
Look for `"chat": { "id": XXXXXXX }` — that number is your Chat ID.

---

## Responsibility Matrix

| | VPS (Postfix/Dovecot) | Hostinger |
|---|---|---|
| Receives `oliver@ratunda.id` | ✅ | ❌ |
| Receives `hello@ratunda.id` | Relays → | ✅ |
| Sends as `oliver@` | ✅ | ❌ |
| Sends as `hello@` | ❌ | ✅ |
| Telegram notification | ✅ (oliver only) | ❌ |
| Webmail (Roundcube) | ✅ (oliver only) | Hostinger panel |

---

## Testing Checklist

```bash
# 1. Test local delivery to oliver
echo "test" | mail -s "Test oliver" oliver@ratunda.id

# 2. Watch mail log for relay to hello@
sudo tail -f /var/log/mail.log

# 3. Test Telegram notification script directly
echo "From: test@example.com
Subject: Hello Test
Content-Type: text/plain

This is a test body." | python3 /usr/local/bin/mail_notify.py

# 4. Check mail score
# Visit https://www.mail-tester.com and send a test email to their address
```

---

## Recommended Implementation Order

1. Install & configure Postfix + Dovecot on VPS
2. Test routing without switching MX (direct IP delivery)
3. Install Roundcube + Nginx + SSL
4. Wire Telegram notification
5. Switch MX record to VPS
6. Monitor logs for 24–48 hrs

---

## Open TODOs Before Starting

- [ ] Confirm Hostinger SMTP server address (from hPanel)
- [ ] Note `hello@ratunda.id` Hostinger password for SASL relay
- [ ] Confirm VPS IP address
- [ ] Confirm port 25 is open on VPS (check with Hostinger support if needed)
- [ ] Set PTR/reverse DNS for VPS IP to `mail.ratunda.id` (Hostinger VPS panel)
- [ ] Fill in `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in notify script
