"""CFTC Commitments of Traders: what the funds ("Managed Money") hold.

Source: the CFTC's Disaggregated Futures-Only report, published Fridays for the
previous Tuesday. Read from the CFTC's public API; if that fails, from its yearly
comma-delimited files. Each commodity's CFTC market code is `cftc:` in config.yaml.
Stored in the `cot` table so the board never waits on the CFTC."""
from __future__ import annotations

import io
import zipfile
from datetime import date, datetime, timedelta

import pandas as pd
import requests

from . import db

API = "https://publicreporting.cftc.gov/resource/72hh-3qpy.json"
YEAR_ZIP = "https://www.cftc.gov/files/dea/history/fut_disagg_txt_{year}.zip"
COLS = {  # our name -> CFTC column (lowercase, '-' -> '_')
    "code": "cftc_contract_market_code",
    "date": "report_date_as_yyyy_mm_dd",
    "mm_long": "m_money_positions_long_all",
    "mm_short": "m_money_positions_short_all",
    "oi": "open_interest_all",
}

db.execute("""CREATE TABLE IF NOT EXISTS cot (
    code TEXT, date TEXT, mm_long REAL, mm_short REAL, oi REAL, PRIMARY KEY (code, date))""")
db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")


def codes(cfg) -> dict[str, str]:
    """commodity key -> CFTC code"""
    return {k: str(v["cftc"]) for k, v in cfg["commodities"].items() if v.get("cftc")}


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Accepts either the API's or the yearly file's column names."""
    df = df.rename(columns=lambda c: str(c).strip().lower().replace("-", "_"))
    missing = [c for c in COLS.values() if c not in df.columns]
    if missing:
        raise ValueError(f"CFTC data is missing columns: {missing}")
    out = pd.DataFrame({k: df[v] for k, v in COLS.items()})
    out["code"] = out["code"].astype(str).str.strip().str.zfill(6)
    out["date"] = pd.to_datetime(out["date"]).dt.date.astype(str)
    for c in ("mm_long", "mm_short", "oi"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    return out.dropna(subset=["mm_long", "mm_short"])


def store(df: pd.DataFrame) -> int:
    rows = [(r.code, r.date, r.mm_long, r.mm_short, r.oi) for r in df.itertuples()]
    with db.connect() as con:
        con.executemany("INSERT OR REPLACE INTO cot VALUES (?,?,?,?,?)", rows)
    return len(rows)


def _from_api(code_list, since: date) -> pd.DataFrame:
    where = (f"cftc_contract_market_code in ({','.join(repr(c) for c in code_list)}) "
             f"AND report_date_as_yyyy_mm_dd >= '{since.isoformat()}T00:00:00'")
    r = requests.get(API, params={"$where": where, "$limit": 50000,
                                  "$select": ",".join(COLS.values())}, timeout=40)
    r.raise_for_status()
    return pd.DataFrame(r.json())


def _from_files(code_list, since: date) -> pd.DataFrame:
    frames = []
    for year in range(since.year, date.today().year + 1):
        r = requests.get(YEAR_ZIP.format(year=year), timeout=60)
        if r.status_code != 200:
            continue
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".txt"))
            df = pd.read_csv(z.open(name), dtype=str, low_memory=False)
        df.columns = [c.strip().lower().replace("-", "_") for c in df.columns]
        frames.append(df[df["cftc_contract_market_code"].str.strip().isin(code_list)])
    return pd.concat(frames) if frames else pd.DataFrame()


def refresh(cfg, force: bool = False, years: int = 3) -> str:
    """Fetch new weeks. Runs at most every 12 hours unless forced."""
    last = db.query("SELECT value FROM meta WHERE key='cot_fetched'")
    if not force and not last.empty and \
            datetime.fromisoformat(last["value"].iloc[0]) > datetime.now() - timedelta(hours=12):
        return "up to date"
    code_list = list(codes(cfg).values())
    have = db.query("SELECT MAX(date) d FROM cot")["d"].iloc[0]
    since = date.fromisoformat(have) - timedelta(days=14) if have else date.today() - timedelta(days=365 * years)
    try:
        raw = _from_api(code_list, since)
        src = "CFTC API"
    except Exception:
        raw = _from_files(code_list, since)
        src = "CFTC yearly files"
    n = store(normalize(raw)) if not raw.empty else 0
    db.execute("INSERT OR REPLACE INTO meta VALUES ('cot_fetched', ?)", (datetime.now().isoformat(),))
    return f"{n} rows from {src}"


def history(code: str) -> pd.DataFrame:
    df = db.query("SELECT * FROM cot WHERE code=? ORDER BY date", (code,))
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
        df["net"] = df["mm_long"] - df["mm_short"]
    return df


def summary(code: str, weeks: int = 156) -> dict | None:
    """Latest fund net position, the week's change, and where it ranks in the last 3 years."""
    h = history(code)
    if h.empty:
        return None
    h = h.tail(weeks)
    now = h.iloc[-1]
    prev = h.iloc[-2] if len(h) > 1 else now
    pct = (h["net"] < now["net"]).mean() * 100 if len(h) > 10 else None
    return {"date": now["date"].date(), "net": float(now["net"]), "change": float(now["net"] - prev["net"]),
            "long": float(now["mm_long"]), "short": float(now["mm_short"]), "oi": float(now["oi"] or 0),
            "percentile": pct, "weeks": len(h)}


def describe(s: dict | None) -> str:
    """'Funds net long 152k (+12k)' for a tile."""
    if not s:
        return ""
    side = "long" if s["net"] >= 0 else "short"
    k = lambda v: f"{abs(v) / 1000:,.0f}k"
    sign = "+" if s["change"] >= 0 else "−"
    txt = f"Funds net {side} {k(s['net'])} ({sign}{k(s['change'])} wk)"
    if s["percentile"] is not None:
        if s["percentile"] >= 90:
            txt += " · near 3-yr most long"
        elif s["percentile"] <= 10:
            txt += " · near 3-yr most short"
    return txt
