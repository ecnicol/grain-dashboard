"""Shared Streamlit helpers: cached data access, sidebar, number formatting."""
from __future__ import annotations

import math

import pandas as pd
import streamlit as st

from . import market
from .config import load_config
from .contracts import Contract

FRACTIONS = {0: "", 1: "¼", 2: "½", 3: "¾"}


def setup_page(title: str, icon: str = "🌽"):
    st.set_page_config(page_title=title, page_icon=icon, layout="wide")
    cfg = get_cfg()
    _password_gate(cfg)
    with st.sidebar:
        st.caption(f"Data source: **{cfg.get('data_provider', 'yahoo')}**")
        if cfg.get("data_provider") == "demo":
            st.warning("DEMO mode: prices are made up.", icon="🧪")
        if st.button("🔄 Refresh prices", width="stretch"):
            st.cache_data.clear()
            st.rerun()
    return cfg


@st.cache_data(ttl=60)
def get_cfg() -> dict:
    return load_config()


@st.cache_data(ttl=120, show_spinner="Getting quotes…")
def get_quotes(_cfg: dict, contracts: tuple[Contract, ...], provider: str):
    return market.fetch_quotes(_cfg, list(contracts))


@st.cache_data(ttl=900, show_spinner="Loading price history…")
def get_history(_cfg: dict, contract: Contract, days: int, provider: str):
    return market.fetch_history(_cfg, contract, days)


def quotes(cfg, contracts):
    return get_quotes(cfg, tuple(contracts), cfg.get("data_provider", "yahoo"))


def history(cfg, contract, days=365):
    return get_history(cfg, contract, days, cfg.get("data_provider", "yahoo"))


def is_bushel(cfg, commodity: str) -> bool:
    return bool(cfg["commodities"].get(commodity, {}).get("bushel"))


def fmt_price(v, bushel: bool = False) -> str:
    """Grain prices shown the way the trade quotes them: 4.50¾."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    if bushel:
        cents = round(v * 100 * 4) / 4
        whole = math.floor(cents + 1e-9)
        frac = int(round((cents - whole) * 4)) % 4
        return f"{whole / 100:.2f}{FRACTIONS[frac]}"
    return f"{v:,.2f}" if abs(v) >= 10 else f"{v:,.4f}"


def fmt_change(v, bushel: bool = False) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    if bushel:
        cents = round(abs(v) * 100 * 4) / 4
        whole = math.floor(cents + 1e-9)
        frac = int(round((cents - whole) * 4)) % 4
        if cents == 0:
            return "unch"
        sign = "+" if v > 0 else "-"
        return f"{sign}{whole}{FRACTIONS[frac]}¢"
    return f"{v:+,.2f}"


def fmt_basis(v) -> str:
    """Basis in cents, e.g. -0.32 -> '32 under' """
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    c = round(v * 100, 2)
    if c == 0:
        return "flat"
    return f"{abs(c):g} {'over' if c > 0 else 'under'}"


def no_arrow() -> dict:
    """Hide the up/down arrow on informational st.metric deltas (newer Streamlit only)."""
    import inspect
    return {"delta_arrow": "off"} if "delta_arrow" in inspect.signature(st.metric).parameters else {}


def _password_gate(cfg):
    """If secrets.yaml has app_password, ask for it once per browser session."""
    pw = (cfg.get("secrets") or {}).get("app_password")
    if not pw or st.session_state.get("authed"):
        return
    st.title("🌽 Grain Dashboard")
    entered = st.text_input("Password", type="password")
    if entered:
        if entered == str(pw):
            st.session_state["authed"] = True
            st.rerun()
        st.error("Wrong password.")
    st.stop()


# Plotly toolbar with drawing tools (lines, freehand, boxes, eraser)
DRAW_CONFIG = {
    "displaylogo": False,
    "scrollZoom": True,
    "modeBarButtonsToAdd": ["drawline", "drawopenpath", "drawrect", "eraseshape"],
}


def draw_layout(fig, draw_mode: bool, key: str):
    """Shared chart look + drawing settings. uirevision keeps your zoom between refreshes."""
    fig.update_layout(
        dragmode="drawline" if draw_mode else "zoom",
        newshape=dict(line=dict(color="#e36209", width=2)),
        uirevision=key,
        hovermode="x unified",
        legend=dict(orientation="h"),
        margin=dict(l=10, r=10, t=30, b=10),
    )
    return fig
