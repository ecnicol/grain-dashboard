"""Record local cash bids, compare delivery points, and chart basis over time."""
from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

from datetime import datetime

from grainapp import auth, bidintake, bidparse, db, market, ocr, ui
from grainapp.config import secret
from grainapp.providers import BarchartProvider, fetch_usda_report

cfg = ui.setup_page("Cash Bids & Basis", "🏷️")
auth.require(cfg)
st.title("🏷️ Cash Bids & Basis")

coms = {k: v for k, v in cfg["commodities"].items() if v.get("bushel")}
locations = [l["name"] for l in cfg["locations"]]
freight = {l["name"]: float(l.get("freight_per_bu", 0) or 0) for l in cfg["locations"]}

tab_read, tab_add, tab_compare, tab_history, tab_import = st.tabs(
    ["📥 Texts & pictures", "➕ Enter by hand", "⚖️ Compare delivery points", "📉 Basis history",
     "⬇️ Import / online sources"])

# ------------------------------------------------------------------ texts & pictures
with tab_read:
    st.caption("Paste a bid text, upload a bid picture, or pull in texts MacroDroid forwarded. "
               "Check the rows, then save. Missing basis is worked out from live futures.")
    quotes, qwarn = bidintake.live_grain_quotes(cfg)
    if qwarn:
        st.warning(qwarn, icon="⚠️")
    loc_opts = ["(read from message)"] + locations
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Paste a text**")
        pasted = st.text_area("Bid text", height=180, label_visibility="collapsed",
                              placeholder="Paste a POET, LDC or other bid text here")
        loc_pick = st.selectbox("Location", loc_opts, key="paste_loc")
        if st.button("Read text", type="primary", disabled=not pasted.strip()):
            res = bidparse.parse_text(pasted, cfg, quotes, datetime.now())
            if loc_pick != loc_opts[0]:
                for b in res.bids:
                    b.location = loc_pick
            for w in res.warnings:
                st.warning(w)
            st.session_state["bid_preview"] = bidintake.preview_frame([res])
            st.session_state["bid_preview_text"] = (pasted, "pasted")
    with c2:
        st.markdown("**Upload a bid picture** (Heritage)")
        pic = st.file_uploader("Picture", type=["jpg", "jpeg", "png", "webp"], label_visibility="collapsed")
        if pic is not None and st.button("Read picture", type="primary"):
            if not ocr.ocr_available():
                st.error("Picture reading isn't available here (Tesseract OCR is missing from this install).")
            else:
                with st.spinner("Reading the picture…"):
                    p = ocr.read_bid_picture(pic)
                loc = bidparse.find_location(cfg, p["location_text"])
                when = p["time"] or datetime.now()
                res = bidparse.bids_from_table(p["rows"], cfg, loc, when, quotes)
                st.image(pic, width=220)
                st.caption(f"Read as **{loc or 'unknown location'}**, posted {when:%b %d %I:%M %p}")
                for w in res.warnings:
                    st.warning(w)
                st.session_state["bid_preview"] = bidintake.preview_frame([res])
                st.session_state["bid_preview_text"] = (p["raw"], "picture")
        st.markdown("**Forwarded texts** (Google Sheet)")
        if st.button("Check for new texts"):
            try:
                review, summary = bidintake.sync_sheet(cfg, quotes)
                st.success(summary)
                if not review.empty:
                    st.session_state["bid_preview"] = review
                    st.session_state["bid_preview_text"] = None
            except Exception as ex:
                st.error(f"Couldn't read the sheet: {ex}")

    waiting = db.query("SELECT hash, received, sender, text FROM bid_messages WHERE status='review' "
                       "ORDER BY received DESC LIMIT 20")
    if not waiting.empty:
        st.markdown(f"**Texts waiting for a check ({len(waiting)})**")
        for r in waiting.itertuples():
            w1, w2, w3 = st.columns([5, 1, 1])
            w1.caption(f"{r.received} · {r.sender or 'unknown sender'}: {r.text[:90]}…")
            if w2.button("Check", key=f"chk_{r.hash}"):
                res = bidparse.parse_text(r.text, cfg, quotes, datetime.fromisoformat(r.received), r.sender or "")
                st.session_state["bid_preview"] = bidintake.preview_frame([res])
                st.session_state["bid_preview_text"] = None
                st.session_state["bid_preview_hash"] = r.hash
            if w3.button("Dismiss", key=f"dis_{r.hash}"):
                db.execute("UPDATE bid_messages SET status='dismissed' WHERE hash=?", (r.hash,))
                st.rerun()

    prev = st.session_state.get("bid_preview")
    if prev is not None and not prev.empty:
        st.subheader("Check and save")
        st.caption("Rows with a note in **flags** start unticked. Fix anything wrong in the table, "
                   "tick the rows to keep, then save.")
        edited = st.data_editor(
            prev, hide_index=True, width="stretch", key="bid_preview_editor",
            column_order=["save", "location", "commodity", "delivery", "cash_price", "basis",
                          "futures_symbol", "futures_price", "bid_time", "flags"],
            column_config={
                "save": st.column_config.CheckboxColumn("Save", width="small"),
                "location": st.column_config.SelectboxColumn("Location", options=locations),
                "commodity": st.column_config.SelectboxColumn("Crop", options=list(coms)),
                "cash_price": st.column_config.NumberColumn("Cash", format="%.4f"),
                "basis": st.column_config.NumberColumn("Basis", format="%+.4f"),
                "delivery": "Delivery", "futures_symbol": "Futures",
                "futures_price": st.column_config.NumberColumn("Futures price", format="%.4f"),
                "bid_time": "Bid time", "flags": "Flags"},
            disabled=["flags"])
        s1, s2 = st.columns([1, 4])
        if s1.button("💾 Save ticked bids", type="primary"):
            saved, skipped = bidintake.save_bids(edited)
            txt = st.session_state.get("bid_preview_text")
            if txt:
                bidintake.log_message(txt[0], datetime.now().isoformat(timespec="minutes"), "",
                                      txt[1], "saved", saved)
            st.session_state.pop("bid_preview", None)
            h = st.session_state.pop("bid_preview_hash", None)
            if h:
                db.execute("UPDATE bid_messages SET status='saved' WHERE hash=?", (h,))
            st.success(f"Saved {saved} bid(s)" + (f", skipped {skipped} already saved." if skipped else "."))
        if s2.button("Discard"):
            st.session_state.pop("bid_preview", None)
            st.rerun()

# ------------------------------------------------------------------ enter
with tab_add:
    st.caption("Enter what each elevator is bidding. Give **either** the cash price or the basis; "
               "the other is calculated from the futures price.")
    commodity = st.selectbox("Commodity", list(coms), format_func=lambda k: coms[k]["name"], key="add_com")
    curve = market.curve_contracts(cfg, commodity)
    q, warn = ui.quotes(cfg, curve)
    if warn:
        st.warning(warn, icon="⚠️")
    price_of = dict(zip(q["symbol"], q["last"]))

    with st.form("bid_form", clear_on_submit=False):
        a, b, c = st.columns(3)
        bid_date = a.date_input("Bid date", date.today())
        location = b.selectbox("Location", locations + ["Other…"])
        other = c.text_input("Other location name")
        d, e, f = st.columns(3)
        fut = d.selectbox("Futures month", curve, format_func=lambda x: f"{x.label} ({x.code})")
        delivery = e.text_input("Delivery period", placeholder="e.g. Harvest, Jan 27, Spot")
        fut_px = f.number_input("Futures price ($/bu)", value=float(price_of.get(fut.code) or 0.0),
                                step=0.0025, format="%.4f",
                                help="Pre-filled with the latest quote. Change it if the bid was "
                                     "taken at a different time.")
        g, h_, i = st.columns(3)
        mode = g.radio("I'm entering", ["Cash price", "Basis"], horizontal=True)
        val = h_.number_input("Cash price ($/bu)" if mode == "Cash price" else "Basis ($/bu, e.g. -0.35)",
                              step=0.01, format="%.4f")
        notes = i.text_input("Notes")
        if st.form_submit_button("Save bid", type="primary"):
            loc = other.strip() if location == "Other…" else location
            if not loc:
                st.error("Enter a location name.")
            elif mode == "Cash price" and not (0 < val < 100):
                st.error("Cash price should be in $/bu, e.g. 4.25.")
            elif mode == "Basis" and not (-5 < val < 5):
                st.error("Basis should be in $/bu, e.g. -0.35 for 35 under.")
            else:
                cash = val if mode == "Cash price" else fut_px + val
                basis = val if mode == "Basis" else val - fut_px
                db.add_cash_bid(bid_date=str(bid_date), location=loc, commodity=commodity,
                                delivery=delivery, futures_symbol=fut.code, futures_price=fut_px,
                                cash_price=round(cash, 4), basis=round(basis, 4), source="manual",
                                notes=notes)
                st.success(f"Saved: {loc} {coms[commodity]['name']} {ui.fmt_price(cash, True)} "
                           f"({ui.fmt_basis(basis)} {fut.label})")

    bids = db.load_cash_bids()
    if not bids.empty:
        st.subheader("Recent bids")
        edited = st.data_editor(bids.head(50), hide_index=True, width="stretch",
                                disabled=["id"], key="bid_editor",
                                column_config={"cash_price": st.column_config.NumberColumn(format="%.4f"),
                                               "basis": st.column_config.NumberColumn(format="%.4f")})
        cdel, csave = st.columns(2)
        del_id = cdel.number_input("Delete bid by id", min_value=0, step=1)
        if cdel.button("Delete") and del_id:
            db.execute("DELETE FROM cash_bids WHERE id=?", (int(del_id),))
            st.rerun()
        if csave.button("Save table edits"):
            for _, r in edited.iterrows():
                db.execute("UPDATE cash_bids SET bid_date=?, location=?, delivery=?, cash_price=?, "
                           "basis=?, notes=? WHERE id=?",
                           (str(r["bid_date"]), r["location"], r["delivery"], r["cash_price"],
                            r["basis"], r["notes"], int(r["id"])))
            st.success("Saved.")

# ------------------------------------------------------------------ compare
with tab_compare:
    bids = db.load_cash_bids()
    if bids.empty:
        st.info("Enter some bids first.")
    else:
        a, b = st.columns(2)
        com = a.selectbox("Commodity", sorted(bids["commodity"].unique()),
                          format_func=lambda k: coms.get(k, {}).get("name", k), key="cmp_com")
        sub = bids[bids["commodity"] == com]
        deliveries = ["(latest of each)"] + sorted(sub["delivery"].dropna().unique().tolist())
        dlv = b.selectbox("Delivery period", deliveries)
        if dlv != "(latest of each)":
            sub = sub[sub["delivery"] == dlv]
        latest = sub.sort_values(["bid_date", "id"]).groupby("location").tail(1).copy()
        latest["freight"] = latest["location"].map(freight).fillna(0)
        latest["net_to_farm"] = latest["cash_price"] - latest["freight"]
        latest = latest.sort_values("net_to_farm", ascending=False)
        best = latest.iloc[0]
        st.success(f"Best net bid: **{best['location']}** at {ui.fmt_price(best['net_to_farm'], True)} "
                   f"after freight ({ui.fmt_basis(best['basis'])} {best['futures_symbol']}).")
        st.dataframe(pd.DataFrame({
            "Location": latest["location"], "Bid date": latest["bid_date"], "Delivery": latest["delivery"],
            "Futures": latest["futures_symbol"],
            "Cash": [ui.fmt_price(v, True) for v in latest["cash_price"]],
            "Basis": [ui.fmt_basis(v) for v in latest["basis"]],
            "Freight": latest["freight"].map(lambda v: f"{v * 100:.0f}¢"),
            "Net to farm": [ui.fmt_price(v, True) for v in latest["net_to_farm"]],
            "vs best": [f"{(v - best['net_to_farm']) * 100:+.1f}¢" for v in latest["net_to_farm"]],
        }), hide_index=True, width="stretch")
        st.caption("Freight per bushel comes from `locations` in config.yaml. "
                   "Bids against different futures months aren't directly comparable — filter by delivery period.")

# ------------------------------------------------------------------ history
with tab_history:
    bids = db.load_cash_bids()
    if bids.empty:
        st.info("Basis charts appear once you've saved bids on more than one day.")
    else:
        com = st.selectbox("Commodity", sorted(bids["commodity"].unique()),
                           format_func=lambda k: coms.get(k, {}).get("name", k), key="hist_com")
        sub = bids[bids["commodity"] == com].sort_values("bid_date").copy()
        sub["basis_cents"] = sub["basis"] * 100
        # one line per elevator needs one delivery period and one (the latest) bid a day
        counts = sub["delivery"].value_counts()
        pick = st.selectbox("Delivery period", counts.index.tolist(), key="hist_delivery")
        sub = sub[sub["delivery"] == pick].sort_values(["bid_date", "id"])
        sub = sub.groupby(["location", "bid_date"], as_index=False).tail(1)
        what = st.radio("Show", ["Basis (¢)", "Cash price"], horizontal=True)
        fig = px.line(sub, x="bid_date", y="basis_cents" if what.startswith("Basis") else "cash_price",
                      color="location", markers=True, hover_data=["delivery", "futures_symbol"])
        fig.update_layout(height=450, yaxis_title="cents/bu over(+)/under(-)" if what.startswith("Basis") else "$/bu")
        st.plotly_chart(fig, width="stretch")
        if len(sub["location"].unique()) > 1:
            pivot = sub.pivot_table(index="bid_date", columns="location", values="basis_cents", aggfunc="last")
            st.caption("Basis spread between locations (cents):")
            st.dataframe(pivot.round(1), width="stretch")

# ------------------------------------------------------------------ import
with tab_import:
    st.subheader("Bulk import from CSV / Excel")
    st.caption("Columns: bid_date, location, commodity, delivery, futures_symbol, futures_price, "
               "cash_price, basis (either cash_price or basis is enough if futures_price is given).")
    up = st.file_uploader("Bid file", type=["csv", "xlsx"], key="bid_upload")
    if up is not None:
        df = pd.read_csv(up) if up.name.endswith(".csv") else pd.read_excel(up)
        st.dataframe(df.head(), width="stretch")
        if st.button("Import these bids"):
            for _, r in df.iterrows():
                f, c, b = r.get("futures_price"), r.get("cash_price"), r.get("basis")
                if pd.isna(c) and pd.notna(f) and pd.notna(b):
                    c = f + b
                if pd.isna(b) and pd.notna(f) and pd.notna(c):
                    b = c - f
                db.add_cash_bid(bid_date=str(pd.to_datetime(r.get("bid_date")).date()),
                                location=r.get("location"), commodity=r.get("commodity"),
                                delivery=r.get("delivery"), futures_symbol=r.get("futures_symbol"),
                                futures_price=None if pd.isna(f) else float(f),
                                cash_price=None if pd.isna(c) else float(c),
                                basis=None if pd.isna(b) else float(b), source="import", notes=None)
            st.success(f"Imported {len(df)} bids.")

    st.divider()
    st.subheader("USDA Market News (free)")
    st.caption("Regional/terminal bids published daily by USDA AMS. Needs a free API key in secrets.yaml. "
               "Examples: 2850 Iowa · 3192 Illinois · 2932 Missouri · 3225 Nebraska. "
               "Find others at mymarketnews.ams.usda.gov.")
    rid = st.text_input("Report ID", "2850")
    if st.button("Fetch USDA report"):
        try:
            st.dataframe(fetch_usda_report(cfg, rid), width="stretch")
        except Exception as ex:
            st.error(f"Couldn't fetch: {ex}")

    st.divider()
    st.subheader("Barchart local elevator bids")
    if not secret(cfg, "barchart", "api_key"):
        st.info("Add your Barchart key to secrets.yaml to pull bids by zip code automatically.")
    else:
        z = st.text_input("Zip code")
        if st.button("Fetch Barchart bids") and z:
            try:
                st.dataframe(BarchartProvider(cfg).get_grain_bids(z), width="stretch")
            except Exception as ex:
                st.error(f"Couldn't fetch: {ex}")
