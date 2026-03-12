#!/bin/bash
# Read stdin, save to temp file, run notify script in background
TMPFILE=$(mktemp /tmp/mail_notify_XXXXXX.eml)
cat > "$TMPFILE"
/usr/local/bin/mail_notify.py < "$TMPFILE" && rm -f "$TMPFILE" &
disown
exit 0
