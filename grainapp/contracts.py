"""Futures contract-month helpers: codes, labels, symbol building and parsing."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

MONTH_CODES = "FGHJKMNQUVXZ"
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
               "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
CODE_TO_NUM = {c: i + 1 for i, c in enumerate(MONTH_CODES)}
NAME_TO_NUM = {n.lower(): i + 1 for i, n in enumerate(MONTH_NAMES)}


@dataclass(frozen=True)
class Contract:
    commodity: str      # config key, e.g. "corn"
    root: str           # "ZC"
    exchange: str       # "CBT"
    month_code: str     # "Z"  ("" for a spot market like USD/BRL)
    year: int           # 4-digit, e.g. 2026
    ticker: str = ""    # spot markets only: the Yahoo ticker, e.g. "BRL=X"
    continuous: bool = False   # rolling front-month series (Yahoo "ZC=F")

    @property
    def is_spot(self) -> bool:
        return bool(self.ticker)

    @property
    def month_num(self) -> int:
        return CODE_TO_NUM.get(self.month_code, 0)

    @property
    def yy(self) -> str:
        return f"{self.year % 100:02d}"

    @property
    def label(self) -> str:
        """Human label, e.g. 'Dec 26'."""
        if self.is_spot:
            return "Spot"
        if self.continuous:
            return "Spot (continuous)"
        return f"{MONTH_NAMES[self.month_num - 1]} {self.yy}"

    @property
    def code(self) -> str:
        """Exchange-style code, e.g. 'ZCZ26' (spot markets: the root, e.g. 'USDBRL')."""
        if self.is_spot:
            return self.root
        if self.continuous:
            return f"{self.root}=F"
        return f"{self.root}{self.month_code}{self.yy}"

    @property
    def yahoo_symbol(self) -> str:
        if self.is_spot:
            return self.ticker
        if self.continuous:
            return f"{self.root}=F"
        return f"{self.code}.{self.exchange}"

    @property
    def barchart_symbol(self) -> str:
        if self.is_spot:
            return {"USDBRL": "^USDBRL", "DXY": "$DXY"}.get(self.root, self.root)
        if self.continuous:
            return f"{self.root}*0"     # Barchart's nearby-month notation
        return self.code

    @property
    def sort_key(self) -> tuple:
        if self.is_spot:
            return (0, 0)
        return (0, 1) if self.continuous else (self.year, self.month_num)


def is_live(month_num: int, year: int, today: date | None = None) -> bool:
    """Rough 'not yet expired' test. Grains expire mid-month of the contract
    month, energies the month before. Good enough for listing contracts."""
    today = today or date.today()
    if (year, month_num) > (today.year, today.month):
        return True
    return (year, month_num) == (today.year, today.month) and today.day <= 14


def spot_contract(key: str, spec: dict) -> Contract:
    return Contract(key, spec["root"], spec.get("exchange", ""), "", 0, spec["ticker"])


def continuous_contract(key: str, spec: dict) -> Contract | None:
    """Rolling front-month series for a futures market (None for spot markets like USD/BRL)."""
    if spec.get("ticker"):
        return None
    return Contract(key, spec["root"], spec.get("exchange", ""), "", 0, continuous=True)


def roll_dates(key: str, spec: dict, days) -> list[tuple]:
    """Approximate days the continuous series moves to the next month:
    [(date, Contract it rolled to), ...], using the same expiry rule as listed_contracts."""
    out, prev = [], None
    for d in days:
        fc = front_contract(key, spec, d)
        if prev is not None and fc != prev:
            out.append((d, fc))
        prev = fc
    return out


def listed_contracts(key: str, spec: dict, n: int = 8, today: date | None = None) -> list[Contract]:
    if spec.get("ticker"):
        return [spot_contract(key, spec)]
    today = today or date.today()
    out: list[Contract] = []
    year = today.year
    while len(out) < n and year < today.year + 6:
        for code in spec["months"]:
            m = CODE_TO_NUM[code]
            if spec.get("expires_prior_month"):
                # energy futures stop trading around the 20th of the month before
                ym, yy_ = (m - 1, year) if m > 1 else (12, year - 1)
                live = (yy_, ym) > (today.year, today.month) or ((yy_, ym) == (today.year, today.month) and today.day <= 19)
            else:
                live = is_live(m, year, today)
            if live:
                out.append(Contract(key, spec["root"], spec["exchange"], code, year))
                if len(out) >= n:
                    break
        year += 1
    return out


def front_contract(key: str, spec: dict, today: date | None = None) -> Contract:
    return listed_contracts(key, spec, 1, today)[0]


def make_contract(key: str, spec: dict, month_code: str, year: int) -> Contract:
    if spec.get("ticker"):
        return spot_contract(key, spec)
    year = year + 2000 if year < 100 else year
    return Contract(key, spec["root"], spec["exchange"], month_code.upper(), year)


def parse_futures_month(text, default_year: int | None = None) -> tuple[int, int] | None:
    """Turn spreadsheet futures-month text into (month_num, 4-digit year).

    Accepts: 'Dec 26', 'Dec-2026', 'December 2026', 'Z26', 'ZCZ26', 'Z6',
    '12/2026', '2026-12', or a real date. Returns None if unreadable."""
    if text is None:
        return None
    if hasattr(text, "month") and hasattr(text, "year"):
        return text.month, text.year
    s = str(text).strip()
    if not s or s.lower() in ("nan", "none", "nat"):
        return None

    def fix_year(y: str) -> int:
        y = int(y)
        if y < 10:
            base = (default_year or date.today().year) // 10 * 10
            return base + y
        return y + 2000 if y < 100 else y

    # Month name + year: "Dec 26", "Dec-2026", "December 2026"
    m = re.match(r"^([A-Za-z]{3,9})[\s\-/']*(\d{1,4})$", s)
    if m and m.group(1)[:3].lower() in NAME_TO_NUM:
        return NAME_TO_NUM[m.group(1)[:3].lower()], fix_year(m.group(2))
    # Exchange code with optional root: "Z26", "ZCZ26", "ZCZ6", "@CZ26"
    m = re.match(r"^@?[A-Za-z]{0,3}?([FGHJKMNQUVXZ])(\d{1,2})$", s.upper())
    if m:
        return CODE_TO_NUM[m.group(1)], fix_year(m.group(2))
    # Numeric: "12/2026", "12-26", "2026-12"
    m = re.match(r"^(\d{1,2})[/\-](\d{2,4})$", s)
    if m:
        return int(m.group(1)), fix_year(m.group(2))
    m = re.match(r"^(\d{4})[/\-](\d{1,2})", s)
    if m:
        return int(m.group(2)), int(m.group(1))
    return None


def month_label(month_num: int, year: int) -> str:
    return f"{MONTH_NAMES[month_num - 1]} {year % 100:02d}"


def code_for_month(month_num: int) -> str:
    return MONTH_CODES[month_num - 1]


def contract_from_code(cfg: dict, code: str) -> Contract | None:
    """'ZCZ26' -> Contract for corn Dec 2026 (uses roots from config)."""
    if not code:
        return None
    if str(code).upper().endswith("=F"):
        root = str(code).upper()[:-2]
        for key, spec in cfg["commodities"].items():
            if spec["root"] == root and not spec.get("ticker"):
                return continuous_contract(key, spec)
        return None
    for key, spec in cfg["commodities"].items():
        if spec.get("ticker") and spec["root"] == str(code).upper():
            return spot_contract(key, spec)
    m = re.match(r"^([A-Z]{1,3}?)([FGHJKMNQUVXZ])(\d{2})$", str(code).upper())
    if not m:
        return None
    for key, spec in cfg["commodities"].items():
        if spec["root"] == m.group(1):
            return make_contract(key, spec, m.group(2), int(m.group(3)))
    return None
