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
    """A phone-style keypad; it submits by itself once the PIN has enough digits."""
    length = len(current_pin() or "") or 6
    note = f'<p class="note">{message}</p>' if message else '<p class="note">&nbsp;</p>'
    keys = "".join(
        f'<button type="button" class="key" data-d="{d}">{d}</button>' for d in "123456789"
    )
    return HTMLResponse(
        f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, user-scalable=no">
<title>Penny</title><style>
body{{font-family:-apple-system,system-ui,sans-serif;display:flex;min-height:100vh;margin:0;
align-items:center;justify-content:center;background:#F7F7F4;color:#202824;
-webkit-user-select:none;user-select:none}}
.card{{background:#fff;border:1px solid #E5E7E2;border-radius:18px;padding:32px 28px 28px;
box-shadow:0 1px 2px rgba(32,40,36,.05),0 8px 24px rgba(32,40,36,.06)}}
main{{display:flex;flex-direction:column;align-items:center;gap:18px}}
.mark{{width:44px;height:44px;border-radius:50%;background:#204E40;color:#fff;display:flex;
align-items:center;justify-content:center;font-family:Georgia,serif;font-size:24px;font-weight:600}}
h1{{font-family:"Source Serif 4",Georgia,serif;margin:-6px 0 0;font-size:28px;font-weight:600}}
.sub{{margin:-12px 0 4px;color:#626C66;font-size:14px}}
.dots{{display:flex;gap:14px;height:14px;margin-bottom:6px}}
.dot{{width:12px;height:12px;border-radius:50%;border:1.5px solid #204E40;transition:background .1s}}
.dot.on{{background:#204E40}}
.pad{{display:grid;grid-template-columns:repeat(3,72px);gap:12px 16px}}
.key{{width:72px;height:64px;border-radius:14px;border:1px solid #E5E7E2;background:#F7F7F4;color:#204E40;
font-size:26px;font-weight:500;font-variant-numeric:tabular-nums;font-family:inherit;
-webkit-tap-highlight-color:transparent}}
.key:active{{background:#E6EEE8;border-color:#B4CABC}}
.key.ghost{{background:none;border:0;font-size:18px;color:#626C66}}
.note{{color:#A05240;margin:0;min-height:1.2em}}
</style></head><body><main class="card">
<div class="mark">P</div><h1>Penny</h1><p class="sub">Enter PIN</p>{note}
<div class="dots" aria-hidden="true">{"".join('<span class="dot"></span>' for _ in range(length))}</div>
<form method="post" action="{UNLOCK_PATH}" id="f">
<input type="hidden" name="pin" id="pin">
<div class="pad">{keys}<span></span><button type="button" class="key" data-d="0">0</button>
<button type="button" class="key ghost" id="del" aria-label="Delete">⌫</button></div>
<noscript><input name="pin" inputmode="numeric"><button>Unlock</button></noscript>
</form></main><script>
const n={length},pin=document.getElementById('pin'),dots=[...document.querySelectorAll('.dot')];
const show=()=>dots.forEach((d,i)=>d.classList.toggle('on',i<pin.value.length));
document.querySelectorAll('.key[data-d]').forEach(k=>k.addEventListener('click',()=>{{
  if(pin.value.length>=n)return; pin.value+=k.dataset.d; show();
  if(pin.value.length===n)setTimeout(()=>document.getElementById('f').submit(),120);
}}));
document.getElementById('del').addEventListener('click',()=>{{pin.value=pin.value.slice(0,-1);show();}});
</script></body></html>""",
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
