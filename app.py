"""Universal Data Analytics Platform: login, roles (admin / user) and navigation."""
import streamlit as st

import db

st.set_page_config(page_title="Universal Data Analytics Platform", page_icon="📊", layout="wide")
db.init()
ss = st.session_state


def logout():
    db.log("logout")
    ss.clear()


def auth_screen():
    st.title("📊 Universal Data Analytics Platform")
    st.caption("Upload any dataset. The platform cleans it, detects what it is, builds the dashboard and explains why your numbers changed.")
    if ss.get("_notice"): st.warning(ss.pop("_notice"))
    banner = db.get_setting("announcement")
    if banner: st.info(f"📢 {banner}")
    _, mid, _ = st.columns([1, 2, 1])
    with mid:
        t1, t2 = st.tabs(["🔐 Log in", "📝 Sign up"])
        with t1:
            with st.form("login_form"):
                email = st.text_input("Email"); pw = st.text_input("Password", type="password")
                if st.form_submit_button("Log in", type="primary"):
                    u, msg = db.authenticate(email, pw)
                    if u: ss["user"] = u; st.rerun()
                    else: st.error(msg)
        with t2:
            if db.get_setting("allow_signup") != "1": st.info("New sign-ups are closed. Please contact the administrator.")
            else:
                with st.form("signup_form"):
                    name = st.text_input("Full name"); em = st.text_input("Email")
                    p1 = st.text_input("Password (min 8 characters)", type="password"); p2 = st.text_input("Confirm password", type="password")
                    if st.form_submit_button("Create account"):
                        if p1 != p2: st.error("Passwords do not match.")
                        else:
                            ok, res = db.create_user(name, em, p1)
                            if ok: st.success("Account created. " + ("An administrator must approve it before you can log in." if res == "pending" else "You can log in now."))
                            else: st.error(res)


user = ss.get("user")
if not user:
    auth_screen(); st.stop()

fresh = db.get_user(user["id"])                      # re-check role / status on every run
if not fresh or fresh["status"] != "active":
    ss.clear(); ss["_notice"] = "Your account is no longer active. Please contact the administrator."; st.rerun()
ss["user"] = user = fresh

if user["role"] == "admin":
    pages = {"Admin": [st.Page("admin.py", title="Admin Dashboard", icon="🛡️", default=True)],
             "Use the platform": [st.Page("workspace.py", title="My Workspace", icon="🏠"), st.Page("tool.py", title="Analytics Tool", icon="📊")],
             "Settings": [st.Page("account.py", title="Account", icon="👤")]}
else:
    pages = [st.Page("workspace.py", title="My Workspace", icon="🏠", default=True), st.Page("tool.py", title="Analytics Tool", icon="📊"),
             st.Page("account.py", title="Account", icon="👤")]
pg = st.navigation(pages)

with st.sidebar:
    st.markdown(f"**{user['name']}**  \n{user['email']} · `{user['role']}`")
    st.button("Log out", on_click=logout)
    st.divider()
ann = db.get_setting("announcement")
if ann: st.info(f"📢 {ann}")
pg.run()
