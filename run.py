"""Start UniReUse.

    python run.py             only this computer      -> http://127.0.0.1:5000
    python run.py --lan       share on your Wi-Fi     -> friends open http://<your-ip>:5000
    python run.py --port 8080 use another port
    python run.py --no-browser

Uses `waitress` (pure-Python production server, works on Windows/Mac/Linux) when it is
installed, otherwise falls back to Flask's built-in server.
"""
import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
os.chdir(HERE)   # so it works no matter which folder you launch it from

if sys.version_info < (3, 9):
    sys.exit("UniReUse needs Python 3.9 or newer. Download it from https://www.python.org/downloads/")

try:
    import flask  # noqa: F401
except ImportError:
    sys.exit("Flask is not installed. Run:  pip install -r requirements.txt\n"
             "(or just double-click run.bat on Windows / run.command on Mac / run.sh on Linux)")


def lan_ip():
    """Best-effort local network address (no traffic is actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser(description="Run the UniReUse marketplace")
    ap.add_argument("--lan", action="store_true", help="let other devices on your Wi-Fi/network open the site")
    ap.add_argument("--host", default=None, help="advanced: bind address (default 127.0.0.1, or 0.0.0.0 with --lan)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "5000")))
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    host = a.host or ("0.0.0.0" if a.lan else "127.0.0.1")

    # Import after argument parsing so --help is instant and errors are friendly.
    from app import app, smtp_configured

    local_url = f"http://127.0.0.1:{a.port}"
    print("\n  ♻️  UniReUse is starting…\n")
    print(f"  On this computer : {local_url}")
    if host == "0.0.0.0":
        ip = lan_ip()
        if ip:
            print(f"  Other devices    : http://{ip}:{a.port}   (same Wi-Fi / network)")
        print("  Tip: if others can't connect, allow Python through your firewall.")
    else:
        print("  (private to this computer - add --lan to share on your Wi-Fi)")
    if not smtp_configured():
        print("\n  ⚠ Email is not set up yet: verification codes are shown on screen (demo mode).")
        print("    Copy .env.example to .env and add your SMTP details to send real emails.")
    print("\n  Press Ctrl+C to stop.\n")

    if not a.no_browser:
        threading.Thread(target=lambda: (time.sleep(1.2), webbrowser.open(local_url)), daemon=True).start()

    try:
        from waitress import serve
        serve(app, host=host, port=a.port, threads=8)
    except ImportError:
        app.run(host=host, port=a.port, debug=False, threaded=True)
    except OSError as e:
        sys.exit(f"\n  Could not start on port {a.port}: {e}\n  Another program may be using it - try:  python run.py --port {a.port + 1}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n  Stopped. Bye! 👋")
