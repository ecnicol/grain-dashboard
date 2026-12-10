"""Market Board — the 'one field' view of every commodity.
Run with:  streamlit run Home.py"""
import inspect

import pandas as pd
import streamlit as st

from grainapp import alerts, indicators, market, ui
from grainapp.contracts import MONTH_NAMES, CODE_TO_NUM

cfg = ui.setup_page("Market Board")
st.title("🌽 Market Board")
coms = cfg["commodities"]
refresh = int(cfg.get("auto_refresh_seconds", 0) or 0)
ind = indicators.settings(cfg)
HAS_SPARK = "chart_data" in inspect.signature(st.metric).parameters

# "List" is easier on a phone. Bookmark  http://<address>:8501/?view=list  to open in it.
views = ["Cards", "List"]
default_view = "List" if st.query_params.get("view") == "list" else "Cards"
view = st.radio("View", views, index=views.index(default_view), horizontal=True,
                label_visibility="collapsed")
st.query_params["view"] = view.lower()

# ---------------------------------------------------------------- edit tiles
MONTH_OPTS = ["Front month", "Second month"] + [f"{MONTH_NAMES[CODE_TO_NUM[c] - 1]} ({c})"
                                                for c in "FGHJKMNQUVXZ"]
name_to_key = {v["name"]: k for k, v in coms.items()}

with st.expander("✏️ Edit tiles"):
    st.caption("Add, remove or change tiles. **Front month** always rolls to the nearest contract; "
               "pick a month + year to pin a specific contract (e.g. new-crop Dec). "
               "Change the **#** column to reorder. Select rows and press Delete to remove them.")
    tiles = market.load_tiles(cfg)
    df = pd.DataFrame([{
        "#": i + 1,
        "Commodity": coms.get(t["commodity"], {}).get("name", t["commodity"]),
        "Contract": "Front month" if str(t["month"]).lower() == "front" else
                    "Second month" if str(t["month"]).lower() == "second" else
                    f"{MONTH_NAMES[CODE_TO_NUM[t['month'].upper()] - 1]} ({t['month'].upper()})",
        "Year": int(t["year"]) + (2000 if int(t["year"]) < 100 else 0) if t.get("year") else None,
    } for i, t in enumerate(tiles)])
    if not df.empty:
        df["Year"] = pd.to_numeric(df["Year"], errors="coerce")  # blank instead of "None"
    edited = st.data_editor(
        df, num_rows="dynamic", hide_index=True, width="stretch", key="tile_editor",
        column_config={
            "#": st.column_config.NumberColumn(width="small", min_value=1, step=1),
            "Commodity": st.column_config.SelectboxColumn(options=list(name_to_key), required=True),
            "Contract": st.column_config.SelectboxColumn(options=MONTH_OPTS, required=True,
                                                         default="Front month"),
            "Year": st.column_config.NumberColumn(min_value=2024, max_value=2035, step=1, format="%d",
                                                  help="Only needed for a specific month"),
        })
    c1, c2 = st.columns(2)
    if c1.button("💾 Save tiles", type="primary", width="stretch"):
        new, problems = [], []
        for _, r in edited.dropna(subset=["Commodity"]).sort_values("#", na_position="last").iterrows():
            key = name_to_key[r["Commodity"]]
            pick = r["Contract"] or "Front month"
            if pick.startswith("Front"):
                t = {"commodity": key, "month": "front", "year": None}
            elif pick.startswith("Second"):
                t = {"commodity": key, "month": "second", "year": None}
            else:
                t = {"commodity": key, "month": pick[-2], "year": None if pd.isna(r["Year"]) else int(r["Year"])}
            if market.tile_contract(cfg, t) is None:
                problems.append(f"{r['Commodity']} {pick} {'' if pd.isna(r['Year']) else int(r['Year'])}"
                                " (that month isn't traded for this commodity, or year missing)")
                continue
            new.append(t)
        market.save_tiles(new)
        st.cache_data.clear()
        if problems:
            st.session_state["tile_problems"] = problems
        st.rerun()
    if c2.button("↩️ Reset to default", width="stretch"):
        market.save_tiles(None)
        st.cache_data.clear()
        st.rerun()
for p in st.session_state.pop("tile_problems", []):
    st.warning(f"Skipped: {p}")


def color_change(v):
    s = str(v)
    if s.startswith("+") or (isinstance(v, (int, float)) and v > 0):
        return "color: #1a7f37; font-weight: 600"
    if s.startswith("-") or (isinstance(v, (int, float)) and v < 0):
        return "color: #cf222e; font-weight: 600"
    return "color: gray"


@st.fragment(run_every=refresh if refresh > 0 else None)
def board():
    contracts = market.board_contracts(cfg)
    if not contracts:
        st.info("No tiles. Open **Edit tiles** to add some.")
        return
    q, warning = ui.quotes(cfg, contracts)
    if warning:
        st.warning(warning, icon="⚠️")

    # RSI + sparkline from each contract's daily history
    rsi_vals, sparks = {}, {}
    for c in contracts:
        try:
            h, _ = ui.history(cfg, c, 180)
            closes = h["close"].astype(float)
            rsi_vals[c.code] = indicators.rsi(closes, ind["rsi_period"]).iloc[-1] if len(closes) else None
            sparks[c.code] = closes.tail(30).round(4).tolist()
        except Exception:
            rsi_vals[c.code], sparks[c.code] = None, None
    q["rsi"] = q["symbol"].map(rsi_vals)

    # Check alerts every time the board refreshes (while the app is open)
    prices = dict(zip(q["symbol"], q["last"]))
    for msg in alerts.check_alerts(cfg, prices):
        st.toast(msg, icon="🔔")

    # ---- Cards ----------------------------------------------------------------
    if view == "Cards":
        per_row = 5
        for i in range(0, len(q), per_row):
            cols = st.columns(per_row)
            for col, (_, r) in zip(cols, q.iloc[i:i + per_row].iterrows()):
                bu = ui.is_bushel(cfg, r["commodity"])
                extra = {"chart_data": sparks.get(r["symbol"]), "chart_type": "line"} \
                    if HAS_SPARK and sparks.get(r["symbol"]) else {}
                with col.container(border=True):
                    st.metric(f"{r['name']} · {r['contract']}",
                              ui.fmt_price(r["last"], bu),
                              f"{ui.fmt_change(r['change'], bu)} ({r['pct_change']:+.2f}%)"
                              if pd.notna(r["change"]) else None, **extra)
                    label, color = indicators.rsi_status(r["rsi"], cfg)
                    st.markdown(f":{color}-badge[{label}]")
                    if st.button("Details →", key=f"go_{r['symbol']}", width="stretch"):
                        st.session_state["detail_commodity"] = r["commodity"]
                        st.session_state["detail_symbol"] = r["symbol"]
                        st.switch_page("pages/1_Contract_Detail.py")
        st.subheader("All quotes")

    # ---- Table: click a row to open it -------------------------------------
    rsi_txt = [indicators.rsi_status(v, cfg)[0].replace("RSI ", "") for v in q["rsi"]]
    show = pd.DataFrame({
        "Commodity": q["name"], "Contract": q["contract"], "Symbol": q["symbol"],
        "Last": [ui.fmt_price(v, ui.is_bushel(cfg, c)) for v, c in zip(q["last"], q["commodity"])],
        "Change": [ui.fmt_change(v, ui.is_bushel(cfg, c)) for v, c in zip(q["change"], q["commodity"])],
        "% Chg": q["pct_change"].round(2),
        "High": [ui.fmt_price(v, ui.is_bushel(cfg, c)) for v, c in zip(q["high"], q["commodity"])],
        "Low": [ui.fmt_price(v, ui.is_bushel(cfg, c)) for v, c in zip(q["low"], q["commodity"])],
        "RSI": rsi_txt,
        "Unit": q["unit"],
    })
    if view == "List":  # narrow columns for a phone screen
        show = pd.DataFrame({"Contract": q["name"].str.replace(r" \(.*\)", "", regex=True) + " " + q["contract"],
                             "Last": show["Last"], "Chg": show["Change"], "%": show["% Chg"],
                             "RSI": q["rsi"].round(0)})
    chg_cols = [c for c in ("Change", "% Chg", "Chg", "%") if c in show]

    def rsi_color(v):
        s = str(v)
        try:
            n = float(s.split()[0])
        except (ValueError, IndexError):
            return ""
        if n >= ind["overbought"]:
            return "color: #cf222e"
        if n <= ind["oversold"]:
            return "color: #1a7f37"
        return ""

    styled = show.style.map(color_change, subset=chg_cols).map(rsi_color, subset=["RSI"]) \
        .format({"% Chg": "{:+.2f}%", "%": "{:+.1f}%", "RSI": lambda v: v if isinstance(v, str) else
                 ("—" if pd.isna(v) else f"{v:.0f}")}, na_rep="—")
    event = st.dataframe(styled, hide_index=True, height=38 + 35 * len(show), width="stretch",
                         on_select="rerun", selection_mode="single-row", key="board_table")
    st.caption("Click a row (or a card's **Details** button) to open that contract. "
               f"RSI ≥ {ind['overbought']} = overbought, ≤ {ind['oversold']} = oversold "
               f"({ind['rsi_period']}-day). Updated {pd.Timestamp.now():%b %d %I:%M %p}"
               + (f" · auto-refresh every {refresh // 60} min" if refresh else ""))
    sel = event.selection.rows if event and event.selection else []
    if sel:
        r = q.iloc[sel[0]]
        st.session_state["detail_commodity"] = r["commodity"]
        st.session_state["detail_symbol"] = r["symbol"]
        st.switch_page("pages/1_Contract_Detail.py")


board()
