"""Background job: save prices to the history database and check alerts.

Run it on a schedule so history builds up and alerts fire even when the app is closed:

  Windows Task Scheduler -> Create Basic Task -> every 15 minutes (or daily) ->
      Program:   C:\\path\\to\\grain_dashboard\\.venv\\Scripts\\python.exe
      Arguments: fetch_job.py
      Start in:  C:\\path\\to\\grain_dashboard
  Mac/Linux cron (every 15 min, weekdays 8am-2pm):
      */15 8-14 * * 1-5 cd /path/to/grain_dashboard && .venv/bin/python fetch_job.py

Options:
  --history   also refresh daily price history for every listed contract (run once a day)
  --no-send   check alerts but don't send notifications
"""
import argparse
import sys
from datetime import datetime

from grainapp import alerts, db, market
from grainapp.config import load_config
from grainapp.contracts import contract_from_code


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--no-send", action="store_true")
    args = ap.parse_args()
    cfg = load_config()

    contracts = set(market.board_contracts(cfg))
    for key in cfg["commodities"]:
        contracts.update(market.curve_contracts(cfg, key))
    for sym in list(db.load_alerts().get("symbol", [])) + list(db.load_sales().get("futures_symbol", [])):
        c = contract_from_code(cfg, sym)
        if c:
            contracts.add(c)
    contracts = sorted(contracts, key=lambda c: (c.commodity, c.sort_key))

    q, warning = market.fetch_quotes(cfg, contracts)
    print(f"{datetime.now():%Y-%m-%d %H:%M} fetched {q['last'].notna().sum()} quotes"
          + (f"  WARNING: {warning}" if warning else ""))
    if warning and "DEMO" in warning:
        print("Not checking alerts against demo prices.")
        return 1

    if args.history:
        from grainapp import cot
        try:
            print("  CFTC:", cot.refresh(cfg))
        except Exception as e:
            print("  CFTC: failed", e)
        for c in contracts:
            try:
                bars, w = market.fetch_history(cfg, c, days=400)
                print(f"  history {c.code}: {len(bars)} days" + (f" ({w})" if w else ""))
            except Exception as e:
                print(f"  history {c.code}: failed ({e})")

    # FarmLedger contract sync
    from grainapp import ledger
    if ledger.configured(cfg):
        try:
            print("  " + ledger.sync(cfg))
        except Exception as e:
            print("  FarmLedger sync failed:", e)

    # Forwarded bid texts (Google Sheet): save clean bids, leave the rest for review
    from grainapp import bidintake
    from grainapp.config import secret
    if secret(cfg, "bid_texts_csv_url"):
        try:
            gq, _ = bidintake.live_grain_quotes(cfg)
            _, summary = bidintake.sync_sheet(cfg, gq)
            print("  bid texts:", summary)
        except Exception as e:
            print("  bid texts: failed", e)

    chk = market.cross_check(cfg, q, warning)
    for n in chk["notes"]:
        print("  price check:", n)
    if chk["level"] == "red":
        print("  price check failed: not checking alerts")
        return 1
    prices = {s: p for s, p in zip(q["symbol"], q["last"]) if s not in chk["bad"]}
    fired = alerts.check_alerts(cfg, prices, send=not args.no_send)
    for f in fired:
        print("  ALERT:", f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
