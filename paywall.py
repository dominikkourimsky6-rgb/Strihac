from datetime import datetime, timedelta, timezone

import requests
import streamlit as st

VALID_DAYS = 61
MAX_LOGINS = 100


def check_key(key):
    try:
        data = requests.post(
            "https://api.gumroad.com/v2/licenses/verify",
            data={"product_id": st.secrets["GUMROAD_PRODUCT_ID"], "license_key": key},
            timeout=15,
        ).json()
    except (requests.RequestException, ValueError):
        return None, "Overenie teraz nefunguje, skús to o chvíľu."

    if not data.get("success"):
        return None, "Neplatný kľúč."
    sale = data["purchase"]
    if any(sale.get(f) for f in ("refunded", "disputed", "chargebacked")):
        return None, "Tento nákup bol zrušený."
    if data.get("uses", 0) > MAX_LOGINS:
        return None, "Kľúč bol použitý príliš veľakrát. Napíš nám."
    bought = datetime.fromisoformat(sale["sale_timestamp"].replace("Z", "+00:00"))
    expires = bought + timedelta(days=VALID_DAYS)
    if datetime.now(timezone.utc) > expires:
        return None, "Prístup vypršal. Kúp si nový."
    return expires, None


def require_access():
    expires = st.session_state.get("expires")
    if expires and datetime.now(timezone.utc) <= expires:
        st.caption(f"Prístup platí do {expires:%d.%m.%Y}")
        return

    st.write("Vystrihni pauzy z videa jedným klikom. **2 mesiace za 3 €.**")
    st.link_button("Kúpiť prístup", st.secrets["BUY_URL"], type="primary")
    key = st.text_input("Už máš kľúč? Vlož ho sem", type="password")
    if st.button("Odomknúť") and key:
        expires, error = check_key(key.strip())
        if error:
            st.error(error)
        else:
            st.session_state.expires = expires
            st.rerun()
    st.stop()
