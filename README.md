# Grain Dashboard

Futures, cash bids and basis, fund positions and spreads in one place.
It runs on the NAS at **grain.chuckery.com**; you only use a web browser.

- **Public pages** (anyone with the link): Market Board, Contract Detail, Spreads, Compare.
- **Private pages** (signed in): Cash Bids & Basis, Alerts, Settings.
  Click **My farm (sign in)** in the side menu. You sign in with your **FarmLedger**
  username and password, and the app remembers this browser for 30 days.

## Run it on the NAS

Every push to `main` runs the tests and builds `ghcr.io/ecnicol/grain-dashboard:latest`.
Your data and settings live in `/docker/grain-dashboard/data` and updates never touch them.

1. **Folder:** in Ugreen Files make `docker/grain-dashboard/data` (one folder at a time).
2. **Project:** Docker app → Project → Create → `grain-dashboard`, paste `docker-compose.yml`
   (or the JSON version), Deploy.
3. **Cloudflare** (Zero Trust → Networks → Tunnels → `nas` → Public hostnames), two routes:
   | Order | Hostname | Path | Service |
   |---|---|---|---|
   | 1st | `grain.chuckery.com` | `^/api/` | `http://localhost:8502` |
   | 2nd | `grain.chuckery.com` | *(blank)* | `http://localhost:8501` |

   The `/api/` route must sit above the main one. Don't put Cloudflare Access on this
   hostname; the app's own sign-in protects the private pages.
4. **Updating:** Docker app → Project → grain-dashboard → Redeploy (pulls the newest image).

## First-time setup (all on the Settings page)

Until sign-in is set up, the private pages are open to anyone, and a yellow warning says so.

1. **FarmLedger** (sign-in and August prices): in FarmLedger go to Settings → Grain site →
   *Make a key* and copy it. In this app go to Settings → Connections → FarmLedger, keep the
   address `http://host.docker.internal:3000`, paste the key, then *Test* and *Save*. From then on
   you sign in with your FarmLedger login.
   (No FarmLedger? Settings → Sign-in → set an app password instead.)
2. **Delivery points:** freight per bushel, the words that identify each elevator's texts.
3. **Notifications:** ntfy topic (free phone app) and/or email; *Send test notification*.
4. **Storage costs:** used by Spreads for "% of full carry".

## FarmLedger

Your sales and contracts are kept in FarmLedger, on Farm → Grain. This site only sends it one August price
for corn and one for soybeans, which it uses for bushels you haven't sold:

- the best cash bid for August delivery from the last 14 days, and
- September corn and August soybean futures (corn has no August futures), used with your basis when there's no bid.

They go over on every scheduler run. Contracts typed into this app before stay in its database but aren't shown.

## Bid texts and pictures

**Cash Bids & Basis → Texts & pictures:**

- **Paste a text** (POET Marion, LDC Upper Sandusky, or similar formats).
- **Upload a bid picture** (Heritage sends pictures).
- **Forwarded texts from your phone (MacroDroid):**
  1. In this app: Settings → Connections → MacroDroid → *Make a key*. Copy the address it
     shows (`https://grain.chuckery.com/api/bids?token=...`).
  2. MacroDroid → Add macro.
     *Trigger:* Notification Received (or SMS Received), choose your messages app, and
     "contains" a word from each elevator's texts (e.g. `POET`, `LDC`, `Heritage`).
  3. *Action:* Web Interactions → HTTP Request. Method **POST**, URL = the address from step 1,
     body type **JSON**, body:
     `{"text": "[notification_text]", "from": "[notification_title]"}`
     (for SMS triggers use `[sms_message]` and `[sms_name]`). Save.
  Clean bids are saved straight away; anything odd waits under **Texts waiting for a check**.

The futures month comes from the text (`@SH27`) when given; otherwise it is the next futures month
at or after delivery. Missing basis is worked out from **live** futures only, never demo prices.

## What's on the pages

| Page | What it does |
|---|---|
| **Market Board** | Tiles you choose. The front month is labeled **Spot**. Each tile has an RSI badge, a CFTC fund-position line, and (for soybeans) the price in reais. A price check compares the front month with Yahoo's continuous contract and flags stale data. |
| **Contract Detail** | Chart with averages, RSI and drawing tools, the forward curve, **Fund positions** (managed-money net vs. price). Your saved lines show only when signed in. |
| **Spreads** | Any two months of a commodity, this year against past years on the same calendar; carry vs. full carry. |
| **Compare** | Several contracts on one chart (%, prices, spread, ratio). USD/BRL and the dollar index can be added. |
| **Cash Bids & Basis** | Bids by delivery point net of freight, basis history, texts and pictures. |
| **Alerts** | Futures, cash or basis targets → ntfy and/or email. Alerts don't fire on prices that fail the price check. |
| **Settings** | Everything above, without editing files. |

## Data sources

| Source | Gives you |
|---|---|
| Yahoo Finance (default) | Futures ~10–15 min delayed, daily history, USD/BRL. Unofficial, so the price check watches it. |
| CFTC (free) | Weekly Commitments of Traders (disaggregated, managed money), every Friday. |
| Barchart OnDemand (paid) | Quotes and local elevator bids, if Barchart ever replies. Key on Settings. |
| USDA MyMarketNews (free) | State/terminal cash bids. Key on Settings. |

## For developers

```
Home.py                 router: public/private page list
views/                  the pages
grainapp/auth.py        sign-in (FarmLedger or app password), 30-day cookie
grainapp/ledger.py      link to FarmLedger: August prices
grainapp/cot.py         CFTC fund positions
grainapp/receiver.py    /api/bids endpoint for MacroDroid (port 8502, scheduler container)
grainapp/market.py      quotes, unit conversion, price cross-check
grainapp/contracts.py   contract months, spot instruments, energy roll
grainapp/bidparse.py    bid text formats
fetch_job.py            scheduled job: prices, alerts, CFTC, August prices to FarmLedger
```

Tests: `GRAIN_PROVIDER=demo python -m pytest -q tests`.
Settings saved on the Settings page go to `DATA_DIR/config.yaml` and `DATA_DIR/secrets.yaml`.

Prices are for information only; confirm with your elevator or broker before acting.
