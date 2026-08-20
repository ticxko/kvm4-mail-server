#!/usr/bin/env python3
"""
Mayang inbox bridge — read-only IMAP reader for the Mayang work Gmail accounts.

Connects to Gmail over IMAP using per-account App Passwords (Gmail requires
2-Step Verification + an App Password; normal passwords won't work). Mailboxes
are opened READ-ONLY, so nothing is ever marked read, moved, or deleted.

Credentials live in a sidecar file (default ./.mayang.env, chmod 600), never in
this script or in git:

    MAYANG_POIESIS_USER=mayang.poiesis@gmail.com
    MAYANG_POIESIS_PASS=xxxxxxxxxxxxxxxx     # 16-char app password, no spaces
    MAYANG_RATUNDA_USER=mayang.ratunda@gmail.com
    MAYANG_RATUNDA_PASS=xxxxxxxxxxxxxxxx

Usage:
    mayang_imap.py --test                      # verify login + show mailbox counts
    mayang_imap.py --account ratunda --days 14 # list last 14 days (date|from|subject)
    mayang_imap.py --account all --from bca.co.id --days 30
    mayang_imap.py --account ratunda --grep "Anggi" --days 60 --full
"""
from __future__ import annotations

import argparse
import email
import imaplib
import os
import sys
from datetime import datetime, timedelta
from email.header import decode_header, make_header

HERE = os.path.dirname(os.path.abspath(__file__))
IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993

ACCOUNTS = {
    "poiesis": ("MAYANG_POIESIS_USER", "MAYANG_POIESIS_PASS"),
    "ratunda": ("MAYANG_RATUNDA_USER", "MAYANG_RATUNDA_PASS"),
}


def load_config() -> dict:
    cfg = dict(os.environ)
    env_file = os.environ.get("MAYANG_ENV_FILE", os.path.join(HERE, ".mayang.env"))
    if os.path.exists(env_file):
        with open(env_file) as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    cfg.setdefault(k.strip(), v.strip())
    return cfg


def dec(s) -> str:
    try:
        return str(make_header(decode_header(s or "")))
    except Exception:
        return s or ""


def connect(user: str, pw: str) -> imaplib.IMAP4_SSL:
    m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
    m.login(user, pw)
    return m


def plain_body(msg: email.message.Message, limit: int = 1500) -> str:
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
        return ""
    try:
        return msg.get_payload(decode=True).decode(
            msg.get_content_charset() or "utf-8", "replace"
        )[:limit]
    except Exception:
        return ""


def search_account(account: str, cfg: dict, days: int, frm: str | None,
                   grep: str | None, full: bool, limit: int) -> int:
    uk, pk = ACCOUNTS[account]
    user, pw = cfg.get(uk), cfg.get(pk)
    if not user or not pw:
        sys.stderr.write(f"  [{account}] missing creds ({uk}/{pk}) in .mayang.env\n")
        return 0
    try:
        m = connect(user, pw)
    except imaplib.IMAP4.error as exc:
        sys.stderr.write(f"  [{account}] login FAILED for {user}: {exc}\n")
        return 0
    try:
        m.select("INBOX", readonly=True)
        since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
        crit = ["SINCE", since]
        if frm:
            crit += ["FROM", frm]
        typ, data = m.search(None, *crit)
        ids = data[0].split()
        print(f"\n=== {account} ({user}) — {len(ids)} msg in last {days}d"
              + (f", from~{frm}" if frm else "") + " ===")
        shown = 0
        for mid in reversed(ids):
            if shown >= limit:
                print(f"  … {len(ids) - shown} more (raise --limit)")
                break
            typ, msgdata = m.fetch(mid, "(RFC822)")
            msg = email.message_from_bytes(msgdata[0][1])
            subj, sender = dec(msg.get("Subject")), dec(msg.get("From"))
            date = msg.get("Date", "")
            body = plain_body(msg) if (full or grep) else ""
            if grep and grep.lower() not in (subj + " " + sender + " " + body).lower():
                continue
            print(f"  {date[:25]:25} | {sender[:34]:34} | {subj[:50]}")
            if full:
                snippet = " ".join(body.split())[:400]
                print(f"      {snippet}")
            shown += 1
        return len(ids)
    finally:
        try:
            m.logout()
        except Exception:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", choices=[*ACCOUNTS, "all"], default="all")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--from", dest="frm", help="filter by sender (IMAP FROM)")
    ap.add_argument("--grep", help="case-insensitive filter over from+subject+body")
    ap.add_argument("--full", action="store_true", help="print a body snippet")
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--test", action="store_true",
                    help="just verify login + INBOX message count")
    args = ap.parse_args()

    cfg = load_config()
    accounts = list(ACCOUNTS) if args.account == "all" else [args.account]

    if args.test:
        ok = True
        for a in accounts:
            uk, pk = ACCOUNTS[a]
            user, pw = cfg.get(uk), cfg.get(pk)
            if not user or not pw:
                print(f"  [{a}] NO CREDS — set {uk}/{pk} in .mayang.env")
                ok = False
                continue
            try:
                m = connect(user, pw)
                typ, data = m.select("INBOX", readonly=True)
                print(f"  [{a}] OK  {user}  (INBOX: {data[0].decode()} msgs)")
                m.logout()
            except Exception as exc:
                print(f"  [{a}] FAIL {user}: {exc}")
                ok = False
        return 0 if ok else 1

    for a in accounts:
        search_account(a, cfg, args.days, args.frm, args.grep, args.full, args.limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
