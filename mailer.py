"""Sending email (verification codes) - standalone, no Flask.

Settings are read from the database (saved on the Admin > Email setup page) and fall back to
SMTP_* values in .env. This file only handles email, so editing it cannot affect the rest of the app.
"""
import os
import smtplib
import socket
import sqlite3
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

DB_PATH = None
SITE_NAME = "UniReUse"

# Values that mean "the user never filled this in" (e.g. copied straight from an example file).
PLACEHOLDERS = ("your.gmail", "your.email", "xxxx", "example.com", "yourname", "change-me", "your-email")

PROVIDERS = {
    "gmail": {"label": "Gmail", "host": "smtp.gmail.com", "port": 587, "mode": "starttls",
              "help": "Turn on 2-Step Verification in your Google account, then create an App password "
                      "(Google Account > Security > App passwords). Paste the 16-letter code as the password. "
                      "Your normal Gmail password will NOT work."},
    "outlook": {"label": "Outlook / Microsoft 365", "host": "smtp.office365.com", "port": 587, "mode": "starttls",
                "help": "Use your full Outlook address and password. If login is rejected, SMTP AUTH may be "
                        "disabled for the account (common with school accounts) - use Gmail or Brevo instead."},
    "yahoo": {"label": "Yahoo Mail", "host": "smtp.mail.yahoo.com", "port": 587, "mode": "starttls",
              "help": "Create an App password in Yahoo Account Security and use it as the password."},
    "brevo": {"label": "Brevo (free tier)", "host": "smtp-relay.brevo.com", "port": 587, "mode": "starttls",
              "help": "Create a free Brevo account > SMTP & API > SMTP. Username is your Brevo login, password is the SMTP key."},
    "custom": {"label": "Other / custom SMTP", "host": "", "port": 587, "mode": "starttls",
               "help": "Enter the SMTP details from your email provider."},
}


def configure(db_path, site_name="UniReUse"):
    global DB_PATH, SITE_NAME
    DB_PATH, SITE_NAME = db_path, site_name


# ---------------------------------------------------------------- configuration
def _db_settings():
    if not DB_PATH or not os.path.exists(DB_PATH):
        return {}
    try:
        con = sqlite3.connect(DB_PATH)
        try:
            return dict(con.execute("SELECT key, value FROM settings WHERE key LIKE 'smtp_%'").fetchall())
        finally:
            con.close()
    except sqlite3.Error:
        return {}


def get_config():
    db, env = _db_settings(), os.environ

    def pick(db_key, env_key, default=""):
        v = db.get(db_key)
        return v if v not in (None, "") else env.get(env_key, default)

    try:
        port = int(pick("smtp_port", "SMTP_PORT", "587") or 587)
    except ValueError:
        port = 587
    user = pick("smtp_user", "SMTP_USER").strip()
    mode = db.get("smtp_mode")
    if not mode:
        if env.get("SMTP_SSL") == "1" or port == 465:
            mode = "ssl"
        elif env.get("SMTP_STARTTLS", "1") == "0":
            mode = "none"
        else:
            mode = "starttls"
    host = pick("smtp_host", "SMTP_HOST").strip()
    return {"host": host, "port": port, "user": user, "password": pick("smtp_password", "SMTP_PASSWORD"),
            "sender": (pick("smtp_from", "SMTP_FROM") or user).strip(), "mode": mode,
            "source": "admin page" if db.get("smtp_host") else ("env file" if host else "none")}


def _placeholder(v):
    v = (v or "").lower()
    return any(p in v for p in PLACEHOLDERS)


def is_configured(cfg=None):
    cfg = cfg or get_config()
    if not cfg["host"] or _placeholder(cfg["host"]) or _placeholder(cfg["user"]) or _placeholder(cfg["password"]):
        return False
    return not cfg["user"] or bool(cfg["password"])


def save_config(values):
    """values: host, port, user, password (blank = keep old), sender, mode."""
    con = sqlite3.connect(DB_PATH)
    try:
        for k, v in values.items():
            if k == "password" and not v:
                continue
            con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        ("smtp_" + k, str(v).strip() if k != "password" else str(v)))
        con.commit()
    finally:
        con.close()


# ---------------------------------------------------------------- sending
def friendly_error(e, cfg):
    host, port = cfg["host"], cfg["port"]
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return (f"The mail server rejected the username/password (code {e.smtp_code}). "
                "For Gmail you must use an App password (needs 2-Step Verification), not your normal password. "
                "For Outlook/school accounts, SMTP login may be switched off by the administrator.")
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return "The mail server refused the recipient address. Check that the student email is spelled correctly."
    if isinstance(e, smtplib.SMTPSenderRefused):
        return "The mail server refused the 'From' address. It must be the same address you log in with."
    if isinstance(e, smtplib.SMTPNotSupportedError):
        return "The server does not support that security mode. Try port 465 with SSL, or port 587 with STARTTLS."
    if isinstance(e, socket.gaierror):
        return f"Cannot find the mail server '{host}'. Check the host name and your internet connection."
    if isinstance(e, (ConnectionRefusedError, TimeoutError, socket.timeout, smtplib.SMTPServerDisconnected)):
        return (f"Could not connect to {host}:{port}. Your internet, firewall or campus Wi-Fi may block outgoing email - "
                "try another network, or port 465 with SSL.")
    if isinstance(e, ssl.SSLError):
        return "The secure connection failed. Try the other security mode (SSL vs STARTTLS) for this port."
    if isinstance(e, smtplib.SMTPException):
        return f"Mail server error: {e}"
    return f"{type(e).__name__}: {e}"


def send(to, subject, text, html=None, cfg=None):
    """Returns (ok, error_message)."""
    cfg = cfg or get_config()
    if not is_configured(cfg):
        return False, "Email is not set up yet."
    password = cfg["password"]
    if "gmail" in cfg["host"] or "googlemail" in cfg["host"]:
        password = password.replace(" ", "")          # Google shows app passwords in groups of 4
    sender = cfg["sender"] or cfg["user"] or "no-reply@unireuse.local"
    msg = EmailMessage()
    msg["Subject"], msg["To"] = subject, to
    msg["From"] = formataddr((SITE_NAME, sender))
    msg["Reply-To"] = sender
    msg["Date"] = formatdate(localtime=True)                      # strict school mail filters expect these
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1] or "unireuse.local")
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        ctx = ssl.create_default_context()
        smtp = (smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=20, context=ctx) if cfg["mode"] == "ssl"
                else smtplib.SMTP(cfg["host"], cfg["port"], timeout=20))
        with smtp as s:
            s.ehlo()
            if cfg["mode"] == "starttls":
                s.starttls(context=ctx)
                s.ehlo()
            if cfg["user"] and password:
                s.login(cfg["user"], password)
            s.send_message(msg)
        return True, None
    except Exception as e:  # noqa: BLE001 - turned into a readable message for the admin
        return False, friendly_error(e, cfg)
