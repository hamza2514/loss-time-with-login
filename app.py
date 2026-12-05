import os
import io
import json
import re
import time
import base64
import yaml
from yaml.loader import SafeLoader
import streamlit as st
import streamlit_authenticator as stauth
import psycopg2
import psycopg2.pool
import pandas as pd
import numpy as np
from copy import copy
from datetime import date, datetime, timezone, timedelta
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from streamlit_autorefresh import st_autorefresh

# ----------------------------------------------------------------------------
# TIMEZONE — Pakistan Standard Time, fixed UTC+5 (no DST observed)
# ----------------------------------------------------------------------------
PKT = timezone(timedelta(hours=5))


def now_pkt():
    return datetime.now(PKT)


def today_pkt():
    return now_pkt().date()


def parse_dt(iso_str):
    """Parse a stored ISO timestamp; treat old naive timestamps as already-PKT."""
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=PKT)
    return dt


# ----------------------------------------------------------------------------
# CONFIG
# ----------------------------------------------------------------------------
st.set_page_config(page_title="Loss Time Tracker | Artistic Milliners", page_icon="🏭", layout="wide")

DATABASE_URL_SECRET = "DATABASE_URL"  # set this in Streamlit Secrets (Neon connection string)
LOGO_PATH = "logo.jpg"
COMPANY_NAME = "Artistic Milliners"
DEFAULT_UNIT = "AM-4CT2"  # legacy rows saved before units existed belong to this unit

CATEGORIES = [
    "Trim Issues / Fabric Issue",
    "WIP/Feeding Issues",
    "Cutting Delays",
    "Quality Issue",
    "Maintenance Issue",
    "Changeover Time",
    "Technical Issue",
    "Line Discipline",
    "HR Issue",
    "Plan Change Issues",
    "Hanger Issues",
    "Making FTL Pcs",
    "Making Re-cuts Pcs",
    "Other",
]

PALETTE = {
    "navy": "#1a3c6e",
    "teal": "#0e8a7d",
    "amber": "#e08e0b",
    "plum": "#8e44ad",
    "rose": "#c0392b",
    "sky": "#2980b9",
    "green": "#27ae60",
    "gray": "#8a94a6",
}
CATEGORY_COLORS = px.colors.qualitative.Bold
CHART_H = 330                     # bigger, readable charts (some scrolling is fine)
CHART_MARGIN = dict(t=40, b=40, l=20, r=20)

# ----------------------------------------------------------------------------
# THEME / CSS
# ----------------------------------------------------------------------------
st.markdown(
    """
    <style>
    .stApp { background-color: #ffffff; }
    .block-container {
        padding-top: 1rem;
        padding-bottom: 1rem;
        max-width: 1500px;
    }
    section[data-testid="stSidebar"] { background-color: #f7f9fc; }
    div[data-testid="stForm"] {
        background-color: #fbfcfe;
        border: 1px solid #e3e8f0;
        border-radius: 12px;
        padding: 16px 20px 6px 20px;
    }
    .stTabs [data-baseweb="tab-list"] { gap: 4px; }
    .stTabs [data-baseweb="tab"] {
        background-color: #f0f2f6;
        border-radius: 8px 8px 0 0;
        padding: 7px 16px;
        font-weight: 600;
        font-size: 14px;
    }
    .stTabs [aria-selected="true"] {
        background-color: #1a3c6e !important;
        color: #ffffff !important;
    }
    div.stButton > button, div.stFormSubmitButton > button {
        border-radius: 8px;
        font-weight: 700;
        padding: 0.35rem 1.2rem;
    }
    [data-testid="stMetricValue"] { font-size: 22px; }
    </style>
    """,
    unsafe_allow_html=True,
)


def section_header(text, color=PALETTE["navy"], emoji=""):
    st.markdown(
        f"<div style='color:{color}; border-bottom:2px solid {color}; "
        f"padding-bottom:4px; margin-top:14px; margin-bottom:8px; "
        f"font-weight:700; font-size:16px;'>{emoji} {text}</div>",
        unsafe_allow_html=True,
    )


def kpi_card(label, value, color1, color2):
    st.markdown(
        f"""
        <div style="background: linear-gradient(135deg,{color1},{color2});
                    padding:14px 18px; border-radius:12px; text-align:center;
                    color:#ffffff; box-shadow: 0 4px 10px rgba(0,0,0,0.12);">
            <div style="font-size:12px; font-weight:700; letter-spacing:0.5px;
                        text-transform:uppercase; opacity:0.92;">{label}</div>
            <div style="font-size:26px; font-weight:800; margin-top:4px;">{value}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


@st.cache_data
def _logo_data_uri():
    if not os.path.exists(LOGO_PATH):
        return None
    with open(LOGO_PATH, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    return f"data:image/jpeg;base64,{b64}"


def brand_header(center=False, unit=None, subtitle=None):
    """Single self-contained flex block: logo + wordmark.
    `unit` shows an 'Unit: X' line (used once logged in).
    `subtitle` shows plain text instead (used on the login screen, unit not chosen yet).
    Built as one single-line HTML string on purpose — a blank line inside an
    unsafe_allow_html block makes Streamlit's markdown parser bail out of raw-HTML
    mode partway through and print a stray closing tag as visible text."""
    logo_uri = _logo_data_uri()
    logo_html = f"<img src='{logo_uri}' style='height:52px; width:auto; flex-shrink:0;'/>" if logo_uri else ""
    justify = "center" if center else "flex-start"
    if subtitle:
        extra_line = f"<div style='font-size:13px; color:#666; font-weight:600;'>{subtitle}</div>"
    elif unit:
        extra_line = f"<div style='font-size:13px; color:#666; font-weight:600;'>Unit: {unit}</div>"
    else:
        extra_line = ""
    html = (
        f"<div style='display:flex; align-items:center; gap:16px; justify-content:{justify}; padding:4px 0 10px 0;'>"
        f"{logo_html}"
        f"<div style='line-height:1.35;'>"
        f"<div style='font-size:12px; letter-spacing:1.5px; color:{PALETTE['gray']}; font-weight:700; text-transform:uppercase;'>{COMPANY_NAME}</div>"
        f"<div style='font-size:23px; font-weight:800; color:{PALETTE['navy']};'>Line Loss Time Tracker</div>"
        f"{extra_line}"
        f"</div>"
        f"</div>"
    )
    st.markdown(html, unsafe_allow_html=True)


def fmt_ddmmyyyy(iso_str):
    return datetime.strptime(iso_str, "%Y-%m-%d").strftime("%d-%m-%Y")


@st.cache_data(show_spinner=False, max_entries=6)
def to_excel_bytes(df):
    """Cached on the table's contents, so it is only rebuilt when the data actually
    changes (not on every click). Uses openpyxl's streaming writer, several times
    faster than pandas.to_excel."""
    from openpyxl import Workbook
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Loss Time Data")
    ws.append([str(c) for c in df.columns])
    clean = df.astype(object).where(df.notna(), None)
    for row in clean.itertuples(index=False, name=None):
        ws.append(list(row))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ----------------------------------------------------------------------------
# DATABASE HELPERS  (Postgres / Neon) — pooled connections, schema set up once
# ----------------------------------------------------------------------------
def _database_url():
    try:
        return st.secrets[DATABASE_URL_SECRET]
    except Exception:
        st.error(
            "No database connection configured. Add a `DATABASE_URL` entry "
            "(your Neon connection string) to this app's Secrets and reload."
        )
        st.stop()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS loss_time (
    id SERIAL PRIMARY KEY, entry_date TEXT NOT NULL, line TEXT NOT NULL, category TEXT NOT NULL,
    reason TEXT, minutes REAL, recorded_at TEXT NOT NULL, recorded_by TEXT,
    status TEXT DEFAULT 'closed', start_time TEXT, end_time TEXT
);
ALTER TABLE loss_time ADD COLUMN IF NOT EXISTS recorded_by TEXT;
ALTER TABLE loss_time ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'closed';
ALTER TABLE loss_time ADD COLUMN IF NOT EXISTS start_time TEXT;
ALTER TABLE loss_time ADD COLUMN IF NOT EXISTS end_time TEXT;
ALTER TABLE loss_time ADD COLUMN IF NOT EXISTS minutes_lost REAL;
ALTER TABLE loss_time ADD COLUMN IF NOT EXISTS workstations_affected REAL;
ALTER TABLE loss_time ADD COLUMN IF NOT EXISTS unit TEXT DEFAULT 'AM-4CT2';
CREATE TABLE IF NOT EXISTS units (id SERIAL PRIMARY KEY, name TEXT UNIQUE NOT NULL, active BOOLEAN NOT NULL DEFAULT TRUE);
CREATE TABLE IF NOT EXISTS lines (id SERIAL PRIMARY KEY, unit TEXT NOT NULL, name TEXT NOT NULL, active BOOLEAN NOT NULL DEFAULT TRUE, UNIQUE (unit, name));
ALTER TABLE lines ADD COLUMN IF NOT EXISTS line_type TEXT;
ALTER TABLE lines ADD COLUMN IF NOT EXISTS line_key TEXT;
CREATE TABLE IF NOT EXISTS daily_report (unit TEXT NOT NULL, entry_date TEXT NOT NULL, line TEXT NOT NULL, style TEXT, brand TEXT,
    sam REAL, wip REAL, workstations REAL, ot_mts REAL, achieved_target REAL, remarks TEXT, recorded_by TEXT, updated_at TEXT,
    PRIMARY KEY (unit, entry_date, line));
ALTER TABLE daily_report ADD COLUMN IF NOT EXISTS planned_eff REAL;
CREATE TABLE IF NOT EXISTS monthly_capacity (unit TEXT NOT NULL, month TEXT NOT NULL, unit_capacity REAL,
    cap_single_contract REAL, cap_single REAL, cap_hanger REAL, cap_moduler REAL, cap_double REAL,
    updated_by TEXT, updated_at TEXT, PRIMARY KEY (unit, month));
CREATE TABLE IF NOT EXISTS loss_time_log (id SERIAL PRIMARY KEY, entry_id INTEGER, unit TEXT, action TEXT NOT NULL,
    changed_by TEXT, changed_at TEXT NOT NULL, details TEXT);
CREATE TABLE IF NOT EXISTS app_users (username TEXT PRIMARY KEY, name TEXT NOT NULL, password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'viewer', units TEXT[] NOT NULL DEFAULT '{}', active BOOLEAN NOT NULL DEFAULT TRUE);
CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT);
SELECT (SELECT COUNT(*) FROM units), EXISTS (SELECT 1 FROM app_meta WHERE key = 'users_reset_v1');
"""

SEED_UNITS_SQL = """
INSERT INTO units (name) VALUES ('AM-4CT2'), ('AM-4A') ON CONFLICT DO NOTHING;
INSERT INTO lines (unit, name) SELECT v.u, 'Line # ' || g FROM (VALUES ('AM-4CT2'), ('AM-4A')) v(u), generate_series(1, 6) g ON CONFLICT DO NOTHING;
INSERT INTO units (name) SELECT DISTINCT COALESCE(unit, 'AM-4CT2') FROM loss_time ON CONFLICT DO NOTHING;
INSERT INTO lines (unit, name) SELECT DISTINCT COALESCE(unit, 'AM-4CT2'), line FROM loss_time ON CONFLICT DO NOTHING;
"""

# One-time reset of the user list (accounts are now created from the app itself).
# Touches app_users only — never the loss_time records.
RESET_USERS_SQL = """
DELETE FROM app_users;
INSERT INTO app_meta (key, value) VALUES ('users_reset_v1', 'done') ON CONFLICT DO NOTHING;
"""


@st.cache_resource
def get_pool():
    """One pooled set of connections, reused across reruns and sessions —
    avoids a fresh network handshake to Neon on every single query.
    Startup does its schema check in a single round trip."""
    p = psycopg2.pool.ThreadedConnectionPool(
        1, 10, _database_url(),
        connect_timeout=15, keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3,
    )
    p.last_used = {}   # id(conn) -> time it was last handed back (used to spot stale connections)
    conn = p.getconn()
    try:
        conn.autocommit = True        # whole script below runs as one implicit transaction
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
            n_units, users_reset_done = cur.fetchone()
            seed = (SEED_UNITS_SQL if n_units == 0 else "") + ("" if users_reset_done else RESET_USERS_SQL)
            if seed:
                cur.execute(seed)
        conn.autocommit = False
    finally:
        p.putconn(conn)
    return p


STALE_AFTER_SECONDS = 90


def get_conn():
    """Hand out a connection that is known to be alive. Neon puts idle databases to
    sleep, which silently kills pooled connections; a connection that has been idle
    a while gets a quick ping, and a dead one is thrown away and replaced."""
    pool = get_pool()
    last_error = None
    for _ in range(4):
        conn = None
        try:
            conn = pool.getconn()
            if conn.closed:
                raise psycopg2.InterfaceError("connection closed")
            if time.time() - pool.last_used.get(id(conn), 0) > STALE_AFTER_SECONDS:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                conn.rollback()
            return conn
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
            last_error = e
            if conn is not None:
                try:
                    pool.putconn(conn, close=True)
                except Exception:
                    pass
            time.sleep(0.8)   # also covers Neon waking up from sleep
    raise last_error


def release_conn(conn):
    pool = get_pool()
    pool.last_used[id(conn)] = time.time()
    pool.putconn(conn)


def add_closed_entry(entry_date, line, category, reason, minutes_lost, workstations_affected, recorded_by, unit):
    total_minutes = round(minutes_lost * workstations_affected, 1)
    now = now_pkt().isoformat(timespec="seconds")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO loss_time (entry_date, line, category, reason, minutes, minutes_lost, "
                "workstations_affected, recorded_at, recorded_by, status, start_time, end_time, unit) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, 'closed', %s, %s, %s)",
                (entry_date, line, category, reason, total_minutes, minutes_lost, workstations_affected,
                 now, recorded_by, now, now, unit),
            )
        conn.commit()
    finally:
        release_conn(conn)
    load_data.clear()


def start_open_issue(line, category, reason, workstations_affected, recorded_by, unit):
    now = now_pkt().isoformat(timespec="seconds")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO loss_time (entry_date, line, category, reason, minutes, minutes_lost, "
                "workstations_affected, recorded_at, recorded_by, status, start_time, end_time, unit) "
                "VALUES (%s,%s,%s,%s,NULL,NULL,%s,%s,%s, 'open', %s, NULL, %s)",
                (today_pkt().isoformat(), line, category, reason, workstations_affected, now, recorded_by, now, unit),
            )
        conn.commit()
    finally:
        release_conn(conn)
    load_data.clear()


def resolve_issue(entry_id):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT start_time, workstations_affected FROM loss_time WHERE id=%s", (entry_id,))
            row = cur.fetchone()
            if row:
                start = parse_dt(row[0])
                workstations_affected = row[1] or 1
                end = now_pkt()
                elapsed_minutes = round((end - start).total_seconds() / 60, 1)
                total_minutes = round(elapsed_minutes * workstations_affected, 1)
                cur.execute(
                    "UPDATE loss_time SET end_time=%s, minutes_lost=%s, minutes=%s, status='closed' WHERE id=%s",
                    (end.isoformat(timespec="seconds"), elapsed_minutes, total_minutes, entry_id),
                )
        conn.commit()
    finally:
        release_conn(conn)
    load_data.clear()


# ---- Edit / delete of recorded (closed) loss entries, with a history log in its own table ----
EDIT_FIELDS = ["entry_date", "line", "category", "reason", "minutes_lost", "workstations_affected"]
EDIT_LABELS = {"entry_date": "Date", "line": "Line", "category": "Category", "reason": "Reason",
               "minutes_lost": "Minutes Lost", "workstations_affected": "Work-stations"}
_SEL_COLS = "entry_date, line, category, reason, minutes_lost, workstations_affected, minutes"


def _snap(row):
    keys = EDIT_FIELDS + ["minutes"]
    return {k: (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v) for k, v in zip(keys, row)}


def update_closed_entry(entry_id, unit, new, by):
    """Edits a closed entry; Total Minutes = Minutes Lost x Work-stations (same as a new entry). Logged."""
    now = now_pkt().isoformat(timespec="seconds")
    total = round(float(new["minutes_lost"]) * float(new["workstations_affected"]), 1)

    def work(cur):
        cur.execute(f"SELECT {_SEL_COLS} FROM loss_time WHERE id=%s AND status='closed' AND COALESCE(unit,%s)=%s FOR UPDATE",
                    (entry_id, DEFAULT_UNIT, unit))
        old = cur.fetchone()
        if not old:
            return False
        cur.execute(
            "UPDATE loss_time SET entry_date=%s, line=%s, category=%s, reason=%s, minutes_lost=%s, "
            "workstations_affected=%s, minutes=%s WHERE id=%s",
            (new["entry_date"], new["line"], new["category"], new["reason"], float(new["minutes_lost"]),
             float(new["workstations_affected"]), total, entry_id))
        det = {"old": _snap(old), "new": {**{k: new[k] for k in EDIT_FIELDS}, "minutes": total}}
        cur.execute("INSERT INTO loss_time_log (entry_id, unit, action, changed_by, changed_at, details) "
                    "VALUES (%s,%s,'edit',%s,%s,%s)", (entry_id, unit, by, now, json.dumps(det, default=str)))
        return True
    ok = _db_exec(work)
    load_data.clear()
    load_edit_log.clear()
    load_edit_map.clear()
    return ok


def delete_closed_entry(entry_id, unit, by):
    """Deletes a closed entry; a copy of it is kept in the history log."""
    now = now_pkt().isoformat(timespec="seconds")

    def work(cur):
        cur.execute(f"SELECT {_SEL_COLS} FROM loss_time WHERE id=%s AND status='closed' AND COALESCE(unit,%s)=%s FOR UPDATE",
                    (entry_id, DEFAULT_UNIT, unit))
        old = cur.fetchone()
        if not old:
            return False
        cur.execute("DELETE FROM loss_time WHERE id=%s", (entry_id,))
        cur.execute("INSERT INTO loss_time_log (entry_id, unit, action, changed_by, changed_at, details) "
                    "VALUES (%s,%s,'delete',%s,%s,%s)", (entry_id, unit, by, now, json.dumps({"old": _snap(old)}, default=str)))
        return True
    ok = _db_exec(work)
    load_data.clear()
    load_edit_log.clear()
    load_edit_map.clear()
    return ok


@st.cache_data(ttl=600, show_spinner=False)
def load_edit_log(unit):
    return db_query("SELECT changed_at, changed_by, action, entry_id, details FROM loss_time_log "
                    "WHERE unit=%s ORDER BY id DESC LIMIT 100", (unit,))


def log_changes(details):
    d = json.loads(details or "{}")
    old, new = d.get("old", {}), d.get("new", {})
    return [f"{EDIT_LABELS[k]}: {old.get(k)} → {new.get(k)}" for k in EDIT_FIELDS if old.get(k) != new.get(k)]


def log_summary(action, details):
    if action == "delete":
        old = json.loads(details or "{}").get("old", {})
        return (f"{old.get('entry_date')} · {old.get('line')} · {old.get('category')} · "
                f"{old.get('reason')} · {old.get('minutes')} min")
    return "; ".join(log_changes(details)) or "no change"


@st.cache_data(ttl=600, show_spinner=False)
def load_edit_map(unit):
    """{record id: [(changed_at, changed_by, details), ...]} newest first - feeds the 'Last Edited' column."""
    m = {}
    for eid, at_, by, det in db_query("SELECT entry_id, changed_at, changed_by, details FROM loss_time_log "
                                      "WHERE unit=%s AND action='edit' ORDER BY id DESC", (unit,)):
        m.setdefault(eid, []).append((at_, by, det))
    return m


def last_edited_label(edits):
    at_, by, _d = edits[0]
    return f"{by} · {fmt_ddmmyyyy(str(at_)[:10])}"


@st.dialog("🕘 Edit history", width="large")
def edit_history_dialog(rec, edits):
    st.markdown(f"**Record #{rec['id']}** · {fmt_ddmmyyyy(rec['entry_date'])} · {rec['line']} · {rec['category']}")
    for at_, by, det in edits:
        st.markdown(f"**{by}** · {fmt_ddmmyyyy(str(at_)[:10])} {str(at_)[11:16]}")
        for ch in (log_changes(det) or ["no change"]):
            st.markdown(f"- {ch}")


@st.dialog("✏️ Edit loss record")
def edit_record_dialog(rec, unit, line_choices, by):
    rid = rec["id"]
    st.caption(f"Record #{rid} · recorded by {rec.get('recorded_by') or '—'}")
    lines = list(line_choices) + ([rec["line"]] if rec["line"] not in line_choices else [])
    cats = CATEGORIES + ([rec["category"]] if rec["category"] not in CATEGORIES else [])
    c1, c2 = st.columns(2)
    e_date = c1.date_input("Date", value=date.fromisoformat(rec["entry_date"]), format="DD-MM-YYYY", key=f"ed_date_{rid}")
    e_line = c2.selectbox("Line", lines, index=lines.index(rec["line"]), key=f"ed_line_{rid}")
    e_cat = st.selectbox("Reason Category", cats, index=cats.index(rec["category"]), key=f"ed_cat_{rid}")
    e_reason = st.text_area("Detailed Reason", value=rec.get("reason") or "", height=80, key=f"ed_reason_{rid}")
    c3, c4 = st.columns(2)
    e_min = c3.number_input("Minutes Lost", min_value=0.0, step=1.0, format="%g",
                            value=float(rec["minutes_lost"] or 0), key=f"ed_min_{rid}")
    e_ws = c4.number_input("No. of Work-stations Affected", min_value=1, step=1, format="%d",
                           value=int(rec["workstations_affected"] or 1), key=f"ed_ws_{rid}")
    st.markdown(f"**Total Minutes Lost** = {e_min:g} × {e_ws} = **{round(e_min * e_ws, 1):g}**")
    b1, b2 = st.columns(2)
    if b1.button("💾 Save changes", type="primary", use_container_width=True, key=f"ed_save_{rid}"):
        if e_min <= 0:
            st.error("Please enter minutes lost greater than 0.")
        elif not e_reason.strip():
            st.error("Please enter a detailed reason.")
        else:
            ok = update_closed_entry(rid, unit, {
                "entry_date": e_date.isoformat(), "line": e_line, "category": e_cat, "reason": e_reason.strip(),
                "minutes_lost": e_min, "workstations_affected": e_ws}, by)
            st.session_state["_rec_msg"] = f"Record #{rid} updated." if ok else f"Record #{rid} was not found (already deleted?)."
            st.session_state["rec_ver"] = st.session_state.get("rec_ver", 0) + 1
            st.rerun()
    if b2.button("Cancel", use_container_width=True, key=f"ed_cancel_{rid}"):
        st.rerun()


@st.dialog("🗑️ Delete loss record")
def delete_record_dialog(rec, unit, by):
    rid = rec["id"]
    st.markdown(f"**#{rid}** · {fmt_ddmmyyyy(rec['entry_date'])} · {rec['line']} · {rec['category']}  \n"
                f"{rec.get('reason') or ''}  \n**{float(rec['minutes'] or 0):g} min** lost")
    st.warning("This permanently removes the record from all reports. It cannot be undone "
               "(a copy is kept in the history log).")
    sure = st.checkbox(f"Yes, delete record #{rid}", key=f"del_sure_{rid}")
    b1, b2 = st.columns(2)
    if b1.button("🗑️ Delete", type="primary", disabled=not sure, use_container_width=True, key=f"del_go_{rid}"):
        ok = delete_closed_entry(rid, unit, by)
        st.session_state["_rec_msg"] = f"Record #{rid} deleted." if ok else f"Record #{rid} was not found (already deleted?)."
        st.session_state["rec_ver"] = st.session_state.get("rec_ver", 0) + 1
        st.rerun()
    if b2.button("Cancel", use_container_width=True, key=f"del_cancel_{rid}"):
        st.rerun()


@st.cache_data(ttl=600, show_spinner=False)
def load_data(unit):
    """Only pulls rows for the active unit (not the whole table), and caches the
    result so ordinary reruns (typing, filters, switching tabs)
    reuse it instead of hitting Neon every time. Writes below call load_data.clear()
    so the very next rerun after a save always shows fresh data."""
    conn = get_conn()
    try:
        df = pd.read_sql_query(
            "SELECT * FROM loss_time WHERE COALESCE(unit, %s) = %s ORDER BY id DESC",
            conn, params=(DEFAULT_UNIT, unit),
        )
    finally:
        release_conn(conn)
    return df


def delete_entry(entry_id):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM loss_time WHERE id=%s", (entry_id,))
        conn.commit()
    finally:
        release_conn(conn)
    load_data.clear()



# ----------------------------------------------------------------------------
# USERS / UNITS / LINES  (stored in the database — managed from the Admin tab)
# ----------------------------------------------------------------------------
USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,30}$")
MIN_PASSWORD_LEN = 6


def _db_exec(work):
    """Run work(cursor) and commit. If the connection turns out to be dead (Neon woke
    from sleep), throw it away and retry once on a fresh one."""
    for attempt in (1, 2):
        conn = get_conn()
        broken = False
        try:
            with conn.cursor() as cur:
                result = work(cur)
            conn.commit()
            return result
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            broken = True
            if attempt == 2:
                raise
        except Exception:
            conn.rollback()
            raise
        finally:
            if broken:
                get_pool().putconn(conn, close=True)
            else:
                release_conn(conn)


def db_query(sql, params=None):
    def work(cur):
        cur.execute(sql, params)
        return cur.fetchall()
    return _db_exec(work)


def db_run(sql, params=None):
    _db_exec(lambda cur: cur.execute(sql, params))


@st.cache_data(ttl=300, show_spinner=False)
def _load_config():
    """Users, units and lines fetched together in ONE database round trip."""
    row = db_query(
        """
        SELECT
          COALESCE((SELECT json_agg(json_build_object('username', username, 'name', name,
                       'password', password_hash, 'role', role, 'units', to_json(units), 'active', active)
                       ORDER BY (role <> 'admin'), role, username) FROM app_users), '[]'::json),
          COALESCE((SELECT json_agg(json_build_object('name', name, 'active', active) ORDER BY id) FROM units), '[]'::json),
          COALESCE((SELECT json_agg(json_build_object('unit', unit, 'name', name, 'active', active, 'line_type', line_type, 'line_key', line_key) ORDER BY id) FROM lines), '[]'::json)
        """
    )[0]
    return {"users": row[0], "units": row[1], "lines": row[2]}


def load_auth_users():
    """Active accounts in the shape streamlit-authenticator expects. Passwords are
    already bcrypt hashes in the DB, so nothing is hashed on rerun (fast)."""
    return {"usernames": {
        u["username"]: {"name": u["name"], "password": u["password"], "role": u["role"], "units": list(u["units"] or [])}
        for u in _load_config()["users"] if u["active"]
    }}


def load_all_users():
    return [{"username": u["username"], "name": u["name"], "role": u["role"],
             "units": list(u["units"] or []), "active": u["active"]} for u in _load_config()["users"]]


def load_units():
    return _load_config()["units"]


def load_lines():
    return _load_config()["lines"]


def clear_admin_caches():
    _load_config.clear()


def admin_exists():
    return bool(db_query("SELECT 1 FROM app_users WHERE role='admin' LIMIT 1"))


def create_first_admin(name, username, password, confirm):
    """First-time setup only: succeeds only while no admin exists. Returns error or None."""
    username = (username or "").strip().lower()
    if not (name or "").strip():
        return "Please enter your name."
    if not USERNAME_RE.match(username):
        return "Username must be 3–30 characters: lowercase letters, digits, dot, dash or underscore."
    if len(password or "") < MIN_PASSWORD_LEN:
        return f"Password must be at least {MIN_PASSWORD_LEN} characters."
    if password != confirm:
        return "Passwords do not match."
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO app_users (username, name, password_hash, role, units, active) "
                "SELECT %s, %s, %s, 'admin', '{}', TRUE "
                "WHERE NOT EXISTS (SELECT 1 FROM app_users WHERE role='admin')",
                (username, name.strip(), stauth.Hasher.hash(password)),
            )
            created = cur.rowcount == 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        release_conn(conn)
    clear_admin_caches()
    return None if created else "An admin account already exists."


def render_first_run_setup():
    st.info("First-time setup: create the admin account. You'll use it to add users, units and lines.")
    with st.form("first_admin_form"):
        f_name = st.text_input("Your full name")
        f_user = st.text_input("Admin username", placeholder="e.g. hamza")
        f_pw = st.text_input("Password", type="password")
        f_pw2 = st.text_input("Confirm password", type="password")
        if st.form_submit_button("Create Admin Account", type="primary"):
            err = create_first_admin(f_name, f_user, f_pw, f_pw2)
            if err:
                st.error(err)
            else:
                _flash("ok", "Admin account created. Please log in.")
                st.rerun()


def lines_for(unit, only_active):
    return [l["name"] for l in load_lines() if l["unit"] == unit and (l["active"] or not only_active)]


def add_user(username, name, password, role, units):
    """Returns an error string, or None on success."""
    username = (username or "").strip().lower()
    name = (name or "").strip()
    if not USERNAME_RE.match(username):
        return "Username must be 3–30 characters: lowercase letters, digits, dot, dash or underscore."
    if not name:
        return "Please enter the person's name."
    if len(password or "") < MIN_PASSWORD_LEN:
        return f"Password must be at least {MIN_PASSWORD_LEN} characters."
    if role not in ("entry", "viewer"):
        return "Invalid role."
    if not units:
        return "Please assign at least one unit."
    if any(u["username"] == username for u in load_all_users()):
        return "That username already exists."
    try:
        db_run(
            "INSERT INTO app_users (username, name, password_hash, role, units) VALUES (%s,%s,%s,%s,%s)",
            (username, name, stauth.Hasher.hash(password), role, list(units)),
        )
    except psycopg2.errors.UniqueViolation:
        return "That username already exists."
    clear_admin_caches()
    return None


def update_user(username, name, role, units, active, new_password=None):
    if not (name or "").strip():
        return "Name cannot be empty."
    if new_password and len(new_password) < MIN_PASSWORD_LEN:
        return f"New password must be at least {MIN_PASSWORD_LEN} characters."
    if role != "admin" and not units:
        return "Please assign at least one unit."
    if role == "admin":
        # admin: role/units/active are fixed (admin sees every unit, can't be locked out)
        db_run("UPDATE app_users SET name=%s WHERE username=%s", (name.strip(), username))
    else:
        db_run(
            "UPDATE app_users SET name=%s, role=%s, units=%s, active=%s WHERE username=%s",
            (name.strip(), role, list(units), bool(active), username),
        )
    if new_password:
        db_run("UPDATE app_users SET password_hash=%s WHERE username=%s",
               (stauth.Hasher.hash(new_password), username))
    clear_admin_caches()
    return None


def add_unit(name, n_lines):
    name = (name or "").strip()
    if not (2 <= len(name) <= 20):
        return "Unit name must be 2–20 characters."
    if any(u["name"].lower() == name.lower() for u in load_units()):
        return "That unit already exists."
    try:
        db_run("INSERT INTO units (name) VALUES (%s)", (name,))
    except psycopg2.errors.UniqueViolation:
        return "That unit already exists."
    for i in range(1, int(n_lines) + 1):
        db_run("INSERT INTO lines (unit, name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (name, f"Line # {i}"))
    clear_admin_caches()
    return None


def set_unit_active(name, active):
    db_run("UPDATE units SET active=%s WHERE name=%s", (bool(active), name))
    clear_admin_caches()


def add_line(unit, name):
    name = (name or "").strip()
    if not (1 <= len(name) <= 30):
        return "Line name must be 1–30 characters."
    if any(l["unit"] == unit and l["name"].lower() == name.lower() for l in load_lines()):
        return "That line already exists in this unit."
    try:
        db_run("INSERT INTO lines (unit, name) VALUES (%s,%s)", (unit, name))
    except psycopg2.errors.UniqueViolation:
        return "That line already exists in this unit."
    clear_admin_caches()
    return None


def set_line_active(unit, name, active):
    db_run("UPDATE lines SET active=%s WHERE unit=%s AND name=%s", (bool(active), unit, name))
    clear_admin_caches()


def _flash(kind, msg):
    st.session_state["_flash"] = (kind, msg)


def render_admin():
    """Admin-only page: users, units, lines."""
    flash = st.session_state.pop("_flash", None)
    if flash:
        (st.success if flash[0] == "ok" else st.error)(flash[1])

    units_all = load_units()
    unit_names = [u["name"] for u in units_all]
    active_unit_names = [u["name"] for u in units_all if u["active"]]
    t_users, t_units, t_lines = st.tabs(["👥 Users", "🏭 Units", "📏 Lines"])

    # ---------------- USERS ----------------
    with t_users:
        section_header("Add User", PALETTE["teal"], "➕")
        ctr = st.session_state.setdefault("_au_ctr", 0)
        with st.form(f"add_user_form_{ctr}"):
            a1, a2 = st.columns(2)
            with a1:
                n_username = st.text_input("Username (login)", placeholder="e.g. ayesha")
                n_password = st.text_input("Password", type="password")
            with a2:
                n_name = st.text_input("Full name (shown in the app)")
                n_role = st.selectbox(
                    "Access", ["entry", "viewer"],
                    format_func=lambda r: "Data entry + Dashboard" if r == "entry" else "Dashboard only",
                )
            n_units = st.multiselect("Units this user can access", active_unit_names)
            if st.form_submit_button("Add User", type="primary"):
                err = add_user(n_username, n_name, n_password, n_role, n_units)
                if err:
                    st.error(err)
                else:
                    st.session_state["_au_ctr"] = ctr + 1
                    _flash("ok", f"User '{n_username.strip().lower()}' added. Share the password with them directly — it can't be viewed later.")
                    st.rerun()

        section_header("Existing Users", PALETTE["navy"], "👥")
        for u in load_all_users():
            is_admin_row = u["role"] == "admin"
            status = "" if u["active"] else "  ·  ⛔ inactive"
            units_txt = "all units" if is_admin_row else ", ".join(u["units"]) or "no units"
            with st.expander(f"{u['username']}  —  {u['name']}  ·  {u['role']}  ·  {units_txt}{status}"):
                with st.form(f"uf_{u['username']}"):
                    e1, e2 = st.columns(2)
                    with e1:
                        e_name = st.text_input("Full name", value=u["name"])
                        e_pw = st.text_input("New password (leave blank to keep current)", type="password")
                    with e2:
                        if is_admin_row:
                            st.caption("Admin account: always has access to every unit and can't be deactivated.")
                            e_role, e_units, e_active = "admin", [], True
                        else:
                            e_role = st.selectbox(
                                "Access", ["entry", "viewer"], index=0 if u["role"] == "entry" else 1,
                                format_func=lambda r: "Data entry + Dashboard" if r == "entry" else "Dashboard only",
                            )
                            e_units = st.multiselect(
                                "Units", unit_names, default=[x for x in u["units"] if x in unit_names],
                            )
                            e_active = st.checkbox("Account active", value=u["active"])
                    if st.form_submit_button("Save changes"):
                        err = update_user(u["username"], e_name, e_role, e_units, e_active, e_pw or None)
                        if err:
                            st.error(err)
                        else:
                            _flash("ok", f"Saved changes for '{u['username']}'.")
                            st.rerun()

    # ---------------- UNITS ----------------
    with t_units:
        section_header("Add Unit", PALETTE["teal"], "➕")
        uctr = st.session_state.setdefault("_unit_ctr", 0)
        with st.form(f"add_unit_form_{uctr}"):
            b1, b2 = st.columns(2)
            with b1:
                nu_name = st.text_input("Unit name", placeholder="e.g. AM-15B")
            with b2:
                nu_lines = st.number_input("Create this many lines now (Line # 1 … N)", min_value=0, max_value=60, value=6, step=1)
            if st.form_submit_button("Add Unit", type="primary"):
                err = add_unit(nu_name, nu_lines)
                if err:
                    st.error(err)
                else:
                    st.session_state["_unit_ctr"] = uctr + 1
                    _flash("ok", f"Unit '{nu_name.strip()}' added. Assign users to it from the Users tab.")
                    st.rerun()

        section_header("Existing Units", PALETTE["navy"], "🏭")
        st.caption("Units can be deactivated (hidden from everyone but kept in history) — not deleted, so past records stay intact.")
        for u in units_all:
            n_act = len(lines_for(u["name"], True))
            r1, r2, r3 = st.columns([3, 2, 2])
            r1.markdown(f"**{u['name']}**  ·  {n_act} active line{'s' if n_act != 1 else ''}")
            r2.markdown("🟢 Active" if u["active"] else "⛔ Inactive")
            if r3.button("Deactivate" if u["active"] else "Reactivate", key=f"ut_{u['name']}"):
                set_unit_active(u["name"], not u["active"])
                _flash("ok", f"Unit '{u['name']}' {'deactivated' if u['active'] else 'reactivated'}.")
                st.rerun()

    # ---------------- LINES ----------------
    with t_lines:
        if not unit_names:
            st.info("Add a unit first.")
        else:
            sel_unit = st.selectbox("Unit", unit_names, key="admin_line_unit")
            unit_lines = [l for l in load_lines() if l["unit"] == sel_unit]

            section_header(f"Add Line to {sel_unit}", PALETTE["teal"], "➕")
            with st.form(f"add_line_form_{sel_unit}_{len(unit_lines)}"):
                nl_name = st.text_input("Line name", value=f"Line # {len(unit_lines) + 1}")
                if st.form_submit_button("Add Line", type="primary"):
                    err = add_line(sel_unit, nl_name)
                    if err:
                        st.error(err)
                    else:
                        _flash("ok", f"'{nl_name.strip()}' added to {sel_unit}.")
                        st.rerun()

            section_header(f"Lines in {sel_unit}", PALETTE["navy"], "📏")
            st.caption("Deactivated lines disappear from the entry forms but stay in dashboards and records.")
            if not unit_lines:
                st.info("No lines yet for this unit.")
            st.caption("**Line type** sets the line capacity (Single 1000, Hanger/Moduler 1500, Double 2000) in the daily report. "
                       "**Key** is the text shown in the Excel's Key column — leave blank to use Unit + Line + Type.")
            for l in unit_lines:
                r1, r2, r3, r4, r5, r6 = st.columns([2, 1.3, 2, 2.6, 1, 1.5])
                r1.markdown(f"**{l['name']}**")
                r2.markdown("🟢 Active" if l["active"] else "⛔ Inactive")
                _types = ["— not set —"] + LINE_TYPES
                _cur = l.get("line_type") if l.get("line_type") in LINE_TYPES else "— not set —"
                new_type = r3.selectbox("Line type", _types, index=_types.index(_cur), key=f"ltype_{sel_unit}_{l['name']}",
                                        label_visibility="collapsed")
                new_key = r4.text_input("Key", value=l.get("line_key") or "", key=f"lkey_{sel_unit}_{l['name']}",
                                        placeholder=default_key(sel_unit, l["name"], None if _cur == "— not set —" else _cur),
                                        label_visibility="collapsed")
                if r5.button("Save", key=f"lsave_{sel_unit}_{l['name']}"):
                    set_line_meta(sel_unit, l["name"], None if new_type == "— not set —" else new_type, new_key)
                    _flash("ok", f"Saved line type / key for '{l['name']}'.")
                    st.rerun()
                if r6.button("Deactivate" if l["active"] else "Reactivate", key=f"lt_{sel_unit}_{l['name']}"):
                    set_line_active(sel_unit, l["name"], not l["active"])
                    _flash("ok", f"'{l['name']}' {'deactivated' if l['active'] else 'reactivated'}.")
                    st.rerun()


# ----------------------------------------------------------------------------
# DAILY PRODUCTION REPORT  ("Sewing Lost Reasons" sheet): data, formulas, Excel export
# Reasons are NOT re-entered here — they come from the loss-time records already
# logged in the app. This section only stores the daily production figures per line.
# ----------------------------------------------------------------------------
LINE_TYPES = ["Single (Contract)", "Single", "Hanger", "Moduler", "Double"]
LINE_CAPACITY = {"Single (Contract)": 1000, "Single": 1000, "Hanger": 1500, "Moduler": 1500, "Double": 2000}
WIP_LIMITS = {1000: (1800, 2000), 1500: (2800, 3000), 2000: (3800, 4000)}   # (Low below, Moderate below)
SHEET_TEMPLATE = "sewing_template.xlsx"
SHEET_NAME = "Sewing Lost Reasons"
# category -> (reason column, Mts column, % column) in the sheet. "Line Loss" (AU:AW) stays blank.
REASON_COLS = {
    "Trim Issues / Fabric Issue": ("W", "X", "Y"),
    "WIP/Feeding Issues": ("Z", "AA", "AB"),
    "Cutting Delays": ("AC", "AD", "AE"),
    "Quality Issue": ("AF", "AG", "AH"),
    "Maintenance Issue": ("AI", "AJ", "AK"),
    "Changeover Time": ("AL", "AM", "AN"),
    "Technical Issue": ("AO", "AP", "AQ"),
    "Line Discipline": ("AR", "AS", "AT"),
    "HR Issue": ("BA", "BB", "BC"),
    "Plan Change Issues": ("BD", "BE", "BF"),
    "Hanger Issues": ("BG", "BH", "BI"),
    "Making FTL Pcs": ("BJ", "BK", "BL"),
    "Making Re-cuts Pcs": ("BM", "BN", "BO"),
    "Other": ("BP", "BQ", "BR"),
}
DAILY_FIELDS = ["style", "brand", "sam", "wip", "workstations", "ot_mts", "achieved_target", "planned_eff", "remarks"]
DEFAULT_PLANNED_EFF = 75.0   # % used when Planned Eff is left blank (the sheet's old fixed 0.75)


def unit_label(unit):
    """The sheet shows the unit without the 'AM-' prefix (AM-4CT2 -> 4CT2)."""
    return re.sub(r"^AM-", "", unit or "")


def line_type_map(unit):
    return {l["name"]: l.get("line_type") for l in load_lines() if l["unit"] == unit}


def line_key_map(unit):
    return {l["name"]: l.get("line_key") for l in load_lines() if l["unit"] == unit}


def default_key(unit, line, ltype):
    return f"{unit_label(unit)}{line}{(ltype or '').upper()}"


def _natural(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(s))]


def set_line_meta(unit, name, line_type, line_key):
    db_run("UPDATE lines SET line_type=%s, line_key=%s WHERE unit=%s AND name=%s",
           (line_type or None, (line_key or "").strip() or None, unit, name))
    clear_admin_caches()


@st.cache_data(ttl=600, show_spinner=False)
def load_daily(unit):
    conn = get_conn()
    try:
        df = pd.read_sql_query(
            "SELECT * FROM daily_report WHERE unit = %s ORDER BY entry_date, line", conn, params=(unit,),
        )
    finally:
        release_conn(conn)
    return df


def save_daily(unit, entry_date, rows, recorded_by):
    """rows: list of dicts (line + DAILY_FIELDS). A row with every field blank deletes that line's
    record for the date; otherwise it is inserted or overwritten (so it stays editable)."""
    now = now_pkt().isoformat(timespec="seconds")

    def work(cur):
        for r in rows:
            if all(r[f] is None for f in DAILY_FIELDS):
                cur.execute("DELETE FROM daily_report WHERE unit=%s AND entry_date=%s AND line=%s",
                            (unit, entry_date, r["line"]))
            else:
                cur.execute(
                    "INSERT INTO daily_report (unit, entry_date, line, style, brand, sam, wip, workstations, "
                    "ot_mts, achieved_target, planned_eff, remarks, recorded_by, updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (unit, entry_date, line) DO UPDATE SET style=EXCLUDED.style, brand=EXCLUDED.brand, "
                    "sam=EXCLUDED.sam, wip=EXCLUDED.wip, workstations=EXCLUDED.workstations, ot_mts=EXCLUDED.ot_mts, "
                    "achieved_target=EXCLUDED.achieved_target, planned_eff=EXCLUDED.planned_eff, remarks=EXCLUDED.remarks, "
                    "recorded_by=EXCLUDED.recorded_by, updated_at=EXCLUDED.updated_at",
                    (unit, entry_date, r["line"], r["style"], r["brand"], r["sam"], r["wip"], r["workstations"],
                     r["ot_mts"], r["achieved_target"], r["planned_eff"], r["remarks"], recorded_by, now),
                )
    _db_exec(work)
    load_daily.clear()


# Line capacity is fixed per month (set in Data Entry -> Daily Production) and shown in the sheet's top block.
CAP_TYPES = [("Single (Contract)", "cap_single_contract"), ("Single", "cap_single"), ("Hanger", "cap_hanger"),
             ("Moduler", "cap_moduler"), ("Double", "cap_double")]


@st.cache_data(ttl=600, show_spinner=False)
def load_capacity(unit):
    conn = get_conn()
    try:
        df = pd.read_sql_query("SELECT * FROM monthly_capacity WHERE unit = %s ORDER BY month", conn, params=(unit,))
    finally:
        release_conn(conn)
    return df


def capacity_for(cap_df, month):
    """-> (caps {line type: capacity}, unit-wise capacity or None, saved_for_this_month).
    A month with nothing saved uses the latest earlier month, else the old defaults (1000/1500/2000)."""
    caps, unit_cap, saved = {k: float(v) for k, v in LINE_CAPACITY.items()}, None, False
    if cap_df is not None and not cap_df.empty:
        prior = cap_df[cap_df["month"] <= month].sort_values("month")
        if not prior.empty:
            r = prior.iloc[-1]
            saved = (r["month"] == month)
            for lt, col in CAP_TYPES:
                if pd.notna(r[col]):
                    caps[lt] = float(r[col])
            unit_cap = None if pd.isna(r["unit_capacity"]) else float(r["unit_capacity"])
    return caps, unit_cap, saved


def save_capacity(unit, month, unit_cap, caps, by):
    now = now_pkt().isoformat(timespec="seconds")
    db_run(
        "INSERT INTO monthly_capacity (unit, month, unit_capacity, cap_single_contract, cap_single, cap_hanger, "
        "cap_moduler, cap_double, updated_by, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (unit, month) DO UPDATE SET unit_capacity=EXCLUDED.unit_capacity, "
        "cap_single_contract=EXCLUDED.cap_single_contract, cap_single=EXCLUDED.cap_single, "
        "cap_hanger=EXCLUDED.cap_hanger, cap_moduler=EXCLUDED.cap_moduler, cap_double=EXCLUDED.cap_double, "
        "updated_by=EXCLUDED.updated_by, updated_at=EXCLUDED.updated_at",
        (unit, month, unit_cap, caps["cap_single_contract"], caps["cap_single"], caps["cap_hanger"],
         caps["cap_moduler"], caps["cap_double"], by, now),
    )
    load_capacity.clear()


def compute_metrics(d, cap_df=None):
    """The sheet's formulas, vectorised. Input columns: line_type, sam, wip, workstations, ot_mts,
    achieved_target, explained (sum of reason Mts for that line/day).
    O = WS*480+OT | P = O*PlannedEff% | Q = Achieved*SAM | R = max(P-Q,0) | S = Q/O
    T = O/SAM*PlannedEff% | AX = max(R - reasons, 0) | AY = AX/SAM | AZ = AX/O"""
    o = d.copy()
    for c in ("sam", "wip", "workstations", "ot_mts", "achieved_target", "planned_eff", "explained"):
        o[c] = pd.to_numeric(o[c], errors="coerce") if c in o.columns else np.nan
    o["explained"] = o["explained"].fillna(0)
    o["allowed"] = o["workstations"].fillna(0) * 480 + o["ot_mts"].fillna(0)
    o["plan"] = o["allowed"] * (o["planned_eff"].fillna(DEFAULT_PLANNED_EFF) / 100)
    o["earned"] = o["achieved_target"].fillna(0) * o["sam"].fillna(0)
    o["lost"] = (o["plan"] - o["earned"]).clip(lower=0)
    o["effi"] = (o["earned"] / o["allowed"].replace(0, np.nan)).fillna(0)
    if cap_df is not None and "entry_date" in o.columns:
        _cm = {}

        def _cap(ed, lt):
            m = str(ed)[:7]
            if m not in _cm:
                _cm[m] = capacity_for(cap_df, m)[0]
            return _cm[m].get(lt)
        o["capacity"] = [_cap(e, t) for e, t in zip(o["entry_date"], o["line_type"])]
    else:
        o["capacity"] = o["line_type"].map(LINE_CAPACITY)
    o["cap8"] = o["allowed"] / o["sam"].replace(0, np.nan) * (o["planned_eff"].fillna(DEFAULT_PLANNED_EFF) / 100)

    def wip_status(cap, wip):
        if cap not in WIP_LIMITS or pd.isna(wip):
            return ""
        low, mod = WIP_LIMITS[cap]
        return "Low WIP" if wip < low else ("Moderate WIP" if wip < mod else "WIP Maintain")

    o["wip_status"] = [wip_status(c, w) for c, w in zip(o["capacity"], o["wip"])]
    o["line_lost"] = (o["lost"] - o["explained"]).clip(lower=0)
    o["lost_pcs"] = (o["line_lost"] / o["sam"].replace(0, np.nan)).fillna(0)
    o["line_lost_pct"] = o["line_lost"] / o["allowed"].replace(0, np.nan)
    # A line-day counts only once Work Stations, SAM and Achieved Target are in
    # (otherwise a half-filled day would look like 0% efficiency).
    o["complete"] = (o["workstations"].notna() & (o["sam"] > 0) & o["achieved_target"].notna() & (o["allowed"] > 0))
    return o


def loss_by_line_day(loss_closed):
    """(date, line, category) -> (reasons joined with ' and ', total Mts)."""
    out = {}
    if loss_closed.empty:
        return out
    for (d, ln, cat), g in loss_closed.sort_values("id").groupby(["entry_date", "line", "category"]):
        reasons = []
        for r in g["reason"]:
            r = (r or "").strip()
            if r and r not in reasons:
                reasons.append(r)
        out[(d, ln, cat)] = (" and ".join(reasons), float(g["minutes"].fillna(0).sum()))
    return out


def _clean(v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        v = float(v)
        return int(v) if v.is_integer() else round(v, 2)
    return v


def build_sewing_workbook(unit, start_d, end_d, loss_closed, daily, lines_cfg, cap_df=None):
    """Fills the cleaned copy of the 'Sewing Lost Reasons' sheet with live Excel formulas.
    One row per date x line (lines that have production data and/or logged losses).
    Layout: title row 1, capacity block rows 3-5, headers rows 6-10, data from row 11, columns A..BV."""
    from openpyxl import load_workbook
    from openpyxl.styles.cell_style import StyleArray
    from openpyxl.utils import get_column_letter

    s_iso, e_iso = start_d.isoformat(), end_d.isoformat()
    ld = loss_closed[(loss_closed["entry_date"] >= s_iso) & (loss_closed["entry_date"] <= e_iso)]
    dd = daily[(daily["entry_date"] >= s_iso) & (daily["entry_date"] <= e_iso)]
    daily_rows = {(r["entry_date"], r["line"]): r for r in dd.to_dict("records")}
    reasons = loss_by_line_day(ld)
    keys = set(daily_rows) | {(d, ln) for (d, ln, _c) in reasons}
    if not keys:
        return None
    keys = sorted(keys, key=lambda k: (k[0], _natural(k[1])))
    cfg = {l["name"]: l for l in lines_cfg if l["unit"] == unit}

    path = SHEET_TEMPLATE if os.path.exists(SHEET_TEMPLATE) else os.path.join(os.path.dirname(os.path.abspath(__file__)), SHEET_TEMPLATE)
    wb = load_workbook(path)
    ws = wb[SHEET_NAME] if SHEET_NAME in wb.sheetnames else wb.active
    FIRST = 11     # first data row
    NCOL = 74      # A..BV

    def style_row(r):
        return [copy(ws.cell(r, c)._style) for c in range(1, NCOL + 1)]
    st_first, st_mid, st_second_last, st_last = style_row(11), style_row(12), style_row(16), style_row(17)
    for row in ws.iter_rows(min_row=FIRST, max_row=ws.max_row):
        for cell in row:
            cell.value = None
            cell._style = StyleArray()
    for r in list(ws.row_dimensions.keys()):
        if r >= FIRST:
            del ws.row_dimensions[r]

    # title + capacity block (rows 3-4): capacity of the first month in the range
    if s_iso[:7] == e_iso[:7]:
        period = "of " + start_d.strftime("%B %Y")
    else:
        period = f"from {start_d.strftime('%d-%b-%Y')} to {end_d.strftime('%d-%b-%Y')}"
    ws["A1"] = f"Sewing Lost Reasons and Minutes Details {unit} {period}"
    ws["A3"] = unit
    blk_caps, blk_unit, _saved = capacity_for(cap_df, s_iso[:7])
    ws["F4"] = _clean(blk_unit)
    for (lt, _col), xl in zip(CAP_TYPES, ["K", "L", "M", "N", "O"]):
        ws[f"{xl}4"] = _clean(blk_caps[lt])

    widths = {}
    for k, v in ws.column_dimensions.items():
        for idx in range(v.min or 1, (v.max or v.min or 1) + 1):
            widths[get_column_letter(idx)] = v.width or 10
    text_cols = ["I", "W", "Z", "AC", "AF", "AI", "AL", "AO", "AR", "AU", "BA", "BD", "BG", "BJ", "BM", "BP", "BS"]
    M_COLS = [v[1] for v in REASON_COLS.values()]
    PCT = '=IFERROR({m}{r} / INDIRECT("$O"&ROW()), 0)'    # same formula as the reference sheet
    cap_cache = {}

    n = len(keys)
    for i, (d, ln) in enumerate(keys):
        r = FIRST + i
        is_last_of_day = (i == n - 1) or (keys[i + 1][0] != d)
        is_second_last = (i + 1 < n) and (keys[i + 1][0] == d) and ((i + 2 == n) or (keys[i + 2][0] != d))
        sty = st_first if i == 0 else (st_last if is_last_of_day else (st_second_last if is_second_last else st_mid))
        for c in range(1, NCOL + 1):
            ws.cell(r, c)._style = copy(sty[c - 1])

        rec = daily_rows.get((d, ln), {})
        c_ = cfg.get(ln, {})
        ltype = c_.get("line_type")
        key = c_.get("line_key") or default_key(unit, ln, ltype)

        def put(col, v):
            ws[f"{col}{r}"] = _clean(v)

        put("A", unit_label(unit))
        ws[f"B{r}"] = f'=TEXT(D{r},"mmm-yy")'
        ws[f"C{r}"] = f'="WK-"&TEXT(_xlfn.ISOWEEKNUM(D{r}),"00")'
        ws[f"D{r}"] = datetime.strptime(d, "%Y-%m-%d")
        put("E", ln)
        put("F", key)
        put("G", (ltype or "").upper() or None)
        # H looks the capacity up in the block above; a row from another month than the block gets that month's number
        if d[:7] not in cap_cache:
            cap_cache[d[:7]] = capacity_for(cap_df, d[:7])[0]
        row_cap, blk_cap = cap_cache[d[:7]].get(ltype), blk_caps.get(ltype)
        if ltype and row_cap is not None and blk_cap is not None and row_cap != blk_cap:
            ws[f"H{r}"] = _clean(row_cap)
        else:
            ws[f"H{r}"] = f'=IFERROR(HLOOKUP(G{r},K$3:O$5,2,0),"")'
        put("I", rec.get("style"))
        put("J", rec.get("brand"))
        put("K", rec.get("sam"))
        put("L", rec.get("wip"))
        put("M", rec.get("workstations"))
        put("N", rec.get("ot_mts"))
        put("V", rec.get("achieved_target"))
        put("BS", rec.get("remarks"))

        for cat, (rc, mc, pc) in REASON_COLS.items():
            if (d, ln, cat) in reasons:
                txt, mts = reasons[(d, ln, cat)]
                put(rc, txt or None)
                put(mc, round(mts, 1))

        ws_v, sam_v, ach_v = rec.get("workstations"), rec.get("sam"), rec.get("achieved_target")
        ot_v = rec.get("ot_mts")
        allowed = (0 if pd.isna(ws_v) else ws_v) * 480 + (0 if pd.isna(ot_v) else ot_v) if rec else 0
        complete = bool(rec) and not pd.isna(ws_v) and not pd.isna(ach_v) and (not pd.isna(sam_v)) and sam_v > 0 and allowed > 0
        if complete:
            ws[f"O{r}"] = f"=M{r}*480+N{r}"
            _pe = rec.get("planned_eff")
            _eff = round((DEFAULT_PLANNED_EFF if (_pe is None or pd.isna(_pe)) else float(_pe)) / 100, 6)
            ws[f"P{r}"] = f"=+O{r}*{_eff:g}"
            ws[f"Q{r}"] = f"=V{r}*K{r}"
            ws[f"R{r}"] = f"=IF(P{r}-Q{r}<=0,0,P{r}-Q{r})"
            ws[f"S{r}"] = f"=IFERROR(Q{r}/O{r},0)"
            ws[f"T{r}"] = f'=IFERROR((M{r}*480+N{r})/K{r}*{_eff:g},"")'
            ws[f"U{r}"] = (
                f'=IF(H{r}=1000,IF(L{r}<1800,"Low WIP",IF(L{r}<2000,"Moderate WIP","WIP Maintain")),'
                f'IF(H{r}=1500,IF(L{r}<2800,"Low WIP",IF(L{r}<3000,"Moderate WIP","WIP Maintain")),'
                f'IF(H{r}=2000,IF(L{r}<3800,"Low WIP",IF(L{r}<4000,"Moderate WIP","WIP Maintain")),"")))'
            )
            for _cat, (rc, mc, pc) in REASON_COLS.items():
                ws[f"{pc}{r}"] = PCT.format(m=mc, r=r)
            ws[f"AW{r}"] = PCT.format(m="AV", r=r)           # Line Loss block stays empty (0%)
            tot = "+".join(f"{m}{r}" for m in M_COLS)
            ws[f"AX{r}"] = f"=IF((R{r})-({tot})<0,0,(R{r})-({tot}))"
            ws[f"AY{r}"] = f'=IF(OR(K{r}=0,K{r}=""),0,IF(AX{r}/K{r}<=0,0,AX{r}/K{r}))'
            ws[f"AZ{r}"] = PCT.format(m="AX", r=r)
            ws[f"BT{r}"] = f"=AX{r}+" + tot
            ws[f"BU{r}"] = f"=R{r}-BT{r}"
            ws[f"BV{r}"] = f"=P{r}/O{r}"

        # row height: 8pt wrapped text; tall enough for the longest cell
        lines_needed = 3
        for col in text_cols:
            v = ws[f"{col}{r}"].value
            if isinstance(v, str) and not v.startswith("="):
                w = widths.get(col, 10)
                lines_needed = max(lines_needed, -(-len(v) // max(int(w * 1.25), 1)))
        ws.row_dimensions[r].height = min(409, max(33.75, 11.25 * lines_needed + 2))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ----------------------------------------------------------------------------
# PRODUCTION DASHBOARD helpers (summary maths, Plotly charts, PNG export)
# Loss minutes = reason minutes + Line Loss (the "Line Lost Minutes" formula).
# ----------------------------------------------------------------------------
LINE_MGMT_LOSS = "Line Loss"
DASH_NAVY = "#12355b"
DASH_BANNER = ("#0f2a4a", "#1e5f8c")
DASH_EFF_BOX = ("#0f9d77", "#2bb673")
DASH_LOSS_BOX = ("#d1495b", "#e9724c")
DASH_REASON_COLORS = {          # one fixed color per reason, same in every chart
    "Line Loss": "#d1495b", "Line Discipline": "#edae49", "Maintenance Issue": "#00798c",
    "Cutting Delays": "#30638e", "Trim Issues / Fabric Issue": "#6a4c93", "WIP/Feeding Issues": "#2a9d8f",
    "Quality Issue": "#f4845f", "Changeover Time": "#8ab17d", "Technical Issue": "#577590",
    "HR Issue": "#b5838d", "Plan Change Issues": "#e9c46a", "Hanger Issues": "#a98467",
    "Making FTL Pcs": "#43aa8b", "Making Re-cuts Pcs": "#9d4edd", "Other": "#8d99ae",
}


def _lerp_hex(c1, c2, t):
    a, b = [int(c1[i:i + 2], 16) for i in (1, 3, 5)], [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def loss_bar_colors(bars):
    """Lines shade light -> deep orange by loss size; the last bar (Total) is navy."""
    lines = bars[:-1]
    mx = max(lines) if lines and max(lines) > 0 else 1
    return [_lerp_hex("#f9d08b", "#c2410c", v / mx) for v in lines] + [DASH_NAVY]


def reason_colors(names):
    return [DASH_REASON_COLORS.get(n, "#8d99ae") for n in names]


def dash_summary(mm, closed, s_iso, e_iso, line_names):
    """Everything one side of the dashboard needs, for line-days with complete production data."""
    pm = mm[(mm["entry_date"] >= s_iso) & (mm["entry_date"] <= e_iso) & mm["complete"]]
    keys = pm[["entry_date", "line"]].drop_duplicates()
    lf = closed[(closed["entry_date"] >= s_iso) & (closed["entry_date"] <= e_iso)].merge(
        keys, on=["entry_date", "line"], how="inner")
    lines = list(line_names) + sorted(set(pm["line"]) - set(line_names), key=_natural)
    g_allowed, g_earned = pm.groupby("line")["allowed"].sum(), pm.groupby("line")["earned"].sum()
    g_ll, g_reason = pm.groupby("line")["line_lost"].sum(), lf.groupby("line")["minutes"].sum()
    loss = [float(g_reason.get(l, 0) + g_ll.get(l, 0)) for l in lines]
    effi = [float(g_earned[l] / g_allowed[l] * 100) if g_allowed.get(l, 0) > 0 else None for l in lines]
    tot_allowed, tot_earned = float(pm["allowed"].sum()), float(pm["earned"].sum())
    cat_min = lf.groupby("category")["minutes"].sum()
    extra = [c for c in cat_min.index if c not in CATEGORIES]
    cats = pd.DataFrame({
        "category": [LINE_MGMT_LOSS] + CATEGORIES + extra,
        "minutes": [float(pm["line_lost"].sum())] + [float(cat_min.get(c, 0)) for c in CATEGORIES + extra],
    }).sort_values("minutes", ascending=False, kind="mergesort").reset_index(drop=True)
    total_loss = float(cats["minutes"].sum())
    cats["pct"] = cats["minutes"] / tot_allowed * 100 if tot_allowed else 0.0
    cats["cum"] = cats["minutes"].cumsum() / total_loss * 100 if total_loss else 0.0
    return {
        "has_data": not pm.empty, "lines": lines, "loss": loss, "effi": effi,
        "total_loss": total_loss, "total_effi": (tot_earned / tot_allowed * 100) if tot_allowed else None,
        "cats": cats,
    }


def _dash_layout(fig, height=340):
    fig.update_layout(plot_bgcolor="white", paper_bgcolor="white", height=height,
                      margin=dict(t=30, b=30, l=20, r=20), font=dict(size=12))
    return fig


def fig_dash_lines(d):
    x = d["lines"] + ["Total"]
    bars = d["loss"] + [d["total_loss"]]
    eff = d["effi"] + [d["total_effi"]]
    mx = max(bars) if bars and max(bars) > 0 else 1
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_bar(x=x, y=bars, name="Loss minutes", marker_color=loss_bar_colors(bars), marker_line_width=0,
                text=[f"{v:,.0f}" for v in bars], textposition="outside", cliponaxis=False,
                textfont=dict(size=12), showlegend=False, secondary_y=False)
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Loss minutes",
                             marker=dict(size=11, symbol="square", color="#e8944a")), secondary_y=False)
    fig.add_trace(go.Scatter(x=x, y=eff, name="Efficiency %", mode="lines+markers+text",
                             text=[f"{v:.1f}%" if v is not None else "" for v in eff], textposition="top center",
                             line=dict(color=DASH_NAVY, width=3), marker=dict(size=9, color=DASH_NAVY, line=dict(color="white", width=2)),
                             connectgaps=True, textfont=dict(size=12, color=DASH_NAVY)), secondary_y=True)
    fig.update_yaxes(visible=False, range=[0, mx * 2.6], secondary_y=False)
    fig.update_yaxes(visible=False, range=[-60, 108], secondary_y=True)
    fig.update_layout(legend=dict(orientation="h", y=-0.12, x=0.5, xanchor="center"))
    return _dash_layout(fig)


def fig_dash_top5(d):
    t5 = d["cats"].head(5)
    fig = go.Figure(go.Bar(
        x=t5["minutes"], y=t5["category"], orientation="h", marker_color=reason_colors(t5["category"]), marker_line_width=0,
        text=[f"{p:.1f}%, {m:,.0f}" for p, m in zip(t5["pct"], t5["minutes"])], textposition="outside",
        cliponaxis=False, width=0.55,
    ))
    mx = float(t5["minutes"].max()) if len(t5) and t5["minutes"].max() > 0 else 1
    fig.update_xaxes(visible=False, range=[0, mx * 1.35])
    fig.update_yaxes(autorange="reversed", title="")
    return _dash_layout(fig)


def fig_dash_pareto(d):
    c = d["cats"]
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_bar(x=c["category"], y=c["minutes"], name="Loss minutes", marker_color=reason_colors(c["category"]),
                marker_line_width=0, text=[f"{v:,.0f}" for v in c["minutes"]], textposition="outside",
                cliponaxis=False, showlegend=False, secondary_y=False)
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Loss minutes",
                             marker=dict(size=11, symbol="square", color="#8d99ae")), secondary_y=False)
    fig.add_trace(go.Scatter(x=c["category"], y=c["cum"], name="Cumulative %", mode="lines+markers",
                             line=dict(color=DASH_NAVY, width=2.5),
                             marker=dict(size=7, color=DASH_NAVY, line=dict(color="white", width=1.5))), secondary_y=True)
    mx = float(c["minutes"].max()) if len(c) and c["minutes"].max() > 0 else 1
    fig.update_yaxes(title="Minutes", range=[0, mx * 1.15], secondary_y=False)
    fig.update_yaxes(range=[0, 100], tickvals=[0, 20, 40, 60, 80, 100], ticktext=["0%", "20%", "40%", "60%", "80%", "100%"],
                     showgrid=False, secondary_y=True)
    fig.update_xaxes(tickangle=-40, tickfont_size=10)
    fig.update_layout(legend=dict(orientation="h", y=1.12, x=0.5, xanchor="center"))
    return _dash_layout(fig, 380)


# ---- Screening Report (one date: Day vs month-to-date), styled like the Excel report ----
TARGET_EFFICIENCY = 85          # shown in the "Tageted Efficiency" box
SCR_BLUE, SCR_GREEN, SCR_GREEN_TXT = "#2E75B6", "#00B050", "#548235"
SCR_TITLE_BLUE, SCR_DAY_BAR, SCR_AVG_BAR, SCR_LABEL_BG = "#0070C0", "#FFC000", "#ED7D31", "#DCE6F1"
SCR_FONT = "Calibri, Segoe UI, Arial, sans-serif"


def scr_label(cat):
    """Reason names exactly as in the Excel report ('... Mts'; Line Loss is 'Line Lost Mints')."""
    if cat == LINE_MGMT_LOSS:
        return "Line Lost Mints"
    return f"{ {'Plan Change Issues': 'Plan Changes Issues'}.get(cat, cat) } Mts"


def scr_axis(maxv):
    """Axis like Excel's auto-scale: ~5 steps of a round size, with a little room after the longest bar."""
    if maxv <= 0:
        return 1.0, 0.2
    raw = maxv / 5
    step = next(s for s in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50) if s >= raw)
    top = np.ceil(maxv / step) * step
    while top < maxv * 1.05:
        top += step
    return float(top), float(step)


def fig_screening(d, bar_color):
    import textwrap
    t5 = d["cats"].head(5)
    labels = ["<br>".join(textwrap.wrap(scr_label(c), 22)) for c in t5["category"]]
    vals = [float(v) for v in t5["pct"]]
    top, step = scr_axis(max(vals) if vals else 0)
    fig = go.Figure(go.Bar(x=vals, y=labels, orientation="h", marker_color=bar_color, marker_line_width=0, width=0.4))
    for v, lab in zip(vals, labels):
        fig.add_annotation(x=v, y=lab, text=f"<b>{v:.2f}%</b>", showarrow=False, xanchor="left", xshift=6, yanchor="middle",
                           bgcolor=SCR_LABEL_BG, font=dict(size=12, color="#404040", family=SCR_FONT), borderpad=3)
    ticks = [round(i * step, 4) for i in range(int(round(top / step)) + 1)]
    fig.update_xaxes(side="top", range=[0, top], tickvals=ticks, ticktext=[f"{t:.1f}%" for t in ticks], showgrid=False,
                     zeroline=False, showline=True, linecolor="#D9D9D9", tickfont=dict(size=12, color="#595959", family=SCR_FONT), ticks="")
    fig.update_yaxes(autorange="reversed", title="", showgrid=False, showline=True, linecolor="#D9D9D9",
                     tickfont=dict(size=12, color="#262626", family=SCR_FONT), ticks="", automargin=True)
    fig.update_layout(height=330, margin=dict(l=8, r=8, t=34, b=8), plot_bgcolor="white", paper_bgcolor="white", showlegend=False,
                      font=dict(family=SCR_FONT))
    return fig


def scr_kpi(title, value, head_color, text_color):
    return (f"<div style='width:21%;min-width:104px;max-width:215px;font-family:{SCR_FONT};text-align:center;'>"
            f"<div style='background:{head_color};color:#fff;font-weight:700;font-size:clamp(11px,1.45vw,16px);padding:7px 4px;"
            f"border:1.5px solid {head_color};'>{title}</div>"
            f"<div style='background:#fff;color:{text_color};font-weight:700;font-size:clamp(13px,1.6vw,17px);padding:6px 4px;"
            f"border:1.5px solid {head_color};border-top:none;'>{value}</div></div>")


def scr_panel_title(text):
    return (f"<div style='font-family:{SCR_FONT};text-align:center;font-weight:700;font-size:clamp(16px,1.9vw,22px);"
            f"color:{SCR_TITLE_BLUE};margin:8px 0 2px 0;'>{text}</div>")


def render_screening_png(unit, sd, d_day, d_avg):
    """The Screening Report as one PNG (matplotlib, so no browser is needed on the server)."""
    import textwrap
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from matplotlib import font_manager as fm
    _have = {f.name for f in fm.fontManager.ttflist}
    plt.rcParams["font.family"] = next((f for f in ("Calibri", "Carlito", "DejaVu Sans") if f in _have), "DejaVu Sans")

    fig = plt.figure(figsize=(11, 6.4), dpi=150, facecolor="white")

    def box(x, y, w, h, fc, ec, lw=1.6):
        fig.add_artist(Rectangle((x, y), w, h, transform=fig.transFigure, facecolor=fc, edgecolor=ec, linewidth=lw, zorder=-1))
    fig.text(0.018, 0.935, f"{unit} Screening Report {sd.strftime('%b-%Y')}", fontsize=29, fontweight="bold", color=SCR_TITLE_BLUE, va="center")
    fig.text(0.03, 0.862, f"{sd.strftime('%A, %B')} {sd.day}, {sd.year}", fontsize=12, color=SCR_BLUE, va="center")
    pct = lambda v: f"{v:.2f}%" if v is not None else "–"
    kpis = [("Day Efficiency", pct(d_day["total_effi"]), SCR_BLUE, SCR_BLUE),
            ("Average Efficiency", pct(d_avg["total_effi"]), SCR_BLUE, SCR_BLUE),
            ("Tageted Efficiency", f"{TARGET_EFFICIENCY}%", SCR_GREEN, SCR_GREEN_TXT)]
    kw, kh = 0.19, 0.056
    for cx, (ttl, val, hc, tc) in zip((0.17, 0.5, 0.83), kpis):
        x0 = cx - kw / 2
        box(x0, 0.745, kw, kh, hc, hc)
        box(x0, 0.745 - kh, kw, kh, "white", hc)
        fig.text(cx, 0.745 + kh / 2, ttl, ha="center", va="center", color="white", fontsize=12.5, fontweight="bold")
        fig.text(cx, 0.745 - kh / 2, val, ha="center", va="center", color=tc, fontsize=13, fontweight="bold")

    pw = 0.475
    for x0, d, ttl, color in ((0.012, d_day, f"{unit} Day Top Five Reasons", SCR_DAY_BAR),
                              (0.513, d_avg, f"{unit} Average Top Five Reasons", SCR_AVG_BAR)):
        box(x0, 0.03, pw, 0.60, "white", "#BFBFBF", lw=1.2)
        fig.text(x0 + pw / 2, 0.585, ttl, ha="center", va="center", fontsize=17, fontweight="bold", color=SCR_TITLE_BLUE)
        ax = fig.add_axes([x0 + 0.165, 0.07, pw - 0.165 - 0.035, 0.405])
        t5 = d["cats"].head(5) if d["has_data"] else d["cats"].head(0)
        labels = ["\n".join(textwrap.wrap(scr_label(c), 22)) for c in t5["category"]]
        vals = [float(v) for v in t5["pct"]]
        top, step = scr_axis(max(vals) if vals else 0)
        ypos = list(range(len(vals)))
        ax.barh(ypos, vals, color=color, height=0.4)
        for y, v in zip(ypos, vals):
            ax.text(v + top * 0.015, y, f"{v:.2f}%", va="center", ha="left", fontsize=10.5, fontweight="bold", color="#404040",
                    bbox=dict(boxstyle="square,pad=0.28", facecolor=SCR_LABEL_BG, edgecolor="none"))
        ax.set_xlim(0, top); ax.set_ylim(len(vals) - 0.5, -0.5)
        ticks = [round(i * step, 4) for i in range(int(round(top / step)) + 1)]
        ax.set_xticks(ticks); ax.set_xticklabels([f"{t:.1f}%" for t in ticks], fontsize=10, color="#595959")
        ax.xaxis.tick_top(); ax.tick_params(axis="both", length=0)
        ax.set_yticks(ypos); ax.set_yticklabels(labels, fontsize=10.5, color="#262626")
        for s in ("right", "bottom"):
            ax.spines[s].set_visible(False)
        for s in ("left", "top"):
            ax.spines[s].set_color("#D9D9D9")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def render_dash_side(d, side):
    """One half of the dashboard on screen: two KPI boxes + three charts."""
    k1, k2 = st.columns(2)
    with k1:
        kpi_card("Efficiency", f"{d['total_effi']:.1f}%" if d["total_effi"] is not None else "–", *DASH_EFF_BOX)
    with k2:
        kpi_card("Total Loss Minutes", f"{d['total_loss']:,.0f}" if d["has_data"] else "–", *DASH_LOSS_BOX)
    section_header("Line-wise Loss Minutes & Efficiency", DASH_NAVY, "📉")
    st.plotly_chart(fig_dash_lines(d), use_container_width=True, key=f"dash_{side}_lines")
    section_header("Top 5 Loss Time Reasons", DASH_REASON_COLORS[LINE_MGMT_LOSS], "⚠️")
    st.plotly_chart(fig_dash_top5(d), use_container_width=True, key=f"dash_{side}_top5")
    section_header("Lost Minutes Pareto Chart", DASH_NAVY, "📊")
    st.plotly_chart(fig_dash_pareto(d), use_container_width=True, key=f"dash_{side}_pareto")


def render_dashboard_png(unit, left, left_label, right, right_label):
    """Whole dashboard as one PNG (drawn with matplotlib so it needs no browser on the server).
    Sized for phones/WhatsApp: 14in wide with larger text, and a short pareto chart."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch, Rectangle

    NAVY = DASH_NAVY
    H = 17.5                      # figure height (inches); the upper part keeps its old inch positions
    K = 21 / H

    def Y(y):                     # old fractional y (21in tall layout) -> new fraction
        return 1 - (1 - y) * K
    fig = plt.figure(figsize=(14, H), dpi=130, facecolor="white")
    fig.add_artist(Rectangle((0, Y(0.955)), 1, 0.045 * K, transform=fig.transFigure, color=DASH_BANNER[0]))
    fig.text(0.5, Y(0.9775), "Sewing lost minutes dashboard", ha="center", va="center", color="white", fontsize=28, fontweight="bold")
    fig.text(0.985, Y(0.9775), f"Unit: {unit}", ha="right", va="center", color="white", fontsize=14)

    cols = [(0.04, left, left_label), (0.53, right, right_label)]
    W = 0.43
    for x0, d, label in cols:
        fig.text(x0 + W / 2, Y(0.932), label, ha="center", va="center", fontsize=16, fontweight="bold", color=NAVY)
        boxes = [("Efficiency", f"{d['total_effi']:.1f}%" if d["total_effi"] is not None else "–", DASH_EFF_BOX[0]),
                 ("Total Loss Minutes", f"{d['total_loss']:,.0f}" if d["has_data"] else "–", DASH_LOSS_BOX[0])]
        for i, (lab, val, colr) in enumerate(boxes):
            bx = x0 + i * (W / 2 + 0.005)
            fig.add_artist(FancyBboxPatch((bx, Y(0.868)), W / 2 - 0.005, 0.045 * K, boxstyle="round,pad=0,rounding_size=0.008",
                                          transform=fig.transFigure, facecolor=colr, edgecolor="none"))
            fig.text(bx + (W / 2 - 0.005) / 2, Y(0.9), lab.upper(), ha="center", va="center", color="white", fontsize=11, fontweight="bold")
            fig.text(bx + (W / 2 - 0.005) / 2, Y(0.8795), val, ha="center", va="center", color="white", fontsize=24, fontweight="bold")

        def title(y, text, colr):
            fig.text(x0, y, text, ha="left", va="bottom", fontsize=14, fontweight="bold", color=colr)
            fig.add_artist(plt.Line2D([x0, x0 + W], [y - 0.002, y - 0.002], transform=fig.transFigure, color=colr, lw=1.5))

        # 1) loss minutes + efficiency by line
        title(Y(0.838), "Line-wise Loss Minutes & Efficiency", NAVY)
        ax = fig.add_axes([x0, Y(0.665), W, 0.158 * K])
        x = d["lines"] + ["Total"]; bars = d["loss"] + [d["total_loss"]]; eff = d["effi"] + [d["total_effi"]]
        mx = max(bars) if bars and max(bars) > 0 else 1
        ax.bar(range(len(x)), bars, color=loss_bar_colors(bars), width=0.55)
        for i, v in enumerate(bars):
            ax.text(i, v + mx * 0.03, f"{v:,.0f}", ha="center", va="bottom", fontsize=10.5, fontweight="bold")
        ax.set_ylim(0, mx * 2.6); ax.set_xlim(-0.6, len(x) - 0.4)
        ax2 = ax.twinx()
        pts = [(i, v) for i, v in enumerate(eff) if v is not None]
        if pts:
            ax2.plot([p[0] for p in pts], [p[1] for p in pts], color=NAVY, lw=2.8, marker="o", ms=7, mfc=NAVY, mec="white", mew=1.5)
            for i, v in pts:
                ax2.text(i, v + 5, f"{v:.1f}%", ha="center", va="bottom", fontsize=10.5, fontweight="bold", color=NAVY)
        ax2.set_ylim(-60, 108); ax2.axis("off")
        ax.set_xticks(range(len(x))); ax.set_xticklabels([t.replace("Line # ", "L") if len(x) > 9 else t for t in x], fontsize=10.5)
        ax.set_yticks([]); [ax.spines[s].set_visible(False) for s in ("top", "right", "left")]
        ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color="#e8944a"), plt.Line2D([0], [0], color=NAVY, marker="o")],
                  labels=["Loss minutes", "Efficiency %"], loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=2, frameon=False, fontsize=10.5)

        # 2) top 5 reasons
        title(Y(0.605), "Top 5 Loss Time Reasons", DASH_REASON_COLORS[LINE_MGMT_LOSS])
        ax = fig.add_axes([x0 + 0.14, Y(0.43), W - 0.14, 0.15 * K])
        t5 = d["cats"].head(5)
        ypos = list(range(len(t5)))[::-1]
        ax.barh(ypos, t5["minutes"], color=reason_colors(t5["category"]), height=0.55)
        m5 = float(t5["minutes"].max()) if len(t5) and t5["minutes"].max() > 0 else 1
        for y, p, m in zip(ypos, t5["pct"], t5["minutes"]):
            ax.text(m + m5 * 0.02, y, f"{p:.1f}%, {m:,.0f}", va="center", fontsize=10.5, fontweight="bold")
        ax.set_xlim(0, m5 * 1.5); ax.set_yticks(ypos); ax.set_yticklabels(t5["category"], fontsize=10.5)
        ax.set_xticks([]); [ax.spines[s].set_visible(False) for s in ("top", "right", "bottom")]

        # 3) pareto - short chart (2.5in tall) with room underneath for the rotated names
        title(Y(0.395), "Lost Minutes Pareto Chart", NAVY)
        p_h = 2.5 / H
        ax = fig.add_axes([x0 + 0.045, Y(0.372) - p_h, W - 0.09, p_h])
        c = d["cats"]
        ax.bar(range(len(c)), c["minutes"], color=reason_colors(c["category"]), width=0.82)
        mp = float(c["minutes"].max()) if len(c) and c["minutes"].max() > 0 else 1
        for i, v in enumerate(c["minutes"]):
            if v >= mp * 0.5:      # tallest bar: label inside, so it never collides with the cumulative line
                ax.text(i, v - mp * 0.02, f"{v:,.0f}", ha="center", va="top", fontsize=9.5, rotation=90, color="white", fontweight="bold")
            else:
                ax.text(i, v + mp * 0.02, f"{v:,.0f}", ha="center", va="bottom", fontsize=9.5, rotation=90)
        ax.set_ylim(0, mp * 1.28); ax.set_xlim(-0.6, len(c) - 0.4)
        ax.set_xticks(range(len(c))); ax.set_xticklabels(c["category"], rotation=45, ha="right", rotation_mode="anchor", fontsize=10)
        ax.tick_params(axis="y", labelsize=9.5); [ax.spines[s].set_visible(False) for s in ("top",)]
        ax.set_ylabel("Minutes", fontsize=10.5)
        ax2 = ax.twinx()
        ax2.plot(range(len(c)), c["cum"], color=NAVY, lw=2.4, marker="o", ms=5, mfc=NAVY, mec="white", mew=1.2)
        ax2.set_ylim(0, 105); ax2.set_yticks([0, 20, 40, 60, 80, 100]); ax2.set_yticklabels([f"{t}%" for t in (0, 20, 40, 60, 80, 100)], fontsize=9.5)
        ax2.spines["top"].set_visible(False)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


# ----------------------------------------------------------------------------
# AUTHENTICATION  (accounts live in the database; see Admin tab)
# ----------------------------------------------------------------------------
def load_cookie_cfg():
    try:
        if "cookie" in st.secrets:
            return dict(st.secrets["cookie"])
    except Exception:
        pass
    if os.path.exists("auth_config.yaml"):
        with open("auth_config.yaml") as f:
            return yaml.load(f, Loader=SafeLoader)["cookie"]
    st.error("No [cookie] section found in Secrets.")
    st.stop()


cookie_cfg = load_cookie_cfg()
credentials = load_auth_users()  # cached; passwords are already bcrypt hashes -> no hashing per rerun
if not any(v.get("role") == "admin" for v in credentials["usernames"].values()):
    # Cached list shows no admin: check the database itself (only happens until one exists).
    if not admin_exists():
        s1, s2, s3 = st.columns([1, 1.3, 1])
        with s2:
            brand_header(center=True, subtitle="SBU AM-4A")
            st.write("")
            render_first_run_setup()
        st.stop()
    clear_admin_caches()
    credentials = load_auth_users()

authenticator = stauth.Authenticate(
    credentials, cookie_cfg["name"], cookie_cfg["key"], cookie_cfg.get("expiry_days", 7),
)

if not st.session_state.get("authentication_status"):
    l1, l2, l3 = st.columns([1, 1.3, 1])
    with l2:
        brand_header(center=True, subtitle="SBU AM-4A")
        st.write("")
        _fl = st.session_state.pop("_flash", None)
        if _fl:
            st.success(_fl[1])
        authenticator.login(location="main")

auth_status = st.session_state.get("authentication_status")

if auth_status is False:
    st.error("Username or password is incorrect.")
    st.stop()
elif auth_status is None:
    st.stop()

username = st.session_state.get("username")
display_name = st.session_state.get("name")
user_cfg = credentials["usernames"].get(username, {})
user_role = user_cfg.get("role", "viewer")
is_admin = user_role == "admin"
can_enter_data = user_role in ("entry", "admin")

# Units this account may see: admin = every active unit; others = their assigned active units.
_active_units = [u["name"] for u in load_units() if u["active"]]
if is_admin:
    allowed_units = _active_units
else:
    allowed_units = [u for u in (user_cfg.get("units") or []) if u in _active_units]

with st.sidebar:
    if os.path.exists(LOGO_PATH):
        st.image(LOGO_PATH, width=60)
    st.markdown(
        f"<div style='font-size:11px; letter-spacing:1.5px; color:{PALETTE['gray']}; "
        f"font-weight:700; text-transform:uppercase;'>{COMPANY_NAME}</div>",
        unsafe_allow_html=True,
    )
    st.markdown(f"**{display_name}**")

    if len(allowed_units) > 1:
        active_unit = st.selectbox("Active Unit", allowed_units, key="active_unit_select")
    elif allowed_units:
        active_unit = allowed_units[0]
    else:
        active_unit = None

    authenticator.logout("Logout", "sidebar")

if active_unit is None:
    brand_header()
    if is_admin:
        st.warning("No active units yet. Add one below.")
        render_admin()
    else:
        st.warning("No unit is assigned to your account yet. Please contact the admin.")
    st.stop()

active_lines = lines_for(active_unit, True)    # shown in entry forms
all_lines = lines_for(active_unit, False)      # used for filters/charts (keeps history of retired lines)

if "selected_date" not in st.session_state:
    st.session_state.selected_date = today_pkt()

st_autorefresh(interval=30 * 60_000, key="global_refresh")  # refresh only every 30 min; otherwise only on manual reload

# ----------------------------------------------------------------------------
# HEADER
# ----------------------------------------------------------------------------
brand_header(unit=active_unit)
st.markdown("<hr style='margin-top:2px; margin-bottom:10px;'>", unsafe_allow_html=True)

_labels = (["📝 Data Entry"] if can_enter_data else []) + ["📊 Dashboard", "📈 Production Dashboard", "🧾 Screening Report"] + (["⚙️ Admin"] if is_admin else [])
_tabs = iter([st.container()] if len(_labels) == 1 else st.tabs(_labels))
tab_entry = next(_tabs) if can_enter_data else None
tab_dashboard = next(_tabs)
tab_prod = next(_tabs)
tab_screen = next(_tabs)
tab_admin = next(_tabs) if is_admin else None

if is_admin:
    with tab_admin:
        render_admin()

# One query per page render, shared by every tab below (instead of each tab querying separately).
# Scoped to the active unit at the SQL level (and cached for a few seconds) so every
# tab below (entry, today's log, all records, dashboard) only ever sees/writes data
# for that one unit, and ordinary reruns don't re-hit the database each time.
df_all = load_data(active_unit)
df_daily = load_daily(active_unit)
cap_df = load_capacity(active_unit)

# ----------------------------------------------------------------------------
# DATA ENTRY (entry-role only)
# ----------------------------------------------------------------------------
if can_enter_data:
    with tab_entry:
        sub_new, sub_ongoing, sub_today, sub_records, sub_daily = st.tabs(
            ["➕ New Entry", "🔴 Ongoing Issues", "📋 Today's Log", "🗂️ All Records", "📆 Daily Production"]
        )

        # ---- Quick log: issue already resolved ----
        with sub_new:
            cdate, _ = st.columns([1, 2])
            with cdate:
                section_header("Date", PALETTE["sky"], "📅")
                st.session_state.selected_date = st.date_input(
                    "Production date", value=st.session_state.selected_date,
                    format="DD-MM-YYYY", label_visibility="collapsed",
                )

            section_header("Log a Resolved Loss Time Event", PALETTE["amber"], "⏱️")
            st.caption("Use this for issues that are already over. For an issue still happening, use the **Ongoing Issues** tab instead.")

            if "entry_form_key" not in st.session_state:
                st.session_state.entry_form_key = 0
            fk = st.session_state.entry_form_key

            c1, c2 = st.columns(2)
            with c1:
                line = st.selectbox("Select Line", active_lines, key=f"line_{fk}")
            with c2:
                category = st.selectbox("Select Reason Category", CATEGORIES, key=f"category_{fk}")
            reason = st.text_area("Detailed Reason", height=80, key=f"reason_{fk}",
                                   placeholder="e.g. Waiting for trim from store...")
            c3, c4 = st.columns(2)
            with c3:
                minutes_lost = st.number_input(
                    "Minutes Lost", min_value=0.0, step=1.0, value=None, format="%.0f",
                    placeholder="Enter minutes lost", key=f"minutes_lost_{fk}",
                )
            with c4:
                workstations_affected = st.number_input(
                    "No. of Work-stations Affected", min_value=1, step=1, value=None, format="%d",
                    placeholder="Enter no. of work-stations", key=f"workstations_{fk}",
                )

            if minutes_lost is not None and workstations_affected is not None:
                total_preview = minutes_lost * workstations_affected
                st.markdown(
                    f"<div style='background:#f0f2f6; border-radius:10px; padding:10px 14px; "
                    f"margin:6px 0; font-size:14px;'>"
                    f"<b>Total Minutes Lost</b> = {minutes_lost:.0f} × {workstations_affected:.0f} "
                    f"= <b style='color:{PALETTE['rose']};'>{total_preview:.0f}</b></div>",
                    unsafe_allow_html=True,
                )
            else:
                st.caption("Total Minutes Lost will be calculated here once both fields above are filled in.")

            if st.button("Submit", use_container_width=True, type="primary", key=f"submit_btn_{fk}"):
                if not line:
                    st.error("No line is set up for this unit yet. Please ask the admin to add lines.")
                elif minutes_lost is None or minutes_lost <= 0:
                    st.error("Please enter minutes lost greater than 0.")
                elif workstations_affected is None or workstations_affected < 1:
                    st.error("Please enter the number of work-stations affected.")
                elif not reason.strip():
                    st.error("Please enter a detailed reason.")
                else:
                    add_closed_entry(
                        st.session_state.selected_date.isoformat(),
                        line, category, reason.strip(), minutes_lost, workstations_affected, display_name,
                        active_unit,
                    )
                    total_minutes = minutes_lost * workstations_affected
                    st.success(f"Recorded: {line} | {category} | {total_minutes:.0f} total min "
                               f"({minutes_lost:.0f} × {workstations_affected:.0f})")
                    st.session_state.entry_form_key += 1
                    st.rerun()

        # ---- Ongoing issues: start now / resolve later ----
        with sub_ongoing:
            section_header("Start a New Ongoing Issue", PALETTE["rose"], "🔴")
            st.caption("Log it the moment it starts. It will show live on the Dashboard until you resolve it.")
            with st.form("start_form", clear_on_submit=True):
                c1, c2 = st.columns(2)
                with c1:
                    o_line = st.selectbox("Select Line", active_lines, key="o_line")
                with c2:
                    o_category = st.selectbox("Select Reason Category", CATEGORIES, key="o_cat")
                o_reason = st.text_area("Detailed Reason", height=70, key="o_reason",
                                         placeholder="e.g. Main sewing machine motor failure...")
                o_workstations = st.number_input(
                    "No. of Work-stations Affected", min_value=1, step=1, value=None, format="%d",
                    placeholder="Enter no. of work-stations", key="o_workstations",
                )
                start_submitted = st.form_submit_button("🔴 Start Issue", use_container_width=True, type="primary")
                if start_submitted:
                    if not o_line:
                        st.error("No line is set up for this unit yet. Please ask the admin to add lines.")
                    elif not o_reason.strip():
                        st.error("Please enter a detailed reason.")
                    elif o_workstations is None or o_workstations < 1:
                        st.error("Please enter the number of work-stations affected.")
                    else:
                        start_open_issue(o_line, o_category, o_reason.strip(), o_workstations, display_name, active_unit)
                        st.success(f"Started: {o_line} | {o_category} — now live on the Dashboard.")
                        st.rerun()

            section_header("Currently Ongoing", PALETTE["rose"], "⏳")
            open_df = df_all[df_all["status"] == "open"].copy()
            if open_df.empty:
                st.info("No ongoing issues right now.")
            else:
                now = now_pkt()
                for _, row in open_df.iterrows():
                    elapsed = round((now - parse_dt(row["start_time"])).total_seconds() / 60)
                    ws = row["workstations_affected"] or 1
                    running_total = elapsed * ws
                    ic1, ic2 = st.columns([5, 1])
                    with ic1:
                        st.markdown(
                            f"🔴 **{row['line']}** — {row['category']} — *{row['reason']}* "
                            f"— running **{elapsed} min** × **{ws:.0f} work-stations** "
                            f"= **{running_total:.0f} total min so far** "
                            f"(started {parse_dt(row['start_time']).strftime('%H:%M')})"
                        )
                    with ic2:
                        if st.button("Resolve", key=f"resolve_{row['id']}"):
                            resolve_issue(row["id"])
                            st.rerun()

        # ---- Today's log ----
        with sub_today:
            df_today = df_all[(df_all["entry_date"] == st.session_state.selected_date.isoformat())
                               & (df_all["status"] == "closed")]

            if not df_today.empty:
                kpi_card("Total Lost Minutes Today", f"{df_today['minutes'].sum():,.0f}",
                         PALETTE["rose"], "#e67e22")
                st.write("")
                disp = df_today[["id", "line", "category", "reason", "minutes_lost",
                                  "workstations_affected", "minutes", "entry_date"]].copy()
                disp["entry_date"] = disp["entry_date"].apply(fmt_ddmmyyyy)
                disp = disp.rename(columns={
                    "minutes_lost": "Minutes Lost", "workstations_affected": "Work-stations Affected",
                    "minutes": "Total Minutes Lost",
                })
                st.dataframe(disp, use_container_width=True, hide_index=True, height=260)
                st.download_button(
                    "⬇️ Download Today's Records as Excel", to_excel_bytes(disp),
                    file_name=f"loss_time_today_{st.session_state.selected_date.isoformat()}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
                with st.expander("🗑️ Delete an entry (mistake correction)"):
                    del_id = st.selectbox(
                        "Select entry ID to delete",
                        df_today["id"].tolist(),
                        format_func=lambda i: f"#{i} — "
                        f"{df_today.loc[df_today['id']==i,'line'].values[0]} / "
                        f"{df_today.loc[df_today['id']==i,'category'].values[0]} / "
                        f"{df_today.loc[df_today['id']==i,'minutes'].values[0]:.0f} min",
                    )
                    if st.button("Delete Selected Entry", type="secondary"):
                        delete_entry(del_id)
                        st.rerun()
            else:
                st.info("No resolved entries yet for this date.")

        # ---- All records ----
        with sub_records:
            closed_df = df_all[df_all["status"] == "closed"]
            if closed_df.empty:
                st.info("No records yet.")
            else:
                section_header("Filters", PALETTE["sky"], "🔎")
                date_options = sorted(closed_df["entry_date"].unique(), reverse=True)
                date_label_map = {fmt_ddmmyyyy(d): d for d in date_options}
                rf1, rf2, rf3 = st.columns(3)
                with rf1:
                    rdate = st.multiselect("Date", list(date_label_map.keys()), key="rec_date")
                with rf2:
                    rline = st.multiselect("Line", all_lines, key="rec_line")
                with rf3:
                    rcat = st.multiselect("Category", CATEGORIES, key="rec_cat")

                rdf = closed_df.copy()
                if rdate:
                    rdf = rdf[rdf["entry_date"].isin([date_label_map[l] for l in rdate])]
                if rline:
                    rdf = rdf[rdf["line"].isin(rline)]
                if rcat:
                    rdf = rdf[rdf["category"].isin(rcat)]

                section_header("All Records", PALETTE["navy"], "🗂️")
                disp_all = rdf.sort_values("recorded_at", ascending=False)[
                    ["id", "entry_date", "line", "category", "reason", "minutes_lost",
                     "workstations_affected", "minutes", "recorded_by"]
                ].copy()
                disp_all["entry_date"] = disp_all["entry_date"].apply(fmt_ddmmyyyy)
                disp_all = disp_all.rename(columns={
                    "minutes_lost": "Minutes Lost", "workstations_affected": "Work-stations Affected",
                    "minutes": "Total Minutes Lost",
                })
                SHOW_MAX = 500
                if len(disp_all) > SHOW_MAX:
                    st.caption(f"Showing the latest {SHOW_MAX} of {len(disp_all):,} records (use the filters above to narrow down). "
                               "The Excel / CSV downloads below contain all of them.")
                _rv = st.session_state.get("rec_ver", 0)
                _rm = st.session_state.pop("_rec_msg", None)
                if _rm:
                    st.success(_rm)
                shown = disp_all.head(SHOW_MAX).copy()
                _emap = load_edit_map(active_unit)
                shown["Last Edited"] = [last_edited_label(_emap[i]) if i in _emap else "" for i in shown["id"]]
                _bar = st.container()
                if can_enter_data:
                    _tk = f"rec_tbl_{_rv}_{abs(hash((tuple(rdate), tuple(rline), tuple(rcat))))}"
                    ev = st.dataframe(shown, use_container_width=True, hide_index=True, height=340,
                                      on_select="rerun", selection_mode=["single-row", "single-cell"], key=_tk)
                    _rows = ev.selection.rows if (ev and ev.selection) else []
                    sel_rec = None
                    if _rows and _rows[0] < len(shown):
                        sel_rec = closed_df[closed_df["id"] == int(shown.iloc[_rows[0]]["id"])].iloc[0].to_dict()
                    with _bar:
                        hb1, hb2, hb3 = st.columns([8, 1.4, 1.4])
                        hb1.caption("Tick the checkbox at the start of a row, then use **Edit** or **Delete** (top right). Click a name/date under Last Edited to see what was changed."
                                    if sel_rec is None else f"Selected: record #{sel_rec['id']} · {sel_rec['line']} · {sel_rec['category']}")
                        if hb2.button("✏️ Edit", disabled=sel_rec is None, use_container_width=True, key="rec_edit_btn"):
                            edit_record_dialog(sel_rec, active_unit, all_lines, display_name)
                        if hb3.button("🗑️ Delete", disabled=sel_rec is None, use_container_width=True, key="rec_del_btn"):
                            delete_record_dialog(sel_rec, active_unit, display_name)
                    # clicking a "Last Edited" cell opens that record's edit details
                    _cells = (getattr(ev.selection, "cells", None) or []) if (ev and ev.selection) else []
                    _csig = (_tk, int(_cells[0][0]), _cells[0][1]) if _cells else None
                    _prev = st.session_state.get("_cell_sig")
                    st.session_state["_cell_sig"] = _csig
                    if _csig and _csig != _prev and _csig[2] == "Last Edited" and _csig[1] < len(shown):
                        _rid = int(shown.iloc[_csig[1]]["id"])
                        if _rid in _emap:
                            edit_history_dialog(closed_df[closed_df["id"] == _rid].iloc[0].to_dict(), _emap[_rid])
                else:
                    st.dataframe(shown, use_container_width=True, hide_index=True, height=340)

                dl1, dl2 = st.columns(2)
                with dl1:
                    st.download_button("⬇️ Download as Excel", to_excel_bytes(disp_all),
                                        file_name="loss_time_data.xlsx",
                                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                with dl2:
                    st.download_button("⬇️ Download as CSV", disp_all.to_csv(index=False).encode("utf-8"),
                                        file_name="loss_time_data.csv", mime="text/csv")

                with st.expander("🕘 Edit & delete history"):
                    _log = load_edit_log(active_unit)
                    if not _log:
                        st.caption("No edits or deletions yet.")
                    else:
                        st.dataframe(pd.DataFrame({
                            "When": [str(r[0]).replace("T", " ") for r in _log], "By": [r[1] for r in _log],
                            "Action": [r[2].title() for r in _log], "Record #": [r[3] for r in _log],
                            "What": [log_summary(r[2], r[4]) for r in _log]}),
                            use_container_width=True, hide_index=True, height=260)
                        st.caption("Latest 100 changes.")

        # ---- Excel export of the "Sewing Lost Reasons" sheet ----
        with sub_records:
            section_header("Download the 'Sewing Lost Reasons' sheet (Excel)", PALETTE["green"], "📑")
            x_rng = st.date_input("Select date range", value=(today_pkt().replace(day=1), today_pkt()),
                                  format="DD-MM-YYYY", key="sheet_range")
            if isinstance(x_rng, (tuple, list)) and len(x_rng) == 2:
                x_start, x_end = x_rng
            elif isinstance(x_rng, (tuple, list)) and len(x_rng) == 1:
                x_start = x_end = x_rng[0]
            else:
                x_start = x_end = x_rng
            _closed_x = df_all[df_all["status"] == "closed"]
            _xsig = (active_unit, x_start.isoformat(), x_end.isoformat(), len(df_daily),
                     str(df_daily["updated_at"].max()) if not df_daily.empty else "",
                     str(cap_df["updated_at"].max()) if not cap_df.empty else "",
                     len(_closed_x), int(_closed_x["id"].max()) if not _closed_x.empty else 0)
            _xf = st.session_state.get("sheet_file")
            if _xf and _xf[0] == _xsig:
                if _xf[1] is None:
                    st.warning("No production data or loss records in this date range.")
                else:
                    st.download_button(
                        f"⬇️ Download Sewing Lost Reasons ({fmt_ddmmyyyy(x_start.isoformat())} to {fmt_ddmmyyyy(x_end.isoformat())})",
                        _xf[1], file_name=(f"Sewing_Lost_Reasons_and_Minutes_Details_{unit_label(active_unit)}_{x_start.strftime('%b-%y')}.xlsx"
                                   if x_start.strftime("%Y-%m") == x_end.strftime("%Y-%m") else
                                   f"Sewing_Lost_Reasons_and_Minutes_Details_{unit_label(active_unit)}_{x_start.isoformat()}_to_{x_end.isoformat()}.xlsx"),
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="dl_sheet")
            elif st.button("Prepare Excel for these dates", key="prep_sheet"):
                with st.spinner("Building the sheet…"):
                    st.session_state["sheet_file"] = (
                        _xsig, build_sewing_workbook(active_unit, x_start, x_end, _closed_x, df_daily, load_lines(), cap_df))
                st.rerun()

        # ---- Daily production figures per line (Sewing Lost Reasons sheet) ----
        with sub_daily:
            section_header("Daily Production Data — per line", PALETTE["teal"], "📆")
            st.caption(
                "Enter the day's figures and **come back and correct them any time** (e.g. next day when actual data "
                "arrives) — saving again simply overwrites that line. A line left completely blank is treated as not run. "
                "**Planned Eff %**: type e.g. 75 for 75% (blank = 75%); it drives 'Line Capacity As per SAM (8 Hours)'. "
                "Loss reasons are not entered here: they come from the loss-time entries already logged. "
                "Download the full sheet from the **Production Dashboard** tab."
            )
            _dm = st.session_state.pop("_daily_msg", None)
            if _dm:
                st.success(_dm)
            d_date = st.date_input("Report date", value=today_pkt(), format="DD-MM-YYYY", key="daily_date")
            d_iso = d_date.isoformat()
            _cm_key = d_iso[:7]
            _cm_caps, _cm_unit, _cm_saved = capacity_for(cap_df, _cm_key)
            _cm_label = datetime.strptime(_cm_key + "-01", "%Y-%m-%d").strftime("%B %Y")
            with st.expander(f"⚙️ Line Capacity for {_cm_label} — set once a month" + ("" if _cm_saved else "   ⚠️ not saved yet"),
                             expanded=not _cm_saved):
                st.caption("Fixed for the whole month, editable any time. Feeds Line Capacity and WIP Status here and the capacity "
                           "block at the top of the downloaded sheet. Until you save a month, the last saved month "
                           "(or the old defaults 1000 / 1500 / 2000) is used.")
                _cc = st.columns(6)
                _cap_unit = _cc[0].number_input("Unit-wise capacity", min_value=0.0, step=100.0, value=_cm_unit, format="%.0f",
                                                key=f"capu_{active_unit}_{_cm_key}")
                _cap_in = {}
                for (_lt, _col), _c in zip(CAP_TYPES, _cc[1:]):
                    _cap_in[_col] = _c.number_input(_lt, min_value=0.0, step=100.0, value=float(_cm_caps[_lt]), format="%.0f",
                                                    key=f"cap_{active_unit}_{_cm_key}_{_col}")
                if any(v not in (1000, 1500, 2000) for v in _cap_in.values()):
                    st.caption("Note: WIP Status (Low / Moderate / WIP Maintain) is only worked out for line capacities of 1000, 1500 or 2000.")
                if st.button("💾 Save Capacity", key=f"capsave_{active_unit}_{_cm_key}"):
                    save_capacity(active_unit, _cm_key, None if _cap_unit is None else float(_cap_unit),
                                  {k: float(v) for k, v in _cap_in.items()}, display_name)
                    st.session_state["_daily_msg"] = f"Saved line capacity for {_cm_label}."
                    st.rerun()
            lt_map = line_type_map(active_unit)
            saved_d = df_daily[df_daily["entry_date"] == d_iso].set_index("line")
            grid_lines = active_lines + [l for l in saved_d.index if l not in active_lines]
            if not grid_lines:
                st.info("No lines are set up for this unit yet. Please ask the admin to add lines.")
            else:
                no_type = [l for l in grid_lines if not lt_map.get(l)]
                if no_type:
                    st.warning("Line type not set for: " + ", ".join(no_type) +
                               ". Ask the admin to set it in Admin → Lines (needed for line capacity and WIP status).")
                ver_key, pre_key = f"daily_ver_{active_unit}_{d_iso}", f"daily_pre_{active_unit}_{d_iso}"
                ver, pre = st.session_state.get(ver_key, 0), st.session_state.get(pre_key, {})

                def _val(line, col):
                    if line in saved_d.index:
                        v = saved_d.at[line, col]
                    else:
                        v = pre.get(line, {}).get(col)
                    return None if (v is None or (isinstance(v, float) and np.isnan(v))) else v

                base = pd.DataFrame({
                    "Line": grid_lines,
                    "Style #": [_val(l, "style") for l in grid_lines],
                    "Brand": [_val(l, "brand") for l in grid_lines],
                    "SAM": [_val(l, "sam") for l in grid_lines],
                    "WIP": [_val(l, "wip") for l in grid_lines],
                    "Work Stations": [_val(l, "workstations") for l in grid_lines],
                    "O.T Mts": [_val(l, "ot_mts") for l in grid_lines],
                    "Achieved Target": [_val(l, "achieved_target") for l in grid_lines],
                    "Planned Eff %": [_val(l, "planned_eff") for l in grid_lines],
                    "Remarks": [_val(l, "remarks") for l in grid_lines],
                })
                for c in ("SAM", "WIP", "Work Stations", "O.T Mts", "Achieved Target", "Planned Eff %"):
                    base[c] = pd.to_numeric(base[c], errors="coerce")

                if st.button("↩️ Fill Style, Brand, SAM, Work Stations & Planned Eff from each line's last entry", key=f"daily_copy_{d_iso}"):
                    prev = (df_daily[df_daily["entry_date"] < d_iso].sort_values("entry_date")
                            .groupby("line").tail(1).set_index("line"))
                    st.session_state[pre_key] = {
                        l: {c: prev.at[l, c] for c in ("style", "brand", "sam", "workstations", "planned_eff")}
                        for l in grid_lines if l in prev.index and l not in saved_d.index
                    }
                    st.session_state[ver_key] = ver + 1
                    st.rerun()

                edited = st.data_editor(
                    base, key=f"daily_editor_{active_unit}_{d_iso}_{ver}", hide_index=True,
                    use_container_width=True, num_rows="fixed", disabled=["Line"],
                    column_config={
                        "Style #": st.column_config.TextColumn(width="large"),
                        "Brand": st.column_config.TextColumn(),
                        "Remarks": st.column_config.TextColumn(width="large"),
                        "SAM": st.column_config.NumberColumn(min_value=0.0, step=0.01, format="%.2f"),
                        "WIP": st.column_config.NumberColumn(min_value=0, step=1, format="%.0f"),
                        "Work Stations": st.column_config.NumberColumn(min_value=0, step=1, format="%.0f"),
                        "O.T Mts": st.column_config.NumberColumn(min_value=0, step=1, format="%.0f"),
                        "Achieved Target": st.column_config.NumberColumn(min_value=0, step=1, format="%.0f"),
                        "Planned Eff %": st.column_config.NumberColumn(
                            min_value=1, max_value=100, step=1, format="%g%%",
                            help="Type 75 for 75%. Used for 'Line Capacity As per SAM (8 Hours)'. Blank = 75%."),
                    },
                )

                if st.button("💾 Save Daily Data", type="primary", use_container_width=True, key=f"daily_save_{d_iso}"):
                    def _n(v):
                        return None if pd.isna(v) else float(v)

                    def _t(v):
                        return None if (v is None or pd.isna(v) or not str(v).strip()) else str(v).strip()
                    rows = [{
                        "line": r["Line"], "style": _t(r["Style #"]), "brand": _t(r["Brand"]), "sam": _n(r["SAM"]),
                        "wip": _n(r["WIP"]), "workstations": _n(r["Work Stations"]), "ot_mts": _n(r["O.T Mts"]),
                        "achieved_target": _n(r["Achieved Target"]), "planned_eff": _n(r["Planned Eff %"]),
                        "remarks": _t(r["Remarks"]),
                    } for _, r in edited.iterrows()]
                    save_daily(active_unit, d_iso, rows, display_name)
                    st.session_state[pre_key] = {}
                    st.session_state[ver_key] = ver + 1
                    st.session_state["_daily_msg"] = f"Saved daily data for {fmt_ddmmyyyy(d_iso)}."
                    st.rerun()

                # live preview of the sheet's formulas for what is currently in the grid
                section_header("Calculated (as per the sheet's formulas)", PALETTE["sky"], "🧮")
                closed_now = df_all[df_all["status"] == "closed"]
                exp_day = closed_now[closed_now["entry_date"] == d_iso].groupby("line")["minutes"].sum()
                pv = pd.DataFrame({
                    "line": edited["Line"], "sam": edited["SAM"], "wip": edited["WIP"],
                    "workstations": edited["Work Stations"], "ot_mts": edited["O.T Mts"],
                    "achieved_target": edited["Achieved Target"], "planned_eff": edited["Planned Eff %"],
                    "entry_date": d_iso,
                })
                pv["line_type"] = pv["line"].map(lt_map)
                pv["explained"] = pv["line"].map(exp_day).fillna(0)
                pm_ = compute_metrics(pv, cap_df)
                show = pd.DataFrame({"Line": pm_["line"]})
                done = pm_["complete"]

                def _f(col, fmt):
                    return [fmt(v) if ok and pd.notna(v) else "" for v, ok in zip(pm_[col], done)]
                show["Line Capacity"] = [f"{int(v)}" if pd.notna(v) else "" for v in pm_["capacity"]]
                show["Allowed Mts"] = _f("allowed", lambda v: f"{v:,.0f}")
                show["Plan Mts"] = _f("plan", lambda v: f"{v:,.0f}")
                show["Earned Mts"] = _f("earned", lambda v: f"{v:,.0f}")
                show["Total Lost Mts"] = _f("lost", lambda v: f"{v:,.0f}")
                show["Effi %"] = _f("effi", lambda v: f"{v * 100:.1f}%")
                show["Line Capacity As per SAM (8 Hours)"] = _f("cap8", lambda v: f"{v:,.0f}")
                show["WIP Status"] = [s if ok else "" for s, ok in zip(pm_["wip_status"], done)]
                show["Reasons Mts"] = [f"{v:,.0f}" for v in pm_["explained"]]
                show["Line Lost Minutes"] = _f("line_lost", lambda v: f"{v:,.0f}")
                show["Lost Pcs"] = _f("lost_pcs", lambda v: f"{v:,.0f}")
                show["Line Lost Min %"] = _f("line_lost_pct", lambda v: f"{v * 100:.1f}%")
                st.dataframe(show, use_container_width=True, hide_index=True)
                st.caption("A line shows calculated values once Work Stations, SAM and Achieved Target are filled in "
                           "(this preview reflects what is in the grid now, saved or not).")

# ----------------------------------------------------------------------------
# DASHBOARD (everyone) — live alert banner + 4 charts, gentle scrolling OK
# ----------------------------------------------------------------------------
with tab_dashboard:
    df = df_all
    open_df = df[df["status"] == "open"].copy()

    # ---- Live ongoing-issue alert banner ----
    if not open_df.empty:
        now = now_pkt()
        st.markdown(
            f"<div style='background:#fdecea; border:1px solid {PALETTE['rose']}; "
            f"border-radius:10px; padding:10px 16px; margin-bottom:10px;'>"
            f"<span style='color:{PALETTE['rose']}; font-weight:800; font-size:14px;'>"
            f"🔴 {len(open_df)} ONGOING ISSUE{'S' if len(open_df) > 1 else ''}</span>",
            unsafe_allow_html=True,
        )
        for _, row in open_df.iterrows():
            elapsed = round((now - parse_dt(row["start_time"])).total_seconds() / 60)
            ws = row["workstations_affected"] or 1
            total_so_far = round(elapsed * ws)
            st.markdown(
                f"<div style='padding:3px 0 3px 4px; font-size:14px;'>"
                f"🔴 <b>{row['line']}</b> — {row['category']} — running <b>{elapsed} min</b> "
                f"({total_so_far} minutes lost)</div>",
                unsafe_allow_html=True,
            )
        st.markdown("</div>", unsafe_allow_html=True)

    closed_df = df[df["status"] == "closed"]

    if closed_df.empty:
        st.info("No resolved data yet. Charts will appear here once loss-time entries are logged.")
    else:
        all_dates = sorted(pd.to_datetime(closed_df["entry_date"]).dt.date.unique())
        min_date, max_date = all_dates[0], max(all_dates[-1], today_pkt())

        fc1, fc2, fc3 = st.columns(3)
        with fc1:
            date_range = st.date_input(
                "Filter by Date (from – to)",
                value=(today_pkt(), today_pkt()),
                min_value=min_date, max_value=max_date,
                format="DD-MM-YYYY", key="dash_date_range",
            )
        with fc2:
            line_filter = st.multiselect("Filter by Line", all_lines)
        with fc3:
            category_filter = st.multiselect("Filter by Category", CATEGORIES)

        if isinstance(date_range, tuple) and len(date_range) == 2:
            start_d, end_d = date_range
        elif isinstance(date_range, tuple) and len(date_range) == 1:
            start_d = end_d = date_range[0]
        else:
            start_d = end_d = date_range

        fdf = closed_df.copy()
        fdf_dates = pd.to_datetime(fdf["entry_date"]).dt.date
        fdf = fdf[(fdf_dates >= start_d) & (fdf_dates <= end_d)]
        if line_filter:
            fdf = fdf[fdf["line"].isin(line_filter)]
        if category_filter:
            fdf = fdf[fdf["category"].isin(category_filter)]

        if fdf.empty:
            st.warning("No records match the selected filters.")
        else:
            worst_cat = fdf.groupby("category")["minutes"].sum().idxmax()
            k1, k2 = st.columns(2)
            with k1:
                kpi_card("Total Lost Minutes", f"{fdf['minutes'].sum():,.0f}", PALETTE["rose"], "#e67e22")
            with k2:
                kpi_card("Top Loss Category", worst_cat, PALETTE["plum"], "#3f51b5")

            # ---- Row 1: Line-wise | Category donut ----
            r1c1, r1c2 = st.columns(2)
            with r1c1:
                section_header("Line-wise Lost Minutes", PALETTE["sky"], "📶")
                chart_lines = all_lines + sorted(set(fdf["line"]) - set(all_lines))
                line_agg = fdf.groupby("line")["minutes"].sum().reindex(chart_lines).fillna(0).reset_index()
                fig = px.bar(line_agg, x="line", y="minutes", text_auto=".0f", color="line",
                             color_discrete_sequence=px.colors.qualitative.Set2)
                fig.update_traces(marker_line_width=0, textfont_size=12)
                fig.update_layout(showlegend=False, yaxis_title="Minutes", xaxis_title="",
                                   plot_bgcolor="white", paper_bgcolor="white",
                                   height=CHART_H, margin=CHART_MARGIN)
                st.plotly_chart(fig, use_container_width=True)

            with r1c2:
                section_header("Category-wise Lost Minutes", PALETTE["amber"], "🍩")
                total_minutes = fdf["minutes"].sum()
                cat_agg = fdf.groupby("category")["minutes"].sum().sort_values(ascending=False).reset_index()
                fig2 = go.Figure(data=[go.Pie(
                    labels=cat_agg["category"], values=cat_agg["minutes"], hole=0.5,
                    marker=dict(colors=CATEGORY_COLORS, line=dict(color="#ffffff", width=2)),
                    texttemplate="%{value:.0f} (%{percent})", textposition="outside", textfont_size=11,
                    hovertemplate="%{label}<br>%{value:.0f} min (%{percent})<extra></extra>",
                )])
                fig2.update_layout(
                    showlegend=True, legend=dict(orientation="h", y=-0.2, font=dict(size=10)),
                    paper_bgcolor="white", height=CHART_H, margin=CHART_MARGIN,
                    annotations=[dict(text=f"{total_minutes:.0f}<br>min", x=0.5, y=0.5,
                                       font_size=15, showarrow=False)],
                )
                st.plotly_chart(fig2, use_container_width=True)

            # ---- Row 2: Top 5 Loss Time Reasons | Pareto ----
            r2c1, r2c2 = st.columns(2)
            with r2c1:
                section_header("Top 5 Loss Time Reasons", PALETTE["plum"], "🏆")
                total_minutes_all = fdf["minutes"].sum()
                top5 = (
                    fdf.groupby("category")["minutes"].sum()
                    .sort_values(ascending=False).head(5).reset_index()
                )
                top5["pct"] = top5["minutes"] / total_minutes_all * 100
                top5["label"] = top5.apply(lambda r: f"{r['minutes']:.0f} ({r['pct']:.1f}%)", axis=1)
                top5_plot = top5.sort_values("minutes", ascending=False)  # largest first so it renders at the top
                fig_top5 = px.bar(
                    top5_plot, x="minutes", y="category", orientation="h",
                    text="label", color="category",
                    color_discrete_sequence=px.colors.qualitative.Set2,
                )
                fig_top5.update_traces(marker_line_width=0, textfont_size=12, width=0.55)
                fig_top5.update_layout(
                    showlegend=False, yaxis_title="", xaxis_title="Minutes",
                    plot_bgcolor="white", paper_bgcolor="white",
                    height=CHART_H, margin=CHART_MARGIN,
                )
                st.plotly_chart(fig_top5, use_container_width=True)


            with r2c2:
                section_header("Pareto Chart — Loss Time Categories", PALETTE["rose"], "📊")
                pareto = fdf.groupby("category")["minutes"].sum().sort_values(ascending=False).reset_index()
                pareto["cum_pct"] = pareto["minutes"].cumsum() / pareto["minutes"].sum() * 100
                fig3 = go.Figure()
                fig3.add_bar(x=pareto["category"], y=pareto["minutes"], name="Minutes Lost", width=0.5,
                              marker=dict(color=pareto["minutes"], colorscale="Tealgrn", line=dict(width=0)),
                              text=pareto["minutes"].round(0), textposition="outside", textfont_size=10)
                fig3.add_trace(go.Scatter(x=pareto["category"], y=pareto["cum_pct"], name="Cumulative %",
                                           yaxis="y2", mode="lines+markers",
                                           line=dict(color=PALETTE["rose"], width=2.5), marker=dict(size=6)))
                fig3.add_hline(y=80, line_dash="dot", line_color="gray", yref="y2")
                fig3.update_layout(
                    yaxis=dict(title="Minutes", tickfont_size=9),
                    yaxis2=dict(title="Cum %", overlaying="y", side="right", range=[0, 110], tickfont_size=9),
                    xaxis_tickangle=-35, xaxis_tickfont_size=9,
                    legend=dict(orientation="h", y=1.18, font=dict(size=10)),
                    plot_bgcolor="white", paper_bgcolor="white", height=CHART_H, margin=CHART_MARGIN,
                )
                st.plotly_chart(fig3, use_container_width=True)

# ----------------------------------------------------------------------------
# PRODUCTION DASHBOARD (everyone)
# ----------------------------------------------------------------------------
with tab_screen:
    closed_s = df_all[df_all["status"] == "closed"]
    _dates_s = sorted(set(pd.to_datetime(df_daily["entry_date"]).dt.date)) if not df_daily.empty else []
    if not _dates_s:
        st.info("No production data yet.")
    else:
        lt_map_s = line_type_map(active_unit)
        dm_s = df_daily.copy()
        dm_s["line_type"] = dm_s["line"].map(lt_map_s)
        exp_s = closed_s.groupby(["entry_date", "line"])["minutes"].sum().rename("explained").reset_index()
        mm_s = compute_metrics(dm_s.merge(exp_s, on=["entry_date", "line"], how="left"), cap_df)

        _default_s = max([x for x in _dates_s if x <= today_pkt()] or [_dates_s[-1]])
        dc, _sp, dlc = st.columns([1.2, 2.8, 1])
        with dc:
            sd = st.date_input("Date", value=_default_s, min_value=_dates_s[0], max_value=max(_dates_s[-1], today_pkt()),
                               format="DD-MM-YYYY", key="scr_date")
        d_day = dash_summary(mm_s, closed_s, sd.isoformat(), sd.isoformat(), all_lines)
        d_avg = dash_summary(mm_s, closed_s, sd.replace(day=1).isoformat(), sd.isoformat(), all_lines)
        ul = unit_label(active_unit)
        pct = lambda v: f"{v:.2f}%" if v is not None else "–"
        if d_day["has_data"] or d_avg["has_data"]:
            with dlc:
                st.markdown("<div style='height:1.65rem'></div>", unsafe_allow_html=True)
                _png_name = f"Screening_Report_{ul}_{sd.isoformat()}.png"
                _make_png = lambda: render_screening_png(ul, sd, d_day, d_avg)   # drawn only when the button is clicked
                try:
                    st.download_button("⬇️ Download PNG", _make_png, file_name=_png_name, mime="image/png", key="scr_png")
                except Exception:
                    st.download_button("⬇️ Download PNG", _make_png(), file_name=_png_name, mime="image/png", key="scr_png")

        st.markdown(f"<div style='font-family:{SCR_FONT};font-size:clamp(24px,4.2vw,40px);font-weight:700;color:{SCR_TITLE_BLUE};"
                    f"line-height:1.15;margin:4px 0 0 0;'>{ul} Screening Report {sd.strftime('%b-%Y')}</div>"
                    f"<div style='font-family:{SCR_FONT};font-size:14px;color:{SCR_BLUE};margin:10px 0 14px 18px;'>"
                    f"{sd.strftime('%A, %B')} {sd.day}, {sd.year}</div>"
                    f"<div style='display:flex;justify-content:space-around;margin:0 0 18px 0;'>"
                    + scr_kpi("Day Efficiency", pct(d_day["total_effi"]), SCR_BLUE, SCR_BLUE)
                    + scr_kpi("Average Efficiency", pct(d_avg["total_effi"]), SCR_BLUE, SCR_BLUE)
                    + scr_kpi("Tageted Efficiency", f"{TARGET_EFFICIENCY}%", SCR_GREEN, SCR_GREEN_TXT)
                    + "</div>", unsafe_allow_html=True)

        pl, pr = st.columns(2, gap="medium")
        for col, d_, ttl, clr, k in ((pl, d_day, f"{ul} Day Top Five Reasons", SCR_DAY_BAR, "day"),
                                     (pr, d_avg, f"{ul} Average Top Five Reasons", SCR_AVG_BAR, "avg")):
            with col:
                with st.container(border=True):
                    st.markdown(scr_panel_title(ttl), unsafe_allow_html=True)
                    if d_["has_data"]:
                        st.plotly_chart(fig_screening(d_, clr), use_container_width=True, key=f"scr_{k}")
                    else:
                        st.info("No complete production data for this period.")


with tab_prod:
    closed_p = df_all[df_all["status"] == "closed"]
    _all_dates = list(pd.to_datetime(closed_p["entry_date"]).dt.date) + list(pd.to_datetime(df_daily["entry_date"]).dt.date)
    if not _all_dates:
        st.info("No data yet.")
    else:
        lt_map_p = line_type_map(active_unit)
        dm = df_daily.copy()
        dm["line_type"] = dm["line"].map(lt_map_p)
        exp_all = closed_p.groupby(["entry_date", "line"])["minutes"].sum().rename("explained").reset_index()
        mm = compute_metrics(dm.merge(exp_all, on=["entry_date", "line"], how="left"), cap_df)

        st.markdown(
            f"<div style='background:linear-gradient(135deg,{DASH_BANNER[0]},{DASH_BANNER[1]});color:#fff;"
            "text-align:center;font-size:26px;font-weight:800;padding:12px 8px;border-radius:12px;"
            "margin-bottom:10px;'>Sewing lost minutes dashboard</div>",
            unsafe_allow_html=True,
        )
        _min_d, _max_d = min(_all_dates), max(max(_all_dates), today_pkt())
        _today = today_pkt()
        cL, cR = st.columns(2, gap="large")
        with cL:
            one_d = st.date_input("Date", value=_today, min_value=_min_d, max_value=_max_d,
                                  format="DD-MM-YYYY", key="prod_one_date")
        with cR:
            rng = st.date_input("Date range", value=(max(_today.replace(day=1), _min_d), _today), min_value=_min_d,
                                max_value=_max_d, format="DD-MM-YYYY", key="prod_range")
        if isinstance(rng, (tuple, list)) and len(rng) == 2:
            r_start, r_end = rng
        elif isinstance(rng, (tuple, list)) and len(rng) == 1:
            r_start = r_end = rng[0]
        else:
            r_start = r_end = rng

        d_left = dash_summary(mm, closed_p, one_d.isoformat(), one_d.isoformat(), all_lines)
        d_right = dash_summary(mm, closed_p, r_start.isoformat(), r_end.isoformat(), all_lines)
        left_label = f"Date: {one_d.strftime('%d-%b-%Y')}"
        right_label = f"Date range: {r_start.strftime('%d-%b-%Y')} to {r_end.strftime('%d-%b-%Y')}"

        _, png_col = st.columns([4, 1.6])
        _sig = (active_unit, one_d.isoformat(), r_start.isoformat(), r_end.isoformat(), len(df_daily),
                str(df_daily["updated_at"].max()) if not df_daily.empty else "",
                len(closed_p), int(closed_p["id"].max()) if not closed_p.empty else 0)
        _pf = st.session_state.get("dash_png")
        with png_col:
            if _pf and _pf[0] == _sig:
                st.download_button("⬇️ Download PNG", _pf[1], use_container_width=True,
                                   file_name=f"Sewing_lost_minutes_dashboard_{unit_label(active_unit)}_{one_d.isoformat()}.png",
                                   mime="image/png")
            elif st.button("🖼️ Prepare PNG", use_container_width=True, key="prep_png"):
                with st.spinner("Drawing the dashboard…"):
                    st.session_state["dash_png"] = (_sig, render_dashboard_png(
                        unit_label(active_unit), d_left, left_label, d_right, right_label))
                st.rerun()

        left_col, right_col = st.columns(2, gap="large")
        with left_col:
            render_dash_side(d_left, "left")
        with right_col:
            render_dash_side(d_right, "right")
