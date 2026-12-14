from datetime import date

import pandas as pd

from grainapp import auth, cot, db, ledger, receiver
from grainapp.config import load_config
from grainapp.contracts import listed_contracts


# ---------------------------------------------------------------- sign-in cookie
def test_token_round_trip_and_tamper():
    t = auth.make_token({"username": "ecnicol", "display_name": "Eric"})
    assert auth.read_token(t) == {"username": "ecnicol", "display_name": "Eric"}
    body, sig = t.rsplit(".", 1)
    assert auth.read_token(body + "x." + sig) is None
    assert auth.read_token("junk") is None
    assert auth.read_token(auth.make_token({"username": "a"}, days=-1)) is None


def test_rotate_key_signs_everyone_out():
    t = auth.make_token({"username": "a"})
    auth.rotate_key()
    assert auth.read_token(t) is None


# ---------------------------------------------------------------- spot and energy months
def test_spot_contract_for_ticker():
    cfg = load_config()
    c = listed_contracts("usdbrl", cfg["commodities"]["usdbrl"])
    assert len(c) == 1 and c[0].is_spot and c[0].yahoo_symbol == "BRL=X"


def test_energy_rolls_month_before():
    spec = {"root": "CL", "exchange": "NYM", "months": list("FGHJKMNQUVXZ"), "expires_prior_month": True}
    # Dec 10: Jan contract still trades (stops ~20th Dec); on Dec 22 front is Feb
    assert listed_contracts("crude", spec, 1, date(2026, 12, 10))[0].month_code == "F"
    assert listed_contracts("crude", spec, 1, date(2026, 12, 22))[0].month_code == "G"


# ---------------------------------------------------------------- CFTC
def test_cot_normalize_summary_describe():
    db.init_db()
    rows = []
    for i in range(30):
        rows.append({"CFTC_Contract_Market_Code": "2602", "Report_Date_as_YYYY-MM-DD": f"2026-{1 + i // 4:02d}-{1 + (i % 4) * 7:02d}",
                     "M_Money_Positions_Long_All": 100000, "M_Money_Positions_Short_All": 100000 + i * 10000,
                     "Open_Interest_All": 1500000})
    df = cot.normalize(pd.DataFrame(rows))
    assert df["code"].iloc[0] == "002602"
    cot.store(df)
    s = cot.summary("002602")
    assert s["net"] == -290000 and s["change"] == -10000
    assert cot.describe(s) == "Funds net short 290k (−10k wk) · near 3-yr most short"


# ---------------------------------------------------------------- MacroDroid receiver
def test_read_body_formats():
    assert receiver.read_body(b'{"text":"DEC 0.20 4.73","from":"POET"}', "application/json") == ("DEC 0.20 4.73", "POET")
    # MacroDroid drops the text's line breaks straight into the JSON
    assert receiver.read_body(b'{"text":"line1\nline2","from":"x"}', "application/json")[0] == "line1\nline2"
    assert receiver.read_body(b"text=hi&from=me", "application/x-www-form-urlencoded") == ("hi", "me")
    assert receiver.read_body(b"plain bid", "text/plain") == ("plain bid", "")


# ---------------------------------------------------------------- FarmLedger sync
def test_ledger_price_only_when_priced():
    assert ledger.ledger_price({"cash_price": 4.73}) == 4.73
    assert ledger.ledger_price({"futures_price": 4.5, "basis": -0.25}) == 4.25
    assert ledger.ledger_price({"futures_price": 4.5, "basis": float("nan")}) is None


def test_payload_cash_price_only():
    p = ledger._payload({"ext_id": "x1", "ledger_id": float("nan"), "crop": "Corn", "crop_year": 2026.0,
                         "buyer": "POET Marion", "contract_no": 123, "bushels": 5000, "futures_price": 4.5,
                         "basis": 0.2, "cash_price": float("nan"), "futures_month": "Mar 27",
                         "contract_type": "Basis", "delivery_end": "2027-03-31 00:00:00", "notes": None})
    assert p == {"ext_id": "x1", "id": None, "crop": "Corn", "crop_year": 2026, "buyer": "POET Marion",
                 "contract_no": "123", "bushels": 5000.0, "price": 4.7, "delivery_date": "2027-03-31",
                 "notes": "Basis · Mar 27 futures"}
    assert ledger._payload({"ext_id": "x", "crop": "", "crop_year": 2026, "bushels": 1}) is None


def test_replace_sales_keeps_sync_ids():
    db.init_db()
    db.replace_sales(pd.DataFrame([{"crop": "Corn", "crop_year": 2026, "buyer": "POET", "contract_no": "A1",
                                    "bushels": 5000, "cash_price": 4.7}]))
    first = db.load_sales().iloc[0]
    db.execute("UPDATE sales SET ledger_id=7 WHERE id=?", (int(first["id"]),))
    db.replace_sales(pd.DataFrame([{"crop": "Corn", "crop_year": 2026, "buyer": "POET", "contract_no": "A1",
                                    "bushels": 5000, "cash_price": 4.8}]))
    again = db.load_sales().iloc[0]
    assert again["ext_id"] == first["ext_id"] and int(again["ledger_id"]) == 7


def test_old_config_gets_new_defaults():
    from grainapp.config import _fill_defaults
    old = {"commodities": {"corn": {"root": "ZC", "name": "My corn"}}, "data_provider": "yahoo"}
    new = {"commodities": {"corn": {"root": "ZC", "name": "Corn", "cftc": "002602"},
                           "usdbrl": {"root": "USDBRL"}}, "data_provider": "demo", "cftc_extra": 1}
    out = _fill_defaults(old, new)
    assert out["commodities"]["corn"] == {"root": "ZC", "name": "My corn", "cftc": "002602"}
    assert "usdbrl" in out["commodities"] and out["data_provider"] == "yahoo" and out["cftc_extra"] == 1


def test_continuous_contract_and_rolls():
    from grainapp.contracts import contract_from_code, continuous_contract, roll_dates
    cfg = load_config()
    corn = cfg["commodities"]["corn"]
    c = continuous_contract("corn", corn)
    assert c.code == "ZC=F" and c.yahoo_symbol == "ZC=F" and c.label == "Spot (continuous)"
    assert contract_from_code(cfg, "ZC=F") == c
    assert continuous_contract("usdbrl", cfg["commodities"]["usdbrl"]) is None
    days = pd.bdate_range("2026-11-01", "2027-01-31").date
    rolls = roll_dates("corn", corn, days)
    # corn: Dec rolls to Mar mid-December
    assert [(str(d), r.label) for d, r in rolls] == [("2026-12-15", "Mar 27")]
