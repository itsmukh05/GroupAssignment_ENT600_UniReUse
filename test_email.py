"""Check your email settings from the terminal:  python test_email.py you@example.com
(The same test is a button on the site: Admin > Email setup > Save & send test.)"""
import sys

import app   # loads .env and the database settings
import mailer

if len(sys.argv) < 2:
    sys.exit("Usage: python test_email.py recipient@example.com")
cfg = mailer.get_config()
if not mailer.is_configured(cfg):
    sys.exit("Email is not set up yet. Use Admin > Email setup on the site, or fill SMTP_* in .env.")
ok, err = mailer.send(sys.argv[1], "UniReUse test email", "If you can read this, UniReUse email works.", cfg=cfg)
print("Sent! Check the inbox (and Spam)." if ok else f"Failed: {err}")
