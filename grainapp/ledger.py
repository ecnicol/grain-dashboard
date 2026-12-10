"""Keeps contracts in step with FarmLedger.

This app owns each contract's details (type, futures month/price, basis, cash price,
buyer, bushels, dates). FarmLedger gets a copy with just the cash price (blank until the
contract is fully priced) and owns two things: the contract's status and the grain
checks paid against it. Neither side overwrites the other's fields, so they can't conflict.

A contract typed straight into FarmLedger is pulled in here once (as "From FarmLedger",
with no futures/basis) and from then on is kept in step like the rest.

Settings -> Connections holds the FarmLedger address and key (made in FarmLedger under
Settings -> Grain app)."""
from __future__ import annotations

from datetime import datetime

import pandas as pd
import requests

from . import db
from .config import secret

LEDGER_CROPS = {"corn": "corn", "soybeans": "soybeans", "soybean": "soybeans", "beans": "soybeans",
                "wheat": "wheat_srw", "soft red winter wheat": "wheat_srw", "hard red winter wheat": "wheat_hrw"}


def configured(cfg) -> bool:
    return bool(secret(cfg, "ledger", "url") and secret(cfg, "ledger", "token"))


def _req(cfg, method, path, **kw):
    url = secret(cfg, "ledger", "url").rstrip("/") + path
    r = requests.request(method, url, headers={"Authorization": f"Bearer {secret(cfg, 'ledger', 'token')}"},
                         timeout=20, **kw)
    if r.status_code == 401:
        raise RuntimeError("FarmLedger didn't accept the key. Make a new one in FarmLedger → Settings → Grain app.")
    r.raise_for_status()
    return r.json()


def ping(cfg) -> tuple[bool, str]:
    try:
        js = _req(cfg, "GET", "/api/grain/ping")
        return True, f"Connected to FarmLedger ({js.get('contracts', 0)} contracts there)."
    except Exception as e:
        return False, f"Couldn't connect: {e}"


def ledger_price(r) -> float | None:
    """The cash price FarmLedger should show: only once the contract is fully priced."""
    if pd.notna(r.get("cash_price")) and r.get("cash_price"):
        return round(float(r["cash_price"]), 4)
    f, b = r.get("futures_price"), r.get("basis")
    if pd.notna(f) and pd.notna(b) and f is not None and b is not None:
        return round(float(f) + float(b), 4)
    return None


def _clean(v):
    """pandas blanks (NaN/NaT) -> None, numpy numbers -> plain numbers, for JSON."""
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v.item() if hasattr(v, "item") else v


def _payload(r) -> dict | None:
    r = {k: _clean(v) for k, v in r.items()}
    if not r.get("crop") or not r.get("crop_year") or not r.get("bushels"):
        return None
    notes = " · ".join(x for x in [
        str(r.get("contract_type") or ""),
        f"{r['futures_month']} futures" if r.get("futures_month") else "",
        str(r.get("notes") or "")] if x)
    return {"ext_id": r["ext_id"], "id": int(r["ledger_id"]) if r.get("ledger_id") else None,
            "crop": r["crop"], "crop_year": int(r["crop_year"]), "buyer": r.get("buyer") or "",
            "contract_no": str(r.get("contract_no") or ""), "bushels": float(r["bushels"]),
            "price": ledger_price(r), "delivery_date": str(r.get("delivery_end") or r.get("delivery_start") or "")[:10] or None,
            "notes": notes}


def sync(cfg) -> str:
    """Push changed contracts, cancel deleted ones, pull status/paid bushels and new ledger contracts."""
    if not configured(cfg):
        return "FarmLedger isn't connected (Settings → Connections)."
    now = datetime.now().isoformat(timespec="seconds")
    pushed = cancelled = pulled = errors = 0

    # 1. push changes
    dirty = db.query("SELECT * FROM sales WHERE dirty = 1 OR ledger_id IS NULL")
    payloads, skipped = [], []
    for r in dirty.to_dict("records"):
        p = _payload(r)
        if p:
            payloads.append(p)
        else:
            skipped.append(r["id"])
    for sid in skipped:
        db.execute("UPDATE sales SET sync_error=?, dirty=0 WHERE id=?",
                   ("Needs crop, crop year and bushels to go to FarmLedger", sid))
    if payloads:
        res = _req(cfg, "PUT", "/api/grain/contracts", json=payloads)
        for x in res.get("results", []):
            if x.get("ok"):
                db.execute("UPDATE sales SET ledger_id=?, dirty=0, sync_error=NULL, synced_at=? WHERE ext_id=?",
                           (x["id"], now, x["ext_id"]))
                pushed += 1
            else:
                db.execute("UPDATE sales SET sync_error=? WHERE ext_id=?", (x.get("error"), x["ext_id"]))
                errors += 1

    # 2. deletes
    for ext in db.query("SELECT ext_id FROM sync_deletes")["ext_id"]:
        try:
            _req(cfg, "DELETE", f"/api/grain/contracts/{ext}")
            db.execute("DELETE FROM sync_deletes WHERE ext_id=?", (ext,))
            cancelled += 1
        except Exception:
            errors += 1

    # 3. pull: status + what's been paid, and contracts entered in FarmLedger
    remote = _req(cfg, "GET", "/api/grain/contracts").get("contracts", [])
    local = db.query("SELECT id, ext_id, ledger_id FROM sales")
    by_ext = dict(zip(local["ext_id"], local["id"]))
    by_lid = {int(k): v for k, v in zip(local["ledger_id"], local["id"]) if pd.notna(k)}
    seen = set()
    claim = []
    for k in remote:
        sid = by_ext.get(k.get("ext_id")) or by_lid.get(k["id"])
        if sid:
            seen.add(sid)
            db.execute("UPDATE sales SET ledger_id=?, ledger_status=?, paid_bu=?, paid_amount=?, checks=? WHERE id=?",
                       (k["id"], k["status"], k["paid_bu"], k["paid_amount"] / 100, k["checks"], int(sid)))
            continue
        if k["status"] == "cancelled" or k.get("ext_id"):
            continue
        crop = LEDGER_CROPS.get(str(k["crop"]).strip().lower())
        if not crop:
            continue
        import uuid
        ext = uuid.uuid4().hex
        db.add_sale(sale_date=None, crop=crop, crop_year=k["crop_year"], buyer=k["buyer"], contract_no=k["contract_no"],
                    contract_type="From FarmLedger", bushels=k["bushels"], futures_month=None, futures_symbol=None,
                    futures_price=None, basis=None, cash_price=k["price"], delivery_start=k["delivery_date"],
                    delivery_end=None, notes=k.get("notes") or "Entered in FarmLedger: add futures/basis here if you like",
                    source="ledger", ext_id=ext, ledger_id=k["id"], dirty=0)
        db.execute("UPDATE sales SET ledger_status=?, paid_bu=?, paid_amount=?, checks=?, synced_at=? WHERE ext_id=?",
                   (k["status"], k["paid_bu"], k["paid_amount"] / 100, k["checks"], now, ext))
        claim.append({"ext_id": ext, "id": k["id"], "crop": crop, "crop_year": k["crop_year"], "buyer": k["buyer"],
                      "contract_no": k["contract_no"], "bushels": k["bushels"], "price": k["price"],
                      "delivery_date": k["delivery_date"], "notes": k.get("notes") or ""})
        pulled += 1
    if claim:   # tell FarmLedger our id for them, so they're matched from now on
        _req(cfg, "PUT", "/api/grain/contracts", json=claim)
    # contracts deleted in FarmLedger
    for sid in set(by_lid.values()) - seen:
        db.execute("UPDATE sales SET ledger_status='removed in FarmLedger' WHERE id=?", (int(sid),))

    msg = f"FarmLedger: {pushed} sent, {pulled} new from FarmLedger"
    if cancelled:
        msg += f", {cancelled} cancelled"
    if errors:
        msg += f", {errors} problem(s): see the Sync column"
    db.execute("INSERT OR REPLACE INTO meta VALUES ('ledger_synced', ?)", (now + " · " + msg,))
    return msg


def last_sync() -> str | None:
    db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    r = db.query("SELECT value FROM meta WHERE key='ledger_synced'")
    return None if r.empty else r["value"].iloc[0]
