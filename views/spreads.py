"""Calendar spreads: one month vs another, this year next to past years."""
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from grainapp import ui
from grainapp.contracts import CODE_TO_NUM, MONTH_NAMES, make_contract

cfg = ui.setup_page("Spreads", "↔️")
st.title("↔️ Spreads")
coms = {k: v for k, v in cfg["commodities"].items() if not v.get("ticker") and v.get("months")}

QUICK = {
    "corn": [("Z", "H", "Dec / Mar"), ("H", "K", "Mar / May"), ("K", "N", "May / Jul"), ("N", "Z", "Jul / Dec (old / new crop)")],
    "soybeans": [("X", "F", "Nov / Jan"), ("F", "H", "Jan / Mar"), ("H", "K", "Mar / May"), ("N", "X", "Jul / Nov (old / new crop)")],
    "wheat_srw": [("N", "U", "Jul / Sep"), ("U", "Z", "Sep / Dec"), ("Z", "H", "Dec / Mar")],
    "wheat_hrw": [("N", "U", "Jul / Sep"), ("U", "Z", "Sep / Dec"), ("Z", "H", "Dec / Mar")],
}
mname = lambda c: MONTH_NAMES[CODE_TO_NUM[c] - 1]

a, b, c, d = st.columns([2, 2, 2, 1])
commodity = a.selectbox("Commodity", list(coms), format_func=lambda k: coms[k]["name"])
spec = coms[commodity]
quick = QUICK.get(commodity, [])
pick = b.selectbox("Spread", [q[2] for q in quick] + ["Choose months…"])
if pick == "Choose months…" or not quick:
    m1 = c.selectbox("Near month", spec["months"], format_func=mname)
    m2 = d.selectbox("Far month", spec["months"], index=min(1, len(spec["months"]) - 1), format_func=mname)
else:
    m1, m2, _ = next(q for q in quick if q[2] == pick)
    c.write("")
years_back = d.number_input("Past years", 0, 8, 4)
bu = ui.is_bushel(cfg, commodity)
unit = spec.get("unit", "")


def pair(year: int):
    """Near month in `year`, far month = next time m2 comes after it."""
    near = make_contract(commodity, spec, m1, year)
    far_year = year if CODE_TO_NUM[m2] > CODE_TO_NUM[m1] else year + 1
    return near, make_contract(commodity, spec, m2, far_year)


# the current pair = the first one whose near month hasn't expired
today = date.today()
start_year = today.year if (today.year, today.month) <= (today.year, CODE_TO_NUM[m1]) else today.year + 1
if (today.year, today.month) == (today.year, CODE_TO_NUM[m1]) and today.day > 14:
    start_year = today.year + 1

series, notes = [], []
provider = cfg.get("data_provider", "yahoo")
for k in range(0, years_back + 1):
    near, far = pair(start_year - k)
    hn, wn = ui.history(cfg, near, 800)
    hf, wf = ui.history(cfg, far, 800)
    if provider != "demo" and any(w and "DEMO" in w for w in (wn, wf)):
        notes.append(f"{near.label}/{far.label}: no price history available")
        continue
    j = pd.merge(hn[["date", "close"]], hf[["date", "close"]], on="date", suffixes=("_n", "_f")).dropna()
    if j.empty:
        notes.append(f"{near.label}/{far.label}: no overlapping prices")
        continue
    j["spread"] = j["close_f"] - j["close_n"]          # far minus near: positive = carry
    # line each year up on this year's calendar so the seasons overlay
    j["plot_date"] = pd.to_datetime(j["date"]) + pd.DateOffset(years=k)
    end = pd.Timestamp(near.year, near.month_num, 15) + pd.DateOffset(years=k)
    j = j[(j["plot_date"] <= end) & (j["plot_date"] >= end - pd.DateOffset(months=14))]
    if j.empty:
        notes.append(f"{near.label}/{far.label}: no prices in its season")
        continue
    series.append({"label": f"{near.label} / {far.label}", "k": k, "df": j, "near": near, "far": far})

if not series:
    st.warning("No price history for this spread yet. " + " · ".join(notes))
    st.stop()

cur = series[0] if series[0]["k"] == 0 else None
fig = go.Figure()
for s in reversed(series):
    is_cur = s["k"] == 0
    y = s["df"]["spread"] * (100 if bu else 1)
    fig.add_scatter(x=s["df"]["plot_date"], y=y, mode="lines", name=s["label"],
                    line=dict(width=3 if is_cur else 1.4, color="#e36209" if is_cur else None),
                    opacity=1 if is_cur else 0.55,
                    customdata=s["df"]["date"].astype(str),
                    hovertemplate="%{customdata}: %{y:.2f}<extra>" + s["label"] + "</extra>")
fig.add_hline(y=0, line=dict(color="gray", width=1))
fig.update_layout(height=520, yaxis_title=("¢/bu" if bu else unit) + "  (far − near; above 0 = carry)",
                  xaxis_title="Season (past years shifted onto this year's calendar)",
                  legend=dict(orientation="h"), margin=dict(l=10, r=10, t=30, b=10))
ui.draw_layout(fig, False, f"spread-{commodity}-{m1}{m2}")
st.plotly_chart(fig, width="stretch", config=ui.DRAW_CONFIG)

# ---- table: each year at this same point in the season, and at the end
rows = []
for s in series:
    df = s["df"]
    same_day = df[df["plot_date"] <= pd.Timestamp(today)]
    at_now = same_day["spread"].iloc[-1] if not same_day.empty else None
    rows.append({"Spread": s["label"],
                 "Today's point in season": at_now,
                 "At near-month expiry": df["spread"].iloc[-1] if s["k"] > 0 else None,
                 "Widest carry": df["spread"].max(), "Most inverted": df["spread"].min()})
tbl = pd.DataFrame(rows)
fmt = (lambda v: "—" if v is None or pd.isna(v) else ui.fmt_change(v, True)) if bu else \
      (lambda v: "—" if v is None or pd.isna(v) else f"{v:+,.2f}")
st.dataframe(tbl.assign(**{c: tbl[c].map(fmt) for c in tbl.columns if c != "Spread"}),
             hide_index=True, width="stretch")

# ---- % of full carry (your storage + interest)
if cur is not None and bu:
    stc = cfg.get("storage", {}) or {}
    cents_mo = float(stc.get("cents_per_bu_month", 3.0))
    rate = float(stc.get("interest_pct", 7.5))
    near, far = cur["near"], cur["far"]
    months = (far.year - near.year) * 12 + far.month_num - near.month_num
    last = cur["df"].iloc[-1]
    full = cents_mo * months + float(last["close_n"]) * 100 * rate / 100 * months / 12
    spread_c = float(last["spread"]) * 100
    pct = spread_c / full * 100 if full else None
    c1, c2, c3 = st.columns(3)
    c1.metric(f"{cur['label']} now", ui.fmt_change(float(last["spread"]), True))
    c2.metric(f"Your full carry ({months} mo)", f"{full:.1f}¢",
              help=f"{cents_mo:g}¢/bu/month storage + {rate:g}% interest on {ui.fmt_price(float(last['close_n']), True)}. "
                   "Change these under Settings → Storage costs.")
    c3.metric("% of full carry", f"{pct:.0f}%" if pct is not None else "—")
    st.caption("Near 100% (or more): the market is paying you to store and sell the far month. "
               "Low or negative (an inverse): the market wants grain now.")
if notes:
    st.caption("Skipped: " + " · ".join(notes) + ". Yahoo's history for expired contracts is patchy; "
               "the app keeps its own copy from now on, so past years fill in over time.")
