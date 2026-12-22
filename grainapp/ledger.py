"""The link to FarmLedger: its logins open this site's private pages (see auth.py), and it
gets the August price of corn and soybeans for grain that isn't sold yet.

Sales and contracts are kept only in FarmLedger, on its Grain page. The `sales` table here is
left over from when they were kept in this app; nothing reads it now, and it isn't deleted.

Settings -> Connections holds the FarmLedger address and key (made in FarmLedger under
Settings -> Grain site)."""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import requests

from . import db
from .config import secret
from .contracts import Contract, make_contract, parse_futures_month

# August is the end of the marketing year. Corn has no August futures, so September stands in.
AUGUST_FUTURES = {"corn": "U", "soybeans": "Q"}
BID_DAYS = 14   # an older bid isn't sent


def configured(cfg) -> bool:
    return bool(secret(cfg, "ledger", "url") and secret(cfg, "ledger", "token"))


def _req(cfg, method, path, **kw):
    url = secret(cfg, "ledger", "url").rstrip("/") + path
    r = requests.request(method, url, headers={"Authorization": f"Bearer {secret(cfg, 'ledger', 'token')}"},
                         timeout=20, **kw)
    if r.status_code == 401:
        raise RuntimeError("FarmLedger didn't accept the key. Make a new one in FarmLedger → Settings → Grain site.")
    r.raise_for_status()
    return r.json()


def ping(cfg) -> tuple[bool, str]:
    try:
        _req(cfg, "GET", "/api/grain/ping")
        return True, "Connected to FarmLedger."
    except Exception as e:
        return False, f"Couldn't connect: {e}"


def august_year(today: date | None = None) -> int:
    """The year of the next August (this one until it's over)."""
    today = today or date.today()
    return today.year if today.month <= 8 else today.year + 1


def august_contracts(cfg, today: date | None = None) -> dict[str, Contract]:
    """The futures month each crop's August price comes from."""
    return {crop: make_contract(crop, cfg["commodities"][crop], code, august_year(today))
            for crop, code in AUGUST_FUTURES.items() if crop in cfg["commodities"]}


def august_bid(bids: pd.DataFrame, crop: str, today: date | None = None) -> dict | None:
    """The best recent cash bid for August delivery: each location's newest, then the highest."""
    today = today or date.today()
    if bids.empty:
        return None
    want = (8, august_year(today))
    b = bids[(bids["commodity"] == crop) & bids["cash_price"].notna() & (bids["bid_date"] >= today - timedelta(days=BID_DAYS))]
    b = b[[parse_futures_month(d) == want for d in b["delivery"]]]
    if b.empty:
        return None
    newest = b.sort_values("bid_date", ascending=False, kind="stable").drop_duplicates("location")
    top = newest.sort_values("cash_price", ascending=False).iloc[0]
    return {"price": round(float(top["cash_price"]), 4), "location": top["location"], "date": str(top["bid_date"])}


def august_prices(cfg, prices: dict, bids: pd.DataFrame, today: date | None = None) -> list[dict]:
    """What FarmLedger gets. `prices` = {futures code: last price}, without any that failed the price check."""
    out = []
    for crop, c in august_contracts(cfg, today).items():
        last = prices.get(c.code)
        fut = None if last is None or pd.isna(last) else {
            "label": f"{c.label} {cfg['commodities'][crop]['name'].lower()}", "price": round(float(last), 4),
            "date": str(today or date.today())}
        out.append({"crop": crop, "bid": august_bid(bids, crop, today), "futures": fut})
    return out


def send_august(cfg, prices: dict) -> str:
    rows = august_prices(cfg, prices, db.load_cash_bids())
    res = _req(cfg, "PUT", "/api/grain/prices", json=rows)
    bad = [r["crop"] for r in res.get("results", []) if not r.get("ok")]
    return "August prices sent to FarmLedger" + (f" (no crop there for: {', '.join(bad)})" if bad else "")
