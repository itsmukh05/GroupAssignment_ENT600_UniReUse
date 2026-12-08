"""Transaction helpers: progress steps and meet-up time handling.

Pure functions (no Flask, no database), so you can change wording, steps or time rules here
without touching routes. A "deal" is any mapping with the columns of the `deals` table.
"""
import re
from datetime import datetime, timedelta

FMT = "%Y-%m-%d %H:%M:%S"
MAX_DAYS_AHEAD = 90

# The progress panel. Edit labels/icons here (keep 5 entries - the logic below fills them in).
STEP_DEFS = [("Offer made", "💬"), ("Offer accepted", "🤝"), ("Meet-up agreed", "📅"),
             ("Verified by both", "✔️"), ("Completed", "🎉")]


def fmt_dt(s):
    """'2026-12-10 15:30:00' -> 'Thu 10 Dec 2026 · 3:30 PM'."""
    if not s:
        return ""
    try:
        dt = datetime.strptime(s, FMT)
    except ValueError:
        return str(s)
    h = dt.hour % 12 or 12
    return f"{dt.strftime('%a %d %b %Y')} · {h}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def rel_time(s, now=None):
    """'in 2h 15m' / 'in 3 days' / '10m ago'."""
    try:
        dt = datetime.strptime(s, FMT)
    except (TypeError, ValueError):
        return ""
    secs = int((dt - (now or datetime.now())).total_seconds())
    past, secs = secs < 0, abs(secs)
    d, h, m = secs // 86400, secs % 86400 // 3600, secs % 3600 // 60
    txt = f"{d} day{'s' if d != 1 else ''}" if d >= 2 else (f"{d * 24 + h}h {m}m" if (d or h) else f"{m}m")
    return f"{txt} ago" if past else f"in {txt}"


def parse_meet_time(date_s, hour_s, minute_s, ampm_s, now=None):
    """Combine the form fields (12-hour clock + AM/PM) -> ('YYYY-MM-DD HH:MM:SS', None) or (None, error)."""
    now = now or datetime.now()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_s or ""):
        return None, "Please pick a date."
    try:
        hour, minute = int(hour_s), int(minute_s)
    except (TypeError, ValueError):
        return None, "Please pick the hour and minutes."
    ampm = (ampm_s or "").upper()
    if not (1 <= hour <= 12 and 0 <= minute <= 59 and ampm in ("AM", "PM")):
        return None, "Please pick a valid time (hour 1-12, AM or PM)."
    try:
        d = datetime.strptime(date_s, "%Y-%m-%d")
    except ValueError:
        return None, "That date doesn't exist."
    dt = d.replace(hour=hour % 12 + (12 if ampm == "PM" else 0), minute=minute)
    if dt <= now:
        return None, "That time has already passed - pick a time in the future."
    if dt > now + timedelta(days=MAX_DAYS_AHEAD):
        return None, f"Pick a date within the next {MAX_DAYS_AHEAD} days."
    return dt.strftime(FMT), None


def _steps(flags, notes):
    out, current_set = [], False
    for i, (label, icon) in enumerate(STEP_DEFS):
        if flags[i]:
            state = "done"
        elif not current_set:
            state, current_set = "current", True
        else:
            state = "todo"
        out.append({"label": label, "icon": icon, "state": state, "note": notes[i] if i < len(notes) else ""})
    return out


def offer_progress(status):
    """Progress while an offer / swap proposal is still open."""
    note = "Waiting for the seller to answer" if status == "pending" else "Special price sent - waiting for the buyer"
    return {"steps": _steps([True, False, False, False, False], ["Sent", note]), "percent": 20, "stage": "offer"}


def deal_progress(d):
    """Progress of an accepted deal: agree meet-up -> both verify -> completed."""
    completed = d["status"] == "completed"
    meet_ok = d["meet_status"] == "confirmed" or completed
    sc, bc = bool(d["seller_confirmed_at"]), bool(d["buyer_confirmed_at"])
    if completed:
        pct = 100
    else:
        pct = 40 + (20 if meet_ok else 0) + (10 if sc else 0) + (10 if bc else 0)
    meet_note = ("Not scheduled yet" if d["meet_status"] in (None, "none") else
                 "Proposed - waiting for acceptance" if d["meet_status"] == "proposed" else fmt_dt(d["meet_at"]))
    verify_note = f"Seller {'✔' if sc else '⏳'} · Buyer {'✔' if bc else '⏳'}"
    notes = ["Sent", "Deal agreed", meet_note, verify_note, fmt_dt(d["completed_at"]) if completed else ""]
    return {"steps": _steps([True, True, meet_ok, completed, completed], notes), "percent": pct,
            "stage": "completed" if completed else "deal"}
