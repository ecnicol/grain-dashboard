"""Grain Dashboard. Run with:  streamlit run Home.py

This file only decides which pages exist for this visitor: market pages for anyone,
"My farm" pages after signing in (see grainapp/auth.py). The pages are in views/."""
import streamlit as st

st.set_page_config(page_title="Grain Dashboard", page_icon="🌽", layout="wide")

from grainapp import auth, ui  # noqa: E402

cfg = ui.get_cfg()
user = auth.current_user(cfg)

markets = [
    st.Page("views/market_board.py", title="Market Board", icon="🌽", default=True),
    st.Page("views/contract_detail.py", title="Contract Detail", icon="📈"),
    st.Page("views/spreads.py", title="Spreads", icon="↔️"),
    st.Page("views/compare.py", title="Compare", icon="🔀"),
]
my_farm = [
    st.Page("views/marketing.py", title="My Contracts", icon="🧾"),
    st.Page("views/cash_bids.py", title="Cash Bids & Basis", icon="🏷️"),
    st.Page("views/alerts.py", title="Alerts", icon="🔔"),
    st.Page("views/settings.py", title="Settings", icon="⚙️"),
]
login = st.Page("views/login.py", title="Sign in", icon="🔑")

if user or auth.is_open(cfg):
    nav = {"Markets": markets, "My farm": my_farm}
else:
    nav = {"Markets": markets, "My farm": [login]}

pg = st.navigation(nav)
if user and st.session_state.pop("_after_login", False):
    st.switch_page("views/marketing.py")   # just signed in: open My Contracts
pg.run()
