"""Data providers. Each returns prices in RAW exchange units (grains in cents);
market.py converts to display units. To add a new source, write a class with
get_quotes() and get_history() and register it in get_provider()."""
from __future__ import annotations

import hashlib
import math
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import requests

from .config import secret
from .contracts import Contract

QUOTE_COLS = ["symbol", "last", "prev_close", "change", "pct_change",
              "open", "high", "low", "volume", "time", "source"]
BAR_COLS = ["date", "open", "high", "low", "close", "volume"]


class ProviderError(Exception):
    pass


# ---------------------------------------------------------------- Yahoo
class YahooProvider:
    """Free, unofficial, delayed data via the yfinance package.
    Front month uses e.g. 'ZC=F'; specific months use 'ZCZ26.CBT'."""
    name = "yahoo"

    def __init__(self, cfg):
        import yfinance  # noqa: F401  (fail early if not installed)
        self.cfg = cfg

    def symbol(self, c: Contract) -> str:
        return c.yahoo_symbol

    def _is_front(self, c: Contract) -> bool:
        from .contracts import front_contract
        spec = self.cfg["commodities"].get(c.commodity)
        return bool(spec) and front_contract(c.commodity, spec) == c

    def get_quotes(self, contracts: list[Contract]) -> pd.DataFrame:
        import yfinance as yf
        syms = [self.symbol(c) for c in contracts]
        df = yf.download(syms, period="7d", interval="1d", group_by="ticker",
                         progress=False, auto_adjust=False, threads=True)
        rows = []
        for c, s in zip(contracts, syms):
            try:
                sub = df[s] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub.dropna(subset=["Close"])
                if sub.empty:
                    continue
                last = float(sub["Close"].iloc[-1])
                prev = float(sub["Close"].iloc[-2]) if len(sub) > 1 else last
                rows.append(dict(symbol=c.code, last=last, prev_close=prev,
                                 change=last - prev,
                                 pct_change=(last - prev) / prev * 100 if prev else 0,
                                 open=float(sub["Open"].iloc[-1]),
                                 high=float(sub["High"].iloc[-1]),
                                 low=float(sub["Low"].iloc[-1]),
                                 volume=float(sub["Volume"].iloc[-1] or 0),
                                 time=pd.Timestamp(sub.index[-1]).to_pydatetime(), source=self.name))
            except (KeyError, IndexError):
                continue
        # Front months sometimes only exist as the continuous symbol (e.g. ZC=F)
        got = {r["symbol"] for r in rows}
        for c in contracts:
            if c.code not in got and self._is_front(c):
                try:
                    alt = yf.download(f"{c.root}=F", period="7d", interval="1d", progress=False,
                                      auto_adjust=False)
                    if isinstance(alt.columns, pd.MultiIndex):
                        alt.columns = alt.columns.get_level_values(0)
                    alt = alt.dropna(subset=["Close"])
                    if len(alt):
                        last, prev = float(alt["Close"].iloc[-1]), float(alt["Close"].iloc[max(-2, -len(alt))])
                        rows.append(dict(symbol=c.code, last=last, prev_close=prev, change=last - prev,
                                         pct_change=(last - prev) / prev * 100 if prev else 0,
                                         open=float(alt["Open"].iloc[-1]), high=float(alt["High"].iloc[-1]),
                                         low=float(alt["Low"].iloc[-1]), volume=float(alt["Volume"].iloc[-1] or 0),
                                         time=datetime.now(), source=self.name))
                except Exception:
                    pass
        if not rows:
            raise ProviderError("Yahoo returned no data (offline, blocked, or symbols not found).")
        return pd.DataFrame(rows, columns=QUOTE_COLS)

    def get_continuous(self, roots: list[str]) -> dict:
        """Last price of Yahoo's continuous front-month series (ZC=F ...), a second,
        independent reading used to cross-check the specific-month quote."""
        import yfinance as yf
        syms = [f"{r}=F" for r in roots]
        df = yf.download(syms, period="7d", interval="1d", group_by="ticker", progress=False,
                         auto_adjust=False, threads=True)
        out = {}
        for r, s in zip(roots, syms):
            try:
                sub = df[s] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub.dropna(subset=["Close"])
                if len(sub):
                    out[r] = (float(sub["Close"].iloc[-1]), pd.Timestamp(sub.index[-1]).to_pydatetime())
            except KeyError:
                continue
        return out

    def get_history(self, c: Contract, start: date) -> pd.DataFrame:
        import yfinance as yf
        df = yf.download(self.symbol(c), start=start.isoformat(), interval="1d",
                         progress=False, auto_adjust=False)
        if (df is None or df.empty) and self._is_front(c):
            df = yf.download(f"{c.root}=F", start=start.isoformat(), interval="1d",
                             progress=False, auto_adjust=False)
        if df is None or df.empty:
            raise ProviderError(f"No Yahoo history for {c.code}")
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.reset_index().rename(columns=str.lower)
        df["date"] = pd.to_datetime(df["date"]).dt.date
        return df[BAR_COLS].dropna(subset=["close"])


# ---------------------------------------------------------------- Barchart
class BarchartProvider:
    """Barchart OnDemand (paid). Put your key in secrets.yaml -> barchart.api_key.
    Docs: https://www.barchart.com/ondemand/api  (getQuote, getHistory, getGrainBids)
    NOTE: written from Barchart's public docs; verify field names on your first
    real response and adjust if your license returns something different."""
    name = "barchart"
    BASE = "https://ondemand.websol.barchart.com"

    def __init__(self, cfg):
        self.key = secret(cfg, "barchart", "api_key")
        if not self.key:
            raise ProviderError("No Barchart API key in secrets.yaml")

    def _get(self, endpoint: str, **params) -> list[dict]:
        params["apikey"] = self.key
        r = requests.get(f"{self.BASE}/{endpoint}.json", params=params, timeout=20)
        r.raise_for_status()
        js = r.json()
        if js.get("status", {}).get("code") not in (200, None):
            raise ProviderError(js.get("status", {}).get("message", "Barchart error"))
        return js.get("results") or []

    def get_quotes(self, contracts: list[Contract]) -> pd.DataFrame:
        res = self._get("getQuote", symbols=",".join(c.barchart_symbol for c in contracts))
        rows = []
        for q in res:
            last = q.get("lastPrice")
            prev = q.get("previousClose") or (last - (q.get("netChange") or 0) if last else None)
            rows.append(dict(symbol=q.get("symbol"), last=last, prev_close=prev,
                             change=q.get("netChange"), pct_change=q.get("percentChange"),
                             open=q.get("open"), high=q.get("high"), low=q.get("low"),
                             volume=q.get("volume"), time=q.get("tradeTimestamp"),
                             source=self.name))
        return pd.DataFrame(rows, columns=QUOTE_COLS)

    def get_history(self, c: Contract, start: date) -> pd.DataFrame:
        res = self._get("getHistory", symbol=c.barchart_symbol, type="daily",
                        startDate=start.strftime("%Y%m%d"))
        df = pd.DataFrame(res)
        if df.empty:
            raise ProviderError(f"No Barchart history for {c.code}")
        df["date"] = pd.to_datetime(df["tradingDay"]).dt.date
        return df[BAR_COLS]

    def get_grain_bids(self, zipcode: str, max_distance: int = 50) -> pd.DataFrame:
        """Local elevator cash bids near a zip code (needs getGrainBids on your license)."""
        res = self._get("getGrainBids", zipCode=zipcode, maxDistance=max_distance, getAllBids=1)
        rows = []
        for loc in res:
            for b in loc.get("bids", []):
                rows.append(dict(location=loc.get("locationName") or loc.get("company"),
                                 city=loc.get("city"), distance=loc.get("distance"),
                                 commodity=b.get("commodity"), delivery=b.get("deliveryStart"),
                                 cash_price=b.get("cashprice"), basis=b.get("basis"),
                                 futures_symbol=b.get("symbol")))
        return pd.DataFrame(rows)


# ---------------------------------------------------------------- Demo
DEMO_BASE = {"USDBRL": 5.45, "DXY": 99.2, "ZC": 450, "ZS": 1080, "ZW": 560, "KE": 570, "ZM": 315, "ZL": 48,
             "CL": 68, "HO": 2.35, "NG": 3.6, "LE": 215}


class DemoProvider:
    """Fake but realistic-looking prices so the app works with no internet.
    Same symbol always produces the same series."""
    name = "demo"

    def __init__(self, cfg=None):
        pass

    @staticmethod
    def _series(c: Contract, days: int = 400) -> pd.DataFrame:
        seed = int(hashlib.md5(c.root.encode()).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        base = DEMO_BASE.get(c.root, 100.0)
        # deferred months carry a small premium (carry)
        months_out = (c.year - date.today().year) * 12 + c.month_num - date.today().month
        carry = 1 + 0.004 * max(months_out, 0)
        steps = rng.normal(0, 0.012, days)
        closes = base * carry * np.exp(np.cumsum(steps) - np.cumsum(steps).mean())
        end = date.today()
        dates = pd.bdate_range(end=end, periods=days).date
        noise = np.abs(rng.normal(0, 0.006, days))
        df = pd.DataFrame({
            "date": dates,
            "open": closes * (1 + rng.normal(0, 0.004, days)),
            "high": closes * (1 + noise),
            "low": closes * (1 - noise),
            "close": closes,
            "volume": rng.integers(20_000, 250_000, days).astype(float),
        })
        df["high"] = df[["open", "high", "close"]].max(axis=1)
        df["low"] = df[["open", "low", "close"]].min(axis=1)
        return df

    def get_quotes(self, contracts):
        rows = []
        for c in contracts:
            s = self._series(c)
            last, prev = s["close"].iloc[-1], s["close"].iloc[-2]
            rows.append(dict(symbol=c.code, last=last, prev_close=prev, change=last - prev,
                             pct_change=(last - prev) / prev * 100, open=s["open"].iloc[-1],
                             high=s["high"].iloc[-1], low=s["low"].iloc[-1],
                             volume=s["volume"].iloc[-1], time=datetime.now(), source=self.name))
        return pd.DataFrame(rows, columns=QUOTE_COLS)

    def get_history(self, c, start):
        s = self._series(c)
        return s[s["date"] >= start].reset_index(drop=True)


# ---------------------------------------------------------------- USDA
def fetch_usda_report(cfg, slug_id: int | str) -> pd.DataFrame:
    """USDA AMS MyMarketNews (free API key). Daily state/terminal grain bid reports,
    e.g. 2850 = Iowa Daily Grain Bids, 3192 = Illinois Grain Bids,
    2932 = Missouri Daily Grain Bids, 3225 = Nebraska Daily Elevator Grain Bids.
    Browse reports at https://mymarketnews.ams.usda.gov"""
    key = secret(cfg, "usda_mymarketnews", "api_key")
    if not key:
        raise ProviderError("Add your USDA MyMarketNews API key to secrets.yaml first.")
    url = f"https://marsapi.ams.usda.gov/services/v1.2/reports/{slug_id}"
    r = requests.get(url, auth=(key, ""), timeout=30)
    r.raise_for_status()
    js = r.json()
    results = js.get("results", js if isinstance(js, list) else [])
    return pd.DataFrame(results)


# ---------------------------------------------------------------- factory
def get_provider(cfg, name: str | None = None):
    name = (name or cfg.get("data_provider", "yahoo")).lower()
    if name == "demo":
        return DemoProvider(cfg)
    if name == "barchart":
        return BarchartProvider(cfg)
    return YahooProvider(cfg)
