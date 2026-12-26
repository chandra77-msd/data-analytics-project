"""Account page: profile and password change."""
import streamlit as st

import db

user = st.session_state.get("user")
if not user: st.stop()
st.title("👤 My Account")
st.markdown(f"**Name:** {user['name']}  \n**Email:** {user['email']}  \n**Role:** {user['role']}")
st.subheader("Change password")
with st.form("pw_form", clear_on_submit=True):
    old = st.text_input("Current password", type="password"); n1 = st.text_input("New password (min 8 characters)", type="password"); n2 = st.text_input("Confirm new password", type="password")
    if st.form_submit_button("Update password"):
        if n1 != n2: st.error("New passwords do not match.")
        else:
            ok, msg = db.change_password(user["id"], old, n1)
            (st.success if ok else st.error)(msg)
