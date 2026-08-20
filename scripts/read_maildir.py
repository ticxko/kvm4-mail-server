#!/usr/bin/env python3
"""
Read a local Maildir on kvm4 (read-only) — used to inspect mail forwarded from
the Mayang Gmail accounts into mayang@ratunda.id.

Maildirs are owned by vmail, so run under sudo:
    sudo /usr/bin/python3 read_maildir.py --list --limit 15
    sudo /usr/bin/python3 read_maildir.py --code          # extract Gmail forwarding code
    sudo /usr/bin/python3 read_maildir.py --grep BCA --full
"""
from __future__ import annotations

import argparse
import mailbox
import re
import sys
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

DEFAULT_PATH = "/var/mail/vhosts/ratunda.id/mayang"


def dec(s) -> str:
    try:
        return str(make_header(decode_header(s or "")))
    except Exception:
        return s or ""


def body(msg, limit: int = 2000) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(
                part.get("Content-Disposition", "")
            ):
                try:
                    return part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", "replace"
                    )[:limit]
                except Exception:
                    continue
        # fall back to HTML stripped
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                try:
                    raw = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", "replace"
                    )
                    return re.sub(r"<[^>]+>", " ", raw)[:limit]
                except Exception:
                    continue
        return ""
    try:
        return msg.get_payload(decode=True).decode(
            msg.get_content_charset() or "utf-8", "replace"
        )[:limit]
    except Exception:
        return ""


def msgs(path: str):
    md = mailbox.Maildir(path, factory=None, create=False)
    out = []
    for key, m in md.iteritems():
        try:
            dt = parsedate_to_datetime(m.get("Date"))
        except Exception:
            dt = None
        out.append((dt, m))
    out.sort(key=lambda x: (x[0] is not None, x[0]), reverse=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=DEFAULT_PATH)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--grep")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--code", action="store_true",
                    help="extract Gmail forwarding confirmation code(s)")
    args = ap.parse_args()

    items = msgs(args.path)

    if args.code:
        found = False
        for dt, m in items:
            frm = dec(m.get("From"))
            if "forwarding-noreply@google.com" not in frm.lower():
                continue
            text = dec(m.get("Subject")) + "\n" + body(m)
            codes = re.findall(r"\b(\d{9,10})\b", text)
            links = re.findall(r"https://mail[^\s\"'>]+", text)
            print(f"From: {frm}\nDate: {dt}\nSubject: {dec(m.get('Subject'))}")
            if codes:
                print(f"  >> confirmation code: {codes[0]}")
            for ln in links[:2]:
                print(f"  >> verify link: {ln}")
            found = True
        if not found:
            print("No Gmail forwarding-confirmation email found yet.")
        return 0

    shown = 0
    for dt, m in items:
        if shown >= args.limit:
            break
        frm, subj = dec(m.get("From")), dec(m.get("Subject"))
        b = body(m) if (args.full or args.grep) else ""
        if args.grep and args.grep.lower() not in (frm + " " + subj + " " + b).lower():
            continue
        ds = dt.strftime("%Y-%m-%d %H:%M") if dt else "????"
        print(f"{ds} | {frm[:34]:34} | {subj[:54]}")
        if args.full:
            print("    " + " ".join(b.split())[:500])
        shown += 1
    if shown == 0:
        print("(mailbox empty or nothing matched)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
