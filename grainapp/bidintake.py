"""Getting bids into the database: from pasted texts, bid pictures, and the
Google Sheet that MacroDroid fills. Clean bids save automatically from the sheet;
anything flagged waits on the Cash Bids page for a quick check."""
from __future__ import annotations

import io
from datetime import datetime

import pandas as pd
import requests

from . import bidparse, db, market
from .config import secret


def live_grain_quotes(cfg) -> tuple[dict, str | None]:
    """Live futures for every listed grain month. Returns ({} , warning) when only demo
    prices are available, so basis is never worked out from made-up numbers."""
    contracts = []
    for key, spec in cfg["commodities"].items():
        if spec.get("bushel"):
            contracts += market.curve_contracts(cfg, key)
    try:
        q, warn = market.fetch_quotes(cfg, contracts)
    except Exception as e:
        return {}, f"Couldn't get futures prices ({e})."
    live = q[q["source"].fillna("demo") != "demo"] if "source" in q else q.iloc[0:0]
    if live.empty:
        return {}, ("Live futures unavailable (demo prices only), so missing basis or cash "
                    "can't be worked out and nothing is checked against futures right now.")
    return {r.symbol: r.last for r in live.itertuples() if pd.notna(r.last)}, warn


def preview_frame(results) -> pd.DataFrame:
    rows = []
    for res in results:
        for b in res.bids:
            r = b.as_row()
            r["save"] = bool(b.location) and (not b.flags or b.flags == ["basis worked out from live futures"])
            rows.append(r)
    cols = ["save", "location", "commodity", "delivery", "cash_price", "basis", "futures_symbol",
            "futures_price", "bid_time", "source", "flags", "delivery_start"]
    df = pd.DataFrame(rows, columns=cols)
    df["save"] = df["save"].astype(bool)
    return df


def save_bids(df: pd.DataFrame) -> tuple[int, int]:
    """Save rows with save=True. Skips a bid already stored (same day, place, crop,
    delivery and cash price)."""
    existing = db.query("SELECT bid_date, location, commodity, delivery, cash_price FROM cash_bids")
    seen = {(str(r.bid_date)[:10], r.location, r.commodity, r.delivery, round(r.cash_price or 0, 4))
            for r in existing.itertuples()}
    saved = skipped = 0
    for r in df[df["save"]].itertuples():
        key = (str(r.bid_time)[:10], r.location, r.commodity, r.delivery, round(r.cash_price or 0, 4))
        if key in seen or not r.location:
            skipped += 1
            continue
        db.add_cash_bid(bid_date=str(r.bid_time)[:10], location=r.location, commodity=r.commodity,
                        delivery=r.delivery, futures_symbol=r.futures_symbol,
                        futures_price=None if pd.isna(r.futures_price) else float(r.futures_price),
                        cash_price=None if pd.isna(r.cash_price) else float(r.cash_price),
                        basis=None if pd.isna(r.basis) else float(r.basis),
                        source=r.source, notes=r.flags or None)
        seen.add(key)
        saved += 1
    return saved, skipped


def log_message(text, received, sender, source, status, n):
    db.execute("INSERT OR REPLACE INTO bid_messages VALUES (?,?,?,?,?,?,?,?)",
               (bidparse.message_hash(text, received), received, sender, text, source, status, n,
                datetime.now().isoformat(timespec="seconds")))


def seen_hashes() -> set:
    return set(db.query("SELECT hash FROM bid_messages")["hash"])


# ---------------------------------------------------------------- Google Sheet
def fetch_sheet(cfg) -> pd.DataFrame:
    """The 'Texts' tab, published as CSV (File > Share > Publish to web > Texts > CSV).
    Put that link in secrets.yaml -> bid_texts_csv_url."""
    url = secret(cfg, "bid_texts_csv_url")
    if not url:
        raise RuntimeError("No bid_texts_csv_url in secrets.yaml yet.")
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    return pd.read_csv(io.StringIO(r.text))


def sync_sheet(cfg, quotes: dict, auto_save: bool = True):
    """Read new rows from the sheet. Clean bids are saved; returns a preview frame
    of everything that needs a look, plus a short summary."""
    df = fetch_sheet(cfg)
    df.columns = [c.strip().lower() for c in df.columns]
    seen = seen_hashes()
    review, saved_total, n_new = [], 0, 0
    for r in df.itertuples():
        text = str(getattr(r, "message", "") or "")
        received = str(getattr(r, "received", "") or "")
        if not text.strip() or text.startswith("Test row") or \
                bidparse.message_hash(text, received) in seen:
            continue
        n_new += 1
        try:
            when = pd.to_datetime(received).to_pydatetime()
        except Exception:
            when = datetime.now()
        res = bidparse.parse_text(text, cfg, quotes, when, str(getattr(r, "sender", "") or ""))
        pf = preview_frame([res])
        clean = pf[pf["save"]] if auto_save else pf.iloc[0:0]
        if not clean.empty:
            saved_total += save_bids(clean)[0]
        rest = pf[~pf.index.isin(clean.index)]
        if not rest.empty:
            rest = rest.assign(save=False)
            review.append(rest)
        status = "no bids" if pf.empty else ("review" if not rest.empty else "saved")
        log_message(text, received, str(getattr(r, "sender", "")), str(getattr(r, "source", "sms")),
                    status, len(pf))
    review_df = pd.concat(review, ignore_index=True) if review else preview_frame([])
    return review_df, f"{n_new} new message(s), {saved_total} bid(s) saved, {len(review_df)} to check."
