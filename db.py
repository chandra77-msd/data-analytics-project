"""Database layer: users, datasets, activity log, settings.
Uses SQLite locally and any SQLAlchemy database (e.g. free hosted Postgres) when DATABASE_URL is set."""
import hashlib, hmac, io, os, re, secrets as pysecrets
from datetime import datetime, timedelta, timezone

import pandas as pd
import streamlit as st
from sqlalchemy import (Column, DateTime, Integer, LargeBinary, MetaData, String, Table, Text, and_, create_engine,
                        delete, desc, func, insert, select, update)

TZ = timedelta(hours=5, minutes=30)          # times are shown in IST
DEFAULT_ADMIN_EMAIL = "admin@local.test"
DEFAULT_ADMIN_PASSWORD = "admin12345"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DEFAULTS = {"require_approval": "1", "allow_signup": "1", "max_upload_mb": "25", "max_datasets": "10", "announcement": ""}


def now(): return datetime.now(timezone.utc).replace(tzinfo=None)
def local(t): return (t + TZ).strftime("%d %b %Y, %H:%M") if t is not None and not pd.isna(t) else ""


def _secret(name, default=None):
    try:
        if name in st.secrets: return st.secrets[name]
    except Exception: pass
    return os.environ.get(name, default)


@st.cache_resource
def engine():
    url = _secret("DATABASE_URL") or "sqlite:///analytics_platform.db"
    if url.startswith("postgres://"): url = url.replace("postgres://", "postgresql://", 1)
    kw = {"pool_pre_ping": True}
    if url.startswith("sqlite"): kw["connect_args"] = {"check_same_thread": False}
    return create_engine(url, **kw)


def is_sqlite(): return engine().url.get_backend_name() == "sqlite"


meta = MetaData()
users = Table("users", meta,
    Column("id", Integer, primary_key=True, autoincrement=True), Column("name", String(120)), Column("email", String(255), unique=True, index=True),
    Column("pw_hash", String(255)), Column("salt", String(64)), Column("role", String(20)), Column("status", String(20)),
    Column("created_at", DateTime), Column("last_login", DateTime), Column("login_count", Integer, default=0),
    Column("failed", Integer, default=0), Column("locked_until", DateTime))
datasets = Table("datasets", meta,
    Column("id", Integer, primary_key=True, autoincrement=True), Column("user_id", Integer, index=True), Column("name", String(200)),
    Column("n_rows", Integer), Column("n_cols", Integer), Column("size_bytes", Integer), Column("fmt", String(10)),
    Column("data", LargeBinary), Column("created_at", DateTime))
activity = Table("activity", meta,
    Column("id", Integer, primary_key=True, autoincrement=True), Column("ts", DateTime, index=True), Column("user_id", Integer),
    Column("email", String(255)), Column("action", String(60)), Column("detail", Text))
settings = Table("settings", meta, Column("skey", String(60), primary_key=True), Column("svalue", Text))


# ---------------------------------------------------------------- settings
def get_setting(k):
    with engine().connect() as c:
        r = c.execute(select(settings.c.svalue).where(settings.c.skey == k)).first()
    return r[0] if r else DEFAULTS.get(k, "")


def set_setting(k, v):
    with engine().begin() as c:
        res = c.execute(update(settings).where(settings.c.skey == k).values(svalue=str(v)))
        if res.rowcount == 0: c.execute(insert(settings).values(skey=k, svalue=str(v)))


# ---------------------------------------------------------------- passwords / users
def _hash(pw, salt): return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()


def create_user(name, email, password, role="user", status=None):
    email = (email or "").strip().lower(); name = (name or "").strip()
    if not name: return False, "Please enter your name."
    if not EMAIL_RE.match(email): return False, "Please enter a valid email address."
    if len(password or "") < 8: return False, "Password must be at least 8 characters."
    if status is None: status = "pending" if get_setting("require_approval") == "1" else "active"
    salt = pysecrets.token_hex(16)
    with engine().begin() as c:
        if c.execute(select(users.c.id).where(users.c.email == email)).first(): return False, "An account with this email already exists."
        c.execute(insert(users).values(name=name, email=email, pw_hash=_hash(password, salt), salt=salt, role=role, status=status,
                                       created_at=now(), login_count=0, failed=0))
    log("signup", f"role={role}, status={status}", email=email)
    return True, status


def authenticate(email, password):
    email = (email or "").strip().lower(); msg = None; user = None
    with engine().begin() as c:
        u = c.execute(select(users).where(users.c.email == email)).mappings().first()
        if not u: return None, "Incorrect email or password."
        if u["locked_until"] and u["locked_until"] > now(): return None, "Too many failed attempts. Please try again in a few minutes."
        if not hmac.compare_digest(_hash(password or "", u["salt"]), u["pw_hash"]):
            f = (u["failed"] or 0) + 1; vals = {"failed": f}
            if f >= 5: vals = {"failed": 0, "locked_until": now() + timedelta(minutes=10)}
            c.execute(update(users).where(users.c.id == u["id"]).values(**vals)); msg = "Incorrect email or password."
        elif u["status"] != "active":
            msg = {"pending": "Your account is waiting for administrator approval.", "blocked": "Your account has been blocked. Contact the administrator.",
                   "rejected": "Your sign-up request was rejected."}.get(u["status"], "Your account is not active.")
        else:
            c.execute(update(users).where(users.c.id == u["id"]).values(last_login=now(), login_count=(u["login_count"] or 0) + 1, failed=0, locked_until=None))
            user = {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"], "status": u["status"]}
    if user: log("login", user=user)
    else: log("login_failed", msg, email=email)
    return user, msg


def get_user(uid):
    with engine().connect() as c:
        u = c.execute(select(users.c.id, users.c.name, users.c.email, users.c.role, users.c.status).where(users.c.id == uid)).mappings().first()
    return dict(u) if u else None


def list_users():
    cols = ["id", "name", "email", "role", "status", "created_at", "last_login", "login_count"]
    with engine().connect() as c:
        rows = c.execute(select(*[users.c[k] for k in cols]).order_by(desc(users.c.created_at))).mappings().all()
        cnt = dict(c.execute(select(datasets.c.user_id, func.count()).group_by(datasets.c.user_id)).all())
    d = pd.DataFrame([dict(r) for r in rows], columns=cols)
    d["datasets"] = d["id"].map(cnt).fillna(0).astype(int)
    return d


def _admins():
    with engine().connect() as c:
        return c.execute(select(func.count()).select_from(users).where(and_(users.c.role == "admin", users.c.status == "active"))).scalar()


def set_status(uid, status, actor):
    t = get_user(uid)
    if not t: return False, "User not found."
    if status != "active":
        if uid == actor["id"]: return False, "You cannot do that to your own account."
        if t["role"] == "admin" and t["status"] == "active" and _admins() <= 1: return False, "At least one active admin is required."
    with engine().begin() as c: c.execute(update(users).where(users.c.id == uid).values(status=status))
    log("admin_set_status", f"{t['email']} -> {status}", user=actor); return True, f"{t['email']} is now {status}."


def set_role(uid, role, actor):
    t = get_user(uid)
    if not t: return False, "User not found."
    if role != "admin" and t["role"] == "admin" and (uid == actor["id"] or _admins() <= 1): return False, "You cannot remove the last admin (or your own admin role)."
    with engine().begin() as c: c.execute(update(users).where(users.c.id == uid).values(role=role))
    log("admin_set_role", f"{t['email']} -> {role}", user=actor); return True, f"{t['email']} is now {role}."


def reset_password(uid, new_pw, actor):
    if len(new_pw or "") < 8: return False, "Password must be at least 8 characters."
    t = get_user(uid)
    if not t: return False, "User not found."
    salt = pysecrets.token_hex(16)
    with engine().begin() as c: c.execute(update(users).where(users.c.id == uid).values(pw_hash=_hash(new_pw, salt), salt=salt, failed=0, locked_until=None))
    log("admin_reset_password", t["email"], user=actor); return True, f"Password reset for {t['email']}."


def change_password(uid, old, new):
    if len(new or "") < 8: return False, "New password must be at least 8 characters."
    with engine().begin() as c:
        u = c.execute(select(users.c.salt, users.c.pw_hash).where(users.c.id == uid)).first()
        if not u or not hmac.compare_digest(_hash(old or "", u[0]), u[1]): return False, "Current password is incorrect."
        salt = pysecrets.token_hex(16)
        c.execute(update(users).where(users.c.id == uid).values(pw_hash=_hash(new, salt), salt=salt))
    log("password_changed"); return True, "Password updated."


def delete_user(uid, actor):
    t = get_user(uid)
    if not t: return False, "User not found."
    if uid == actor["id"]: return False, "You cannot delete your own account."
    if t["role"] == "admin" and _admins() <= 1: return False, "At least one active admin is required."
    with engine().begin() as c:
        c.execute(delete(datasets).where(datasets.c.user_id == uid)); c.execute(delete(users).where(users.c.id == uid))
    log("admin_delete_user", t["email"], user=actor); return True, f"Deleted {t['email']} and their datasets."


def seed_admin():
    with engine().connect() as c:
        has = c.execute(select(func.count()).select_from(users).where(users.c.role == "admin")).scalar()
    if not has:
        create_user("Owner", _secret("ADMIN_EMAIL") or DEFAULT_ADMIN_EMAIL, _secret("ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD, role="admin", status="active")


@st.cache_resource
def init():
    meta.create_all(engine()); seed_admin(); return True


# ---------------------------------------------------------------- datasets
def _to_bytes(df):
    b = io.BytesIO()
    try: df.to_parquet(b, index=False); return b.getvalue(), "parquet"
    except Exception:
        b = io.BytesIO(); df.to_csv(b, index=False); return b.getvalue(), "csv"


def _from_bytes(data, fmt):
    return pd.read_parquet(io.BytesIO(data)) if fmt == "parquet" else pd.read_csv(io.BytesIO(data))


def save_dataset(user, name, df):
    df = df.copy(); df.columns = [str(c) for c in df.columns]
    data, fmt = _to_bytes(df)
    limit_mb, limit_n = int(get_setting("max_upload_mb") or 25), int(get_setting("max_datasets") or 10)
    if len(data) > limit_mb * 1024 * 1024: return False, f"Not saved: dataset is {len(data)/1e6:.1f} MB (limit {limit_mb} MB)."
    vals = dict(name=str(name)[:200], n_rows=len(df), n_cols=df.shape[1], size_bytes=len(data), fmt=fmt, data=data, created_at=now())
    with engine().begin() as c:
        ex = c.execute(select(datasets.c.id).where(and_(datasets.c.user_id == user["id"], datasets.c.name == vals["name"]))).first()
        if ex: c.execute(update(datasets).where(datasets.c.id == ex[0]).values(**vals))
        else:
            n = c.execute(select(func.count()).select_from(datasets).where(datasets.c.user_id == user["id"])).scalar()
            if user["role"] != "admin" and n >= limit_n: return False, f"Not saved: you reached the limit of {limit_n} saved datasets. Delete one first."
            c.execute(insert(datasets).values(user_id=user["id"], **vals))
    log("upload", f"{vals['name']} ({vals['n_rows']} rows)", user=user); return True, "Saved to your workspace."


def list_datasets(user_id=None):
    cols = ["id", "user_id", "owner", "name", "n_rows", "n_cols", "size_bytes", "created_at"]
    q = (select(datasets.c.id, datasets.c.user_id, users.c.email.label("owner"), datasets.c.name, datasets.c.n_rows, datasets.c.n_cols,
                datasets.c.size_bytes, datasets.c.created_at)
         .select_from(datasets.join(users, datasets.c.user_id == users.c.id, isouter=True)).order_by(desc(datasets.c.created_at)))
    if user_id is not None: q = q.where(datasets.c.user_id == user_id)
    with engine().connect() as c: rows = c.execute(q).mappings().all()
    return pd.DataFrame([dict(r) for r in rows], columns=cols)


def get_dataset(did, requester):
    with engine().connect() as c:
        r = c.execute(select(datasets.c.user_id, datasets.c.name, datasets.c.data, datasets.c.fmt).where(datasets.c.id == did)).first()
    if not r or not (requester["role"] == "admin" or r[0] == requester["id"]): return None
    log("open_dataset", r[1], user=requester); return r[1], _from_bytes(r[2], r[3])


def delete_dataset(did, requester):
    with engine().begin() as c:
        r = c.execute(select(datasets.c.user_id, datasets.c.name).where(datasets.c.id == did)).first()
        if not r or not (requester["role"] == "admin" or r[0] == requester["id"]): return False
        c.execute(delete(datasets).where(datasets.c.id == did))
    log("delete_dataset", r[1], user=requester); return True


# ---------------------------------------------------------------- activity log & stats
def log(action, detail="", user=None, email=None):
    try:
        u = user or st.session_state.get("user") or {}
        with engine().begin() as c:
            c.execute(insert(activity).values(ts=now(), user_id=u.get("id"), email=email or u.get("email"), action=action, detail=str(detail)[:1000]))
    except Exception: pass


def activity_df(limit=1000, email=None, action=None):
    q = select(activity.c.ts, activity.c.email, activity.c.action, activity.c.detail).order_by(desc(activity.c.id)).limit(limit)
    if email: q = q.where(activity.c.email == email)
    if action: q = q.where(activity.c.action == action)
    with engine().connect() as c: rows = c.execute(q).mappings().all()
    return pd.DataFrame([dict(r) for r in rows], columns=["ts", "email", "action", "detail"])


def clear_activity(days):
    with engine().begin() as c: c.execute(delete(activity).where(activity.c.ts < now() - timedelta(days=days)))


def overview():
    with engine().connect() as c:
        by = dict(c.execute(select(users.c.status, func.count()).group_by(users.c.status)).all())
        n_ds = c.execute(select(func.count()).select_from(datasets)).scalar()
        size = c.execute(select(func.coalesce(func.sum(datasets.c.size_bytes), 0)).select_from(datasets)).scalar()
        logins = c.execute(select(func.count()).select_from(activity).where(and_(activity.c.action == "login", activity.c.ts >= now() - timedelta(hours=24)))).scalar()
    return dict(total=sum(by.values()), active=by.get("active", 0), pending=by.get("pending", 0), blocked=by.get("blocked", 0) + by.get("rejected", 0),
                datasets=n_ds, storage_mb=(size or 0) / 1e6, logins_24h=logins)
