"""Market data layer: picks the provider, converts to display units ($/bu etc.),
falls back to demo data, and saves everything to the local database."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pandas as pd

from . import db
from .config import DATA_DIR
from .contracts import Contract, front_contract, listed_contracts, make_contract
from .providers import DemoProvider, ProviderError, get_provider


def _spec(cfg, c: Contract) -> dict:
    return cfg["commodities"][c.commodity]


def _to_display(cfg, contracts: list[Contract], df: pd.DataFrame, cols) -> pd.DataFrame:
    div = {c.code: float(_spec(cfg, c).get("divisor", 1)) for c in contracts}
    df = df.copy()
    for col in cols:
        if col in df:
            df[col] = df[col].astype(float) / df["symbol"].map(div).fillna(1)
    return df


def fetch_quotes(cfg, contracts: list[Contract]) -> tuple[pd.DataFrame, str | None]:
    """Returns (quotes in display units, warning message or None)."""
    warning = None
    try:
        prov = get_provider(cfg)
        q = prov.get_quotes(contracts)
    except Exception as e:  # network, bad key, missing package...
        if not cfg.get("fallback_to_demo", True):
            raise
        warning = f"Live data unavailable ({e}). Showing DEMO prices."
        q = DemoProvider().get_quotes(contracts)
    q = _to_display(cfg, contracts, q, ["last", "prev_close", "change", "open", "high", "low"])
    meta = pd.DataFrame([{
        "symbol": c.code, "commodity": c.commodity,
        "name": _spec(cfg, c)["name"], "contract": c.label,
        "unit": _spec(cfg, c).get("unit", ""), "sort": c.sort_key} for c in contracts])
    out = meta.merge(q, on="symbol", how="left")
    db.save_snapshots(out[out["source"] != "demo"].dropna(subset=["last"]))
    return out, warning


def fetch_history(cfg, c: Contract, days: int = 365) -> tuple[pd.DataFrame, str | None]:
    """Pull history from the provider, store it, and return everything stored
    (so the local archive keeps growing even if the provider only gives a year)."""
    warning = None
    start = date.today() - timedelta(days=days)
    try:
        bars = get_provider(cfg).get_history(c, start)
        source = cfg.get("data_provider", "yahoo")
    except Exception as e:
        stored = db.load_bars(c.code)
        if not stored.empty and stored["source"].iloc[-1] != "demo":
            return stored, f"Couldn't refresh history ({e}); showing saved data."
        if not cfg.get("fallback_to_demo", True):
            raise
        warning = f"Live history unavailable ({e}). Showing DEMO prices."
        bars, source = DemoProvider().get_history(c, start), "demo"
    div = float(_spec(cfg, c).get("divisor", 1))
    bars = bars.copy()
    for col in ("open", "high", "low", "close"):
        bars[col] = bars[col].astype(float) / div
    db.save_bars(c.code, bars, source)
    stored = db.load_bars(c.code)
    if source != "demo":
        stored = stored[stored["source"] != "demo"]
    else:
        stored = stored[stored["source"] == "demo"]
    return stored, warning


BOARD_FILE = DATA_DIR / "board.json"


def default_tiles(cfg) -> list[dict]:
    tiles = [{"commodity": k, "month": "front", "year": None} for k in cfg["commodities"]]
    for w in cfg.get("watchlist", []):
        tiles.append({"commodity": w["commodity"], "month": w["month"], "year": int(w["year"])})
    return tiles


def load_tiles(cfg) -> list[dict]:
    """Tiles you set up on the Market Board (data/board.json), else config defaults."""
    if BOARD_FILE.exists():
        try:
            return json.loads(BOARD_FILE.read_text())
        except ValueError:
            pass
    return default_tiles(cfg)


def save_tiles(tiles: list[dict] | None):
    if tiles is None:
        BOARD_FILE.unlink(missing_ok=True)
    else:
        BOARD_FILE.write_text(json.dumps(tiles, indent=2))


def tile_contract(cfg, tile: dict) -> Contract | None:
    """month can be 'front', 'second', or a month code like 'Z' (needs year)."""
    spec = cfg["commodities"].get(tile.get("commodity"))
    if not spec:
        return None
    m = str(tile.get("month") or "front")
    if spec.get("ticker"):
        return listed_contracts(tile["commodity"], spec, 1)[0]
    if m.lower() in ("front", "second"):
        lst = listed_contracts(tile["commodity"], spec, 2)
        return lst[0] if m.lower() == "front" else lst[1]
    if m.upper() not in spec["months"] or not tile.get("year"):
        return None
    return make_contract(tile["commodity"], spec, m.upper(), int(tile["year"]))


def board_contracts(cfg) -> list[Contract]:
    out = []
    for t in load_tiles(cfg):
        c = tile_contract(cfg, t)
        if c and c not in out:
            out.append(c)
    return out


def curve_contracts(cfg, commodity: str) -> list[Contract]:
    return listed_contracts(commodity, cfg["commodities"][commodity], cfg.get("contracts_to_show", 8))


# ---------------------------------------------------------------- keep-it-honest check
def cross_check(cfg, quotes: pd.DataFrame, warning: str | None) -> dict:
    """Compare each front-month quote with a second, independent reading (Yahoo's
    continuous series) and flag stale data. Returns {'level': green|yellow|red,
    'notes': [...], 'bad': set(symbols not to trust for alerts)}."""
    from datetime import datetime, timedelta
    from .contracts import front_contract
    notes, bad = [], set()
    if warning or (not quotes.empty and (quotes["source"] == "demo").all()):
        return {"level": "red", "notes": [warning or "Showing demo prices."], "bad": set(quotes["symbol"])}
    if cfg.get("data_provider", "yahoo") != "yahoo":
        return {"level": "green", "notes": [], "bad": bad}
    fronts = {}
    for key, spec in cfg["commodities"].items():
        if spec.get("ticker"):
            continue
        c = front_contract(key, spec)
        if c.code in set(quotes["symbol"]):
            fronts[spec["root"]] = c
    try:
        cont = get_provider(cfg).get_continuous(list(fronts))
    except Exception as e:
        return {"level": "yellow", "notes": [f"Couldn't get a second price reading ({e})."], "bad": bad}
    q = quotes.set_index("symbol")
    for root, c in fronts.items():
        if root not in cont or c.code not in q.index or pd.isna(q.loc[c.code, "last"]):
            continue
        div = float(cfg["commodities"][c.commodity].get("divisor", 1))
        other, when = cont[root][0] / div, cont[root][1]
        mine = float(q.loc[c.code, "last"])
        name = cfg["commodities"][c.commodity]["name"]
        # the continuous series may already have rolled to the next month: only flag big gaps
        if other and abs(mine - other) / other > 0.02:
            notes.append(f"{name}: {c.label} {mine:.4g} vs continuous {other:.4g}; check which month Yahoo is on.")
            bad.add(c.code)
    for r in quotes.itertuples():
        t = getattr(r, "time", None)
        if isinstance(t, datetime) and t.date() < (datetime.now() - timedelta(days=4)).date():
            notes.append(f"{r.name} {r.contract}: no new price since {t:%b %d}.")
            bad.add(r.symbol)
    return {"level": "yellow" if notes else "green", "notes": notes, "bad": bad}
