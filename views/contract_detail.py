"""Detail view for one futures contract: chart (with drawing tools, saved lines, RSI),
forward curve, your sales and local basis."""
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from grainapp import auth, cot, db, indicators, market, ui
from grainapp.contracts import continuous_contract, roll_dates

cfg = ui.setup_page("Contract Detail", "📈")
coms = cfg["commodities"]
ind = indicators.settings(cfg)

# ---- pick commodity ---------------------------------------------------------------
keys = list(coms)
default_c = st.session_state.get("detail_commodity", keys[0])
c1, c2, c3 = st.columns([2, 3, 1])
commodity = c1.selectbox("Commodity", keys, index=keys.index(default_c) if default_c in keys else 0,
                         format_func=lambda k: coms[k]["name"])
bu = ui.is_bushel(cfg, commodity)
unit = coms[commodity].get("unit", "")

curve = market.curve_contracts(cfg, commodity)
for c in market.board_contracts(cfg):  # include pinned tiles further out than the curve
    if c.commodity == commodity and c not in curve:
        curve.append(c)
curve.sort(key=lambda c: c.sort_key)
cont = continuous_contract(commodity, coms[commodity])
if cont is not None:
    curve.insert(0, cont)   # rolling front-month history, first in the list
q, warn = ui.quotes(cfg, curve)
price_of = dict(zip(q["symbol"], q["last"]))

# ---- pick contract: dropdown shows each month's spread vs the selected one ---------
wanted = st.session_state.get("detail_symbol")
current = st.session_state.get("detail_contract")
if current not in curve:
    current = next((c for c in curve if c.code == wanted), next((c for c in curve if not c.continuous), curve[0]))
    st.session_state["detail_contract"] = current


def month_label(c):
    base = st.session_state.get("detail_contract", current)
    if c.continuous:
        return f"Spot (continuous front month)  ·  {ui.fmt_price(price_of.get(c.code), bu)}" + \
            ("  ·  selected" if c == base else "")
    if c == base:
        return f"{c.label} ({c.code})  ·  {ui.fmt_price(price_of.get(c.code), bu)}  ·  selected"
    a, b = price_of.get(c.code), price_of.get(base.code)
    if a is None or b is None or pd.isna(a) or pd.isna(b) or base.continuous:
        return f"{c.label} ({c.code})" + (f"  ·  {ui.fmt_price(a, bu)}" if a is not None and not pd.isna(a) else "")
    return f"{c.label} ({c.code})  ·  {ui.fmt_price(a, bu)}  ·  {ui.fmt_change(a - b, bu)} vs {base.label}"


contract = c2.selectbox("Contract month  (spread shown vs. the selected month)", curve,
                        format_func=month_label, key="detail_contract")
days = c3.selectbox("History", [90, 180, 365, 730, 1825, 3650], index=2,
                    format_func=lambda d: f"{d // 30} months" if d < 1000 else f"{d // 365} years")
st.session_state["detail_commodity"], st.session_state["detail_symbol"] = commodity, contract.code

st.title(f"{coms[commodity]['name']} — {contract.label}")
if warn:
    st.warning(warn, icon="⚠️")

row = q[q["symbol"] == contract.code]
hist, hwarn = ui.history(cfg, contract, max(days, 400) + (60 if days > 400 else 0))
if hwarn and not warn:
    st.info(hwarn)
hist = hist.copy()
hist["rsi"] = indicators.rsi(hist["close"], ind["rsi_period"])
rsi_now = hist["rsi"].iloc[-1] if len(hist) else None

if not row.empty:
    r = row.iloc[0]
    m = st.columns(6)
    m[0].metric("Last", ui.fmt_price(r["last"], bu), ui.fmt_change(r["change"], bu))
    m[1].metric("Open", ui.fmt_price(r["open"], bu))
    m[2].metric("High", ui.fmt_price(r["high"], bu))
    m[3].metric("Low", ui.fmt_price(r["low"], bu))
    m[4].metric("Volume", f"{r['volume']:,.0f}" if pd.notna(r["volume"]) else "—")
    label, color = indicators.rsi_status(rsi_now, cfg)
    m[5].markdown(f"<div style='font-size:0.875rem'>Momentum</div>", unsafe_allow_html=True)
    m[5].markdown(f"### :{color}[{label.replace(' · ', '<br>')}]", unsafe_allow_html=True)

private = auth.allowed(cfg)   # your sales, alerts and saved lines show only after signing in
if private:
    sales = db.load_sales()
    my_sales = sales[sales["futures_symbol"] == contract.code] if not sales.empty else sales
    alerts = db.load_alerts()
    my_alerts = alerts[(alerts["symbol"] == contract.code) & (alerts["active"] == 1)] if not alerts.empty else alerts
    lines = db.load_lines(contract.code)
    tab_chart, tab_lines, tab_curve, tab_cot, tab_mine = st.tabs(
        ["📈 Price chart", "📏 Saved lines", "📊 Forward curve", "🏦 Fund positions", "🧾 My contracts & basis"])
else:
    my_sales = my_alerts = lines = pd.DataFrame()
    tab_chart, tab_curve, tab_cot = st.tabs(["📈 Price chart", "📊 Forward curve", "🏦 Fund positions"])
    tab_lines = tab_mine = None

# ============================================================== chart
with tab_chart:
    o = st.columns([2, 2, 1, 1, 1, 1])
    style = o[0].radio("Style", ["Candles", "Line"], horizontal=True, label_visibility="collapsed")
    mouse = o[1].radio("Mouse", ["Zoom / pan", "Draw lines"], horizontal=True, label_visibility="collapsed")
    ma20 = o[2].checkbox("20-day", True)
    ma50 = o[3].checkbox("50-day")
    show_rsi = o[4].checkbox("RSI", True)
    show_sales = o[5].checkbox("My sales", True) if private and not contract.continuous else False

    h = hist[hist["date"] >= (pd.Timestamp.today() - pd.Timedelta(days=days)).date()]
    fig = make_subplots(rows=2 if show_rsi else 1, cols=1, shared_xaxes=True, vertical_spacing=0.03,
                        row_heights=[0.75, 0.25] if show_rsi else [1])
    if style == "Candles":
        fig.add_candlestick(x=h["date"], open=h["open"], high=h["high"], low=h["low"],
                            close=h["close"], name=contract.label, row=1, col=1)
    else:
        fig.add_scatter(x=h["date"], y=h["close"], mode="lines", name=contract.label, row=1, col=1)
    for on, n in ((ma20, 20), (ma50, 50)):
        if on:
            ma = hist.set_index("date")["close"].rolling(n).mean().reindex(h["date"])
            fig.add_scatter(x=h["date"], y=ma.values, mode="lines", name=f"{n}-day avg",
                            line=dict(width=1.5), row=1, col=1)
    if show_sales and not my_sales.empty:
        s = my_sales.dropna(subset=["futures_price"])
        fig.add_scatter(x=s["sale_date"], y=s["futures_price"], mode="markers", name="My sales",
                        marker=dict(size=(s["bushels"].fillna(5000) / 2500).clip(8, 28),
                                    symbol="diamond", line=dict(width=1, color="black")),
                        text=[f"{b:,.0f} bu · {t} · {by}" for b, t, by in
                              zip(s["bushels"].fillna(0), s["contract_type"], s["buyer"])],
                        hovertemplate="%{x}<br>%{y}<br>%{text}<extra></extra>", row=1, col=1)
    for _, a in my_alerts.iterrows():
        fig.add_hline(y=a["target"], line_dash="dot", row=1, col=1,
                      annotation_text=f"🔔 {a['name']}")
    # saved lines
    last_day = h["date"].max() if not h.empty else date.today()
    for _, ln in lines.iterrows():
        color = ln["color"] or "#e36209"
        if ln["kind"] == "level":
            fig.add_hline(y=ln["y0"], line=dict(color=color, width=1.5, dash="dash"), row=1, col=1,
                          annotation_text=ln["label"] or "", annotation_position="top left")
        else:
            x0, x1 = pd.Timestamp(ln["x0"]), pd.Timestamp(ln["x1"])
            y0, y1 = float(ln["y0"]), float(ln["y1"])
            xe, ye = x1, y1
            if ln["extend"] and x1 != x0:  # extend the trend to today
                slope = (y1 - y0) / (x1 - x0).days
                xe = pd.Timestamp(last_day)
                ye = y0 + slope * (xe - x0).days
            fig.add_scatter(x=[x0, xe], y=[y0, ye], mode="lines", name=ln["label"] or "trend",
                            line=dict(color=color, width=2), row=1, col=1)
    if show_rsi:
        fig.add_scatter(x=h["date"], y=hist.set_index("date")["rsi"].reindex(h["date"]).values,
                        mode="lines", name="RSI", line=dict(color="#6f42c1", width=1.5), row=2, col=1)
        for lvl, clr in ((ind["overbought"], "#cf222e"), (ind["oversold"], "#1a7f37")):
            fig.add_hline(y=lvl, line=dict(color=clr, dash="dot", width=1), row=2, col=1)
        fig.update_yaxes(range=[0, 100], title_text="RSI", row=2, col=1)
    if contract.continuous and not h.empty:
        rolls = roll_dates(commodity, coms[commodity], [d for d in pd.bdate_range(h["date"].min(), h["date"].max()).date])
        for d, nxt in rolls:
            fig.add_vline(x=pd.Timestamp(d), line=dict(color="#8c959f", width=1, dash="dot"), row="all", col=1)
            fig.add_annotation(x=pd.Timestamp(d), y=1, yref="y domain", text=f"→ {nxt.label[:3]}",
                               showarrow=False, font=dict(size=10, color="#8c959f"), yanchor="bottom")
    fig.update_yaxes(title_text=unit, row=1, col=1)
    fig.update_xaxes(rangeslider_visible=False)
    ui.draw_layout(fig, mouse == "Draw lines", contract.code)
    fig.update_layout(height=640 if show_rsi else 520)
    st.plotly_chart(fig, width="stretch", config=ui.DRAW_CONFIG, key=f"chart_{contract.code}")
    if contract.continuous:
        st.caption("Spot (continuous) strings each front month together, rolling to the next month as one expires "
                   "(dotted lines, approximate). A jump on a roll day is the spread between the two months, "
                   "not a real market move.")
    st.caption("✏️ **Draw lines** mode: click-drag to draw. The toolbar (top-right of the chart) also has "
               "freehand, box and eraser tools. Drawings made this way are temporary. To keep a line, add it on "
               "the **Saved lines** tab.")
    if not h.empty:
        hi, lo = h["high"].max(), h["low"].min()
        last = h["close"].iloc[-1]
        st.caption(f"Range over period: {ui.fmt_price(lo, bu)} – {ui.fmt_price(hi, bu)} {unit}. "
                   f"Current price is at {((last - lo) / (hi - lo) * 100 if hi > lo else 0):.0f}% of that range.")

# ============================================================== saved lines
if tab_lines is not None:
    with tab_lines:
        st.caption(f"Lines saved here always show on the {contract.label} chart.")
        h = hist[hist["date"] >= (pd.Timestamp.today() - pd.Timedelta(days=days)).date()]
        if not h.empty:
            qa, qb, qc = st.columns(3)
            if qa.button(f"➕ Resistance at period high ({ui.fmt_price(h['high'].max(), bu)})", width="stretch"):
                db.add_line(symbol=contract.code, kind="level", label="Resistance", y0=float(h["high"].max()),
                            color="#cf222e")
                st.rerun()
            if qb.button(f"➕ Support at period low ({ui.fmt_price(h['low'].min(), bu)})", width="stretch"):
                db.add_line(symbol=contract.code, kind="level", label="Support", y0=float(h["low"].min()),
                            color="#1a7f37")
                st.rerun()
            if qc.button(f"➕ Level at today's price ({ui.fmt_price(h['close'].iloc[-1], bu)})", width="stretch"):
                db.add_line(symbol=contract.code, kind="level", label="Level", y0=float(h["close"].iloc[-1]),
                            color="#0969da")
                st.rerun()

        kind = st.radio("Add", ["Horizontal level (support / resistance / target)", "Trend line (two points)"],
                        horizontal=True)
        with st.form("add_line", clear_on_submit=True):
            colors = {"Orange": "#e36209", "Red": "#cf222e", "Green": "#1a7f37", "Blue": "#0969da",
                      "Purple": "#6f42c1", "Black": "#24292f"}
            a, b = st.columns(2)
            label = a.text_input("Label", placeholder="e.g. Resistance, Sell target, Uptrend")
            color = b.selectbox("Color", list(colors))
            if kind.startswith("Horizontal"):
                y0 = st.number_input(f"Price ({unit})", value=float(h["close"].iloc[-1]) if not h.empty else 0.0,
                                     step=0.0025 if bu else 0.01, format="%.4f")
            else:
                st.caption("Pick two points the line passes through (e.g. two swing lows for an uptrend).")
                d1, p1, d2, p2 = st.columns(4)
                lows = h.nsmallest(1, "low") if not h.empty else None
                x0 = d1.date_input("Point 1 date", value=lows["date"].iloc[0] if lows is not None else date.today())
                y0 = p1.number_input("Point 1 price", value=float(lows["low"].iloc[0]) if lows is not None else 0.0,
                                     step=0.0025, format="%.4f")
                x1 = d2.date_input("Point 2 date", value=h["date"].iloc[-1] if not h.empty else date.today())
                y1 = p2.number_input("Point 2 price", value=float(h["low"].iloc[-1]) if not h.empty else 0.0,
                                     step=0.0025, format="%.4f")
                extend = st.checkbox("Extend line to today", True)
            if st.form_submit_button("Save line", type="primary"):
                if kind.startswith("Horizontal"):
                    db.add_line(symbol=contract.code, kind="level", label=label, y0=y0, color=colors[color])
                else:
                    db.add_line(symbol=contract.code, kind="trend", label=label, x0=str(x0), y0=y0,
                                x1=str(x1), y1=y1, extend=int(extend), color=colors[color])
                st.rerun()

        if not lines.empty:
            st.subheader("Lines on this chart")
            show = lines[["id", "kind", "label", "y0", "x0", "x1", "y1"]].copy()
            show.insert(0, "Delete", False)
            ed = st.data_editor(show, hide_index=True, width="stretch", disabled=["id", "kind"],
                                column_config={"y0": st.column_config.NumberColumn("Price / point 1", format="%.4f"),
                                               "y1": st.column_config.NumberColumn("Point 2", format="%.4f"),
                                               "x0": "Date 1", "x1": "Date 2"}, key="lines_editor")
            if st.button("💾 Save line changes"):
                for _, r in ed.iterrows():
                    if r["Delete"]:
                        db.execute("DELETE FROM chart_lines WHERE id=?", (int(r["id"]),))
                    else:
                        db.execute("UPDATE chart_lines SET label=?, y0=?, x0=?, x1=?, y1=? WHERE id=?",
                                   (r["label"], r["y0"], r["x0"], r["x1"], r["y1"], int(r["id"])))
                st.rerun()

# ============================================================== fund positions
with tab_cot:
    code = coms[commodity].get("cftc")
    h = cot.history(code) if code else pd.DataFrame()
    if h.empty:
        st.info("No CFTC fund-position data yet for this market. It loads weekly (released Fridays)."
                if code else "The CFTC doesn't report this market.")
    else:
        s_ = cot.summary(code)
        a1, a2, a3 = st.columns(3)
        a1.metric("Funds net position", f"{s_['net']:,.0f}", f"{s_['change']:+,.0f} this week")
        a2.metric("Long / short", f"{s_['long']:,.0f} / {s_['short']:,.0f}")
        a3.metric("Rank vs 3 years", f"{s_['percentile']:.0f}%" if s_["percentile"] is not None else "—",
                  help="0% = the most short the funds have been in 3 years, 100% = the most long.")
        hh = h[h["date"] >= pd.Timestamp.today() - pd.Timedelta(days=365 * 3)]
        figc = make_subplots(specs=[[{"secondary_y": True}]])
        figc.add_bar(x=hh["date"], y=hh["net"], name="Funds net (contracts)",
                     marker_color=["#1a7f37" if v >= 0 else "#cf222e" for v in hh["net"]], opacity=0.6)
        ph = hist[pd.to_datetime(hist["date"]) >= hh["date"].min()]
        figc.add_scatter(x=ph["date"], y=ph["close"], name=f"{contract.label} price", mode="lines",
                         line=dict(color="#0969da"), secondary_y=True)
        figc.update_layout(height=430, margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h"))
        figc.update_yaxes(title_text="Net contracts", secondary_y=False)
        figc.update_yaxes(title_text=unit, secondary_y=True)
        st.plotly_chart(figc, width="stretch")
        st.caption(f"Managed Money (hedge funds, CTAs) in the CFTC Disaggregated Futures-Only report, "
                   f"positions as of Tuesday {s_['date']:%b %d}. When funds are near their most long or "
                   "short of recent years, the market can move sharply if they unwind.")

# ============================================================== curve
with tab_curve:
    cq = q[~q["symbol"].str.endswith("=F")].dropna(subset=["last"]).sort_values("sort")
    base_px = price_of.get(contract.code)
    fig2 = go.Figure(go.Scatter(x=cq["contract"], y=cq["last"], mode="lines+markers+text",
                                text=[ui.fmt_price(v, bu) for v in cq["last"]], textposition="top center"))
    fig2.add_scatter(x=[contract.label], y=[base_px], mode="markers", marker=dict(size=14, color="#e36209"),
                     name="selected")
    fig2.update_layout(height=380, yaxis_title=unit, margin=dict(l=10, r=10, t=30, b=10), showlegend=False)
    st.plotly_chart(fig2, width="stretch")
    st.dataframe(pd.DataFrame({
        "Contract": cq["contract"], "Symbol": cq["symbol"],
        "Last": [ui.fmt_price(v, bu) for v in cq["last"]],
        "Change": [ui.fmt_change(v, bu) for v in cq["change"]],
        f"Spread vs {contract.label}": [ui.fmt_change(v - base_px, bu) if base_px is not None else "—"
                                        for v in cq["last"]],
    }), hide_index=True, width="stretch")
    st.caption("Upward-sloping curve (carry) = market is paying you to store; "
               "downward (inverse) = market wants grain now.")

# ============================================================== mine
if tab_mine is not None:
    with tab_mine:
        st.subheader(f"My contracts tied to {contract.label}")
        if my_sales.empty:
            st.info("None yet. Add them on the **Marketing** page.")
        else:
            last = row.iloc[0]["last"] if not row.empty else None
            t = my_sales[["sale_date", "buyer", "contract_type", "bushels", "futures_price",
                          "basis", "cash_price", "delivery_start", "notes"]].copy()
            if last is not None:
                t["vs today's futures"] = (t["futures_price"] - last).round(4)
            st.dataframe(t, hide_index=True, width="stretch")
            st.caption(f"{my_sales['bushels'].sum():,.0f} bu tied to this futures month.")

        if bu:
            st.subheader("Local basis against this month")
            bids = db.load_cash_bids()
            b = bids[bids["futures_symbol"] == contract.code] if not bids.empty else bids
            if b.empty:
                st.info("No cash bids recorded against this month yet (see **Cash Bids & Basis**).")
            else:
                st.dataframe(b[["bid_date", "location", "delivery", "cash_price", "basis"]],
                             hide_index=True, width="stretch")

