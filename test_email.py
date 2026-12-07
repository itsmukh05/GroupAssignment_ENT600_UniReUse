"""Check your email settings:  python test_email.py you@example.com"""
import sys

import app

if len(sys.argv) < 2:
    sys.exit("Usage: python test_email.py recipient@example.com")
if not app.smtp_configured():
    sys.exit("SMTP_HOST is not set. Copy .env.example to .env and fill it in first.")
ok, err = app.send_email(sys.argv[1], "UniReUse test email", "If you can read this, UniReUse email works.")
print("✅ Sent! Check the inbox (and Spam)." if ok else f"❌ Failed: {err}")
