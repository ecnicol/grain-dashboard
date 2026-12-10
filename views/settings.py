"""Settings: everything that used to need editing config.yaml / secrets.yaml."""
import copy
import secrets as pysecrets

import pandas as pd
import streamlit as st

from grainapp import auth, ui
from grainapp.config import load_config, save_config, save_secrets

cfg = ui.setup_page("Settings", "⚙️")
auth.require(cfg)
st.title("⚙️ Settings")

raw = load_config()                      # fresh, not cached
sec = copy.deepcopy(raw.get("secrets") or {})
grain_keys = [k for k, v in raw["commodities"].items() if v.get("bushel")]


def done(msg="Saved."):
    st.cache_data.clear()
    st.session_state["settings_msg"] = msg
    st.rerun()


if "settings_msg" in st.session_state:
    st.success(st.session_state.pop("settings_msg"))

t_loc, t_data, t_alert, t_store, t_sign, t_conn = st.tabs(
    ["🚚 Delivery points", "⏱️ Data & schedule", "🔔 Notifications & RSI", "🌾 Storage costs",
     "🔑 Sign-in", "🔌 Connections"])

# ------------------------------------------------------------------ delivery points
with t_loc:
    st.caption("Where you deliver. **Freight** is your trucking cost per bushel, used to rank bids by what "
               "you net at the farm. **Match words** are how the bid reader recognizes a text or picture "
               "from that place (separate with commas).")
    locs = pd.DataFrame([{
        "Name": l.get("name", ""),
        "Freight ($/bu)": float(l.get("freight_per_bu") or 0),
        "Miles": l.get("miles"),
        "Crops": ", ".join(l.get("crops", [])),
        "Match words": ", ".join(l.get("match", [])),
        "Bids come as": l.get("bid_format", "text"),
    } for l in raw.get("locations", [])])
    ed = st.data_editor(locs, num_rows="dynamic", hide_index=True, width="stretch", key="loc_ed",
                        column_config={
                            "Freight ($/bu)": st.column_config.NumberColumn(format="%.3f", min_value=0, step=0.005),
                            "Miles": st.column_config.NumberColumn(format="%d"),
                            "Bids come as": st.column_config.SelectboxColumn(options=["text", "picture", "website"]),
                            "Crops": st.column_config.TextColumn(help=f"Any of: {', '.join(grain_keys)}"),
                        })
    if st.button("💾 Save delivery points", type="primary"):
        out = []
        for _, r in ed.dropna(subset=["Name"]).iterrows():
            if not str(r["Name"]).strip():
                continue
            out.append({
                "name": str(r["Name"]).strip(),
                "match": [w.strip().lower() for w in str(r["Match words"] or "").split(",") if w.strip()],
                "crops": [w.strip() for w in str(r["Crops"] or "").split(",") if w.strip() in grain_keys],
                "bid_format": r["Bids come as"] or "text",
                "freight_per_bu": float(r["Freight ($/bu)"] or 0),
                **({"miles": int(r["Miles"])} if pd.notna(r["Miles"]) else {}),
            })
        raw["locations"] = out
        save_config(raw)
        done(f"Saved {len(out)} delivery points.")

# ------------------------------------------------------------------ data + schedule
with t_data:
    sch = raw.get("schedule", {}) or {}
    with st.form("data_form"):
        a, b = st.columns(2)
        provider = a.selectbox("Price source", ["yahoo", "barchart", "demo"],
                               index=["yahoo", "barchart", "demo"].index(raw.get("data_provider", "yahoo")),
                               help="Yahoo: free, ~10-15 min delayed. Barchart needs a key (Connections). "
                                    "Demo: made-up prices for testing.")
        refresh = b.number_input("Market Board refreshes every (minutes, 0 = off)", 0, 60,
                                 int((raw.get("auto_refresh_seconds") or 0) / 60))
        st.markdown("**Background updates** (saves prices, checks alerts, reads bid texts)")
        c, d, e = st.columns(3)
        every = c.number_input("Every (minutes)", 5, 120, int(sch.get("every_minutes", 15)))
        start = d.text_input("From (24h)", sch.get("start", "08:00"))
        end = e.text_input("Until (24h)", sch.get("end", "15:30"))
        dayn = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        days = st.multiselect("Days", dayn, [dayn[i] for i in sch.get("days", [0, 1, 2, 3, 4])])
        hist = st.text_input("Daily price-history refresh at (24h)", sch.get("history_at", "17:00"))
        n = st.number_input("Contract months listed per commodity", 3, 16, int(raw.get("contracts_to_show", 8)))
        if st.form_submit_button("💾 Save", type="primary"):
            raw["data_provider"] = provider
            raw["auto_refresh_seconds"] = int(refresh) * 60
            raw["contracts_to_show"] = int(n)
            raw["schedule"] = {"every_minutes": int(every), "days": [dayn.index(x) for x in days],
                               "start": start.strip(), "end": end.strip(), "history_at": hist.strip()}
            save_config(raw)
            done()

# ------------------------------------------------------------------ notifications + indicators
with t_alert:
    ind = raw.get("indicators", {}) or {}
    noti = raw.get("notifications", {}) or {}
    with st.form("alert_form"):
        st.markdown("**Phone push (ntfy app)**")
        a, b = st.columns([1, 3])
        ntfy_on = a.toggle("On", bool(noti.get("ntfy_enabled")), key="ntfy_on")
        topic = b.text_input("ntfy topic", (sec.get("ntfy") or {}).get("topic", ""),
                             help="Subscribe to the same topic name in the ntfy app on your phone.")
        st.markdown("**Email**")
        c, d = st.columns([1, 3])
        email_on = c.toggle("On", bool(noti.get("email_enabled")), key="email_on")
        em = sec.get("email") or {}
        to = d.text_input("Send alerts to", em.get("to", ""))
        e1, e2 = st.columns(2)
        user = e1.text_input("From address (Gmail)", em.get("username", ""))
        pw = e2.text_input("Gmail app password", type="password", placeholder="(unchanged)" if em.get("password") else "")
        st.markdown("**Overbought / oversold (RSI)**")
        f1, f2, f3 = st.columns(3)
        period = f1.number_input("RSI days", 5, 50, int(ind.get("rsi_period", 14)))
        ob = f2.number_input("Overbought at", 50, 95, int(ind.get("overbought", 70)))
        os_ = f3.number_input("Oversold at", 5, 50, int(ind.get("oversold", 30)))
        if st.form_submit_button("💾 Save", type="primary"):
            raw["notifications"] = {"ntfy_enabled": ntfy_on, "email_enabled": email_on}
            raw["indicators"] = {"rsi_period": int(period), "overbought": int(ob), "oversold": int(os_)}
            save_config(raw)
            sec.setdefault("ntfy", {})["topic"] = topic.strip()
            sec["ntfy"].setdefault("server", "https://ntfy.sh")
            em.update({"to": to.strip(), "username": user.strip(),
                       "smtp_server": em.get("smtp_server", "smtp.gmail.com"), "smtp_port": em.get("smtp_port", 587)})
            if pw:
                em["password"] = pw
            sec["email"] = em
            save_secrets(sec)
            done()
    if st.button("Send a test notification"):
        from grainapp import alerts
        st.write(alerts.notify(load_config(), "Grain dashboard test", "If you see this, alerts work."))

# ------------------------------------------------------------------ storage costs
with t_store:
    stc = raw.get("storage", {}) or {}
    st.caption("Used on the Spreads page to show how much of your cost of storing grain the market is paying "
               "(\"% of full carry\").")
    with st.form("storage_form"):
        a, b = st.columns(2)
        cents = a.number_input("Storage cost (¢ per bushel per month)", 0.0, 20.0,
                               float(stc.get("cents_per_bu_month", 3.0)), 0.25)
        rate = b.number_input("Interest rate (% per year)", 0.0, 20.0, float(stc.get("interest_pct", 7.5)), 0.25)
        if st.form_submit_button("💾 Save", type="primary"):
            raw["storage"] = {"cents_per_bu_month": float(cents), "interest_pct": float(rate)}
            save_config(raw)
            done()

# ------------------------------------------------------------------ sign-in
with t_sign:
    m = auth.method(load_config())
    st.markdown({"ledger": "Sign-in uses your **FarmLedger** usernames and passwords.",
                 "password": "Sign-in uses the **app password** below.",
                 "open": "**No sign-in is set up.** Anyone who can open the site can see your contracts."}[m])
    st.caption("To use FarmLedger logins, fill in the FarmLedger connection under **Connections**. "
               "The app password is a backup that also works if FarmLedger is down.")
    with st.form("pw_form"):
        newpw = st.text_input("App password", type="password",
                              placeholder="(set; leave blank to keep)" if sec.get("app_password") else "")
        clear = st.checkbox("Remove the app password")
        if st.form_submit_button("💾 Save", type="primary"):
            if clear:
                sec.pop("app_password", None)
            elif newpw:
                if len(newpw) < 8:
                    st.error("Use at least 8 characters.")
                    st.stop()
                sec["app_password"] = newpw
            save_secrets(sec)
            done()
    if st.button("Sign out on every device"):
        auth.rotate_key()
        auth.sign_out()

# ------------------------------------------------------------------ connections
with t_conn:
    led = sec.get("ledger") or {}
    br = sec.get("bid_receiver") or {}
    st.markdown("**FarmLedger** (sign-in and contract sync)")
    st.caption("In FarmLedger: Settings → Grain app → Create key. Paste it here. The address on the NAS is "
               "normally `http://host.docker.internal:3000`.")
    with st.form("ledger_form"):
        a, b = st.columns(2)
        lurl = a.text_input("FarmLedger address", led.get("url", "http://host.docker.internal:3000"))
        ltok = b.text_input("Grain app key from FarmLedger", type="password",
                            placeholder="(set; leave blank to keep)" if led.get("token") else "")
        if st.form_submit_button("💾 Save", type="primary"):
            led["url"] = lurl.strip()
            if ltok:
                led["token"] = ltok.strip()
            sec["ledger"] = led
            save_secrets(sec)
            done()
    if led.get("url") and led.get("token") and st.button("Test FarmLedger connection"):
        from grainapp import ledger
        ok, msg = ledger.ping(load_config())
        (st.success if ok else st.error)(msg)

    st.markdown("**Bid texts from MacroDroid** (straight to the app)")
    if br.get("token"):
        st.code(f"https://grain.chuckery.com/api/bids?token={br['token']}", language=None)
        st.caption("MacroDroid → HTTP Request → POST to that address, body type JSON: "
                   '`{"text": "[sms_message]", "from": "[sms_number]"}` (insert those two with the magic-text '
                   "button). Treat this address like a password.")
    if st.button("Create a new MacroDroid key" if br.get("token") else "Create MacroDroid key"):
        sec["bid_receiver"] = {"token": pysecrets.token_urlsafe(24)}
        save_secrets(sec)
        done("New key created. Update the address in MacroDroid.")

    with st.form("other_keys"):
        st.markdown("**Other data sources**")
        bc = st.text_input("Barchart API key", type="password",
                           placeholder="(set)" if (sec.get("barchart") or {}).get("api_key") else "")
        us = st.text_input("USDA MyMarketNews API key", type="password",
                           placeholder="(set)" if (sec.get("usda_mymarketnews") or {}).get("api_key") else "")
        csv = st.text_input("Bid texts Google Sheet (published CSV link)", sec.get("bid_texts_csv_url", ""))
        if st.form_submit_button("💾 Save", type="primary"):
            if bc:
                sec["barchart"] = {"api_key": bc.strip()}
            if us:
                sec["usda_mymarketnews"] = {"api_key": us.strip()}
            sec["bid_texts_csv_url"] = csv.strip()
            save_secrets(sec)
            done()
