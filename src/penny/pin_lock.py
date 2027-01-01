"""Optional PIN lock for the web UI: a guard against accidental reads.

When ``PENNY_PIN`` is set, every request needs a cookie that the unlock page sets
after the PIN was typed once. The PIN is global runtime config, not a password:
whoever can see the machine's environment or the server's startup line knows it.
A short lockout after repeated wrong PINs keeps guessing slow.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

ENV_VAR = "PENNY_PIN"
COOKIE = "penny_unlock"
UNLOCK_PATH = "/unlock"
MAX_FAILURES = 5
LOCKOUT_SECONDS = 30
COOKIE_MAX_AGE = 365 * 24 * 3600

_failures = 0
_locked_until = 0.0


def generate_pin(digits: int = 6) -> str:
    return "".join(secrets.choice("0123456789") for _ in range(digits))


def current_pin() -> str | None:
    return os.environ.get(ENV_VAR, "").strip() or None


def _token(pin: str) -> str:
    # Changing the PIN invalidates every cookie issued for the old one.
    return hmac.new(pin.encode(), b"penny-unlock", hashlib.sha256).hexdigest()


def _page(message: str = "", status_code: int = 200) -> HTMLResponse:
    note = f'<p class="note">{message}</p>' if message else ""
    return HTMLResponse(
        f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Penny</title><style>
body{{font-family:-apple-system,system-ui,sans-serif;display:flex;min-height:100vh;
margin:0;align-items:center;justify-content:center;background:#F7F7F4;color:#202824}}
form{{display:flex;flex-direction:column;gap:12px;width:min(80vw,280px)}}
input{{font-size:28px;letter-spacing:8px;text-align:center;padding:12px;
border:1px solid #E5E7E2;border-radius:10px}}
button{{font-size:18px;padding:12px;border:0;border-radius:10px;background:#204E40;color:#fff}}
.note{{color:#A05240;text-align:center;margin:0}}</style></head>
<body><form method="post" action="{UNLOCK_PATH}"><h1>Penny</h1>{note}
<input name="pin" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]*"
 autofocus aria-label="PIN"><button type="submit">Unlock</button></form></body></html>""",
        status_code=status_code,
    )


async def pin_lock(request: Request, call_next) -> Response:
    pin = current_pin()
    if pin is None:
        return await call_next(request)

    if request.url.path == UNLOCK_PATH:
        if request.method == "POST":
            return await _unlock(request, pin)
        return _page()

    if hmac.compare_digest(request.cookies.get(COOKIE, ""), _token(pin)):
        return await call_next(request)
    if request.url.path.startswith("/api/"):
        return Response("Locked.", status_code=401)
    return RedirectResponse(UNLOCK_PATH, status_code=303)


async def _unlock(request: Request, pin: str) -> Response:
    global _failures, _locked_until
    if time.monotonic() < _locked_until:
        return _page("Too many tries. Wait a moment.", status_code=429)

    body = (await request.body()).decode("utf-8", "replace")
    typed = ""
    for pair in body.split("&"):
        key, _, value = pair.partition("=")
        if key == "pin":
            typed = value.strip()
    if not hmac.compare_digest(typed, pin):
        _failures += 1
        if _failures >= MAX_FAILURES:
            _failures = 0
            _locked_until = time.monotonic() + LOCKOUT_SECONDS
        return _page("Wrong PIN.", status_code=401)

    _failures = 0
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(COOKIE, _token(pin), max_age=COOKIE_MAX_AGE, httponly=True, samesite="lax")
    return response
