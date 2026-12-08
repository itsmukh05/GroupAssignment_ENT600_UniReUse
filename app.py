"""UniReUse v2 - campus-only second-hand marketplace (Flask + SQLite).

Deal flow
---------
Available --(buy now | offer accepted | counter accepted | swap accepted)--> Deal
Deal      --(either side cancels, with a reason)-------------------------> Available (back on the dashboard)
Deal items are hidden from the dashboard; only the seller and the buyer can see them ("My List").
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import urllib.request
from datetime import datetime, timedelta
from functools import wraps
from html import escape as html_escape

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

# Settings & helper modules (each can be edited on its own - see README "Which file to edit").
import config                      # campus lists, allowed email domains, colour presets   (loads .env)
import deals as dl                 # progress steps + meet-up time rules
import mailer                      # sending the verification email
import media as md                 # chat photo/video validation
from config import (ALLOWED_DOMAINS, ALLOW_ANY_EMAIL, CATEGORIES, CONDITIONS, DEFAULT_THEME, LOCATIONS,
                    PAYMENT_METHODS, THEME_PRESETS, TYPES)

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "unireuse.db")
UPLOAD_DIR = os.path.join(BASE, "static", "uploads")            # public listing photos
CHAT_DIR = os.path.join(BASE, "chat_media")                     # private chat photos/videos (not under /static)
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(CHAT_DIR, exist_ok=True)
FMT = "%Y-%m-%d %H:%M:%S"
SITE_NAME = "UniReUse"
mailer.configure(DB_PATH, SITE_NAME)

app = Flask(__name__)


def get_secret_key():
    """Use SECRET_KEY from .env if set; otherwise create a random one once and keep it,
    so every computer running UniReUse gets its own key and logins survive restarts."""
    key = os.environ.get("SECRET_KEY")
    if key and key != "change-me-to-a-long-random-string":
        return key
    path = os.path.join(BASE, ".secret_key")
    try:
        with open(path, encoding="utf-8") as f:
            saved = f.read().strip()
        if saved:
            return saved
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(key)
    except OSError:
        pass  # read-only folder: key lasts for this run only
    return key


app.config["SECRET_KEY"] = get_secret_key()
app.config["MAX_CONTENT_LENGTH"] = md.MAX_REQUEST_BYTES
ALLOWED_EXT = {"png", "jpg", "jpeg", "webp", "gif"}


# ================================================================ database
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    db = g.pop("db", None)
    if db:
        db.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT, email TEXT UNIQUE, password_hash TEXT,
  college TEXT, verified INTEGER DEFAULT 0, is_admin INTEGER DEFAULT 0,
  code TEXT, code_expires TEXT, code_sent TEXT, attempts INTEGER DEFAULT 0, created TEXT);
CREATE TABLE IF NOT EXISTS listings(
  id INTEGER PRIMARY KEY, seller_id INTEGER, title TEXT, description TEXT,
  price REAL DEFAULT 0, category TEXT, condition TEXT, location TEXT,
  type TEXT DEFAULT 'sell', status TEXT DEFAULT 'Available',
  is_bundle INTEGER DEFAULT 0, expires_at TEXT, image TEXT,
  exchange_for TEXT, allow_swap INTEGER DEFAULT 0,
  buyer_id INTEGER, deal_price REAL, deal_kind TEXT, swap_with INTEGER, deal_at TEXT,
  views INTEGER DEFAULT 0, created TEXT);
CREATE TABLE IF NOT EXISTS bundle_items(
  id INTEGER PRIMARY KEY, listing_id INTEGER, name TEXT, price REAL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, listing_id INTEGER, sender_id INTEGER, receiver_id INTEGER,
  body TEXT, kind TEXT DEFAULT 'text', offer_id INTEGER, is_read INTEGER DEFAULT 0, created TEXT);
CREATE TABLE IF NOT EXISTS offers(
  id INTEGER PRIMARY KEY, listing_id INTEGER, buyer_id INTEGER,
  kind TEXT DEFAULT 'price',            -- price | swap
  amount REAL DEFAULT 0,                -- buyer's offered price, or top-up for a swap
  swap_listing_id INTEGER, note TEXT,
  status TEXT DEFAULT 'pending',        -- pending | countered | accepted | rejected | withdrawn | cancelled
  counter_amount REAL, reason TEXT, created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS favorites(
  user_id INTEGER, listing_id INTEGER, PRIMARY KEY(user_id, listing_id));
CREATE TABLE IF NOT EXISTS reports(
  id INTEGER PRIMARY KEY, listing_id INTEGER, reporter_id INTEGER,
  reason TEXT, resolved INTEGER DEFAULT 0, created TEXT);
CREATE TABLE IF NOT EXISTS deals(                 -- one row per transaction (swaps link two listings)
  id INTEGER PRIMARY KEY, listing_id INTEGER, swap_listing_id INTEGER, seller_id INTEGER, buyer_id INTEGER,
  price REAL DEFAULT 0, kind TEXT, status TEXT DEFAULT 'active',       -- active | completed | cancelled
  pay_method TEXT, meet_at TEXT, meet_place TEXT, meet_note TEXT, meet_by INTEGER,
  meet_status TEXT DEFAULT 'none',                                     -- none | proposed | confirmed
  seller_confirmed_at TEXT, buyer_confirmed_at TEXT, completed_at TEXT,
  cancel_reason TEXT, cancelled_by INTEGER, created TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""

MIGRATIONS = {  # lets a database created by an older version upgrade in place
    "users": [("code_expires", "TEXT"), ("code_sent", "TEXT"), ("attempts", "INTEGER DEFAULT 0"),
              ("theme", "TEXT"), ("mail_status", "TEXT"), ("mail_error", "TEXT"), ("mail_at", "TEXT")],
    "listings": [("allow_swap", "INTEGER DEFAULT 0"), ("buyer_id", "INTEGER"), ("deal_price", "REAL"),
                 ("deal_kind", "TEXT"), ("swap_with", "INTEGER"), ("deal_at", "TEXT"), ("deal_id", "INTEGER")],
    "messages": [("kind", "TEXT DEFAULT 'text'"), ("offer_id", "INTEGER"), ("is_read", "INTEGER DEFAULT 0"),
                 ("media", "TEXT"), ("media_type", "TEXT")],
}


def now():
    return datetime.now().strftime(FMT)


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    first_run_of_deals = not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deals'").fetchone()
    db.executescript(SCHEMA)
    for table, cols in MIGRATIONS.items():
        have = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
        for col, decl in cols:
            if col not in have:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    if first_run_of_deals:
        legacy_upgrade(db)
    if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed(db)
    db.commit()
    db.close()


def legacy_upgrade(db):
    """Runs once when an older database (v1/v2) is opened by this version."""
    db.execute("UPDATE listings SET status='Available' WHERE status IN ('Reserved','Sold')")   # v1 statuses
    for l in db.execute("SELECT * FROM listings WHERE status='Deal' ORDER BY id").fetchall():
        if db.execute("SELECT deal_id FROM listings WHERE id=?", (l["id"],)).fetchone()[0]:
            continue                                  # partner of a swap we already converted
        main, partner = l, None
        if l["swap_with"]:
            partner = db.execute("SELECT * FROM listings WHERE id=?", (l["swap_with"],)).fetchone()
            acc = db.execute("SELECT listing_id FROM offers WHERE status='accepted' AND listing_id IN (?,?) ORDER BY id DESC LIMIT 1",
                             (l["id"], l["swap_with"])).fetchone()
            if acc and acc[0] == l["swap_with"]:
                main, partner = partner, l
        did = db.execute("INSERT INTO deals(listing_id,swap_listing_id,seller_id,buyer_id,price,kind,status,meet_status,created) "
                         "VALUES(?,?,?,?,?,?,'active','none',?)",
                         (main["id"], partner["id"] if partner else None, main["seller_id"], main["buyer_id"],
                          main["deal_price"] or 0, main["deal_kind"] or "offer", main["deal_at"] or now())).lastrowid
        db.execute("UPDATE listings SET deal_id=? WHERE id IN (?,?)", (did, main["id"], partner["id"] if partner else main["id"]))


def seed(db):
    """Demo data so the prototype looks alive on first run."""
    for n, e, p, c, adm in [
        ("Admin UniReUse", "admin@student.uitm.edu.my", "admin123", "Main Gate", 1),
        ("Aisyah Rahman", "aisyah@student.uitm.edu.my", "demo123", "Kolej Mawar", 0),
        ("Imran Astura", "imran@student.uitm.edu.my", "demo123", "Kolej Perdana", 0),
        ("Farhan Danish", "farhan@student.uitm.edu.my", "demo123", "Kolej Seroja", 0),
    ]:
        db.execute("INSERT INTO users(name,email,password_hash,college,verified,is_admin,created) VALUES(?,?,?,?,1,?,?)",
                   (n, e, generate_password_hash(p), c, adm, now()))
    rows = [  # seller, title, desc, price, cat, cond, loc, type, swap_ok, exchange_for
        (2, "Standing fan 16\"", "3-speed, oscillating. Works perfectly, used 1 semester.", 25, "Appliances", "Good", "Kolej Mawar", "sell", 1, "Kettle or desk lamp"),
        (3, "Data Structures & Algorithms textbook", "Cormen 3rd edition, few highlights.", 40, "Textbooks", "Good", "Main Library", "sell", 0, None),
        (4, "Electric kettle 1.5L", "Boils fast, no rust. Giving away as I graduate.", 0, "Hostel Essentials", "Like new", "Kolej Seroja", "free", 0, None),
        (2, "White lab coat (size M)", "Washed, no stains. Happy to swap for a scientific calculator.", 0, "Lab & Study Gear", "Good", "Faculty of Computer Science & Maths (FSKM)", "exchange", 1, "Scientific calculator"),
        (3, "Study table + chair", "Foldable table with ergonomic chair.", 60, "Furniture", "Fair", "Kolej Perdana", "sell", 1, "Bookshelf"),
        (4, "Casio FX-570EX calculator", "Original, includes cover.", 35, "Electronics", "Like new", "Student Centre / Cafeteria", "sell", 1, "Lab coat"),
    ]
    for s, t, d, p, c, cond, loc, ty, sw, ex in rows:
        db.execute("INSERT INTO listings(seller_id,title,description,price,category,condition,location,type,allow_swap,exchange_for,created)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?,?)", (s, t, d, p, c, cond, loc, ty, sw, ex, now()))
    soon = (datetime.now() + timedelta(days=6)).strftime(FMT)
    cur = db.execute("INSERT INTO listings(seller_id,title,description,price,category,condition,location,type,is_bundle,expires_at,created)"
                     " VALUES(2,'Move-Out Bundle: complete hostel set','Graduating! Everything must go before I move out.',"
                     "70,'Hostel Essentials','Good','Kolej Mawar','sell',1,?,?)", (soon, now()))
    for name, price in [("Mini fridge", 120), ("Storage boxes x3", 15), ("Extension cable", 8), ("Bedside lamp", 10)]:
        db.execute("INSERT INTO bundle_items(listing_id,name,price) VALUES(?,?,?)", (cur.lastrowid, name, price))
    # a demo negotiation on the fan: Imran (3) -> Aisyah (2)
    add_msg(db, 1, 3, 2, "Hi! Is the fan still available?")
    db.execute("INSERT INTO offers(listing_id,buyer_id,kind,amount,status,created,updated) VALUES(1,3,'price',20,'pending',?,?)", (now(), now()))
    add_msg(db, 1, 3, 2, "Offer: RM20", "offer", 1)
    # a demo deal already in progress: Aisyah (2) buys Farhan's (4) calculator; Farhan proposed a meet-up
    tomorrow = (datetime.now() + timedelta(days=1)).replace(hour=15, minute=30, second=0, microsecond=0).strftime(FMT)
    db.execute("INSERT INTO offers(listing_id,buyer_id,kind,amount,status,created,updated) VALUES(6,2,'price',30,'accepted',?,?)", (now(), now()))
    oid = db.execute("SELECT MAX(id) FROM offers").fetchone()[0]
    did = db.execute("INSERT INTO deals(listing_id,seller_id,buyer_id,price,kind,status,pay_method,meet_at,meet_place,meet_note,meet_by,meet_status,created) "
                     "VALUES(6,4,2,30,'offer','active','Cash at meet-up',?,'Student Centre / Cafeteria','By the main cafeteria entrance',4,'proposed',?)",
                     (tomorrow, now())).lastrowid
    db.execute("UPDATE listings SET status='Deal', buyer_id=2, deal_price=30, deal_kind='offer', deal_at=?, deal_id=? WHERE id=6", (now(), did))
    add_msg(db, 6, 2, 4, "Offer: RM30", "offer", oid)
    add_msg(db, 6, 4, 2, "🤝 Offer accepted - deal made (RM30). Next: agree a meet-up time in the progress panel.", "system")
    add_msg(db, 6, 4, 2, f"📅 Farhan Danish proposed a meet-up: {dl.fmt_dt(tomorrow)} at Student Centre / Cafeteria. Open the progress panel to accept or suggest another time.", "system")


# ================================================================ helpers
@app.before_request
def load_user():
    g.user = None
    uid = session.get("uid")
    if uid:
        g.user = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not g.user:
            if request.path.startswith("/api/"):
                return jsonify(error="login required"), 401
            flash("Please log in first.", "warn")
            return redirect(url_for("login", next=request.path))
        if not g.user["verified"]:
            return redirect(url_for("verify"))
        return f(*a, **kw)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not g.user or not g.user["is_admin"]:
            abort(403)
        return f(*a, **kw)
    return wrapper


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.before_request
def check_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf") or request.headers.get("X-CSRF-Token")
        expected = session.get("csrf")
        if not sent or not expected or not secrets.compare_digest(sent, expected):
            abort(400, "Invalid form token. Refresh the page and try again.")


def safe_next(default):
    n = request.form.get("next") or ""
    return n if n.startswith("/") and not n.startswith("//") else default


def save_image(file):
    if not file or not file.filename:
        return None
    ext = file.filename.rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_EXT:
        return None
    name = f"{secrets.token_hex(8)}_{secure_filename(file.filename)}"
    file.save(os.path.join(UPLOAD_DIR, name))
    return name


def time_left(expires):
    if not expires:
        return None
    delta = datetime.strptime(expires, FMT) - datetime.now()
    if delta.total_seconds() <= 0:
        return "Expired"
    d, h = delta.days, delta.seconds // 3600
    return f"{d}d {h}h left" if d else f"{h}h left"


def expire_bundles():
    get_db().execute("UPDATE listings SET status='Expired' WHERE is_bundle=1 AND expires_at<? AND status='Available'", (now(),))
    get_db().commit()


def money(v):
    v = v or 0
    return f"RM{v:,.0f}" if float(v) == int(v) else f"RM{v:,.2f}"


app.jinja_env.globals.update(csrf_token=csrf_token, CATEGORIES=CATEGORIES, TYPES=TYPES,
                             time_left=time_left, CONDITIONS=CONDITIONS, LOCATIONS=LOCATIONS)
app.jinja_env.filters["rm"] = money
app.jinja_env.filters["fmt_dt"] = dl.fmt_dt
app.jinja_env.filters["rel_time"] = dl.rel_time
app.jinja_env.globals.update(
    PAYMENT_METHODS=PAYMENT_METHODS, HOURS=list(range(1, 13)), MINUTES=list(range(0, 60, 5)),
    MAX_IMAGE_MB=md.MAX_IMAGE_MB, MAX_VIDEO_MB=md.MAX_VIDEO_MB, SITE_NAME=SITE_NAME,
    offer_progress=dl.offer_progress, today_iso=lambda: datetime.now().strftime("%Y-%m-%d"))


@app.template_filter("is_new")
def is_new(created):
    try:
        return (datetime.now() - datetime.strptime(created, FMT)).days < 3
    except (TypeError, ValueError):
        return False


@app.context_processor
def inject_globals():
    """Values every page needs: saved colour theme, the My List counter and email status."""
    theme, count = None, 0
    u = g.get("user")
    if u:
        try:
            theme = json.loads(u["theme"]) if u["theme"] else None
        except (ValueError, TypeError):
            theme = None
        if u["verified"]:
            db, me = get_db(), u["id"]
            count = db.execute("SELECT COUNT(*) FROM deals WHERE status='active' AND (seller_id=? OR buyer_id=?)", (me, me)).fetchone()[0]
            count += db.execute("SELECT COUNT(*) FROM offers o JOIN listings l ON l.id=o.listing_id WHERE o.status IN ('pending','countered') "
                                "AND (o.buyer_id=? OR l.seller_id=?)", (me, me)).fetchone()[0]
    return dict(user_theme=theme, mylist_count=count, THEME_PRESETS=THEME_PRESETS, DEFAULT_THEME=DEFAULT_THEME,
                email_ready=mailer.is_configured())


def add_msg(db, lid, sender, receiver, body, kind="text", offer_id=None):
    db.execute("INSERT INTO messages(listing_id,sender_id,receiver_id,body,kind,offer_id,is_read,created) VALUES(?,?,?,?,?,?,0,?)",
               (lid, sender, receiver, body[:1000], kind, offer_id, now()))


def get_listing(db, lid):
    return db.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()


def get_deal(db, did):
    return db.execute("SELECT * FROM deals WHERE id=?", (did,)).fetchone() if did else None


def user_name(db, uid):
    r = db.execute("SELECT name FROM users WHERE id=?", (uid,)).fetchone()
    return r["name"] if r else "Someone"


def deal_view(db, d):
    """A deal plus everything a template needs to draw it (names, titles, progress)."""
    v = dict(d)
    main = get_listing(db, d["listing_id"])
    sw = get_listing(db, d["swap_listing_id"]) if d["swap_listing_id"] else None
    v.update(seller_name=user_name(db, d["seller_id"]), buyer_name=user_name(db, d["buyer_id"]),
             title=main["title"] if main else "(removed)", location=main["location"] if main else "",
             swap_title=sw["title"] if sw else None, progress=dl.deal_progress(d))
    return v


def enrich_offer(db, o):
    d = dict(o)
    d["buyer_name"] = db.execute("SELECT name FROM users WHERE id=?", (o["buyer_id"],)).fetchone()["name"]
    sw = get_listing(db, o["swap_listing_id"]) if o["swap_listing_id"] else None
    d["swap_title"] = sw["title"] if sw else None
    d["swap_price"] = sw["price"] if sw else None
    return d


# ================================================================ email
def smtp_configured():
    return mailer.is_configured()


def send_email(to, subject, text, html=None):
    """Send via the SMTP account saved on Admin > Email setup (or .env). Returns (ok, error_message)."""
    return mailer.send(to, subject, text, html)


def issue_code(db, user):
    """Create a fresh 6-digit code, store it (10 min expiry), email it and remember whether it worked."""
    code = f"{secrets.randbelow(1000000):06d}"
    db.execute("UPDATE users SET code=?, code_expires=?, code_sent=?, attempts=0 WHERE id=?",
               (code, (datetime.now() + timedelta(minutes=10)).strftime(FMT), now(), user["id"]))
    name = html_escape(user["name"])
    html = (f"<div style='font-family:Arial,sans-serif;max-width:420px;margin:auto;padding:24px;border:1px solid #e2e8f0;border-radius:16px'>"
            f"<h2 style='color:#0a3d2e;margin:0 0 8px'>{SITE_NAME}</h2><p>Hi {name}, use this code to verify your university email:</p>"
            f"<p style='font-size:34px;letter-spacing:8px;font-weight:700;margin:16px 0'>{code}</p>"
            f"<p style='color:#64748b;font-size:13px'>It expires in 10 minutes. If you didn't sign up, ignore this email.</p></div>")
    if not smtp_configured():
        status, err = "demo", None
        print(f"[{SITE_NAME}] Email not set up - verification code for {user['email']}: {code}")
        flash(f"Email isn't set up on this site yet, so no email was sent. Demo mode shows your code here: {code}. "
              "(The site admin can fix this in Admin > Email setup.)", "warn")
    else:
        ok, err = send_email(user["email"], f"{code} is your {SITE_NAME} verification code",
                             f"Hi {user['name']},\n\nYour {SITE_NAME} verification code is {code}.\nIt expires in 10 minutes.\n", html)
        status = "sent" if ok else "failed"
        if ok:
            flash(f"We sent a 6-digit code to {user['email']}. Check your Inbox and Spam/Junk folder (school mail can take a few minutes).", "ok")
        else:
            print(f"[{SITE_NAME}] email failed for {user['email']}: {err}")
            flash(f"We couldn't send the email: {err} Ask the site admin to check Admin > Email setup, "
                  "or ask them to verify your account manually.", "error")
    db.execute("UPDATE users SET mail_status=?, mail_error=?, mail_at=? WHERE id=?", (status, err, now(), user["id"]))
    db.commit()


# ================================================================ auth
def domain_ok(email):
    if ALLOW_ANY_EMAIL:
        return True
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return False
    dom = email.split("@", 1)[1]
    return any(dom == d or dom.endswith("." + d) for d in ALLOWED_DOMAINS)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form["name"].strip()
        email = request.form["email"].strip().lower()
        pw = request.form["password"]
        college = request.form.get("college", LOCATIONS[0])
        db = get_db()
        existing = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not domain_ok(email):
            flash("Please use your university email (e.g. name@student.uitm.edu.my).", "error")
        elif len(pw) < 6 or not name:
            flash("Enter your name and a password of at least 6 characters.", "error")
        elif existing and existing["verified"]:
            flash("That email is already registered. Try logging in.", "error")
        else:
            if existing:   # unverified earlier attempt: reuse it
                db.execute("UPDATE users SET name=?, password_hash=?, college=? WHERE id=?",
                           (name, generate_password_hash(pw), college, existing["id"]))
                uid = existing["id"]
            else:
                uid = db.execute("INSERT INTO users(name,email,password_hash,college,created) VALUES(?,?,?,?,?)",
                                 (name, email, generate_password_hash(pw), college, now())).lastrowid
            db.commit()
            session["uid"] = uid
            issue_code(db, db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
            return redirect(url_for("verify"))
    return render_template("register.html")


@app.route("/verify", methods=["GET", "POST"])
def verify():
    if not g.user:
        return redirect(url_for("login"))
    if g.user["verified"]:
        return redirect(url_for("index"))
    if request.method == "POST":
        u, db = g.user, get_db()
        if not u["code"] or not u["code_expires"] or u["code_expires"] < now():
            flash("That code has expired. Press Resend to get a new one.", "error")
        elif (u["attempts"] or 0) >= 5:
            flash("Too many wrong attempts. Press Resend to get a new code.", "error")
        elif request.form["code"].strip() == u["code"]:
            db.execute("UPDATE users SET verified=1, code=NULL WHERE id=?", (u["id"],))
            db.commit()
            flash("Email verified. Welcome to UniReUse!", "ok")
            return redirect(url_for("index"))
        else:
            db.execute("UPDATE users SET attempts=attempts+1 WHERE id=?", (u["id"],))
            db.commit()
            flash("Wrong code.", "error")
    return render_template("verify.html", smtp=smtp_configured())


@app.route("/verify/resend", methods=["POST"])
def verify_resend():
    if not g.user or g.user["verified"]:
        return redirect(url_for("login"))
    last = g.user["code_sent"]
    if last and (datetime.now() - datetime.strptime(last, FMT)).total_seconds() < 60:
        flash("Please wait a minute before requesting another code.", "warn")
    else:
        issue_code(get_db(), g.user)
    return redirect(url_for("verify"))


@app.route("/verify/restart", methods=["POST"])
def verify_restart():
    """Typo in the email? Drop the unverified account and start again."""
    if g.user and not g.user["verified"]:
        get_db().execute("DELETE FROM users WHERE id=? AND verified=0", (g.user["id"],))
        get_db().commit()
    session.clear()
    return redirect(url_for("register"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = get_db().execute("SELECT * FROM users WHERE email=?", (request.form["email"].strip().lower(),)).fetchone()
        if u and check_password_hash(u["password_hash"], request.form["password"]):
            session["uid"] = u["id"]
            nxt = request.args.get("next") or ""
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("index"))
        flash("Invalid email or password.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


# ================================================================ browse
@app.route("/")
def index():
    expire_bundles()
    a = request.args
    q, cat, loc, typ, cond = (a.get(k, "").strip() for k in ("q", "category", "location", "type", "condition"))
    pmin, pmax = a.get("min", type=float), a.get("max", type=float)
    sort, swap, bundle = a.get("sort", "new"), a.get("swap", ""), a.get("bundle", "")

    # Dashboard only shows items that are still Available (deals disappear).
    sql = ("SELECT l.*, u.name AS seller_name FROM listings l JOIN users u ON u.id=l.seller_id "
           "WHERE l.status='Available'")
    args = []
    if q:
        sql += " AND (l.title LIKE ? OR l.description LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    for col, val in (("category", cat), ("location", loc), ("type", typ), ("condition", cond)):
        if val:
            sql += f" AND l.{col}=?"
            args.append(val)
    if swap:
        sql += " AND (l.allow_swap=1 OR l.type='exchange')"
    if bundle:
        sql += " AND l.is_bundle=1"
    if pmin is not None:
        sql += " AND l.price>=?"
        args.append(pmin)
    if pmax is not None:
        sql += " AND l.price<=?"
        args.append(pmax)
    sql += {"new": " ORDER BY l.created DESC, l.id DESC", "low": " ORDER BY l.price ASC",
            "high": " ORDER BY l.price DESC", "pop": " ORDER BY l.views DESC"}.get(sort, " ORDER BY l.created DESC")
    items = get_db().execute(sql, args).fetchall()
    filtered = any([q, cat, loc, typ, cond, swap, bundle, pmin is not None, pmax is not None])
    # Featured panel (top right of the home page): the Move-Out Bundle with the biggest saving, else the newest item.
    featured = featured_items = None
    save_pct = 0
    if not filtered:
        db = get_db()
        featured = db.execute(
            "SELECT l.*, (SELECT COALESCE(SUM(price),0) FROM bundle_items b WHERE b.listing_id=l.id) AS separate_total "
            "FROM listings l WHERE l.status='Available' AND l.is_bundle=1 "
            "ORDER BY (separate_total - l.price) DESC LIMIT 1").fetchone()
        if featured:
            featured_items = [r["name"] for r in db.execute("SELECT name FROM bundle_items WHERE listing_id=? LIMIT 4", (featured["id"],))]
            if featured["separate_total"] > featured["price"] > 0:
                save_pct = round(100 * (featured["separate_total"] - featured["price"]) / featured["separate_total"])
        elif items:
            featured = dict(items[0], separate_total=0)
    return render_template("index.html", items=items, q=q, cat=cat, loc=loc, typ=typ, cond=cond, pmin=pmin,
                           pmax=pmax, sort=sort, swap=swap, bundle=bundle, filtered=filtered, featured=featured,
                           featured_items=featured_items or [], save_pct=save_pct)


@app.route("/listing/<int:lid>")
def listing(lid):
    db = get_db()
    l = db.execute("SELECT l.*, u.name AS seller_name, u.college AS seller_college, u.created AS seller_since "
                   "FROM listings l JOIN users u ON u.id=l.seller_id WHERE l.id=?", (lid,)).fetchone()
    if not l:
        abort(404)
    me = g.user["id"] if g.user else None
    involved = bool(me and (me in (l["seller_id"], l["buyer_id"]) or g.user["is_admin"]))
    if l["status"] != "Available" and not involved:
        abort(404)     # deals / expired items are private to seller + buyer
    if me != l["seller_id"]:
        db.execute("UPDATE listings SET views=views+1 WHERE id=?", (lid,))
        db.commit()
    bundle = db.execute("SELECT * FROM bundle_items WHERE listing_id=?", (lid,)).fetchall()
    deals = db.execute("SELECT COUNT(*) FROM deals WHERE seller_id=? AND status='completed'", (l["seller_id"],)).fetchone()[0]
    deal = None
    if l["deal_id"] and involved:
        d = get_deal(db, l["deal_id"])
        deal = deal_view(db, d) if d else None
    is_fav = bool(me and db.execute("SELECT 1 FROM favorites WHERE user_id=? AND listing_id=?", (me, lid)).fetchone())
    my_offer = seller_offers = swappable = None
    if me and me != l["seller_id"]:
        r = db.execute("SELECT * FROM offers WHERE listing_id=? AND buyer_id=? ORDER BY id DESC LIMIT 1", (lid, me)).fetchone()
        my_offer = enrich_offer(db, r) if r else None
        swappable = db.execute("SELECT id,title,price FROM listings WHERE seller_id=? AND status='Available' AND id!=?", (me, lid)).fetchall()
    if me and me == l["seller_id"]:
        seller_offers = [enrich_offer(db, o) for o in db.execute(
            "SELECT * FROM offers WHERE listing_id=? AND status IN ('pending','countered') ORDER BY id DESC", (lid,))]
    buyer = db.execute("SELECT name FROM users WHERE id=?", (l["buyer_id"],)).fetchone() if l["buyer_id"] else None
    swap_partner = get_listing(db, l["swap_with"]) if l["swap_with"] else None
    return render_template("listing.html", l=l, bundle=bundle, deals=deals, deal=deal, is_fav=is_fav,
                           separate_total=sum(b["price"] for b in bundle), my_offer=my_offer,
                           seller_offers=seller_offers, swappable=swappable, buyer=buyer, swap_partner=swap_partner)


# ================================================================ sell / edit
def parse_form(f):
    title = f.get("title", "").strip()
    typ = f.get("type", "sell")
    typ = typ if typ in TYPES else "sell"
    cat = f.get("category") if f.get("category") in CATEGORIES else "Others"
    cond = f.get("condition") if f.get("condition") in CONDITIONS else "Good"
    loc = f.get("location") if f.get("location") in LOCATIONS else LOCATIONS[0]
    try:
        price = float(f.get("price") or 0)
    except ValueError:
        return None, "Enter a valid price."
    if not title:
        return None, "Please enter a title."
    if price < 0 or (typ == "sell" and price <= 0):
        return None, "Set a price above RM0, or choose Free / Swap only."
    if typ != "sell":
        price = 0
    return dict(title=title[:80], description=f.get("description", "").strip()[:2000], price=price, category=cat,
                condition=cond, location=loc, type=typ,
                allow_swap=1 if (f.get("allow_swap") == "1" or typ == "exchange") else 0,
                exchange_for=(f.get("exchange_for", "").strip()[:80] or None)), None


def save_bundle_items(db, lid, f):
    db.execute("DELETE FROM bundle_items WHERE listing_id=?", (lid,))
    for n, p in zip(f.getlist("item_name"), f.getlist("item_price")):
        if n.strip():
            try:
                pv = float(p or 0)
            except ValueError:
                pv = 0
            db.execute("INSERT INTO bundle_items(listing_id,name,price) VALUES(?,?,?)", (lid, n.strip()[:80], pv))


@app.route("/sell", methods=["GET", "POST"])
@login_required
def sell():
    is_bundle = (request.form.get("is_bundle") or request.args.get("bundle")) == "1"
    if request.method == "POST":
        data, err = parse_form(request.form)
        if err:
            flash(err, "error")
            return render_template("sell.html", is_bundle=is_bundle, l=request.form.to_dict(), items=[], editing=False)
        expires = None
        if is_bundle:
            expires = (datetime.now() + timedelta(days=int(request.form.get("expire_days", 7)))).strftime(FMT)
        db = get_db()
        cur = db.execute(
            "INSERT INTO listings(seller_id,title,description,price,category,condition,location,type,allow_swap,"
            "exchange_for,is_bundle,expires_at,image,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (g.user["id"], data["title"], data["description"], data["price"], data["category"], data["condition"],
             data["location"], data["type"], data["allow_swap"], data["exchange_for"], int(is_bundle), expires,
             save_image(request.files.get("image")), now()))
        if is_bundle:
            save_bundle_items(db, cur.lastrowid, request.form)
        db.commit()
        flash("Listing published!", "ok")
        return redirect(url_for("listing", lid=cur.lastrowid))
    return render_template("sell.html", is_bundle=is_bundle, l={}, items=[], editing=False)


@app.route("/listing/<int:lid>/edit", methods=["GET", "POST"])
@login_required
def edit_listing(lid):
    db = get_db()
    l = get_listing(db, lid)
    if not l or l["seller_id"] != g.user["id"]:
        abort(403)
    if l["status"] in ("Deal", "Sold"):
        flash("This item is in a deal or already sold, so it can't be edited. (Cancel the deal first if you need to change it.)", "warn")
        return redirect(url_for("my_list"))
    if request.method == "POST":
        data, err = parse_form(request.form)
        if err:
            flash(err, "error")
            return render_template("sell.html", is_bundle=bool(l["is_bundle"]), l={**dict(l), **request.form.to_dict()},
                                   items=db.execute("SELECT * FROM bundle_items WHERE listing_id=?", (lid,)).fetchall(), editing=True)
        image = save_image(request.files.get("image")) or l["image"]
        status, expires = l["status"], l["expires_at"]
        if l["is_bundle"] and request.form.get("expire_days"):
            expires = (datetime.now() + timedelta(days=int(request.form["expire_days"]))).strftime(FMT)
            status = "Available"
        db.execute("UPDATE listings SET title=?,description=?,price=?,category=?,condition=?,location=?,type=?,"
                   "allow_swap=?,exchange_for=?,image=?,expires_at=?,status=? WHERE id=?",
                   (data["title"], data["description"], data["price"], data["category"], data["condition"], data["location"],
                    data["type"], data["allow_swap"], data["exchange_for"], image, expires, status, lid))
        if l["is_bundle"]:
            save_bundle_items(db, lid, request.form)
        db.commit()
        flash("Listing updated.", "ok")
        return redirect(url_for("listing", lid=lid))
    items = db.execute("SELECT * FROM bundle_items WHERE listing_id=?", (lid,)).fetchall()
    return render_template("sell.html", is_bundle=bool(l["is_bundle"]), l=dict(l), items=items, editing=True)


@app.route("/listing/<int:lid>/delete", methods=["POST"])
@login_required
def delete_listing(lid):
    db = get_db()
    l = get_listing(db, lid)
    if not l or (l["seller_id"] != g.user["id"] and not g.user["is_admin"]):
        abort(403)
    if l["status"] in ("Deal", "Sold"):
        flash("This item is in a deal or already sold - it is kept in your history.", "warn")
        return redirect(url_for("my_list"))
    for sql in ("DELETE FROM bundle_items WHERE listing_id=?", "DELETE FROM favorites WHERE listing_id=?",
                "UPDATE offers SET status='cancelled', reason='Listing was removed', updated=datetime('now') "
                "WHERE listing_id=? AND status IN ('pending','countered')", "DELETE FROM listings WHERE id=?"):
        db.execute(sql, (lid,))
    db.commit()
    flash("Listing deleted.", "ok")
    return redirect(request.referrer if g.user["is_admin"] and request.referrer else url_for("my_list"))


@app.route("/fav/<int:lid>", methods=["POST"])
@login_required
def toggle_fav(lid):
    db = get_db()
    if db.execute("SELECT 1 FROM favorites WHERE user_id=? AND listing_id=?", (g.user["id"], lid)).fetchone():
        db.execute("DELETE FROM favorites WHERE user_id=? AND listing_id=?", (g.user["id"], lid))
    else:
        db.execute("INSERT INTO favorites VALUES(?,?)", (g.user["id"], lid))
    db.commit()
    return redirect(request.referrer or url_for("index"))


# ================================================================ My List
@app.route("/my")
@login_required
def my_list():
    db, me = get_db(), g.user["id"]
    selling = db.execute("""
        SELECT l.*, b.name AS buyer_name, sw.title AS swap_title,
          (SELECT COUNT(*) FROM offers o WHERE o.listing_id=l.id AND o.status IN ('pending','countered')) AS active_offers
        FROM listings l LEFT JOIN users b ON b.id=l.buyer_id LEFT JOIN listings sw ON sw.id=l.swap_with
        WHERE l.seller_id=? ORDER BY (l.status='Deal') DESC, l.created DESC""", (me,)).fetchall()
    rows = db.execute("SELECT * FROM deals WHERE (seller_id=? OR buyer_id=?) AND status IN ('active','completed') "
                      "ORDER BY id DESC", (me, me)).fetchall()
    active = [deal_view(db, d) for d in rows if d["status"] == "active"]
    done = [deal_view(db, d) for d in rows if d["status"] == "completed"]
    offers = db.execute("""
        SELECT o.*, l.title, l.price AS list_price, l.seller_id, u.name AS seller_name, sw.title AS swap_title
        FROM offers o JOIN listings l ON l.id=o.listing_id JOIN users u ON u.id=l.seller_id
        LEFT JOIN listings sw ON sw.id=o.swap_listing_id
        WHERE o.buyer_id=? AND o.status IN ('pending','countered','rejected') ORDER BY o.id DESC LIMIT 20""", (me,)).fetchall()
    favs = db.execute("SELECT l.* FROM listings l JOIN favorites f ON f.listing_id=l.id WHERE f.user_id=? AND l.status='Available'", (me,)).fetchall()
    return render_template("my.html", selling=selling, active=active, done=done, offers=offers, favs=favs)


# ================================================================ deal engine
def make_deal(db, actor, l, buyer_id, price, kind, swap_l=None, offer_id=None):
    """Offer accepted -> create the transaction. All its messages live on the main listing's chat thread."""
    ts = now()
    pay = PAYMENT_METHODS[0] if (price or 0) > 0 else PAYMENT_METHODS[2]
    did = db.execute("INSERT INTO deals(listing_id,swap_listing_id,seller_id,buyer_id,price,kind,status,pay_method,meet_status,created) "
                     "VALUES(?,?,?,?,?,?,'active',?,'none',?)",
                     (l["id"], swap_l["id"] if swap_l else None, l["seller_id"], buyer_id, price, kind, pay, ts)).lastrowid
    db.execute("UPDATE listings SET status='Deal', buyer_id=?, deal_price=?, deal_kind=?, swap_with=?, deal_at=?, deal_id=? WHERE id=?",
               (buyer_id, price, kind, swap_l["id"] if swap_l else None, ts, did, l["id"]))
    targets = [l]
    if swap_l:
        db.execute("UPDATE listings SET status='Deal', buyer_id=?, deal_price=0, deal_kind='swap', swap_with=?, deal_at=?, deal_id=? WHERE id=?",
                   (l["seller_id"], l["id"], ts, did, swap_l["id"]))
        targets.append(swap_l)
    if offer_id:
        db.execute("UPDATE offers SET status='accepted', updated=? WHERE id=?", (ts, offer_id))
    ids = [t["id"] for t in targets]
    marks = ",".join("?" * len(ids))
    # everyone else negotiating for these items is told it's gone
    for t in targets:
        for o in db.execute("SELECT * FROM offers WHERE listing_id=? AND status IN ('pending','countered') AND id IS NOT ?", (t["id"], offer_id)).fetchall():
            db.execute("UPDATE offers SET status='rejected', reason=?, updated=? WHERE id=?",
                       ("This item was reserved by another student.", ts, o["id"]))
            add_msg(db, t["id"], t["seller_id"], o["buyer_id"], "❌ Your offer was closed: this item was reserved by another student.", "system", o["id"])
    for o in db.execute(f"SELECT * FROM offers WHERE swap_listing_id IN ({marks}) AND status IN ('pending','countered') AND id IS NOT ?", (*ids, offer_id)).fetchall():
        db.execute("UPDATE offers SET status='withdrawn', reason=?, updated=? WHERE id=?",
                   ("The item offered for the swap is no longer available.", ts, o["id"]))
        add_msg(db, o["listing_id"], o["buyer_id"], get_listing(db, o["listing_id"])["seller_id"],
                "↩️ Swap proposal withdrawn: the offered item is now in another deal.", "system", o["id"])
    other = l["seller_id"] if actor == buyer_id else buyer_id
    what = ("swap" + (f" (+{money(price)} top-up)" if price else "")) if kind == "swap" else money(price)
    add_msg(db, l["id"], actor, other,
            f"🤝 Offer accepted - deal made ({what}). The item is now hidden from the marketplace. "
            "Next: agree a meet-up day and time in the progress panel. The deal is complete only when BOTH of you "
            "confirm the hand-over. Either of you can still cancel before that and the item goes back on sale.", "system")
    db.commit()


def cancel_deal(db, actor, d, reason):
    """Cancel an active deal: items go back on the marketplace and the other person is told why."""
    ids = [d["listing_id"]] + ([d["swap_listing_id"]] if d["swap_listing_id"] else [])
    for i in ids:
        x = get_listing(db, i)
        new = "Expired" if x["is_bundle"] and x["expires_at"] and x["expires_at"] < now() else "Available"
        db.execute("UPDATE listings SET status=?, buyer_id=NULL, deal_price=NULL, deal_kind=NULL, swap_with=NULL, deal_at=NULL, deal_id=NULL WHERE id=?", (new, i))
    marks = ",".join("?" * len(ids))
    db.execute(f"UPDATE offers SET status='cancelled', reason=?, updated=? WHERE status='accepted' AND listing_id IN ({marks})",
               (reason, now(), *ids))
    db.execute("UPDATE deals SET status='cancelled', cancel_reason=?, cancelled_by=? WHERE id=?", (reason, actor, d["id"]))
    other = d["buyer_id"] if actor == d["seller_id"] else d["seller_id"]
    add_msg(db, d["listing_id"], actor, other,
            f"↩️ {user_name(db, actor)} cancelled the deal. Reason: {reason}. The item is back on the marketplace.", "system")
    db.commit()


def complete_deal(db, actor, d):
    """Both sides verified the hand-over: close the transaction. Items stay hidden (history for both)."""
    ids = [d["listing_id"]] + ([d["swap_listing_id"]] if d["swap_listing_id"] else [])
    db.execute("UPDATE deals SET status='completed', completed_at=? WHERE id=?", (now(), d["id"]))
    db.execute(f"UPDATE listings SET status='Sold' WHERE id IN ({','.join('?' * len(ids))})", ids)
    other = d["buyer_id"] if actor == d["seller_id"] else d["seller_id"]
    add_msg(db, d["listing_id"], actor, other, "🎉 Transaction complete! Both of you confirmed the hand-over. Thank you for reusing!", "system")
    db.commit()


def my_deal(db, did, active=True):
    d = get_deal(db, did)
    if not d or g.user["id"] not in (d["seller_id"], d["buyer_id"]):
        abort(404)
    if active and d["status"] != "active":
        flash("This deal is already closed.", "warn")
        return None
    return d


def deal_back(d, me):
    return url_for("chat", lid=d["listing_id"], other=d["buyer_id"] if me == d["seller_id"] else d["seller_id"])


@app.route("/deal/<int:did>/meet", methods=["POST"])
@login_required
def deal_meet(did):
    """Either person proposes (or re-proposes) the meet-up day, time (12-hour + AM/PM), place and payment."""
    db, me, f = get_db(), g.user["id"], request.form
    d = my_deal(db, did)
    if not d:
        return redirect(url_for("my_list"))
    back = safe_next(deal_back(d, me))
    if d["seller_confirmed_at"] or d["buyer_confirmed_at"]:
        flash("Someone already confirmed the hand-over. Undo that confirmation first if you need to reschedule.", "warn")
        return redirect(back)
    iso, err = dl.parse_meet_time(f.get("date"), f.get("hour"), f.get("minute"), f.get("ampm"))
    if err:
        flash(err, "error")
        return redirect(back)
    place = f.get("place") if f.get("place") in LOCATIONS else get_listing(db, d["listing_id"])["location"]
    pay = f.get("pay") if f.get("pay") in PAYMENT_METHODS else PAYMENT_METHODS[0]
    if (d["price"] or 0) <= 0:
        pay = PAYMENT_METHODS[2]
    note = f.get("note", "").strip()[:200]
    db.execute("UPDATE deals SET meet_at=?, meet_place=?, meet_note=?, pay_method=?, meet_by=?, meet_status='proposed' WHERE id=?",
               (iso, place, note, pay, me, did))
    other = d["buyer_id"] if me == d["seller_id"] else d["seller_id"]
    add_msg(db, d["listing_id"], me, other,
            f"📅 {user_name(db, me)} proposed a meet-up: {dl.fmt_dt(iso)} at {place}"
            f"{' (' + note + ')' if note else ''}. Open the progress panel to accept or suggest another time.", "system")
    db.commit()
    flash("Meet-up proposal sent. Waiting for the other person to accept.", "ok")
    return redirect(back)


@app.route("/deal/<int:did>/meet/accept", methods=["POST"])
@login_required
def deal_meet_accept(did):
    db, me = get_db(), g.user["id"]
    d = my_deal(db, did)
    if not d:
        return redirect(url_for("my_list"))
    back = safe_next(deal_back(d, me))
    if d["meet_status"] != "proposed" or d["meet_by"] == me:
        flash("There is no meet-up proposal for you to accept.", "warn")
        return redirect(back)
    db.execute("UPDATE deals SET meet_status='confirmed' WHERE id=?", (did,))
    add_msg(db, d["listing_id"], me, d["meet_by"],
            f"✅ {user_name(db, me)} accepted the meet-up: {dl.fmt_dt(d['meet_at'])} at {d['meet_place']}. See you there!", "system")
    db.commit()
    flash("Meet-up confirmed.", "ok")
    return redirect(back)


@app.route("/deal/<int:did>/confirm", methods=["POST"])
@login_required
def deal_confirm(did):
    """Each person verifies the hand-over separately. When both have, the transaction completes."""
    db, me = get_db(), g.user["id"]
    d = my_deal(db, did)
    if not d:
        return redirect(url_for("my_list"))
    back = safe_next(deal_back(d, me))
    col = "seller_confirmed_at" if me == d["seller_id"] else "buyer_confirmed_at"
    if d["meet_status"] != "confirmed":
        flash("Agree on a meet-up first - then confirm once you have actually met.", "warn")
    elif d[col]:
        flash("You already confirmed. Waiting for the other person.", "warn")
    else:
        db.execute(f"UPDATE deals SET {col}=? WHERE id=?", (now(), did))
        d = get_deal(db, did)
        other = d["buyer_id"] if me == d["seller_id"] else d["seller_id"]
        if d["seller_confirmed_at"] and d["buyer_confirmed_at"]:
            complete_deal(db, me, d)
            flash("🎉 Transaction complete! Both sides verified.", "ok")
        else:
            verb = "exchanged the items" if d["swap_listing_id"] else ("handed over the item" if me == d["seller_id"] else "received the item")
            add_msg(db, d["listing_id"], me, other, f"✔ {user_name(db, me)} confirmed they {verb}. Waiting for you to confirm too.", "system")
            db.commit()
            flash("Thanks! Waiting for the other person to confirm too.", "ok")
    return redirect(back)


@app.route("/deal/<int:did>/unconfirm", methods=["POST"])
@login_required
def deal_unconfirm(did):
    db, me = get_db(), g.user["id"]
    d = my_deal(db, did)
    if not d:
        return redirect(url_for("my_list"))
    col = "seller_confirmed_at" if me == d["seller_id"] else "buyer_confirmed_at"
    db.execute(f"UPDATE deals SET {col}=NULL WHERE id=?", (did,))
    other = d["buyer_id"] if me == d["seller_id"] else d["seller_id"]
    add_msg(db, d["listing_id"], me, other, f"↩️ {user_name(db, me)} undid their confirmation.", "system")
    db.commit()
    flash("Your confirmation was removed.", "ok")
    return redirect(safe_next(deal_back(d, me)))


@app.route("/listing/<int:lid>/buy", methods=["POST"])
@login_required
def buy_now(lid):
    db, me = get_db(), g.user["id"]
    l = get_listing(db, lid)
    if not l or l["seller_id"] == me:
        abort(404)
    if l["status"] != "Available" or l["type"] == "exchange":
        flash("This item can't be bought right now.", "warn")
        return redirect(url_for("index"))
    db.execute("UPDATE offers SET status='withdrawn', updated=? WHERE listing_id=? AND buyer_id=? AND status IN ('pending','countered')", (now(), lid, me))
    make_deal(db, me, l, me, l["price"] if l["type"] == "sell" else 0, "buy")
    flash("Deal made! Track it in My List. Use the progress panel to agree a meet-up with the seller.", "ok")
    return redirect(url_for("chat", lid=lid, other=l["seller_id"]))


def active_offer(db, lid, buyer):
    return db.execute("SELECT * FROM offers WHERE listing_id=? AND buyer_id=? AND status IN ('pending','countered')", (lid, buyer)).fetchone()


@app.route("/listing/<int:lid>/offer", methods=["POST"])
@login_required
def make_offer(lid):
    db, me = get_db(), g.user["id"]
    l = get_listing(db, lid)
    if not l or l["seller_id"] == me or l["status"] != "Available" or l["type"] != "sell":
        abort(404)
    try:
        amount = float(request.form.get("amount", ""))
    except ValueError:
        amount = 0
    if amount <= 0:
        flash("Enter an offer above RM0.", "error")
    elif active_offer(db, lid, me):
        flash("You already have an open offer on this item.", "warn")
    else:
        oid = db.execute("INSERT INTO offers(listing_id,buyer_id,kind,amount,note,status,created,updated) VALUES(?,?,'price',?,?,'pending',?,?)",
                         (lid, me, amount, request.form.get("note", "")[:300], now(), now())).lastrowid
        add_msg(db, lid, me, l["seller_id"], f"Offer: {money(amount)}", "offer", oid)
        db.commit()
        flash("Offer sent. The seller will be notified.", "ok")
    return redirect(safe_next(url_for("chat", lid=lid, other=l["seller_id"])))


@app.route("/listing/<int:lid>/swap", methods=["POST"])
@login_required
def propose_swap(lid):
    db, me = get_db(), g.user["id"]
    l = get_listing(db, lid)
    if not l or l["seller_id"] == me or l["status"] != "Available" or not (l["allow_swap"] or l["type"] == "exchange"):
        abort(404)
    mine = get_listing(db, request.form.get("swap_listing_id", type=int) or 0)
    if not mine or mine["seller_id"] != me or mine["status"] != "Available":
        flash("Pick one of your available items to offer in the swap.", "error")
        return redirect(url_for("listing", lid=lid))
    try:
        topup = max(0.0, float(request.form.get("topup") or 0))
    except ValueError:
        topup = 0.0
    if active_offer(db, lid, me):
        flash("You already have an open proposal on this item.", "warn")
        return redirect(url_for("listing", lid=lid))
    oid = db.execute("INSERT INTO offers(listing_id,buyer_id,kind,amount,swap_listing_id,note,status,created,updated) VALUES(?,?,'swap',?,?,?,'pending',?,?)",
                     (lid, me, topup, mine["id"], request.form.get("note", "")[:300], now(), now())).lastrowid
    add_msg(db, lid, me, l["seller_id"], f"Swap proposal: my '{mine['title']}' for your '{l['title']}'", "offer", oid)
    db.commit()
    flash("Swap proposal sent!", "ok")
    return redirect(url_for("chat", lid=lid, other=l["seller_id"]))


@app.route("/offer/<int:oid>/<action>", methods=["POST"])
@login_required
def offer_action(oid, action):
    db, me = get_db(), g.user["id"]
    o = db.execute("SELECT * FROM offers WHERE id=?", (oid,)).fetchone()
    if not o:
        abort(404)
    l = get_listing(db, o["listing_id"])
    is_seller, is_buyer = me == l["seller_id"], me == o["buyer_id"]
    if not (is_seller or is_buyer):
        abort(403)
    back = safe_next(url_for("chat", lid=l["id"], other=o["buyer_id"] if is_seller else l["seller_id"]))
    reason = request.form.get("reason", "").strip()[:300]
    other = o["buyer_id"] if is_seller else l["seller_id"]
    if o["status"] not in ("pending", "countered"):
        flash("This offer is already closed.", "warn")
        return redirect(back)
    if action != "withdraw" and l["status"] != "Available":
        flash("This item is no longer available.", "warn")
        return redirect(back)
    swap_l = get_listing(db, o["swap_listing_id"]) if o["swap_listing_id"] else None
    label = "top-up" if o["kind"] == "swap" else "price"

    if action == "accept" and is_seller and o["status"] == "pending":
        if swap_l and (swap_l["status"] != "Available" or swap_l["seller_id"] != o["buyer_id"]):
            flash("The item offered for the swap isn't available any more.", "warn")
            return redirect(back)
        make_deal(db, me, l, o["buyer_id"], o["amount"], o["kind"] if swap_l else "offer", swap_l, oid)
        flash("Deal made! The item is now hidden from the marketplace.", "ok")
    elif action == "counter" and is_seller:
        try:
            amt = float(request.form.get("amount", ""))
        except ValueError:
            amt = -1
        if amt < 0:
            flash("Enter a valid amount.", "error")
            return redirect(back)
        db.execute("UPDATE offers SET status='countered', counter_amount=?, updated=? WHERE id=?", (amt, now(), oid))
        txt = (f"💬 Seller asks for a {money(amt)} top-up for this swap." if o["kind"] == "swap"
               else f"💬 Seller set a special price of {money(amt)} just for you.")
        add_msg(db, l["id"], me, other, txt, "system", oid)
        db.commit()
        flash(f"Special {label} sent to {enrich_offer(db, o)['buyer_name']} only.", "ok")
    elif action == "reject" and is_seller:
        if len(reason) < 3:
            flash("Please give a reason when rejecting an offer.", "error")
            return redirect(back)
        db.execute("UPDATE offers SET status='rejected', reason=?, updated=? WHERE id=?", (reason, now(), oid))
        add_msg(db, l["id"], me, other, f"❌ Offer rejected by the seller. Reason: {reason}", "system", oid)
        db.commit()
        flash("Offer rejected and the buyer was told why.", "ok")
    elif action == "accept_counter" and is_buyer and o["status"] == "countered":
        if swap_l and (swap_l["status"] != "Available" or swap_l["seller_id"] != me):
            flash("The item you offered isn't available any more.", "warn")
            return redirect(back)
        make_deal(db, me, l, me, o["counter_amount"], o["kind"] if swap_l else "offer", swap_l, oid)
        flash("Deal made! Find it under 'Deals I'm buying' in My List.", "ok")
    elif action == "reject_counter" and is_buyer and o["status"] == "countered":
        if len(reason) < 3:
            flash("Please give a reason for declining.", "error")
            return redirect(back)
        db.execute("UPDATE offers SET status='rejected', reason=?, updated=? WHERE id=?", (reason, now(), oid))
        add_msg(db, l["id"], me, other, f"❌ Buyer declined the special {label}. Reason: {reason}", "system", oid)
        db.commit()
        flash("Declined. The seller was told why.", "ok")
    elif action == "withdraw" and is_buyer:
        db.execute("UPDATE offers SET status='withdrawn', reason='Withdrawn by buyer', updated=? WHERE id=?", (now(), oid))
        add_msg(db, l["id"], me, other, "↩️ Buyer withdrew their offer.", "system", oid)
        db.commit()
        flash("Offer withdrawn.", "ok")
    else:
        flash("That action isn't available right now.", "warn")
    return redirect(back)


@app.route("/listing/<int:lid>/cancel_deal", methods=["POST"])
@login_required
def cancel_deal_route(lid):
    db, me = get_db(), g.user["id"]
    l = get_listing(db, lid)
    d = get_deal(db, l["deal_id"]) if l and l["deal_id"] else None
    if not d or d["status"] != "active" or me not in (d["seller_id"], d["buyer_id"]):
        abort(403)
    reason = request.form.get("reason", "").strip()[:300] or "Changed my mind"
    cancel_deal(db, me, d, reason)
    flash("Deal cancelled. The item is back on the marketplace.", "ok")
    return redirect(safe_next(url_for("my_list")))


# ================================================================ chat + notifications
def chat_ctx(db, lid, other):
    me = g.user["id"]
    l, o = get_listing(db, lid), db.execute("SELECT * FROM users WHERE id=?", (other,)).fetchone()
    if not l or not o or other == me or (me != l["seller_id"] and other != l["seller_id"]):
        abort(404)
    buyer_id = other if me == l["seller_id"] else me
    msgs = db.execute("SELECT * FROM messages WHERE listing_id=? AND ((sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?)) ORDER BY id",
                      (lid, me, other, other, me)).fetchall()
    offers = {r["id"]: enrich_offer(db, r) for r in db.execute("SELECT * FROM offers WHERE listing_id=? AND buyer_id=?", (lid, buyer_id))}
    db.execute("UPDATE messages SET is_read=1 WHERE listing_id=? AND receiver_id=? AND sender_id=? AND is_read=0", (lid, me, other))
    db.commit()
    open_offer = next((x for x in offers.values() if x["status"] in ("pending", "countered")), None)
    return dict(l=l, o=o, msgs=msgs, offers=offers, open_offer=open_offer, buyer_id=buyer_id,
                is_seller=(me == l["seller_id"]), back=url_for("chat", lid=lid, other=other),
                prog=thread_progress(db, l, buyer_id))


def thread_progress(db, l, buyer_id):
    """The 'how far is the item' panel: an open offer/swap proposal, or the deal (active or completed)."""
    d = db.execute("SELECT * FROM deals WHERE listing_id=? AND buyer_id=? AND status IN ('active','completed') "
                   "ORDER BY id DESC LIMIT 1", (l["id"], buyer_id)).fetchone()
    if d:
        return dict(kind="deal", deal=deal_view(db, d), **dl.deal_progress(d))
    o = active_offer(db, l["id"], buyer_id)
    if o:
        return dict(kind="offer", offer=enrich_offer(db, o), **dl.offer_progress(o["status"]))
    return None


def chat_sig(ctx):
    d = (ctx.get("prog") or {}).get("deal") or {}
    deal_state = "|".join(str(d.get(k)) for k in ("id", "status", "meet_status", "meet_at", "meet_place", "meet_note", "meet_by",
                                                   "pay_method", "seller_confirmed_at", "buyer_confirmed_at"))
    raw = f"{ctx['msgs'][-1]['id'] if ctx['msgs'] else 0}|{len(ctx['msgs'])}|{ctx['l']['status']}|{deal_state}|" + \
          "|".join(f"{k}:{v['status']}:{v['counter_amount']}" for k, v in sorted(ctx["offers"].items()))
    return hashlib.md5(raw.encode()).hexdigest()[:12]


@app.route("/chat/<int:lid>/<int:other>", methods=["GET", "POST"])
@login_required
def chat(lid, other):
    db, me = get_db(), g.user["id"]
    if request.method == "POST":
        chat_ctx(db, lid, other)  # validates access
        body = request.form.get("body", "").strip()
        f = request.files.get("media")
        name = kind = None
        if f and f.filename:
            try:
                name, kind = md.save_chat_media(f, CHAT_DIR)
            except ValueError as e:
                flash(str(e), "error")
                return redirect(url_for("chat", lid=lid, other=other))
        if body or name:
            db.execute("INSERT INTO messages(listing_id,sender_id,receiver_id,body,kind,media,media_type,is_read,created) "
                       "VALUES(?,?,?,?,'text',?,?,0,?)",
                       (lid, me, other, body[:1000] or ("📷 Photo" if kind == "image" else "🎬 Video"), name, kind, now()))
            db.commit()
        return redirect(url_for("chat", lid=lid, other=other))
    # A swap's second item shares the main item's chat thread, so send people there.
    d2 = db.execute("SELECT listing_id FROM deals WHERE swap_listing_id=? AND status IN ('active','completed') AND "
                    "((seller_id=? AND buyer_id=?) OR (seller_id=? AND buyer_id=?)) ORDER BY id DESC LIMIT 1",
                    (lid, me, other, other, me)).fetchone()
    if d2:
        return redirect(url_for("chat", lid=d2["listing_id"], other=other))
    ctx = chat_ctx(db, lid, other)
    return render_template("chat.html", sig=chat_sig(ctx), **ctx)


@app.route("/chat/<int:lid>/<int:other>/feed")
@login_required
def chat_feed(lid, other):
    ctx = chat_ctx(get_db(), lid, other)
    return jsonify(sig=chat_sig(ctx), html=render_template("_chat_msgs.html", **ctx),
                   panel=render_template("_deal_panel.html", **ctx))


@app.route("/chat-media/<int:mid>")
@login_required
def chat_media(mid):
    """Chat photos/videos are private: only the two people in the conversation can open them."""
    m = get_db().execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
    if not m or not m["media"] or g.user["id"] not in (m["sender_id"], m["receiver_id"]):
        abort(404)
    resp = send_from_directory(CHAT_DIR, m["media"], mimetype=md.MIME.get(m["media"].rsplit(".", 1)[-1]), conditional=True)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@app.route("/inbox")
@login_required
def inbox():
    rows = get_db().execute("""
        SELECT t.*, (SELECT COUNT(*) FROM messages x WHERE x.listing_id=t.listing_id AND x.receiver_id=:me
                     AND x.sender_id=t.other_id AND x.is_read=0) AS unread
        FROM (SELECT m.*, l.title,
                CASE WHEN m.sender_id=:me THEN m.receiver_id ELSE m.sender_id END AS other_id,
                u.name AS other_name
              FROM messages m JOIN listings l ON l.id=m.listing_id
              JOIN users u ON u.id = CASE WHEN m.sender_id=:me THEN m.receiver_id ELSE m.sender_id END
              WHERE (m.sender_id=:me OR m.receiver_id=:me)
                AND m.id IN (SELECT MAX(id) FROM messages GROUP BY listing_id, MIN(sender_id,receiver_id), MAX(sender_id,receiver_id))
             ) t ORDER BY t.id DESC""", {"me": g.user["id"]}).fetchall()
    return render_template("inbox.html", threads=rows)


@app.route("/api/notify")
def api_notify():
    if not g.user or not g.user["verified"]:
        return jsonify(count=0, items=[])
    db, me = get_db(), g.user["id"]
    count = db.execute("SELECT COUNT(*) FROM messages WHERE receiver_id=? AND is_read=0", (me,)).fetchone()[0]
    rows = db.execute("""SELECT m.id, m.body, m.kind, m.listing_id, m.sender_id, u.name, l.title FROM messages m
                         JOIN users u ON u.id=m.sender_id JOIN listings l ON l.id=m.listing_id
                         WHERE m.receiver_id=? AND m.is_read=0 ORDER BY m.id DESC LIMIT 5""", (me,)).fetchall()
    return jsonify(count=count, items=[dict(id=r["id"], who=r["name"], title=r["title"], text=r["body"][:90],
                                            url=url_for("chat", lid=r["listing_id"], other=r["sender_id"])) for r in rows])


# ================================================================ reports / admin
@app.route("/report/<int:lid>", methods=["POST"])
@login_required
def report(lid):
    reason = request.form.get("reason", "").strip()
    if reason:
        get_db().execute("INSERT INTO reports(listing_id,reporter_id,reason,created) VALUES(?,?,?,?)", (lid, g.user["id"], reason[:500], now()))
        get_db().commit()
        flash("Thanks - an admin will review this listing.", "ok")
    return redirect(url_for("listing", lid=lid))


@app.route("/admin")
@admin_required
def admin():
    db = get_db()
    reports = db.execute("SELECT r.*, l.title, u.name AS reporter FROM reports r LEFT JOIN listings l ON l.id=r.listing_id "
                         "JOIN users u ON u.id=r.reporter_id ORDER BY r.resolved, r.id DESC").fetchall()
    one = lambda s: db.execute(s).fetchone()[0]  # noqa: E731
    stats = {"users": one("SELECT COUNT(*) FROM users"), "listings": one("SELECT COUNT(*) FROM listings WHERE status='Available'"),
             "deals": one("SELECT COUNT(*) FROM deals WHERE status='active'"),
             "completed": one("SELECT COUNT(*) FROM deals WHERE status='completed'")}
    default_admin = check_password_hash(g.user["password_hash"], "admin123")
    return render_template("admin.html", reports=reports, stats=stats, default_admin=default_admin,
                           users=db.execute("SELECT * FROM users ORDER BY id DESC").fetchall())


@app.route("/admin/resolve/<int:rid>", methods=["POST"])
@admin_required
def resolve(rid):
    get_db().execute("UPDATE reports SET resolved=1 WHERE id=?", (rid,))
    get_db().commit()
    return redirect(url_for("admin"))


@app.route("/admin/verify/<int:uid>", methods=["POST"])
@admin_required
def admin_verify(uid):
    """Fallback when a student's verification email can't be delivered: the admin confirms them by hand."""
    get_db().execute("UPDATE users SET verified=1, code=NULL WHERE id=?", (uid,))
    get_db().commit()
    flash("User verified manually.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/email", methods=["GET", "POST"])
@admin_required
def admin_email():
    """Connect a sender mailbox so verification codes really reach students' inboxes (no .env editing needed)."""
    if request.method == "POST":
        f = request.form
        try:
            port = int(f.get("port") or 587)
        except ValueError:
            port = 587
        mode = f.get("mode") if f.get("mode") in ("starttls", "ssl", "none") else "starttls"
        mailer.save_config(dict(host=f.get("host", ""), port=port, user=f.get("user", ""), password=f.get("password", ""),
                                sender=f.get("sender", ""), mode=mode))
        if f.get("action") == "test":
            to = f.get("test_to", "").strip() or g.user["email"]
            ok, err = mailer.send(to, f"{SITE_NAME} test email", f"If you can read this, {SITE_NAME} email works.\n")
            flash(f"✅ Test email sent to {to}. Check the inbox (and Spam). If it arrives, student codes will too." if ok
                  else f"❌ Test failed: {err}", "ok" if ok else "error")
        else:
            flash("Email settings saved.", "ok")
        return redirect(url_for("admin_email"))
    cfg = mailer.get_config()
    return render_template("admin_email.html", cfg=cfg, has_password=bool(cfg["password"]),
                           providers=mailer.PROVIDERS, configured=mailer.is_configured(cfg))


# ================================================================ settings (colours, profile, password)
@app.route("/settings")
def settings():
    return render_template("settings.html")


@app.route("/settings/theme", methods=["POST"])
@login_required
def settings_theme():
    """Saves a logged-in user's colour theme so it follows them to other devices (guests use browser storage)."""
    data = request.get_json(silent=True) or {}
    clean = None if data.get("reset") else config.clean_theme(data)
    get_db().execute("UPDATE users SET theme=? WHERE id=?", (json.dumps(clean) if clean else None, g.user["id"]))
    get_db().commit()
    return jsonify(ok=True, theme=clean)


@app.route("/settings/profile", methods=["POST"])
@login_required
def settings_profile():
    name = request.form.get("name", "").strip()[:60]
    college = request.form.get("college") if request.form.get("college") in LOCATIONS else g.user["college"]
    if not name:
        flash("Please enter your name.", "error")
    else:
        get_db().execute("UPDATE users SET name=?, college=? WHERE id=?", (name, college, g.user["id"]))
        get_db().commit()
        flash("Profile updated.", "ok")
    return redirect(url_for("settings"))


@app.route("/settings/password", methods=["POST"])
@login_required
def settings_password():
    cur, new = request.form.get("current", ""), request.form.get("new", "")
    if not check_password_hash(g.user["password_hash"], cur):
        flash("Your current password is wrong.", "error")
    elif len(new) < 6:
        flash("The new password must be at least 6 characters.", "error")
    else:
        get_db().execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(new), g.user["id"]))
        get_db().commit()
        flash("Password changed.", "ok")
    return redirect(url_for("settings"))


# ================================================================ AI assistant
GUIDE = """You are UniReUse Assistant, a friendly helper inside a campus-only second-hand marketplace for university students.
Explain how the system works in short, clear answers (max ~120 words). Facts about the system:
- Sign up with a university email, then enter the 6-digit code emailed to you (valid 10 minutes, check Spam, use Resend).
- Sell: '+ Sell' button; choose For sale / Swap only / Free; tick 'Open to swap offers' to allow swaps; Move-Out Bundle groups many items with an expiry.
- Buyers can Buy now (instant deal at listed price), Make an offer, or Propose a swap using one of their own listings (optional cash top-up).
- Seller can Accept, set a special price just for that buyer (counter), or Reject - a reason is REQUIRED when rejecting (buyer or seller).
- When a deal is made the item disappears from the dashboard and only the buyer and seller see it (My List > My deals).
- After an offer, a progress panel (in the chat and My List) shows: Offer made, Offer accepted, Meet-up agreed, Verified by both, Completed.
- Either person proposes a meet-up (date, hour, minute, AM/PM, campus place, payment); the other accepts or suggests another time.
- After meeting, BOTH seller and buyer press their own confirm button (hand-over / received). Only then is the transaction complete.
- Either side can cancel an active deal (also after meet-up, before both confirm) from My List; the item returns to the dashboard.
- Chat supports sending photos and videos with the paperclip button. Settings (menu) lets users pick colours, dark mode, roundness and text size.
- My List: edit listings with the Edit button, delete, view offers and deals. Notifications: bell icon badge and pop-up toasts for new messages/offers.
- Safety: meet at campus points in daylight, inspect before paying, report suspicious listings.
Never invent features that are not listed."""

KB = [
    (["hello", "hi ", "hey", "salam", "good morning"], "Hi! 👋 I'm the UniReUse assistant. Ask me how to sell, make offers, swap items, cancel a deal or fix email verification.", ["How do I sell?", "How do swaps work?", "How do offers work?"]),
    (["how do i sell", "sell", "post", "upload", "create listing", "list an item", "add item"], "To sell: click **+ Sell**, fill in title, category, condition, price and a campus meet-up point, add a photo, then Publish. Pick *Free* to give away or *Swap only* to trade. Tick **Open to swap offers** if you'd accept a swap on a normal listing.", ["What is a Move-Out Bundle?", "How do I edit a listing?"]),
    (["bundle", "move-out", "move out", "graduat", "moving out"], "A **Move-Out Bundle** groups several items into one listing with a bundle price and an expiry countdown. Use *Create Move-Out Bundle* on the home page. Buyers see how much they save vs buying items separately.", ["How do I sell?"]),
    (["counter", "special price", "change the price", "change price", "lower the price", "discount"], "After a buyer makes an offer, you can set a **special price just for that buyer** in the offer card inside the chat. Only that buyer sees it; the public price doesn't change. They can accept it or decline with a reason.", ["What happens when I reject?"]),
    (["reject", "decline", "reason", "refuse"], "Rejecting an offer **requires a reason** (min. 3 characters). The other person sees it right in the chat, so they understand why. Buyers must also give a reason when declining a special price.", ["How do offers work?"]),
    (["offer", "bargain", "negotiat", "haggle"], "Open an item and enter your offer (RM) → the seller gets a notification. They can **Accept** (deal made), **set a special price** for you, or **Reject with a reason**. You can withdraw an open offer anytime. Follow everything in 💬 Chat.", ["How do swaps work?", "What is a deal?"]),
    (["swap", "trade", "exchange", "barter"], "**Swaps:** open a listing marked 🔄 Swap-friendly → *Propose a swap* → choose one of your own available items (optionally add a cash top-up) → send. The seller can accept, ask for a different top-up, or reject with a reason. When accepted, **both items** leave the dashboard and appear in each other's My List.", ["How do I cancel a deal?"]),
    (["buy now", "buy", "purchase", "claim"], "On any For-sale or Free item press **Buy now** / **Claim for free** to make a deal instantly at the listed price. Prefer to negotiate? Make an offer instead. After a deal, chat to agree the meet-up time.", ["What is a deal?"]),
    (["transaction", "hand over", "handover", "confirm", "received", "completed", "progress", "step", "both sides"], "After the seller accepts an offer, a **progress panel** appears in the chat (and in My List): *Offer made → Offer accepted → Meet-up agreed → Verified by both → Completed*. After you meet, **seller and buyer each press their own confirm button** (hand-over / received). The deal completes only when both have confirmed.", ["How do I set a meet-up time?", "How do I cancel a deal?"]),
    (["meet-up", "meetup", "meet up", "schedule", "what time", "time and place", "when and where", "am or pm", "pm"], "In the progress panel choose **Propose meet-up**: pick the date, hour, minutes and **AM/PM**, the campus place and how you'll pay. The other person presses **Accept** or suggests another time. Both of you get a notification each time.", ["How does the transaction finish?"]),
    (["photo", "video", "picture", "image", "attach", "paperclip", "send file"], "In any chat press the **📎 paperclip**, choose a photo (JPG/PNG/WEBP/GIF) or a video (MP4/MOV/WEBM) and Send. Only you and the other person can open it. Limits: photos 10 MB, videos 40 MB.", []),
    (["colour", "color", "theme", "dark mode", "settings", "customi", "appearance", "font size"], "Open the **☰ menu → Settings**. Pick a colour preset or create your own (4 colours), choose Light / Dark / Auto, rounded corners and text size. It saves instantly and follows your account.", []),
    (["deal", "disappear", "hidden", "dashboard", "where did my item go"], "When a deal is made the item **disappears from the dashboard**. Only the buyer (My List → *Deals I'm buying*) and the seller (My List → *My listings*) can see it. If someone backs out, cancel the deal and it returns to the dashboard.", ["How do I cancel a deal?"]),
    (["cancel", "change my mind", "changed my mind", "back out", "relist", "return to"], "Go to **My List**, find the deal and press **Cancel deal** (add a short reason). It works for both buyer and seller, even after meeting up. The item instantly returns to the dashboard and the other person is notified.", ["What is a deal?"]),
    (["edit", "update listing", "change listing", "modify"], "Go to **My List → My listings → Edit**. You can change the title, price, photo, meet-up point, swap settings and bundle items. Items in an active deal can't be edited - cancel the deal first.", []),
    (["delete", "remove listing", "remove item"], "In **My List → My listings** press **Delete**. If the item is in a deal, cancel the deal first.", []),
    (["verify", "verification", "code", "otp", "not receive", "didn't receive", "email"], "Verification code not arriving? 1) Check **Spam/Junk**. 2) Press **Resend code** (wait 60s between tries). 3) Made a typo? Press *Use a different email*. Codes last 10 minutes. If you run the server yourself, set the SMTP details in `.env` (see README).", ["How do I sign up?"]),
    (["sign up", "register", "account", "login", "log in", "password"], "Sign up with your **university email** (e.g. name@student.uitm.edu.my), choose a password, then enter the 6-digit code we email you.", ["I didn't get the email code"]),
    (["notification", "notify", "alert", "unread", "bell"], "You'll see a **🔔 badge** in the top bar and a pop-up for every new message, offer, rejection or deal. Open 💬 Chat to read them - unread threads are highlighted.", []),
    (["safe", "scam", "meet", "location", "campus point", "fraud"], "Stay safe: meet at the listed campus point in daylight, inspect the item before paying, never share your password, and use **Report this listing** on anything suspicious. Admins review all reports.", []),
    (["free", "giveaway", "give away", "donate"], "Choose **Free** as the listing type to give something away. Students press *Claim for free* and you arrange the pick-up in chat.", []),
    (["favourite", "favorite", "save"], "Press **♡ Save** on a listing. Saved items appear at the bottom of My List.", []),
    (["report", "abuse"], "Open the listing and use **🚩 Report this listing**. An admin reviews it and can remove it.", []),
    (["what is", "about", "unireuse", "help", "what can you do"], "UniReUse is a campus-only marketplace where verified students **buy, sell, swap and give away** second-hand items, with offers, special prices, Move-Out Bundles and meet-ups on campus.", ["How do I sell?", "How do swaps work?"]),
]


def assistant_context():
    if not g.user or not g.user["verified"]:
        return "The user is not logged in."
    db, me = get_db(), g.user["id"]

    def n(sql):
        return db.execute(sql, (me,)).fetchone()[0]

    on_mine = n("SELECT COUNT(*) FROM offers o JOIN listings l ON l.id=o.listing_id "
                "WHERE l.seller_id=? AND o.status IN ('pending','countered')")
    mine = n("SELECT COUNT(*) FROM offers WHERE buyer_id=? AND status IN ('pending','countered')")
    buying = n("SELECT COUNT(*) FROM deals WHERE buyer_id=? AND status='active'")
    unread = n("SELECT COUNT(*) FROM messages WHERE receiver_id=? AND is_read=0")
    return (f"User {g.user['name']} has: {on_mine} open offers on their items, {mine} open offers they made, "
            f"{buying} deals they are buying, {unread} unread messages.")


def rule_reply(text):
    t = " " + text.lower().strip() + " "
    if re.search(r"\b(my offers?|my deals?|status|pending|what should i do|anything new|updates?)\b", t):
        if g.user:
            return assistant_context().replace("User", "You,", 1).replace(" has:", " have:") + " Open **My List** for details and 💬 Chat for messages.", ["How do offers work?"]
        return "Log in first and I can summarise your offers and deals.", []
    best, score = None, 0
    for kws, ans, chips in KB:
        s = sum(len(k.split()) + (1 if len(k) > 5 else 0) for k in kws if k in t)
        if s > score:
            best, score = (ans, chips), s
    if best:
        return best
    return ("I'm not sure about that one. I can help with selling, offers, special prices, swaps, deals, cancelling, editing listings, "
            "notifications and email verification."), ["How do I sell?", "How do swaps work?", "How do offers work?", "How do I cancel a deal?"]


def llm_reply(message):
    """Optional: richer answers if ANTHROPIC_API_KEY is set. Falls back to rules on any error."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    try:
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps({"model": os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5"), "max_tokens": 400,
                             "system": GUIDE + "\n" + assistant_context(),
                             "messages": [{"role": "user", "content": message[:800]}]}).encode(),
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())["content"][0]["text"]
    except Exception as e:  # noqa: BLE001
        print("[UniReUse] assistant LLM fallback:", e)
        return None


@app.route("/api/assistant", methods=["POST"])
def api_assistant():
    msg = (request.get_json(silent=True) or {}).get("message", "").strip()
    if not msg:
        return jsonify(reply="Type a question and I'll help!", chips=[])
    ai = llm_reply(msg)
    if ai:
        return jsonify(reply=ai, chips=[])
    reply, chips = rule_reply(msg)
    return jsonify(reply=reply, chips=chips)


# ================================================================ errors
@app.errorhandler(403)
def e403(_):
    return render_template("error.html", msg="You don't have permission to do that."), 403


@app.errorhandler(404)
def e404(_):
    return render_template("error.html", msg="Page not found (it may be in a private deal)."), 404


@app.errorhandler(413)
def e413(_):
    return render_template("error.html", msg=f"That file is too large. Photos can be up to {md.MAX_IMAGE_MB} MB and "
                                              f"videos up to {md.MAX_VIDEO_MB} MB."), 413


@app.errorhandler(400)
def e400(e):
    return render_template("error.html", msg=getattr(e, "description", "Bad request")), 400


init_db()

if __name__ == "__main__":
    # Prefer:  python run.py   (nicer launcher). Debug is OFF unless you ask for it,
    # because Flask's debugger lets anyone who can reach the page run code.
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")),
            debug=os.environ.get("FLASK_DEBUG") == "1")
