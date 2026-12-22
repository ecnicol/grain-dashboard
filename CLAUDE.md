# Notes for working on Grain Dashboard

- Python 3.12 + Streamlit multipage app. `Home.py` is the router (`st.navigation`); pages are in `views/`.
  Private pages call `auth.require(cfg)`; public pages hide private bits unless `auth.allowed(cfg)`.
  Core logic in `grainapp/` (config, contracts, providers, market, db, alerts,
  indicators, bidparse, bidintake, ocr, auth, ledger, cot, receiver).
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
- Sales are kept only in FarmLedger; `ledger.py` sends it the August corn and soybean prices. The API is
  `/api/grain/*` (Bearer key from FarmLedger Settings → Grain site).
- Planned: price cross-check against a second source when Barchart is available.