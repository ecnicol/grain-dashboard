"""Reads your grain marketing spreadsheet and summarizes your position.

Column names don't have to match exactly: each field below has a list of
names it will recognize. You can also pick columns by hand on the Marketing page
(saved to data/column_mapping.json)."""
from __future__ import annotations

import json
import re

import pandas as pd

from .config import DATA_DIR
from .contracts import code_for_month, month_label, parse_futures_month

MAPPING_FILE = DATA_DIR / "column_mapping.json"

# field -> names we'll recognize in your spreadsheet header (lowercase, no punctuation)
SYNONYMS = {
    "sale_date": ["sale date", "date", "contract date", "date sold", "trade date", "sold"],
    "crop": ["crop", "commodity", "grain"],
    "crop_year": ["crop year", "year", "cy", "marketing year"],
    "buyer": ["buyer", "elevator", "location", "delivery point", "company", "sold to"],
    "contract_no": ["contract", "contract no", "contract number", "contract #", "ticket"],
    "contract_type": ["contract type", "type", "sale type", "pricing"],
    "bushels": ["bushels", "bu", "quantity", "qty", "amount", "bushels sold"],
    "futures_month": ["futures month", "futures", "fut month", "month", "contract month", "ref month"],
    "futures_price": ["futures price", "fut price", "board price", "hta price", "futures level"],
    "basis": ["basis"],
    "cash_price": ["cash price", "price", "flat price", "net price", "cash"],
    "delivery_start": ["delivery start", "delivery", "delivery date", "ship start", "delivery period"],
    "delivery_end": ["delivery end", "ship end", "delivery thru", "delivery through"],
    "notes": ["notes", "comments", "memo"],
}

CROP_ALIASES = {"corn": "corn", "yellow corn": "corn", "beans": "soybeans", "soybeans": "soybeans",
                "soybean": "soybeans", "sb": "soybeans", "wheat": "wheat_srw", "srw": "wheat_srw",
                "srw wheat": "wheat_srw", "hrw": "wheat_hrw", "hrw wheat": "wheat_hrw",
                "kc wheat": "wheat_hrw"}


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9# ]", " ", str(s).lower()).strip()


def guess_mapping(columns) -> dict:
    cols = {_norm(c): c for c in columns}
    mapping, used = {}, set()
    for field, names in SYNONYMS.items():
        for n in names:  # exact match first
            if n in cols and cols[n] not in used:
                mapping[field] = cols[n]; used.add(cols[n]); break
        else:
            for n in names:  # then "contains"
                hit = next((orig for k, orig in cols.items() if n in k and orig not in used), None)
                if hit:
                    mapping[field] = hit; used.add(hit); break
    return mapping


def load_saved_mapping() -> dict:
    if MAPPING_FILE.exists():
        return json.loads(MAPPING_FILE.read_text())
    return {}


def save_mapping(mapping: dict):
    MAPPING_FILE.write_text(json.dumps(mapping, indent=2))


def read_workbook(file) -> dict[str, pd.DataFrame]:
    name = getattr(file, "name", str(file)).lower()
    if name.endswith(".csv"):
        return {"Sheet1": pd.read_csv(file)}
    return pd.read_excel(file, sheet_name=None)


def _num(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).replace("$", "").replace(",", "").strip()
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    try:
        return float(s)
    except ValueError:
        return None


def normalize_sales(raw: pd.DataFrame, mapping: dict, cfg) -> pd.DataFrame:
    df = pd.DataFrame({f: raw[c] if c in raw else None for f, c in mapping.items() if c})
    for f in SYNONYMS:
        if f not in df:
            df[f] = None
    df = df.dropna(how="all")
    df["crop"] = df["crop"].map(lambda v: CROP_ALIASES.get(_norm(v), _norm(v)) if pd.notna(v) else None)
    for f in ("bushels", "futures_price", "basis", "cash_price"):
        df[f] = df[f].map(_num)
    df["sale_date"] = pd.to_datetime(df["sale_date"], errors="coerce").dt.date
    for f in ("delivery_start", "delivery_end"):
        df[f] = pd.to_datetime(df[f], errors="coerce").dt.date

    # crop year: given, else year of delivery start, else sale year
    def cy(r):
        v = _num(r["crop_year"])
        if v:
            return int(v)
        d = r["delivery_start"] or r["sale_date"]
        return d.year if d and not pd.isna(d) else None
    df["crop_year"] = df.apply(cy, axis=1)

    # futures month -> label + symbol (e.g. "Dec 26", "ZCZ26")
    labels, symbols = [], []
    for _, r in df.iterrows():
        p = parse_futures_month(r["futures_month"], r["crop_year"])
        spec = cfg["commodities"].get(r["crop"] or "")
        if p:
            labels.append(month_label(*p))
            symbols.append(f"{spec['root']}{code_for_month(p[0])}{p[1] % 100:02d}" if spec else None)
        else:
            labels.append(r["futures_month"] if pd.notna(r["futures_month"]) else None)
            symbols.append(None)
    df["futures_month"], df["futures_symbol"] = labels, symbols

    # Fill the missing piece: cash = futures + basis
    for i, r in df.iterrows():
        f, b, c = r["futures_price"], r["basis"], r["cash_price"]
        if c is None and f is not None and b is not None:
            df.at[i, "cash_price"] = round(f + b, 4)
        elif b is None and f is not None and c is not None:
            df.at[i, "basis"] = round(c - f, 4)
        elif f is None and b is not None and c is not None:
            df.at[i, "futures_price"] = round(c - b, 4)
    if not df["contract_type"].notna().any():
        df["contract_type"] = df.apply(_infer_type, axis=1)
    return df.reset_index(drop=True)


def _infer_type(r):
    has_f, has_b = r["futures_price"] is not None, r["basis"] is not None
    if has_f and has_b:
        return "Cash/Forward"
    if has_f:
        return "HTA"
    if has_b:
        return "Basis"
    return "Unpriced"


def production_from_workbook(sheets: dict) -> pd.DataFrame | None:
    for name, df in sheets.items():
        if "production" in name.lower():
            m = {_norm(c): c for c in df.columns}
            crop = next((m[k] for k in m if "crop" == k or "commodity" in k), None)
            year = next((m[k] for k in m if "year" in k), None)
            bu = next((m[k] for k in m if "expected" in k and "bu" in k), None) or \
                 next((m[k] for k in m if "bushel" in k), None)
            if crop and year and bu:
                out = pd.DataFrame({"crop": df[crop].map(lambda v: CROP_ALIASES.get(_norm(v), _norm(v))),
                                    "crop_year": df[year].astype(int), "bushels": df[bu].map(_num)})
                return out.dropna()
    return None


def position_summary(sales: pd.DataFrame, production: pd.DataFrame,
                     live_prices: dict[str, float]) -> pd.DataFrame:
    """One row per crop / crop year: bushels sold, % sold, average prices,
    and a mark-to-market value for contracts that still have an open piece."""
    if sales.empty:
        return pd.DataFrame()
    rows = []
    for (crop, cy), g in sales.groupby(["crop", "crop_year"], dropna=False):
        bu = g["bushels"].fillna(0).sum()
        priced = g[g["cash_price"].notna()]
        hta = g[g["futures_price"].notna() & g["basis"].isna()]
        basis_only = g[g["basis"].notna() & g["futures_price"].isna()]
        prod = production[(production["crop"] == crop) & (production["crop_year"] == cy)]["bushels"].sum() \
            if production is not None and not production.empty else 0

        def wavg(df, col):
            w = df["bushels"].fillna(0)
            return (df[col] * w).sum() / w.sum() if w.sum() else None

        # Estimated value of open pieces at today's futures (basis contracts)
        est = 0.0
        for _, r in basis_only.iterrows():
            px = live_prices.get(r["futures_symbol"])
            if px is not None:
                est += (px + r["basis"]) * (r["bushels"] or 0)
        rows.append({
            "Crop": crop, "Crop year": cy,
            "Expected bu": prod or None, "Contracted bu": bu,
            "% contracted": bu / prod * 100 if prod else None,
            "Fully priced bu": priced["bushels"].sum(),
            "Avg cash (priced)": wavg(priced, "cash_price"),
            "HTA bu (need basis)": hta["bushels"].sum(),
            "Avg HTA futures": wavg(hta, "futures_price"),
            "Basis-only bu (need futures)": basis_only["bushels"].sum(),
            "Avg basis set": wavg(basis_only, "basis"),
            "Basis contracts value @ today's futures ($)": est or None,
        })
    return pd.DataFrame(rows)
