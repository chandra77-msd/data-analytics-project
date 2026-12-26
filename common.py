"""Shared helpers used by several pages."""
import os, sqlite3, tempfile, warnings
import pandas as pd
import streamlit as st


def show_df(d, **kw):
    try: st.dataframe(d, width="stretch", **kw)
    except Exception: st.dataframe(d, use_container_width=True, **kw)


def show_fig(fig, key=None):
    try: st.plotly_chart(fig, width="stretch", key=key)
    except Exception: st.plotly_chart(fig, use_container_width=True, key=key)


def split_cols(d):
    num = d.select_dtypes(include="number").columns.tolist()
    dt = d.select_dtypes(include=["datetime", "datetimetz"]).columns.tolist()
    cat = [c for c in d.columns if c not in num and c not in dt]
    return num, cat, dt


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


def read_upload(f):
    """Read an uploaded CSV / Excel / JSON / SQLite file into {table_name: DataFrame}."""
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
