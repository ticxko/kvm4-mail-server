#!/bin/bash
# Dovecot Sieve pipe wrapper: saves email to temp file, runs notify in background
LOG=/var/log/mail_notify.log

TMPFILE=$(mktemp --tmpdir=/var/tmp mail_notify_XXXXXX.eml)
if [ $? -ne 0 ]; then
    echo "$(date '+%F %T') ERROR: mktemp failed" >> "$LOG"
    exit 0  # exit 0 so Sieve doesn't treat this as delivery failure
fi

cat > "$TMPFILE"

(
    /usr/local/bin/mail_notify.py < "$TMPFILE" >> "$LOG" 2>&1
    STATUS=$?
    if [ $STATUS -ne 0 ]; then
        echo "$(date '+%F %T') ERROR: mail_notify.py exited with status $STATUS" >> "$LOG"
    else
        echo "$(date '+%F %T') OK: notification sent" >> "$LOG"
    fi
    rm -f "$TMPFILE"
) &
disown

exit 0
