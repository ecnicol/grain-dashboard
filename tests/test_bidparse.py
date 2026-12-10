"""Run with:  python -m pytest tests"""
from datetime import datetime
from pathlib import Path

import pytest

from grainapp import bidparse, ocr
from grainapp.config import load_config

CFG = load_config()
NOW = datetime(2026, 12, 9, 14, 0)
QUOTES = {"ZCH27": 4.55, "ZSF27": 12.74, "ZSH27": 12.73, "ZSK27": 12.76}

LDC = """FRM: bids@ldc.com
LDC - Upper Sandusky
Soybeans - Cash/Basis
MARCH '27 12.725/0.00 @SH27
APRIL '27 13.1475/+0.40 @SK27
FALL '27 11.7975/-0.25 @SX27"""

POET = """POET-Marion

HOURS:
Mon-Fri 7am-5pm, Sat 8am-4pm, Sun closed
DEC 0.20 4.73
JAN 0.15 4.68
MAR 0.17 4.70

CALL (866) 680 - 2676

STOP to end"""


def test_ldc():
    r = bidparse.parse_text(LDC, CFG, QUOTES, NOW)
    assert r.location == "LDC Upper Sandusky"
    got = [(b.commodity, b.delivery, b.cash_price, b.basis, b.futures_symbol) for b in r.bids]
    assert got == [("soybeans", "Mar 27", 12.725, 0.0, "ZSH27"),
                   ("soybeans", "Apr 27", 13.1475, 0.40, "ZSK27"),
                   ("soybeans", "Fall 27", 11.7975, -0.25, "ZSX27")]


def test_poet_uses_march_futures_in_december():
    r = bidparse.parse_text(POET, CFG, QUOTES, NOW)
    assert r.location == "POET Marion"
    assert [(b.delivery, b.cash_price, b.basis, b.futures_symbol) for b in r.bids] == [
        ("Dec 26", 4.73, 0.20, "ZCH27"), ("Jan 27", 4.68, 0.15, "ZCH27"), ("Mar 27", 4.70, 0.17, "ZCH27")]
    assert all(abs(b.futures_price - 4.53) < 1e-9 for b in r.bids)
    assert not any(b.flags for b in r.bids)   # 4.53 implied vs 4.55 live: within tolerance


def test_flags_bid_far_from_live_futures():
    r = bidparse.parse_text(POET, CFG, {"ZCH27": 4.80}, NOW)
    assert all("check" in " ".join(b.flags) for b in r.bids)


@pytest.mark.skipif(not ocr.ocr_available(), reason="Tesseract not installed")
def test_heritage_picture():
    p = ocr.read_bid_picture(Path(__file__).with_name("heritage_marysville_sample.jpg"))
    loc = bidparse.find_location(CFG, p["location_text"])
    assert loc == "Heritage Marysville"
    assert p["time"] == datetime(2026, 12, 9, 11, 30)
    r = bidparse.bids_from_table(p["rows"], CFG, loc, p["time"], QUOTES)
    got = {(b.commodity, b.delivery): (b.cash_price, b.basis, b.futures_symbol) for b in r.bids}
    assert got[("corn", "Dec 26")] == (4.61, 0.05, "ZCH27")
    assert got[("corn", "Feb-Mar 27")] == (4.66, 0.10, "ZCH27")
    assert got[("soybeans", "Jan 27")] == (12.69, -0.05, "ZSF27")
    # no basis printed -> worked out from live March beans
    assert got[("soybeans", "Feb-Mar 27")] == (12.70, -0.03, "ZSH27")
    assert len(r.bids) == 9


def test_demo_prices_never_used(monkeypatch):
    from grainapp import bidintake
    cfg = dict(CFG, data_provider="demo")
    quotes, warn = bidintake.live_grain_quotes(cfg)
    assert quotes == {} and "demo" in warn
