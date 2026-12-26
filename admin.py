"""Owner / admin dashboard: users, approvals, datasets, activity log and platform settings."""
import pandas as pd
import plotly.express as px
import streamlit as st

import db
from common import show_df, show_fig

ss = st.session_state
me = ss.get("user")
if not me or me["role"] != "admin":
    st.error("This page is for administrators only."); st.stop()

st.title("🛡️ Admin Dashboard")
if me["email"] == db.DEFAULT_ADMIN_EMAIL:
    st.warning("You are using the default admin login. Change your password in **Account**, or set ADMIN_EMAIL and ADMIN_PASSWORD in the app secrets.")
if ss.get("_flash"):
    ok, msg = ss.pop("_flash"); (st.success if ok else st.error)(msg)


def done(res):
    ss["_flash"] = res; st.rerun()


tabs = st.tabs(["📊 Overview", "👥 Users", "🗂️ Datasets", "🧾 Activity log", "⚙️ Settings"])

# ---------------------------------------------------------------- overview
with tabs[0]:
    o = db.overview(); c = st.columns(6)
    c[0].metric("Users", o["total"]); c[1].metric("Active", o["active"]); c[2].metric("Pending approval", o["pending"])
    c[3].metric("Blocked / rejected", o["blocked"]); c[4].metric("Datasets", o["datasets"]); c[5].metric("Storage", f"{o['storage_mb']:.1f} MB")
    st.caption(f"Logins in the last 24 hours: {o['logins_24h']}")
    udf, act, ds = db.list_users(), db.activity_df(limit=5000), db.list_datasets()
    a, b = st.columns(2)
    if not udf.empty:
        s = udf.assign(day=pd.to_datetime(udf.created_at).dt.date).groupby("day").size().reset_index(name="sign-ups")
        with a: show_fig(px.bar(s, x="day", y="sign-ups", title="Sign-ups per day"), "ov1")
    if not act.empty:
        s = act.assign(day=pd.to_datetime(act.ts).dt.date).groupby(["day", "action"]).size().reset_index(name="events")
        with b: show_fig(px.bar(s, x="day", y="events", color="action", title="Activity per day"), "ov2")
    if not ds.empty:
        top = ds.groupby("owner").agg(datasets=("id", "count"), rows=("n_rows", "sum")).reset_index().sort_values("datasets", ascending=False).head(10)
        show_fig(px.bar(top, x="owner", y="datasets", title="Datasets per user (top 10)"), "ov3")
    st.subheader("Latest activity")
    if not act.empty: show_df(act.head(15).assign(ts=act.head(15).ts.map(db.local)), hide_index=True)

# ---------------------------------------------------------------- users
with tabs[1]:
    udf = db.list_users(); pend = udf[udf.status == "pending"]
    if len(pend):
        st.subheader(f"⏳ Waiting for approval ({len(pend)})")
        for _, r in pend.iterrows():
            a, b, c1, c2 = st.columns([3, 3, 1, 1]); a.write(f"**{r['name']}**"); b.write(r["email"])
            if c1.button("Approve", key=f"ap_{r['id']}", type="primary"): done(db.set_status(int(r["id"]), "active", me))
            if c2.button("Reject", key=f"rj_{r['id']}"): done(db.set_status(int(r["id"]), "rejected", me))
    st.subheader("All users")
    f1, f2 = st.columns([2, 2]); q = f1.text_input("Search name or email"); fs = f2.multiselect("Status", ["active", "pending", "blocked", "rejected"])
    v = udf.copy()
    if q: v = v[v["name"].str.contains(q, case=False, na=False) | v["email"].str.contains(q, case=False, na=False)]
    if fs: v = v[v.status.isin(fs)]
    show_df(v.drop(columns=["id"]).assign(created_at=v.created_at.map(db.local), last_login=v.last_login.map(db.local)), hide_index=True)
    st.subheader("Manage a user")
    uid = st.selectbox("Choose user", udf["id"].tolist(), format_func=lambda i: "{}  ({}, {})".format(*udf.loc[udf.id == i, ["email", "role", "status"]].iloc[0]))
    row = udf[udf.id == uid].iloc[0]; uid = int(uid)
    st.write(f"**{row['name']}** · {row['email']} · role **{row['role']}** · status **{row['status']}** · {row['login_count']} logins · last login {db.local(row['last_login']) or 'never'}")
    b1, b2, b3, b4, b5 = st.columns(5)
    if b1.button("✅ Approve / Unblock"): done(db.set_status(uid, "active", me))
    if b2.button("🚫 Block"): done(db.set_status(uid, "blocked", me))
    if b3.button("❌ Reject"): done(db.set_status(uid, "rejected", me))
    if b4.button("⬆️ Make admin"): done(db.set_role(uid, "admin", me))
    if b5.button("⬇️ Make normal user"): done(db.set_role(uid, "user", me))
    p1, p2 = st.columns([3, 1]); newpw = p1.text_input("Set a new password for this user", type="password", key="adm_newpw")
    if p2.button("Reset password"): done(db.reset_password(uid, newpw, me))
    d1, d2 = st.columns([3, 1]); sure = d1.checkbox("Yes, permanently delete this user and all their datasets")
    if d2.button("🗑️ Delete user", disabled=not sure): done(db.delete_user(uid, me))
    ud = db.list_datasets(uid)
    if not ud.empty:
        st.caption("This user's datasets"); show_df(ud[["name", "n_rows", "n_cols", "size_bytes", "created_at"]].assign(created_at=ud.created_at.map(db.local)), hide_index=True)
    st.subheader("➕ Add a user")
    with st.form("add_user", clear_on_submit=True):
        n, e, p, r_ = st.columns(4)
        nm = n.text_input("Name"); em = e.text_input("Email"); pw = p.text_input("Password", type="password"); rl = r_.selectbox("Role", ["user", "admin"])
        if st.form_submit_button("Create (approved immediately)"):
            ok, res = db.create_user(nm, em, pw, role=rl, status="active"); done((ok, f"Created {em}." if ok else res))

# ---------------------------------------------------------------- datasets
with tabs[2]:
    ds = db.list_datasets()
    if ds.empty: st.info("No datasets have been uploaded yet.")
    else:
        owners = st.multiselect("Filter by owner", sorted(ds.owner.dropna().unique()))
        v = ds[ds.owner.isin(owners)] if owners else ds
        show_df(v.drop(columns=["user_id"]).assign(created_at=v.created_at.map(db.local), size_kb=(v.size_bytes / 1024).round(1)).drop(columns=["size_bytes"]), hide_index=True)
        did = st.selectbox("Choose a dataset", v["id"].tolist(), format_func=lambda i: "#{}  {}  ({})".format(i, *v.loc[v.id == i, ["name", "owner"]].iloc[0]))
        if did is not None:
            did = int(did); name, d = db.get_dataset(did, me)
            st.caption(f"Preview of **{name}**: {len(d):,} rows × {d.shape[1]} columns"); show_df(d.head(100))
            x1, x2, x3 = st.columns(3)
            if x1.button("📊 Open in Analytics Tool"): ss.setdefault("open_ids", []).append(did); st.switch_page("tool.py")
            x2.download_button("⬇️ Download as CSV", d.to_csv(index=False).encode(), f"{name}.csv", "text/csv")
            if x3.button("🗑️ Delete dataset"): db.delete_dataset(did, me); done((True, f"Deleted {name}."))

# ---------------------------------------------------------------- activity
with tabs[3]:
    e1, e2, e3 = st.columns(3)
    emails = ["(all)"] + sorted(db.list_users().email.tolist()); em = e1.selectbox("User", emails)
    act_types = ["(all)", "login", "login_failed", "logout", "signup", "upload", "open_dataset", "delete_dataset", "tool_opened", "password_changed",
                 "admin_set_status", "admin_set_role", "admin_reset_password", "admin_delete_user"]
    at_ = e2.selectbox("Action", act_types); lim = e3.slider("Rows", 50, 5000, 500, step=50)
    a = db.activity_df(lim, None if em == "(all)" else em, None if at_ == "(all)" else at_)
    a = a.assign(ts=a.ts.map(db.local)); show_df(a, hide_index=True)
    st.download_button("⬇️ Download log (CSV)", a.to_csv(index=False).encode(), "activity_log.csv", "text/csv")

# ---------------------------------------------------------------- settings
with tabs[4]:
    if db.is_sqlite():
        st.warning("Data is stored in a local SQLite file. On Streamlit Cloud this file is **erased whenever the app restarts or is redeployed**. "
                   "For permanent storage, set DATABASE_URL in the app secrets (free hosted Postgres works well).")
    else: st.success("Connected to an external database: data is permanent.")
    with st.form("settings"):
        s1, s2 = st.columns(2)
        ra = s1.checkbox("New users need my approval before they can log in", db.get_setting("require_approval") == "1")
        sg = s1.checkbox("Allow new sign-ups", db.get_setting("allow_signup") == "1")
        mu = s2.number_input("Max size of one saved dataset (MB)", 1, 200, int(db.get_setting("max_upload_mb") or 25))
        md = s2.number_input("Max saved datasets per user", 1, 200, int(db.get_setting("max_datasets") or 10))
        an = st.text_input("Announcement shown to every user (leave empty for none)", db.get_setting("announcement"))
        if st.form_submit_button("Save settings", type="primary"):
            for k, val in {"require_approval": int(ra), "allow_signup": int(sg), "max_upload_mb": mu, "max_datasets": md, "announcement": an}.items(): db.set_setting(k, val)
            db.log("admin_settings", "settings updated"); done((True, "Settings saved."))
    st.subheader("Danger zone")
    k1, k2 = st.columns([3, 1]); days = k1.number_input("Delete activity-log entries older than (days)", 0, 3650, 90)
    if k2.button("Clear old logs"): db.clear_activity(int(days)); done((True, "Old log entries deleted."))
