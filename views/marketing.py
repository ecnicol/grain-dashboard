"""Import your grain marketing spreadsheet and see your position against today's market."""
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from grainapp import auth, db, ledger, marketing, ui
from grainapp.config import DATA_DIR, ROOT
from datetime import date, timedelta

from grainapp.contracts import contract_from_code, listed_contracts

cfg = ui.setup_page("Marketing", "🧾")
auth.require(cfg)


def ledger_sync(quiet=True):
    if not ledger.configured(cfg):
        return
    try:
        msg = ledger.sync(cfg)
        if not quiet:
            st.session_state["saved_msg"] = msg
    except Exception as e:
        st.session_state["sync_err"] = f"FarmLedger sync didn't finish: {e}"


if ledger.configured(cfg):
    s1, s2 = st.columns([4, 1])
    s1.caption("🔗 Linked to FarmLedger: contracts go there with the cash price; delivery status and grain checks "
               f"come back. {('Last sync ' + ledger.last_sync()) if ledger.last_sync() else 'Not synced yet.'}")
    if s2.button("🔄 Sync now", width="stretch"):
        ledger_sync(quiet=False)
        st.rerun()
    if "sync_err" in st.session_state:
        st.warning(st.session_state.pop("sync_err"))
NOARROW = ui.no_arrow()
st.title("🧾 My Contracts")
PROD_FILE = DATA_DIR / "production.csv"
SAMPLE = ROOT / "sample_data" / "grain_marketing_sample.xlsx"


def production() -> pd.DataFrame:
    if PROD_FILE.exists():
        return pd.read_csv(PROD_FILE)
    return pd.DataFrame(cfg.get("production", []), columns=["crop", "crop_year", "bushels"])


# ------------------------------------------------------------------ import
with st.expander("📥 Import / update spreadsheet", expanded=db.load_sales().empty):
    c1, c2 = st.columns([3, 1])
    up = c1.file_uploader("Your marketing spreadsheet (.xlsx or .csv)", type=["xlsx", "xls", "csv"])
    use_sample = c2.button("Use sample file")
    if use_sample:
        st.session_state["use_sample"] = True
    src = up or (SAMPLE if st.session_state.get("use_sample") else None)
    if src is not None:
        sheets = marketing.read_workbook(src)
        sheet = st.selectbox("Sheet with your sales/contracts", list(sheets))
        raw = sheets[sheet]
        st.caption("Match your columns to the fields the app uses (it guesses; fix anything wrong).")
        guess = {**marketing.guess_mapping(raw.columns), **{k: v for k, v in marketing.load_saved_mapping().items()
                                                            if v in raw.columns}}
        opts = ["—"] + list(raw.columns)
        mapping, cols = {}, st.columns(4)
        for i, field in enumerate(marketing.SYNONYMS):
            g = guess.get(field)
            pick = cols[i % 4].selectbox(field.replace("_", " ").title(), opts,
                                         index=opts.index(g) if g in opts else 0, key=f"map_{field}")
            mapping[field] = None if pick == "—" else pick
        norm = marketing.normalize_sales(raw, mapping, cfg)
        st.dataframe(norm.head(15), width="stretch", hide_index=True)
        unparsed = norm[norm["futures_month"].notna() & norm["futures_symbol"].isna()]
        if not unparsed.empty:
            st.warning(f"{len(unparsed)} row(s) have a futures month or crop the app couldn't read "
                       "(they'll import but won't link to live prices).")
        prod = marketing.production_from_workbook(sheets)
        if prod is not None:
            st.caption("Found a Production sheet:")
            st.dataframe(prod, hide_index=True)
        if st.button("✅ Import (replaces previously imported rows; hand-entered sales are kept)",
                     type="primary"):
            db.replace_sales(norm)
            marketing.save_mapping(mapping)
            if prod is not None:
                prod.to_csv(PROD_FILE, index=False)
            st.session_state.pop("use_sample", None)
            st.success(f"Imported {len(norm)} contracts.")
            ledger_sync()
            st.rerun()

# ------------------------------------------------------------------ manual entry
CONTRACT_TYPES = ["Cash (spot)", "Forward", "HTA", "Basis", "Minimum price", "Other"]
grain_keys = [k for k, v in cfg["commodities"].items() if v.get("bushel")]
with st.expander("➕ Add a sale / contract by hand", expanded=st.session_state.pop("keep_manual_open", False)):
    a, b = st.columns(2)
    m_crop = a.selectbox("Crop", grain_keys, format_func=lambda k: cfg["commodities"][k]["name"], key="m_crop")
    m_type = b.selectbox("Contract type", CONTRACT_TYPES, index=1, key="m_type")
    spec = cfg["commodities"][m_crop]
    # recent + upcoming futures months (includes ones that expired in the last year)
    months = {c.code: c for c in listed_contracts(m_crop, spec, 14, date.today() - timedelta(days=365))}
    months = sorted(months.values(), key=lambda c: c.sort_key)
    front_idx = next((i for i, c in enumerate(months) if c.sort_key >= (date.today().year, date.today().month)), 0)
    with st.form("manual_sale", clear_on_submit=True):
        c1, c2, c3, c4 = st.columns(4)
        m_date = c1.date_input("Sale date", date.today())
        m_year = c2.number_input("Crop year", 2020, 2035, date.today().year if date.today().month >= 9
                                 else date.today().year - 1)
        m_bu = c3.number_input("Bushels", min_value=0.0, step=1000.0, value=None, format="%.0f")
        m_fut = c4.selectbox("Futures month", [None] + months, index=front_idx + 1,
                             format_func=lambda c: "— none —" if c is None else f"{c.label} ({c.code})")
        c5, c6, c7 = st.columns(3)
        m_fp = c5.number_input("Futures price ($/bu)", value=None, step=0.0025, format="%.4f",
                               help="HTA / forward. Leave blank for basis contracts.")
        m_basis = c6.number_input("Basis ($/bu, e.g. -0.35)", value=None, step=0.01, format="%.4f")
        m_cash = c7.number_input("Cash price ($/bu)", value=None, step=0.01, format="%.4f",
                                 help="Leave blank and it's calculated from futures + basis.")
        c8, c9, c10 = st.columns(3)
        locs = [l["name"] for l in cfg["locations"]]
        m_buyer = c8.selectbox("Buyer", locs + ["Other…"])
        m_other = c8.text_input("Other buyer name")
        m_cno = c9.text_input("Contract #")
        m_d1 = c9.date_input("Delivery start", value=None)
        m_d2 = c10.date_input("Delivery end", value=None)
        m_notes = c10.text_input("Notes")
        if st.form_submit_button("Save contract", type="primary"):
            if not m_bu:
                st.error("Enter bushels.")
            else:
                f, bs, cp = m_fp, m_basis, m_cash
                if cp is None and f is not None and bs is not None:
                    cp = round(f + bs, 4)
                elif bs is None and f is not None and cp is not None:
                    bs = round(cp - f, 4)
                elif f is None and bs is not None and cp is not None:
                    f = round(cp - bs, 4)
                db.add_sale(sale_date=m_date, crop=m_crop, crop_year=int(m_year),
                            buyer=m_other.strip() if m_buyer == "Other…" else m_buyer,
                            contract_no=m_cno or None, contract_type=m_type, bushels=m_bu,
                            futures_month=m_fut.label if m_fut else None,
                            futures_symbol=m_fut.code if m_fut else None,
                            futures_price=f, basis=bs, cash_price=cp,
                            delivery_start=m_d1, delivery_end=m_d2, notes=m_notes or None)
                st.session_state["keep_manual_open"] = True
                st.session_state["saved_msg"] = (f"Saved {m_bu:,.0f} bu {cfg['commodities'][m_crop]['name']} "
                                                 f"{m_type}" + (f" on {m_fut.label}" if m_fut else ""))
                ledger_sync()
                st.rerun()
if "saved_msg" in st.session_state:
    st.success(st.session_state.pop("saved_msg"))

with st.expander("🌾 Expected production (for % sold)"):
    prod_df = production()
    prod_edit = st.data_editor(prod_df, num_rows="dynamic", hide_index=True, key="prod_editor",
                               column_config={
                                   "crop": st.column_config.SelectboxColumn("Crop", options=grain_keys),
                                   "crop_year": st.column_config.NumberColumn("Crop year", format="%d"),
                                   "bushels": st.column_config.NumberColumn("Expected bushels", format="%,.0f")})
    if st.button("Save production"):
        prod_edit.dropna().to_csv(PROD_FILE, index=False)
        st.success("Saved.")

sales = db.load_sales()
if sales.empty:
    st.info("Add a contract by hand above, or import your spreadsheet (or click **Use sample file** to try it).")
    st.stop()

# ------------------------------------------------------------------ live prices for my futures months
contracts = [c for c in {contract_from_code(cfg, s) for s in sales["futures_symbol"].dropna().unique()} if c]
live = {}
if contracts:
    q, warn = ui.quotes(cfg, contracts)
    if warn:
        st.warning(warn, icon="⚠️")
    live = dict(zip(q["symbol"], q["last"]))

# ------------------------------------------------------------------ filters
f1, f2 = st.columns(2)
crops = sorted(sales["crop"].dropna().unique())
crop = f1.multiselect("Crop", crops, default=crops,
                      format_func=lambda k: cfg["commodities"].get(k, {}).get("name", k))
years = sorted(sales["crop_year"].dropna().astype(int).unique())
yrs = f2.multiselect("Crop year", years, default=years)
view = sales[sales["crop"].isin(crop) & sales["crop_year"].isin(yrs)]

# ------------------------------------------------------------------ summary
st.subheader("Position summary")
summ = marketing.position_summary(view, production(), live)
if not summ.empty:
    for _, r in summ.iterrows():
        cols = st.columns(4)
        name = cfg["commodities"].get(r["Crop"], {}).get("name", r["Crop"])
        cols[0].metric(f"{name} {int(r['Crop year'])}", f"{r['Contracted bu']:,.0f} bu",
                       f"{r['% contracted']:.0f}% of expected" if pd.notna(r["% contracted"]) else None,
                       delta_color="off", **NOARROW)
        cols[1].metric("Avg cash (fully priced)", ui.fmt_price(r["Avg cash (priced)"], True),
                       f"{r['Fully priced bu']:,.0f} bu", delta_color="off", **NOARROW)
        cols[2].metric("HTA — basis still open", f"{r['HTA bu (need basis)']:,.0f} bu",
                       f"avg fut {ui.fmt_price(r['Avg HTA futures'], True)}" if pd.notna(r["Avg HTA futures"]) else None,
                       delta_color="off", **NOARROW)
        cols[3].metric("Basis set — futures still open", f"{r['Basis-only bu (need futures)']:,.0f} bu",
                       f"avg {ui.fmt_basis(r['Avg basis set'])}" if pd.notna(r["Avg basis set"]) else None,
                       delta_color="off", **NOARROW)
    with st.expander("Summary table"):
        st.dataframe(summ, hide_index=True, width="stretch")
st.caption("Expected production comes from a 'Production' sheet in your spreadsheet, or `production` in config.yaml.")

# ------------------------------------------------------------------ charts
tab_t, tab_d, tab_p, tab_tbl = st.tabs(["🗓️ Sales timeline", "🚚 Delivery schedule",
                                        "📈 Sales vs futures", "📋 All contracts"])

with tab_t:
    t = view.dropna(subset=["sale_date"]).sort_values("sale_date").copy()
    prod = production()
    t["cum_bu"] = t.groupby(["crop", "crop_year"])["bushels"].cumsum()
    t = t.merge(prod.rename(columns={"bushels": "expected"}), on=["crop", "crop_year"], how="left")
    t["pct_sold"] = t["cum_bu"] / t["expected"] * 100
    t["series"] = t["crop"].map(lambda k: cfg["commodities"].get(k, {}).get("name", k)) + " " + t["crop_year"].astype(str)
    y = "pct_sold" if t["expected"].notna().any() else "cum_bu"
    fig = px.line(t, x="sale_date", y=y, color="series", markers=True, line_shape="hv",
                  hover_data=["buyer", "bushels", "contract_type", "cash_price"])
    fig.update_layout(height=420, yaxis_title="% of expected crop contracted" if y == "pct_sold" else "Bushels")
    st.plotly_chart(fig, width="stretch")

with tab_d:
    d = view.dropna(subset=["delivery_start"]).copy()
    if d.empty:
        st.info("No delivery dates in the spreadsheet.")
    else:
        d["delivery_month"] = pd.to_datetime(d["delivery_start"]).dt.to_period("M").dt.to_timestamp()
        fig = px.bar(d, x="delivery_month", y="bushels", color="buyer", barmode="stack",
                     hover_data=["crop", "contract_no", "contract_type"])
        fig.update_layout(height=420, xaxis_title="Delivery month", yaxis_title="Bushels")
        st.plotly_chart(fig, width="stretch")
        upcoming = d[pd.to_datetime(d["delivery_start"]) >= pd.Timestamp.today().normalize()]
        st.caption(f"{upcoming['bushels'].sum():,.0f} bu still to deliver.")

with tab_p:
    syms = sorted(view["futures_symbol"].dropna().unique())
    if not syms:
        st.info("No futures months linked.")
    else:
        sym = st.selectbox("Futures month", syms,
                           format_func=lambda s: f"{contract_from_code(cfg, s).label} ({s})" if contract_from_code(cfg, s) else s)
        c = contract_from_code(cfg, sym)
        hist, _ = ui.history(cfg, c, 730)
        s = view[view["futures_symbol"] == sym].dropna(subset=["futures_price"])
        fig = go.Figure()
        fig.add_scatter(x=hist["date"], y=hist["close"], mode="lines", name=f"{c.label} futures")
        fig.add_scatter(x=s["sale_date"], y=s["futures_price"], mode="markers", name="My sales",
                        marker=dict(size=(s["bushels"].fillna(5000) / 2500).clip(8, 28), symbol="diamond"),
                        text=[f"{b:,.0f} bu · {by}" for b, by in zip(s["bushels"].fillna(0), s["buyer"])])
        fig.update_layout(height=450, yaxis_title="$/bu")
        st.plotly_chart(fig, width="stretch")
        if sym in live and not s.empty:
            w = s["bushels"].fillna(0)
            avg = (s["futures_price"] * w).sum() / w.sum()
            st.caption(f"Your average futures on {c.label}: {ui.fmt_price(avg, True)} vs today "
                       f"{ui.fmt_price(live[sym], True)} ({ui.fmt_change(avg - live[sym], True)} per bu "
                       "vs selling today).")

with tab_tbl:
    st.caption("Edit any cell, tick **Delete** on rows to remove, then **Save changes**. "
               "Cash price is recalculated from futures + basis when both are filled in. "
               "Rows marked *import* get replaced the next time you import your spreadsheet.")
    tbl = view.copy()
    tbl.insert(0, "Delete", False)
    tbl["today's futures"] = tbl["futures_symbol"].map(live)
    for c in ("delivery_start", "delivery_end"):
        tbl[c] = pd.to_datetime(tbl[c], errors="coerce").dt.date
    edited = st.data_editor(
        tbl, hide_index=True, width="stretch", key="sales_editor",
        disabled=["id", "futures_symbol", "today's futures", "source", "ext_id", "ledger_id", "ledger_status",
                  "paid_bu", "paid_amount", "checks", "dirty", "sync_error", "synced_at"],
        column_order=["Delete", "sale_date", "crop", "crop_year", "buyer", "contract_no", "contract_type", "bushels",
                      "futures_month", "futures_price", "basis", "cash_price", "today's futures", "delivery_start",
                      "delivery_end", "ledger_status", "paid_bu", "paid_amount", "sync_error", "notes", "source"],
        column_config={
            "Delete": st.column_config.CheckboxColumn(width="small"),
            "sale_date": st.column_config.DateColumn("Sale date"),
            "crop": st.column_config.SelectboxColumn("Crop", options=grain_keys),
            "contract_type": st.column_config.SelectboxColumn("Type", options=CONTRACT_TYPES +
                                                              sorted(set(tbl["contract_type"].dropna()) - set(CONTRACT_TYPES))),
            "bushels": st.column_config.NumberColumn("Bushels", format="%,.0f"),
            "futures_price": st.column_config.NumberColumn("Futures", format="%.4f"),
            "basis": st.column_config.NumberColumn("Basis", format="%.4f"),
            "cash_price": st.column_config.NumberColumn("Cash", format="%.4f"),
            "today's futures": st.column_config.NumberColumn(format="%.4f"),
            "delivery_start": st.column_config.DateColumn("Delivery start"),
            "ledger_status": st.column_config.TextColumn("FarmLedger", help="Status in FarmLedger (open / delivered / cancelled)"),
            "paid_bu": st.column_config.NumberColumn("Paid bu", format="%,.0f", help="Bushels on grain checks linked in FarmLedger"),
            "paid_amount": st.column_config.NumberColumn("Paid $", format="$%,.0f"),
            "sync_error": st.column_config.TextColumn("Sync"),
            "delivery_end": st.column_config.DateColumn("Delivery end"),
        })
    b1, b2 = st.columns([1, 3])
    if b1.button("💾 Save changes", type="primary"):
        to_delete = edited.loc[edited["Delete"], "id"].tolist()
        db.delete_sales(to_delete)
        editable = ["sale_date", "crop", "crop_year", "buyer", "contract_no", "contract_type", "bushels",
                    "futures_month", "futures_price", "basis", "cash_price", "delivery_start",
                    "delivery_end", "notes"]
        changed = 0
        orig = tbl.set_index("id")
        for _, r in edited[~edited["Delete"]].iterrows():
            o = orig.loc[r["id"]]
            if all((pd.isna(r[c]) and pd.isna(o[c])) or r[c] == o[c] for c in editable):
                continue
            vals = {c: (None if pd.isna(r[c]) else (str(r[c])[:10] if c in ("sale_date", "delivery_start",
                                                                                 "delivery_end") else r[c]))
                    for c in editable}
            if vals["futures_price"] is not None and vals["basis"] is not None:
                vals["cash_price"] = round(float(vals["futures_price"]) + float(vals["basis"]), 4)
            # re-link futures month text (e.g. "Mar 27") to a symbol
            norm = marketing.normalize_sales(pd.DataFrame([{"m": vals["futures_month"], "c": vals["crop"],
                                                            "y": vals["crop_year"]}]),
                                             {"futures_month": "m", "crop": "c", "crop_year": "y"}, cfg)
            vals["futures_symbol"] = norm["futures_symbol"].iloc[0]
            vals["futures_month"] = norm["futures_month"].iloc[0]
            db.update_sale(int(r["id"]), **vals)
            changed += 1
        st.session_state["saved_msg"] = f"Saved: {changed} edited, {len(to_delete)} deleted."
        ledger_sync()
        st.rerun()
    b2.download_button("Download as CSV", tbl.drop(columns=["Delete"]).to_csv(index=False), "my_contracts.csv")
