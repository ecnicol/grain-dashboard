"""Price-target alerts and how they get delivered (ntfy push and/or email)."""
from __future__ import annotations

import smtplib
from datetime import datetime
from email.message import EmailMessage

import requests

from . import db
from .config import secret


# ---------------------------------------------------------------- delivery
def send_ntfy(cfg, title: str, message: str) -> str:
    topic = secret(cfg, "ntfy", "topic")
    if not topic:
        raise RuntimeError("No ntfy topic in secrets.yaml")
    server = secret(cfg, "ntfy", "server", default="https://ntfy.sh")
    requests.post(f"{server.rstrip('/')}/{topic}", data=message.encode("utf-8"),
                  headers={"Title": title, "Tags": "corn,chart_with_upwards_trend"}, timeout=15
                  ).raise_for_status()
    return "ntfy"


def send_email(cfg, title: str, message: str) -> str:
    e = cfg.get("secrets", {}).get("email", {})
    if not e.get("username") or not e.get("to"):
        raise RuntimeError("Email settings missing in secrets.yaml")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = title, e["username"], e["to"]
    msg.set_content(message)
    with smtplib.SMTP(e.get("smtp_server", "smtp.gmail.com"), int(e.get("smtp_port", 587)), timeout=20) as s:
        s.starttls()
        s.login(e["username"], e["password"])
        s.send_message(msg)
    return "email"


def notify(cfg, title: str, message: str) -> list[str]:
    """Send through every enabled channel. Returns list of what worked / failed."""
    results = []
    n = cfg.get("notifications", {})
    for enabled, fn in ((n.get("ntfy_enabled"), send_ntfy), (n.get("email_enabled"), send_email)):
        if enabled:
            try:
                results.append(fn(cfg, title, message))
            except Exception as ex:
                results.append(f"{fn.__name__} failed: {ex}")
    return results or ["no channels enabled (see config.yaml -> notifications)"]


# ---------------------------------------------------------------- checking
def _hit(value, condition, target) -> bool:
    if value is None:
        return False
    return value >= target if condition == ">=" else value <= target


def current_value(alert, futures_prices: dict[str, float], cash_bids) -> float | None:
    if alert["kind"] == "futures":
        return futures_prices.get(alert["symbol"])
    if cash_bids is None or cash_bids.empty:
        return None
    b = cash_bids[(cash_bids["commodity"] == alert["commodity"])]
    if alert["location"]:
        b = b[b["location"] == alert["location"]]
    if b.empty:
        return None
    latest = b.sort_values(["bid_date", "id"]).iloc[-1]
    return latest["cash_price"] if alert["kind"] == "cash" else latest["basis"]


def check_alerts(cfg, futures_prices: dict[str, float], send: bool = True) -> list[str]:
    """Check every active alert. Fires once (or once per day if 'repeat')."""
    fired = []
    alerts = db.load_alerts()
    if alerts.empty:
        return fired
    cash = db.load_cash_bids()
    today = datetime.now().date().isoformat()
    for _, a in alerts[alerts["active"] == 1].iterrows():
        v = current_value(a, futures_prices, cash)
        if not _hit(v, a["condition"], a["target"]):
            continue
        if a["repeat"] and a["last_triggered"] and str(a["last_triggered"])[:10] == today:
            continue
        what = a["symbol"] if a["kind"] == "futures" else f"{a['commodity']} {a['kind']} @ {a['location'] or 'any'}"
        msg = f"{what} is {v:.4g} ({a['condition']} {a['target']:.4g})"
        title = f"Grain alert: {a['name']}"
        delivered = notify(cfg, title, msg) if send else ["not sent (preview)"]
        db.execute("INSERT INTO alert_log VALUES (?,?,?,?)",
                   (datetime.now().isoformat(timespec="seconds"), int(a["id"]), msg, ", ".join(delivered)))
        db.execute("UPDATE alerts SET last_triggered=?, active=? WHERE id=?",
                   (datetime.now().isoformat(timespec="seconds"), 1 if a["repeat"] else 0, int(a["id"])))
        fired.append(f"{title}: {msg}")
    return fired
