require ["vnd.dovecot.pipe", "copy", "fileinto"];

# File DMARC reports into DMARC folder silently (no Telegram notification)
if address :contains "from" "dmarc" {
    fileinto "DMARC";
    stop;
}

# Telegram notification for all other mail
pipe :copy "mail_notify_wrapper.sh";
