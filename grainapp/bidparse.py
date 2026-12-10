"""Turns elevator bid texts (and rows read from bid pictures) into cash bids.

Formats it knows (from real samples, Dec 2026):
  LDC Upper Sandusky   "MARCH '27 12.725/0.00 @SH27"      cash/basis @futures
  POET Marion          "DEC 0.20 4.73"                     month  basis  cash
  Heritage (picture)   "DEC 26  4.61  0.05  0.0225"        delivery  bid  basis  fut-chg
Anything else that looks like  <month...> <number> <number>  is read by a loose
fallback and marked for checking.

Futures month: taken from the text when given (@SH27). Otherwise it is the first
futures month of that crop that (a) is after the current month (so it's past first
notice) and (b) is not before the delivery month. Dec corn delivered in December
prices off March, as elevators do once December is in delivery.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, asdict
from datetime import date, datetime

from .contracts import CODE_TO_NUM, MONTH_NAMES, Contract, make_contract

MONTH_RE = re.compile(
    r"(JAN(?:UARY)?|FEB(?:RUARY)?|MAR(?:CH)?|APR(?:IL)?|MAY|JUNE?|JULY?|AUG(?:UST)?|"
    r"SEPT?(?:EMBER)?|OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?)")
MONTH_NUM = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AUG": 8,
             "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}
SEASONS = {"FALL": 10, "HARVEST": 10, "NEW CROP": 10, "NC": 10, "SPOT": 0, "NOW": 0, "OLD CROP": 0}
# Exchange roots as elevators write them (@C, @S ...) -> config commodity keys
ROOTS = {"C": "corn", "ZC": "corn", "S": "soybeans", "ZS": "soybeans", "W": "wheat_srw",
         "ZW": "wheat_srw", "KE": "wheat_hrw", "SM": "soymeal", "ZM": "soymeal",
         "BO": "soyoil", "ZL": "soyoil"}
CROP_WORDS = {"corn": "corn", "soybeans": "soybeans", "soybean": "soybeans", "beans": "soybeans",
              "wheat srw": "wheat_srw", "srw": "wheat_srw", "wheat": "wheat_srw",
              "hrw": "wheat_hrw"}
NUM = r"[+-]?\d*\.\d+|[+-]?\d+"
CHECK_TOLERANCE = 0.06   # $/bu: implied futures vs live quote before a bid is flagged


@dataclass
class Bid:
    location: str
    commodity: str
    delivery: str                 # "Dec 26", "Feb-Mar 27", "Fall 27"
    delivery_start: tuple | None  # (year, month)
    cash_price: float | None
    basis: float | None
    futures_symbol: str | None    # "ZCH27"
    futures_price: float | None
    bid_time: str                 # ISO
    source: str
    flags: list = field(default_factory=list)

    def as_row(self):
        d = asdict(self)
        d["flags"] = "; ".join(self.flags)
        d["delivery_start"] = f"{self.delivery_start[0]}-{self.delivery_start[1]:02d}" \
            if self.delivery_start else None
        return d


@dataclass
class ParseResult:
    location: str | None
    bids: list
    format: str
    warnings: list = field(default_factory=list)


def message_hash(text: str, received: str = "") -> str:
    return hashlib.sha1(f"{received}|{text.strip()}".encode()).hexdigest()


# ---------------------------------------------------------------- helpers
def find_location(cfg, *texts) -> str | None:
    blob = " ".join(t or "" for t in texts).lower()
    best, best_len = None, 0
    for loc in cfg.get("locations", []):
        for word in loc.get("match", []) + [loc["name"]]:
            w = str(word).lower()
            if w and w in blob and len(w) > best_len:
                best, best_len = loc["name"], len(w)
    return best


def location_crops(cfg, name) -> list:
    for loc in cfg.get("locations", []):
        if loc["name"] == name:
            return loc.get("crops", [])
    return []


def parse_delivery(label: str, today: date) -> tuple[tuple | None, str]:
    """'FEB/MARCH 27' -> ((2027, 2), 'Feb-Mar 27').  'DEC' -> next December."""
    s = label.upper().replace("'", " ")
    months = [MONTH_NUM[m[:3]] for m in MONTH_RE.findall(s)]
    digits = re.sub(r"\D", "", s)
    yy = int(digits[-2:]) if len(digits) >= 2 else None
    season = next((v for k, v in SEASONS.items() if re.search(rf"\b{k}\b", s)), None)
    if not months and season is None:
        return None, label.strip().title()
    if months:
        m0 = months[0]
    elif season == 0:
        m0 = today.month
    else:
        m0 = season
    if yy is not None:
        year = 2000 + yy
    else:  # no year written: the next time that month comes around
        year = today.year if m0 >= today.month else today.year + 1
    if months:
        names = "-".join(MONTH_NAMES[m - 1] for m in dict.fromkeys(months))
    else:
        names = next(k for k, v in SEASONS.items() if re.search(rf"\b{k}\b", s)).title()
    return (year, m0), f"{names} {year % 100:02d}"


def reference_contract(cfg, commodity: str, start: tuple | None, today: date) -> Contract | None:
    spec = cfg["commodities"].get(commodity)
    if not spec:
        return None
    floor = max((today.year, today.month + 1) if today.month < 12 else (today.year + 1, 1),
                start or (0, 0))
    for year in range(floor[0], floor[0] + 3):
        for code in spec["months"]:
            if (year, CODE_TO_NUM[code]) >= floor:
                return make_contract(commodity, spec, code, year)
    return None


def to_dollars(v: float | None) -> float | None:
    """Basis sometimes comes in cents (-25) instead of dollars (-0.25)."""
    if v is None:
        return None
    return v / 100 if abs(v) >= 3 else v


def finish(cfg, bid: Bid, quotes: dict, today: date):
    """Fill futures month/price, compute missing basis or cash, flag odd numbers."""
    if not bid.futures_symbol:
        c = reference_contract(cfg, bid.commodity, bid.delivery_start, today)
        bid.futures_symbol = c.code if c else None
    live = quotes.get(bid.futures_symbol) if bid.futures_symbol else None
    if bid.basis is None and bid.cash_price is not None and live is not None:
        bid.basis = round(bid.cash_price - live, 4)
        bid.futures_price = live
        bid.flags.append("basis worked out from live futures")
    elif bid.cash_price is None and bid.basis is not None and live is not None:
        bid.cash_price = round(live + bid.basis, 4)
        bid.futures_price = live
        bid.flags.append("cash price worked out from live futures")
    elif bid.cash_price is not None and bid.basis is not None:
        bid.futures_price = round(bid.cash_price - bid.basis, 4)   # what they priced off
        if live is not None and abs(bid.futures_price - live) > CHECK_TOLERANCE:
            bid.flags.append(f"implied futures {bid.futures_price:.4f} vs live {live:.4f}: check")
    if bid.basis is None:
        bid.flags.append("no basis (no live futures price)")
    if bid.cash_price is not None and not (1 < bid.cash_price < 40):
        bid.flags.append("cash price looks wrong")
    return bid


# ---------------------------------------------------------------- formats
LDC_LINE = re.compile(rf"^\s*(?P<deliv>.+?)\s+(?P<cash>\d+\.\d+)\s*/\s*(?P<basis>{NUM})\s*"
                      r"@(?P<root>[A-Z]{1,2})(?P<mon>[FGHJKMNQUVXZ])(?P<yy>\d{1,2})\s*$")
# Heritage-style table row as text: delivery  bid  basis-or-dash  futures-change
THREE_COL_LINE = re.compile(rf"^\s*(?P<deliv>[A-Za-z][A-Za-z/ '\-]*?\s*(?:'?\d{{2}})?)\s+"
                            rf"(?P<cash>\d+\.\d+)\s+(?P<basis>{NUM}|[\u2013\u2014-])\s+(?P<chg>{NUM})\s*$")
TWO_NUM_LINE = re.compile(rf"^\s*(?P<deliv>[A-Za-z][A-Za-z/ '\-]*?\s*(?:'?\d{{2}})?)\s+"
                          rf"(?P<a>{NUM})\s+(?P<b>{NUM})\s*$")


def parse_text(text: str, cfg: dict, quotes: dict | None = None, received: datetime | None = None,
               sender: str = "", today: date | None = None) -> ParseResult:
    quotes = quotes or {}
    received = received or datetime.now()
    today = today or received.date()
    location = find_location(cfg, text, sender)
    res = ParseResult(location, [], "unknown")
    if not location:
        res.warnings.append("Couldn't tell which elevator this is from; pick it before saving.")
    crops = location_crops(cfg, location) if location else []
    current_crop = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        # a heading naming the crop ("Soybeans - Cash/Basis", "Corn")
        head = next((v for k, v in CROP_WORDS.items() if re.match(rf"^{k}\b", low)), None)
        if head and not re.search(r"\d\.\d", line):
            current_crop = head
            continue

        m = LDC_LINE.match(line)
        if m:
            res.format = "cash/basis @futures"
            commodity = ROOTS.get(m["root"], current_crop)
            spec = cfg["commodities"].get(commodity)
            start, label = parse_delivery(m["deliv"], today)
            sym = make_contract(commodity, spec, m["mon"], int(m["yy"])).code if spec else None
            res.bids.append(finish(cfg, Bid(location, commodity, label, start, float(m["cash"]),
                                            to_dollars(float(m["basis"])), sym, None,
                                            received.isoformat(timespec="minutes"), "text"),
                                   quotes, today))
            continue

        m = THREE_COL_LINE.match(line)
        if m and MONTH_RE.search(m["deliv"].upper()):
            commodity = current_crop or (crops[0] if len(crops) == 1 else None)
            if commodity is None:
                res.warnings.append(f"Couldn't tell the crop for: {line}")
                continue
            res.format = "delivery bid basis change"
            start, label = parse_delivery(m["deliv"], today)
            basis = None if m["basis"] in "-\u2013\u2014" else to_dollars(float(m["basis"]))
            res.bids.append(finish(cfg, Bid(location, commodity, label, start, float(m["cash"]), basis,
                                            None, None, received.isoformat(timespec="minutes"), "text"),
                                   quotes, today))
            continue

        m = TWO_NUM_LINE.match(line)
        if m and MONTH_RE.search(m["deliv"].upper()) or (m and any(
                k in m["deliv"].upper() for k in SEASONS)):
            a, b = float(m["a"]), float(m["b"])
            cash, basis = (b, a) if abs(b) > abs(a) else (a, b)   # cash is the big number
            commodity = current_crop or (crops[0] if len(crops) == 1 else None)
            if commodity is None:
                res.warnings.append(f"Couldn't tell the crop for: {line}")
                continue
            start, label = parse_delivery(m["deliv"], today)
            res.format = "month basis cash" if abs(a) < abs(b) else "month cash basis"
            res.bids.append(finish(cfg, Bid(location, commodity, label, start, cash, to_dollars(basis),
                                            None, None, received.isoformat(timespec="minutes"), "text"),
                                   quotes, today))
    if not res.bids:
        res.warnings.append("No bids found in this message.")
    return res


def bids_from_table(rows: list[dict], cfg: dict, location: str | None, bid_time: datetime,
                    quotes: dict | None = None, source: str = "picture") -> ParseResult:
    """Rows read from a bid picture: dicts with crop, delivery, bid, basis."""
    quotes = quotes or {}
    today = bid_time.date()
    res = ParseResult(location, [], "picture table")
    for r in rows:
        commodity = CROP_WORDS.get(str(r.get("crop", "")).lower().strip())
        if not commodity or r.get("bid") is None:
            continue
        start, label = parse_delivery(r["delivery"], today)
        if start is None:
            res.warnings.append(f"Couldn't read delivery '{r['delivery']}'")
            continue
        res.bids.append(finish(cfg, Bid(location, commodity, label, start, r["bid"],
                                        to_dollars(r.get("basis")), None, None,
                                        bid_time.isoformat(timespec="minutes"), source),
                               quotes, today))
    if not res.bids:
        res.warnings.append("No bids found in the picture.")
    return res
