"""Sign-in for the private pages (contracts, bids, alerts, settings).

Who can sign in, in order:
  1. FarmLedger accounts, if secrets.yaml has ledger.url + ledger.token (same username
     and password as farmledger.chuckery.com).
  2. Otherwise the single app_password in secrets.yaml (any username).
  3. Neither set up = "open mode": everything shows, with a warning to set up a login.

A successful sign-in is remembered on that browser for 30 days with a signed cookie.
"Sign out everywhere" on the Settings page changes the signing key, which ends all of them."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets as pysecrets
import time

import requests
import streamlit as st

from .config import DATA_DIR, secret

COOKIE = "grain_auth"
DAYS = 30
KEY_FILE = DATA_DIR / ".auth_key"


# ---------------------------------------------------------------- signing
def _key() -> bytes:
    if not KEY_FILE.exists():
        KEY_FILE.write_text(pysecrets.token_hex(32))
    return KEY_FILE.read_text().strip().encode()


def rotate_key():
    """Signs out every device."""
    KEY_FILE.write_text(pysecrets.token_hex(32))


def make_token(user: dict, days: int = DAYS) -> str:
    body = base64.urlsafe_b64encode(json.dumps(
        {"u": user["username"], "n": user.get("display_name", user["username"]),
         "exp": int(time.time()) + days * 86400}).encode()).decode().rstrip("=")
    sig = hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()[:40]
    return f"{body}.{sig}"


def read_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    good = hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()[:40]
    if not hmac.compare_digest(sig, good):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except ValueError:
        return None
    if data.get("exp", 0) < time.time():
        return None
    return {"username": data["u"], "display_name": data.get("n", data["u"])}


# ---------------------------------------------------------------- who can sign in
def method(cfg) -> str:
    if secret(cfg, "ledger", "url") and secret(cfg, "ledger", "token"):
        return "ledger"
    if secret(cfg, "app_password"):
        return "password"
    return "open"


def check_password(cfg, username: str, password: str) -> tuple[dict | None, str]:
    """Returns (user, error message)."""
    m = method(cfg)
    if m == "ledger":
        try:
            r = requests.post(secret(cfg, "ledger", "url").rstrip("/") + "/api/grain/auth",
                              json={"username": username, "password": password},
                              headers={"Authorization": f"Bearer {secret(cfg, 'ledger', 'token')}"},
                              timeout=15)
            js = r.json()
        except Exception as e:
            # FarmLedger down: the app password still works if one is set
            if secret(cfg, "app_password") and hmac.compare_digest(password, str(secret(cfg, "app_password"))):
                return {"username": username or "owner", "display_name": username or "Owner"}, ""
            return None, f"Couldn't reach FarmLedger to check the password ({e})."
        if js.get("ok"):
            return js["user"], ""
        return None, "Wrong username or password."
    if m == "password":
        if hmac.compare_digest(password, str(secret(cfg, "app_password"))):
            return {"username": username or "owner", "display_name": username or "Owner"}, ""
        return None, "Wrong password."
    return {"username": "owner", "display_name": "Owner"}, ""


# ---------------------------------------------------------------- session
def current_user(cfg) -> dict | None:
    if st.session_state.get("user"):
        return st.session_state["user"]
    try:
        token = st.context.cookies.get(COOKIE)
    except Exception:
        token = None
    user = read_token(token)
    if user:
        st.session_state["user"] = user
    return user


def is_open(cfg) -> bool:
    return method(cfg) == "open"


def allowed(cfg) -> bool:
    """True when private things may be shown on this page view."""
    return bool(current_user(cfg)) or is_open(cfg)


def _write_cookie(value: str, max_age: int, go_to: str | None = None):
    """Set (or clear) the sign-in cookie in the browser, then reload the app at go_to so
    the new session reads it and shows the right pages."""
    import streamlit.components.v1 as components
    nav = f"w.location.replace(w.location.origin + '{go_to}');" if go_to is not None else ""
    components.html(
        "<script>(function(){var w=window.parent;"
        "var secure=w.location.protocol==='https:'?'; Secure':'';"
        f"w.document.cookie='{COOKIE}={value}; Max-Age={max_age}; Path=/; SameSite=Lax'+secure;"
        f"{nav}}})();</script>",
        height=0)


def sign_in(user: dict):
    """Remember the user in this browser, then rerun so the private pages appear."""
    import time as _t
    st.session_state["user"] = user
    _write_cookie(make_token(user), DAYS * 86400)
    st.info("Signed in. Opening your contracts…")
    _t.sleep(1.5)            # let the browser store the cookie before the page changes
    st.session_state["_after_login"] = True
    st.rerun()


def sign_out():
    import time as _t
    st.session_state.pop("user", None)
    _write_cookie("", 0)
    _t.sleep(1.5)
    st.rerun()


def require(cfg):
    """Top of every private page. Stops the page for visitors who aren't signed in."""
    if allowed(cfg):
        if is_open(cfg):
            st.warning("No login is set up yet, so anyone who can open this site can see this page. "
                       "Set one up under **Settings → Sign-in**.", icon="🔓")
        return current_user(cfg)
    st.info("This page is private. Sign in to see your contracts, bids and settings.", icon="🔒")
    st.page_link("views/login.py", label="Sign in", icon="🔑")
    st.stop()
