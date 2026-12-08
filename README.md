# UniReUse v3 – campus second-hand marketplace (Python / Flask)

100% Python (Flask + SQLite). The website runs on **your own computer** and opens in any browser. No Node, no database server.

## What changed in v3 and WHICH FILE to edit
Each file has one job, so you can change one thing without breaking the rest.

| I want to change... | Edit this file |
|---|---|
| Campuses/emails allowed, categories, conditions, meet-up places, payment methods, **colour presets** | `config.py` |
| Verification email sending, Gmail/Outlook presets, error messages | `mailer.py` |
| Progress steps (names, icons, percentages), meet-up time rules (how far ahead) | `deals.py` |
| Photo/video size limits and allowed file types | `media.py` |
| Look: colours, fonts, spacing, cards, header | `static/style.css` |
| Theme engine (Settings page colours, dark mode) | `static/theme.js` |
| Browser behaviour: notifications, live chat refresh, attach preview, assistant | `static/app.js` |
| Header / menu / login bar / footer | `templates/base.html` |
| Home page text ("Buy, sell, swap & give away...") and filters | `templates/index.html` |
| Product card | `templates/_card.html` |
| Progress panel (meet-up form, both-side verification) | `templates/_deal_panel.html`, `templates/_progress.html` |
| Chat screen / messages / photo+video display | `templates/chat.html`, `templates/_chat_msgs.html` |
| Settings (colours, profile, password) | `templates/settings.html` |
| Admin pages | `templates/admin.html`, `templates/admin_email.html` |
| Verify / sign-up pages | `templates/verify.html`, `templates/register.html` |
| Logo | `templates/_logo.html` (in-page) and `static/logo.svg` (browser tab) |
| Database, routes, business rules | `app.py` (only if you change how the system works) |

Rule of thumb: wording and layout -> `templates/`, appearance -> `static/style.css`, lists and limits -> `config.py`, `deals.py`, `media.py`.
Never needed for normal edits: `run.py`, `run.bat`, `run.sh`, `run.command`.

### New in v3
- **Transaction flow after an offer:** Offer made -> Offer accepted -> Meet-up agreed -> **Verified by both** -> Completed. The deal only completes when BOTH seller and buyer press confirm (either can undo before the other confirms). Completed items become *Sold*.
- **Progress panel** with % bar at the top of every chat and in My List.
- **Meet-up scheduling** with date, hour, minutes and **AM/PM**, place, note and payment method; the other person accepts or suggests another time.
- **Photos and videos in chat** (private: only the two people can open them).
- **Header login bar**; the search bar is hidden on login/sign-up/verify pages.
- **Settings -> Appearance:** presets, own colours, light/dark/auto, roundness, text size. Saved to the account (or browser if logged out).
- **Email fix:** Admin -> Email setup page, clear error messages, delivery status shown to the student and admin, manual verify fallback.
- UI restyled after the "Second Hand Store" reference (dark green bar, cream page, orange accents, "Shop By" filters).

## Quick start (anyone can do this)
1. Install **Python 3.9+** from https://www.python.org/downloads/ (Windows: tick **"Add python.exe to PATH"**).
2. Unzip this folder, then start it:

| Your computer | Start it |
|---------------|----------|
| **Windows** | double-click **`run.bat`** |
| **Mac** | double-click **`run.command`** (first time: right-click → Open) |
| **Linux** | `./run.sh` |
| Any (manual) | `pip install -r requirements.txt` then `python run.py` |

The first run sets itself up (about a minute, needs internet) and opens **http://127.0.0.1:5000** in your browser.
Press **Ctrl+C** in the window to stop. Demo data is created automatically.

> Each computer has its **own separate data** (its own `unireuse.db`). That's perfect for demos and marking.
> To let *several people use the same marketplace*, share one computer (below) or put it online.

## Let friends / classmates use YOUR copy (same Wi-Fi)
```bash
python run.py --lan          # Windows: run.bat --lan      Mac/Linux: ./run.sh --lan
```
It prints an address like `http://192.168.1.23:5000`. Anyone on the same Wi-Fi opens that in their phone or laptop browser.
If they can't connect, allow Python through your firewall (Windows will ask the first time: choose *Private networks*).
Use `--port 8080` if 5000 is busy. Only use `--lan` on networks you trust; the demo accounts are public.

## Put it online (so anyone, anywhere can use it)
It's a standard Flask app (`app:app`), so any Python host works. Easiest free option: **PythonAnywhere**
1. Upload the folder, create a *Flask* web app pointing to `app.py` (WSGI object `app`).
2. In *Files*, copy `.env.example` → `.env` and set `SECRET_KEY` and your SMTP details.
3. Reload. For Render/Railway use start command `waitress-serve --port=$PORT app:app`.
Note: free hosts may reset local files; for a real launch move the database to a persistent disk or PostgreSQL.

## Run notes
`unireuse.db` (SQLite) is created on first run. An old v1 database upgrades in place; delete `unireuse.db` to reset.
`cp .env.example .env` (Windows: copy it in File Explorer) to set up email, see below. Not needed just to try the app.
`python test_email.py you@gmail.com` checks your email settings.

## Fixing "I don't receive the verification code"
The site cannot send email by itself. It needs ONE sender mailbox (e.g. a Gmail made for the project):
1. Run the app, log in as admin (`admin@student.uitm.edu.my` / `admin123`).
2. Menu (top-right) -> **Email setup**. Pick **Gmail**, enter the Gmail address and a 16-letter *App password*
   (Google Account -> Security -> 2-Step Verification -> App passwords).
3. Press **Save & send test**. A green message means students will now receive codes. A red message says exactly what is wrong.
- Not arriving? Check Spam/Junk first. School mail servers can delay a few minutes.
- Until this is set up the app is in **demo mode**: the code is shown on screen and the admin sees a warning.
- Emergency fallback: Admin -> Users -> **Verify manually**.
- You can still use `.env` (`SMTP_*` lines) or `python test_email.py you@example.com`.


## Deal flow
| Step | What happens |
|------|--------------|
| Buyer **makes an offer** | Seller gets a 🔔 notification and an offer card in the chat |
| Seller **accepts** | Deal made |
| Seller **sets a special price** | Only *that buyer* sees it (public price unchanged); buyer can accept or decline (reason required) |
| Seller **rejects** | A **reason is required**; shown to the buyer in the chat and My List |
| **Buy now / Claim free** (no offer) | Deal made instantly |
| **Deal made** | Item **disappears from the dashboard**; visible only to the seller (My listings) and buyer (**Deals I'm buying**). Other bidders are told it was reserved |
| Either side **cancels** (even after meet-up) | Item **returns to the dashboard**, the other person is notified |

## Swap / trade
Mark a listing *Open to swap offers* (or *Swap only*). A buyer picks one of **their own** listings, optionally adds a cash top-up.
Seller can accept, ask for a different top-up, or reject with a reason. When accepted **both items** leave the dashboard and
appear in each person's My List; cancelling from either side restores both.

## Other features
* **My List** – deals I'm buying, my listings with working **Edit / Delete / Cancel deal**, my offers (with rejection reasons), saved items
* **Notifications** – 🔔 unread badge, pop-up toasts, page-title counter, unread highlighting in Inbox, chat auto-refreshes every 3 s
* **AI assistant** (🤖 button) – answers how-to questions and summarises your offers/deals. Works offline with built-in knowledge;
  set `ANTHROPIC_API_KEY` in `.env` for free-form Claude answers
* **Move-Out Bundle**, campus meet-up points, Free listings, categories, filters, reports, admin dashboard
* **Logo** – original mark: a graduation cap inside a two-arrow recycling loop (`static/logo.svg`)

## Demo accounts
| Role  | Email                         | Password |
|-------|-------------------------------|----------|
| Admin | admin@student.uitm.edu.my     | admin123 |
| User  | aisyah@student.uitm.edu.my    | demo123  |
| User  | imran@student.uitm.edu.my     | demo123  |
| User  | farhan@student.uitm.edu.my    | demo123  |

Try it: log in as Imran → open the Standing fan → he already has a RM20 offer. Log in as Aisyah → 💬 Chat → accept / set a special price / reject.

## Limits (matches report Section 2.6)
No payment processing (cash at campus meet-up). Set a strong `SECRET_KEY` and use gunicorn before real deployment.
