"""Sign in to see your contracts, bids, alerts and settings."""
import time

import streamlit as st

from grainapp import auth, ui

cfg = ui.setup_page("Sign in", "🔑")
st.title("🔑 Sign in")

if auth.current_user(cfg):
    st.success(f"Signed in as {auth.current_user(cfg)['display_name']}.")
    st.page_link("views/marketing.py", label="Go to My Contracts", icon="🧾")
    st.stop()

m = auth.method(cfg)
if m == "ledger":
    st.caption("Use your FarmLedger username and password.")
elif m == "password":
    st.caption("Enter the app password.")

with st.form("login"):
    username = st.text_input("Username", disabled=m == "password")
    password = st.text_input("Password", type="password")
    go = st.form_submit_button("Sign in", type="primary")
if go:
    tries = st.session_state.get("login_fails", 0)
    if tries >= 5:
        time.sleep(min(30, 2 ** (tries - 4)))   # slow down guessing
    user, err = auth.check_password(cfg, username.strip(), password)
    if user:
        st.session_state["login_fails"] = 0
        auth.sign_in(user)   # sets the cookie and reloads into My Contracts
    else:
        st.session_state["login_fails"] = tries + 1
        time.sleep(1)
        st.error(err)
