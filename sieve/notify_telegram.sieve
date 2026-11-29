require ["vnd.dovecot.pipe", "copy", "fileinto", "mailbox"];

# File DMARC reports into DMARC folder silently (no Telegram notification)
# :create makes the folder on first use; without it fileinto fails and the report falls back to INBOX
if address :contains "from" "dmarc" {
    fileinto :create "DMARC";
    stop;
}

# Telegram notification for all other mail
pipe :copy "mail_notify_wrapper.sh";
