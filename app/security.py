"""
Who may talk to the dashboard (it can place orders, so this matters).

  * This computer (127.0.0.1) — no password.
  * Any other device (your phone) — only if DASHBOARD_PASSWORD (6+ characters) is set
    in .env, after signing in. 5 wrong tries lock that device out for 5 minutes.
  * Requests coming from other websites (cross-origin POSTs, DNS-rebinding hosts) are refused.

Plain HTTP on your own Wi-Fi is not encrypted. Never port-forward this to the internet;
for access from outside home use a private VPN such as Tailscale.
"""
import hmac
import ipaddress
import os
import secrets
import time
from datetime import timedelta
from urllib.parse import urlsplit

from flask import jsonify, redirect, request, session

MIN_LEN = 6
MAX_TRIES, LOCK_SECONDS = 5, 300

LOGIN_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Options Desk — sign in</title><style>
body{margin:0;min-height:100dvh;display:grid;place-items:center;background:#18202C;font-family:system-ui,sans-serif}
form{background:#fff;border-radius:12px;padding:24px;width:min(340px,calc(100% - 32px));box-sizing:border-box}
h1{font-size:20px;margin:0 0 14px}input,button{width:100%;box-sizing:border-box;font-size:16px;min-height:48px;border-radius:8px}
input{border:1px solid #D3D9E1;padding:0 12px;margin-bottom:10px}button{border:0;background:#3446B8;color:#fff;font-weight:600}
p{color:#B3261E;font-size:14px}</style>
<form method="post" action="/login"><h1>Options Desk</h1>
<input type="password" name="password" placeholder="Dashboard password" aria-label="Dashboard password" required autofocus>
<button>Sign in</button>__MSG__</form>"""


def password():
    p = os.getenv("DASHBOARD_PASSWORD", "").strip()
    return p if len(p) >= MIN_LEN else ""


def _is_loopback(addr):
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def _host_ok(host):
    """Only 'localhost' or a literal IP — a foreign domain pointing at us is DNS rebinding."""
    name = urlsplit(f"//{host}").hostname or ""
    allowed = os.getenv("ALLOWED_HOSTS", "").split(",") + [os.getenv("RENDER_EXTERNAL_HOSTNAME", "")]
    if name == "localhost" or (name and name in allowed):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def protect(app):
    app.secret_key = secrets.token_bytes(32)  # a restart signs every device out
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=12))
    failures = {}  # ip -> [count, first_failure_time]

    def page(msg="", code=200):
        return LOGIN_PAGE.replace("__MSG__", f"<p>{msg}</p>" if msg else ""), code

    @app.route("/healthz")
    def healthz():
        return "ok", 200, {"Cache-Control": "no-store"}  # keep-alive / platform health check; reveals nothing

    @app.before_request
    def gate():
        if request.path == "/healthz":
            return None
        if not _host_ok(request.host):
            return jsonify(success=False, error="Unknown host name"), 403
        origin = request.headers.get("Origin")
        if request.method != "GET" and origin and urlsplit(origin).netloc != request.host:
            return jsonify(success=False, error="Cross-site request refused"), 403
        # Behind a proxy (Render) every request looks local; a forwarded header means it came from outside.
        local = _is_loopback(request.remote_addr) and not request.headers.get("X-Forwarded-For")
        if local or session.get("ok"):
            return None
        if not password():
            return jsonify(success=False, error="Remote access is off. Set DASHBOARD_PASSWORD in .env."), 403
        if request.path == "/login" or request.path.startswith("/static/"):
            return None
        if request.path.startswith("/api/"):
            return jsonify(success=False, error="Sign in required"), 401
        return redirect("/login")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return page()
        ip = request.remote_addr
        count, since = failures.get(ip, [0, 0])
        if count >= MAX_TRIES and time.time() - since < LOCK_SECONDS:
            return page("Too many wrong tries. Wait 5 minutes.", 429)
        if count >= MAX_TRIES:
            count = 0
        if password() and hmac.compare_digest(request.form.get("password", "").encode(), password().encode()):
            failures.pop(ip, None)
            session.permanent = True
            session["ok"] = True
            return redirect("/")
        failures[ip] = [count + 1, since if count else time.time()]
        time.sleep(0.5)
        return page("Wrong password.", 401)
