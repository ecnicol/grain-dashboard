"""SQLite storage: price history, quote snapshots, cash bids, sales, alerts.
The database is one file: data/grain.db. Back it up by copying that file."""
from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime

import pandas as pd

from .config import DATA_DIR

DB_PATH = DATA_DIR / "grain.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_bars (
    symbol TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL,
    source TEXT, PRIMARY KEY (symbol, date));

CREATE TABLE IF NOT EXISTS quote_snapshots (
    ts TEXT, symbol TEXT, last REAL, change REAL, source TEXT);

CREATE TABLE IF NOT EXISTS cash_bids (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bid_date TEXT, location TEXT, commodity TEXT, delivery TEXT,
    futures_symbol TEXT, futures_price REAL, cash_price REAL, basis REAL,
    source TEXT, notes TEXT);

CREATE TABLE IF NOT EXISTS bid_messages (
    hash TEXT PRIMARY KEY, received TEXT, sender TEXT, text TEXT, source TEXT,
    status TEXT,                     -- saved | review | no bids
    n_bids INTEGER DEFAULT 0, processed TEXT);

CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_date TEXT, crop TEXT, crop_year INTEGER, buyer TEXT, contract_no TEXT,
    contract_type TEXT, bushels REAL, futures_month TEXT, futures_symbol TEXT,
    futures_price REAL, basis REAL, cash_price REAL,
    delivery_start TEXT, delivery_end TEXT, notes TEXT, source TEXT DEFAULT 'import');

CREATE TABLE IF NOT EXISTS chart_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT, kind TEXT,          -- level | trend
    label TEXT, x0 TEXT, y0 REAL, x1 TEXT, y1 REAL,
    extend INTEGER DEFAULT 1, color TEXT, created TEXT);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT, kind TEXT,            -- futures | cash | basis
    symbol TEXT, commodity TEXT, location TEXT,
    condition TEXT,                  -- >= or <=
    target REAL, active INTEGER DEFAULT 1, repeat INTEGER DEFAULT 0,
    created TEXT, last_triggered TEXT);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS alert_log (
    ts TEXT, alert_id INTEGER, message TEXT, delivered TEXT);
"""


@contextmanager
def connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db():
    with connect() as con:
        con.executescript(SCHEMA)
        # upgrades for databases made by older versions of the app
        cols = [r[1] for r in con.execute("PRAGMA table_info(sales)")]
        if "source" not in cols:
            con.execute("ALTER TABLE sales ADD COLUMN source TEXT DEFAULT 'import'")
        # FarmLedger link (see ledger.py): ext_id is this app's id for the contract
        for col, typ in (("ext_id", "TEXT"), ("ledger_id", "INTEGER"), ("ledger_status", "TEXT"),
                         ("paid_bu", "REAL"), ("paid_amount", "REAL"), ("checks", "INTEGER"),
                         ("dirty", "INTEGER DEFAULT 1"), ("sync_error", "TEXT"), ("synced_at", "TEXT")):
            if col not in cols:
                con.execute(f"ALTER TABLE sales ADD COLUMN {col} {typ}")
        for (rid,) in con.execute("SELECT id FROM sales WHERE ext_id IS NULL").fetchall():
            con.execute("UPDATE sales SET ext_id=? WHERE id=?", (uuid.uuid4().hex, rid))
        con.execute("CREATE TABLE IF NOT EXISTS sync_deletes (ext_id TEXT PRIMARY KEY, queued TEXT)")


def query(sql: str, params=()) -> pd.DataFrame:
    with connect() as con:
        return pd.read_sql_query(sql, con, params=params)


def execute(sql: str, params=()):
    with connect() as con:
        cur = con.execute(sql, params)
        return cur.lastrowid


# --- price history -------------------------------------------------------
def save_bars(symbol: str, bars: pd.DataFrame, source: str):
    if bars is None or bars.empty:
        return
    rows = [(symbol, str(r.date), r.open, r.high, r.low, r.close, r.volume, source)
            for r in bars.itertuples()]
    with connect() as con:
        con.executemany("INSERT OR REPLACE INTO daily_bars VALUES (?,?,?,?,?,?,?,?)", rows)


def load_bars(symbol: str) -> pd.DataFrame:
    df = query("SELECT * FROM daily_bars WHERE symbol=? ORDER BY date", (symbol,))
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"]).dt.date
    return df


def save_snapshots(quotes: pd.DataFrame):
    if quotes is None or quotes.empty:
        return
    ts = datetime.now().isoformat(timespec="seconds")
    rows = [(ts, r.symbol, r.last, r.change, r.source) for r in quotes.itertuples()]
    with connect() as con:
        con.executemany("INSERT INTO quote_snapshots VALUES (?,?,?,?,?)", rows)


# --- cash bids -------------------------------------------------------------
def add_cash_bid(**kw):
    cols = ["bid_date", "location", "commodity", "delivery", "futures_symbol",
            "futures_price", "cash_price", "basis", "source", "notes"]
    execute(f"INSERT INTO cash_bids ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            tuple(kw.get(c) for c in cols))


def load_cash_bids() -> pd.DataFrame:
    df = query("SELECT * FROM cash_bids ORDER BY bid_date DESC, id DESC")
    if not df.empty:
        df["bid_date"] = pd.to_datetime(df["bid_date"]).dt.date
    return df


# --- sales -------------------------------------------------------------------
SALES_COLS = ["sale_date", "crop", "crop_year", "buyer", "contract_no", "contract_type",
              "bushels", "futures_month", "futures_symbol", "futures_price", "basis",
              "cash_price", "delivery_start", "delivery_end", "notes"]


def _key(crop, crop_year, buyer, contract_no, bushels):
    return (str(crop or "").lower(), str(crop_year or ""), str(buyer or "").strip().lower(),
            str(contract_no or "").strip().lower(), round(float(bushels or 0)))


def replace_sales(df: pd.DataFrame):
    """Replace previously IMPORTED rows. Sales you entered by hand are kept.
    A re-imported contract keeps its id, so FarmLedger sees an update, not a new contract;
    one that's no longer in the spreadsheet is cancelled in FarmLedger."""
    with connect() as con:
        old = con.execute("SELECT ext_id, ledger_id, crop, crop_year, buyer, contract_no, bushels FROM sales "
                          "WHERE source IS NULL OR source='import'").fetchall()
        by_key = {}
        for r in old:
            by_key.setdefault(_key(r["crop"], r["crop_year"], r["buyer"], r["contract_no"], r["bushels"]), []).append(r)
        con.execute("DELETE FROM sales WHERE source IS NULL OR source='import'")
        out = df.reindex(columns=SALES_COLS).astype(object).where(df.reindex(columns=SALES_COLS).notna(), None)
        for c in ("sale_date", "delivery_start", "delivery_end"):
            out[c] = out[c].map(lambda v: str(v)[:10] if v is not None else None)
        reused = set()
        rows = []
        for r in out.to_dict("records"):
            prev = by_key.get(_key(r["crop"], r["crop_year"], r["buyer"], r["contract_no"], r["bushels"]))
            p = prev.pop(0) if prev else None
            ext, lid = (p["ext_id"], p["ledger_id"]) if p else (uuid.uuid4().hex, None)
            reused.add(ext)
            rows.append([r[c] for c in SALES_COLS] + ["import", ext, lid, 1])
        cols = SALES_COLS + ["source", "ext_id", "ledger_id", "dirty"]
        con.executemany(f"INSERT INTO sales ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", rows)
        for r in old:
            if r["ledger_id"] and r["ext_id"] not in reused:
                con.execute("INSERT OR IGNORE INTO sync_deletes VALUES (?, ?)", (r["ext_id"], datetime.now().isoformat()))


def add_sale(**kw):
    cols = SALES_COLS + ["source", "ext_id", "ledger_id", "dirty"]
    kw.setdefault("source", "manual")
    kw.setdefault("ext_id", uuid.uuid4().hex)
    kw.setdefault("dirty", 1)
    vals = [str(kw[c])[:10] if c in ("sale_date", "delivery_start", "delivery_end") and kw.get(c)
            else kw.get(c) for c in cols]
    execute(f"INSERT INTO sales ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(vals))


def update_sale(sale_id: int, **kw):
    kw.setdefault("dirty", 1)   # send the change to FarmLedger
    sets = ", ".join(f"{k}=?" for k in kw)
    execute(f"UPDATE sales SET {sets} WHERE id=?", (*kw.values(), int(sale_id)))


def delete_sales(ids):
    with connect() as con:
        for i in ids:
            r = con.execute("SELECT ext_id, ledger_id FROM sales WHERE id=?", (int(i),)).fetchone()
            if r and r["ledger_id"]:   # cancel the FarmLedger copy on the next sync
                con.execute("INSERT OR IGNORE INTO sync_deletes VALUES (?, ?)", (r["ext_id"], datetime.now().isoformat()))
            con.execute("DELETE FROM sales WHERE id=?", (int(i),))


# --- saved chart lines ---------------------------------------------------------
def add_line(**kw):
    cols = ["symbol", "kind", "label", "x0", "y0", "x1", "y1", "extend", "color", "created"]
    kw["created"] = datetime.now().isoformat(timespec="seconds")
    execute(f"INSERT INTO chart_lines ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            tuple(kw.get(c) for c in cols))


def load_lines(symbol: str) -> pd.DataFrame:
    return query("SELECT * FROM chart_lines WHERE symbol=? ORDER BY id", (symbol,))


def load_sales() -> pd.DataFrame:
    df = query("SELECT * FROM sales ORDER BY sale_date")
    if not df.empty:
        df["sale_date"] = pd.to_datetime(df["sale_date"], errors="coerce").dt.date
    return df


# --- alerts ------------------------------------------------------------------
def add_alert(**kw):
    cols = ["name", "kind", "symbol", "commodity", "location", "condition", "target",
            "active", "repeat", "created"]
    kw.setdefault("active", 1)
    kw.setdefault("repeat", 0)
    kw["created"] = datetime.now().isoformat(timespec="seconds")
    execute(f"INSERT INTO alerts ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            tuple(kw.get(c) for c in cols))


def load_alerts() -> pd.DataFrame:
    return query("SELECT * FROM alerts ORDER BY active DESC, id DESC")


init_db()
