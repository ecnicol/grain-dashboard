# Notes for working on Grain Dashboard

- Python 3.12 + Streamlit multipage app. `Home.py` is the Market Board; other pages in `pages/`.
  Core logic in `grainapp/` (config, contracts, providers, market, db, marketing, alerts,
  indicators, bidparse, bidintake, ocr).
- Prices are stored and shown in display units ($/bu for grains); providers return raw
  exchange units (grains in cents) and `market.py` divides by `divisor` from config.yaml.
- SQLite in `DATA_DIR/grain.db` (`/data` in Docker). Add tables/columns in `db.py` SCHEMA or
  `init_db()` upgrades; never drop user data.
- `DATA_DIR` also holds the user's own `config.yaml` / `secrets.yaml` on the NAS; the copies
  in the repo are defaults only. Never commit secrets.yaml.
- Never compute basis from demo prices (see `bidintake.live_grain_quotes`).
- Bid text formats come from real messages in `tests/test_bidparse.py`; add a test for any
  new format.
- Run `GRAIN_PROVIDER=demo python -m pytest -q tests` before pushing. Every push to `main`
  builds `ghcr.io/ecnicol/grain-dashboard:latest`; the NAS picks it up on Redeploy.
- Planned: login (shared with FarmLedger) for private pages, contract sync to FarmLedger,
  CFTC managed-money positions, spot (front-month) price on tiles, spread chart with past
  years, USD/BRL, price cross-check, grain.chuckery.com via Cloudflare.
