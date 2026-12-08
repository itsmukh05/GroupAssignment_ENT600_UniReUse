"""UniReUse settings you are MOST likely to edit.

Change values here to adapt the site to your campus. Nothing else needs to change.
This file has no routes and no database code, so editing it cannot break the app structure.
"""
import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))


def load_env():
    """Tiny .env loader (KEY=VALUE per line) so you don't need python-dotenv."""
    path = os.path.join(BASE, ".env")
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()

# ---------------------------------------------------------------- who may register
# Sub-domains match automatically (siswa.um.edu.my matches "um.edu.my").
# Override without editing code:  ALLOWED_EMAIL_DOMAINS="uitm.edu.my,um.edu.my"  in .env
ALLOWED_DOMAINS = tuple(d.strip().lower() for d in os.environ.get(
    "ALLOWED_EMAIL_DOMAINS",
    "uitm.edu.my,siswa.um.edu.my,student.usm.my,graduate.utm.my,edu.my").split(",") if d.strip())
ALLOW_ANY_EMAIL = os.environ.get("ALLOW_ANY_EMAIL") == "1"   # testing only

# ---------------------------------------------------------------- marketplace lists
CATEGORIES = {
    "Electronics": "💻", "Textbooks": "📚", "Hostel Essentials": "🛏️",
    "Lab & Study Gear": "🥼", "Furniture": "🪑", "Appliances": "🔌",
    "Sports": "🏀", "Clothing": "👕", "Others": "📦",
}
CONDITIONS = ["Brand new", "Like new", "Good", "Fair", "For parts"]
LOCATIONS = ["Kolej Perdana", "Kolej Seroja", "Kolej Mawar", "Kolej Cempaka",
             "Faculty of Computer Science & Maths (FSKM)", "Main Library",
             "Student Centre / Cafeteria", "Main Gate", "Off-campus (nearby)"]
TYPES = {"sell": "For sale", "exchange": "Swap only", "free": "Free"}

# How the buyer pays at the meet-up (the first one is the default for priced items).
PAYMENT_METHODS = ["Cash at meet-up", "DuitNow QR / bank transfer", "No payment (free / swap)"]

# ---------------------------------------------------------------- colour themes
# Every student can pick one of these (or make their own) in Settings.
# brand = top bar & buttons, brand2 = secondary green panel, accent = orange highlights, bg = page background
DEFAULT_THEME = {"preset": "thrift", "brand": "#0a3d2e", "brand2": "#12a05c", "accent": "#f59e2b",
                 "bg": "#f6eddc", "mode": "light", "radius": 18, "font": 100}

THEME_PRESETS = {
    "thrift":   {"label": "Thrift Green", "brand": "#0a3d2e", "brand2": "#12a05c", "accent": "#f59e2b", "bg": "#f6eddc"},
    "aurora":   {"label": "Aurora",       "brand": "#3730a3", "brand2": "#7c3aed", "accent": "#06b6d4", "bg": "#f1f2fb"},
    "ocean":    {"label": "Ocean",        "brand": "#0c4a6e", "brand2": "#0891b2", "accent": "#f97316", "bg": "#edf6f9"},
    "sunset":   {"label": "Sunset",       "brand": "#7c2d12", "brand2": "#e11d48", "accent": "#f59e0b", "bg": "#fdf0e6"},
    "rose":     {"label": "Rose",         "brand": "#831843", "brand2": "#db2777", "accent": "#fbbf24", "bg": "#fdf0f4"},
    "midnight": {"label": "Midnight",     "brand": "#0f172a", "brand2": "#334155", "accent": "#38bdf8", "bg": "#eceff4"},
}

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def clean_theme(data):
    """Validate a theme sent from the browser. Returns a safe dict or None."""
    if not isinstance(data, dict):
        return None
    out = {}
    for k in ("brand", "brand2", "accent", "bg"):
        v = str(data.get(k, DEFAULT_THEME[k]))
        out[k] = v.lower() if _HEX.match(v) else DEFAULT_THEME[k]
    out["preset"] = data.get("preset") if data.get("preset") in THEME_PRESETS else "custom"
    out["mode"] = data.get("mode") if data.get("mode") in ("light", "dark", "auto") else "light"
    for k, lo, hi in (("radius", 6, 30), ("font", 90, 120)):
        try:
            out[k] = max(lo, min(hi, int(data.get(k, DEFAULT_THEME[k]))))
        except (TypeError, ValueError):
            out[k] = DEFAULT_THEME[k]
    return out
