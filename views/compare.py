"""Put two or more contracts on the same chart."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from grainapp import market, ui
from grainapp.contracts import continuous_contract

cfg = ui.setup_page("Compare", "🔀")
st.title("🔀 Compare")
coms = cfg["commodities"]

# Everything you can pick: every listed month of every commodity, plus your tiles
options = []
for k in coms:
    cc = continuous_contract(k, coms[k])
    options += ([cc] if cc else []) + market.curve_contracts(cfg, k)
for c in market.board_contracts(cfg):
    if c not in options:
        options.append(c)
by_code = {c.code: c for c in options}


def name(c):
    return f"{coms[c.commodity]['name']} {c.label}"


default = [c.code for c in market.board_contracts(cfg)[:2]]
a, b = st.columns([4, 1])
picked = a.multiselect("Contracts to compare (type to search)", list(by_code), default=default,
                       format_func=lambda s: name(by_code[s]), max_selections=8)
days = b.selectbox("Period", [90, 180, 365, 730, 1825, 3650], index=2,
                   format_func=lambda d: f"{d // 30} months" if d < 1000 else f"{d // 365} years")
if len(picked) < 2:
    st.info("Pick at least two contracts.")
    st.stop()

modes = ["% change from start", "Actual prices (own axis each)"]
if len(picked) == 2:
    modes += ["Spread (first − second)", "Ratio (first ÷ second)"]
c1, c2 = st.columns([3, 2])
mode = c1.radio("Show as", modes, horizontal=True)
mouse = c2.radio("Mouse", ["Zoom / pan", "Draw lines"], horizontal=True, label_visibility="collapsed")

# ---- load + align closes ------------------------------------------------------------
series, warnings = {}, set()
for s in picked:
    h, w = ui.history(cfg, by_code[s], max(days, 400))
    if w:
        warnings.add(w)
    series[s] = h.set_index(pd.to_datetime(h["date"]))["close"].astype(float)
for w in warnings:
    st.warning(w, icon="⚠️")
df = pd.DataFrame(series).sort_index()
df = df[df.index >= pd.Timestamp.today() - pd.Timedelta(days=days)].ffill().dropna(how="all")
if df.empty:
    st.error("No price history for these contracts.")
    st.stop()

fig = go.Figure()
palette = ["#0969da", "#e36209", "#1a7f37", "#cf222e", "#6f42c1", "#bf8700", "#1b7c83", "#24292f"]

if mode.startswith("%"):
    base = df.bfill().iloc[0]
    pct = (df / base - 1) * 100
    for i, s in enumerate(picked):
        fig.add_scatter(x=pct.index, y=pct[s], mode="lines", name=name(by_code[s]),
                        line=dict(color=palette[i % 8], width=2))
    fig.add_hline(y=0, line=dict(color="gray", width=1))
    fig.update_yaxes(title_text=f"% change since {df.index[0]:%b %d %Y}", ticksuffix="%")
    st.caption("Every line starts at 0% so you can compare how much each moved, regardless of units.")

elif mode.startswith("Actual"):
    n = len(picked)
    # left axis for the first, right-hand axes stacked for the rest
    right_space = 0.06 * max(n - 2, 0)
    for i, s in enumerate(picked):
        c = by_code[s]
        axis = "y" if i == 0 else f"y{i + 1}"
        fig.add_scatter(x=df.index, y=df[s], mode="lines", name=name(c), yaxis=axis,
                        line=dict(color=palette[i % 8], width=2))
        spec = dict(title=dict(text=f"{coms[c.commodity]['name']} ({coms[c.commodity].get('unit', '')})",
                               font=dict(color=palette[i % 8])),
                    tickfont=dict(color=palette[i % 8]), showgrid=i == 0)
        if i == 0:
            fig.update_layout(yaxis=spec)
        else:
            spec.update(overlaying="y", side="right", anchor="free",
                        position=1 - 0.06 * (i - 1) if i > 1 else 1.0)
            if i == 1:
                spec["anchor"] = "x"
                spec.pop("position")
            fig.update_layout(**{f"yaxis{i + 1}": spec})
    fig.update_layout(xaxis=dict(domain=[0, 1 - right_space]))
    st.caption("Each contract has its own price scale (matching colors).")

else:
    a_s, b_s = picked
    A, B = df[a_s], df[b_s]
    if mode.startswith("Spread"):
        y = A - B
        same_unit = coms[by_code[a_s].commodity].get("unit") == coms[by_code[b_s].commodity].get("unit")
        title = f"{name(by_code[a_s])} − {name(by_code[b_s])}"
        fig.add_scatter(x=y.index, y=y, mode="lines", name=title, line=dict(color=palette[0], width=2))
        fig.add_hline(y=0, line=dict(color="gray", width=1))
        fig.update_yaxes(title_text=coms[by_code[a_s].commodity].get("unit", "") if same_unit else "difference")
        if not same_unit:
            st.warning("These two are in different units, so the spread isn't very meaningful. "
                       "Try Ratio instead.")
        bu = same_unit and ui.is_bushel(cfg, by_code[a_s].commodity)
        st.caption(f"Now {ui.fmt_change(y.iloc[-1], bu)} · period high {ui.fmt_change(y.max(), bu)}, "
                   f"low {ui.fmt_change(y.min(), bu)}, average {ui.fmt_change(y.mean(), bu)}.")
    else:
        y = A / B
        title = f"{name(by_code[a_s])} ÷ {name(by_code[b_s])}"
        fig.add_scatter(x=y.index, y=y, mode="lines", name=title, line=dict(color=palette[0], width=2))
        fig.update_yaxes(title_text="ratio")
        st.caption(f"Now {y.iloc[-1]:.3f} · period high {y.max():.3f}, low {y.min():.3f}, average {y.mean():.3f}. "
                   "Example: new-crop soybeans ÷ corn is the classic acreage ratio (around 2.3–2.5 "
                   "is often called the break-even zone).")
    fig.add_hline(y=float(y.mean()), line=dict(color="gray", dash="dot", width=1),
                  annotation_text="period average")

ui.draw_layout(fig, mouse == "Draw lines", "compare-" + "-".join(picked))
fig.update_layout(height=560)
st.plotly_chart(fig, width="stretch", config=ui.DRAW_CONFIG)

# ---- summary table ---------------------------------------------------------------------
rets = df.pct_change().dropna()
summary = pd.DataFrame({
    "Contract": [name(by_code[s]) for s in picked],
    "Start": [df[s].dropna().iloc[0] for s in picked],
    "Now": [df[s].dropna().iloc[-1] for s in picked],
    "% change": [(df[s].dropna().iloc[-1] / df[s].dropna().iloc[0] - 1) * 100 for s in picked],
    "Period high": [df[s].max() for s in picked],
    "Period low": [df[s].min() for s in picked],
})
st.dataframe(summary.style.format({"Start": "{:,.4f}", "Now": "{:,.4f}", "% change": "{:+.1f}%",
                                   "Period high": "{:,.4f}", "Period low": "{:,.4f}"})
             .map(lambda v: "color:#1a7f37" if v > 0 else "color:#cf222e", subset=["% change"]),
             hide_index=True, width="stretch")
if len(picked) >= 2 and len(rets) > 10:
    with st.expander("How closely do these move together? (correlation of daily changes)"):
        corr = rets.corr().round(2)
        corr.index = corr.columns = [name(by_code[s]) for s in corr.columns]
        def shade(v):
            g = int(200 * max(v, 0)); r = int(200 * max(-v, 0))
            return f"background-color: rgba({r}, {g}, 80, 0.25)"
        st.dataframe(corr.style.map(shade).format("{:.2f}"), width="stretch")
        st.caption("1.0 = move in lockstep, 0 = unrelated, negative = tend to move opposite.")
