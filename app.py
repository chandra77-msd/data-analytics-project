"""Universal Automated Data Analytics Platform  (Streamlit + DuckDB + Pandas + Plotly)"""
import io, os, re, sqlite3, tempfile, time, warnings
import numpy as np
import pandas as pd
import duckdb
import plotly.express as px
import streamlit as st

st.set_page_config(page_title="Universal Data Analytics Platform", page_icon="📊", layout="wide")
ss = st.session_state
for k, v in {"tables": {}, "original": {}, "loaded": set(), "log": [], "history": [],
             "ver": 0, "reports": {}, "sql_result": None, "sql_text": "", "sql_info": ""}.items():
    ss.setdefault(k, v)

# ------------------------------------------------------------------ helpers
def show_df(d, **kw):
    try: st.dataframe(d, width="stretch", **kw)
    except Exception: st.dataframe(d, use_container_width=True, **kw)

def show_fig(fig, key=None):
    try: st.plotly_chart(fig, width="stretch", key=key)
    except Exception: st.plotly_chart(fig, use_container_width=True, key=key)

def K(name): return f"{name}__{ss.get('active_sel')}__{ss.ver}"

def human(v):
    try: v = float(v)
    except Exception: return str(v)
    for lim, s in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= lim: return f"{v/lim:.2f}{s}"
    return f"{v:,.0f}" if v == int(v) else f"{v:,.2f}"

def is_id(c): return bool(re.search(r"(^|[^a-z])id($|[^a-z])", str(c).lower()))

def split_cols(d):
    num = d.select_dtypes(include="number").columns.tolist()
    dt = d.select_dtypes(include=["datetime", "datetimetz"]).columns.tolist()
    cat = [c for c in d.columns if c not in num and c not in dt]
    return num, cat, dt

def good_cats(d, maxu=50):
    return [c for c in split_cols(d)[1] if 1 < d[c].nunique() <= maxu and not is_id(c)]

def pick_measure(d):
    num = [c for c in split_cols(d)[0] if not is_id(c)]
    for pat in ("sales", "revenue", "amount", "profit", "total", "value", "income", "cost", "price", "quantity", "qty"):
        for c in num:
            if pat in c.lower(): return c
    return (num or [None])[0]

def iqr_bounds(s):
    q1, q3 = s.quantile(.25), s.quantile(.75); i = q3 - q1
    return q1 - 1.5 * i, q3 + 1.5 * i

def clean_name(n):
    n = re.sub(r"\W+", "_", str(n)).strip("_") or "table"
    return "t_" + n if n[0].isdigit() else n

def add_table(name, d, switch=False, clean=False):
    name = base = clean_name(name); i = 2
    while name in ss.tables: name = f"{base}_{i}"; i += 1
    ss.original[name] = d.copy()
    if clean and ss.get("auto_on"):
        d, steps, b, a = auto_clean(d); ss.reports[name] = dict(steps=steps, before=b, after=a)
    ss.tables[name] = d
    if switch: ss["active_sel"] = name   # only call before the selectbox is drawn

def auto_dates(d):
    d = d.copy()
    for c in split_cols(d)[1]:
        s = d[c].dropna().astype(str).head(50)
        if len(s) and (s.str.match(r"^\d{4}-\d{2}-\d{2}").mean() > .8 or "date" in str(c).lower()):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                p = pd.to_datetime(d[c], errors="coerce")
            if p.notna().mean() > .8: d[c] = p
    return d

NUMRE = r"^\s*[$€£₹]?\s*-?[\d,]*\.?\d+\s*%?\s*$"

def auto_clean(d):
    """One-click cleaning. Returns (clean_df, list_of_steps, before_stats, after_stats)."""
    d = d.copy(); steps = []
    stat = lambda x: dict(rows=len(x), missing=int(x.isna().sum().sum()), dups=int(x.duplicated().sum()))
    before = stat(d)
    empty = [c for c in d.columns if d[c].isna().all()]
    if empty: d = d.drop(columns=empty); steps.append(f"Dropped empty columns: {', '.join(map(str, empty))}")
    types0 = d.dtypes.astype(str).to_dict(); to_num = []
    for c in d.columns:
        s0 = d[c]
        if pd.api.types.is_numeric_dtype(s0) or pd.api.types.is_datetime64_any_dtype(s0) or pd.api.types.is_bool_dtype(s0): continue
        t = s0.astype("string").str.strip().replace("", pd.NA); d[c] = t
        nn = t.dropna()
        if len(nn) and nn.str.match(NUMRE).mean() > .9:
            d[c] = pd.to_numeric(t.str.replace(r"[^\d.\-]", "", regex=True), errors="coerce"); to_num.append(c)
    steps.append("Trimmed spaces in text columns and turned blank text into missing values")
    if to_num: steps.append(f"Converted text to numbers: {', '.join(map(str, to_num))}")
    d = auto_dates(d)
    to_dt = [c for c in d.columns if pd.api.types.is_datetime64_any_dtype(d[c]) and "datetime" not in types0.get(c, "")]
    if to_dt: steps.append(f"Detected dates: {', '.join(map(str, to_dt))}")
    n = int(d.duplicated().sum())
    if n: d = d.drop_duplicates(); steps.append(f"Removed {n} duplicate rows")
    for c in d.columns:
        s0 = d[c]; k = int(s0.isna().sum())
        if k == 0: continue
        if k / len(d) > .6: steps.append(f"{c}: {k/len(d):.0%} missing, left unchanged"); continue
        if pd.api.types.is_numeric_dtype(s0):
            v = s0.median(); v = int(round(v)) if pd.api.types.is_integer_dtype(s0) else v
            d[c] = s0.fillna(v); steps.append(f"{c}: filled {k} missing values with the median ({v:,.2f})")
        elif pd.api.types.is_datetime64_any_dtype(s0): steps.append(f"{c}: {k} empty dates left unchanged")
        else:
            v = s0.mode().iloc[0]; d[c] = s0.fillna(v); steps.append(f"{c}: filled {k} missing values with the most frequent value ({v})")
    if len(steps) == 1: steps.append("No other issues found, the data was already clean")
    return d.reset_index(drop=True), steps, before, stat(d)

def make_sample():
    r = np.random.default_rng(42); n = 600
    cats = {"Electronics": ["Laptop", "Phone", "Headphones", "Monitor"],
            "Furniture": ["Chair", "Desk", "Bookshelf", "Lamp"],
            "Stationery": ["Notebook", "Pen Set", "Planner", "Marker Pack"]}
    days = pd.date_range("2025-01-01", "2026-11-30"); rows = []
    for i in range(n):
        cat = str(r.choice(list(cats))); base = {"Electronics": 600, "Furniture": 250, "Stationery": 15}[cat]
        price = round(base * r.uniform(.6, 1.5), 2); q = int(r.integers(1, 10)); disc = float(r.choice([0, 0, .05, .1, .2]))
        sales = round(price * q * (1 - disc), 2)
        rows.append([f"ORD-{1000+i}", days[int(r.integers(0, len(days)))], str(r.choice(["North", "South", "East", "West", "Central"])),
                     str(r.choice(["Consumer", "Corporate", "Home Office"])), cat, str(r.choice(cats[cat])), price, q, disc, sales,
                     round(sales * r.uniform(-.05, .35), 2)])
    d = pd.DataFrame(rows, columns=["Order ID", "Order Date", "Region", "Segment", "Category", "Product", "Unit Price", "Quantity", "Discount", "Sales", "Profit"])
    for col, k in [("Region", 15), ("Segment", 10), ("Profit", 12)]:
        d.loc[r.choice(d.index, k, replace=False), col] = np.nan
    return pd.concat([d, d.sample(10, random_state=1)], ignore_index=True)

def read_upload(f):
    ext = f.name.lower().rsplit(".", 1)[-1]; base = f.name.rsplit(".", 1)[0]; out = {}
    if ext in ("csv", "tsv", "txt"):
        sep = "\t" if ext == "tsv" else ","
        try: out[base] = pd.read_csv(f, sep=sep)
        except UnicodeDecodeError: f.seek(0); out[base] = pd.read_csv(f, sep=sep, encoding="latin-1")
    elif ext in ("xlsx", "xlsm", "xls"):
        sheets = pd.read_excel(f, sheet_name=None)
        for sh, d in sheets.items(): out[base if len(sheets) == 1 else f"{base}_{sh}"] = d
    elif ext == "json": out[base] = pd.read_json(f)
    elif ext in ("db", "sqlite", "sqlite3"):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as t: t.write(f.getvalue()); path = t.name
        con = sqlite3.connect(path)
        for (n,) in con.execute("select name from sqlite_master where type='table'").fetchall():
            out[n] = pd.read_sql_query(f'select * from "{n}"', con)
        con.close(); os.remove(path)
    return out

def to_excel_bytes(tables):
    b = io.BytesIO()
    with pd.ExcelWriter(b, engine="openpyxl") as w:
        for n, d in tables.items(): d.to_excel(w, sheet_name=n[:31], index=False)
    return b.getvalue()

def to_sqlite_bytes(tables):
    with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as t: path = t.name
    con = sqlite3.connect(path)
    for n, d in tables.items(): d.to_sql(n, con, index=False, if_exists="replace")
    con.close()
    with open(path, "rb") as fh: data = fh.read()
    os.remove(path); return data

# ------------------------------------------------------------------ charts
GRAINS = {"Day": "D", "Week": "W", "Month": "M", "Quarter": "Q", "Year": "Y"}
KINDS = ["Bar", "Line", "Area", "Pie", "Scatter", "Histogram", "Box", "Correlation heatmap"]
AGGS = ["sum", "mean", "count", "median", "min", "max", "nunique"]

def build_chart(d, kind, x=None, y=None, color=None, agg="sum", grain="Month", top_n=15, title=None):
    color = None if (not color or color == "(none)") else color
    y = None if (not y or y == "(none)") else y
    if kind == "Correlation heatmap":
        return px.imshow(d.select_dtypes("number").corr(), text_auto=".2f", color_continuous_scale="RdBu_r", zmin=-1, zmax=1, title=title or "Correlation")
    d = d.copy()
    if kind in ("Bar", "Line", "Area", "Pie"):
        if pd.api.types.is_datetime64_any_dtype(d[x]) and kind != "Pie":
            d[x] = d[x].dt.to_period(GRAINS[grain]).dt.to_timestamp()
        keys = [x] + ([color] if color and color != x else [])
        if y and agg != "count" and pd.api.types.is_numeric_dtype(d[y]):
            g = d.groupby(keys)[y].agg(agg).reset_index(); yc = y
        else:
            g = d.groupby(keys).size().reset_index(name="count"); yc = "count"
        t = title or f"{agg.title() if yc != 'count' else 'Count'} {'of ' + yc if yc != 'count' else ''} by {x}".replace("  ", " ")
        if kind in ("Line", "Area") or pd.api.types.is_datetime64_any_dtype(g[x]): g = g.sort_values(x)
        elif not color: g = g.sort_values(yc, ascending=False).head(top_n)
        if kind == "Bar": return px.bar(g, x=x, y=yc, color=color, barmode="group", title=t, text_auto=".2s")
        if kind == "Line": return px.line(g, x=x, y=yc, color=color, markers=True, title=t)
        if kind == "Area": return px.area(g, x=x, y=yc, color=color, title=t)
        return px.pie(g.sort_values(yc, ascending=False).head(top_n), names=x, values=yc, hole=.35, title=t)
    if kind == "Scatter":
        s = d.sample(20000, random_state=1) if len(d) > 20000 else d
        return px.scatter(s, x=x, y=y, color=color, opacity=.7, title=title or f"{y} vs {x}")
    if kind == "Histogram": return px.histogram(d, x=x, color=color, nbins=30, title=title or f"Distribution of {x}")
    return px.box(d, x=color, y=x, title=title or f"{x} spread")

def chart_controls(d, key, spec=None, cols=None):
    """Selectboxes for one chart; returns kwargs for build_chart."""
    num, cat, dt = split_cols(d); allc = d.columns.tolist(); opt = ["(none)"] + allc
    spec = spec or ("Bar", allc[0], "(none)", "sum", "(none)")
    c = cols or st.columns(5)
    pick = lambda col, lab, o, v, k: col.selectbox(lab, o, index=o.index(v) if v in o else 0, key=K(f"{key}_{k}"))
    kind = pick(c[0], "Type", KINDS, spec[0], "k")
    x = pick(c[1], "X / column", allc, spec[1], "x")
    y = pick(c[2], "Y / value", opt, spec[2], "y")
    agg = pick(c[3], "Aggregation", AGGS, spec[3], "a")
    color = pick(c[4], "Colour / group", opt, spec[4], "c")
    return dict(kind=kind, x=x, y=y, agg=agg, color=color)

# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.title("📊 Analytics Platform")
    st.checkbox("✨ Auto-clean on upload", True, key="auto_on", help="Automatically trims text, detects numbers and dates, removes duplicates and fills missing values. Your original upload is kept, use Reset in the Cleaning tab to undo.")
    files = st.file_uploader("Upload data", type=["csv", "tsv", "xlsx", "xls", "json", "db", "sqlite"], accept_multiple_files=True,
                             help="CSV, Excel (each sheet becomes a table), JSON or a SQLite database")
    for f in files or []:
        if (f.name, f.size) not in ss.loaded:
            try:
                for n, d in read_upload(f).items(): add_table(n, auto_dates(d), switch=True, clean=True)
                ss.loaded.add((f.name, f.size))
            except Exception as e: st.error(f"Could not read {f.name}: {e}")
    if st.button("🎲 Load sample sales data"): add_table("sample_sales", make_sample(), switch=True, clean=True)
    with st.expander("🔌 Connect to a database"):
        url = st.text_input("SQLAlchemy URL", placeholder="postgresql://user:pass@host:5432/db")
        q = st.text_area("SQL to import", "SELECT * FROM my_table LIMIT 1000")
        tn = st.text_input("Save as table", "db_import")
        if st.button("Import from database"):
            try:
                from sqlalchemy import create_engine
                add_table(tn, auto_dates(pd.read_sql(q, create_engine(url))), switch=True, clean=True); st.success("Imported")
            except ImportError: st.error("Run: pip install sqlalchemy  (plus a driver, e.g. psycopg2-binary or pymysql)")
            except Exception as e: st.error(str(e))
    if ss.tables: st.selectbox("Active table", list(ss.tables), key="active_sel")

if not ss.tables:
    st.title("📊 Universal Data Analytics Platform")
    st.info("👈 Upload a file or click **Load sample sales data** in the sidebar to begin.")
    st.markdown("**Includes:** data profiling · cleaning · spreadsheet editor · SQL (DuckDB) · pivot tables · chart builder · "
                "BI dashboard · auto domain detection · root-cause analysis · auto insights · drag-and-drop visual explorer · Excel/CSV/SQLite/PDF/HTML export")
    st.stop()

active = ss["active_sel"]; df = ss.tables[active]
num, cat, dt = split_cols(df); measure = pick_measure(df)
msg = ss.pop("flash", None)
if msg: st.toast(f"✅ {msg}")

# ---------------------------------------------------------------- global slicers (sidebar)
df_full = df
fdf = df
with st.sidebar:
    st.divider(); st.subheader("🎛️ Slicers")
    st.caption("Filter the dashboards, charts, pivot, insights and 'Why' analysis. Cleaning, spreadsheet, SQL and export always use the full table.")
    _opts = good_cats(df, 50)
    _auto = sorted(good_cats(df, 30), key=lambda c: df[c].nunique())[:4]
    sl_cols = st.multiselect("Slicer columns", _opts, default=_auto, key=K("sl_cols"))
    for c in sl_cols:
        pick = st.multiselect(c, sorted(df[c].dropna().unique().tolist(), key=str), key=K(f"sl_{c}"))
        if pick: fdf = fdf[fdf[c].isin(pick)]
    _dr = None
    if dt and df[dt[0]].notna().any() and df[dt[0]].min() != df[dt[0]].max():
        _lo, _hi = df[dt[0]].min().date(), df[dt[0]].max().date(); _dr = (dt[0], _lo, _hi)
        rng = st.date_input(f"{dt[0]} range", (_lo, _hi), min_value=_lo, max_value=_hi, key=K("sl_date"))
        if isinstance(rng, (tuple, list)) and len(rng) == 2:
            fdf = fdf[(fdf[dt[0]] >= pd.Timestamp(rng[0])) & (fdf[dt[0]] < pd.Timestamp(rng[1]) + pd.Timedelta(days=1))]
    def clear_slicers(cols=tuple(sl_cols), dr=_dr, kfun=K):
        for c in cols: ss[kfun(f"sl_{c}")] = []
        if dr: ss[kfun("sl_date")] = (dr[1], dr[2])
    if fdf.empty:
        st.warning("No rows match these slicers, so all rows are shown instead."); fdf = df
    elif len(fdf) != len(df): st.success(f"Showing {len(fdf):,} of {len(df):,} rows")
    st.button("✖ Clear all slicers", on_click=clear_slicers)
SIG = str(int(pd.util.hash_pandas_object(fdf.index).sum()) % 10**9)

def slicer_note():
    if len(fdf) != len(df_full): st.info(f"🎛️ Slicers active: showing {len(fdf):,} of {len(df_full):,} rows")

def update(new, text):
    ss.tables[active] = new.reset_index(drop=True); ss.log.append(f"[{active}] {text}"); ss.ver += 1; ss["flash"] = text; st.rerun()

def show_report(name, expanded=True):
    r = ss.reports.get(name)
    if not r: return
    with st.expander("✨ Auto-clean report", expanded=expanded):
        c = st.columns(3); b, a = r["before"], r["after"]
        c[0].metric("Rows", f"{a['rows']:,}", a["rows"] - b["rows"])
        c[1].metric("Missing cells", a["missing"], a["missing"] - b["missing"], delta_color="inverse")
        c[2].metric("Duplicate rows", a["dups"], a["dups"] - b["dups"], delta_color="inverse")
        for line in r["steps"]: st.markdown(f"- {line}")

st.title(f"📊 {active}")
tabs = st.tabs(["🧠 Smart Dashboard", "🔍 Why did it change?", "📁 Data & Profile", "🧹 Cleaning", "📝 Spreadsheet", "🗄️ SQL", "🧮 Pivot Table", "📈 Chart Builder",
                "📊 Dashboard", "💡 Auto Insights", "🎨 Visual Explorer", "📤 Export"])

# ------------------------------------------------------------------ 1 profile
with tabs[2]:
    df = df_full
    show_report(active)
    c = st.columns(5)
    c[0].metric("Rows", f"{len(df):,}"); c[1].metric("Columns", df.shape[1])
    c[2].metric("Missing cells", int(df.isna().sum().sum())); c[3].metric("Duplicate rows", int(df.duplicated().sum()))
    c[4].metric("Memory", f"{df.memory_usage(deep=True).sum()/1e6:.2f} MB")
    st.subheader("Preview"); show_df(df.head(200))
    st.subheader("Column details")
    show_df(pd.DataFrame({"Column": df.columns, "Type": df.dtypes.astype(str).values, "Missing": df.isna().sum().values,
                          "Missing %": (df.isna().mean() * 100).round(1).values, "Unique": df.nunique().values}), hide_index=True)
    if num:
        st.subheader("Summary statistics"); show_df(df[num].describe().T)
    a, b = st.columns(2)
    if len(num) > 1:
        with a: st.subheader("Correlation"); show_fig(build_chart(df, "Correlation heatmap"), "prof_corr")
    miss = df.isna().sum(); miss = miss[miss > 0]
    if len(miss):
        with b: st.subheader("Missing values"); show_fig(px.bar(miss, labels={"value": "Missing", "index": "Column"}), "prof_miss")

# ------------------------------------------------------------------ 2 cleaning
with tabs[3]:
    df = df_full
    st.caption("Every action changes the active table. Use **Reset** to return to the original upload.")
    st.markdown("#### ✨ Auto Clean (one click)")
    st.caption("Trims text, detects numbers and dates, removes duplicates, fills missing values (median / most frequent) and drops empty columns.")
    if st.button("Run Auto Clean", type="primary"):
        new, steps, b4, af = auto_clean(df); ss.reports[active] = dict(steps=steps, before=b4, after=af); update(new, "Auto Clean")
    show_report(active, expanded=False)
    st.divider()
    L, R = st.columns(2)
    with L:
        st.markdown("#### Duplicates")
        st.write(f"{int(df.duplicated().sum())} duplicate rows")
        if st.button("Remove duplicate rows"): update(df.drop_duplicates(), "Removed duplicate rows")
        st.markdown("#### Missing values")
        mc = [c for c in df.columns if df[c].isna().any()]
        if not mc: st.success("No missing values 🎉")
        else:
            sel = st.multiselect("Columns", mc, default=mc, key=K("mv_cols"))
            strat = st.selectbox("Strategy", ["Drop rows", "Fill with mean", "Fill with median", "Fill with most frequent", "Fill with constant", "Forward fill"], key=K("mv_s"))
            const = st.text_input("Constant", "0", key=K("mv_c")) if strat == "Fill with constant" else None
            if st.button("Apply to missing values"):
                new = df.copy()
                if strat == "Drop rows": new = new.dropna(subset=sel)
                else:
                    for c in sel:
                        s = new[c]; isn = pd.api.types.is_numeric_dtype(s)
                        if strat == "Fill with mean" and isn: new[c] = s.fillna(s.mean())
                        elif strat == "Fill with median" and isn: new[c] = s.fillna(s.median())
                        elif strat == "Fill with most frequent" and s.notna().any(): new[c] = s.fillna(s.mode().iloc[0])
                        elif strat == "Fill with constant":
                            try: new[c] = s.fillna(float(const) if isn else const)
                            except Exception: new[c] = s.fillna(const)
                        elif strat == "Forward fill": new[c] = s.ffill()
                update(new, f"Missing values: {strat} on {len(sel)} column(s)")
        st.markdown("#### Outliers")
        if num:
            oc = st.selectbox("Numeric column", num, key=K("o_c")); oa = st.radio("Action", ["Remove rows", "Cap to limits"], horizontal=True, key=K("o_a"))
            lo, hi = iqr_bounds(df[oc].dropna()); n_out = int(((df[oc] < lo) | (df[oc] > hi)).sum())
            st.write(f"{n_out} outliers (IQR rule: {lo:,.2f} to {hi:,.2f})")
            if st.button("Handle outliers"):
                new = df.copy()
                if oa == "Remove rows": new = new[~((new[oc] < lo) | (new[oc] > hi))]
                else: new[oc] = new[oc].clip(lo, hi)
                update(new, f"Outliers in {oc}: {oa}")
    with R:
        st.markdown("#### Change data type")
        tc = st.selectbox("Column", df.columns, key=K("t_c")); tt = st.selectbox("Convert to", ["Number (decimal)", "Integer", "Text", "Date/Time"], key=K("t_t"))
        if st.button("Convert"):
            new = df.copy(); s = new[tc]
            if tt in ("Number (decimal)", "Integer"):
                if not pd.api.types.is_numeric_dtype(s): s = s.astype(str).str.replace(r"[^\d.\-]", "", regex=True)
                s = pd.to_numeric(s, errors="coerce"); new[tc] = s.round().astype("Int64") if tt == "Integer" else s
            elif tt == "Text": new[tc] = s.astype("string")
            else:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore"); new[tc] = pd.to_datetime(s, errors="coerce")
            update(new, f"Converted {tc} to {tt}")
        st.markdown("#### Rename / drop columns")
        r1, r2 = st.columns(2); rc = r1.selectbox("Rename", df.columns, key=K("r_c")); rn = r2.text_input("New name", key=K("r_n"))
        if st.button("Rename") and rn.strip(): update(df.rename(columns={rc: rn.strip()}), f"Renamed {rc} to {rn.strip()}")
        dc = st.multiselect("Drop columns", df.columns, key=K("d_c"))
        if st.button("Drop selected") and dc: update(df.drop(columns=dc), f"Dropped {', '.join(dc)}")
        st.markdown("#### Standardise text")
        case = st.selectbox("Case", ["Keep as is", "lowercase", "UPPERCASE", "Title Case"], key=K("tx"))
        if st.button("Trim spaces / apply case"):
            new = df.copy()
            for c in cat:
                if pd.api.types.is_string_dtype(new[c]) or new[c].dtype == object:
                    s = new[c].astype("string").str.strip()
                    new[c] = {"lowercase": s.str.lower(), "UPPERCASE": s.str.upper(), "Title Case": s.str.title()}.get(case, s)
            update(new, "Standardised text columns")
        st.markdown("#### Reset")
        if st.button("↩️ Reset to original upload"): ss.reports.pop(active, None); update(ss.original[active].copy(), "Reset to original")
    with st.expander("History of changes"): st.write("\n".join(f"- {x}" for x in ss.log) or "No changes yet")

# ------------------------------------------------------------------ 3 spreadsheet
with tabs[4]:
    df = df_full
    st.caption("Edit cells, add/delete rows (select a row, press Delete), click headers to sort, then **Save**.")
    ed = st.data_editor(df, num_rows="dynamic", key=f"ed_{active}_{ss.ver}", height=420)
    c1, c2 = st.columns([1, 5])
    if c1.button("💾 Save changes"): update(ed, "Saved spreadsheet edits")
    c2.download_button("⬇️ CSV", df.to_csv(index=False).encode(), f"{active}.csv", "text/csv")
    st.markdown("#### ➕ Calculated column (like an Excel formula)")
    f1, f2 = st.columns(2); nn = f1.text_input("New column name", "Profit Margin", key=K("f_n"))
    fx = f2.text_input("Formula", "Profit / Sales" if "Profit" in df.columns else "", key=K("f_f"), help="Use `backticks` around names with spaces, e.g. `Unit Price` * Quantity")
    if st.button("Add column") and fx:
        try: new = df.copy(); new[nn] = new.eval(fx); update(new, f"Added column {nn} = {fx}")
        except Exception as e: st.error(f"Formula error: {e}")
    st.markdown("#### 🔎 Filter rows")
    g1, g2, g3 = st.columns(3); fc = g1.selectbox("Column", df.columns, key=K("fl_c"))
    op = g2.selectbox("Condition", ["==", "!=", ">", "<", ">=", "<=", "contains"], key=K("fl_o")); fv = g3.text_input("Value", key=K("fl_v"))
    if fv:
        try:
            s = df[fc]
            if op == "contains": m = s.astype(str).str.contains(fv, case=False, na=False)
            else:
                v = float(fv) if pd.api.types.is_numeric_dtype(s) else (pd.to_datetime(fv) if pd.api.types.is_datetime64_any_dtype(s) else fv)
                m = eval(f"s {op} v")
            res = df[m]; st.write(f"{len(res):,} rows match"); show_df(res.head(500))
            nm = st.text_input("Save filtered rows as new table", f"{active}_filtered", key=K("fl_n"))
            if st.button("Save as new table"): add_table(nm, res.reset_index(drop=True)); st.success("Saved. Pick it in 'Active table' in the sidebar.")
        except Exception as e: st.error(f"Filter error: {e}")

# ------------------------------------------------------------------ 4 SQL
with tabs[5]:
    df = df_full
    def set_sql(q): ss["sql_text"] = q
    if not ss.sql_text: ss["sql_text"] = f'SELECT * FROM "{active}" LIMIT 100'
    L, R = st.columns([1, 3])
    with L:
        st.markdown(f"**Tables** (`data` = active table)")
        for n, d in ss.tables.items():
            with st.expander(n): show_df(pd.DataFrame({"column": d.columns, "type": d.dtypes.astype(str).values}), hide_index=True)
    with R:
        ex = {"Preview": f'SELECT * FROM "{active}" LIMIT 100', "Row count": f'SELECT COUNT(*) AS rows FROM "{active}"'}
        if good_cats(df) and measure: ex["Group by"] = f'SELECT "{good_cats(df)[0]}", SUM("{measure}") AS total, COUNT(*) AS n FROM "{active}" GROUP BY 1 ORDER BY 2 DESC'
        if measure: ex["Top 10"] = f'SELECT * FROM "{active}" ORDER BY "{measure}" DESC LIMIT 10'
        if dt and measure: ex["Monthly trend"] = f"SELECT date_trunc('month', \"{dt[0]}\") AS month, SUM(\"{measure}\") AS total FROM \"{active}\" GROUP BY 1 ORDER BY 1"
        bc = st.columns(len(ex))
        for col, (lab, q) in zip(bc, ex.items()): col.button(lab, on_click=set_sql, args=(q,), key=f"ex_{lab}")
        st.text_area("SQL editor (DuckDB)", key="sql_text", height=150)
        if st.button("▶ Run query", type="primary"):
            con = duckdb.connect()
            try:
                for n, d in ss.tables.items(): con.register(n, d)
                con.register("data", df); t0 = time.time(); cur = con.execute(ss.sql_text)
                ss.sql_result = cur.df() if cur.description is not None else pd.DataFrame({"status": ["OK"]})
                ss.sql_info = f"{len(ss.sql_result):,} rows in {time.time()-t0:.3f}s"
                if ss.sql_text not in ss.history: ss.history.insert(0, ss.sql_text); ss.history[:] = ss.history[:15]
            except Exception as e: ss.sql_result = None; st.error(f"SQL error: {e}")
            finally: con.close()
        res = ss.sql_result
        if res is not None:
            st.caption(ss.sql_info); show_df(res)
            d1, d2 = st.columns(2); d1.download_button("⬇️ Result CSV", res.to_csv(index=False).encode(), "query_result.csv", "text/csv")
            tn = d2.text_input("Save result as table", "query_result", key="sql_tn")
            if d2.button("Save as table"): add_table(tn, res.copy()); st.success("Saved. Select it in the sidebar.")
            if res.shape[1] >= 2 and pd.api.types.is_numeric_dtype(res.iloc[:, -1]) and len(res) <= 500:
                show_fig(px.bar(res, x=res.columns[0], y=res.columns[-1], title="Quick chart of result"), "sql_chart")
        with st.expander("Query history"):
            for i, q in enumerate(ss.history): st.button(q[:90].replace("\n", " "), on_click=set_sql, args=(q,), key=f"h_{i}")

# ------------------------------------------------------------------ 5 pivot
with tabs[6]:
    df = fdf
    slicer_note()
    p1, p2, p3, p4 = st.columns(4)
    rows = p1.multiselect("Rows", df.columns, default=good_cats(df)[:1], key=K("pv_r"))
    cols = p2.multiselect("Columns", [c for c in df.columns if c not in rows], key=K("pv_c"))
    vals = p3.multiselect("Values", num, default=[measure] if measure else [], key=K("pv_v"))
    agg = p4.selectbox("Aggregation", AGGS[:6], key=K("pv_a"))
    tot = st.checkbox("Grand totals", True, key=K("pv_t"))
    def make_pv(margins):
        return pd.pivot_table(df, index=rows or None, columns=cols or None, values=vals, aggfunc=agg, margins=margins, margins_name="Total", fill_value=0)
    if not (rows or cols) or not vals: st.info("Choose at least one Row (or Column) and one Value.")
    else:
        try:
            pv = make_pv(tot); show_df(pv)
            b = io.BytesIO(); pv.to_excel(b); st.download_button("⬇️ Pivot as Excel", b.getvalue(), "pivot.xlsx")
            view = st.radio("Visualise", ["None", "Heatmap", "Bar chart"], horizontal=True, key=K("pv_viz"))
            if view != "None":
                fl = make_pv(False)
                if isinstance(fl.columns, pd.MultiIndex): fl.columns = [" | ".join(map(str, c)) for c in fl.columns]
                fl.index = [" | ".join(map(str, i)) if isinstance(i, tuple) else str(i) for i in fl.index]
                fl.columns = [str(c) for c in fl.columns]
                show_fig(px.imshow(fl, text_auto=".2s", aspect="auto", color_continuous_scale="Blues") if view == "Heatmap" else px.bar(fl, barmode="group"), "pv_fig")
        except Exception as e: st.error(f"Could not build pivot: {e}")

# ------------------------------------------------------------------ 6 chart builder
with tabs[7]:
    df = fdf
    slicer_note()
    spec = ("Bar", (good_cats(df) or df.columns.tolist())[0], measure or "(none)", "sum", "(none)")
    kw = chart_controls(df, "cb", spec)
    o1, o2, o3 = st.columns(3)
    grain = o1.selectbox("Date grouping", list(GRAINS), index=2, key=K("cb_g")); topn = o2.slider("Top N", 3, 50, 15, key=K("cb_n")); ttl = o3.text_input("Title (optional)", key=K("cb_t"))
    st.caption("Histogram/Box use *X* as the numeric column. Scatter needs X and Y numeric.")
    try: fig = build_chart(df, grain=grain, top_n=topn, title=ttl or None, **kw); show_fig(fig, "cb_fig"); st.download_button("⬇️ Chart as HTML", fig.to_html(), "chart.html")
    except Exception as e: st.warning(f"Pick compatible columns for this chart type. ({e})")

# ------------------------------------------------------------------ 7 dashboard
with tabs[8]:
    df = fdf
    slicer_note()
    d = df
    with st.expander("🔍 Filters", expanded=False):
        fcs = st.multiselect("Filter on columns", df.columns, key=K("db_f"))
        for c in fcs:
            if pd.api.types.is_numeric_dtype(df_full[c]) and df_full[c].notna().any() and df_full[c].min() != df_full[c].max():
                lo, hi = st.slider(c, float(df_full[c].min()), float(df_full[c].max()), (float(df_full[c].min()), float(df_full[c].max())), key=K(f"fl_{c}")); d = d[d[c].between(lo, hi)]
            elif pd.api.types.is_datetime64_any_dtype(df_full[c]):
                r = st.date_input(c, (df_full[c].min().date(), df_full[c].max().date()), key=K(f"fl_{c}"))
                if len(r) == 2: d = d[(d[c] >= pd.Timestamp(r[0])) & (d[c] <= pd.Timestamp(r[1]) + pd.Timedelta(days=1))]
            else:
                v = st.multiselect(c, sorted(df_full[c].dropna().unique().tolist(), key=str), key=K(f"fl_{c}"))
                if v: d = d[d[c].isin(v)]
    st.caption(f"Showing {len(d):,} of {len(df):,} rows")
    kdef = [("(rows)", "count")] + [(c, "sum") for c in ([measure] if measure else []) + [x for x in num if x != measure and not is_id(x)]][:3]
    with st.expander("⚙️ Customise KPIs and charts"):
        nk = st.slider("KPI cards", 1, 4, min(4, len(kdef)), key=K("db_nk")); nc = st.slider("Charts", 1, 6, 4, key=K("db_nc"))
        kp = []
        for j, kc in enumerate(st.columns(nk)):
            dv = kdef[j] if j < len(kdef) else ("(rows)", "count")
            col = kc.selectbox(f"KPI {j+1}", ["(rows)"] + num, index=(["(rows)"] + num).index(dv[0]) if dv[0] in ["(rows)"] + num else 0, key=K(f"kp{j}c"))
            ag = kc.selectbox("Aggregation", AGGS, index=AGGS.index(dv[1]), key=K(f"kp{j}a")); kp.append((col, ag))
        cats_, specs = good_cats(df), []
        if cats_ and measure: specs.append(("Bar", cats_[0], measure, "sum", "(none)"))
        if dt and measure: specs.append(("Line", dt[0], measure, "sum", "(none)"))
        if len(cats_) > 1 and measure: specs.append(("Pie", cats_[1], measure, "sum", "(none)"))
        if measure: specs.append(("Histogram", measure, "(none)", "sum", "(none)"))
        nums = [c for c in num if not is_id(c)]
        if len(nums) > 1: specs.append(("Scatter", nums[0], nums[1], "sum", cats_[0] if cats_ else "(none)"))
        if len(cats_) > 2 and measure: specs.append(("Bar", cats_[2], measure, "sum", cats_[0]))
        while len(specs) < 6: specs.append(("Bar", (cats_ or df.columns.tolist())[0], "(none)", "count", "(none)"))
        cfg = [chart_controls(df, f"dc{i}", specs[i]) for i in range(nc)]
    kcols = st.columns(len(kp)); cards = []
    for kc, (col, ag) in zip(kcols, kp):
        v = len(d) if col == "(rows)" else getattr(d[col], ag if ag != "count" else "count")()
        label = "Rows" if col == "(rows)" else f"{ag.title()} of {col}"; kc.metric(label, human(v)); cards.append((label, human(v)))
    figs = []
    for i in range(0, nc, 2):
        for gc, j in zip(st.columns(2), (i, i + 1)):
            if j < nc:
                with gc:
                    try: f = build_chart(d, **cfg[j]); show_fig(f, f"dash_{j}"); figs.append(f)
                    except Exception as e: st.warning(f"Chart {j+1}: choose compatible columns ({e})")
    html = ("<html><head><meta charset='utf-8'><title>Dashboard</title></head><body style='font-family:Arial;margin:20px'>"
            f"<h1>{active} dashboard</h1><div style='display:flex;gap:16px'>" +
            "".join(f"<div style='border:1px solid #ddd;padding:12px 20px;border-radius:8px'><small>{a}</small><h2>{b}</h2></div>" for a, b in cards) +
            "</div>" + "".join(f.to_html(full_html=False, include_plotlyjs="cdn" if i == 0 else False) for i, f in enumerate(figs)) + "</body></html>")
    st.download_button("⬇️ Download dashboard (HTML)", html, f"{active}_dashboard.html", "text/html")

# ------------------------------------------------------------------ 8 insights
def generate_insights(d):
    num, cat, dt = split_cols(d); m = pick_measure(d); out = []
    out.append(("📦", f"The table has **{len(d):,} rows** and **{d.shape[1]} columns** ({len(num)} numeric, {len(cat)} text/category, {len(dt)} date)."))
    ms = d.isna().sum(); ms = ms[ms > 0].sort_values(ascending=False)
    if len(ms): out.append(("⚠️", f"**{int(ms.sum()):,} missing cells** in {len(ms)} columns. Most affected: " + ", ".join(f"**{c}** ({n/len(d):.1%})" for c, n in ms.head(3).items()) + "."))
    else: out.append(("✅", "No missing values."))
    dup = int(d.duplicated().sum())
    if dup: out.append(("♊", f"**{dup} duplicate rows** ({dup/len(d):.1%}). Remove them in the Cleaning tab."))
    if m:
        tot = d[m].sum()
        for c in good_cats(d)[:3]:
            g = d.groupby(c)[m].sum().sort_values(ascending=False)
            if len(g) > 1 and tot:
                out.append(("🏆", f"Top **{c}** by {m}: **{g.index[0]}** ({g.iloc[0]/tot:.1%} of total). Lowest: **{g.index[-1]}** ({g.iloc[-1]/tot:.1%})."))
        if dt:
            ts = d.dropna(subset=[dt[0]]).set_index(dt[0])[m].resample("MS").sum()
            if len(ts) >= 3:
                slope = np.polyfit(range(len(ts)), ts.values, 1)[0]
                out.append(("📈", f"Monthly {m} peaked in **{ts.idxmax():%b %Y}** ({human(ts.max())}) and was lowest in **{ts.idxmin():%b %Y}** ({human(ts.min())}). Overall trend: **{'upward' if slope > 0 else 'downward'}**."))
    if len(num) > 1:
        c = d[num].corr(); pr = c.where(np.triu(np.ones(c.shape), 1).astype(bool)).stack()
        if len(pr):
            a, b = pr.abs().idxmax()
            if abs(pr[(a, b)]) >= .5: out.append(("🔗", f"Strongest relationship: **{a}** and **{b}** (correlation {pr[(a, b)]:.2f})."))
    oc = []
    for c in num:
        lo, hi = iqr_bounds(d[c].dropna())
        n = int(((d[c] < lo) | (d[c] > hi)).sum())
        if n: oc.append((n, c))
    for n, c in sorted(oc, reverse=True)[:2]: out.append(("🎯", f"**{c}** has **{n} outliers** ({n/len(d):.1%} of rows)."))
    return out

with tabs[9]:
    df = fdf
    slicer_note()
    ins = generate_insights(df)
    for icon, t in ins: st.markdown(f"{icon} {t}")

# ------------------------------------------------------------------ 9 visual explorer
with tabs[10]:
    df = fdf
    slicer_note()
    st.caption("Tableau-style drag-and-drop explorer (PyGWalker). Drag fields onto the axes to build charts.")
    if st.checkbox("Launch visual explorer", key=K("gw")):
        try:
            from pygwalker.api.streamlit import StreamlitRenderer
            StreamlitRenderer(df).explorer()
        except Exception as e: st.error(f"PyGWalker could not start: {e}")

# ------------------------------------------------------------------ 10 export
def make_pdf(d, name, insights):
    from fpdf import FPDF
    lat = lambda t: t.replace("**", "").encode("latin-1", "replace").decode("latin-1")
    p = FPDF(); p.add_page(); p.set_font("Helvetica", "B", 16); nl = dict(new_x="LMARGIN", new_y="NEXT")
    p.cell(0, 10, "Data Analysis Report", **nl); p.set_font("Helvetica", "", 11)
    p.multi_cell(0, 6, lat(f"Table: {name} | Rows: {len(d):,} | Columns: {d.shape[1]}"), **nl); p.ln(3)
    p.set_font("Helvetica", "B", 13); p.cell(0, 8, "Key insights", **nl); p.set_font("Helvetica", "", 11)
    for _, t in insights: p.multi_cell(0, 6, lat("- " + re.sub(r"[^\x00-\xff]", "", t)), **nl)
    p.ln(3); p.set_font("Helvetica", "B", 13); p.cell(0, 8, "Columns", **nl); p.set_font("Helvetica", "", 10)
    for c in d.columns: p.multi_cell(0, 5, lat(f"{c} ({d[c].dtype}) - missing: {int(d[c].isna().sum())}, unique: {d[c].nunique()}"), **nl)
    return bytes(p.output())

with tabs[11]:
    df = df_full
    st.caption("Build a file first, then download it.")
    e1, e2, e3 = st.columns(3)
    e1.download_button("⬇️ Active table (CSV)", df.to_csv(index=False).encode(), f"{active}.csv", "text/csv")
    if e1.button("Prepare Excel (all tables)"): ss["x_xlsx"] = to_excel_bytes(ss.tables)
    if ss.get("x_xlsx"): e1.download_button("⬇️ Download Excel", ss["x_xlsx"], "analytics_export.xlsx")
    if e2.button("Prepare SQLite database"): ss["x_db"] = to_sqlite_bytes(ss.tables)
    if ss.get("x_db"): e2.download_button("⬇️ Download .db", ss["x_db"], "analytics.db")
    if e3.button("Prepare PDF report"):
        try: ss["x_pdf"] = make_pdf(df, active, generate_insights(df))
        except Exception as e: st.error(f"PDF error: {e}")
    if ss.get("x_pdf"): e3.download_button("⬇️ Download PDF", ss["x_pdf"], f"{active}_report.pdf", "application/pdf")
    st.info("The interactive dashboard can be downloaded as HTML from the Dashboard tab.")


# ================================================================== SMART DOMAIN DETECTION
import plotly.graph_objects as go

def has(name, key):
    norm = " ".join(re.split(r"[^a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", str(name)).lower())).strip()
    return f" {key} " in f" {norm} " or (len(key) >= 5 and key in norm)

YES = {"yes", "y", "true", "1", "left", "resigned", "attrited", "churned", "pass", "passed", "positive"}

def pick_col(d, keys, want_num=True):
    """First column matching a keyword. Yes/No style columns become a 0/1 'rate' column."""
    for k in keys or ():
        for c in list(d.columns):
            if not has(c, k): continue
            s = d[c]
            if not want_num or pd.api.types.is_numeric_dtype(s): return c
            if s.nunique() <= 3:
                d[f"{c} rate"] = s.astype("string").str.strip().str.lower().isin(YES).astype(int); return f"{c} rate"
    return None

def pick_cat(d, keys):
    for k in keys:
        for c in d.columns:
            if has(c, k) and 2 <= d[c].nunique() <= 50 and not pd.api.types.is_datetime64_any_dtype(d[c]): return c
    return None

DOMAINS = {
 "Sales / Retail": dict(
    det=["sales", "revenue", "profit", "discount", "order", "customer", "product", "quantity", "price", "region", "category", "segment", "store"],
    kpis=[("Total Sales", "sum", ("sales", "revenue", "amount"), None), ("Total Profit", "sum", ("profit",), None),
          ("Profit Margin", "ratio", ("profit",), ("sales", "revenue")), ("Orders", "nunique", ("order id", "order_id", "orderid", "invoice"), None),
          ("Avg Discount", "mean", ("discount",), None)],
    charts=[("Bar", ("category", "product", "segment"), ("sales", "revenue"), "sum"), ("Bar", ("region", "state", "city", "country"), ("sales", "revenue"), "sum"),
            ("Line", "DATE", ("sales", "revenue"), "sum"), ("Bar", ("category", "segment"), ("profit",), "sum"), ("Pie", ("segment", "region"), ("sales", "revenue"), "sum")]),
 "HR / Employees": dict(
    det=["employee", "salary", "attrition", "department", "tenure", "hire", "job", "performance", "age", "gender", "experience", "designation", "income"],
    kpis=[("Headcount", "count", None, None), ("Avg Salary", "mean", ("salary", "income", "ctc", "monthly income"), None),
          ("Attrition Rate", "yesrate", ("attrition", "left", "resigned"), None), ("Avg Age", "mean", ("age",), None), ("Avg Tenure (yrs)", "mean", ("tenure", "experience", "years at company"), None)],
    charts=[("Bar", ("department", "job role", "designation"), ("salary", "income"), "mean"), ("Bar", ("department", "job role"), ("attrition", "left"), "mean"),
            ("Histogram", ("age",), None, "sum"), ("Pie", ("gender", "department"), None, "count"), ("Bar", ("performance", "rating"), None, "count")]),
 "Education / Students": dict(
    det=["student", "marks", "score", "grade", "subject", "exam", "attendance", "class", "gpa", "result", "semester", "roll"],
    kpis=[("Students", "count", None, None), ("Avg Score", "mean", ("percentage", "score", "marks", "total", "gpa"), None),
          ("Avg Attendance", "mean", ("attendance",), None), ("Pass Rate", "yesrate", ("result", "pass"), None)],
    charts=[("Bar", ("subject", "class", "course", "department"), ("percentage", "score", "marks", "total", "gpa"), "mean"), ("Histogram", ("percentage", "score", "marks", "total", "gpa"), None, "sum"),
            ("Bar", ("gender", "section", "semester", "grade"), ("percentage", "score", "marks", "total"), "mean"), ("Scatter", ("attendance",), ("percentage", "score", "marks", "total"), "sum")]),
 "Healthcare / Patients": dict(
    det=["patient", "diagnosis", "treatment", "admission", "hospital", "disease", "bmi", "doctor", "blood", "medication", "discharge", "symptom", "billing"],
    kpis=[("Patients", "count", None, None), ("Avg Age", "mean", ("age",), None), ("Avg Billing", "mean", ("billing", "cost", "charges", "bill"), None), ("Avg Stay (days)", "mean", ("stay", "length", "duration"), None)],
    charts=[("Bar", ("diagnosis", "disease", "condition", "medical condition"), None, "count"), ("Histogram", ("age",), None, "sum"),
            ("Bar", ("department", "doctor", "hospital", "admission type"), ("billing", "cost", "charges", "bill"), "mean"), ("Pie", ("gender", "blood type", "blood group"), None, "count")]),
 "Finance / Transactions": dict(
    det=["transaction", "balance", "account", "loan", "interest", "credit", "debit", "amount", "income", "expense", "payment", "bank"],
    kpis=[("Transactions", "count", None, None), ("Total Amount", "sum", ("amount", "debit", "credit", "expense"), None), ("Avg Amount", "mean", ("amount", "debit", "credit", "expense"), None), ("Avg Balance", "mean", ("balance",), None)],
    charts=[("Bar", ("type", "category", "payment", "merchant"), ("amount", "debit", "credit", "expense"), "sum"), ("Line", "DATE", ("amount", "debit", "credit", "expense"), "sum"),
            ("Histogram", ("amount", "debit", "credit", "expense"), None, "sum"), ("Pie", ("type", "category", "payment"), None, "count")]),
 "Marketing / Ads": dict(
    det=["campaign", "clicks", "impressions", "ctr", "conversion", "spend", "leads", "cpc", "channel", "roi", "ad"],
    kpis=[("Spend", "sum", ("spend", "cost"), None), ("Clicks", "sum", ("clicks",), None), ("Impressions", "sum", ("impressions",), None),
          ("Conversions", "sum", ("conversions", "conversion", "leads"), None), ("CTR", "ratio", ("clicks",), ("impressions",))],
    charts=[("Bar", ("channel", "campaign", "platform"), ("conversions", "conversion", "leads"), "sum"), ("Bar", ("channel", "campaign", "platform"), ("spend", "cost"), "sum"),
            ("Line", "DATE", ("clicks",), "sum"), ("Scatter", ("spend", "cost"), ("conversions", "conversion", "clicks"), "sum")]),
}

def detect_domain(d):
    best, bs, hits = "General", 0, []
    for name, cfg in DOMAINS.items():
        h = [(k, c) for k in cfg["det"] for c in d.columns if has(c, k)]
        n = len({k for k, _ in h})
        if n > bs: best, bs, hits = name, n, h
    if bs < 2: return "General", 0, []
    return best, bs, sorted({c for _, c in hits}, key=str)

def compute_kpi(d, kind, keys, keys2):
    if kind == "count": return len(d), "n"
    c = pick_col(d, keys, want_num=(kind != "nunique"))
    if kind == "nunique":
        c = c or next((x for x in d.columns for k in keys if has(x, k)), None)
        return (d[c].nunique(), "n") if c else (None, "n")
    if c is None: return None, "n"
    if kind == "sum": return d[c].sum(), "n"
    if kind == "mean": return d[c].mean(), "n"
    if kind == "yesrate": return d[c].mean(), "p"
    c2 = pick_col(d, keys2)
    return (d[c].sum() / d[c2].sum(), "p") if c2 and d[c2].sum() else (None, "p")

def resolve_chart(d, dt_cols, kind, xk, yk, agg):
    if xk == "DATE": x = dt_cols[0] if dt_cols else None
    elif kind in ("Histogram", "Scatter"): x = pick_col(d, xk)
    else: x = pick_cat(d, xk)
    y = pick_col(d, yk) if yk else None
    if x is None: return None
    if kind in ("Bar", "Line", "Pie") and y is None and agg != "count": return None
    if kind == "Scatter" and y is None: return None
    return dict(kind=kind, x=x, y=y or "(none)", agg=agg, color="(none)")

with tabs[0]:
    df = fdf
    slicer_note()
    dom, nsig, cols_hit = detect_domain(df)
    c1, c2 = st.columns([2, 1])
    with c1:
        st.markdown(f"### 🧠 Detected domain: **{dom}**")
        st.caption(f"{nsig} matching signals in columns: {', '.join(map(str, cols_hit[:10]))}" if nsig else "No specific domain recognised, showing a general overview.")
    dom = c2.selectbox("Override domain", ["General"] + list(DOMAINS), index=(["General"] + list(DOMAINS)).index(dom), key=K("sd_dom"))
    show_report(active, expanded=False)
    d2 = df.copy(); k_out = []
    if dom != "General":
        for label, kind, keys, keys2 in DOMAINS[dom]["kpis"]:
            v, f = compute_kpi(d2, kind, keys, keys2)
            if v is not None and not (isinstance(v, float) and np.isnan(v)): k_out.append((label, f"{v:.1%}" if f == "p" else human(v)))
        cfgs = [resolve_chart(d2, dt, *c) for c in DOMAINS[dom]["charts"]]
    else:
        k_out = [("Rows", human(len(d2)))] + ([(f"Total {measure}", human(d2[measure].sum())), (f"Average {measure}", human(d2[measure].mean()))] if measure else [])
        gc = good_cats(d2); cfgs = []
        if gc and measure: cfgs.append(dict(kind="Bar", x=gc[0], y=measure, agg="sum", color="(none)"))
        if dt and measure: cfgs.append(dict(kind="Line", x=dt[0], y=measure, agg="sum", color="(none)"))
        if len(gc) > 1 and measure: cfgs.append(dict(kind="Pie", x=gc[1], y=measure, agg="sum", color="(none)"))
        if measure: cfgs.append(dict(kind="Histogram", x=measure, y="(none)", agg="sum", color="(none)"))
    cfgs = [c for c in cfgs if c]
    if k_out:
        for kc, (lab, val) in zip(st.columns(len(k_out)), k_out): kc.metric(lab, val)
    for i in range(0, len(cfgs), 2):
        for gc_, j in zip(st.columns(2), (i, i + 1)):
            if j < len(cfgs):
                with gc_:
                    try: show_fig(build_chart(d2, **cfgs[j]), f"sd_{j}")
                    except Exception as e: st.warning(f"Chart skipped: {e}")
    st.markdown("#### 💡 Top insights")
    for icon, t in generate_insights(df)[:5]: st.markdown(f"{icon} {t}")
    st.caption("Wrong domain? Use the override box above. Charts use only columns that exist in your data.")

# ================================================================== WHY DID IT CHANGE?
def period_labels(s, grain): return s.dt.to_period(GRAINS[grain]).astype(str)

def driver_table(d, metric, agg, ma, mb, dims):
    A, B = d[ma], d[mb]
    tot = lambda x: len(x) if agg == "count" else x[metric].sum()
    ta, tb = tot(A), tot(B); delta = tb - ta; rows = []
    for dim in dims:
        ga = A.groupby(dim).size() if agg == "count" else A.groupby(dim)[metric].sum()
        gb = B.groupby(dim).size() if agg == "count" else B.groupby(dim)[metric].sum()
        j = pd.concat([ga.rename("A"), gb.rename("B")], axis=1).fillna(0); j["delta"] = j.B - j.A
        for v, r in j.iterrows(): rows.append((dim, str(v), r.A, r.B, r.delta))
    out = pd.DataFrame(rows, columns=["dimension", "value", "before", "after", "change"])
    sg = np.sign(delta)
    gross = out.groupby("dimension").change.transform(lambda x: x[np.sign(x) == sg].sum())
    out["share_of_change"] = out.change / gross.replace(0, np.nan) if delta else np.nan
    return ta, tb, delta, out

def waterfall(o, ta, tb, la, lb, topn=8):
    o = o.reindex(o.change.abs().sort_values(ascending=False).index); top = o.head(topn)
    xs, ys = [la] + top.value.tolist(), [ta] + top.change.tolist()
    rest = o.iloc[topn:].change.sum()
    if len(o) > topn: xs.append("Others"); ys.append(rest)
    gap = (tb - ta) - sum(ys[1:])
    if abs(gap) > 1e-9: xs.append("Unassigned"); ys.append(gap)
    xs.append(lb); ys.append(tb)
    f = go.Figure(go.Waterfall(x=xs, y=ys, measure=["absolute"] + ["relative"] * (len(xs) - 2) + ["total"],
                               increasing={"marker": {"color": "#2e9e5b"}}, decreasing={"marker": {"color": "#d64545"}}, totals={"marker": {"color": "#4a6fa5"}}))
    f.update_layout(title="What moved the number (waterfall)", showlegend=False); return f

with tabs[1]:
    df = fdf
    slicer_note()
    st.caption("Splits a change across every category and ranks what drove it. This shows **where** the change came from; it does not prove the real-world cause.")
    if not num: st.info("This analysis needs at least one numeric column.")
    else:
        w1, w2, w3 = st.columns(3)
        metric = w1.selectbox("Metric", num, index=num.index(measure) if measure in num else 0, key=K("wc_m"))
        agg = w2.selectbox("Measure as", ["sum", "count"], key=K("wc_a"))
        modes = (["Two time periods"] if dt else []) + ["Two groups"]
        mode = w3.radio("Compare", modes, horizontal=True, key=K("wc_mode"))
        mask_a = mask_b = None; la = lb = ""; skip = None; ready = False
        if mode == "Two time periods":
            dcol = st.selectbox("Date column", dt, key=K("wc_d")) if len(dt) > 1 else dt[0]
            grain = st.selectbox("Period size", ["Month", "Quarter", "Year", "Week"], key=K("wc_g"))
            labs = period_labels(df[dcol], grain); periods = sorted(p for p in labs.dropna().unique() if p != "NaT")
            if len(periods) < 2: st.info("Need at least two periods in this date column.")
            else:
                ser = (df.assign(_p=labs).groupby("_p").size() if agg == "count" else df.assign(_p=labs).groupby("_p")[metric].sum())
                ser = ser[ser.index.isin(periods)].sort_index(); pc = ser.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
                ka, kb = K(f"wc_pa_{grain}_{SIG}"), K(f"wc_pb_{grain}_{SIG}")
                if len(pc):
                    big = pc.abs().idxmax(); prev = ser.index[ser.index.get_loc(big) - 1]
                    def jump(a, b, ka=ka, kb=kb): ss[ka] = a; ss[kb] = b
                    st.button(f"⚡ Jump to the biggest swing: {prev} → {big} ({pc[big]:+.0%})", on_click=jump, args=(prev, big))
                p1, p2 = st.columns(2)
                la = p1.selectbox("Before (baseline)", periods, index=len(periods) - 2, key=ka); lb = p2.selectbox("After (compare)", periods, index=len(periods) - 1, key=kb)
                mask_a, mask_b, ready = (labs == la), (labs == lb), la != lb
        else:
            gcs = [c for c in split_cols(df)[1] if 2 <= df[c].nunique() <= 100]
            if not gcs: st.info("Needs a text column with 2 or more groups.")
            else:
                gcol = st.selectbox("Compare groups of", gcs, key=K("wc_gc")); vals = sorted(df[gcol].dropna().astype(str).unique())
                p1, p2 = st.columns(2); la = p1.selectbox("Group A (baseline)", vals, key=K(f"wc_va_{SIG}")); lb = p2.selectbox("Group B (compare)", vals, index=min(1, len(vals) - 1), key=K(f"wc_vb_{SIG}"))
                mask_a, mask_b, skip, ready = (df[gcol].astype(str) == la), (df[gcol].astype(str) == lb), gcol, la != lb
        if ready:
            dims = [c for c in good_cats(df) if c != skip]
            if not dims: st.info("No category columns (with 2-50 values) found to explain the change.")
            else:
                ta, tb, delta, out = driver_table(df, metric, agg, mask_a, mask_b, dims)
                name = f"Count of rows" if agg == "count" else metric
                if delta == 0: st.info(f"{name} did not change between {la} and {lb}.")
                else:
                    up = delta > 0; pct = delta / ta if ta else np.nan
                    st.markdown(f"## {'📈' if up else '📉'} {name} {'rose' if up else 'fell'} " + (f"**{abs(pct):.1%}**" if pd.notna(pct) else "") + f" from **{la}** to **{lb}** ({human(ta)} → {human(tb)})")
                    same = out[np.sign(out.change) == np.sign(delta)].reindex(out[np.sign(out.change) == np.sign(delta)].change.abs().sort_values(ascending=False).index)
                    opp = out[np.sign(out.change) == -np.sign(delta)]
                    bullets = []
                    for _, r in same.head(4).iterrows():
                        bullets.append(f"**{r.dimension} = {r.value}**: {'+' if r.change > 0 else '-'}{human(abs(r.change))} (**{abs(r.share_of_change):.0%}** of all the {'increase' if up else 'decrease'})")
                    conc = out[np.sign(out.change) == np.sign(delta)].groupby("dimension").share_of_change.apply(lambda s: s.abs().nlargest(2).sum()).sort_values(ascending=False)
                    if len(conc) >= 2:
                        d1, d2_ = conc.index[:2]
                        A_, B_ = df[mask_a], df[mask_b]
                        ga = A_.groupby([d1, d2_]).size() if agg == "count" else A_.groupby([d1, d2_])[metric].sum()
                        gb = B_.groupby([d1, d2_]).size() if agg == "count" else B_.groupby([d1, d2_])[metric].sum()
                        cb = pd.concat([ga.rename("A"), gb.rename("B")], axis=1).fillna(0); cb["chg"] = cb.B - cb.A
                        cb = cb[np.sign(cb.chg) == np.sign(delta)].sort_values("chg", key=abs, ascending=False); gross_c = cb.chg.sum()
                        if len(cb):
                            (v1, v2), r = cb.index[0], cb.iloc[0]
                            bullets.insert(0, f"🎯 Zooming in: **{v1} + {v2}** ({d1} × {d2_}) alone accounts for **{abs(r.chg / gross_c):.0%}** of the {'increase' if up else 'decrease'}")
                    if len(opp):
                        r = opp.reindex(opp.change.abs().sort_values(ascending=False).index).iloc[0]
                        bullets.append(f"↔️ Partly offset by **{r.dimension} = {r.value}** moving the other way ({'+' if r.change > 0 else '-'}{human(abs(r.change))})")
                    st.markdown("### Main drivers"); st.markdown("\n".join(f"- {b}" for b in bullets))
                    best = conc.index[0] if len(conc) else dims[0]
                    sd = st.selectbox("Break the change down by", dims, index=dims.index(best), key=K("wc_dim"))
                    show_fig(waterfall(out[out.dimension == sd], ta, tb, str(la), str(lb)), "wc_fig")
                    with st.expander("Full driver table"):
                        t = out.reindex(out.change.abs().sort_values(ascending=False).index).copy(); t["share_of_change"] = (t.share_of_change * 100).round(1); st.caption("Share = this value's part of all the movement in the same direction within its category column.")
                        show_df(t.rename(columns={"share_of_change": "share of change %"}).round(2), hide_index=True)
                        st.download_button("⬇️ Driver table CSV", t.to_csv(index=False).encode(), "drivers.csv", "text/csv")
