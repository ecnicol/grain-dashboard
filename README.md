# Grain Dashboard (starter)

A local app for watching futures, tracking cash bids and basis, and comparing the
market to your grain marketing spreadsheet. It runs on your own computer, in your web browser.

## Start it

1. (Running on a PC instead of the NAS.) Install **Python 3.11 or newer** from python.org (Windows: tick "Add python.exe to PATH").
2. Unzip this folder somewhere permanent, e.g. `Documents\grain_dashboard`.
3. **Windows:** double-click `run_app.bat`. **Mac/Linux:** run `./run_app.sh` in a terminal.
   The first run installs packages (a minute or two). Your browser then opens at http://localhost:8501.
4. Try it with fake data first: set `data_provider: demo` in `config.yaml`, or run
   `GRAIN_PROVIDER=demo streamlit run Home.py`.

## Run it on the NAS (grain.chuckery.com)

Every push to `main` runs the tests and builds `ghcr.io/ecnicol/grain-dashboard:latest`,
the same way FarmLedger is built. The NAS runs that image; your data and settings stay in
their own folder, so updates never touch them.

1. **Folder:** in the Ugreen Files app, make `/docker/grain-dashboard/data`.
2. **Project:** Docker app → Project → Create → name it `grain-dashboard`, paste
   `docker-compose.yml`, Deploy. (If the NAS can't pull the image, do whatever you did for
   FarmLedger's image: make the package public on GitHub, or log the NAS in to ghcr.io.)
3. **Settings:** the first start copies `config.yaml` and `secrets.example.yaml` into that
   folder. Edit `config.yaml` (freight per location, etc.), copy `secrets.example.yaml` to
   `secrets.yaml` and fill it in (set `app_password`). Restart the project.
4. **At home:** `http://<nas-ip>:8501`.
5. **grain.chuckery.com:** in Cloudflare Zero Trust → Networks → Tunnels, open the tunnel that
   serves farmledger.chuckery.com → Public hostname → Add: subdomain `grain`, domain
   `chuckery.com`, service `HTTP` → `<nas-ip>:8501`. No tunnel yet? Create one, then use the
   `cloudflared` section in `docker-compose.yml` with its token.
   Don't put a Cloudflare Access login on this hostname: the public pages are meant to be
   public, and the app's own login protects the private parts.

**Updating:** after a new version is pushed, Docker app → Project → grain-dashboard →
Redeploy (pulls the newest image). The `scheduler` container saves prices, checks alerts and
reads forwarded bid texts on the times under `schedule:` in config.yaml.

## Pages

| Page | What it does |
|---|---|
| **Market Board** (Home) | Tiles you choose (**Edit tiles**: any commodity, front/second month or a pinned month), each with a 30-day sparkline and an RSI overbought/oversold badge. Color-coded quotes table. Click a tile or row to open it. |
| **Contract Detail** | Month dropdown shows each month's price and spread vs. the selected month. Candles/line chart with 20/50-day averages, RSI panel, **your sales on the chart**, alert lines, drawing tools, and **saved support/resistance and trend lines**. Forward curve and your contracts/basis for that month. |
| **Compare** | Two or more contracts on one chart: % change, actual prices (own axis each), spread, or ratio (e.g. soy/corn). Correlation table. |
| **Cash Bids & Basis** | Enter elevator bids (cash or basis), compare delivery points **net of freight**, basis history charts, CSV import, USDA and Barchart pull-ins. |
| **Marketing** | Add contracts by hand or import your spreadsheet (.xlsx/.csv; hand-entered rows are kept on re-import), edit/delete in the table, set expected production. Map your columns once, see % contracted, average prices, open HTA/basis pieces, sales timeline, delivery schedule, and sales vs. the futures chart. |
| **Alerts** | Targets on futures, cash bids or basis. Push to your phone (ntfy) and/or email. |

## Bid texts and pictures

**Cash Bids & Basis → Texts & pictures** reads elevator bids three ways:

- **Paste a text** (POET Marion, LDC Upper Sandusky, or similar formats).
- **Upload a bid picture** (Heritage). Needs Tesseract OCR: built into the NAS version; on a
  Windows PC install it from github.com/UB-Mannheim/tesseract/wiki.
- **Forwarded texts:** MacroDroid → Google Sheet (see the setup guide). Publish the sheet's
  Texts tab as CSV and put the link in `secrets.yaml` → `bid_texts_csv_url`. `fetch_job.py`
  / the NAS scheduler then saves clean bids automatically; anything unusual waits for a check.

The futures month comes from the text when given (`@SH27`), otherwise the first futures month
after the current month and not before delivery (December corn prices off March). Missing basis
is worked out from **live** futures only, never from demo prices, and bids whose implied futures
are more than 6¢ off the live price are flagged. Delivery points are set under `locations` in
`config.yaml` (fill in `freight_per_bu`). Tests: `python -m pytest tests`.

## Your spreadsheet

The app guesses which columns are which (Sale Date, Crop, Buyer, Bushels, Futures Month,
Futures Price, Basis, Cash Price, Delivery Start…). Anything it gets wrong you fix with the
dropdowns on the Marketing page; it remembers your choices. Futures months can be written
`Dec 26`, `Z26`, `ZCZ26`, `12/2026`, etc. A sheet named **Production** with Crop / Crop Year /
Expected Bushels gives you "% sold". See `sample_data/grain_marketing_sample.xlsx`.

Re-import whenever you update the spreadsheet; your spreadsheet stays the master copy.

## Data sources

| Source | Cost | Gives you | Set up |
|---|---|---|---|
| Yahoo Finance (`yahoo`, default) | Free | Futures quotes ~10–15 min delayed, daily history | Nothing. Unofficial: can break or rate-limit. Fine to start. |
| Barchart OnDemand (`barchart`) | Paid | Futures quotes/history, **local elevator bids by zip** (`getGrainBids`) | Key in `secrets.yaml`, set `data_provider: barchart` |
| USDA AMS MyMarketNews | Free | Daily state/terminal cash bids (e.g. Iowa 2850, Illinois 3192) | Free account → API key in `secrets.yaml` |
| You | Free | Your own elevators' bids | Enter on the Cash Bids page or import a CSV |

## Keys and notifications

Copy `secrets.example.yaml` to `secrets.yaml` (the run script does this) and fill in what you use.
**Never share secrets.yaml.**

- **Phone push:** install the free *ntfy* app, subscribe to a long random topic name, put the same
  name in `secrets.yaml`, set `ntfy_enabled: true` in `config.yaml`. Use *Send test notification*.
- **Email/text:** Gmail with an App Password; `to:` can be your carrier's email-to-text address.

## History and alerts while the app is closed

`fetch_job.py` saves quotes to the history database and checks alerts. Schedule it
(instructions at the top of the file): every 15 min in trading hours, plus once a day with
`--history`. Everything is stored in `data/grain.db`; copy that file to back it up.

## Customizing

- Add a commodity or location: edit `config.yaml` (no code changes).
- Add a data source: write a class in `grainapp/providers.py` with `get_quotes()` / `get_history()`.
- Add a page: drop a new file in `pages/` — Streamlit adds it to the menu automatically.

```
Home.py                 Market Board
pages/                  the other pages
grainapp/config.py      reads config.yaml + secrets.yaml
grainapp/contracts.py   contract months, symbols, parsing "Dec 26"/"Z26"
grainapp/providers.py   Yahoo, Barchart, USDA, demo
grainapp/market.py      unit conversion, fallback, saving history
grainapp/marketing.py   spreadsheet import + position math
grainapp/alerts.py      alert checks, ntfy/email
grainapp/db.py          SQLite tables
fetch_job.py            scheduled background job
```

Prices are for information only — confirm with your elevator or broker before acting.
