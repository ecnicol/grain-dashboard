"""Price-target alerts for futures, cash bids and basis."""
import pandas as pd
import streamlit as st

from grainapp import auth, alerts, db, market, ui
from grainapp.contracts import contract_from_code

cfg = ui.setup_page("Alerts", "🔔")
auth.require(cfg)
st.title("🔔 Price Alerts")
coms = cfg["commodities"]

st.caption("Alerts are checked whenever the Market Board refreshes, and by `fetch_job.py` if you "
           "schedule it (so you get them even when this app is closed). Each alert fires once "
           "unless you tick *repeat daily*.")

# ------------------------------------------------------------------ new alert
st.subheader("New alert")
a, b = st.columns(2)
kind = a.selectbox("Watch", ["futures", "cash", "basis"],
                   format_func={"futures": "Futures price", "cash": "Cash bid", "basis": "Basis"}.get)
commodity = b.selectbox("Commodity", list(coms) if kind == "futures"
                        else [k for k in coms if coms[k].get("bushel")],
                        format_func=lambda k: coms[k]["name"])
with st.form("new_alert"):
    curve = market.curve_contracts(cfg, commodity)
    c = st.columns(1)[0]
    contract = c.selectbox("Futures month (futures alerts)", curve, format_func=lambda x: f"{x.label} ({x.code})",
                           disabled=kind != "futures")
    d, e, f = st.columns(3)
    location = d.selectbox("Location (cash/basis alerts)", ["(any)"] + [l["name"] for l in cfg["locations"]])
    condition = e.selectbox("Condition", [">=", "<="], format_func={">=": "rises to or above", "<=": "falls to or below"}.get)
    target = f.number_input("Target (display units; basis in $/bu e.g. -0.25)", step=0.01, format="%.4f")
    name = st.text_input("Name", placeholder="e.g. Sell 10k Dec corn")
    repeat = st.checkbox("Repeat daily while condition holds")
    if st.form_submit_button("Add alert", type="primary"):
        db.add_alert(name=name or f"{coms[commodity]['name']} {kind} {condition} {target}",
                     kind=kind, symbol=contract.code if kind == "futures" else None,
                     commodity=commodity, location=None if location == "(any)" else location,
                     condition=condition, target=target, repeat=int(repeat))
        st.success("Alert added.")

# ------------------------------------------------------------------ list
al = db.load_alerts()
if al.empty:
    st.info("No alerts yet.")
else:
    # current values for context
    syms = [s for s in al["symbol"].dropna().unique()]
    contracts = [c for c in (contract_from_code(cfg, s) for s in syms) if c]
    prices = {}
    if contracts:
        q, _ = ui.quotes(cfg, contracts)
        prices = dict(zip(q["symbol"], q["last"]))
    bids = db.load_cash_bids()
    al["now"] = [alerts.current_value(r, prices, bids) for _, r in al.iterrows()]
    st.subheader("Your alerts")
    edited = st.data_editor(
        al[["id", "active", "name", "kind", "symbol", "commodity", "location", "condition",
            "target", "now", "repeat", "last_triggered"]],
        hide_index=True, width="stretch", disabled=["id", "kind", "symbol", "commodity", "now",
                                                             "last_triggered"],
        column_config={"active": st.column_config.CheckboxColumn(), "repeat": st.column_config.CheckboxColumn(),
                       "now": st.column_config.NumberColumn("Current", format="%.4f")})
    x, y, z, w = st.columns(4)
    if x.button("Save changes"):
        for _, r in edited.iterrows():
            db.execute("UPDATE alerts SET active=?, name=?, location=?, condition=?, target=?, repeat=? WHERE id=?",
                       (int(bool(r["active"])), r["name"], r["location"], r["condition"], float(r["target"]),
                        int(bool(r["repeat"])), int(r["id"])))
        st.success("Saved.")
    del_id = y.number_input("Alert id to delete", min_value=0, step=1, label_visibility="collapsed")
    if y.button("Delete alert id") and del_id:
        db.execute("DELETE FROM alerts WHERE id=?", (int(del_id),))
        st.rerun()
    if z.button("Check alerts now"):
        fired = alerts.check_alerts(cfg, prices)
        st.write(fired or "Nothing triggered.")
    if w.button("Send test notification"):
        st.write(alerts.notify(cfg, "Grain dashboard test", "If you see this, alerts work. 🌽"))

log = db.query("SELECT * FROM alert_log ORDER BY ts DESC LIMIT 50")
if not log.empty:
    st.subheader("Alert history")
    st.dataframe(log, hide_index=True, width="stretch")
