"""Technical indicators. Settings come from config.yaml -> indicators."""
from __future__ import annotations

import pandas as pd


def settings(cfg) -> dict:
    s = {"rsi_period": 14, "overbought": 70, "oversold": 30}
    s.update(cfg.get("indicators", {}) or {})
    return s


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's Relative Strength Index (0-100)."""
    delta = close.astype(float).diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = gain / loss.replace(0, float("nan"))
    out = 100 - 100 / (1 + rs)
    return out.where(loss != 0, 100.0)


def rsi_status(value, cfg) -> tuple[str, str]:
    """(label, color) for a tile badge."""
    s = settings(cfg)
    if value is None or pd.isna(value):
        return "RSI n/a", "gray"
    if value >= s["overbought"]:
        return f"RSI {value:.0f} · Overbought", "red"
    if value <= s["oversold"]:
        return f"RSI {value:.0f} · Oversold", "green"
    return f"RSI {value:.0f} · Neutral", "gray"
