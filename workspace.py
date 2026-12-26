"""User dashboard: upload datasets, see saved datasets, open them in the analytics tool."""
import streamlit as st

import db
from common import auto_dates, read_upload, show_df

ss = st.session_state
user = ss.get("user")
if not user: st.stop()

st.title(f"🏠 Welcome, {user['name']}")
st.caption("Your datasets are saved privately in your workspace. Only you and the administrator can see them.")
ss.setdefault("ws_saved", set())

st.subheader("⬆️ Upload a dataset")
files = st.file_uploader("CSV, Excel (each sheet is saved separately), JSON or SQLite", type=["csv", "tsv", "xlsx", "xls", "json", "db", "sqlite"],
                         accept_multiple_files=True, key="ws_up")
for f in files or []:
    if (f.name, f.size) in ss.ws_saved: continue
    try:
        for n, d in read_upload(f).items():
            ok, msg = db.save_dataset(user, n, auto_dates(d))
            (st.success if ok else st.error)(f"{n}: {msg}")
        ss.ws_saved.add((f.name, f.size))
    except Exception as e: st.error(f"Could not read {f.name}: {e}")

mine = db.list_datasets(user["id"])
c = st.columns(3)
c[0].metric("Saved datasets", len(mine)); c[1].metric("Storage used", f"{mine.size_bytes.sum()/1e6:.2f} MB")
c[2].metric("Limit per user", db.get_setting("max_datasets") if user["role"] != "admin" else "No limit")

st.subheader("🗂️ My datasets")
if mine.empty: st.info("Nothing saved yet. Upload a file above, or open the Analytics Tool and load the sample data.")
for _, r in mine.iterrows():
    a, b, c3, d_, e = st.columns([4, 2, 2, 1, 1])
    a.markdown(f"**{r['name']}**"); b.caption(f"{r['n_rows']:,} rows × {r['n_cols']} cols"); c3.caption(f"{db.local(r['created_at'])}")
    if d_.button("Open", key=f"op_{r['id']}", help="Open in the Analytics Tool"):
        ss.setdefault("open_ids", []).append(int(r["id"])); st.switch_page("tool.py")
    if e.button("🗑️", key=f"del_{r['id']}", help="Delete this dataset"):
        db.delete_dataset(int(r["id"]), user); st.rerun()

with st.expander("What can I do in the Analytics Tool?"):
    st.markdown("- **Smart Dashboard**: detects what your data is (sales, HR, education...) and builds the right KPIs and charts\n"
                "- **Why did it change?**: explains what drove a rise or fall\n- Cleaning, spreadsheet editing, SQL, pivot tables, chart builder, insights\n"
                "- Slicers (filters) in the sidebar, and export to Excel / CSV / PDF")
