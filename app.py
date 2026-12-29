"""
Seakuda Production - production record & process tracking server.

Run:  python app.py          (then open http://<this-pc-ip>:8080 on any PC/tablet on the LAN)

Data lives in ./data :
  seakuda.db                         - the real database (SQLite). Do not edit by hand.
  Seakuda_Production_Records.xlsx    - auto-generated Excel record, rewritten after every change.
  backups/                           - one database backup per day (last 60 kept).
"""
import atexit
import base64
import contextlib
import datetime as dt
import io
import json
import math
import re
import csv
import os
import gzip
import itertools
import logging
import logging.handlers
import socket
import sqlite3
import subprocess
import sys
import queue
import threading
import time

from concurrent.futures import ThreadPoolExecutor
from flask import Flask, Response, g, has_request_context, jsonify, redirect, request, send_file, send_from_directory, session
from markupsafe import escape
from werkzeug.security import check_password_hash, generate_password_hash

import excel_export
import seed
from sides import SIDES

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
BACKUPS = os.path.join(DATA, "backups")
MODELS = os.path.join(DATA, "models")  # the 3D shapes
os.makedirs(BACKUPS, exist_ok=True)
FILES = os.path.join(DATA, "attachments")  # files attached to process steps: data/attachments/<unit id>/
os.makedirs(FILES, exist_ok=True)
MAX_FILE_MB = 50

CONFIG = {"port": 8080, "excel_path": os.path.join(DATA, "Seakuda_Production_Records.xlsx")}
_cfg_file = os.path.join(BASE, "config.json")
if os.path.exists(_cfg_file):
    with open(_cfg_file, encoding="utf-8") as f:
        CONFIG.update(json.load(f))

DB_PATH = os.path.join(DATA, "seakuda.db")
ERROR_LOG, HELPER_LOG = os.path.join(DATA, "error_log.txt"), os.path.join(DATA, "picture_program_log.txt")
AUTO_NAME = str(CONFIG.get("auto_name") or "PC")  # the name shown for what the program does by itself
EXCEL_PATH = CONFIG["excel_path"]
STEP_KINDS = ("check", "number", "passfail", "text")
STATES = ("active", "hold", "scrapped", "shipped")

app = Flask(__name__, static_folder=os.path.join(BASE, "static"), static_url_path="/static")


def _secret_key():
    """Random key that signs the login cookie; made once and kept in data/ (never on GitHub)."""
    path = os.path.join(DATA, "secret.key")
    if not os.path.exists(path):
        with open(path, "wb") as f:
            f.write(os.urandom(32))
    with open(path, "rb") as f:
        return f.read()


app.secret_key = _secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  PERMANENT_SESSION_LIFETIME=dt.timedelta(days=180),
                  MAX_CONTENT_LENGTH=260 * 1024 * 1024)  # one upload (several files) at most 260 MB


# ---------------------------------------------------------------- helpers
def now():
    # a change made on a phone while it had no connection is saved with the time it was really done
    if has_request_context() and getattr(g, "when", None):
        return g.when
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today():
    return dt.date.today().isoformat()


def connect():
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def _close(_exc):
    c = g.pop("db", None)
    if c is not None:
        c.close()


class ApiError(Exception):
    def __init__(self, msg, code=400, **extra):
        super().__init__(msg)
        self.msg, self.code, self.extra = msg, code, extra


@app.errorhandler(ApiError)
def _api_error(e):
    return jsonify({"error": e.msg, **e.extra}), e.code


def body():
    return request.get_json(silent=True) or {}


def need_worker(data):
    w = (data.get("worker") or "").strip()
    if not w:
        raise ApiError("Please select your name (top right) before saving.")
    return w


def rows(cur):
    return [dict(r) for r in cur]


def log(conn, worker, action, detail="", product="", serial="", batch=None):
    conn.execute(
        "INSERT INTO log(ts, worker, product, serial, action, detail, batch_id) VALUES (?,?,?,?,?,?,?)",
        (now(), worker, product, serial, action, detail, batch or log_batch(conn, action, detail, serial)),
    )


def log_batch(conn, action, detail, serial):
    """The batch an activity belongs to: the unit's, the set's or the batch itself. None for the inventory, workers, steps."""
    r = None
    if serial:
        r = conn.execute("SELECT batch_id FROM units WHERE serial=?", (serial,)).fetchone()
    elif action.startswith(("Set ", "Shipping set", "Discharge check", "Serial mismatch")):
        r = conn.execute("SELECT batch_id FROM ship_sets WHERE instr(?, set_no) ORDER BY length(set_no) DESC", (detail,)).fetchone()
    elif action.startswith("Batch "):
        r = conn.execute("SELECT id FROM batches WHERE instr(?, name) ORDER BY length(name) DESC", (detail,)).fetchone()
    return r[0] if r else None


# the activity lists: with the batch name; changing the batch view is no activity (older versions wrote it down)
LOG_SELECT = "SELECT log.*, b.name AS batch FROM log LEFT JOIN batches b ON b.id=log.batch_id WHERE action<>'Current batch changed'"


# ---------------------------------------------------------------- schema
SCHEMA = """
CREATE TABLE IF NOT EXISTS products(
  code TEXT PRIMARY KEY, name TEXT NOT NULL, sort INTEGER DEFAULT 0, in_set INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS workers(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS steps(
  id INTEGER PRIMARY KEY, product TEXT NOT NULL REFERENCES products(code),
  name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'check',
  unit TEXT DEFAULT '', min REAL, max REAL, instructions TEXT DEFAULT '',
  sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1,
  created_by TEXT DEFAULT '', created_at TEXT NOT NULL, parallel INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS units(
  id INTEGER PRIMARY KEY, product TEXT NOT NULL REFERENCES products(code),
  serial TEXT UNIQUE NOT NULL COLLATE NOCASE, model TEXT DEFAULT '', batch TEXT DEFAULT '',
  remark TEXT DEFAULT '', state TEXT DEFAULT 'active', ship_ref TEXT DEFAULT '',
  status TEXT DEFAULT 'New', done_count INTEGER DEFAULT 0, total_count INTEGER DEFAULT 0,
  next_step_id INTEGER, next_step TEXT DEFAULT '', next_steps TEXT DEFAULT '',
  created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT, updated_by TEXT,
  completed_at TEXT, shipped_at TEXT);
CREATE TABLE IF NOT EXISTS records(
  unit_id INTEGER NOT NULL REFERENCES units(id), step_id INTEGER NOT NULL REFERENCES steps(id),
  done INTEGER DEFAULT 1, value TEXT DEFAULT '', result TEXT, remark TEXT DEFAULT '',
  attempts INTEGER DEFAULT 1, done_by TEXT, done_at TEXT,
  PRIMARY KEY(unit_id, step_id));
CREATE TABLE IF NOT EXISTS offline_done(req_id TEXT PRIMARY KEY, at TEXT, answer TEXT);
CREATE TABLE IF NOT EXISTS burnin(
  unit_id INTEGER PRIMARY KEY REFERENCES units(id), added_by TEXT, added_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS log(
  id INTEGER PRIMARY KEY, ts TEXT, worker TEXT, product TEXT, serial TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS ship_sets(
  id INTEGER PRIMARY KEY, set_no TEXT UNIQUE NOT NULL, status TEXT DEFAULT 'Packing',
  remark TEXT DEFAULT '', ship_ref TEXT DEFAULT '', created_by TEXT, created_at TEXT NOT NULL,
  shipped_by TEXT, shipped_at TEXT);
CREATE TABLE IF NOT EXISTS set_files(
  id INTEGER PRIMARY KEY, set_id INTEGER NOT NULL, name TEXT NOT NULL, stored TEXT NOT NULL,
  size INTEGER, mime TEXT, uploaded_by TEXT, uploaded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fail_events(
  id INTEGER PRIMARY KEY, unit_id INTEGER NOT NULL, step_id INTEGER NOT NULL,
  value TEXT, remark TEXT, worker TEXT, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_fail_step ON fail_events(step_id, at);
CREATE TABLE IF NOT EXISTS attachments(
  id INTEGER PRIMARY KEY, unit_id INTEGER NOT NULL, step_id INTEGER NOT NULL,
  name TEXT NOT NULL, stored TEXT NOT NULL, size INTEGER, mime TEXT,
  uploaded_by TEXT, uploaded_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_att_unit ON attachments(unit_id, step_id);
CREATE TABLE IF NOT EXISTS unit_photos(
  id INTEGER PRIMARY KEY, unit_id INTEGER NOT NULL, side TEXT NOT NULL, stored TEXT NOT NULL, w INTEGER, h INTEGER,
  f REAL, pose TEXT, how TEXT DEFAULT '', ok INTEGER DEFAULT 0, uploaded_by TEXT, uploaded_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_unit_photos ON unit_photos(unit_id, side);
CREATE INDEX IF NOT EXISTS ix_units_product ON units(product, status);
CREATE INDEX IF NOT EXISTS ix_log_ts ON log(ts);
CREATE TABLE IF NOT EXISTS batches(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL COLLATE NOCASE, target_sets INTEGER,
  customer TEXT DEFAULT '', due TEXT DEFAULT '', remark TEXT DEFAULT '', status TEXT DEFAULT 'Open',
  created_by TEXT, created_at TEXT NOT NULL, closed_by TEXT, closed_at TEXT, targets TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS parts(
  id INTEGER PRIMARY KEY, part_no TEXT DEFAULT '' COLLATE NOCASE, name TEXT NOT NULL, category TEXT DEFAULT '',
  qty REAL DEFAULT 0, unit TEXT DEFAULT 'pcs', min_qty REAL, location TEXT DEFAULT '', description TEXT DEFAULT '',
  active INTEGER DEFAULT 1, created_by TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT);
DROP INDEX IF EXISTS ux_part_no; -- two parts may share a part number (the name must differ)
CREATE INDEX IF NOT EXISTS ix_part_no ON parts(part_no);
CREATE TABLE IF NOT EXISTS part_photos(
  id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL, name TEXT, stored TEXT NOT NULL, size INTEGER, mime TEXT,
  uploaded_by TEXT, uploaded_at TEXT, ref INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS part_moves(
  id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL, delta REAL NOT NULL, qty_after REAL NOT NULL, reason TEXT DEFAULT '',
  worker TEXT, at TEXT);
CREATE INDEX IF NOT EXISTS ix_part_moves ON part_moves(part_id, id);
CREATE TABLE IF NOT EXISTS bom(product TEXT NOT NULL, part_id INTEGER NOT NULL, qty REAL NOT NULL, PRIMARY KEY(product, part_id));
CREATE TABLE IF NOT EXISTS bom_groups(
  code TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE, active INTEGER DEFAULT 1, created_by TEXT, created_at TEXT);
"""


FIRST_PHOTO = "SELECT (SELECT id FROM part_photos WHERE part_id=? AND ref=0 ORDER BY COALESCE(pos, id) LIMIT 1)"  # the photo shown for a part


def init_db():
    c = connect()
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    # Columns added after the first version. They are all added first, before anything reads or writes
    # them, so an older backup can be restored and still starts.
    cols = lambda t: {r[1] for r in c.execute(f"PRAGMA table_info({t})")}
    ucols, refresh_all = cols("units"), False
    for col, ddl in (("fail_step", "TEXT DEFAULT ''"),  # name of the step a failed unit failed at
                     ("set_id", "INTEGER"),  # shipping set the unit is packed in
                     ("next_steps", "TEXT DEFAULT ''")):  # every step a unit is now at: ",13,16,"
        if col not in ucols:
            c.execute(f"ALTER TABLE units ADD COLUMN {col} {ddl}")
            refresh_all = refresh_all or col != "set_id"
    if "in_set" not in cols("products"):
        c.execute("ALTER TABLE products ADD COLUMN in_set INTEGER DEFAULT 1")
    if "parallel" not in cols("steps"):  # step runs at the same time as the one above
        c.execute("ALTER TABLE steps ADD COLUMN parallel INTEGER DEFAULT 0")
    if "batch_id" not in cols("log"):  # which batch an activity belongs to
        c.execute("ALTER TABLE log ADD COLUMN batch_id INTEGER")
    if "item_no" not in cols("products"):  # the product's own number (model / product number) in the inventory
        c.execute("ALTER TABLE products ADD COLUMN item_no TEXT DEFAULT ''")
    if "item_no" not in cols("bom_groups"):
        c.execute("ALTER TABLE bom_groups ADD COLUMN item_no TEXT DEFAULT ''")
    for col in ("size_len", "size_dia"):  # size for the measuring card: length and diameter / width in mm
        if col not in cols("parts"):
            c.execute(f"ALTER TABLE parts ADD COLUMN {col} REAL")
    if "bom_step" not in cols("products"):  # parts list: take the parts out of stock when this step is done (or never)
        c.execute("ALTER TABLE products ADD COLUMN bom_step INTEGER")
    if "unit_id" not in cols("part_moves"):  # a stock move made for one unit (parts taken for it, or given back)
        c.execute("ALTER TABLE part_moves ADD COLUMN unit_id INTEGER")
    if "ref" not in cols("part_photos"):  # 1 = a picture kept only to help Find by photo (not shown with the part)
        c.execute("ALTER TABLE part_photos ADD COLUMN ref INTEGER DEFAULT 0")
    if "pos" not in cols("part_photos"):  # an edited photo gets a new id but keeps its place (empty: the id is the place)
        c.execute("ALTER TABLE part_photos ADD COLUMN pos INTEGER")
    for col in ("other", "shape", "asked"):  # another unit seen in the photo; version of the 3D shape used; the side it was taken for
        if col not in cols("unit_photos"):
            c.execute(f"ALTER TABLE unit_photos ADD COLUMN {col} TEXT DEFAULT ''")
    if "targets" not in cols("batches"):  # units to make per product: {"UPS": 10}
        c.execute("ALTER TABLE batches ADD COLUMN targets TEXT DEFAULT ''")
    if "work_order" not in cols("units"):  # the work order number the unit is made for, chosen when it is registered
        c.execute("ALTER TABLE units ADD COLUMN work_order TEXT DEFAULT ''")
    set_cols = cols("ship_sets")
    for col in ("serial",  # the set's own serial no.
                "serial_ack", "serial_ack_by", "serial_ack_at",  # serial mismatch marked as checked
                "dis_soc", "dis_by", "dis_at", "dis_scanned"):  # battery discharged before shipping
        if col not in set_cols:
            c.execute(f"ALTER TABLE ship_sets ADD COLUMN {col} TEXT DEFAULT ''")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_set_serial ON ship_sets(serial) WHERE serial <> ''")
    if not c.execute("SELECT 1 FROM products").fetchone():
        seed.seed(c, now())
    # BUB = backup battery that sits inside the UPS: its own records only, not part of shipping sets
    c.execute("INSERT OR IGNORE INTO products(code, name, sort, in_set) VALUES('BUB', 'BUB', 4, 0)")
    if not get_setting(c, "charger2_added"):  # once: 2-Bay Charger, before only in the inventory
        c.execute("INSERT INTO settings(key, value) VALUES('charger2_added', '1')")
        if not c.execute("SELECT 1 FROM products WHERE name='2-Bay Charger'").fetchone():
            insert_product(c, "CHARGER2", "2-Bay Charger")
    if not c.execute("SELECT 1 FROM fail_events").fetchone():
        backfill_fail_events(c)
    migrate_batches(c)
    if not get_setting(c, "log_batches"):  # once: the batch of the older activities
        for r in c.execute("SELECT id, action, detail, serial FROM log WHERE batch_id IS NULL").fetchall():
            bid = log_batch(c, r["action"] or "", r["detail"] or "", r["serial"] or "")
            if bid:
                c.execute("UPDATE log SET batch_id=? WHERE id=?", (bid, r["id"]))
        c.execute("INSERT INTO settings(key, value) VALUES('log_batches', '1')")
    if not get_setting(c, "progress_counts_v2"):  # once: failed steps no longer count as done in "Steps 7/8"
        refresh_all = True
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('progress_counts_v2', ?)", (now(),))
    if refresh_all:  # fill in the new columns
        for r in c.execute("SELECT id FROM units").fetchall():
            refresh_unit(c, r["id"])
    if not get_setting(c, "ups_cycle_parallel"):  # once: UPS Burn In and Cycle Test are done together (asked 2026-12-15)
        ups = c.execute("SELECT id, name FROM steps WHERE product='UPS' AND active=1 ORDER BY sort, id").fetchall()
        for a, b in zip(ups, ups[1:]):
            if a["name"].strip().lower() == "burn in" and b["name"].strip().lower() == "cycle test":
                c.execute("UPDATE steps SET parallel=1 WHERE id=?", (b["id"],))
                log(c, "JJ", "Sequence: step edited", "Cycle Test runs at the same time as Burn In", "UPS")
                refresh_product(c, "UPS")
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('ups_cycle_parallel', ?)", (now(),))
    c.commit()
    c.close()


def migrate_batches(c):
    """Production batches: every unit and set belongs to one batch. The first time, everything that
    already exists becomes Batch 1."""
    for table in ("units", "ship_sets"):
        if "batch_id" not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
            c.execute(f"ALTER TABLE {table} ADD COLUMN batch_id INTEGER")
    c.execute("CREATE INDEX IF NOT EXISTS ix_units_batch ON units(batch_id)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_sets_batch ON ship_sets(batch_id)")
    if not c.execute("SELECT 1 FROM batches").fetchone():
        first = c.execute("SELECT MIN(t) FROM (SELECT MIN(created_at) t FROM units UNION ALL "
                          "SELECT MIN(created_at) FROM ship_sets)").fetchone()[0]
        c.execute("INSERT INTO batches(name, created_by, created_at) VALUES('Batch 1', 'System', ?)", (first or now(),))
    cur = current_batch(c)
    c.execute("UPDATE units SET batch_id=? WHERE batch_id IS NULL", (cur["id"],))
    c.execute("UPDATE ship_sets SET batch_id=? WHERE batch_id IS NULL", (cur["id"],))
    # the batch a unit was made in: it stays when the unit is moved, so both batches still know about it
    if "home_batch" not in [r[1] for r in c.execute("PRAGMA table_info(units)")]:
        c.execute("ALTER TABLE units ADD COLUMN home_batch INTEGER")
    c.execute("UPDATE units SET home_batch=batch_id WHERE home_batch IS NULL")
    c.execute("CREATE INDEX IF NOT EXISTS ix_units_home ON units(home_batch)")


def current_batch(c):
    """The batch new units and sets go into. Every device has its own: the page sends the batch chosen there as X-Batch.
    A device without a choice (or whose batch was closed) gets the last started one (Settings key current_batch)."""
    v = request.headers.get("X-Batch", "") if has_request_context() else ""
    if v.isdigit():
        b = c.execute("SELECT * FROM batches WHERE id=? AND status='Open'", (int(v),)).fetchone()
        if b:
            return b
    r = c.execute("SELECT value FROM settings WHERE key='current_batch'").fetchone()
    b = c.execute("SELECT * FROM batches WHERE id=?", (int(r[0]),)).fetchone() if r and str(r[0]).isdigit() else None
    if not b or b["status"] == "Closed":
        b = (c.execute("SELECT * FROM batches WHERE status='Open' ORDER BY id DESC").fetchone()
             or b or c.execute("SELECT * FROM batches ORDER BY id DESC").fetchone())
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('current_batch', ?)", (str(b["id"]),))
    return b


def view_batch_id(c):
    """The batch a list is filtered to: ?batch=<id>, or the current batch. ?batch=all = no filter."""
    v = request.args.get("batch", "")
    if v == "all":
        return None
    return int(v) if v.isdigit() else current_batch(c)["id"]


def get_batch(c, bid):
    b = c.execute("SELECT * FROM batches WHERE id=?", (bid,)).fetchone()
    if not b:
        raise ApiError("Batch not found.", 404)
    return b


# ---------------------------------------------------------------- unit status engine
def backfill_fail_events(c):
    """Every failure ever recorded (from the history log), for the Analysis page. Runs once."""
    steps = {}
    for s in c.execute("SELECT id, product, name FROM steps"):
        steps.setdefault(s["product"], []).append(s)
    for g in c.execute("SELECT * FROM log WHERE action IN ('Step FAIL', 'Step done', 'Retest') ORDER BY id").fetchall():
        if g["action"] != "Step FAIL" and "-> FAIL" not in (g["detail"] or ""):
            continue
        u = c.execute("SELECT id, product FROM units WHERE serial=?", (g["serial"],)).fetchone()
        if not u:
            continue
        cand = [s for s in steps.get(u["product"], []) if (g["detail"] or "").startswith(s["name"])]
        if not cand:
            continue
        st = max(cand, key=lambda s: len(s["name"]))  # longest matching step name
        rest = g["detail"][len(st["name"]):]
        remark = rest[rest.rfind("(") + 1:-1] if rest.endswith(")") else ""
        if g["action"] != "Step FAIL":  # "Name: 12.1 V -> FAIL (remark)": keep the measured value
            remark = remark or rest.split("->")[0].strip(": ")
        c.execute("INSERT INTO fail_events(unit_id, step_id, value, remark, worker, at) VALUES(?,?,?,?,?,?)",
                  (u["id"], st["id"], "", remark, g["worker"], g["ts"]))


_csv_result = {}


def csv_test_result(uid, stored):
    """PASS / FAIL of a test-result CSV (a 'Result' column: FAIL if any row failed), or None. Files never change: kept."""
    key = (uid, stored)
    if key not in _csv_result:
        res = None
        try:
            path = os.path.join(FILES, str(uid), stored)
            if os.path.getsize(path) < 20 * 1024 * 1024:
                with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
                    rd = csv.reader(fh)
                    head = [h.strip().lower() for h in next(rd, [])]
                    if "result" in head:
                        i = head.index("result")
                        seen = {(row[i].strip().upper() if len(row) > i else "") for row in rd}
                        res = "FAIL" if "FAIL" in seen else "PASS" if "PASS" in seen else None
        except Exception:
            res = None
        _csv_result[key] = res
    return _csv_result[key]


def checklist(conn, u):
    """Steps that belong to this unit, merged with what has been recorded."""
    steps = conn.execute("SELECT * FROM steps WHERE product=? ORDER BY sort, id", (u["product"],)).fetchall()
    recs = {r["step_id"]: r for r in conn.execute("SELECT * FROM records WHERE unit_id=?", (u["id"],))}
    files = {}
    for f in conn.execute("SELECT id, step_id, name, stored, size, mime, uploaded_by, uploaded_at FROM attachments WHERE unit_id=? ORDER BY id",
                          (u["id"],)):
        f = dict(f)
        stored = f.pop("stored")
        if f["name"].lower().endswith(".csv"):
            f["result"] = csv_test_result(u["id"], stored)
        files.setdefault(f["step_id"], []).append(f)
    items = []
    for s in steps:
        r = recs.get(s["id"])
        # A unit that is already completed is "frozen": steps added to the sequence later don't apply to it.
        applies = bool(s["active"]) and (not u["completed_at"] or s["created_at"] <= u["completed_at"])
        if not applies and not r:
            continue
        it = dict(s)
        it["step_id"] = s["id"]
        it["applies"] = applies
        it["done"] = bool(r and r["done"])
        for k in ("value", "result", "remark", "done_by", "done_at", "attempts"):
            it[k] = r[k] if r else None
        it["files"] = files.get(s["id"], [])
        items.append(it)
    return items


def refresh_unit(conn, unit_id):
    u = conn.execute("SELECT * FROM units WHERE id=?", (unit_id,)).fetchone()
    items = checklist(conn, u)
    req = [i for i in items if i["applies"]]
    done = sum(1 for i in req if i["done"] and i["result"] != "FAIL")  # a failed step still has to be done
    failed = any(i["done"] and i["result"] == "FAIL" for i in req)
    # steps marked "parallel" run at the same time as the step above: together they form one stage, and a
    # unit is at every step of its current stage that is not done yet
    stages = []
    for i in req:
        if i.get("parallel") and stages:
            stages[-1].append(i)
        else:
            stages.append([i])
    todo = next(([i for i in st if not i["done"]] for st in stages if any(not i["done"] for i in st)), [])
    nxt = todo[0] if todo else None
    fail_at = next((i["name"] for i in req if i["done"] and i["result"] == "FAIL"), "")
    complete = bool(req) and done == len(req) and not failed

    completed_at = u["completed_at"]
    if complete and not completed_at:
        completed_at = now()
    if not complete and completed_at:
        completed_at = None
        # recompute with the frozen-list lifted (newer steps now apply again)
        conn.execute("UPDATE units SET completed_at=NULL WHERE id=?", (unit_id,))
        return refresh_unit(conn, unit_id)

    if u["state"] == "scrapped":
        status = "Scrapped"
    elif u["state"] == "shipped":
        status = "Shipped"
    elif u["state"] == "hold":
        status = "On Hold"
    elif failed:
        status = "Failed"
    elif complete:
        status = "Completed"
    elif done == 0:
        status = "New"
    else:
        status = "In Progress"

    conn.execute(
        """UPDATE units SET status=?, done_count=?, total_count=?, next_step_id=?, next_step=?, next_steps=?,
           fail_step=?, completed_at=? WHERE id=?""",
        (status, done, len(req), nxt["step_id"] if nxt else None, " / ".join(i["name"] for i in todo),
         ("," + ",".join(str(i["step_id"]) for i in todo) + ",") if todo else "", fail_at, completed_at, unit_id),
    )


def refresh_product(conn, product):
    for r in conn.execute("SELECT id FROM units WHERE product=?", (product,)).fetchall():
        refresh_unit(conn, r["id"])


def evaluate(step, value):
    """Return (stored_value, result) for a submitted value. result: PASS / FAIL / None."""
    kind = step["kind"]
    value = "" if value is None else str(value).strip()
    if kind == "check":
        return "", None
    if kind == "passfail":
        v = value.upper()
        if v not in ("PASS", "FAIL"):
            raise ApiError("Choose PASS or FAIL.")
        return v, v
    if kind == "number":
        if value == "":
            raise ApiError(f"Enter the measured value for '{step['name']}'.")
        try:
            num = float(value)
        except ValueError:
            raise ApiError(f"'{value}' is not a number.")
        lo, hi = step["min"], step["max"]
        if lo is None and hi is None:
            return value, None
        ok = (lo is None or num >= lo) and (hi is None or num <= hi)
        return value, "PASS" if ok else "FAIL"
    if kind == "text":
        if value == "":
            raise ApiError(f"Enter a value for '{step['name']}'.")
        return value, None
    return value, None


# ---------------------------------------------------------------- excel background writer
class ExcelWriter(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.dirty_at = time.time()
        self.lock = threading.Lock()
        self.status = {"ok": None, "message": "Waiting for first export", "last_export": None}
        self.export_lock = threading.Lock()
        self.backup_error = None

    def mark(self):
        with self.lock:
            self.dirty_at = time.time()

    def export_now(self):
        with self.export_lock:
            self._export()

    def _export(self):
        with self.lock:
            self.dirty_at = None
        conn = connect()
        try:
            excel_export.build(conn, EXCEL_PATH, now())
            self.status = {"ok": True, "message": "Excel up to date", "last_export": now()}
        except PermissionError:
            self.mark()  # retry later
            self.status = {"ok": False, "last_export": self.status.get("last_export"),
                           "message": "Excel file is open on some PC - close it and it will update automatically."}
        except Exception as e:  # keep the app running whatever happens
            if self.status["ok"] is not False:
                app.logger.exception("Excel export")
            self.mark()
            self.status = {"ok": False, "message": f"Excel export error: {e}",
                           "last_export": self.status.get("last_export")}
        finally:
            conn.close()

    def backup(self):
        target = os.path.join(BACKUPS, f"seakuda_{today()}.db")
        if os.path.exists(target):
            return
        src, dst = connect(), sqlite3.connect(target)
        src.backup(dst)
        dst.close()
        src.close()
        old = sorted(f for f in os.listdir(BACKUPS) if f.endswith(".db"))
        for f in old[:-60]:
            os.remove(os.path.join(BACKUPS, f))

    def run(self):
        while True:
            time.sleep(2)
            try:
                self.backup()
                self.backup_error = None
            except Exception as e:
                if not self.backup_error:
                    app.logger.exception("daily database copy in data/backups")
                self.backup_error = f"Daily copy in data\\backups failed: {e}"
            with self.lock:
                due = self.dirty_at is not None and time.time() - self.dirty_at >= 1.5
            if due:
                self.export_now()
                if not self.status["ok"]:
                    time.sleep(8)


excel = ExcelWriter()


def default_backup_dir():
    """OneDrive (so a copy leaves this PC) when it is set up here, otherwise Documents."""
    for od in (os.environ.get("OneDrive"), os.environ.get("OneDriveConsumer"),
               os.path.join(os.path.expanduser("~"), "OneDrive")):
        if od and os.path.isdir(od):
            return os.path.join(od, "Seakuda Backup")
    return os.path.join(os.path.expanduser("~"), "Documents", "Seakuda Backup")


BACKUP_DIR = CONFIG.get("backup_dir") or default_backup_dir()
# more backup folders (config.json "backup_also"), e.g. in the company OneDrive
BACKUP_ALSO = [os.path.expandvars(f) for f in CONFIG.get("backup_also") or [] if f]
BACKUP_KEEP_DAYS = int(CONFIG.get("backup_keep_days", 30))


RESTORE_BAT = r"""@echo off
rem Puts the whole Seakuda website back from this backup, e.g. on a new laptop. It never writes over a website that is already there.
rem RESTORE.bat ["folder to put it in"] [nosetup]
setlocal
title Restore Seakuda Production
cd /d "%~dp0"
set "DEST=%~1"
if "%DEST%"=="" set "DEST=%USERPROFILE%\Desktop\Seakuda Production\seakuda"
if exist "%DEST%\app.py" goto there
if exist "%DEST%\data\seakuda.db" goto there
set "ZIP="
for /f "delims=" %%f in ('dir /b /on "daily\Seakuda_backup_*.zip"') do set "ZIP=%%f"
if "%ZIP%"=="" echo No backup file was found in the "daily" folder. & goto bad
echo Restoring %ZIP% to "%DEST%" ...
mkdir "%DEST%" 2>nul
"%SystemRoot%\System32\tar.exe" -xf "daily\%ZIP%" -C "%DEST%" || goto bad
if not exist "%DEST%\data\seakuda.db" goto bad
echo Copying photos, files and 3D models ...
robocopy "attachments" "%DEST%\data\attachments" /e /r:3 /w:5 /nfl /ndl /njh /njs /np >nul
if errorlevel 8 goto bad
robocopy "models" "%DEST%\data\models" /e /r:3 /w:5 /nfl /ndl /njh /njs /np >nul
if errorlevel 8 goto bad
echo All records and files are back.
if /i "%~2"=="nosetup" exit /b 0
cd /d "%DEST%"
python --version >nul 2>&1 || (echo Python is missing. Install it from python.org, tick "Add python.exe to PATH", then open "Start Seakuda.bat". & pause & exit /b 1)
echo Installing the components (this takes a while) ...
python -m pip install --user -r requirements-exact.txt || python -m pip install --user -r requirements.txt || (pause & exit /b 1)
python -m pip install --no-deps --target data\gpu onnxruntime-directml==1.24.4 || echo The graphics card part was not installed. The website works without it, only slower with photos.
start "" "Seakuda Keep Running.bat"
echo Done. Open http://localhost:8080 - then follow "HOW TO RESTORE.txt" for the internet address.
pause
exit /b 0
:there
echo There is already a Seakuda website in "%DEST%". Nothing was changed.
if /i not "%~2"=="nosetup" pause
exit /b 1
:bad
echo The restore did NOT finish.
if /i not "%~2"=="nosetup" pause
exit /b 1
"""

RESTORE_TXT = """HOW TO PUT THE WEBSITE BACK (e.g. on a new laptop)

1. Sign in to OneDrive and wait until this folder is there. Right-click it > "Always keep on this device".
2. Install Python {py} from python.org. Tick "Add python.exe to PATH".
3. Open RESTORE.bat in this folder. It puts back the newest backup: the website, all records, photos, files, 3D models and settings.
4. Check it: http://localhost:8080 (same company password as before).
5. The internet address:
   - install Tailscale and sign in with the same account as before
   - in the Tailscale admin page remove the old laptop, then rename the new one to the old name, so the address stays the same
   - run once: tailscale funnel --bg 8080
6. Start by itself: Task Scheduler > new task "Seakuda Production", at log on, start "Seakuda Keep Running.bat".

An older day: put only that zip from "daily" in place (move the newer ones away), then open RESTORE.bat.
The settings file (config.json, with the login of the production line database) is only in the company backup folder.
The program's change history is on GitHub.
"""


def exact_requirements():
    """requirements.txt with the versions installed here, so a new PC gets the same ones."""
    from importlib import metadata
    out = []
    with open(os.path.join(BASE, "requirements.txt"), encoding="utf-8") as f:
        for ln in f:
            m = re.match(r"([A-Za-z0-9_.-]+)(\[[^\]]*\])?", ln)
            if m:
                try:
                    out.append(f"{m[1]}{m[2] or ''}=={metadata.version(m[1]).split('+')[0]}")
                except metadata.PackageNotFoundError:
                    out.append(ln.split("#")[0].strip())
    return "\n".join(out) + "\n"


class OffsiteBackup(threading.Thread):
    """In every backup folder: a zip of the whole website (program, database, Excel file, settings) in <backup folder>/daily, one per day,
    made again within about an hour after a change (the last 30 days are kept), with RESTORE.bat to put it all back,
    and every attached file and 3D shape copied to <backup folder>/attachments and /models (nothing is deleted)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.folders = [BACKUP_DIR] + [f for f in BACKUP_ALSO if os.path.normcase(f) != os.path.normcase(BACKUP_DIR)]
        self.status = {"ok": None, "message": "Waiting for the first backup", "last": None, "folder": "\n".join(self.folders)}

    def zip_name(self, day, folder):
        return os.path.join(folder, "daily", f"Seakuda_backup_{day}.zip")

    def program_files(self):
        out = [os.path.join(BASE, f) for f in os.listdir(BASE) if f.endswith((".py", ".bat", ".ps1", ".md", ".txt", ".example.json")) or f == ".gitignore"]
        for root, _dirs, files in os.walk(os.path.join(BASE, "static")):
            out += [os.path.join(root, f) for f in files]
        return out

    def fresh(self, folder):
        """Today's backup is there, and nothing changed since (or it is less than an hour old)."""
        z = self.zip_name(today(), folder)
        if not (os.path.isfile(z) and os.path.isfile(os.path.join(folder, "RESTORE.bat")) and (os.path.isdir(os.path.join(folder, "models")) or not os.path.isdir(MODELS))):
            return False
        made = os.path.getmtime(z)
        return time.time() - made < 3600 or made >= max(os.path.getmtime(f) for f in [DB_PATH, DB_PATH + "-wal", _cfg_file, *self.program_files()] if os.path.exists(f))

    def run_backup(self, folder):
        import shutil, zipfile
        with self.lock:
            day = today()
            if folder != BACKUP_DIR and not os.path.isdir(os.path.dirname(folder)):  # e.g. OneDrive signed out: do not make a folder that goes nowhere
                raise OSError(f"{os.path.dirname(folder)} is not there")
            daily = os.path.join(folder, "daily")
            os.makedirs(daily, exist_ok=True)
            # 1. database (a consistent copy, safe while the app is running) + Excel file -> one zip
            tmp_db = os.path.join(DATA, "_backup_tmp.db")
            src, dst = connect(), sqlite3.connect(tmp_db)
            try:
                src.backup(dst)
            finally:
                dst.close(); src.close()
            part = self.zip_name(day, folder) + ".part"
            try:
                with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
                    z.write(tmp_db, "data/seakuda.db")
                    if os.path.isfile(EXCEL_PATH):
                        z.write(EXCEL_PATH, "data/" + os.path.basename(EXCEL_PATH))
                    for f in ("secret.key", "scan_log.txt"):
                        if os.path.isfile(os.path.join(DATA, f)):
                            z.write(os.path.join(DATA, f), "data/" + f)
                    for f in self.program_files():
                        z.write(f, os.path.relpath(f, BASE))
                    if folder != BACKUP_DIR and os.path.isfile(_cfg_file):  # it holds a password: only in the folder chosen in the settings
                        z.write(_cfg_file, "config.json")
                    z.writestr("requirements-exact.txt", exact_requirements())
                os.replace(part, self.zip_name(day, folder))
            finally:
                for f in (tmp_db, part):
                    if os.path.exists(f):
                        os.remove(f)
            for name, text in (("RESTORE.bat", RESTORE_BAT), ("HOW TO RESTORE.txt", RESTORE_TXT.format(py=".".join(map(str, sys.version_info[:2]))))):
                with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\r\n") as f:
                    f.write(text)
            # 2. attached files: copy what is new or changed (thumbnails and chart caches are rebuilt by the app)
            copied = 0
            dest_root = os.path.join(folder, "attachments")
            for root, _dirs, files in os.walk(FILES):
                for f in files:
                    if f.startswith(("thumb_", "mid_")) or f.endswith(".soc.json"):
                        continue
                    a = os.path.join(root, f)
                    b = os.path.join(dest_root, os.path.relpath(a, FILES))
                    if not os.path.isfile(b) or os.path.getsize(b) != os.path.getsize(a) or os.path.getmtime(b) < os.path.getmtime(a) - 2:
                        os.makedirs(os.path.dirname(b), exist_ok=True)
                        shutil.copy2(a, b)
                        copied += 1
            # 3. the 3D shapes of the products (not on GitHub): they cannot be made again without the videos and photos
            for root, dirs, files in os.walk(MODELS):
                dirs[:] = [x for x in dirs if x not in ("known", "__pycache__")]  # made again by the app
                for f in files:
                    a = os.path.join(root, f)
                    b = os.path.join(folder, "models", os.path.relpath(a, MODELS))
                    if not os.path.isfile(b) or os.path.getsize(b) != os.path.getsize(a) or os.path.getmtime(b) < os.path.getmtime(a) - 2:
                        os.makedirs(os.path.dirname(b), exist_ok=True)
                        shutil.copy2(a, b)
                        copied += 1
            # 4. keep only the newest daily zips
            zips = sorted(f for f in os.listdir(daily) if f.startswith("Seakuda_backup_") and f.endswith(".zip"))
            for f in zips[:-BACKUP_KEEP_DAYS]:
                os.remove(os.path.join(daily, f))
            return copied

    def backup_now(self, folders=None):
        """One folder that fails does not stop the others."""
        copied, bad = 0, []
        for f in folders or self.folders:
            try:
                copied += self.run_backup(f)
            except Exception as e:  # never stop the app because of a backup problem
                bad.append(f"{f}: {e}")
                if self.status["ok"] is not False:
                    app.logger.exception("backup to %s", f)
        self.status = {"ok": not bad, "last": self.status.get("last") if bad else now(), "folder": "\n".join(self.folders),
                       "message": "Backup failed: " + "; ".join(bad) if bad else f"Backed up ({copied} new file{'s' if copied != 1 else ''} copied)"}
        return self.status

    def run(self):
        time.sleep(20)
        while True:
            todo = [f for f in self.folders if not self.fresh(f)]
            if todo:
                self.backup_now(todo)
            elif self.status["ok"] is None:
                self.status = {"ok": True, "folder": "\n".join(self.folders), "message": "Backed up today",
                               "last": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(min(os.path.getmtime(self.zip_name(today(), f)) for f in self.folders)))}
            time.sleep(60 if self.status["ok"] is False else 600)


offsite = OffsiteBackup()


def changed():
    db().commit()
    excel.mark()


# ---------------------------------------------------------------- routes: static
# ---------------------------------------------------------------- company password
# One shared password protects the whole app (needed once it is reachable from the internet).
# Each device logs in once and stays logged in for 180 days. Changing the password logs everyone out.
OPEN_PATHS = {"/login", "/api/login", "/static/logo-full.png", "/static/favicon.png", "/static/i18n.js", "/sw.js"}
_fails = {}  # ip -> (count, first_fail_time): slows down password guessing


def get_setting(conn, key, default=None):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_password(conn, pw):
    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('password_hash', ?)", (generate_password_hash(pw),))
    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('password_version', ?)", (os.urandom(8).hex(),))


def client_ip():
    fwd = request.headers.get("X-Forwarded-For", "")
    return fwd.split(",")[0].strip() if fwd and request.remote_addr in ("127.0.0.1", "::1") else request.remote_addr


@app.before_request
def require_login():
    if request.path in OPEN_PATHS:
        return None
    version = get_setting(db(), "password_version")
    if version and session.get("auth") == version:
        return None
    if request.path.startswith("/api/") or request.path.startswith("/download/"):
        return jsonify({"error": "Please log in again.", "login": True}), 401
    if request.path.startswith("/static/") and not request.path.endswith((".html", ".js")):
        return None  # css / images are harmless
    return redirect("/login")


# ---- changes saved on a phone without connection, sent later (each has its own id: sent twice = done once)
@app.before_request
def offline_replay():
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    when = request.headers.get("X-Offline-At", "")
    if when:
        try:
            t = dt.datetime.strptime(when, "%Y-%m-%d %H:%M:%S")
            if dt.datetime.now() - dt.timedelta(days=7) <= t <= dt.datetime.now() + dt.timedelta(minutes=5):
                g.when = when
        except ValueError:
            pass
    rid = request.headers.get("X-Req-Id", "")[:64]
    if rid:
        r = db().execute("SELECT answer FROM offline_done WHERE req_id=?", (rid,)).fetchone()
        if r:  # already done (the first try arrived, only its answer was lost): the same answer again
            resp = Response(r["answer"] or "{}", mimetype="application/json")
            resp.headers["X-Dup"] = "1"
            return resp
        g.rid = rid
    return None


@app.after_request
def offline_remember(resp):
    rid = getattr(g, "rid", None)
    if rid and 200 <= resp.status_code < 300:
        try:
            body = resp.get_data(as_text=True) if resp.mimetype == "application/json" and not resp.direct_passthrough else "{}"
            c = connect()
            c.execute("INSERT OR IGNORE INTO offline_done(req_id, at, answer) VALUES(?,?,?)",
                      (rid, dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), body if len(body) < 400000 else "{}"))
            c.execute("DELETE FROM offline_done WHERE at < ?", ((dt.datetime.now() - dt.timedelta(days=30)).strftime("%Y-%m-%d"),))
            c.commit()
            c.close()
        except Exception:
            pass
    return resp


@app.get("/sw.js")
def service_worker():
    # the phone keeps a copy of the app, so it still opens when the connection drops
    resp = send_from_directory(app.static_folder, "sw.js", mimetype="application/javascript", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


# a closed batch is read-only: any change to its units, sets or their files is refused
LOCK_PATHS = [  # (path pattern, SQL that finds the batch of the thing being changed)
    (re.compile(r"^/api/units/(\d+)(/|$)"), "SELECT batch_id FROM units WHERE id=?"),
    (re.compile(r"^/api/files/(\d+)$"), "SELECT u.batch_id FROM attachments a JOIN units u ON u.id=a.unit_id WHERE a.id=?"),
    (re.compile(r"^/api/unitphotos/(\d+)(/|$)"), "SELECT u.batch_id FROM unit_photos p JOIN units u ON u.id=p.unit_id WHERE p.id=?"),
    (re.compile(r"^/api/sets/(\d+)(/|$)"), "SELECT batch_id FROM ship_sets WHERE id=?"),
    (re.compile(r"^/api/setfiles/(\d+)$"), "SELECT ss.batch_id FROM set_files f JOIN ship_sets ss ON ss.id=f.set_id WHERE f.id=?"),
]


@app.before_request
def closed_batch_lock():
    if request.method in ("GET", "HEAD", "OPTIONS") or request.path.endswith("/batch"):  # moving a unit out is allowed
        return None
    for pat, sql in LOCK_PATHS:
        m = pat.match(request.path)
        if m:
            c = db()
            r = c.execute(sql, (int(m.group(1)),)).fetchone()
            b = c.execute("SELECT name, status FROM batches WHERE id=?", (r[0],)).fetchone() if r and r[0] else None
            if b and b["status"] == "Closed":
                return jsonify({"error": f"This belongs to {b['name']}, which is closed. Closed batches are read-only - "
                                         "reopen it on the Batches page if something must be changed."}), 400
            return None
    return None


@app.get("/login")
def login_page():
    return send_from_directory(app.static_folder, "login.html")


@app.post("/api/login")
def api_login():
    ip, t = client_ip(), time.time()
    count, first = _fails.get(ip, (0, t))
    if t - first > 900:
        count, first = 0, t
    if count >= 8:
        raise ApiError("Too many wrong tries. Please wait 15 minutes.", 429)
    pw = str((request.get_json(silent=True) or {}).get("password", ""))
    c = db()
    h = get_setting(c, "password_hash")
    if not h or not check_password_hash(h, pw):
        _fails[ip] = (count + 1, first)
        time.sleep(0.6)
        raise ApiError("Wrong password.", 401)
    _fails.pop(ip, None)
    session.permanent = True
    session["auth"] = get_setting(c, "password_version")
    return jsonify({"ok": True})


@app.post("/api/logout")
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.post("/api/password")
def change_password():
    d = body()
    c = db()
    if not check_password_hash(get_setting(c, "password_hash", ""), str(d.get("current", ""))):
        raise ApiError("Current password is wrong.")
    new = str(d.get("new", ""))
    if len(new) < 6:
        raise ApiError("New password must be at least 6 characters.")
    set_password(c, new)
    log(c, d.get("worker", ""), "Company password changed")
    c.commit()
    session["auth"] = get_setting(c, "password_version")  # stay logged in on this device
    return jsonify({"ok": True})


def ensure_password(force=False):
    """First start (or --reset-password): ask for the company password in this console window."""
    import getpass
    c = connect()
    if get_setting(c, "password_hash") and not force:
        c.close()
        return
    print("=" * 60)
    print("  Set the COMPANY PASSWORD for Seakuda Production.")
    print("  Everyone needs it once on each phone / PC to open the app.")
    print("  (Typing is hidden. At least 6 characters.)")
    print("=" * 60)
    while True:
        a = getpass.getpass("  New password    : ")
        b = getpass.getpass("  Type it again   : ")
        if len(a) < 6:
            print("  Too short - use at least 6 characters.\n")
        elif a != b:
            print("  The two passwords are different - try again.\n")
        else:
            break
    set_password(c, a)
    c.commit()
    c.close()
    print("  Password saved.\n")


@app.get("/")
def index():
    # version tags on app.js / style.css so phones always load the newest code after an update
    with open(os.path.join(app.static_folder, "index.html"), encoding="utf-8") as f:
        html = f.read()
    for name in ("app.js", "style.css", "i18n.js", "vendor/jsQR.js", "favicon.png", "logo-full.png"):
        v = int(os.path.getmtime(os.path.join(app.static_folder, name)))
        html = html.replace(f'/static/{name}"', f'/static/{name}?v={v}"')
    r = app.response_class(html, mimetype="text/html")
    r.headers["Cache-Control"] = "no-cache"
    return r


@app.after_request
def no_stale_code(resp):
    p = request.path
    if p.startswith("/static/") and request.args.get("v") and resp.status_code in (200, 304):
        # a versioned file (?v=...) never changes - a new version gets a new address - so phones keep it
        # instead of asking the PC again on every page load
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif p == "/" or p == "/login" or p.endswith((".js", ".css", ".html")):
        # pages and code: browsers must check for a newer version every time (cheap "not modified" answer if unchanged)
        resp.headers["Cache-Control"] = "no-cache"
    return resp


GZIP_TYPES = {"application/json", "text/html", "text/css", "application/javascript", "text/javascript", "text/plain",
              "image/svg+xml"}
_gz_static = {}  # (path, etag) -> compressed bytes of a code file


@app.after_request
def compress(resp):
    """Text answers (data, pages, code) are sent gzip-compressed: 5-10 times smaller, which is what makes the
    difference on phones over the internet. Files and pictures are sent as they are."""
    try:
        if (request.method != "GET" or resp.status_code != 200 or resp.headers.get("Content-Encoding")
                or "gzip" not in request.headers.get("Accept-Encoding", "").lower() or resp.mimetype not in GZIP_TYPES):
            return resp
        static = request.path.startswith("/static/")
        if resp.direct_passthrough:  # a file sent from disk: only our own code files are compressed
            if not static:
                return resp
            resp.direct_passthrough = False
        data = resp.get_data()
        if len(data) < 1024:
            return resp
        etag = resp.get_etag()[0]
        key = (request.path, etag) if static and etag else None
        gz = _gz_static.get(key) if key else None
        if gz is None:
            gz = gzip.compress(data, 6)
            if key:
                _gz_static.clear() if len(_gz_static) > 50 else None
                _gz_static[key] = gz
        resp.set_data(gz)
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers.add("Vary", "Accept-Encoding")
        if etag:
            resp.set_etag(etag, weak=True)  # same file, compressed: a weak tag still allows "not modified" answers
    except Exception:
        pass  # never break an answer because of compression
    return resp


@app.get("/download/excel")
def download_excel():
    if not os.path.exists(EXCEL_PATH):
        excel.export_now()
    return send_file(EXCEL_PATH, as_attachment=True,
                     download_name=f"Seakuda_Production_Records_{today()}.xlsx")


# ---------------------------------------------------------------- routes: meta / workers
# ------------------------------------------------------------------ production line records (read only)
# The station programs (BS sorting, PC polarity, WD welding, BC assembly, FT functional, HP HiPot) keep their
# results in their own PostgreSQL database. This only READS it, to look up one serial number: what is inside it,
# what it is inside, and every station's result. Set it up in config.json:
#   "production_db": {"host": "192.168.100.2", "port": 5432, "dbname": "production_db", "user": "dash_ro", "password": "..."}
# ("sqlite": "<file>" instead points it at a test copy with the same tables.)
LINE_DEPTH = 6  # how deep "what is inside" is followed (a unit holds a board; the limit stops a loop)
LINE_KIND = {"product": "Product", "battery": "Battery", "part": "Part"}


_LINE_SLOTS = threading.BoundedSemaphore(3)  # never more than 3 lookups at once on the production line's server


class _LineDb:
    def __init__(self):
        if not _LINE_SLOTS.acquire(timeout=20):
            raise ApiError("The production line records are busy. Try again in a moment.", 503)
        self.c = None
        try:
            self._open()
        except BaseException:
            _LINE_SLOTS.release()
            raise

    def _open(self):
        cfg = CONFIG.get("production_db") or {}
        if not cfg:
            raise ApiError("Not set up yet: the address of the production line database is missing (production_db in config.json).", 503)
        if cfg.get("sqlite"):
            self.c, self.ph = sqlite3.connect(cfg["sqlite"]), "?"
            return
        try:
            import psycopg2
        except ImportError:
            raise ApiError("The PostgreSQL driver is not installed on the Seakuda PC (pip install psycopg2-binary).", 503)
        host = cfg.get("host", "192.168.100.2")
        try:
            self.c = psycopg2.connect(
                host=host, port=int(cfg.get("port", 5432)), dbname=cfg.get("dbname", "production_db"),
                user=cfg.get("user", "dash_ro"), password=cfg.get("password", ""), connect_timeout=5,
                options="-c default_transaction_read_only=on -c statement_timeout=15000 -c TimeZone=Asia/Kuala_Lumpur")
        except psycopg2.OperationalError as e:
            app.logger.warning("production line database: %s", e)
            raise ApiError(f"Cannot reach the production line database at {host}. Is the Seakuda PC on the production network?", 503)
        self.c.set_session(readonly=True, autocommit=True)  # it is never written to from here
        self.ph = "%s"

    def all(self, sql, args=()):
        cur = self.c.cursor()
        cur.execute(sql.replace("%s", self.ph), args or (() if self.ph == "?" else None))
        return cur.fetchall()

    def one(self, sql, args=()):
        r = self.all(sql, args)
        return r[0] if r else None

    def close(self):
        if self.c is None:
            return
        try:
            self.c.close()
        except Exception:
            pass
        self.c = None
        _LINE_SLOTS.release()


def _lt(v):
    """A time from the line database as 'YYYY-MM-DD HH:MM' (Malaysia time)."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v[:16].replace("T", " ")
    return v.strftime("%Y-%m-%d %H:%M")


def _ln(v):
    """A number (Decimal from PostgreSQL) as a float, None stays None."""
    return None if v is None else float(v)


def _larr(v):
    """A PostgreSQL array (or JSON text in a test copy) as a list of floats."""
    if v is None:
        return []
    if isinstance(v, str):
        v = json.loads(v)
    return [_ln(x) for x in v]


def _steps(n):
    return f"{n} step" if n == 1 else f"{n} steps"


def _line_results(L, item_id, serial, kind):
    """Every station result that belongs to one item."""
    out = []
    if kind == "battery":  # the battery's own stations: sorting, polarity, welding (keyed by its serial)
        for rid, who, when, vmax, vmin, vmean, rmean, volts in L.all(
                "SELECT b.id, e.name, b.produced_time, b.voltage_max, b.voltage_min, b.voltage_mean, b.resistance_mean, b.voltage "
                "FROM bs_result b LEFT JOIN employee e ON e.id = b.employee_id WHERE b.battery_id = %s ORDER BY b.produced_time", (serial,)):
            cells = len(_larr(volts))
            out.append({"station": "BS", "id": rid, "label": "Battery sorting", "pass": None, "when": _lt(when), "who": who or "",
                        "summary": (f"{cells} cells · voltage {_ln(vmin):g}–{_ln(vmax):g} V (mean {_ln(vmean):g}) · resistance mean {round(_ln(rmean) * 1000, 2):g} mΩ"
                                    if cells and vmin is not None else "Sorted (no per-cell values)"),
                        "detail": bool(cells)})
        for rid, who, when, force, size in L.all(
                "SELECT p.id, e.name, p.produced_time, p.force_pass, length(i.image_bytes) "
                "FROM pc_result p LEFT JOIN employee e ON e.id = p.employee_id LEFT JOIN pc_image i ON i.pc_result_id = p.id "
                "WHERE p.battery_id = %s ORDER BY p.produced_time", (serial,)):
            out.append({"station": "PC", "id": rid, "label": "Polarity check", "pass": True, "when": _lt(when), "who": who or "",
                        "summary": "Passed by hand (camera overruled)" if force else "Polarity correct", "detail": bool(size)})
        for rid, who, when, ok, welds, bad in L.all(
                "SELECT w.id, e.name, w.produced_time, w.pass, (SELECT count(*) FROM wd_detail d WHERE d.wd_result_id = w.id), "
                "(SELECT count(*) FROM wd_detail d WHERE d.wd_result_id = w.id AND d.result = 'NG') "
                "FROM wd_result w LEFT JOIN employee e ON e.id = w.employee_id WHERE w.battery_id = %s ORDER BY w.produced_time", (serial,)):
            out.append({"station": "WD", "id": rid, "label": "Welding", "pass": bool(ok), "when": _lt(when), "who": who or "",
                        "summary": f"{welds} welds" + (f" · {bad} NG" if bad else ""), "detail": bool(welds)})
    # functional test: a PCBA board on its own and an assembled unit (keyed by the item)
    if kind in ("product", "part"):
        for rid, who, when, ok, ttype, steps in L.all(
                "SELECT f.id, e.name, f.produced_time, f.pass, f.test_type, (SELECT count(*) FROM ft_detail d WHERE d.ft_result_id = f.id) "
                "FROM ft_result f LEFT JOIN employee e ON e.id = f.employee_id WHERE f.item_id = %s ORDER BY f.produced_time", (item_id,)):
            out.append({"station": "FT", "id": rid, "label": "Functional test" + (f" · {ttype}" if ttype and ttype.lower() != "functional" else ""), "pass": bool(ok),
                        "when": _lt(when), "who": who or "", "summary": _steps(steps), "detail": bool(steps)})
    if kind == "product":  # HiPot (keyed by the unit's serial)
        for rid, who, when, ok, steps in L.all(
                "SELECT h.id, e.name, h.produced_time, h.pass, (SELECT count(*) FROM hp_detail d WHERE d.hp_result_id = h.id) "
                "FROM hp_result h LEFT JOIN employee e ON e.id = h.employee_id WHERE h.product_serial = %s ORDER BY h.produced_time", (serial,)):
            out.append({"station": "HP", "id": rid, "label": "HiPot test", "pass": bool(ok), "when": _lt(when), "who": who or "",
                        "summary": _steps(steps), "detail": bool(steps)})
    return out


def _line_item(L, row, depth, seen, installed=None):
    item_id, serial, model_id, name, kind, wo, when, who = row
    node = {"id": item_id, "serial": serial, "model": model_id, "name": name or "", "kind": kind,
            "type": "Sub-product" if depth and kind == "product" else LINE_KIND.get(kind, kind),
            "work_order": wo or "", "registered": _lt(when), "registered_by": who or "",
            "installed": installed, "results": _line_results(L, item_id, serial, kind), "parts": []}
    seen.add(item_id)
    if depth < LINE_DEPTH:
        for r in L.all(
                "SELECT i.id, i.serial, i.model_id, m.name, m.kind, i.work_order_id, i.registered_at, re.name, c.installed_at, ie.name "
                "FROM composition c JOIN item i ON i.id = c.component_item_id JOIN model m ON m.id = i.model_id "
                "LEFT JOIN employee re ON re.id = i.registered_by LEFT JOIN employee ie ON ie.id = c.installed_by "
                "WHERE c.parent_item_id = %s AND c.removed_at IS NULL ORDER BY m.kind, i.serial", (item_id,)):
            if r[0] not in seen:
                node["parts"].append(_line_item(L, r[:8], depth + 1, seen, {"when": _lt(r[8]), "who": r[9] or ""}))
    return node


_LINE_ITEM_SQL = ("SELECT i.id, i.serial, i.model_id, m.name, m.kind, i.work_order_id, i.registered_at, e.name "
                  "FROM item i JOIN model m ON m.id = i.model_id LEFT JOIN employee e ON e.id = i.registered_by ")


@app.get("/api/line/trace")
def line_trace():
    q = (request.args.get("q") or "").strip()
    if not q:
        raise ApiError("Type or scan a serial number.")
    L = _LineDb()
    try:
        row = L.one(_LINE_ITEM_SQL + "WHERE i.serial = %s", (q,))
        if row:
            node = _line_item(L, row, 0, set())
            inside, cur, seen = [], row[0], {row[0]}
            for _ in range(LINE_DEPTH):  # what it is fitted in now, up to the finished unit
                p = L.one("SELECT i.serial, m.name, m.kind, c.installed_at FROM composition c JOIN item i ON i.id = c.parent_item_id "
                          "JOIN model m ON m.id = i.model_id WHERE c.component_item_id = %s AND c.removed_at IS NULL", (cur,))
                if not p:
                    break
                inside.append({"serial": p[0], "name": p[1] or "", "type": LINE_KIND.get(p[2], p[2]), "when": _lt(p[3])})
                cur = L.one("SELECT id FROM item WHERE serial = %s", (p[0],))[0]
                if cur in seen:
                    break
                seen.add(cur)
            removed = [{"serial": r[0], "name": r[1] or "", "removed": _lt(r[2])} for r in L.all(
                "SELECT i.serial, m.name, c.removed_at FROM composition c JOIN item i ON i.id = c.parent_item_id JOIN model m ON m.id = i.model_id "
                "WHERE c.component_item_id = %s AND c.removed_at IS NOT NULL ORDER BY c.removed_at", (row[0],))]
            return jsonify({"item": node, "inside": inside, "removed_from": removed, "routes": _line_routes(L)})
        wo = L.one("SELECT w.id, w.product_model_id, m.name, w.status, w.created_time FROM work_order w "
                   "LEFT JOIN model m ON m.id = w.product_model_id WHERE w.id = %s", (q,))
        if wo:
            items = L.all(_LINE_ITEM_SQL + "WHERE i.work_order_id = %s ORDER BY m.kind DESC, i.serial LIMIT 500", (q,))
            return jsonify({"work_order": {"id": wo[0], "model": wo[1] or "", "name": wo[2] or "", "status": wo[3] or "", "created": _lt(wo[4])},
                            "items": [{"serial": r[1], "model": r[2], "name": r[3] or "", "type": LINE_KIND.get(r[4], r[4]),
                                       "registered": _lt(r[6])} for r in items]})
        esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = [{"serial": r[0], "name": r[1] or "", "type": LINE_KIND.get(r[2], r[2])} for r in L.all(
            "SELECT i.serial, m.name, m.kind FROM item i JOIN model m ON m.id = i.model_id WHERE i.serial LIKE %s ESCAPE '\\' ORDER BY i.serial LIMIT 20",
            (f"%{esc}%",))]
        return jsonify({"matches": like})
    finally:
        L.close()


@app.get("/api/line/detail/<station>/<int:rid>")
def line_detail(station, rid):
    L = _LineDb()
    try:
        if station == "BS":
            r = L.one("SELECT voltage, resistance FROM bs_result WHERE id = %s", (rid,))
            v, o = (_larr(r[0]), _larr(r[1])) if r else ([], [])
            # resistance is stored in ohms (the AT526B reading); shown in milliohms
            return jsonify({"cells": [{"n": i + 1, "v": a, "r": round(o[i] * 1000, 3) if i < len(o) and o[i] is not None else None}
                                      for i, a in enumerate(v)]})
        if station == "WD":
            return jsonify({"welds": [{"n": r[0], "where": r[1] or "", "ok": r[2] != "NG", "result": r[2] or "", "ka": _ln(r[3]), "mohm": _ln(r[4])}
                                      for r in L.all("SELECT wd_num, welding_location, result, peak_current_ka, resistance_mo FROM wd_detail "
                                                     "WHERE wd_result_id = %s ORDER BY wd_num", (rid,))]})
        if station == "FT":
            return jsonify({"steps": [{"n": r[0], "item": r[1] or r[2] or "", "device": r[3] or "", "action": r[4] or "", "result": r[5] or "",
                                       "value": r[6] or "", "unit": r[7] or "", "low": r[8] or "", "high": r[9] or ""}
                                      for r in L.all("SELECT step, test_item, test_description, device, action, result, measurement_values, "
                                                     "measurement_units, lower_limits, upper_limits FROM ft_detail WHERE ft_result_id = %s ORDER BY step", (rid,))]})
        if station == "HP":
            return jsonify({"steps": [{"n": r[0], "kind": r[1], "set": _ln(r[2]), "high": _ln(r[3]), "time": _ln(r[4]), "measured": _ln(r[5]),
                                       "pass": None if r[6] is None else bool(r[6])}
                                      for r in L.all("SELECT step, test_kind, set_value, high_limit, test_time, measured_value, pass FROM hp_detail "
                                                     "WHERE hp_result_id = %s ORDER BY step", (rid,))]})
        if station == "PC":
            return jsonify({"image": f"/api/line/pcimage/{rid}"})
        raise ApiError("Unknown station.", 404)
    finally:
        L.close()


_LINE_TODAY = "(now() AT TIME ZONE 'Asia/Kuala_Lumpur')::date"
_line_cache = {}


def _line_cached(key, seconds, make):
    """The same figures for everyone for a few seconds: ten phones on the overview are one query, not ten."""
    hit = _line_cache.get(key)
    if hit and time.time() - hit[0] < seconds:
        return hit[1]
    val = make()
    _line_cache[key] = (time.time(), val)
    return val


def _line_overview():
    L = _LineDb()
    try:
        t = _LINE_TODAY
        today = L.one(
            f"SELECT (SELECT count(*) FROM item i JOIN model m ON m.id = i.model_id WHERE m.kind = 'product' AND i.registered_on = {t}), "
            f"(SELECT count(*) FROM bs_result WHERE produced_on = {t}), (SELECT count(*) FROM pc_result WHERE produced_on = {t}), "
            f"(SELECT count(*) FROM wd_result WHERE produced_on = {t}), (SELECT count(*) FROM ft_result WHERE produced_on = {t}), "
            f"(SELECT count(*) FROM hp_result WHERE produced_on = {t}), "
            f"(SELECT count(*) FROM wd_result WHERE produced_on = {t} AND NOT pass), (SELECT count(*) FROM ft_result WHERE produced_on = {t} AND NOT pass), "
            f"(SELECT count(*) FROM hp_result WHERE produced_on = {t} AND NOT pass), "
            f"(SELECT count(*) FROM item i JOIN model m ON m.id = i.model_id WHERE m.kind = 'product' AND i.registered_on >= {t} - 13 "
            f" AND NOT EXISTS (SELECT 1 FROM hp_result h WHERE h.product_serial = i.serial)), {t}")
        days = L.all(
            f"SELECT d::date, (SELECT count(*) FROM item i JOIN model m ON m.id = i.model_id WHERE m.kind = 'product' AND i.registered_on = d::date), "
            f"(SELECT count(*) FROM bs_result WHERE produced_on = d::date), (SELECT count(*) FROM pc_result WHERE produced_on = d::date), "
            f"(SELECT count(*) FROM wd_result WHERE produced_on = d::date), (SELECT count(*) FROM ft_result WHERE produced_on = d::date), "
            f"(SELECT count(*) FROM hp_result WHERE produced_on = d::date) "
            f"FROM generate_series({t} - 13, {t}, interval '1 day') d ORDER BY 1")
        recent = sorted(_line_rows(L, "SELECT x.id, x.serial AS root_serial FROM (SELECT i.id, i.serial FROM item i JOIN model m ON m.id = i.model_id "
                                      "WHERE m.kind = 'product' ORDER BY i.registered_at DESC LIMIT 8) x", (), depth=0),
                        key=lambda r: r["registered"], reverse=True)
        defects = L.all(
            "SELECT * FROM ("
            " SELECT 'WD' AS st, d.welding_time AS ts, r.battery_id AS serial, 'Weld ' || d.wd_num || ' ' || coalesce(d.welding_location, '') AS what, r.id AS run "
            " FROM wd_detail d JOIN wd_result r ON r.id = d.wd_result_id WHERE d.result = 'NG' "
            " UNION ALL SELECT 'FT', coalesce(d.tested_at, r.produced_time), i.serial, coalesce(d.test_item, d.test_description, 'step ' || d.step), r.id "
            " FROM ft_detail d JOIN ft_result r ON r.id = d.ft_result_id JOIN item i ON i.id = r.item_id WHERE d.result = 'FAIL' "
            " UNION ALL SELECT 'HP', r.produced_time, r.product_serial, d.test_kind || ' step ' || d.step, r.id "
            " FROM hp_detail d JOIN hp_result r ON r.id = d.hp_result_id WHERE d.pass = false"
            ") x ORDER BY ts DESC NULLS LAST LIMIT 200")
        return {
            "today": dict(zip(["products", "BS", "PC", "WD", "FT", "HP", "WD_ng", "FT_ng", "HP_ng", "no_hipot"], today[:10])),
            "date": str(today[10]),
            "days": [{"d": str(r[0]), "products": r[1], "BS": r[2], "PC": r[3], "WD": r[4], "FT": r[5], "HP": r[6]} for r in days],
            "recent": recent,
            "defects": _line_group_defects(L, defects),
            "routes": _line_routes(L),
            "work_orders": _line_work_orders(L),
        }
    finally:
        L.close()


def _line_group_defects(L, rows):
    """The same unit failing the same check again and again is one line with a count, not ten lines."""
    groups = {}
    for st, ts, serial, what, run in rows:
        g = groups.setdefault((st, serial), {"station": st, "serial": serial, "runs": set(), "when": _lt(ts), "what": []})
        g["runs"].add(run)
        w = (what or "").strip()
        if w and w not in g["what"]:
            g["what"].append(w)
    out = list(groups.values())[:10]
    names = dict(L.all("SELECT i.serial, m.name FROM item i JOIN model m ON m.id = i.model_id WHERE i.serial IN (" +
                       ",".join(["%s"] * len(out)) + ")", [g["serial"] for g in out])) if out else {}
    latest = {  # has it passed since? (the newest run at that station)
        "FT": "SELECT f.pass FROM ft_result f JOIN item i ON i.id = f.item_id WHERE i.serial = %s AND f.test_type <> 'PCBA' ORDER BY f.produced_time DESC, f.id DESC LIMIT 1",
        "HP": "SELECT pass FROM hp_result WHERE product_serial = %s ORDER BY produced_time DESC, id DESC LIMIT 1",
        "WD": "SELECT pass FROM wd_result WHERE battery_id = %s ORDER BY produced_time DESC, id DESC LIMIT 1"}
    for g in out:
        g["times"] = len(g.pop("runs"))
        r = L.one(latest[g["station"]], (g["serial"],))
        g["fixed"] = bool(r and r[0])
        g["name"] = names.get(g["serial"], "")
        g["what"] = ", ".join(g["what"][:3]) + (f" and {len(g['what']) - 3} more" if len(g["what"]) > 3 else "")
    return out


def _line_work_orders(L):
    # a trial work order ("Test_...") or one with nothing in it is tucked away by default, so workers see real ones
    return [{"id": r[0], "model": r[1] or "", "name": r[2] or "", "status": r[3] or "", "made": r[4], "items": r[5], "last": _lt(r[6]),
             "test": "test" in r[0].lower() or not r[5]}
            for r in L.all(
                "SELECT w.id, w.product_model_id, m.name, w.status, "
                "(SELECT count(*) FROM item i WHERE i.work_order_id = w.id AND i.model_id = w.product_model_id), "
                "(SELECT count(*) FROM item i WHERE i.work_order_id = w.id), "
                "(SELECT max(i.registered_at) FROM item i WHERE i.work_order_id = w.id) "
                "FROM work_order w LEFT JOIN model m ON m.id = w.product_model_id ORDER BY w.created_time DESC, w.id DESC")]


@app.get("/api/line/overview")
def line_overview():
    return jsonify(_line_cached("overview", 30, _line_overview))


@app.get("/api/line/workorders")
def line_work_orders():
    def make():
        L = _LineDb()
        try:
            return _line_work_orders(L)
        finally:
            L.close()
    return jsonify(_line_cached("work_orders", 30, make))


# Every serial a work order covers, with the latest run at each station (the same query as the station
# programs' own Work order page): the items it registered, then the parts fitted inside them.
_LINE_WO_ROOT = """SELECT i.id, i.serial AS root_serial FROM item i
    WHERE i.work_order_id = %s
      AND NOT EXISTS (SELECT 1 FROM composition c JOIN item p ON p.id = c.parent_item_id
                      WHERE c.component_item_id = i.id AND c.removed_at IS NULL AND p.work_order_id = i.work_order_id)"""
_LINE_ROWS_SQL = """
WITH RECURSIVE root AS ({root}), tree AS (
    SELECT r.id, r.root_serial, 0 AS depth FROM root r
    UNION ALL
    SELECT c.component_item_id, t.root_serial, t.depth + 1 FROM tree t
    JOIN composition c ON c.parent_item_id = t.id AND c.removed_at IS NULL WHERE t.depth < {depth}
)
SELECT i.serial, i.model_id, m.name, m.kind, t.depth, i.registered_at, par.serial,
       (SELECT count(*) FROM composition c2 WHERE c2.parent_item_id = i.id AND c2.removed_at IS NULL),
       bs.produced_time, bs.runs, bs.voltage_mean,
       pc.produced_time, pc.runs, pc.force_pass,
       wd.produced_time, wd.runs, wd.pass, wd.welds,
       ft.produced_time, ft.runs, ft.pass, ft.steps, ft.failed,
       pb.produced_time, pb.runs, pb.pass, pb.steps, pb.failed,
       hp.produced_time, hp.runs, hp.pass
FROM tree t JOIN item i ON i.id = t.id JOIN model m ON m.id = i.model_id
LEFT JOIN LATERAL (SELECT p.serial FROM composition c JOIN item p ON p.id = c.parent_item_id
                   WHERE c.component_item_id = i.id AND c.removed_at IS NULL LIMIT 1) par ON TRUE
LEFT JOIN LATERAL (SELECT b.produced_time, b.voltage_mean, (SELECT count(*) FROM bs_result x WHERE x.battery_id = i.serial) AS runs
                   FROM bs_result b WHERE b.battery_id = i.serial ORDER BY b.produced_time DESC, b.id DESC LIMIT 1) bs ON TRUE
LEFT JOIN LATERAL (SELECT p.produced_time, p.force_pass, (SELECT count(*) FROM pc_result x WHERE x.battery_id = i.serial) AS runs
                   FROM pc_result p WHERE p.battery_id = i.serial ORDER BY p.produced_time DESC, p.id DESC LIMIT 1) pc ON TRUE
LEFT JOIN LATERAL (SELECT w.produced_time, w.pass, (SELECT count(*) FROM wd_detail d WHERE d.wd_result_id = w.id) AS welds,
                          (SELECT count(*) FROM wd_result x WHERE x.battery_id = i.serial) AS runs
                   FROM wd_result w WHERE w.battery_id = i.serial ORDER BY w.produced_time DESC, w.id DESC LIMIT 1) wd ON TRUE
LEFT JOIN LATERAL (SELECT f.produced_time, f.pass, (SELECT count(*) FROM ft_detail d WHERE d.ft_result_id = f.id) AS steps,
                          (SELECT count(*) FROM ft_detail d WHERE d.ft_result_id = f.id AND d.result = 'FAIL') AS failed,
                          (SELECT count(*) FROM ft_result x WHERE x.item_id = i.id AND x.test_type <> 'PCBA') AS runs
                   FROM ft_result f WHERE f.item_id = i.id AND f.test_type <> 'PCBA' ORDER BY f.produced_time DESC, f.id DESC LIMIT 1) ft ON TRUE
LEFT JOIN LATERAL (SELECT f.produced_time, f.pass, (SELECT count(*) FROM ft_detail d WHERE d.ft_result_id = f.id) AS steps,
                          (SELECT count(*) FROM ft_detail d WHERE d.ft_result_id = f.id AND d.result = 'FAIL') AS failed,
                          (SELECT count(*) FROM ft_result x WHERE x.item_id = i.id AND x.test_type = 'PCBA') AS runs
                   FROM ft_result f WHERE f.item_id = i.id AND f.test_type = 'PCBA' ORDER BY f.produced_time DESC, f.id DESC LIMIT 1) pb ON TRUE
LEFT JOIN LATERAL (SELECT h.produced_time, h.pass, (SELECT count(*) FROM hp_result x WHERE x.product_serial = i.serial) AS runs
                   FROM hp_result h WHERE h.product_serial = i.serial ORDER BY h.produced_time DESC, h.id DESC LIMIT 1) hp ON TRUE
ORDER BY t.root_serial, t.depth, i.serial
"""


def _line_rows(L, root, args, depth=6):
    """Items (from `root`, then the parts inside them) with the latest result at each station."""
    rows = L.all(_LINE_ROWS_SQL.format(root=root, depth=int(depth)), args)
    def st(when, runs, ok, note):
        return None if when is None else {"when": _lt(when), "runs": runs or 0, "pass": ok, "note": note}
    out = []
    for r in rows:
        (serial, model, name, kind, depth, reg, parent, inside, bs_t, bs_n, bs_v, pc_t, pc_n, pc_f, wd_t, wd_n, wd_p, wd_w,
         ft_t, ft_n, ft_p, ft_s, ft_f, pb_t, pb_n, pb_p, pb_s, pb_f, hp_t, hp_n, hp_p) = r
        out.append({
            "serial": serial, "model": model, "name": name or "", "kind": kind, "type": "Sub-product" if depth and kind == "product" else LINE_KIND.get(kind, kind),
            "depth": depth, "registered": _lt(reg), "in": parent or "",
            "st": {
                "BS": st(bs_t, bs_n, None, f"mean {_ln(bs_v):g} V" if bs_v is not None else ""),
                "PC": st(pc_t, pc_n, True, "passed by hand" if pc_f else ""),
                "WD": st(wd_t, wd_n, bool(wd_p), f"{wd_w} welds"),
                "BC": {"when": _lt(reg), "runs": 1, "pass": True, "note": f"{inside} parts"} if kind == "product" and inside else None,
                "FT": st(ft_t, ft_n, bool(ft_p), f"{ft_s} steps" + (f", {ft_f} failed" if ft_f else "")),
                "PCBA": st(pb_t, pb_n, bool(pb_p), f"{pb_s} steps" + (f", {pb_f} failed" if pb_f else "")),
                "HP": st(hp_t, hp_n, bool(hp_p), ""),
            }})
    return out


def _line_routes(L):
    """Which stations each model goes through, read from what the line has actually recorded for it. The plain
    "next step" sentence follows this, so a battery is never told to wait for HiPot (only the UPS gets HiPot)."""
    def make():
        got = {}
        for m, st in L.all(
                "SELECT DISTINCT i.model_id, 'BS' FROM bs_result b JOIN item i ON i.serial = b.battery_id "
                "UNION SELECT DISTINCT i.model_id, 'PC' FROM pc_result b JOIN item i ON i.serial = b.battery_id "
                "UNION SELECT DISTINCT i.model_id, 'WD' FROM wd_result b JOIN item i ON i.serial = b.battery_id "
                "UNION SELECT DISTINCT i.model_id, CASE WHEN f.test_type = 'PCBA' THEN 'PCBA' ELSE 'FT' END FROM ft_result f JOIN item i ON i.id = f.item_id "
                "UNION SELECT DISTINCT i.model_id, 'HP' FROM hp_result h JOIN item i ON i.serial = h.product_serial"):
            got.setdefault(m, set()).add(st)
        order = ["BS", "PC", "WD", "PCBA", "FT", "HP"]
        return {m: [k for k in order if k in v] for m, v in got.items()}
    return _line_cached("routes", 600, make)


@app.get("/api/line/workorder/<path:wo>")
def line_work_order(wo):
    L = _LineDb()
    try:
        head = L.one("SELECT w.id, w.product_model_id, m.name, w.status, w.created_time FROM work_order w "
                     "LEFT JOIN model m ON m.id = w.product_model_id WHERE w.id = %s", (wo,))
        if not head:
            raise ApiError("Work order not found.", 404)
        rows = _line_rows(L, _LINE_WO_ROOT, (wo,))
        routes = _line_routes(L)
    finally:
        L.close()

    return jsonify({"work_order": {"id": head[0], "model": head[1] or "", "name": head[2] or "", "status": head[3] or "", "created": _lt(head[4])},
                    "rows": rows, "routes": routes})


# FT result export: one CSV per test run, the same columns and file names as the station programs' own export
_FT_COLS = ("Step", "Tested At", "Device", "Action", "Command", "Step Result", "Measurement Items", "Measurement Values",
            "Measurement Units", "Lower Limits", "Upper Limits", "Test Item", "Test Description", "Info")


def _ft_filter():
    a = request.args
    def d(k):
        v = (a.get(k) or "").strip()
        if v and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ApiError("Dates must look like 2026-12-31.")
        return v or None
    f = {"start": d("start"), "end": d("end"), "wo": a.get("wo") or None, "model": a.get("model") or None, "type": a.get("type") or None}
    if f["start"] and f["end"] and f["end"] < f["start"]:
        raise ApiError("The end date is before the start date.")
    where = ("WHERE (%s::date IS NULL OR f.produced_on >= %s::date) AND (%s::date IS NULL OR f.produced_on <= %s::date) "
             "AND (%s::text IS NULL OR i.work_order_id = %s::text) AND (%s::text IS NULL OR i.model_id = %s::text) "
             "AND (%s::text IS NULL OR f.test_type = %s::text)")
    args = (f["start"], f["start"], f["end"], f["end"], f["wo"], f["wo"], f["model"], f["model"], f["type"], f["type"])
    return f, where, args


@app.get("/api/line/ft/options")
def line_ft_options():
    wo, model = request.args.get("wo") or None, request.args.get("model") or None
    L = _LineDb()
    try:
        wos = [{"id": r[0], "name": r[1] or ""} for r in L.all(
            "SELECT w.id, m.name FROM work_order w LEFT JOIN model m ON m.id = w.product_model_id ORDER BY w.created_time DESC, w.id DESC")]
        models = [{"id": r[0], "name": r[1] or "", "kind": r[2]} for r in L.all(
            "SELECT DISTINCT m.id, m.name, m.kind FROM ft_result f JOIN item i ON i.id = f.item_id JOIN model m ON m.id = i.model_id "
            "WHERE (%s::text IS NULL OR i.work_order_id = %s::text) ORDER BY m.id", (wo, wo))]
        types = [r[0] for r in L.all(
            "SELECT DISTINCT f.test_type FROM ft_result f JOIN item i ON i.id = f.item_id WHERE f.test_type IS NOT NULL "
            "AND (%s::text IS NULL OR i.work_order_id = %s::text) AND (%s::text IS NULL OR i.model_id = %s::text) ORDER BY 1",
            (wo, wo, model, model))]
        f, where, args = _ft_filter()
        n = L.one("SELECT count(*), coalesce(sum(CASE WHEN f.pass THEN 1 ELSE 0 END), 0), min(f.produced_on), max(f.produced_on) "
                  "FROM ft_result f JOIN item i ON i.id = f.item_id " + where, args)
    finally:
        L.close()
    return jsonify({"work_orders": wos, "models": models, "types": types,
                    "runs": n[0], "passed": int(n[1]), "first": str(n[2] or ""), "last": str(n[3] or "")})


@app.get("/api/line/ft/export")
def line_ft_export():
    import io
    import zipfile
    f, where, args = _ft_filter()
    L = _LineDb()
    try:
        runs = L.all("SELECT f.id, i.serial, f.produced_time FROM ft_result f JOIN item i ON i.id = f.item_id " + where +
                     " ORDER BY i.serial, f.produced_time LIMIT 5001", args)
        if not runs:
            raise ApiError("No FT result matches the chosen filters.")
        if len(runs) > 5000:
            raise ApiError("More than 5000 test runs match. Choose a work order, product or dates to make it smaller.")
        ids = [r[0] for r in runs]
        steps = {}
        for k in range(0, len(ids), 500):
            chunk = ids[k:k + 500]
            for r in L.all("SELECT ft_result_id, step, tested_at, device, action, command, result, measurement_items, measurement_values, "
                           "measurement_units, lower_limits, upper_limits, test_item, test_description, info FROM ft_detail "
                           "WHERE ft_result_id IN (" + ",".join(["%s"] * len(chunk)) + ") ORDER BY ft_result_id, step", chunk):
                steps.setdefault(r[0], []).append(r[1:])
    finally:
        L.close()
    buf, used = io.BytesIO(), set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rid, serial, when in runs:
            name = re.sub(r'[\\/:*?"<>|]', "_", str(serial)) + "_" + (when.strftime("%Y-%m-%d_%H%M%S") if hasattr(when, "strftime") else "unknown")
            while name in used:
                name += "_"
            used.add(name)
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow(_FT_COLS)
            for s in steps.get(rid, []):
                w.writerow([s[0], s[1].strftime("%Y-%m-%d %H:%M:%S") if hasattr(s[1], "strftime") else (s[1] or "")] +
                           ["" if v is None else str(v) for v in s[2:]])
            z.writestr(name + ".csv", "﻿" + out.getvalue())
    label = "_".join(x for x in (f["wo"], f["model"], f["type"]) if x) or "all"
    fn = f"FT_results_{re.sub(r'[^A-Za-z0-9_-]', '_', label)}_{dt.datetime.now():%Y-%m-%d_%H%M}.zip"
    return Response(buf.getvalue(), mimetype="application/zip", headers={"Content-Disposition": f'attachment; filename="{fn}"'})


@app.get("/api/line/pcimage/<int:rid>")
def line_pc_image(rid):
    L = _LineDb()
    try:
        r = L.one("SELECT image_bytes FROM pc_image WHERE pc_result_id = %s", (rid,))
    finally:
        L.close()
    if not r or not r[0]:
        raise ApiError("No picture.", 404)
    b = bytes(r[0])
    mime = "image/png" if b[:4] == b"\x89PNG" else "image/bmp" if b[:2] == b"BM" else "image/jpeg"
    return Response(b, mimetype=mime, headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/meta")
def meta():
    c = db()
    return jsonify({
        "products": rows(c.execute("SELECT * FROM products ORDER BY sort")),
        "workers": rows(c.execute("SELECT * FROM workers ORDER BY active DESC, name")),
        "excel": excel.status,
        "excel_path": EXCEL_PATH,
        "backup": {**offsite.status, "local_error": excel.backup_error},
        "batches": batch_list(c),
        "current_batch": current_batch(c)["id"],
        "parts_low": c.execute("SELECT COUNT(*) FROM parts WHERE active=1 AND min_qty IS NOT NULL AND qty<=min_qty").fetchone()[0],
        "server_time": now(),
    })


@app.post("/api/workers")
def add_worker():
    d = body()
    name = (d.get("name") or "").strip()
    if not name:
        raise ApiError("Name is required.")
    c = db()
    if c.execute("SELECT 1 FROM workers WHERE name=?", (name,)).fetchone():
        c.execute("UPDATE workers SET active=1 WHERE name=?", (name,))
    else:
        c.execute("INSERT INTO workers(name) VALUES (?)", (name,))
    log(c, d.get("worker") or name, "Worker added", name)
    changed()
    return jsonify({"ok": True})


@app.patch("/api/workers/<int:wid>")
def edit_worker(wid):
    d = body()
    c = db()
    c.execute("UPDATE workers SET active=? WHERE id=?", (1 if d.get("active") else 0, wid))
    changed()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- 3D view of a product
# The model files live with the production data (data/models/<PRODUCT>.bin.gz), never on GitHub, and need a login like
# everything else. Only the shape for the outside photos of a unit (photo3d.py); a product without a file has no outside photos.
def model3d_path(code):
    p = os.path.join(DATA, "models", f"{code}.bin.gz")
    return p if re.fullmatch(r"[A-Za-z0-9_-]+", code) and os.path.exists(p) else None


_plain = {}


@app.get("/api/model3d/<code>")
def model_3d(code):
    p = model3d_path(code)
    if not p:
        return jsonify({"error": "No 3D shape for this product."}), 404
    if request.args.get("plain"):  # the shape alone: the photos of the unit cover its drawn stickers anyway
        key = (p, os.path.getmtime(p))
        if key not in _plain:
            with gzip.open(p) as f:
                b = f.read()
            n = int.from_bytes(b[:4], "little")
            m = json.loads(b[4:4 + n])
            _plain[key] = gzip.compress(b[:((4 + n + 3) & ~3) + m["vbytes"] + m["ibytes"]], 9)
        resp = Response(_plain[key], mimetype="application/octet-stream")
    else:
        resp = send_file(p, mimetype="application/octet-stream", conditional=False)
    resp.headers["Content-Encoding"] = "gzip"  # stored compressed
    resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"  # ?v= changes with the file
    return resp


# ---------------------------------------------------------------- routes: summary
@app.get("/api/summary")
def summary():
    c = db()
    t = today()
    bid = view_batch_id(c)
    ub, ua = ("AND batch_id=?", (bid,)) if bid else ("", ())  # units filter
    rb = "AND unit_id IN (SELECT id FROM units WHERE batch_id=?)" if bid else ""  # records filter
    out = []
    tb = c.execute("SELECT targets FROM batches WHERE id=?", (bid,)).fetchone() if bid else None
    targets = json.loads(tb["targets"]) if tb and tb["targets"] else {}
    for p in c.execute("SELECT * FROM products ORDER BY sort").fetchall():
        code = p["code"]
        counts = {r["status"]: r["n"] for r in
                  c.execute(f"SELECT status, COUNT(*) n FROM units WHERE product=? {ub} GROUP BY status", (code, *ua))}
        steps = []
        for s in c.execute("SELECT * FROM steps WHERE product=? AND active=1 ORDER BY sort, id", (code,)):
            waiting = c.execute(
                f"SELECT COUNT(*) FROM units WHERE next_steps LIKE ? AND state='active' AND status!='Failed' {ub}",
                (f"%,{s['id']},%", *ua)).fetchone()[0]
            done_today = c.execute(f"SELECT COUNT(*) FROM records WHERE step_id=? AND done_at LIKE ? {rb}",
                                   (s["id"], t + "%", *ua)).fetchone()[0]
            fails = c.execute(f"SELECT COUNT(*) FROM records WHERE step_id=? AND result='FAIL' {rb}",
                              (s["id"], *ua)).fetchone()[0]
            steps.append({"id": s["id"], "name": s["name"], "waiting": waiting, "parallel": s["parallel"],
                          "done_today": done_today, "fails": fails})
        # steps that run at the same time: each unit is counted once - on a step when only that one is left,
        # or (under the last step) in a note when two or more of them are still not done
        groups = []
        for st in steps:
            if st["parallel"] and groups:
                groups[-1].append(st)
            else:
                groups.append([st])
        for gr in (g for g in groups if len(g) > 1):
            cond = " OR ".join(["next_steps LIKE ?"] * len(gr))
            par_units = c.execute(
                f"SELECT id, next_steps FROM units WHERE product=? AND state='active' AND status!='Failed' AND ({cond}) {ub} ORDER BY serial",
                (code, *[f"%,{x['id']},%" for x in gr], *ua)).fetchall()
            left = [(r["id"], [x["id"] for x in gr if f",{x['id']}," in r["next_steps"]]) for r in par_units]
            for x in gr:
                x["only_ids"] = [uid for uid, ls in left if ls == [x["id"]]]
                x["waiting"] = len(x["only_ids"])
            gr[-1]["none_done"] = {"names": " / ".join(x["name"] for x in gr), "both": len(gr) == 2,
                                   "ids": [uid for uid, ls in left if len(ls) > 1]}
        # first-pass yield: completed units whose every record needed only 1 attempt
        fp = c.execute(f"""SELECT COUNT(*) FROM units u WHERE product=? AND completed_at IS NOT NULL {ub}
                          AND NOT EXISTS (SELECT 1 FROM records r WHERE r.unit_id=u.id AND r.attempts>1)""",
                       (code, *ua)).fetchone()[0]
        completed_ever = c.execute(f"SELECT COUNT(*) FROM units WHERE product=? AND completed_at IS NOT NULL {ub}",
                                   (code, *ua)).fetchone()[0]
        out.append({
            "code": code, "name": p["name"], "in_set": p["in_set"],
            "total": sum(counts.values()), "counts": counts, "target": targets.get(code),
            "burnin": c.execute(f"""SELECT COUNT(*) FROM burnin b JOIN units ON units.id=b.unit_id
                                    WHERE product=? AND state='active' {ub}""", (code, *ua)).fetchone()[0]
                      if burn_step(c, code) else None,
            "created_today": c.execute(f"SELECT COUNT(*) FROM units WHERE product=? AND created_at LIKE ? {ub}",
                                       (code, t + "%", *ua)).fetchone()[0],
            "completed_today": c.execute(f"SELECT COUNT(*) FROM units WHERE product=? AND completed_at LIKE ? {ub}",
                                         (code, t + "%", *ua)).fetchone()[0],
            "first_pass_yield": round(100 * fp / completed_ever, 1) if completed_ever else None,
            "item_no": p["item_no"] if "item_no" in p.keys() else "",
            "moved_out": moved_units(c, bid, code), "moved_in": moved_units(c, bid, code, False),
            "steps": steps,
        })
    recent = log_parts(c, rows(c.execute(LOG_SELECT + " ORDER BY log.id DESC LIMIT 25")))
    sets = set_counts(c, bid)
    low = [part_row(r) for r in c.execute("""SELECT * FROM parts WHERE active=1 AND min_qty IS NOT NULL AND qty<=min_qty
                                              ORDER BY qty / (min_qty + 1), name COLLATE NOCASE""")]
    return jsonify({"products": out, "recent": recent, "excel": excel.status, "sets": sets,
                    "batch": batch_brief(c, bid) if bid else None, "parts_low": low, "photos_open": photos_open(c, bid)})


def set_counts(c, bid=None):
    """Sets of a batch: created, finished (one of every set product packed, every unit's steps all done and
    the battery discharged for shipping - or shipped), still packing, shipped."""
    sb, sa = ("AND ss.batch_id=?", (bid,)) if bid else ("", ())
    created = c.execute(f"SELECT COUNT(*) FROM ship_sets ss WHERE 1=1 {sb}", sa).fetchone()[0]
    finished = c.execute(f"SELECT COUNT(*) FROM ship_sets ss WHERE {excel_export.SET_FINISHED} {sb}", sa).fetchone()[0]
    shipped = c.execute(f"SELECT COUNT(*) FROM ship_sets ss WHERE ss.status='Shipped' {sb}", sa).fetchone()[0]
    return {"created": created, "finished": finished, "packing": created - finished, "shipped": shipped}


# ---------------------------------------------------------------- one process step: which units did it
@app.get("/api/steps/<int:sid>/units")
def step_units(sid):
    """Units of the viewed batch for one step, in four groups: done, failed, at this step now, not yet."""
    c = db()
    st = c.execute("SELECT id, name, product, parallel FROM steps WHERE id=?", (sid,)).fetchone()
    if not st:
        raise ApiError("Step not found.", 404)
    bid = view_batch_id(c)
    q = f"""SELECT u.id, u.serial, u.status, u.state, u.next_steps, u.completed_at,
                   r.result, r.value, r.remark, r.done_by, r.done_at, r.attempts
            FROM units u LEFT JOIN records r ON r.unit_id=u.id AND r.step_id=? AND r.done=1
            WHERE u.product=? {"AND u.batch_id=?" if bid else ""} ORDER BY COALESCE(r.done_at, '') DESC, u.serial"""
    out = {"done": [], "fail": [], "now": [], "todo": []}
    for r in c.execute(q, (sid, st["product"], *((bid,) if bid else ()))).fetchall():
        d = dict(r)
        if r["done_at"]:
            out["fail" if r["result"] == "FAIL" else "done"].append(d)
        elif r["state"] == "scrapped" or r["completed_at"]:  # scrapped, or finished before this step existed
            continue
        elif r["status"] != "Failed" and f",{sid}," in (r["next_steps"] or ""):
            out["now"].append(d)
        else:
            out["todo"].append(d)
    for k in ("now", "todo"):
        out[k].sort(key=lambda x: x["serial"])
    return jsonify({"step": dict(st), **out})


# ---------------------------------------------------------------- routes: units
UNIT_SORTS = {"updated": "COALESCE(updated_at, created_at) DESC", "serial": "serial", "created": "created_at DESC"}


@app.get("/api/units")
def list_units():
    c = db()
    where, args = ["1=1"], []
    if request.args.get("product"):
        where.append("product=?"); args.append(request.args["product"])
    if request.args.get("status"):
        sts = [x for x in request.args["status"].split(",") if x]
        where.append(f"status IN ({','.join('?' * len(sts))})"); args += sts
    if request.args.get("q"):
        q = f"%{request.args['q']}%"
        where.append("(serial LIKE ? OR remark LIKE ? OR work_order LIKE ?)"); args += [q] * 3
    if request.args.get("step"):
        where.append("next_steps LIKE ?"); args.append(f"%,{request.args['step']},%")
        if not request.args.get("status"):  # failed units wait for a retest, not at this step (same as the Summary count)
            where.append("status!='Failed'")
    if request.args.get("failed_at"):  # units with a FAIL result on this step
        where.append("id IN (SELECT unit_id FROM records WHERE step_id=? AND result='FAIL')"); args.append(request.args["failed_at"])
    bid = None if request.args.get("q") else view_batch_id(c)  # a search looks in every batch
    if request.args.get("moved") and bid:  # made in this batch, now in another one
        where.append("home_batch=? AND batch_id<>?"); args += [bid, bid]
    elif bid:
        where.append("batch_id=?"); args.append(bid)
    order = UNIT_SORTS.get(request.args.get("sort"), UNIT_SORTS["updated"])
    try:
        limit = max(1, min(int(request.args.get("limit") or 500), 20000))
    except ValueError:
        limit = 500
    # for failed units: the remark (and measured value) written when the step failed
    fail_cols = """, (SELECT r.remark FROM records r JOIN steps s ON s.id=r.step_id WHERE r.unit_id=units.id
                     AND r.result='FAIL' AND s.name=units.fail_step ORDER BY r.done_at DESC LIMIT 1) AS fail_remark,
                    (SELECT r.value FROM records r JOIN steps s ON s.id=r.step_id WHERE r.unit_id=units.id
                     AND r.result='FAIL' AND s.name=units.fail_step ORDER BY r.done_at DESC LIMIT 1) AS fail_value"""
    fail_cols += ", (SELECT name FROM batches b WHERE b.id=units.batch_id) AS batch_name"
    fail_cols += ", CASE WHEN home_batch<>batch_id THEN (SELECT name FROM batches b WHERE b.id=units.home_batch) END AS home_name"
    cols = ("id, product, serial, work_order, status, done_count, total_count, next_step, fail_step, batch_id, created_by, "
            "created_at, updated_by, updated_at") if request.args.get("view") == "list" else "*"  # list: only what it shows
    sql = f"SELECT {cols}{fail_cols} FROM units WHERE {' AND '.join(where)} ORDER BY {order} LIMIT {limit}"
    return jsonify(rows(c.execute(sql, args)))


def set_serial_taken(c, serial):
    """A unit cannot get a serial number that a set already has (scanning it would no longer find the set)."""
    ss = c.execute("SELECT set_no FROM ship_sets WHERE serial=? COLLATE NOCASE AND serial<>''", (serial,)).fetchone()
    if ss:
        raise ApiError(f"{serial} is the serial number of set {ss['set_no']}, not a unit.")


def clean_wo(c, v):
    """A work order number as typed; if other units already have it, written the same way (capital letters)."""
    v = " ".join(str(v or "").split())[:40]
    same = c.execute("SELECT work_order FROM units WHERE work_order=? COLLATE NOCASE AND work_order<>'' LIMIT 1", (v,)).fetchone()
    return same[0] if same else v


@app.get("/api/units/workorders")
def unit_work_orders():
    """The company's own work order numbers already given to units, newest first. They are NOT the work orders of the
    production line database (those are other numbers and are never offered here)."""
    return jsonify(rows(db().execute("SELECT work_order AS id, COUNT(*) AS n FROM units WHERE work_order<>'' "
                                     "GROUP BY work_order COLLATE NOCASE ORDER BY MAX(id) DESC LIMIT 200")))


@app.get("/api/units/by-workorder")
def units_by_work_order():
    """Every unit, with its batch: the page shows the chosen batch and says where a unit of another batch is."""
    return jsonify(rows(db().execute("""SELECT u.id, u.product, u.serial, u.work_order, u.status, u.batch_id, b.name AS batch, u.batch_id=? AS cur
                                        FROM units u LEFT JOIN batches b ON b.id=u.batch_id ORDER BY u.serial""",
                                     (current_batch(db())["id"],))))


@app.post("/api/units/workorder")
def set_work_order():
    """Give several units of the current batch their work order number at once."""
    d = body()
    w = need_worker(d)
    c = db()
    wo = clean_wo(c, d.get("work_order"))
    if not wo:
        raise ApiError("Choose or type a work order number.")
    ids = [i for i in (d.get("ids") or []) if isinstance(i, int)][:2000]
    if not ids:
        raise ApiError("Choose at least one unit.")
    n, units, cur = 0, [get_unit(c, i) for i in ids], current_batch(c)
    for u in units:
        if u["batch_id"] != cur["id"]:
            raise ApiError(f"{u['serial']} is not in the current batch ({cur['name']}).")
    for u in units:
        if (u["work_order"] or "") != wo:
            c.execute("UPDATE units SET work_order=?, updated_at=?, updated_by=? WHERE id=?", (wo, now(), w, u["id"]))
            log(c, w, "Work order set", (f"{u['work_order']} → " if u["work_order"] else "") + wo, u["product"], u["serial"])
            n += 1
    changed()
    return jsonify({"ok": True, "n": n, "work_order": wo})


@app.post("/api/units")
def create_units():
    d = body()
    w = need_worker(d)
    c = db()
    product = d.get("product")
    if not c.execute("SELECT 1 FROM products WHERE code=?", (product,)).fetchone():
        raise ApiError("Unknown product.")
    serials = [s.strip() for s in (d.get("serials") or []) if s and s.strip()]
    if not serials:
        raise ApiError("Enter at least one serial number.")
    seen, dupes = set(), []
    for s in serials:
        if s.lower() in seen or c.execute("SELECT 1 FROM units WHERE serial=?", (s,)).fetchone():
            dupes.append(s)
        seen.add(s.lower())
    if dupes:
        raise ApiError("Serial number already exists: " + ", ".join(dupes[:10]))
    for s in serials:
        set_serial_taken(c, s)
    remark = str(d.get("remark") or "").strip()
    wo = clean_wo(c, d.get("work_order"))
    created, bid = [], current_batch(c)["id"]
    for s in serials:
        cur = c.execute(
            """INSERT INTO units(product, serial, remark, created_by, created_at, updated_at, updated_by, batch_id, home_batch, work_order)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (product, s, remark, w, now(), now(), w, bid, bid, wo))
        refresh_unit(c, cur.lastrowid)
        log(c, w, "Unit created", " · ".join(x for x in (f"work order {wo}" if wo else "", remark) if x), product, s)
        created.append(cur.lastrowid)
    changed()
    return jsonify({"ok": True, "ids": created})


@app.get("/api/lookup")
def lookup():
    s = (request.args.get("serial") or "").strip()
    c = db()
    u = c.execute("SELECT * FROM units WHERE serial=?", (s,)).fetchone()
    if not u and s:  # not a unit: maybe the serial number of a set
        ss = c.execute("SELECT id, set_no FROM ship_sets WHERE serial=?", (s,)).fetchone()
        if ss:
            return jsonify({"set_id": ss["id"], "set_no": ss["set_no"]})
        same = c.execute("SELECT * FROM parts WHERE part_no=? AND active=1 AND part_no<>'' ORDER BY name COLLATE NOCASE", (s,)).fetchall()
        if len(same) > 1:  # several parts share this number: the page asks which one
            return jsonify({"which_part": [part_row(p, part_main_photo(c, p["id"])) for p in same], "part_no": s})
        pt = same[0] if same else None
        m = re.fullmatch(r"SKP-(\d+)", s, re.I)
        if not pt and m:  # the label of a part without a part number
            pt = c.execute("SELECT id FROM parts WHERE id=? AND active=1", (int(m.group(1)),)).fetchone()
        if pt:  # not a unit or set: the part number of something in the store
            return jsonify({"part_id": pt["id"]})
        pr = c.execute("SELECT code, name FROM products WHERE item_no=? COLLATE NOCASE AND item_no<>''", (s,)).fetchone() or \
            c.execute("SELECT code, name FROM bom_groups WHERE item_no=? COLLATE NOCASE AND item_no<>'' AND active=1", (s,)).fetchone()
        if pr:  # a product number: its parts list
            return jsonify({"bom": pr["code"], "name": pr["name"]})
    if u and request.args.get("detail"):  # whole unit in one go (saves round trips on slow phone connections)
        return jsonify(unit_payload(c, u))
    return jsonify({"id": u["id"], "product": u["product"], "serial": u["serial"]} if u else None)


def get_unit(c, uid):
    u = c.execute("SELECT * FROM units WHERE id=?", (uid,)).fetchone()
    if not u:
        raise ApiError("Unit not found.", 404)
    return u


@app.get("/api/units/<int:uid>")
def unit_detail(uid):
    c = db()
    return jsonify(unit_payload(c, get_unit(c, uid)))


def unit_payload(c, u):
    return ({
        "unit": dict(u),
        "set": dict(ss, ship_soc_max=SHIP_SOC_MAX) if (ss := c.execute(
            "SELECT id, set_no, serial, status, dis_soc, dis_by, dis_at, dis_scanned FROM ship_sets WHERE id=?",
            (u["set_id"],)).fetchone()) else None,
        "batch": batch_brief(c, u["batch_id"]),
        "home": batch_brief(c, u["home_batch"]) if u["home_batch"] != u["batch_id"] else None,  # made in another batch
        "burnin": dict(r) if (r := c.execute("SELECT added_by, added_at FROM burnin WHERE unit_id=?", (u["id"],)).fetchone()) else None,
        "steps": checklist(c, u),
        "photos": photo_count(c, u),
        "history": rows(c.execute("SELECT * FROM log WHERE serial=? ORDER BY id DESC LIMIT 200", (u["serial"],))),
    })


@app.patch("/api/units/<int:uid>")
def edit_unit(uid):
    d = body()
    w = need_worker(d)
    c = db()
    u = get_unit(c, uid)
    changes = []
    for f in ("serial", "remark", "ship_ref"):
        if f in d and (d[f] or "").strip() != (u[f] or ""):
            v = (d[f] or "").strip()
            if f == "serial":
                if not v:
                    raise ApiError("Serial number cannot be empty.")
                if c.execute("SELECT 1 FROM units WHERE serial=? AND id!=?", (v, uid)).fetchone():
                    raise ApiError("That serial number already exists.")
                set_serial_taken(c, v)
                c.execute("UPDATE log SET serial=? WHERE serial=?", (v, u["serial"]))  # the history follows the unit
            c.execute(f"UPDATE units SET {f}=? WHERE id=?", (v, uid))
            changes.append(f"{f}: '{u[f] or ''}' -> '{v}'")
    if "work_order" in d and (wo := clean_wo(c, d["work_order"])) != (u["work_order"] or ""):
        c.execute("UPDATE units SET work_order=? WHERE id=?", (wo, uid))
        changes.append(f"work order: {u['work_order'] or '(none)'} → {wo or '(none)'}")
    if "state" in d and d["state"] != u["state"]:
        st = d["state"]
        if st not in STATES:
            raise ApiError("Bad state.")
        if st == "hold":  # "Put on hold" was removed; units already on hold can still be resumed
            raise ApiError("Putting units on hold is no longer used.")
        if st == "shipped":  # shipping is done only through a shipping set (Shipping page)
            raise ApiError("Units are shipped through a set (Sets page).")
        if u["set_id"]:
            ss = c.execute("SELECT set_no, status FROM ship_sets WHERE id=?", (u["set_id"],)).fetchone()
            if ss and ss["status"] == "Packing":
                raise ApiError(f"This unit is packed in set {ss['set_no']}. Take it out of the set (or replace it there) first.")
        c.execute("UPDATE units SET state=?, shipped_at=? WHERE id=?",
                  (st, now() if st == "shipped" else None, uid))
        changes.append(f"state: {u['state']} -> {st}" + (f" ({d.get('reason')})" if d.get("reason") else ""))
    if changes:
        c.execute("UPDATE units SET updated_at=?, updated_by=? WHERE id=?", (now(), w, uid))
        refresh_unit(c, uid)
        log(c, w, "Unit edited", "; ".join(changes), u["product"], d.get("serial") or u["serial"])
        changed()
    return jsonify({"ok": True})


@app.post("/api/units/<int:uid>/steps/<int:sid>")
def record_step(uid, sid):
    d = body()
    w = need_worker(d)
    c = db()
    u = get_unit(c, uid)
    if u["state"] in ("scrapped", "shipped"):
        raise ApiError(f"This unit is {u['state']} - reactivate it first to change records.")
    s = c.execute("SELECT * FROM steps WHERE id=? AND product=?", (sid, u["product"])).fetchone()
    if not s:
        raise ApiError("Step not found for this product.", 404)
    prev = c.execute("SELECT * FROM records WHERE unit_id=? AND step_id=?", (uid, sid)).fetchone()
    remark = (d.get("remark") or "").strip()

    if not d.get("done", True):  # un-tick
        if prev:
            c.execute("DELETE FROM records WHERE unit_id=? AND step_id=?", (uid, sid))
            log(c, w, "Step un-ticked", f"{s['name']}" + (f" - {remark}" if remark else ""), u["product"], u["serial"])
    elif d.get("skip"):  # not needed for this unit: counts as finished, result N/A, reason required
        if not remark:
            raise ApiError("Please write a remark explaining why this step is not needed.")
        attempts = (prev["attempts"] + 1) if prev else 1
        c.execute(
            """INSERT OR REPLACE INTO records(unit_id, step_id, done, value, result, remark, attempts, done_by, done_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (uid, sid, 1, "", "N/A", remark, attempts, w, now()))
        log(c, w, "Step N/A (remark)", f"{s['name']}: {remark}", u["product"], u["serial"])
    elif d.get("fail"):  # worker judges this step failed: unit goes to Failed until retested
        if not remark:
            raise ApiError("Please write what failed.")
        value = str(d.get("value") or "").strip()
        attempts = (prev["attempts"] + 1) if prev else 1
        c.execute(
            """INSERT OR REPLACE INTO records(unit_id, step_id, done, value, result, remark, attempts, done_by, done_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (uid, sid, 1, value, "FAIL", remark, attempts, w, now()))
        c.execute("INSERT INTO fail_events(unit_id, step_id, value, remark, worker, at) VALUES(?,?,?,?,?,?)",
                  (uid, sid, value, remark, w, now()))
        log(c, w, "Step FAIL", f"{s['name']}" + (f": {value} {s['unit'] or ''}".rstrip() if value else "") + f" ({remark})",
            u["product"], u["serial"])
    else:
        value, result = evaluate(s, d.get("value"))
        attempts = (prev["attempts"] + 1) if prev else 1
        c.execute(
            """INSERT OR REPLACE INTO records(unit_id, step_id, done, value, result, remark, attempts, done_by, done_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (uid, sid, 1, value, result, remark, attempts, w, now()))
        if result == "FAIL":
            c.execute("INSERT INTO fail_events(unit_id, step_id, value, remark, worker, at) VALUES(?,?,?,?,?,?)",
                      (uid, sid, value, remark, w, now()))
        shown = (f"{value} {s['unit'] or ''}".strip() if value else "done") + (f" -> {result}" if result else "")
        log(c, w, "Retest" if prev else "Step done", f"{s['name']}: {shown}" + (f" ({remark})" if remark else ""),
            u["product"], u["serial"])
    if d.get("done", True) and is_burn_step(s):  # Burn In recorded (done, fail or N/A): off the Burn In list
        c.execute("DELETE FROM burnin WHERE unit_id=?", (uid,))
    bom_sync(c, w, u, s)
    c.execute("UPDATE units SET updated_at=?, updated_by=? WHERE id=?", (now(), w, uid))
    refresh_unit(c, uid)
    changed()
    return unit_detail(uid)


# ---------------------------------------------------------------- routes: Burn In list
# Units go on the list only when a worker scans them in; ticking Burn In takes them off.
def prod_name(c, code):
    r = c.execute("SELECT name FROM products WHERE code=?", (code,)).fetchone()
    return r["name"] if r else code


def is_burn_step(s):
    return (s["name"] or "").strip().lower() == "burn in"


def burn_step(c, product):
    return next((s for s in c.execute("SELECT * FROM steps WHERE product=? AND active=1 ORDER BY sort, id", (product,))
                 if is_burn_step(s)), None)


@app.get("/api/burnin")
def burnin_list():
    c = db()
    product = request.args.get("product") or ""
    bid = view_batch_id(c)
    q = f"""SELECT u.id, u.serial, u.status, u.next_step, u.done_count, u.total_count, b.added_by, b.added_at
            FROM burnin b JOIN units u ON u.id=b.unit_id WHERE u.product=? AND u.state='active'
            {"AND u.batch_id=?" if bid else ""} ORDER BY b.added_at, u.serial"""
    return jsonify(rows(c.execute(q, (product, *((bid,) if bid else ())))))


@app.get("/api/burnin/ready")
def burnin_ready():
    """Units waiting for Burn In (next step is Burn In, or Burn In and another step both not done), not yet on the list."""
    c = db()
    product = request.args.get("product") or ""
    st = burn_step(c, product)
    if not st:
        return jsonify([])
    bid = view_batch_id(c)
    q = f"""SELECT u.id, u.serial, u.status, u.next_step FROM units u
            WHERE u.product=? AND u.state='active' {"AND u.batch_id=?" if bid else ""}
              AND u.id NOT IN (SELECT unit_id FROM burnin)
              AND u.id NOT IN (SELECT unit_id FROM records WHERE step_id=? AND done=1)
            ORDER BY u.serial"""
    name = st["name"].strip().lower()
    out = [r for r in rows(c.execute(q, (product, *((bid,) if bid else ()), st["id"])))
           if name in [n.strip().lower() for n in (r["next_step"] or "").split(" / ")]]
    return jsonify(out)


@app.post("/api/burnin")
def burnin_add():
    d = body()
    w = need_worker(d)
    c = db()
    serial = (d.get("serial") or "").strip()
    if not serial:
        raise ApiError("Scan or type a serial number.")
    u = c.execute("SELECT * FROM units WHERE serial=?", (serial,)).fetchone()
    if not u:
        raise ApiError(f"{serial} is not in the system.")
    if d.get("product") and u["product"] != d["product"]:
        raise ApiError(f"{serial} is a {prod_name(c, u['product'])}, not a {prod_name(c, d['product'])}.")
    if u["state"] != "active":
        raise ApiError(f"{serial} is {u['state']}.")
    b = c.execute("SELECT status FROM batches WHERE id=?", (u["batch_id"],)).fetchone()
    if b and b["status"] == "Closed":
        raise ApiError(f"{serial} belongs to a closed batch.")
    st = burn_step(c, u["product"])
    if not st:
        raise ApiError(f"{prod_name(c, u['product'])} has no Burn In step.")
    if c.execute("SELECT 1 FROM records WHERE unit_id=? AND step_id=? AND done=1", (u["id"], st["id"])).fetchone():
        raise ApiError(f"{serial}: Burn In is already recorded.")
    if c.execute("SELECT 1 FROM burnin WHERE unit_id=?", (u["id"],)).fetchone():
        raise ApiError(f"{serial} is already on the Burn In list.")
    c.execute("INSERT INTO burnin(unit_id, added_by, added_at) VALUES(?,?,?)", (u["id"], w, now()))
    log(c, w, "Burn In started", "Scanned into the Burn In list", u["product"], u["serial"])
    changed()
    return jsonify({"ok": True, "id": u["id"], "serial": u["serial"]})


@app.delete("/api/burnin/<int:uid>")
def burnin_remove(uid):
    """Take a unit off the Burn In list without recording Burn In (scanned by mistake)."""
    d = body()
    w = need_worker(d)
    c = db()
    u = get_unit(c, uid)
    ub = c.execute("SELECT name, status FROM batches WHERE id=?", (u["batch_id"],)).fetchone()
    if ub and ub["status"] == "Closed":
        raise ApiError(f"{u['serial']} belongs to {ub['name']}, which is closed.")
    if c.execute("DELETE FROM burnin WHERE unit_id=?", (uid,)).rowcount:
        log(c, w, "Burn In list", "Taken off the list (not recorded)", u["product"], u["serial"])
        changed()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- routes: process / test sequences
# ---- products: the five first ones are fixed, workers can add, rename and remove others.
# An added product has its own records only; it is not part of the shipping sets (that would reopen the finished sets).
CORE_PRODUCTS = {"BATTERY", "UPS", "LCD", "CRADLE", "BUB"}
EXCEL_SHEETS = {"summary", "batches", "sets", "test details", "attachments", "process sequences", "activity log",
                "inventory", "parts lists", "stock moves"}  # every product has its own sheet in the Excel file


def insert_product(c, code, name):
    """Add a product. An inventory-only product of the same name becomes this one: its parts list moves over."""
    g = c.execute("SELECT * FROM bom_groups WHERE name=? AND active=1", (name,)).fetchone()
    sort = c.execute("SELECT COALESCE(MAX(sort),0)+1 FROM products").fetchone()[0]
    c.execute("INSERT INTO products(code, name, sort, in_set, item_no) VALUES(?,?,?,0,?)", (code, name, sort, (g["item_no"] if g else "") or ""))
    if g:
        c.execute("UPDATE bom SET product=? WHERE product=?", (code, g["code"]))
        c.execute("UPDATE bom_groups SET active=0 WHERE code=?", (g["code"],))


def product_name(c, v, code=""):
    name = " ".join(str(v or "").split())
    if not name:
        raise ApiError("Please enter a name.")
    if len(name) > 30:
        raise ApiError("The name is too long (30 letters at most).")
    if re.search(r"[\[\]:*?/\\]", name) or name[0] == "'" or name[-1] == "'":
        raise ApiError("Please leave out these signs: / \\ : * ? [ ] '")
    if name.lower() in EXCEL_SHEETS:
        raise ApiError(f"{name} cannot be used as a product name.")
    if c.execute("SELECT 1 FROM products WHERE name=? COLLATE NOCASE AND code<>?", (name, code)).fetchone():
        raise ApiError(f"There is already a product called {name}.")
    return name


def added_product(c, code):
    p = c.execute("SELECT * FROM products WHERE code=?", (code,)).fetchone()
    if not p:
        raise ApiError("Unknown product.")
    if code in CORE_PRODUCTS:
        raise ApiError(f"{p['name']} is a fixed product and cannot be changed.")
    return p


@app.post("/api/products")
def add_product():
    d = body()
    w = need_worker(d)
    c = db()
    name = product_name(c, d.get("name"))
    n = int(get_setting(c, "product_seq", "0") or 0) + 1  # a number is never used twice, also after removing a product
    c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('product_seq', ?)", (str(n),))
    insert_product(c, f"P{n}", name)
    log(c, w, "Product added", name, f"P{n}")
    changed()
    return jsonify({"ok": True, "code": f"P{n}", "name": name})


@app.patch("/api/products/<code>")
def rename_product(code):
    d = body()
    w = need_worker(d)
    c = db()
    old = added_product(c, code)["name"]
    name = product_name(c, d.get("name"), code)
    if c.execute("SELECT 1 FROM bom_groups WHERE name=? AND active=1", (name,)).fetchone():
        raise ApiError(f"There is already a product called {name}.")
    if name != old:
        c.execute("UPDATE products SET name=? WHERE code=?", (name, code))
        log(c, w, "Product renamed", f"{old} -> {name}", code)
        changed()
    return jsonify({"ok": True, "name": name})


@app.delete("/api/products/<code>")
def remove_product(code):
    d = body()
    w = need_worker(d)
    c = db()
    p = added_product(c, code)
    n = c.execute("SELECT COUNT(*) FROM units WHERE product=?", (code,)).fetchone()[0]
    if n:
        raise ApiError(f"{p['name']} has {n} unit{"s" if n > 1 else ""}, so it cannot be removed.")
    if c.execute("SELECT 1 FROM bom WHERE product=?", (code,)).fetchone():  # its parts list stays in the inventory
        g = f"G-{code}"
        c.execute("INSERT OR REPLACE INTO bom_groups(code, name, item_no, active, created_by, created_at) VALUES(?,?,?,1,?,?)",
                  (g, p["name"], p["item_no"] or "", w, now()))
        c.execute("UPDATE bom SET product=? WHERE product=?", (g, code))
    for b in c.execute("SELECT id, targets FROM batches WHERE targets LIKE ?", (f'%"{code}"%',)).fetchall():
        t = json.loads(b["targets"])
        t.pop(code, None)
        c.execute("UPDATE batches SET targets=? WHERE id=?", (json.dumps(t) if t else "", b["id"]))
    c.execute("DELETE FROM steps WHERE product=?", (code,))
    c.execute("DELETE FROM products WHERE code=?", (code,))
    log(c, w, "Product removed", p["name"], code)
    changed()
    return jsonify({"ok": True})


@app.get("/api/steps")
def list_steps():
    c = db()
    p = request.args.get("product")
    sql = "SELECT * FROM steps" + (" WHERE product=?" if p else "") + " ORDER BY product, sort, id"
    return jsonify(rows(c.execute(sql, (p,) if p else ())))


def clean_step(d):
    kind = d.get("kind", "check")
    if kind not in STEP_KINDS:
        raise ApiError("Bad step type.")
    name = (d.get("name") or "").strip()
    if not name:
        raise ApiError("Step name is required.")

    def num(v):
        if v in (None, ""):
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            raise ApiError(f"Limit '{v}' is not a number.")
    lo, hi = (num(d.get("min")), num(d.get("max"))) if kind == "number" else (None, None)
    if lo is not None and hi is not None and lo > hi:
        raise ApiError("Min limit is bigger than max limit.")
    return {"name": name, "kind": kind, "unit": (d.get("unit") or "").strip() if kind == "number" else "",
            "min": lo, "max": hi, "instructions": (d.get("instructions") or "").strip(), "parallel": 1 if d.get("parallel") else 0}


@app.post("/api/steps")
def add_step():
    d = body()
    w = need_worker(d)
    c = db()
    product = d.get("product")
    if not c.execute("SELECT 1 FROM products WHERE code=?", (product,)).fetchone():
        raise ApiError("Unknown product.")
    s = clean_step(d)
    sort = c.execute("SELECT COALESCE(MAX(sort),0)+10 FROM steps WHERE product=?", (product,)).fetchone()[0]
    c.execute("""INSERT INTO steps(product, name, kind, unit, min, max, instructions, sort, created_by, created_at, parallel)
                 VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
              (product, s["name"], s["kind"], s["unit"], s["min"], s["max"], s["instructions"], sort, w, now(), s["parallel"]))
    log(c, w, "Sequence: step added", f"{s['name']} ({s['kind']})", product)
    refresh_product(c, product)
    auto_tick_new_cycle_steps(c, w, {c.execute("SELECT MAX(id) FROM steps WHERE product=?", (product,)).fetchone()[0]})
    changed()
    return jsonify({"ok": True})


@app.post("/api/steps/copy")
def copy_steps():
    """Add steps that another product already has: name, type, limits and instructions are taken over, in the order given."""
    d = body()
    w = need_worker(d)
    c = db()
    product, ids = d.get("product"), d.get("ids")
    if not c.execute("SELECT 1 FROM products WHERE code=?", (product,)).fetchone():
        raise ApiError("Unknown product.")
    if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
        raise ApiError("Choose at least one test.")
    have = {r[0].strip().lower() for r in c.execute("SELECT name FROM steps WHERE product=?", (product,))}
    sort, new = c.execute("SELECT COALESCE(MAX(sort),0) FROM steps WHERE product=?", (product,)).fetchone()[0], set()
    for i in ids:
        s = c.execute("SELECT * FROM steps WHERE id=?", (i,)).fetchone()
        if not s:
            raise ApiError("Step not found.", 404)
        if s["name"].strip().lower() in have:
            raise ApiError(f"{s['name']} is already in this sequence.")
        have.add(s["name"].strip().lower())
        sort += 10
        new.add(c.execute("""INSERT INTO steps(product, name, kind, unit, min, max, instructions, sort, created_by, created_at)
                             VALUES (?,?,?,?,?,?,?,?,?,?)""",
                          (product, s["name"], s["kind"], s["unit"], s["min"], s["max"], s["instructions"], sort, w, now())).lastrowid)
        log(c, w, "Sequence: step added", f"{s['name']} ({s['kind']})", product)
    refresh_product(c, product)
    auto_tick_new_cycle_steps(c, w, new)
    changed()
    return jsonify({"ok": True, "n": len(new)})


def step_neighbours(c, product):
    """Each active step -> the active step just above it (what a 'same time as the step above' step runs with)."""
    ids = [r[0] for r in c.execute("SELECT id FROM steps WHERE product=? AND active=1 ORDER BY sort, id", (product,))]
    return dict(zip(ids, [None] + ids[:-1]))


def keep_parallel_partners(c, product, before):
    """After steps were moved, disabled or enabled: a step that ran at the same time as the step above, but now has
    a different step above it, goes back to running after it (the worker can set it again). Returns their names."""
    after, names = step_neighbours(c, product), []
    for r in c.execute("SELECT id, name FROM steps WHERE product=? AND active=1 AND parallel=1", (product,)).fetchall():
        if r["id"] in before and after.get(r["id"]) != before.get(r["id"]):
            c.execute("UPDATE steps SET parallel=0 WHERE id=?", (r["id"],))
            names.append(r["name"])
    return names


@app.patch("/api/steps/<int:sid>")
def edit_step(sid):
    d = body()
    w = need_worker(d)
    c = db()
    old = c.execute("SELECT * FROM steps WHERE id=?", (sid,)).fetchone()
    if not old:
        raise ApiError("Step not found.", 404)
    unpaired = []
    if "active" in d and len(d) <= 2:
        before = step_neighbours(c, old["product"])
        c.execute("UPDATE steps SET active=? WHERE id=?", (1 if d["active"] else 0, sid))
        log(c, w, "Sequence: step " + ("enabled" if d["active"] else "disabled"), old["name"], old["product"])
        unpaired = keep_parallel_partners(c, old["product"], before)
    else:
        s = clean_step({**dict(old), **d})
        c.execute("UPDATE steps SET name=?, kind=?, unit=?, min=?, max=?, instructions=?, parallel=? WHERE id=?",
                  (s["name"], s["kind"], s["unit"], s["min"], s["max"], s["instructions"], s["parallel"], sid))
        log(c, w, "Sequence: step edited",
            f"{old['name']} -> {s['name']} ({s['kind']} {s['min']}..{s['max']} {s['unit']})"
            + (f"; {'runs at the same time as the step above' if s['parallel'] else 'runs after the step above'}"
               if s["parallel"] != (old["parallel"] or 0) else ""), old["product"])
    if unpaired:
        log(c, w, "Sequence: step edited", "; ".join(f"{n} now runs after the step above (its neighbour changed)" for n in unpaired),
            old["product"])
    refresh_product(c, old["product"])
    auto_tick_new_cycle_steps(c, w, {sid})  # e.g. renamed to "Cycle Test" or enabled again
    changed()
    return jsonify({"ok": True, "unpaired": unpaired})


@app.post("/api/steps/reorder")
def reorder_steps():
    d = body()
    w = need_worker(d)
    c = db()
    before = step_neighbours(c, d.get("product"))
    for i, sid in enumerate(d.get("ids") or []):
        c.execute("UPDATE steps SET sort=? WHERE id=? AND product=?", ((i + 1) * 10, sid, d.get("product")))
    unpaired = keep_parallel_partners(c, d.get("product"), before)
    log(c, w, "Sequence: reordered", "; ".join(f"{n} now runs after the step above" for n in unpaired), d.get("product", ""))
    refresh_product(c, d.get("product"))
    changed()
    return jsonify({"ok": True, "unpaired": unpaired})


# ---------------------------------------------------------------- set files (e.g. cycle test results) + SOC chart
def set_file_row(c, fid):
    f = c.execute("SELECT * FROM set_files WHERE id=?", (fid,)).fetchone()
    if not f:
        raise ApiError("File not found.", 404)
    return f


@app.post("/api/sets/<int:sid>/files")
def upload_set_files(sid):
    w = (request.form.get("worker") or "").strip()
    if not w:
        raise ApiError("Please select your name (top right) before saving.")
    c = db()
    ss = set_detail(c, sid)
    got = request.files.getlist("files")
    if not got:
        raise ApiError("No file received.")
    folder = os.path.join(FILES, f"set-{sid}")
    os.makedirs(folder, exist_ok=True)
    names = []
    for f in got:
        name = os.path.basename((f.filename or "file").replace("\\", "/")).strip() or "file"
        ext = os.path.splitext(name)[1][:12]
        stored = os.urandom(12).hex() + "".join(ch for ch in ext if ch.isalnum() or ch == ".")
        path = os.path.join(folder, stored)
        f.save(path)
        size = os.path.getsize(path)
        if size > MAX_FILE_MB * 1024 * 1024:
            os.remove(path)
            raise ApiError(f"{name} is larger than {MAX_FILE_MB} MB.")
        c.execute("""INSERT INTO set_files(set_id, name, stored, size, mime, uploaded_by, uploaded_at)
                     VALUES (?,?,?,?,?,?,?)""", (sid, name, stored, size, f.mimetype or "", w, now()))
        names.append(name)
    log(c, w, "Set file attached", f"{ss['set_no']}: " + ", ".join(names))
    auto_tick_cycle_test(c, sid, w)
    changed()
    return jsonify(set_detail(c, sid))


@app.get("/api/setfiles/<int:fid>")
def get_set_file(fid):
    f = set_file_row(db(), fid)
    inline = (f["mime"] or "").lower() in SAFE_INLINE
    r = send_from_directory(os.path.join(FILES, f"set-{f['set_id']}"), f["stored"], as_attachment=not inline,
                            download_name=f["name"], mimetype=f["mime"] or None)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Content-Security-Policy"] = "sandbox"
    return r


@app.delete("/api/setfiles/<int:fid>")
def delete_set_file(fid):
    w = need_worker(body())
    c = db()
    f = set_file_row(c, fid)
    ss = set_detail(c, f["set_id"])
    c.execute("DELETE FROM set_files WHERE id=?", (fid,))
    for name in (f["stored"], f["stored"] + ".soc.json"):
        try:
            os.remove(os.path.join(FILES, f"set-{f['set_id']}", name))
        except OSError:
            pass
    log(c, w, "Set file removed", f"{ss['set_no']}: {f['name']}")
    if not set_test_report(c, f["set_id"]):  # no test file left: the automatic Cycle Test ticks have nothing behind them
        for r in c.execute("""SELECT r.unit_id, r.step_id, s.name, u.product, u.serial FROM records r
                              JOIN steps s ON s.id=r.step_id JOIN units u ON u.id=r.unit_id
                              WHERE r.remark LIKE ? AND r.remark LIKE ?""",
                           ("Auto-ticked: cycle test report %", f"% in set {ss['set_no']}")).fetchall():
            c.execute("DELETE FROM records WHERE unit_id=? AND step_id=?", (r["unit_id"], r["step_id"]))
            log(c, w, "Step un-ticked (auto)", f"{r['name']}: the test file was removed from {ss['set_no']}", r["product"], r["serial"])
            refresh_unit(c, r["unit_id"])
    changed()
    return jsonify(set_detail(c, f["set_id"]))


# serial-number columns in the cycle test CSV -> the product they belong to
CSV_SERIAL_COLS = {"mb_sn": "BATTERY", "ups_sn": "UPS"}
SOC_CACHE_VERSION = 2


def read_soc_csv(path, max_points=2000):
    """SOC over time from a cycle-test CSV (columns Date/Time and MB_SOC).
    Rows where no battery was read (MB_SN empty or all zeros) are left out."""
    import csv
    from collections import Counter
    pts, skipped = [], 0
    seen = {code: Counter() for code in CSV_SERIAL_COLS.values()}
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        rd = csv.DictReader(fh)
        cols = {k.strip().lower(): k for k in (rd.fieldnames or [])}
        sn_cols = {cols[k]: code for k, code in CSV_SERIAL_COLS.items() if k in cols}
        tcol, scol, sncol, mcol = cols.get("date/time"), cols.get("mb_soc"), cols.get("mb_sn"), cols.get("mode")
        if not tcol or not scol:
            raise ApiError("This file has no 'Date/Time' and 'MB_SOC' columns, so no SOC chart can be made from it.")
        for r in rd:
            for col, code in sn_cols.items():
                v = (r.get(col) or "").strip()
                if v and v.strip("0"):
                    seen[code][v] += 1
            sn = (r.get(sncol) or "").strip() if sncol else "x"
            if sncol and (not sn or not sn.strip("0")):
                skipped += 1
                continue
            try:
                t = dt.datetime.strptime((r[tcol] or "").strip()[:19], "%Y-%m-%d %H:%M:%S")
                soc = float(r[scol])
            except (ValueError, TypeError):
                skipped += 1
                continue
            pts.append((t, soc, (r.get(mcol) or "").strip() if mcol else ""))
    if not pts:
        raise ApiError("No SOC readings found in this file.")
    t0 = pts[0][0]
    step = max(1, len(pts) // max_points)
    keep = pts[::step]
    if keep[-1] is not pts[-1]:
        keep.append(pts[-1])
    return {"start": t0.strftime("%Y-%m-%d %H:%M:%S"), "end": pts[-1][0].strftime("%Y-%m-%d %H:%M:%S"),
            "readings": len(pts), "skipped": skipped, "v": SOC_CACHE_VERSION,
            "serials": {code: [sn for sn, _ in c.most_common()] for code, c in seen.items() if c},
            "points": [[int((t - t0).total_seconds()), soc, m] for t, soc, m in keep]}


def soc_points_wanted(default):
    try:
        return max(50, min(int(request.args.get("n") or default), 5000))
    except ValueError:
        return default


def soc_view(f, n):
    """One cycle test file for drawing: at most about n points, keeping the highest and lowest reading of
    every slice (so a dip to 0% or a peak still shows), and the mode only where it changes."""
    d = cycle_data(f)
    pts = d["points"]
    if len(pts) > n:
        k, out = max(1, n // 2), [pts[0]]
        for i in range(k):
            b = pts[i * len(pts) // k:(i + 1) * len(pts) // k]
            if b:
                lo, hi = min(b, key=lambda p: p[1]), max(b, key=lambda p: p[1])
                out += [lo, hi] if lo[0] < hi[0] else [hi, lo] if lo is not hi else [lo]
        out.append(pts[-1])
        pts = [p for i, p in enumerate(out) if i == 0 or p is not out[i - 1]]
    modes, last = [], None
    for p in d["points"]:
        if len(p) > 2 and p[2] != last:
            modes.append([p[0], p[2]])
            last = p[2]
    num = lambda v: int(v) if float(v).is_integer() else round(v, 2)
    return {"id": f["id"], "name": f["name"], "start": d["start"], "end": d["end"], "readings": d["readings"],
            "skipped": d["skipped"], "points": [[p[0], num(p[1])] for p in pts], "modes": modes}


@app.get("/api/setfiles/<int:fid>/soc")
def set_file_soc(fid):
    return jsonify(soc_view(set_file_row(db(), fid), soc_points_wanted(1200)))


@app.get("/api/setfiles/soc")
def set_files_soc():
    """Several cycle test files' SOC in one request (Sets page, SOC Chart tab). A file that can't be read gives null."""
    c, out, n = db(), [], soc_points_wanted(400)
    ids = [int(x) for x in (request.args.get("ids") or "").split(",") if x.strip().isdigit()][:500]
    for fid in ids:
        try:
            out.append(soc_view(set_file_row(c, fid), n))
        except Exception:
            out.append(None)
    return jsonify(out)


def cycle_data(f):
    """Parsed cycle test CSV (SOC points + serials tested), cached next to the file."""
    path = os.path.join(FILES, f"set-{f['set_id']}", f["stored"])
    cache = path + ".soc.json"
    cm = os.path.getmtime(cache) if os.path.exists(cache) else None
    if cm is not None and cm >= os.path.getmtime(path):
        hit = _cycle_mem.get(cache)
        if hit and hit[0] == cm:
            return hit[1]
        with open(cache, encoding="utf-8") as fh:
            d = json.load(fh)
        if d.get("v") == SOC_CACHE_VERSION:
            remember_cycle(cache, cm, d)
            return d
    d = read_soc_csv(path)
    with open(cache, "w", encoding="utf-8") as fh:
        json.dump(d, fh)
    remember_cycle(cache, os.path.getmtime(cache), d)
    return d


_cycle_mem = {}  # .soc.json path -> (its time, parsed data): the last 120 test files read


def remember_cycle(key, mtime, d):
    if len(_cycle_mem) >= 120:
        _cycle_mem.pop(next(iter(_cycle_mem)), None)
    _cycle_mem[key] = (mtime, d)


def warm_cycle_cache():
    """Read every attached cycle test CSV once at start, so the Sets page opens fast."""
    conn = connect()
    try:
        for f in conn.execute("SELECT * FROM set_files").fetchall():
            if is_csv_name(f["name"]):
                try:
                    cycle_data(f)
                except Exception:
                    pass
    finally:
        conn.close()


def set_test_report(c, sid):
    """The set's cycle test report: the first attached CSV that reads as a cycle test file, or None."""
    for f in c.execute("SELECT * FROM set_files WHERE set_id=? ORDER BY id", (sid,)).fetchall():
        if is_csv_name(f["name"]):
            try:
                cycle_data(f)
                return f
            except Exception:
                continue
    return None


def auto_tick_cycle_test(c, sid, worker="", unit_ids=None, step_ids=None):
    """A set with a cycle test report means every product in it went through the cycle test:
    tick each unit's 'cycle test' step (any step whose name contains 'cycle test') that is not recorded yet.
    Steps already done, failed or un-ticked-and-redone by a worker are left alone. Returns how many were ticked."""
    rep = set_test_report(c, sid)
    if not rep:
        return 0
    ss = c.execute("SELECT set_no FROM ship_sets WHERE id=?", (sid,)).fetchone()
    who = worker or rep["uploaded_by"] or "auto"
    remark = f"Auto-ticked: cycle test report {rep['name']} in set {ss['set_no']}"
    n = 0
    units = c.execute("SELECT * FROM units WHERE set_id=? AND state='active'", (sid,)).fetchall()
    for u in units:
        if unit_ids is not None and u["id"] not in unit_ids:
            continue
        for st in c.execute("""SELECT * FROM steps WHERE product=? AND active=1 AND kind='check'
                               AND LOWER(name) LIKE '%cycle test%'""", (u["product"],)).fetchall():
            if step_ids is not None and st["id"] not in step_ids:
                continue
            if c.execute("SELECT 1 FROM records WHERE unit_id=? AND step_id=?", (u["id"], st["id"])).fetchone():
                continue
            c.execute("""INSERT INTO records(unit_id, step_id, done, value, result, remark, attempts, done_by, done_at)
                         VALUES (?,?,1,'',NULL,?,1,?,?)""", (u["id"], st["id"], remark, who, now()))
            log(c, who, "Step done (auto)", f"{st['name']}: cycle test report in {ss['set_no']}", u["product"], u["serial"])
            c.execute("UPDATE units SET updated_at=?, updated_by=? WHERE id=?", (now(), who, u["id"]))
            refresh_unit(c, u["id"])
            n += 1
    return n


def auto_tick_new_cycle_steps(c, worker="", step_ids=None):
    """A cycle test step that nobody has recorded yet (e.g. just added to LCD or Cradle): tick it for every unit
    in a set that already has a cycle test report. Steps that already have records are left alone, so a worker's
    un-tick is kept."""
    steps = [r["id"] for r in c.execute(
        """SELECT id FROM steps s WHERE active=1 AND kind='check' AND LOWER(name) LIKE '%cycle test%'
           AND NOT EXISTS (SELECT 1 FROM records r WHERE r.step_id=s.id)""").fetchall()
             if step_ids is None or r["id"] in step_ids]
    if not steps:
        return 0
    return sum(auto_tick_cycle_test(c, r["id"], worker, step_ids=set(steps))
               for r in c.execute("SELECT id FROM ship_sets WHERE status='Packing'").fetchall())


def auto_tick_existing_sets():
    """At start: tick cycle test steps nobody has recorded yet (added while the program was older), and once,
    apply the cycle-test auto-tick to sets that already had a report before this feature."""
    conn = connect()
    try:
        n = auto_tick_new_cycle_steps(conn)
        conn.commit()
        if n:
            print(f"  Cycle test : {n} new cycle test step(s) ticked from set test reports")
        if get_setting(conn, "cycle_autotick_backfilled"):
            return
        n = sum(auto_tick_cycle_test(conn, r["id"]) for r in conn.execute("SELECT id FROM ship_sets").fetchall())
        conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('cycle_autotick_backfilled', ?)", (now(),))
        conn.commit()
        if n:
            print(f"  Cycle test : {n} step(s) ticked from existing set test reports")
    finally:
        conn.close()


def is_csv_name(name):
    return name.lower().endswith(".csv")


def set_serial_check(c, sid, units, files):
    """Compare the serials recorded in each cycle test CSV with the units packed in the set."""
    in_set = {u["product"]: u["serial"] for u in units}
    out, problems, sig = [], 0, set()
    for f in files:
        if not is_csv_name(f["name"]):
            continue
        row = c.execute("SELECT * FROM set_files WHERE id=?", (f["id"],)).fetchone()
        try:
            serials = cycle_data(row).get("serials") or {}
        except Exception:
            continue  # not a cycle test file
        checks = []
        for code, found in serials.items():
            packed = in_set.get(code)
            state = "ok" if packed and packed.upper() in {x.upper() for x in found} else ("missing" if not packed else "mismatch")
            where = None
            if state != "ok":
                hit = c.execute("""SELECT u.product, ss.id AS set_id, ss.set_no FROM units u LEFT JOIN ship_sets ss ON ss.id=u.set_id
                                   WHERE u.serial=?""", (found[0],)).fetchone()
                where = dict(hit) if hit else None
                problems += state == "mismatch"
            checks.append({"product": code, "tested": found, "packed": packed, "state": state, "where": where})
            if state == "mismatch":
                sig.add(f"{code}:{found[0]}>{packed}")
        if checks:
            out.append({"file_id": f["id"], "name": f["name"], "checks": checks})
    # a worker can mark the mismatch as checked; it turns red again if the mismatch itself changes
    signature = "|".join(sorted(sig))
    ss = c.execute("SELECT serial_ack, serial_ack_by, serial_ack_at FROM ship_sets WHERE id=?", (sid,)).fetchone()
    acked = bool(signature) and ss is not None and ss["serial_ack"] == signature
    return {"files": out, "mismatch": problems, "signature": signature, "acked": acked,
            "acked_by": ss["serial_ack_by"] if acked else "", "acked_at": ss["serial_ack_at"] if acked else ""}


@app.post("/api/sets/<int:sid>/serial-checked")
def set_serial_checked(sid):
    d = body()
    w = need_worker(d)
    c = db()
    ss = set_detail(c, sid)
    sc = ss["serial_check"]
    if not sc["signature"]:
        raise ApiError("There is no serial number mismatch in this set.")
    c.execute("UPDATE ship_sets SET serial_ack=?, serial_ack_by=?, serial_ack_at=? WHERE id=?",
              (sc["signature"], w, now(), sid))
    names = {r["code"]: r["name"] for r in c.execute("SELECT code, name FROM products")}
    parts = []
    for item in sc["signature"].split("|"):  # "UPS:<tested>><packed>"
        code, rest = item.split(":", 1)
        tested, packed = rest.split(">", 1)
        parts.append(f"{names.get(code, code)} tested {tested}, packed {packed}")
    log(c, w, "Serial mismatch checked", f"{ss['set_no']} - " + "; ".join(parts))
    changed()
    return jsonify(set_detail(c, sid))


# ---------------------------------------------------------------- analysis: where do units fail?
@app.get("/api/analysis")
def analysis():
    c = db()
    days = request.args.get("days", "")
    since = (dt.datetime.now() - dt.timedelta(days=int(days) - 1)).strftime("%Y-%m-%d") if days.isdigit() and int(days) > 0 else ""
    bid = view_batch_id(c)
    ba = (bid,) if bid else ()
    fb = "AND unit_id IN (SELECT id FROM units WHERE batch_id=?)" if bid else ""
    ub = "AND u.batch_id=?" if bid else ""
    out = []
    for p in c.execute("SELECT code, name FROM products ORDER BY sort").fetchall():
        steps = []
        for s in c.execute("SELECT id, name, active FROM steps WHERE product=? ORDER BY sort, id", (p["code"],)):
            f = c.execute(f"""SELECT COUNT(*) n, COUNT(DISTINCT unit_id) u FROM fail_events WHERE step_id=? AND at >= ? {fb}""",
                          (s["id"], since, *ba)).fetchone()
            still = c.execute(f"SELECT COUNT(*) FROM records r JOIN units u ON u.id=r.unit_id "
                              f"WHERE r.step_id=? AND r.result='FAIL' AND u.state='active' {ub}", (s["id"], *ba)).fetchone()[0]
            if s["active"] or f["n"]:
                steps.append({"id": s["id"], "name": s["name"], "fails": f["n"], "units": f["u"], "still_failed": still})
        tested = c.execute(f"SELECT COUNT(*) FROM units u WHERE product=? AND created_at >= ? {ub}", (p["code"], since, *ba)).fetchone()[0]
        out.append({"code": p["code"], "name": p["name"], "units": tested, "steps": steps,
                    "fails": sum(s["fails"] for s in steps)})
    return jsonify({"since": since, "products": out})


@app.get("/api/analysis/step/<int:sid>")
def analysis_step(sid):
    """Every failure at one step, newest first, with the unit's current status."""
    c = db()
    days = request.args.get("days", "")
    since = (dt.datetime.now() - dt.timedelta(days=int(days) - 1)).strftime("%Y-%m-%d") if days.isdigit() and int(days) > 0 else ""
    s = c.execute("SELECT id, name, product FROM steps WHERE id=?", (sid,)).fetchone()
    if not s:
        raise ApiError("Step not found.", 404)
    bid = view_batch_id(c)
    ev = rows(c.execute(f"""SELECT f.id, f.unit_id, u.serial, u.status, f.value, f.remark, f.worker, f.at,
                                  (r.result = 'FAIL') AS still_failed
                           FROM fail_events f JOIN units u ON u.id=f.unit_id
                           LEFT JOIN records r ON r.unit_id=f.unit_id AND r.step_id=f.step_id
                           WHERE f.step_id=? AND f.at >= ? {"AND u.batch_id=?" if bid else ""} ORDER BY f.at DESC""",
                        (sid, since, *((bid,) if bid else ()))))
    return jsonify({"step": dict(s), "events": ev})


# ---------------------------------------------------------------- attachments (any file, per process step)
SAFE_INLINE = {"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf"}  # shown in the browser; all else downloads


@app.post("/api/units/<int:uid>/steps/<int:sid>/files")
def upload_files(uid, sid):
    w = (request.form.get("worker") or "").strip()
    if not w:
        raise ApiError("Please select your name (top right) before saving.")
    c = db()
    u = get_unit(c, uid)
    if u["state"] in ("scrapped", "shipped"):
        raise ApiError(f"This unit is {u['state']} - its records are locked.")
    s = c.execute("SELECT name FROM steps WHERE id=? AND product=?", (sid, u["product"])).fetchone()
    if not s:
        raise ApiError("Step not found for this product.", 404)
    got = request.files.getlist("files")
    if not got:
        raise ApiError("No file received.")
    folder = os.path.join(FILES, str(uid))
    os.makedirs(folder, exist_ok=True)
    names = []
    for f in got:
        name = os.path.basename((f.filename or "file").replace("\\", "/")).strip() or "file"
        ext = os.path.splitext(name)[1][:12]
        stored = os.urandom(12).hex() + "".join(ch for ch in ext if ch.isalnum() or ch == ".")
        path = os.path.join(folder, stored)
        f.save(path)
        size = os.path.getsize(path)
        if size > MAX_FILE_MB * 1024 * 1024:
            os.remove(path)
            raise ApiError(f"{name} is larger than {MAX_FILE_MB} MB.")
        c.execute("""INSERT INTO attachments(unit_id, step_id, name, stored, size, mime, uploaded_by, uploaded_at)
                     VALUES (?,?,?,?,?,?,?,?)""", (uid, sid, name, stored, size, f.mimetype or "", w, now()))
        names.append(name)
    log(c, w, "File attached", f"{s['name']}: " + ", ".join(names), u["product"], u["serial"])
    changed()
    return jsonify(unit_payload(c, get_unit(c, uid)))


@app.get("/api/files/<int:fid>")
def get_file(fid):
    f = db().execute("SELECT * FROM attachments WHERE id=?", (fid,)).fetchone()
    if not f:
        raise ApiError("File not found.", 404)
    folder = os.path.join(FILES, str(f["unit_id"]))
    if request.args.get("thumb") and (f["mime"] or "").lower().startswith("image/"):
        # small preview (about 5 KB) so phones don't download full photos just to show the list
        tname = "thumb_" + os.path.splitext(f["stored"])[0] + ".jpg"
        tpath = os.path.join(folder, tname)
        if not os.path.exists(tpath):
            try:
                from PIL import Image, ImageOps
                with Image.open(os.path.join(folder, f["stored"])) as im:
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    im.thumbnail((160, 160))
                    im.save(tpath, "JPEG", quality=78)
            except Exception:
                tname = None
        if tname:
            r = send_from_directory(folder, tname, mimetype="image/jpeg", max_age=86400)
            r.headers["X-Content-Type-Options"] = "nosniff"
            return r
    inline = (f["mime"] or "").lower() in SAFE_INLINE and not request.args.get("download")
    r = send_from_directory(os.path.join(FILES, str(f["unit_id"])), f["stored"], as_attachment=not inline,
                            download_name=f["name"], mimetype=f["mime"] or None)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Content-Security-Policy"] = "sandbox"  # an uploaded file can never run scripts in Seakuda
    return r


@app.delete("/api/files/<int:fid>")
def delete_file(fid):
    d = body()
    w = need_worker(d)
    c = db()
    f = c.execute("SELECT * FROM attachments WHERE id=?", (fid,)).fetchone()
    if not f:
        raise ApiError("File not found.", 404)
    u = get_unit(c, f["unit_id"])
    if u["state"] in ("scrapped", "shipped"):
        raise ApiError(f"This unit is {u['state']} - its records are locked.")
    c.execute("DELETE FROM attachments WHERE id=?", (fid,))
    for name in (f["stored"], "thumb_" + os.path.splitext(f["stored"])[0] + ".jpg"):
        try:
            os.remove(os.path.join(FILES, str(f["unit_id"]), name))
        except OSError:
            pass
    step = c.execute("SELECT name FROM steps WHERE id=?", (f["step_id"],)).fetchone()
    log(c, w, "File removed", f"{step['name'] if step else ''}: {f['name']}", u["product"], u["serial"])
    changed()
    return jsonify(unit_payload(c, u))


# ---------------------------------------------------------------- outside photos of a unit, shown on its 3D shape
# One photo per side. The PC works out from where it was taken (photo3d.py); the worker checks it, then it counts (ok=1).
# pose = null: the product was not found in the photo; the worker takes a new one, or keeps it as a plain photo.
def photo_sides(product):
    if not model3d_path(product):
        return []
    return SIDES.get(product, [])


def photo_count(c, u):
    sides = photo_sides(u["product"])
    if not sides:
        return None
    n = c.execute("SELECT COUNT(DISTINCT side) FROM unit_photos WHERE unit_id=? AND ok=1", (u["id"],)).fetchone()[0]
    k = c.execute("SELECT COUNT(DISTINCT side) FROM unit_photos WHERE unit_id=? AND ok=0 AND how<>'wait'", (u["id"],)).fetchone()[0]
    return {"n": n, "of": len(sides), "check": k}


def photo_blocked(c, u, p):
    """The label in the photo is that of another unit: not for this one. (A label of another product next to a unit that
    was found in the photo only gets a warning: it may stand in the background.)"""
    if not p["other"] or p["other"].lower() == u["serial"].lower():
        return False
    o = c.execute("SELECT product FROM units WHERE serial=?", (p["other"],)).fetchone()
    return bool(o) and (o["product"] == u["product"] or p["pose"] in (None, "null"))


def photos_open(c, bid):
    """Photos that were taken but never checked and saved, for the Summary page."""
    q = f"""SELECT u.id, u.serial, u.product, COUNT(*) n, MIN(p.uploaded_at) at, MAX(p.uploaded_by) who
            FROM unit_photos p JOIN units u ON u.id=p.unit_id JOIN batches b ON b.id=u.batch_id
            WHERE p.ok=0 AND p.how<>'wait' AND u.state NOT IN ('scrapped','shipped') AND b.status<>'Closed'
            {"AND u.batch_id=?" if bid else ""} GROUP BY u.id ORDER BY at"""
    return rows(c.execute(q, (bid,) if bid else ()))


def photo_unit(c, uid):
    u = get_unit(c, uid)
    if u["state"] in ("scrapped", "shipped"):
        raise ApiError(f"This unit is {u['state']} - its records are locked.")
    return u


def photo_row(c, fid):
    p = c.execute("SELECT * FROM unit_photos WHERE id=?", (fid,)).fetchone()
    if not p:
        raise ApiError("Photo not found.", 404)
    return p


def photo_drop(c, p):
    c.execute("DELETE FROM unit_photos WHERE id=?", (p["id"],))
    for name in (p["stored"], "thumb_" + p["stored"], "mid_" + p["stored"]):
        try:
            os.remove(os.path.join(FILES, str(p["unit_id"]), name))
        except OSError:
            pass


PHOTO_SIZES = {"thumb": (240, 80), "mid": (1024, 80)}  # for the row of sides, and for the first look on a phone


def photo_small(folder, stored, kind):
    name = f"{kind}_{stored}"
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        from PIL import Image
        size, q = PHOTO_SIZES[kind]
        with Image.open(os.path.join(folder, stored)) as big:
            im = big.convert("RGB")
        im.thumbnail((size, size))
        tmp = f"{path}.{os.urandom(4).hex()}"
        im.save(tmp, "JPEG", quality=q)
        os.replace(tmp, path)
    return name


def photo_payload(c, uid):
    u = get_unit(c, uid)
    b = batch_brief(c, u["batch_id"])
    path = model3d_path(u["product"])
    ph = rows(c.execute("SELECT id, side, w, h, f, pose, how, ok, other, asked, substr(stored, 1, 8) v, uploaded_by, uploaded_at FROM unit_photos WHERE unit_id=? ORDER BY id", (uid,)))
    for p in ph:
        p["block"] = not p["ok"] and photo_blocked(c, u, p)
        p["pose"] = json.loads(p["pose"])
    return {"unit": {k: u[k] for k in ("id", "serial", "product")},
            "locked": u["state"] in ("scrapped", "shipped") or bool(b and b["status"] == "Closed"),
            "sides": photo_sides(u["product"]), "photos": ph,
            "shape": f"/api/model3d/{u['product']}?plain=1&v={int(os.path.getmtime(path))}" if path else None}


# The heavy picture work (AI cut-out, placing) runs in a program of its own, place_worker.py: on the graphics chip when
# data/gpu is there, and the website never waits for it. It is started when needed and closed after 10 quiet minutes.
# While it works on a photo it already cuts out the next one, and a part photo for the inventory does not wait for the
# outside photos; every job and answer has a number.
class Helper:
    def __init__(self):
        self.lock, self.p, self.alive, self.jobs, self.n, self.used = threading.RLock(), None, False, {}, 0, 0

    def _start(self, cpu):
        err = subprocess.DEVNULL
        with contextlib.suppress(OSError):
            if os.path.exists(HELPER_LOG) and os.path.getsize(HELPER_LOG) > 1_000_000:
                os.replace(HELPER_LOG, HELPER_LOG + ".old")
            err = open(HELPER_LOG, "ab")
        try:
            p = self.p = subprocess.Popen([sys.executable, os.path.join(BASE, "place_worker.py"), *(["--cpu"] if cpu else [])],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, cwd=BASE,
                                          text=True, encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finally:
            if err is not subprocess.DEVNULL:
                err.close()
        self.alive, jobs = True, {}
        self.jobs = jobs

        def read():
            with contextlib.suppress(Exception):
                for line in p.stdout:
                    a = json.loads(line)
                    if to := jobs.get(a.pop("id", None)):
                        to.put(a)
            with self.lock:  # it ended: everyone still waiting hears so
                if self.p is p:
                    self.alive = False
                for to in list(jobs.values()):
                    to.put(None)
        threading.Thread(target=read, daemon=True).start()

    def stop(self, only=None):
        with self.lock:
            p = self.p
            if not p or (only and only is not p):
                return
            self.p, self.alive = None, False
            with contextlib.suppress(Exception):
                p.kill()
                p.wait(5)

    def ask(self, limit=120, early=None, **q):
        """One job. Tried again when it goes wrong, the last time in a fresh program without the graphics chip."""
        for left in (2, 1, 0):
            me, p, n, jobs = queue.Queue(), None, None, {}
            try:
                with self.lock:
                    if not self.p or not self.alive or self.p.poll() is not None:
                        self._start(cpu=not left)
                    self.n += 1
                    p, n, jobs = self.p, self.n, self.jobs
                    jobs[n] = me
                    p.stdin.write(json.dumps({**q, "id": n}) + "\n")
                    p.stdin.flush()
                end = time.time() + limit
                while True:
                    try:
                        a = me.get(timeout=max(.1, end - time.time()))
                    except queue.Empty:
                        self.stop(p)  # stuck: end it, the next try starts a new one
                        raise RuntimeError(f"no answer in {limit} s")
                    if a is None:
                        raise RuntimeError("the picture program ended")
                    if "early" not in a:
                        break
                    if early:
                        early(a["early"], a["side"])
                self.used = time.time()
                if "error" in a:
                    raise RuntimeError(a["error"])
                return a
            except Exception as e:
                app.logger.warning("picture program (%s): %s", q.get("do"), e)
                if left < 2:
                    self.stop(p)
                if not left:
                    raise
                time.sleep(2 if left == 1 else .2)
            finally:
                jobs.pop(n, None)


helper = Helper()
atexit.register(helper.stop)


@app.get("/unit3d/<int:uid>")
def unit_3d(uid):
    product = get_unit(db(), uid)["product"]
    if not photo_sides(product):
        return redirect("/")
    info = photo_payload(db(), uid)
    if not info["locked"]:
        warm_helper(product)
    with open(os.path.join(app.static_folder, "unit3d.html"), encoding="utf-8") as f:
        html = f.read()
    v = int(os.path.getmtime(os.path.join(app.static_folder, "i18n.js")))
    html = html.replace("__SHAPE__", info["shape"]).replace("__DATA__", json.dumps(info).replace("<", "\\u003c"))
    resp = app.response_class(html.replace("__UID__", str(uid)).replace('/static/i18n.js"', f'/static/i18n.js?v={v}"'), mimetype="text/html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/api/units/<int:uid>/photos")
def unit_photos(uid):
    return jsonify(photo_payload(db(), uid))


# The photo is stored at once and the phone gets its answer; the PC then places it in the background (how='wait'), and the
# page asks for the result. A weak connection, a locked phone or a restart of the PC no longer loses a photo.
_place_queue, _add_lock = queue.PriorityQueue(), threading.Lock()


_place_n, _tries, _again = itertools.count(), {}, set()


def place_later(i, first=1, wait=0):
    """Puts a photo (or a product to get ready for) in the line. New photos first, and one unit after the other: when
    several people take photos at the same time, nobody waits for all the photos of someone else."""
    nth = 0
    if not first:
        c = connect()
        nth = c.execute("SELECT COUNT(*) FROM unit_photos WHERE how='wait' AND id<? AND unit_id=(SELECT unit_id FROM unit_photos WHERE id=?)", (i, i)).fetchone()[0]
        c.close()
    job = (first, nth, next(_place_n), i)
    if wait:
        t = threading.Timer(wait, _place_queue.put, args=(job,))
        t.daemon = True
        t.start()
    else:
        _place_queue.put(job)


def place_photo(fid):
    c = connect()
    try:
        p = c.execute("SELECT p.*, u.product FROM unit_photos p JOIN units u ON u.id=p.unit_id WHERE p.id=?", (fid,)).fetchone()
        path = p and model3d_path(p["product"])
        if not path:
            return
        ver = str(int(os.path.getmtime(path)))
        if p["shape"] == ver and p["how"] not in ("wait", "fault"):
            return
        file = lambda q: os.path.join(FILES, str(q["unit_id"]), q["stored"])
        pose, how, other, side, asked = None, "none", p["other"], p["side"], p["asked"]
        try:
            # photos of other units of this product, already checked by a worker, show the PC what this side looks like
            known = {}
            for q in c.execute("""SELECT p.* FROM unit_photos p JOIN units u ON u.id=p.unit_id
                     WHERE u.product=? AND p.ok=1 AND p.pose<>'null' AND p.shape=? AND p.id<>? ORDER BY p.id DESC LIMIT 60""",
                     (p["product"], ver, fid)).fetchall():
                k = known.setdefault(q["side"], [])
                if len(k) < (3 if q["side"] == p["side"] else 1):
                    k.append((file(q), json.loads(q["pose"])))
            c.commit()  # nothing stays open in the database while the photo is worked on

            def early(v, s):  # the blue lines can be shown already, while the last exact step is still running
                c.execute("UPDATE unit_photos SET pose=?, side=?, asked=? WHERE id=? AND how='wait'", (json.dumps(v), s, p["side"] if s != p["side"] else p["asked"], fid))
                c.commit()
            if os.path.isfile(file(p)):
                a = helper.ask(do="place", path=path, code=p["product"], side=p["side"], file=file(p), f=p["f"], known=known, move=not p["ok"], early=early,
                               small={os.path.join(os.path.dirname(file(p)), f"{k}_{p['stored']}"): v for k, v in PHOTO_SIZES.items()})
                app.logger.info("photo %s: %s, %s s%s", fid, a["how"] if a["pose"] else "not found", a["took"], ", graphics chip" if a["gpu"] else "")
                found = [r["serial"] for t in a["texts"] if (r := c.execute("SELECT serial FROM units WHERE serial=?", (t,)).fetchone())]
                mine = c.execute("SELECT serial FROM units WHERE id=?", (p["unit_id"],)).fetchone()["serial"]
                other = found[0] if found and mine not in found else ""  # the label in the photo belongs to a different unit
                if a["pose"] and a["side"] != side:
                    if p["ok"]:
                        log(c, AUTO_NAME, "Outside photo moved", f"{side.capitalize()} → {a['side'].capitalize()} (automatic)", p["product"], mine)
                    side, asked = a["side"], "" if p["ok"] else side  # it shows another side: put there, and the page asks for the right one
                pose, how = a["pose"], a["how"]  # pose is null when the place is doubtful: never laid on the shape then
        except Exception:
            # the PC went wrong, not the photo: it is tried again, soon and then every 10 minutes
            app.logger.exception("photo %s could not be placed", fid)
            c.rollback()
            n = _tries[fid] = _tries.get(fid, 0) + 1
            if n <= 12:
                _again.add(fid)
            if p["how"] == "wait" and n < 3:
                place_later(fid, 0, 10 * n)
            elif p["how"] == "wait":
                c.execute("UPDATE unit_photos SET pose='null', how='fault', side=?, asked=? WHERE id=?", (side, asked, fid))
                c.commit()
            return
        _tries.pop(fid, None)
        _again.discard(fid)
        c.execute("UPDATE unit_photos SET pose=?, how=?, shape=?, other=?, side=?, asked=? WHERE id=?",
                  (json.dumps(pose), how or "none", ver, other, side, asked, fid))
        # one placed, unsaved photo per side: the newest. One still being worked on may turn out to be another side, and
        # a saved one stays until the worker saves the new one
        for q in c.execute("""SELECT * FROM unit_photos WHERE unit_id=? AND side=? AND ok=0 AND pose<>'null' AND how<>'wait'
                              ORDER BY id DESC""", (p["unit_id"], side)).fetchall()[1:]:
            photo_drop(c, q)
        c.commit()
    finally:
        c.close()


def place_line():
    """Two of these run next to each other: the next photo is prepared while one is worked on (see Helper)."""
    while True:
        i = _place_queue.get()[3]
        try:
            if isinstance(i, str):
                helper.ask(do="warm", path=model3d_path(i), code=i)
            else:
                place_photo(i)
        except Exception:
            app.logger.exception("photo %s", i)


def place_worker():
    c = connect()  # after a restart: photos not finished, and photos placed on an older version of a shape
    todo = [r["id"] for r in c.execute("SELECT id FROM unit_photos WHERE how IN ('wait','fault') ORDER BY id")]
    todo += [r["id"] for r in c.execute("SELECT id FROM unit_photos WHERE how NOT IN ('wait','fault') ORDER BY id DESC")]
    c.close()
    for i in todo:
        place_later(i)
    for _ in range(2):
        threading.Thread(target=place_line, daemon=True).start()
    while True:
        time.sleep(600)
        for i in list(_again):
            _again.discard(i)
            place_later(i)
        if helper.p and not helper.jobs and time.time() - helper.used > 600:
            helper.stop()  # nothing to do: the memory (about 1 GB) is free again


_warm = {}


def warm_helper(product):
    """Someone opened the photo page: the picture AI starts now, not when the first photo arrives."""
    if time.time() - _warm.get(product, 0) > 300 or not helper.p:
        if time.time() - _warm.get(product, 0) > 20:
            _warm[product] = time.time()
            place_later(product, 2)


@app.post("/api/units/<int:uid>/photos")
def add_unit_photo(uid):
    from PIL import Image, ImageOps
    w = (request.form.get("worker") or "").strip()
    if not w:
        raise ApiError("Please select your name (top right) before saving.")
    c = db()
    u = photo_unit(c, uid)
    side, got, key = request.form.get("side"), request.files.get("photo"), request.form.get("key") or ""
    if side not in photo_sides(u["product"]) or not got:
        raise ApiError("No photo received.")
    try:
        data = got.read()
        raw = Image.open(io.BytesIO(data))
        f35 = request.form.get("f35", type=float) or 0
        im = ImageOps.exif_transpose(raw).convert("RGB")
    except Exception:
        raise ApiError("This file is not a photo.")
    # already made small by the phone: kept as it is, not made less sharp by saving it a second time
    keep = raw.format == "JPEG" and raw.mode == "RGB" and max(raw.size) <= 2048 and not raw.getexif() and len(data) < 3e6
    im.thumbnail((2048, 2048))
    if min(im.size) < 300:
        raise ApiError("This photo is too small. Please take a new one.")
    f35 = f35 if 10 <= f35 <= 200 else 26  # the main camera of a phone
    f = f35 / 43.27 * math.hypot(*im.size)
    folder = os.path.join(FILES, str(uid))
    os.makedirs(folder, exist_ok=True)
    stored = (key if re.fullmatch("[0-9a-f]{24}", key) else os.urandom(12).hex()) + ".jpg"
    with _add_lock:  # the phone sends the same photo again when it got no answer: it is kept once
        old = c.execute("SELECT id FROM unit_photos WHERE unit_id=? AND stored=?", (uid, stored)).fetchone()
        if old:
            fid = old["id"]
        else:
            if keep:
                with open(os.path.join(folder, stored), "wb") as out:
                    out.write(data)
            else:
                im.save(os.path.join(folder, stored), "JPEG", quality=90)
            # an earlier try for this side that was never saved. Not one taken for another side that belongs here
            for p in c.execute("SELECT * FROM unit_photos WHERE unit_id=? AND side=? AND ok=0 AND asked IN ('',?)", (uid, side, side)).fetchall():
                photo_drop(c, p)
            # a number is never used twice: the PC may still be working on the photo that was just replaced
            fid = max(int(get_setting(c, "last_photo_id", 0)), c.execute("SELECT COALESCE(MAX(id), 0) FROM unit_photos").fetchone()[0]) + 1
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('last_photo_id', ?)", (str(fid),))
            c.execute("""INSERT INTO unit_photos(id, unit_id, side, stored, w, h, f, pose, how, ok, uploaded_by, uploaded_at, other)
                         VALUES (?,?,?,?,?,?,?,'null','wait',0,?,?,'')""", (fid, uid, side, stored, *im.size, f, w, now()))
            c.commit()
            place_later(fid, 0)
    return jsonify({**photo_payload(c, uid), "new": fid})


@app.patch("/api/unitphotos/<int:fid>")
def save_unit_photo(fid):
    w = need_worker(body())
    c = db()
    p = photo_row(c, fid)
    u = photo_unit(c, p["unit_id"])
    if p["how"] == "wait":
        raise ApiError("The PC is still placing this photo. Please wait a moment.")
    if p["ok"]:  # the phone asks again when it got no answer
        return jsonify(photo_payload(c, u["id"]))
    if photo_blocked(c, u, p):
        raise ApiError(f"This photo shows another unit: {p['other']}. It cannot be saved for this unit.")
    # the older ones of this side. Not one still being worked on (it may turn out to be another side), or a newer one to look at
    for q in c.execute("""SELECT * FROM unit_photos WHERE unit_id=? AND side=? AND id<>? AND how<>'wait'
                          AND (ok=1 OR id<? OR pose<>'null')""", (u["id"], p["side"], fid, fid)).fetchall():
        photo_drop(c, q)
    c.execute("UPDATE unit_photos SET ok=1 WHERE id=?", (fid,))
    log(c, w, "Outside photo saved", p["side"].capitalize(), u["product"], u["serial"])
    changed()
    return jsonify(photo_payload(c, u["id"]))


@app.post("/api/unitphotos/<int:fid>/again")
def place_unit_photo_again(fid):
    """The PC could not work on the photo; the worker asks for another try."""
    need_worker(body())
    c = db()
    p = photo_row(c, fid)
    photo_unit(c, p["unit_id"])
    if c.execute("UPDATE unit_photos SET how='wait' WHERE id=? AND how='fault' AND ok=0", (fid,)).rowcount:
        c.commit()
        _tries.pop(fid, None)
        place_later(fid, 0)
    return jsonify(photo_payload(c, p["unit_id"]))


@app.delete("/api/unitphotos/<int:fid>")
def delete_unit_photo(fid):
    w = need_worker(body())
    c = db()
    p = photo_row(c, fid)
    u = photo_unit(c, p["unit_id"])
    photo_drop(c, p)
    if p["ok"]:
        log(c, w, "Outside photo removed", p["side"].capitalize(), u["product"], u["serial"])
    changed()
    return jsonify(photo_payload(c, u["id"]))


@app.get("/api/unitphotos/<int:fid>")
def get_unit_photo(fid):
    p = photo_row(db(), fid)
    folder, name = os.path.join(FILES, str(p["unit_id"])), p["stored"]
    for kind in PHOTO_SIZES:
        if request.args.get(kind):
            name = photo_small(folder, name, kind)
            break
    r = send_from_directory(folder, name, mimetype="image/jpeg")
    r.headers["Cache-Control"] = "private, max-age=31536000, immutable"  # a photo never changes: a new one gets a new number
    return r


# ---------------------------------------------------------------- shipping sets
# At the final stage one Battery + one UPS + one LCD + one Cradle are packed together as a set and shipped.
def set_detail(c, sid):
    ss = c.execute("SELECT * FROM ship_sets WHERE id=?", (sid,)).fetchone()
    if not ss:
        raise ApiError("Set not found.", 404)
    units = rows(c.execute("""SELECT id, product, serial, status, state, done_count, total_count, next_step, fail_step
                              FROM units WHERE set_id=? ORDER BY product""", (sid,)))
    files = rows(c.execute("SELECT id, name, size, mime, uploaded_by, uploaded_at FROM set_files WHERE set_id=? ORDER BY id", (sid,)))
    return {**dict(ss), "units": units, "files": files, "serial_check": set_serial_check(c, sid, units, files),
            "last_soc": last_test_soc(c, files), "ship_soc_max": SHIP_SOC_MAX, "batch": batch_brief(c, ss["batch_id"])}


SHIP_SOC_MAX = float(CONFIG.get("ship_soc_max", 30))  # battery must be discharged to this % (or lower) before shipping


def last_test_soc(c, files):
    """The last battery SOC reading in the set's newest cycle test file (a hint for the discharge check)."""
    best = None
    for f in files:
        if not is_csv_name(f["name"]):
            continue
        try:
            d = cycle_data(c.execute("SELECT * FROM set_files WHERE id=?", (f["id"],)).fetchone())
        except Exception:
            continue
        if d.get("points") and (best is None or d["end"] > best["at"]):
            best = {"soc": d["points"][-1][1], "at": d["end"], "file": f["name"]}
    return best


@app.post("/api/sets/<int:sid>/discharge")
def set_discharge(sid):
    """Tick 'battery discharged to 30%' for a set: the measured SOC, optionally confirmed by scanning the battery QR."""
    d = body()
    w = need_worker(d)
    c = db()
    ss = set_detail(c, sid)
    bat = next((u for u in ss["units"] if u["product"] == "BATTERY"), None)
    if not bat:
        raise ApiError("Pack the battery into this set first.")
    try:
        soc = float(str(d.get("soc", "")).replace("%", "").strip())
    except ValueError:
        raise ApiError("Enter the battery % you measured (a number, for example 30).")
    if not 0 <= soc <= 100:
        raise ApiError("The battery % must be between 0 and 100.")
    if soc > SHIP_SOC_MAX:
        raise ApiError(f"{soc:g}% is too high: discharge the battery to {SHIP_SOC_MAX:g}% or lower before shipping.")
    scanned = (d.get("serial") or "").strip()
    if scanned and scanned.upper() != bat["serial"].upper():
        raise ApiError(f"{scanned} is not the battery in this set. This set's battery is {bat['serial']}.")
    c.execute("UPDATE ship_sets SET dis_soc=?, dis_by=?, dis_at=?, dis_scanned=? WHERE id=?",
              (f"{soc:g}", w, now(), "1" if scanned else "", sid))
    log(c, w, "Battery discharged for shipping",
        f"{ss['set_no']} - battery at {soc:g}%" + (" (battery QR scanned)" if scanned else ""), "BATTERY", bat["serial"])
    changed()
    return jsonify(set_detail(c, sid))


@app.delete("/api/sets/<int:sid>/discharge")
def set_discharge_undo(sid):
    d = body()
    w = need_worker(d)
    c = db()
    ss = set_detail(c, sid)
    if not ss.get("dis_at"):
        raise ApiError("The discharge check is not ticked.")
    c.execute("UPDATE ship_sets SET dis_soc='', dis_by='', dis_at='', dis_scanned='' WHERE id=?", (sid,))
    reason = (d.get("reason") or "").strip()
    log(c, w, "Discharge check un-ticked", ss["set_no"] + (f" - {reason}" if reason else ""))
    changed()
    return jsonify(set_detail(c, sid))


def get_open_set(c, sid):
    ss = set_detail(c, sid)
    if ss["status"] != "Packing":
        raise ApiError(f"Set {ss['set_no']} is already shipped and cannot be changed.")
    return ss


@app.get("/api/sets")
def list_sets():
    c = db()
    where, args = ["1=1"], []
    if request.args.get("status"):
        where.append("status=?"); args.append(request.args["status"])
    bid = view_batch_id(c)
    if bid:
        where.append("batch_id=?"); args.append(bid)
    q = f"SELECT id FROM ship_sets WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 500"
    return jsonify([set_detail(c, r["id"]) for r in c.execute(q, args).fetchall()])


def clean_set_name(c, name, sid=None):
    """A set name typed by a worker: trimmed, at most 60 characters, not used by another set."""
    name = " ".join((name or "").split())[:60]
    if name and c.execute("SELECT 1 FROM ship_sets WHERE set_no=? COLLATE NOCASE AND id IS NOT ?", (name, sid)).fetchone():
        raise ApiError(f"There is already a set named '{name}'. Please use another name.")
    return name


def clean_set_serial(c, serial, sid=None):
    """The set's own serial number: must not belong to another set or to a unit."""
    serial = (serial or "").strip()[:80]
    if not serial:
        return ""
    other = c.execute("SELECT set_no FROM ship_sets WHERE serial=? AND id IS NOT ?", (serial, sid)).fetchone()
    if other:
        raise ApiError(f"Serial number {serial} is already used by set {other['set_no']}.")
    u = c.execute("SELECT p.name FROM units u JOIN products p ON p.code=u.product WHERE u.serial=?", (serial,)).fetchone()
    if u:
        raise ApiError(f"{serial} is the serial number of a {u['name']} unit, not a set. "
                       "To pack the unit, use 'Scan QR' or 'Choose from list' in its product box.")
    return serial


@app.post("/api/sets")
def create_set():
    d = body()
    w = need_worker(d)
    c = db()
    prefix = "SET-" + dt.date.today().strftime("%y%m%d") + "-"
    n = c.execute("SELECT COUNT(*) FROM ship_sets WHERE set_no LIKE ?", (prefix + "%",)).fetchone()[0] + 1
    while c.execute("SELECT 1 FROM ship_sets WHERE set_no=?", (f"{prefix}{n:02d}",)).fetchone():
        n += 1
    set_no = clean_set_name(c, d.get("name")) or f"{prefix}{n:02d}"
    cur = c.execute("INSERT INTO ship_sets(set_no, serial, remark, created_by, created_at, batch_id) VALUES(?,?,?,?,?,?)",
                    (set_no, clean_set_serial(c, d.get("serial")), (d.get("remark") or "").strip(), w, now(),
                     current_batch(c)["id"]))
    log(c, w, "Set created", set_no)
    changed()
    return jsonify(set_detail(c, cur.lastrowid))


@app.get("/api/sets/<int:sid>")
def get_set(sid):
    return jsonify(set_detail(db(), sid))


@app.patch("/api/sets/<int:sid>")
def edit_set(sid):
    d = body()
    w = need_worker(d)
    c = db()
    ss = set_detail(c, sid)
    if "name" in d:
        name = clean_set_name(c, d["name"], sid)
        if not name:
            raise ApiError("Please enter a name for the set.")
        if name != ss["set_no"]:
            c.execute("UPDATE ship_sets SET set_no=? WHERE id=?", (name, sid))
            log(c, w, "Set renamed", f"{ss['set_no']} → {name}")
            changed()
    if "serial" in d:
        ser = clean_set_serial(c, d["serial"], sid)
        if ser != (ss.get("serial") or ""):
            c.execute("UPDATE ship_sets SET serial=? WHERE id=?", (ser, sid))
            log(c, w, "Set serial no. " + ("set" if ser else "cleared"), f"{ss['set_no']}: {ser or ss.get('serial')}")
            changed()
    if "remark" in d:
        c.execute("UPDATE ship_sets SET remark=? WHERE id=?", ((d["remark"] or "").strip(), sid))
        log(c, w, "Set edited", f"{ss['set_no']}: remark")
        changed()
    return jsonify(set_detail(c, sid))


@app.delete("/api/sets/<int:sid>")
def delete_set(sid):
    d = body()
    w = need_worker(d)
    c = db()
    ss = get_open_set(c, sid)
    c.execute("UPDATE units SET set_id=NULL WHERE set_id=?", (sid,))
    c.execute("DELETE FROM ship_sets WHERE id=?", (sid,))
    c.execute("DELETE FROM set_files WHERE set_id=?", (sid,))
    import shutil
    shutil.rmtree(os.path.join(FILES, f"set-{sid}"), ignore_errors=True)
    log(c, w, "Set deleted", ss["set_no"], batch=ss["batch"]["id"] if ss.get("batch") else None)
    changed()
    return jsonify({"ok": True})


@app.get("/api/sets/available")
def set_available():
    """Units of a product (not scrapped / shipped). Units not in any set come first (Completed first,
    failed ones last, marked); units already packed in another set are listed after them with that set's
    name, so the worker is warned instead of not finding them."""
    c = db()
    return jsonify(rows(c.execute(
        """SELECT u.id, u.product, u.serial, u.status, u.fail_step, u.completed_at, u.updated_at,
                  ss.id AS in_set_id, ss.set_no AS in_set_no, b.name AS batch_name, b.status AS batch_status, u.batch_id
           FROM units u LEFT JOIN ship_sets ss ON ss.id = u.set_id LEFT JOIN batches b ON b.id = u.batch_id
           WHERE u.product=? AND u.state='active'
           ORDER BY u.set_id IS NOT NULL, b.status='Closed', u.status='Failed', u.status='Completed' DESC, COALESCE(u.completed_at, u.updated_at) DESC, u.serial
           LIMIT 800""", (request.args.get("product", ""),))))


@app.post("/api/sets/<int:sid>/units")
def set_add_unit(sid):
    d = body()
    w = need_worker(d)
    c = db()
    ss = get_open_set(c, sid)
    if d.get("unit_id"):
        u = c.execute("SELECT * FROM units WHERE id=?", (d["unit_id"],)).fetchone()
    else:
        u = c.execute("SELECT * FROM units WHERE serial=?", ((d.get("serial") or "").strip(),)).fetchone()
    if not u:
        raise ApiError(f"{(d.get('serial') or '').strip()} is not in the system. Register it under its product first.")
    pname = c.execute("SELECT name FROM products WHERE code=?", (u["product"],)).fetchone()["name"]
    if d.get("product") and d["product"] != u["product"]:  # scanned from a product slot: must be that product
        want = c.execute("SELECT name FROM products WHERE code=?", (d["product"],)).fetchone()
        raise ApiError(f"{u['serial']} is a {pname}, not a {want['name'] if want else d['product']}.")
    old = None  # replacing a unit already in the set (e.g. one that failed): the new one takes its place in one step
    if d.get("replace"):
        old = c.execute("SELECT * FROM units WHERE id=? AND set_id=?", (d["replace"], sid)).fetchone()
        if not old:
            raise ApiError("The unit being replaced is no longer in this set. Please refresh.")
        if old["product"] != u["product"]:
            want = c.execute("SELECT name FROM products WHERE code=?", (old["product"],)).fetchone()
            raise ApiError(f"{u['serial']} is a {pname}, not a {want['name'] if want else old['product']}.")
    if u["set_id"] == sid:
        return jsonify({**set_detail(c, sid), "added": None, "message": f"{pname} {u['serial']} is already in this set."})
    if u["set_id"]:
        other = c.execute("SELECT id, set_no FROM ship_sets WHERE id=?", (u["set_id"],)).fetchone()
        raise ApiError(f"{pname} {u['serial']} is already in set {other['set_no'] if other else '?'}.",
                       other_set={"id": other["id"], "set_no": other["set_no"]} if other else None,
                       unit={"product": pname, "serial": u["serial"]})
    if not c.execute("SELECT in_set FROM products WHERE code=?", (u["product"],)).fetchone()["in_set"]:
        raise ApiError(f"{pname} {u['serial']} is not part of a set (it is a record only).")
    if u["state"] != "active":
        raise ApiError(f"{pname} {u['serial']} is {u['status']} and cannot be packed.")
    have = c.execute("SELECT id, serial, status FROM units WHERE set_id=? AND product=?", (sid, u["product"])).fetchone()
    if have and not (old and have["id"] == old["id"]):
        if have["status"] == "Failed":
            raise ApiError(f"This set has a failed {pname} ({have['serial']}). Press 'Replace' on it to put this one in its place.")
        raise ApiError(f"This set already has a {pname} ({have['serial']}). Remove it first to change it.")
    if u["batch_id"] != ss["batch_id"]:  # a unit left over from another batch
        ub = c.execute("SELECT name, status FROM batches WHERE id=?", (u["batch_id"],)).fetchone()
        if ub and ub["status"] == "Closed":
            raise ApiError(f"{pname} {u['serial']} belongs to {ub['name']}, which is closed. Open the unit and press "
                           "'Move to' first.")
        if not d.get("move_ok"):  # ask before a unit changes batch
            raise ApiError(f"{pname} {u['serial']} is in {ub['name'] if ub else 'another batch'}, not {ss['batch']['name']}.",
                           other_batch={"from": ub["name"] if ub else "?", "to": ss["batch"]["name"]},
                           unit={"product": pname, "serial": u["serial"]})
        c.execute("UPDATE units SET batch_id=? WHERE id=?", (ss["batch_id"], u["id"]))
        log(c, w, "Moved to batch", f"{ub['name'] if ub else '?'} → {ss['batch']['name']} (packed into {ss['set_no']})",
            u["product"], u["serial"])
    if old:
        c.execute("UPDATE units SET set_id=NULL, updated_at=?, updated_by=? WHERE id=?", (now(), w, old["id"]))
        log(c, w, "Replaced in set", f"{ss['set_no']} · replaced by {u['serial']}", old["product"], old["serial"])
    c.execute("UPDATE units SET set_id=?, updated_at=?, updated_by=? WHERE id=?", (sid, now(), w, u["id"]))
    log(c, w, "Packed into set", f"{ss['set_no']} · replacing {old['serial']}" if old else ss["set_no"], u["product"], u["serial"])
    auto_tick_cycle_test(c, sid, w, unit_ids={u["id"]})
    changed()
    return jsonify({**set_detail(c, sid), "added": {"product": u["product"], "serial": u["serial"], "name": pname}})


@app.delete("/api/sets/<int:sid>/units/<int:uid>")
def set_remove_unit(sid, uid):
    d = body()
    w = need_worker(d)
    c = db()
    ss = get_open_set(c, sid)
    u = c.execute("SELECT * FROM units WHERE id=? AND set_id=?", (uid, sid)).fetchone()
    if not u:
        raise ApiError("That unit is not in this set.")
    c.execute("UPDATE units SET set_id=NULL, updated_at=?, updated_by=? WHERE id=?", (now(), w, uid))
    log(c, w, "Removed from set", ss["set_no"], u["product"], u["serial"])
    changed()
    return jsonify(set_detail(c, sid))


@app.post("/api/sets/<int:sid>/ship")
def ship_set(sid):
    d = body()
    w = need_worker(d)
    c = db()
    ss = get_open_set(c, sid)
    ref = (d.get("ship_ref") or "").strip()
    if not ref:
        raise ApiError("Please enter the DO / invoice number.")
    products = c.execute("SELECT code, name FROM products WHERE in_set=1 ORDER BY sort").fetchall()
    have = {u["product"]: u for u in ss["units"]}
    missing = [p["name"] for p in products if p["code"] not in have]
    if missing:
        raise ApiError("The set is not complete. Missing: " + ", ".join(missing) + ".")
    bad = [f"{u['serial']} ({u['status']})" for u in ss["units"] if u["state"] != "active"]
    if bad:
        raise ApiError("These units cannot be shipped: " + ", ".join(bad) + ".")
    t = now()
    for u in ss["units"]:
        c.execute("UPDATE units SET state='shipped', ship_ref=?, shipped_at=?, updated_at=?, updated_by=? WHERE id=?",
                  (ref, t, t, w, u["id"]))
        refresh_unit(c, u["id"])
        log(c, w, "Shipped", f"set {ss['set_no']}, ref {ref}", u["product"], u["serial"])
    c.execute("UPDATE ship_sets SET status='Shipped', ship_ref=?, shipped_by=?, shipped_at=? WHERE id=?", (ref, w, t, sid))
    log(c, w, "Set shipped", f"{ss['set_no']}, ref {ref}")
    changed()
    return jsonify(set_detail(c, sid))


# ---------------------------------------------------------------- inventory: parts and components in the store
PART_FIELDS = ("part_no", "name", "category", "unit", "location", "description")
PART_SORTS = {"name": "COALESCE(NULLIF(name,''), part_no) COLLATE NOCASE", "part_no": "part_no COLLATE NOCASE, COALESCE(NULLIF(name,''), part_no) COLLATE NOCASE",
              "low": "(min_qty IS NOT NULL AND qty<=min_qty) DESC, COALESCE(NULLIF(name,''), part_no) COLLATE NOCASE",
              "qty": "qty, COALESCE(NULLIF(name,''), part_no) COLLATE NOCASE", "updated": "COALESCE(updated_at, created_at) DESC"}


def num_out(v):
    return None if v is None else int(v) if float(v).is_integer() else round(v, 3)


def qty_in(v, what, allow_empty=False):
    v = str(v if v is not None else "").strip().replace(",", ".")
    if v == "" and allow_empty:
        return None
    try:
        x = float(v)
    except ValueError:
        raise ApiError(f"{what} must be a number.")
    if x < 0 or x > 1e9:
        raise ApiError(f"{what} cannot be below 0.")
    return round(x, 3)


def part_title(p):
    """What a part is called on the screen: its name; without one its part number, or the code on its sticker."""
    return p["name"] or p["part_no"] or f"SKP-{p['id']}"


def part_row(r, photo=None):
    d = dict(r)
    d["no_name"] = not d["name"]
    d["name"] = part_title(d)
    d["qty"], d["min_qty"] = num_out(d["qty"]), num_out(d["min_qty"])
    for k in ("size_len", "size_dia"):
        if k in d:
            d[k] = num_out(d[k])
    d["low"] = d["min_qty"] is not None and d["qty"] <= d["min_qty"]
    d["photo"] = photo
    return d


def get_part(c, pid):
    p = c.execute("SELECT * FROM parts WHERE id=? AND active=1", (pid,)).fetchone()
    if not p:
        raise ApiError("Part not found (it may have been removed).", 404)
    return p


def part_main_photo(c, pid):
    return c.execute(FIRST_PHOTO, (pid,)).fetchone()[0]


def same_parts(c, name, part_no, pid=None):
    """Other parts with this name (not allowed) and with this part number (allowed, but the worker is asked first).
    Both only when they are new for this part, so an older part can still be edited."""
    old = c.execute("SELECT name, part_no FROM parts WHERE id=?", (pid,)).fetchone() if pid else None
    def new(k, v):
        return bool(v) and not (old and (old[k] or "").lower() == v.lower())
    others = c.execute("SELECT * FROM parts WHERE active=1 AND id IS NOT ? ORDER BY name COLLATE NOCASE", (pid,)).fetchall()
    return ([p for p in others if p["name"].strip().lower() == name.lower()] if new("name", name) else [],
            [p for p in others if (p["part_no"] or "").lower() == part_no.lower()] if new("part_no", part_no) else [])


def clean_part(c, d, pid=None):
    f = {k: " ".join(str(d.get(k) or "").split()) for k in PART_FIELDS if k != "description"}
    f["description"] = str(d.get("description") or "").strip()[:2000]
    f["name"], f["part_no"] = f["name"][:120], f["part_no"][:60]
    f["category"], f["location"], f["unit"] = f["category"][:60], f["location"][:80], (f["unit"] or "pcs")[:20]
    same_name, same_no = same_parts(c, f["name"], f["part_no"], pid)
    if same_name:
        raise ApiError(f"The name {same_name[0]['name']} is already in the inventory. Please use another name.")
    if same_no and not d.get("same_no_ok"):
        raise ApiError(f"Part number {f['part_no']} is already used by {part_title(same_no[0])}.", 409)
    if f["part_no"] and (c.execute("SELECT 1 FROM products WHERE item_no=? COLLATE NOCASE AND item_no<>''", (f["part_no"],)).fetchone()
                         or c.execute("SELECT 1 FROM bom_groups WHERE item_no=? COLLATE NOCASE AND active=1 AND item_no<>''", (f["part_no"],)).fetchone()):
        raise ApiError(f"{f['part_no']} is the number of a product, not a part.")
    f["min_qty"] = qty_in(d.get("min_qty"), "Low-stock level", allow_empty=True)
    f["size_len"] = qty_in(d.get("size_len"), "Length", allow_empty=True)
    f["size_dia"] = qty_in(d.get("size_dia"), "Diameter / width", allow_empty=True)
    return f


def part_label(p):
    return f"{p['part_no']} {p['name']}".strip() or part_title(p)


def part_move(c, w, p, delta, reason, action, unit_id=None, allow_negative=False):
    new = round((p["qty"] or 0) + delta, 3)
    if new < 0 and not allow_negative:
        raise ApiError(f"Only {num_out(p['qty'])} {p['unit']} in stock - cannot take out {num_out(-delta)}.")
    c.execute("UPDATE parts SET qty=?, updated_by=?, updated_at=? WHERE id=?", (new, w, now(), p["id"]))
    c.execute("INSERT INTO part_moves(part_id, delta, qty_after, reason, worker, at, unit_id) VALUES(?,?,?,?,?,?,?)",
              (p["id"], delta, new, reason, w, now(), unit_id))
    sign = "+" if delta >= 0 else ""
    log(c, w, action, f"{part_label(p)}: {sign}{num_out(delta)} {p['unit']} -> {num_out(new)}" + (f" ({reason})" if reason else ""))
    return new


@app.get("/api/parts")
def list_parts():
    """Parts in the store, with what the filters can choose from."""
    c = db()
    where, args = ["active=1"], []
    if request.args.get("q"):
        q = f"%{request.args['q'].strip()}%"
        where.append("(name LIKE ? OR part_no LIKE ? OR location LIKE ? OR description LIKE ? OR category LIKE ?)")
        args += [q] * 5
    for k in ("category", "location"):
        if request.args.get(k):
            where.append(f"{k}=?"); args.append(request.args[k])
    if request.args.get("low"):
        where.append("min_qty IS NOT NULL AND qty<=min_qty")
    used = {}  # part -> the products it is used in
    for r in c.execute("""SELECT b.part_id, b.product, b.qty, COALESCE(pr.name, g.name) AS name FROM bom b JOIN parts p ON p.id=b.part_id AND p.active=1
                           LEFT JOIN products pr ON pr.code=b.product LEFT JOIN bom_groups g ON g.code=b.product AND g.active=1
                           WHERE COALESCE(pr.name, g.name) IS NOT NULL ORDER BY pr.sort IS NULL, pr.sort, g.name COLLATE NOCASE"""):
        used.setdefault(r["part_id"], []).append({"product": r["product"], "name": r["name"], "qty": num_out(r["qty"])})
    order = PART_SORTS.get(request.args.get("sort"), PART_SORTS["name"])
    photos = {r[0]: r[1] for r in c.execute("SELECT part_id, id, MIN(COALESCE(pos, id)) FROM part_photos WHERE ref=0 GROUP BY part_id")}
    parts = [part_row(r, photos.get(r["id"])) for r in
             c.execute(f"SELECT * FROM parts WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 5000", args)]
    for p in parts:
        p["used_in"] = used.get(p["id"], [])
    products = {}  # the buttons above the list: each product with how many parts it has
    for lst in used.values():
        for x in lst:
            products.setdefault(x["product"], {"product": x["product"], "name": x["name"], "n": 0})["n"] += 1
    order_of = [r["code"] for r in c.execute("SELECT code FROM products ORDER BY sort")]
    products = sorted(products.values(), key=lambda x: (order_of.index(x["product"]) if x["product"] in order_of else 999, x["name"].lower()))
    want = request.args.get("product")
    if want:  # '-' = parts that are in no product yet
        parts = [p for p in parts if (not p["used_in"] if want == "-" else any(x["product"] == want for x in p["used_in"]))]
    facet = lambda k: [r[0] for r in c.execute(f"SELECT DISTINCT {k} FROM parts WHERE active=1 AND {k}<>'' ORDER BY {k} COLLATE NOCASE")]
    return jsonify({"parts": parts, "products": products,
                    "no_product": c.execute("SELECT COUNT(*) FROM parts WHERE active=1").fetchone()[0] - len(used), "categories": facet("category"), "locations": facet("location"),
                    "units": sorted({"pcs", "m", "kg", "box", "roll", "set", *facet("unit")}),
                    "low_parts": [part_row(r) for r in c.execute("""SELECT * FROM parts WHERE active=1 AND min_qty IS NOT NULL
                                    AND qty<=min_qty ORDER BY qty / (min_qty + 1), name COLLATE NOCASE""")],
                    "total": c.execute("SELECT COUNT(*) FROM parts WHERE active=1").fetchone()[0],
                    "low": c.execute("SELECT COUNT(*) FROM parts WHERE active=1 AND min_qty IS NOT NULL AND qty<=min_qty").fetchone()[0]})


def part_payload(c, pid):
    p = get_part(c, pid)
    photos = rows(c.execute("SELECT id, name, size, uploaded_by, uploaded_at, stored FROM part_photos WHERE part_id=? AND ref=0 ORDER BY COALESCE(pos, id)", (pid,)))
    for ph in photos:
        ph["cut"] = bool(_orig_of(pid, ph.pop("stored")))
    moves = rows(c.execute("SELECT * FROM part_moves WHERE part_id=? ORDER BY id DESC LIMIT 200", (pid,)))
    for m in moves:
        m["delta"], m["qty_after"] = num_out(m["delta"]), num_out(m["qty_after"])
    learned = c.execute("SELECT COUNT(*) FROM part_photos WHERE part_id=? AND ref=1", (pid,)).fetchone()[0]
    used = rows(c.execute("""SELECT b.product, COALESCE(pr.name, g.name) AS name, b.qty FROM bom b
                             LEFT JOIN products pr ON pr.code=b.product LEFT JOIN bom_groups g ON g.code=b.product AND g.active=1
                             WHERE b.part_id=? AND COALESCE(pr.name, g.name) IS NOT NULL ORDER BY pr.sort IS NULL, pr.sort, g.name""", (pid,)))
    for x in used:
        x["qty"] = num_out(x["qty"])
    return {"part": part_row(p, photos[0]["id"] if photos else None), "photos": photos, "moves": moves, "learned": learned,
            "used_in": used, "code": part_code(p)}


@app.get("/api/partmoves")
def part_moves_list():
    """Everything taken in and out of the store, newest first (the In / Out list of the inventory)."""
    c = db()
    a = request.args
    where, args = ["1=1"], []
    if a.get("dir") in ("in", "out"):
        where.append("m.delta>0" if a["dir"] == "in" else "m.delta<0")
    if a.get("worker"):
        where.append("m.worker=?"); args.append(a["worker"])
    if a.get("date"):
        where.append("m.at LIKE ?"); args.append(a["date"] + "%")
    if (a.get("q") or "").strip():
        where.append("(p.name LIKE ? OR p.part_no LIKE ? OR m.reason LIKE ? OR m.worker LIKE ?)"); args += [f"%{a['q'].strip()}%"] * 4
    n = min(max(a.get("limit", 50, type=int), 1), 5000)
    got = c.execute(f"""SELECT m.id, m.part_id, m.delta, m.qty_after, m.reason, m.worker, m.at, p.name, p.part_no, p.unit, p.active,
                        (SELECT f.id FROM part_photos f WHERE f.part_id=p.id AND f.ref=0 ORDER BY COALESCE(f.pos, f.id) LIMIT 1) AS photo
                        FROM part_moves m JOIN parts p ON p.id=m.part_id WHERE {' AND '.join(where)} ORDER BY m.id DESC LIMIT ?""", args + [n + 1]).fetchall()
    moves = [{**dict(r), "delta": num_out(r["delta"]), "qty_after": num_out(r["qty_after"]), "no_name": not r["name"],
              "name": r["name"] or r["part_no"] or f"SKP-{r['part_id']}"} for r in got[:n]]
    return jsonify({"moves": moves, "more": len(got) > n,
                    "workers": [r[0] for r in c.execute("SELECT DISTINCT worker FROM part_moves WHERE worker<>'' ORDER BY worker COLLATE NOCASE")]})


@app.get("/api/parts/check")
def check_part():
    """Before saving a part: is the name taken (not allowed), or the part number shared (the worker is asked)?"""
    c = db()
    name, no = (" ".join((request.args.get(k) or "").split()) for k in ("name", "part_no"))
    a, b = same_parts(c, name[:120], no[:60], request.args.get("id", type=int))
    return jsonify({"same_name": [part_row(p, part_main_photo(c, p["id"])) for p in a], "same_no": [part_row(p, part_main_photo(c, p["id"])) for p in b]})


@app.get("/api/parts/<int:pid>")
def part_detail(pid):
    return jsonify(part_payload(db(), pid))


@app.post("/api/parts")
def add_part():
    d = body()
    w = need_worker(d)
    c = db()
    f = clean_part(c, d)
    qty = qty_in(d.get("qty") or 0, "Quantity")
    cur = c.execute(f"""INSERT INTO parts({', '.join(f)}, qty, created_by, created_at, updated_by, updated_at)
                        VALUES({', '.join('?' * len(f))}, 0, ?, ?, ?, ?)""", (*f.values(), w, now(), w, now()))
    p = get_part(c, cur.lastrowid)
    log(c, w, "Part added", part_label(p) + (f" @ {p['location']}" if p["location"] else ""))
    if qty:
        part_move(c, w, p, qty, "starting stock", "Stock in")
    changed()
    return jsonify(part_payload(c, cur.lastrowid))


@app.patch("/api/parts/<int:pid>")
def edit_part(pid):
    d = body()
    w = need_worker(d)
    c = db()
    old = get_part(c, pid)
    f = clean_part(c, {**dict(old), **d}, pid)
    NUM = ("min_qty", "size_len", "size_dia")
    show = lambda k, v: "" if v is None else num_out(v) if k in NUM else v
    diff = [f"{k}: '{show(k, old[k])}' -> '{show(k, v)}'" for k, v in f.items()
            if (old[k] if k not in NUM else num_out(old[k])) != (v if k not in NUM else num_out(v))]
    if diff:
        c.execute(f"UPDATE parts SET {', '.join(k + '=?' for k in f)}, updated_by=?, updated_at=? WHERE id=?",
                  (*f.values(), w, now(), pid))
        log(c, w, "Part edited", f"{part_label(old)}: " + "; ".join(diff)[:500])
        changed()
    return jsonify(part_payload(c, pid))


@app.post("/api/parts/<int:pid>/stock")
def part_stock(pid):
    """Stock in (+), stock out (-) or a count (set the exact number found on the shelf)."""
    d = body()
    w = need_worker(d)
    c = db()
    p = get_part(c, pid)
    reason = str(d.get("reason") or "").strip()[:200]
    kind = d.get("kind")
    if kind == "count":
        n = qty_in(d.get("qty"), "Quantity counted")
        if n == round(p["qty"] or 0, 3):
            raise ApiError(f"The stock is already {num_out(n)} {p['unit']}.")
        part_move(c, w, p, round(n - (p["qty"] or 0), 3), reason or "counted", "Stock counted")
    else:
        n = qty_in(d.get("qty"), "Quantity")
        if not n:
            raise ApiError("Enter how many.")
        if kind == "out" and not reason:
            raise ApiError("Please write what it is used for (e.g. a unit serial, a set, or 'scrap').")
        part_move(c, w, p, n if kind == "in" else -n, reason, "Stock in" if kind == "in" else "Stock out")
    changed()
    return jsonify(part_payload(c, pid))


@app.delete("/api/parts/<int:pid>")
def remove_part(pid):
    """Taken out of the inventory list. Its history stays in the Activity Log."""
    d = body()
    w = need_worker(d)
    c = db()
    p = get_part(c, pid)
    c.execute("UPDATE parts SET active=0, updated_by=?, updated_at=? WHERE id=?", (w, now(), pid))
    c.execute("DELETE FROM bom WHERE part_id=?", (pid,))
    log(c, w, "Part removed", f"{part_label(p)} ({num_out(p['qty'])} {p['unit']} in stock)" + (f": {d['reason']}" if d.get("reason") else ""))
    changed()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- parts list per product (what one unit is made of)
def bom_lines(c, product):
    return [{**part_row(r), "per_unit": num_out(r["per_unit"]),
             "photo": c.execute(FIRST_PHOTO, (r["id"],)).fetchone()[0]}
            for r in c.execute("""SELECT p.*, b.qty AS per_unit FROM bom b JOIN parts p ON p.id=b.part_id
                                  WHERE b.product=? AND p.active=1 ORDER BY p.name COLLATE NOCASE""", (product,))]


def bom_info(c, product):
    """The parts list of a product and how many more units the stock is enough for."""
    lines = bom_lines(c, product)
    can = None
    for ln in lines:
        n = int(max(0, ln["qty"] or 0) // ln["per_unit"]) if ln["per_unit"] else None
        ln["enough_for"] = n
        if n is not None:
            can = n if can is None else min(can, n)
    limit = [ln["name"] for ln in lines if ln["enough_for"] is not None and ln["enough_for"] == can]
    pr = c.execute("SELECT code, name, bom_step, item_no FROM products WHERE code=?", (product,)).fetchone()
    st = c.execute("SELECT id, name FROM steps WHERE id=? AND active=1", (pr["bom_step"],)).fetchone() if pr and pr["bom_step"] else None
    grp = None if pr else c.execute("SELECT * FROM bom_groups WHERE code=?", (product,)).fetchone()
    return {"product": product, "name": pr["name"] if pr else grp["name"] if grp else product, "lines": lines, "can_build": can,
            "limited_by": limit, "step": dict(st) if st else None, "own": not pr,
            "item_no": (pr or grp)["item_no"] if (pr or grp) else ""}


def item_no_taken(c, no, code=None):
    """A product number must not be used by another product, kit or part (scanning it must find one thing)."""
    if not no:
        return
    hit = c.execute("SELECT name FROM products WHERE item_no=? COLLATE NOCASE AND code<>?", (no, code or "")).fetchone() or \
        c.execute("SELECT name FROM bom_groups WHERE item_no=? COLLATE NOCASE AND active=1 AND code<>?", (no, code or "")).fetchone()
    if hit:
        raise ApiError(f"{no} is already the number of {hit['name']}.")
    if c.execute("SELECT 1 FROM parts WHERE part_no=? COLLATE NOCASE AND active=1", (no,)).fetchone():
        raise ApiError(f"{no} is already a part number in the inventory.")


def bom_owner(c, code):
    """A production product, or a product / kit the workers made for the parts lists. Returns its name."""
    pr = c.execute("SELECT name FROM products WHERE code=?", (code,)).fetchone()
    if pr:
        return pr["name"], True
    g = c.execute("SELECT name FROM bom_groups WHERE code=? AND active=1", (code,)).fetchone()
    if not g:
        raise ApiError("That product is not in the list any more.", 404)
    return g["name"], False


@app.get("/api/bom")
def get_bom():
    c = db()
    if request.args.get("product"):
        return jsonify(bom_info(c, request.args["product"]))
    codes = [p["code"] for p in c.execute("SELECT code FROM products ORDER BY sort")] + \
            [g["code"] for g in c.execute("SELECT code FROM bom_groups WHERE active=1 ORDER BY name COLLATE NOCASE")]
    return jsonify([bom_info(c, code) for code in codes])


@app.post("/api/bomgroups")
def add_bom_group():
    """Workers add their own product or kit (e.g. a new model, a repair kit) to give it a parts list."""
    d = body()
    w = need_worker(d)
    c = db()
    name = " ".join(str(d.get("name") or "").split())[:60]
    if not name:
        raise ApiError("Please enter a name.")
    if c.execute("SELECT 1 FROM products WHERE name=? COLLATE NOCASE", (name,)).fetchone() or \
            c.execute("SELECT 1 FROM bom_groups WHERE name=? AND active=1", (name,)).fetchone():
        raise ApiError(f"There is already a product called {name}.")
    n = c.execute("SELECT COUNT(*) FROM bom_groups").fetchone()[0] + 1
    while c.execute("SELECT 1 FROM bom_groups WHERE code=?", (f"G{n}",)).fetchone():
        n += 1
    no = " ".join(str(d.get("item_no") or "").split())[:60]
    item_no_taken(c, no)
    c.execute("INSERT INTO bom_groups(code, name, item_no, created_by, created_at) VALUES(?,?,?,?,?)", (f"G{n}", name, no, w, now()))
    log(c, w, "Parts list added", f"{name} (own product / kit)")
    changed()
    return jsonify(bom_info(c, f"G{n}"))


@app.delete("/api/bomgroups/<code>")
def remove_bom_group(code):
    d = body()
    w = need_worker(d)
    c = db()
    name, real = bom_owner(c, code)
    if real:
        raise ApiError("Production products cannot be removed here.")
    c.execute("UPDATE bom_groups SET active=0 WHERE code=?", (code,))
    c.execute("DELETE FROM bom WHERE product=?", (code,))
    log(c, w, "Parts list removed", name)
    changed()
    return jsonify({"ok": True})


@app.post("/api/parts/<int:pid>/usedin")
def part_used_in(pid):
    """From a part's page: put it in a product's parts list (or change / remove it: qty 0)."""
    d = body()
    w = need_worker(d)
    c = db()
    p = get_part(c, pid)
    code = str(d.get("product") or "")
    name, _ = bom_owner(c, code)
    q = qty_in(d.get("qty") or 0, "How many per unit")
    was = c.execute("SELECT qty FROM bom WHERE product=? AND part_id=?", (code, pid)).fetchone()
    if q == (was["qty"] if was else 0):
        return jsonify(part_payload(c, pid))
    if q:
        c.execute("INSERT OR REPLACE INTO bom(product, part_id, qty) VALUES(?,?,?)", (code, pid, q))
        log(c, w, "Parts list edited", f"{name}: {part_label(p)} " + (f"x{num_out(was['qty'])} -> " if was else "") + f"x{num_out(q)}")
    else:
        c.execute("DELETE FROM bom WHERE product=? AND part_id=?", (code, pid))
        log(c, w, "Parts list edited", f"{name}: -{part_label(p)}")
    changed()
    return jsonify(part_payload(c, pid))


@app.post("/api/bom/<code>/use")
def use_bom(code):
    """Take out the parts for N units at once (e.g. for an own kit, or when parts are not taken out by a step)."""
    d = body()
    w = need_worker(d)
    c = db()
    name, _ = bom_owner(c, code)
    try:
        n = int(d.get("count") or 0)
    except ValueError:
        n = 0
    if n < 1 or n > 100000:
        raise ApiError("Enter for how many units.")
    lines = bom_lines(c, code)
    if not lines:
        raise ApiError(f"{name} has no parts listed yet.")
    short = [f"{l['name']} (need {num_out(l['per_unit'] * n)}, have {l['qty']})" for l in lines if l["per_unit"] * n > (l["qty"] or 0)]
    if short:
        raise ApiError("Not enough in stock: " + "; ".join(short))
    why = str(d.get("reason") or "").strip()[:150]
    for l in lines:
        part_move(c, w, get_part(c, l["id"]), -l["per_unit"] * n, f"{n} x {name}" + (f": {why}" if why else ""), "Stock out")
    changed()
    return jsonify(bom_info(c, code))


@app.put("/api/bom/<product>")
def save_bom(product):
    d = body()
    w = need_worker(d)
    c = db()
    pname, real = bom_owner(c, product)
    pr = c.execute("SELECT * FROM products WHERE code=?", (product,)).fetchone() or {"name": pname, "bom_step": None}
    lines = {}
    for ln in d.get("lines") or []:
        pid = int(ln.get("part_id") or 0)
        p = get_part(c, pid)
        q = qty_in(ln.get("qty"), f"Quantity of {part_title(p)}")
        if not q:
            raise ApiError(f"Enter how many {part_title(p)} one {pr['name']} uses.")
        lines[pid] = q
    if "item_no" in d:
        no = " ".join(str(d.get("item_no") or "").split())[:60]
        item_no_taken(c, no, product)
        old_no = (c.execute("SELECT item_no FROM products WHERE code=?", (product,)).fetchone() if real else
                  c.execute("SELECT item_no FROM bom_groups WHERE code=?", (product,)).fetchone())["item_no"] or ""
        if no != old_no:
            c.execute(f"UPDATE {'products' if real else 'bom_groups'} SET item_no=? WHERE code=?", (no, product))
            log(c, w, "Product number", f"{pname}: '{old_no}' -> '{no}'", product if real else "")
    step = (d.get("step_id") or None) if real else None
    if step and not c.execute("SELECT 1 FROM steps WHERE id=? AND product=?", (step, product)).fetchone():
        raise ApiError("That step is not a step of this product.")
    old = {r["part_id"]: r["qty"] for r in c.execute("SELECT part_id, qty FROM bom WHERE product=?", (product,))}
    c.execute("DELETE FROM bom WHERE product=?", (product,))
    for pid, q in lines.items():
        c.execute("INSERT INTO bom(product, part_id, qty) VALUES(?,?,?)", (product, pid, q))
    if real:
        c.execute("UPDATE products SET bom_step=? WHERE code=?", (step, product))
    names = {r["id"]: part_label(r) for r in c.execute("SELECT * FROM parts")}
    changes = [f"+{names.get(k, k)} x{num_out(v)}" for k, v in lines.items() if k not in old] + \
              [f"-{names.get(k, k)}" for k in old if k not in lines] + \
              [f"{names.get(k, k)} x{num_out(old[k])} -> x{num_out(v)}" for k, v in lines.items() if k in old and old[k] != v]
    if step != pr["bom_step"]:
        sn = c.execute("SELECT name FROM steps WHERE id=?", (step,)).fetchone() if step else None
        changes.append(f"parts taken out automatically at: {sn['name'] if sn else 'never (only counted)'}")
    if changes:
        log(c, w, "Parts list edited", f"{pr['name']}: " + "; ".join(changes)[:600], product if real else "")
    changed()
    return jsonify(bom_info(c, product))


def bom_sync(c, w, u, s):
    """The product's chosen step was done for this unit: its parts leave the stock (once). The step is no longer
    done (un-ticked, or marked not needed): the parts go back. Stock may go below 0 - it then needs counting."""
    pr = c.execute("SELECT bom_step, name FROM products WHERE code=?", (u["product"],)).fetchone()
    if not pr or pr["bom_step"] != s["id"]:
        return
    rec = c.execute("SELECT done, result FROM records WHERE unit_id=? AND step_id=?", (u["id"], s["id"])).fetchone()
    done = bool(rec and rec["done"] and rec["result"] != "N/A")
    taken = {r["part_id"]: -r["n"] for r in c.execute(
        "SELECT part_id, SUM(delta) n FROM part_moves WHERE unit_id=? GROUP BY part_id HAVING SUM(delta) < 0", (u["id"],))}
    if done and not taken:
        for pid, q in c.execute("SELECT b.part_id, b.qty FROM bom b JOIN parts p ON p.id=b.part_id WHERE b.product=? AND p.active=1",
                                (u["product"],)).fetchall():
            part_move(c, w, get_part(c, pid), -q, f"{pr['name']} {u['serial']}: {s['name']}", "Stock out (auto)",
                      unit_id=u["id"], allow_negative=True)
    elif not done and taken:
        for pid, q in taken.items():
            p = c.execute("SELECT * FROM parts WHERE id=?", (pid,)).fetchone()
            if p:
                part_move(c, w, p, q, f"{pr['name']} {u['serial']}: {s['name']} un-ticked - parts back", "Stock in (auto)",
                          unit_id=u["id"], allow_negative=True)


# ---------------------------------------------------------------- QR labels for parts
def part_code(p):
    """What a part's QR label holds: its part number, or SKP-<id> when it has none."""
    return p["part_no"] or f"SKP-{p['id']}"


def qr_svg(text):
    import zxingcpp
    svg = zxingcpp.write_barcode_to_svg(zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode))
    svg = svg[svg.index("<svg"):]
    m = re.search(r'<svg[^>]*?width="(\d+)"[^>]*?height="(\d+)"', svg)
    if m and "viewBox" not in svg[:200]:  # let it grow to the size of the label, sharp edges
        w, h = m.group(1), m.group(2)
        svg = svg.replace(f'width="{w}"', "", 1).replace(f'height="{h}"', f'viewBox="0 0 {w} {h}" shape-rendering="crispEdges"', 1)
    return svg


@app.get("/labels")
def labels_page():
    """A page of QR labels to print: one per part (ids=1,2,3), name, part number and location under the code."""
    c = db()
    ids = [int(x) for x in (request.args.get("ids") or "").split(",") if x.strip().isdigit()][:500]
    copies = max(1, min(int(request.args.get("copies") or 1) if (request.args.get("copies") or "1").isdigit() else 1, 50))
    parts = [p for i in ids for p in [c.execute("SELECT * FROM parts WHERE id=? AND active=1", (i,)).fetchone()] if p]
    from html import escape as h
    shared = {(r[0] or "").lower() for r in c.execute("SELECT part_no FROM parts WHERE active=1 AND part_no<>'' GROUP BY part_no HAVING COUNT(*)>1")}
    qr_of = lambda p: f"SKP-{p['id']}" if (p["part_no"] or "").lower() in shared else part_code(p)  # a shared number: the QR says which part
    cells = "".join(f"""<div class="lb al"><div class="qr">{qr_svg(qr_of(p))}</div><div class="tx"><b>{h(part_title(p))}</b>
        {f'<span class="pn">{h(part_code(p))}</span>' if p['name'] else ''}{f'<span>{h(p["location"])}</span>' if p['location'] else ''}</div>
        <div class="do"><b>&#9888; SCAN, TAKE IN AND OUT QUANTITY</b></div></div>"""
                    for p in parts for _ in range(copies))
    for code in [x for x in (request.args.get("prods") or "").split(",") if x][:100]:  # product numbers
        pr = c.execute("SELECT name, item_no FROM products WHERE code=?", (code,)).fetchone() or \
            c.execute("SELECT name, item_no FROM bom_groups WHERE code=? AND active=1", (code,)).fetchone()
        if pr and pr["item_no"]:
            parts.append(pr)
            cells += "".join(f"""<div class="lb"><div class="qr">{qr_svg(pr['item_no'])}</div><div class="tx"><b>{h(pr['name'])}</b>
                <span class="pn">{h(pr['item_no'])}</span><span>Product</span></div></div>""" for _ in range(copies))
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Seakuda part labels</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:0;color:#111}}
.bar{{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:12px 16px;background:#f1f5f9;border-bottom:1px solid #ddd}}
.bar button,.bar select{{font:inherit;padding:8px 14px;border-radius:8px;border:1px solid #cbd5e1;background:#fff}}
.bar button.pri{{background:#2563eb;color:#fff;border-color:#2563eb;font-weight:600}}
.sheet{{display:grid;gap:0;padding:8mm}}
.lb{{display:flex;align-items:center;gap:3mm;border:1px dashed #bbb;padding:2mm;overflow:hidden;break-inside:avoid}}
.qr svg{{display:block;width:100%;height:100%}}
.tx{{display:flex;flex-direction:column;min-width:0;line-height:1.2}}
.tx b{{overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}}
.tx span{{color:#333;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.pn{{font-family:Consolas,monospace;font-weight:600}}
.small .sheet{{grid-template-columns:repeat(3,1fr)}} .small .lb{{height:25mm}} .small .qr{{width:20mm;height:20mm;flex:none}} .small .tx{{font-size:8.5pt}}
.large .sheet{{grid-template-columns:repeat(2,1fr)}} .large .lb{{height:42mm}} .large .qr{{width:36mm;height:36mm;flex:none}} .large .tx{{font-size:12pt}}
.al{{flex-wrap:wrap;align-content:center;row-gap:1.5mm}} .al .tx{{flex:1 1 0}}
.do{{flex:0 0 100%;box-sizing:border-box;border:.5mm solid #111;border-radius:1.2mm;text-align:center;line-height:1.2;padding:.7mm 1mm;white-space:nowrap;overflow:hidden}}
.do b{{display:block}} .small .do b{{font-size:7.6pt}} .large .do b{{font-size:11.5pt}}
.small .al{{height:31mm}} .large .al{{height:51mm}}
@media print{{.bar{{display:none}} .sheet{{padding:0}} @page{{margin:8mm}}}}
@media screen and (max-width:700px){{.sheet{{grid-template-columns:1fr!important;padding:12px}} .bar span{{font-size:13px}}}}
</style></head><body class="small">
<div class="bar"><b>{len(parts)} label{'s' if len(parts) != 1 else ''}</b>
<select onchange="document.body.className=this.value"><option value="small">Small labels (3 across)</option><option value="large">Large labels (2 across)</option></select>
<button class="pri" onclick="print()">Print</button><button onclick="history.length>1?history.back():close()">Back</button>
<span style="color:#555">Cut along the dashed lines, or use label paper. Scanning a label opens the part in Seakuda.</span></div>
<div class="sheet">{cells or '<p>No parts chosen.</p>'}</div></body></html>"""
    r = app.response_class(html, mimetype="text/html")
    r.headers["Cache-Control"] = "no-cache"
    return r


# ---------------------------------------------------------------- measuring card: size of a part from a photo
# A printed card with 4 ArUco markers (ids 0-3) in its corners. Their known positions turn the photo into a
# straight top-down view at 10 pixels per mm, so the part lying on the card can be measured in mm.
SCREW_LENGTHS = [2, 2.5, 3, 4, 5, 6, 8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 90,
                 100, 110, 120, 130, 140, 150]
CARD_W, CARD_H, CARD_M = 150.0, 100.0, 18.0  # card and marker size, mm
CARD_POS = {0: (0, 0), 1: (CARD_W - CARD_M, 0), 2: (CARD_W - CARD_M, CARD_H - CARD_M), 3: (0, CARD_H - CARD_M)}
MPX = 10  # pixels per mm in the straightened view
METRIC = [(1.6, "M1.6"), (2.0, "M2"), (2.5, "M2.5"), (3.0, "M3"), (4.0, "M4"), (5.0, "M5"), (6.0, "M6"), (8.0, "M8"), (10.0, "M10")]


def _aruco():
    import cv2
    return cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)


def measure_photo(data, live=False):
    """Size of the part on the measuring card: overall length and width; for a screw-like part also the length
    without the head and the thread diameter. Returns a dict, or raises ApiError with what to do."""
    import base64
    import numpy as np
    import cv2
    rgb = np.asarray(_open_rgb(data, 3000))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX

    def find(img, scale=1.0):
        corners, ids, _ = cv2.aruco.ArucoDetector(_aruco(), params).detectMarkers(img)
        f = {int(i): c.reshape(4, 2) / scale for c, i in zip(corners, ids.ravel())} if ids is not None else {}
        return {k: v for k, v in f.items() if k in CARD_POS}

    found = find(gray)
    if len(found) < 3:
        # harder photos (dim, uneven light, glare, card small in the picture): even out the light, try a smaller copy
        even = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gray)
        for img, sc in ((even, 1.0),):
            f = find(img, sc)
            if len(f) > len(found):
                found = f
        h, w = gray.shape
        if len(found) < 3 and max(h, w) > 1800:
            sc = 1600 / max(h, w)
            small = cv2.resize(even, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
            f = find(small, sc)
            if len(f) > len(found):
                found = f
    if not found:
        raise ApiError("No measuring card in the photo. Measuring needs the printed Seakuda measuring card: lay the part "
                       "on the card and take the photo so that all 4 black corner squares are in the picture.")
    if len(found) < 3:
        raise ApiError(f"Only {len(found)} of the 4 black corner squares could be seen. Hold the phone higher and straight "
                       "above the card so all 4 corners are in the picture, in good light without glare.")
    src, dst = [], []
    for k, pts in found.items():
        x, y = CARD_POS[k]
        src += list(pts)
        dst += [(x * MPX, y * MPX), ((x + CARD_M) * MPX, y * MPX), ((x + CARD_M) * MPX, (y + CARD_M) * MPX), (x * MPX, (y + CARD_M) * MPX)]
    src, dst = np.float32(src), np.float32(dst)
    H, _ = cv2.findHomography(src, dst, 0)  # all corners of all markers
    fit = np.linalg.norm(cv2.perspectiveTransform(src[None], H)[0] - dst, axis=1).max() / MPX
    if fit > 1.5:  # the corners do not agree: the card is bent, folded or not flat
        raise ApiError("The measuring card does not lie flat (or a corner square is covered). Flatten the card and take the photo again.")
    # the straightened view also shows the paper around the card (E mm on each side): a part may lie partly past
    # the card's edge, e.g. a long screw whose head is just outside the printed frame
    E = 25
    W, Hh = int((CARD_W + 2 * E) * MPX), int((CARD_H + 2 * E) * MPX)
    H = np.array([[1, 0, E * MPX], [0, 1, E * MPX], [0, 0, 1]], "float64") @ H
    top = cv2.warpPerspective(rgb, H, (W, Hh), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0))
    o = E * MPX  # where the card starts in this view
    card = np.zeros((Hh, W), "uint8")  # the card itself, without its markers and a thin edge
    cv2.rectangle(card, (o + 3 * MPX, o + 3 * MPX), (o + int(CARD_W * MPX) - 3 * MPX, o + int(CARD_H * MPX) - 3 * MPX), 255, -1)
    area = np.full((Hh, W), 255, "uint8")  # where a part may be: everywhere except the black markers
    for x, y in CARD_POS.values():
        p0 = (o + int((x - 2) * MPX), o + int((y - 2) * MPX)); p1 = (o + int((x + CARD_M + 2) * MPX), o + int((y + CARD_M + 2) * MPX))
        cv2.rectangle(card, p0, p1, 0, -1)
        cv2.rectangle(area, p0, p1, 0, -1)
    frame = np.zeros((Hh, W), "uint8")  # the thin printed line around the card
    cv2.rectangle(frame, (o, o), (o + int(CARD_W * MPX), o + int(CARD_H * MPX)), 255, int(3 * MPX))
    raw = cv2.cvtColor(top, cv2.COLOR_RGB2GRAY).astype("float32")
    sat = cv2.cvtColor(top, cv2.COLOR_RGB2HSV)[..., 1]
    bg = float(np.median(raw[card > 0]))
    marks = (area == 0).astype("uint8") * 255

    def paper_light(hide):
        """How bright the bare paper is at every point (light is never even across the card): the places in
        `hide` (markers, the part) are filled in from the paper around them."""
        f = 4
        small = cv2.resize(np.clip(raw, 0, 255).astype("uint8"), None, fx=1 / f, fy=1 / f, interpolation=cv2.INTER_AREA)
        hm = cv2.resize(hide, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST)
        small = cv2.inpaint(small, hm, 8, cv2.INPAINT_TELEA).astype("float32")
        small = cv2.GaussianBlur(small, (0, 0), 3)
        return np.maximum(cv2.resize(small, (W, Hh), interpolation=cv2.INTER_LINEAR), 1)

    def clean(m):  # drop specks, and the thin printed frame line (a part is much thicker than it)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), "uint8"))
        thin = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((7, 7), "uint8"))
        return np.where(frame > 0, thin, m)

    # 1) roughly where the part is: clearly darker than the paper near it, or coloured
    big = cv2.dilate(((raw < bg - 25) & (area > 0)).astype("uint8") * 255, np.ones((3 * MPX + 1, 3 * MPX + 1), "uint8"))
    big = cv2.bitwise_or(big, (raw < 0.6 * bg).astype("uint8") * 255)
    pap = paper_light(cv2.bitwise_or(big, cv2.dilate(marks, np.ones((9, 9), "uint8"))))
    n = raw / pap  # 1 = bare paper, lower = darker than the paper around it
    mask = clean((((n < 0.85) | (sat > 70)) & (area > 0)).astype("uint8") * 255)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), "uint8"))

    def off_edge(m):  # leave out what runs off the view (the table around the paper) - it may surround the card
        nl, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
        keep = np.zeros(nl, bool)
        for j in range(1, nl):
            x, y, w, h = st[j, :4]
            keep[j] = x > 2 and y > 2 and x + w < W - 3 and y + h < Hh - 3
        return np.where(keep[lab], 255, 0).astype("uint8")
    mask = off_edge(mask)
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)

    def on_card(c):  # mostly on the card, and not running off the picture (the table, the edge of the paper)
        x, y, w, h = cv2.boundingRect(c)
        if x <= 2 or y <= 2 or x + w >= W - 3 or y + h >= Hh - 3:
            return False
        one = np.zeros((Hh, W), "uint8")
        cv2.drawContours(one, [c], -1, 255, -1)
        a = cv2.countNonZero(one)
        return a > 0 and cv2.countNonZero(one & card) >= 0.5 * a
    cnts = [c for c in cnts if cv2.contourArea(c) > 3 * MPX * MPX and on_card(c)]
    if not cnts:
        raise ApiError("No part was found on the card. Put it in the white middle of the card, not on the black squares.")
    cnt = max(cnts, key=cv2.contourArea)
    seed = np.zeros((Hh, W), "uint8")
    cv2.drawContours(seed, [cnt], -1, 255, -1)

    # 2) the paper's brightness again, now with the whole part (and its shadow) left out
    pap = paper_light(cv2.bitwise_or(cv2.dilate(seed, np.ones((4 * MPX + 1, 4 * MPX + 1), "uint8")),
                                     cv2.dilate(marks, np.ones((9, 9), "uint8"))))
    n = raw / pap
    near = cv2.dilate(seed, np.ones((3 * MPX + 1, 3 * MPX + 1), "uint8")) & area

    def biggest_on_seed(m):
        cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        best, score = None, 0
        for c in cs:
            one = np.zeros((Hh, W), "uint8")
            cv2.drawContours(one, [c], -1, 255, -1)
            sc = cv2.countNonZero(one & seed)
            if sc > score:
                best, score = c, sc
        return best

    # a) everything darker than the paper (the part, and its shadow if there is one)
    dark = clean((((n < 0.9) | (n > 1.15) | (sat > 70)) & (near > 0)).astype("uint8") * 255)
    dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((5, 5), "uint8"))
    ca = biggest_on_seed(off_edge(dark))
    # b) the part only: a shadow is an even grey (no texture) only a little darker than the paper; the part
    #    is much darker, has texture (metal, threads, print), shines brighter than the paper, or is coloured
    k = (5, 5)
    sd = np.sqrt(np.maximum(cv2.blur(n * n, k) - cv2.blur(n, k) ** 2, 0))
    real = (((n < 0.5) | (n > 1.15) | (sat > 70) | ((sd > 0.02) & (n < 0.97))) & (near > 0)).astype("uint8") * 255
    real = cv2.morphologyEx(real, cv2.MORPH_CLOSE, np.ones((3, 3), "uint8"))
    real = cv2.morphologyEx(real, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))  # thin shadow edges
    real = cv2.morphologyEx(real, cv2.MORPH_CLOSE, np.ones((5, 5), "uint8"))
    cb = biggest_on_seed(off_edge(real))
    if ca is not None:
        cnt = ca
    if cb is not None and ca is not None and cv2.contourArea(cb) >= 0.45 * cv2.contourArea(ca):
        # the texture spreads the edge by about 2 px: take that back
        one = np.zeros((Hh, W), "uint8")
        cv2.drawContours(one, [cb], -1, 255, -1)
        one = cv2.erode(one, np.ones((3, 3), "uint8"), iterations=2)
        cs, _ = cv2.findContours(one, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if cs:
            cnt = max(cs, key=cv2.contourArea)
    mask = seed
    (cx, cy), (rw, rh), ang = cv2.minAreaRect(cnt)
    if rw < rh:
        rw, rh, ang = rh, rw, ang + 90
    # straighten the part (long side across) to read its width all along it
    one = np.zeros_like(mask)
    cv2.drawContours(one, [cnt], -1, 255, -1)
    R = cv2.getRotationMatrix2D((cx, cy), ang, 1.0)
    rot = cv2.warpAffine(one, R, (W, Hh), flags=cv2.INTER_NEAREST)
    cols = (rot > 0).sum(axis=0)
    xs = np.nonzero(cols)[0]
    prof = cols[xs[0]:xs[-1] + 1] / MPX  # width in mm, from one end to the other
    length = len(prof) / MPX
    mid = prof[int(len(prof) * 0.2):max(int(len(prof) * 0.8), int(len(prof) * 0.2) + 1)]
    core = float(np.median(mid)) if len(mid) else float(np.median(prof))
    width = float(np.percentile(prof, 98))
    out = {"length": round(length, 1), "width": round(width, 1), "markers": len(found)}
    # a head: one end clearly wider than the rest (screws, bolts, pins)
    head, head_end = None, 0
    sm = np.convolve(prof, np.ones(3) / 3, mode="same")
    for end, side in enumerate((sm, sm[::-1])):
        above = side > core * 1.35
        start = next((i for i in range(min(len(side), int(1.5 * MPX))) if above[i]), None)  # the very end may be slanted
        if start is None:
            continue
        i = start
        while i < len(side) and above[i]:
            i += 1
        if i - start >= 0.6 * MPX and (head is None or i > head):
            head, head_end = i, end
    screw = bool(head and width > core * 1.4 and length > 2.2 * core)
    shank = length - head / MPX if screw else None
    # a round part stands above the card (a screw head 7 mm high): seen from a phone held close, its top edges look
    # pushed away from the spot under the camera. Where the camera was is known from the 4 corner squares, so the
    # ends are moved back. Only for round, long parts (screws, pins, rods) - their height is their width.
    cam = _camera_over_card(H, rgb.shape, _focal35(data), E)
    if cam and (screw or length > 4 * core):
        Cx, Cy, Z = cam
        cxr = R @ np.array([(Cx + E) * MPX, (Cy + E) * MPX, 1.0])  # the spot under the camera, in the straightened part
        sc = cxr[0] / MPX  # ... as a position along the part (mm)
        a0, a1 = xs[0] / MPX, (xs[-1] + 1) / MPX  # the two ends, along the part

        def back(pos, h):
            return pos - (pos - sc) * h / Z
        hs = [core, core]
        if screw:
            hs[head_end] = width
        t0, t1 = back(a0, hs[0]), back(a1, hs[1])
        if screw:  # where the head meets the shank: the head is seen there at the height where it is 1.35 x the shank wide
            D, d = width, min(core * 1.35, width * 0.999)
            ht = (D - np.sqrt(max(D * D - d * d, 0))) / 2
            hb = a0 + head / MPX if head_end == 0 else a1 - head / MPX
            tb = back(hb, ht)
            shank = (t1 - tb) if head_end == 0 else (tb - t0)
        length = t1 - t0
        core *= 1 - core / 2 / Z
        width *= 1 - width / 2 / Z
        out.update({"length": round(float(length), 1), "width": round(float(width), 1), "camera_mm": int(round(Z))})
    if screw:
        out.update({"screw": True, "shank": round(float(shank), 1), "dia": round(float(core), 1), "head_dia": round(float(width), 1)})
        near = min(METRIC, key=lambda m: abs(m[0] - core))
        if abs(near[0] - core) <= 0.35:
            out["thread"] = near[1]
        # the nearest standard screw length (ISO), when the measurement is close to one
        std = min(SCREW_LENGTHS, key=lambda v: abs(v - shank))
        if abs(std - shank) <= max(1.2, std * 0.02):
            out["std_len"] = std
    if live:
        # the live camera: only the numbers and where the card and the part are in the picture (0..1), drawn on the screen
        back = np.linalg.inv(H)
        ih, iw = rgb.shape[:2]
        to_photo = lambda pts: [[round(float(x) / iw, 4), round(float(y) / ih, 4)]
                                for x, y in cv2.perspectiveTransform(np.float32(pts)[None], back)[0]]
        out["box"] = to_photo(cv2.boxPoints(((cx, cy), (rw, rh), ang)))
        out["card"] = to_photo([(o, o), (o + CARD_W * MPX, o), (o + CARD_W * MPX, o + CARD_H * MPX), (o, o + CARD_H * MPX)])
        return out
    # a picture of what was measured, for the worker to check
    show = top.copy()
    cv2.drawContours(show, [cnt], -1, (220, 30, 30), 3)
    box = cv2.boxPoints(((cx, cy), (rw, rh), ang)).astype("int32")
    cv2.drawContours(show, [box], -1, (37, 99, 235), 2)
    ok, jpg = cv2.imencode(".jpg", cv2.cvtColor(show, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 80])
    out["picture"] = "data:image/jpeg;base64," + base64.b64encode(jpg.tobytes()).decode() if ok else None
    x, y, w, h = cv2.boundingRect(box)  # close-up of the part, to check the outline
    pad = 4 * MPX
    zoom = show[max(0, y - pad):min(Hh, y + h + pad), max(0, x - pad):min(W, x + w + pad)]
    if zoom.size:
        k = min(4.0, 600 / max(zoom.shape[:2]))
        zoom = cv2.resize(zoom, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        ok, jpg = cv2.imencode(".jpg", cv2.cvtColor(zoom, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
        out["zoom"] = "data:image/jpeg;base64," + base64.b64encode(jpg.tobytes()).decode() if ok else None
        # a photo for a new part: only the part, on white, cropped close around it - the outline just measured
        # tells exactly what the part is (no card, no shadow, no black squares)
        keep = cv2.drawContours(np.zeros((Hh, W), "uint8"), [cnt], -1, 255, -1)
        keep = cv2.dilate(keep, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (MPX // 2 * 2 + 1, MPX // 2 * 2 + 1)))
        alpha = cv2.GaussianBlur(keep, (0, 0), 1.2).astype("float32")[..., None] / 255
        cut = (top.astype("float32") * alpha + 255 * (1 - alpha)).astype("uint8")
        bx, by, bw, bh = cv2.boundingRect(keep)
        m2 = 3 * MPX
        clean_pic = cut[max(0, by - m2):min(Hh, by + bh + m2), max(0, bx - m2):min(W, bx + bw + m2)]
        kp = min(2.0, 1200 / max(clean_pic.shape[:2]))
        ok, jpg = cv2.imencode(".jpg", cv2.cvtColor(cv2.resize(clean_pic, None, fx=kp, fy=kp, interpolation=cv2.INTER_CUBIC), cv2.COLOR_RGB2BGR),
                               [cv2.IMWRITE_JPEG_QUALITY, 88])
        out["photo"] = "data:image/jpeg;base64," + base64.b64encode(jpg.tobytes()).decode() if ok else None
    return out


@app.post("/api/parts/measure")
def measure_part():
    got = request.files.get("photo")
    if not got:
        raise ApiError("No picture received.")
    live = request.args.get("live") == "1"
    m = measure_photo(got.read(), live)
    if live:
        return jsonify(m)
    c = db()
    L = m.get("shank", m["length"]) if m.get("screw") else m["length"]
    D = m.get("dia", m["width"]) if m.get("screw") else m["width"]
    res = []
    for p in c.execute("SELECT * FROM parts WHERE active=1 AND (size_len IS NOT NULL OR size_dia IS NOT NULL)").fetchall():
        errs = []
        for want, got_v, tol in ((p["size_len"], L, max(0.8, 0.06 * (p["size_len"] or 0))), (p["size_dia"], D, 0.35)):
            if want is not None:
                errs.append(abs(got_v - want) / tol)
        err = max(errs)
        photo = c.execute(FIRST_PHOTO, (p["id"],)).fetchone()[0]
        res.append({**part_row(p, photo), "fits": err <= 1.0, "err": round(err, 2)})
    res.sort(key=lambda x: x["err"])
    res = [x for x in res if x["err"] <= 4]  # a part of a very different size is no candidate
    # the measured part's photo compared with the part photos too: a part without a saved size is still found
    looks = []
    try:
        import base64
        if m.get("photo"):
            looks, _ = photo_matches(c, _img_features(base64.b64decode(m["photo"].split(",", 1)[1])), limit=3)
    except Exception:
        app.logger.exception("measure: photo compare")
    by_id = {x["id"]: x for x in res}
    for i, x in enumerate(looks):
        # the size is checked as well here, so a photo likeness of 40% with a clear lead is enough
        sure = x["match"] >= 40 and (i > 0 or x.get("gap") is None or x["gap"] >= 12)
        if x["match"] < 30 or (i > 0 and not sure):
            continue
        if x["id"] in by_id:
            by_id[x["id"]]["look"] = x["match"]
        elif x.get("size_len") is None and x.get("size_dia") is None:  # no size saved: the photo decides
            res.append({**x, "fits": sure, "look": x["match"], "err": 0.5 if sure else 1.5, "no_size": True})
    res.sort(key=lambda x: (not x["fits"], x["err"] - (0.3 if x.get("look", 0) >= 45 else 0)))
    m["matches"] = res[:6]
    m["with_sizes"] = len(res)
    return jsonify(m)


@app.get("/measure-card")
def measure_card():
    """The measuring card to print (A4, at 100% / actual size)."""
    import cv2
    d = _aruco()

    def marker(i, x, y):
        bits = cv2.aruco.generateImageMarker(d, i, 6)  # 6 x 6 cells, black border included
        cell = CARD_M / 6
        return "".join(f'<rect x="{x + c * cell:.3f}" y="{y + r * cell:.3f}" width="{cell + 0.01:.3f}" height="{cell + 0.01:.3f}"/>'
                       for r in range(6) for c in range(6) if bits[r, c] == 0)
    marks = "".join(marker(i, x, y) for i, (x, y) in CARD_POS.items())
    ticks = "".join(f'<line x1="{t}" y1="0" x2="{t}" y2="{4 if t % 10 == 0 else 2}" stroke="#000" stroke-width="0.2"/>'
                    + (f'<text x="{t}" y="7.5" font-size="3" text-anchor="middle">{t // 10}</text>' if t % 10 == 0 else "")
                    for t in range(0, 101))
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Seakuda measuring card</title>
<style>body{{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:0;color:#111}}
.bar{{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:12px 16px;background:#f1f5f9;border-bottom:1px solid #ddd}}
.bar button{{font:inherit;padding:8px 14px;border-radius:8px;border:1px solid #cbd5e1;background:#fff}}
.bar button.pri{{background:#2563eb;color:#fff;border-color:#2563eb;font-weight:600}}
.page{{padding:15mm}} h1{{font-size:16pt;margin:0 0 2mm}} p{{margin:0 0 4mm;font-size:10pt;max-width:170mm}}
@media print{{.bar{{display:none}} .page{{padding:0}} @page{{size:A4;margin:15mm}}}}</style></head><body>
<div class="bar"><button class="pri" onclick="print()">Print</button><button onclick="history.length>1?history.back():close()">Back</button>
<span>Print at <b>100% / Actual size</b> (not "Fit to page"). Then check the 10 cm line with a ruler.</span></div>
<div class="page"><h1>Seakuda measuring card</h1>
<p>Lay one part flat in the white area, take the photo straight from above so all 4 black squares are in it, in good light. Keep the card flat and clean.</p>
<svg width="{CARD_W:g}mm" height="{CARD_H:g}mm" viewBox="0 0 {CARD_W:g} {CARD_H:g}" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges">
<rect x="0.1" y="0.1" width="{CARD_W - 0.2:g}" height="{CARD_H - 0.2:g}" fill="#fff" stroke="#bbb" stroke-width="0.2"/><g fill="#000">{marks}</g></svg>
<p style="margin-top:6mm">Check: this line must measure exactly 10 cm. If not, print again at 100%.</p>
<svg width="104mm" height="10mm" viewBox="-2 0 104 10" xmlns="http://www.w3.org/2000/svg"><line x1="0" y1="0" x2="100" y2="0" stroke="#000" stroke-width="0.4"/>{ticks}</svg>
</div></body></html>"""
    r = app.response_class(html, mimetype="text/html")
    r.headers["Cache-Control"] = "no-cache"
    return r


@app.get("/download/inventory")
def download_inventory():
    """The inventory alone as an Excel file: every part in the store, and the stock history."""
    import io, tempfile
    path = os.path.join(tempfile.gettempdir(), f"seakuda_inventory_{os.urandom(4).hex()}.xlsx")
    conn = connect()
    try:
        excel_export.build_inventory(conn, path, now())
    finally:
        conn.close()
    with open(path, "rb") as fh:
        data = fh.read()
    os.remove(path)
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"Seakuda_Inventory_{today()}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---- which part is this? A worker takes a picture; it is compared with the photos of every part in the store.
# Works on this PC (OpenCV), no internet:
#  1. a QR code / barcode with a part number in the picture -> that part, exactly
#  2. every part's photos are compared by the colours and outline of the part (quick), then the closest ones
#     by their details (SIFT features, checked to lie in the same arrangement - RANSAC)
#  3. a match the worker confirms is kept as an extra picture of that part, so it is found better next time
FEAT_VERSION = 6
_part_feat = {}  # photo id -> features


_cut_lock = threading.Lock()


def cut_background(path):
    """A part photo with its background removed (AI model, rembg): the part on white, cropped around it. The
    original is kept as orig_<name> so it can be put back. Returns the new file name, or None (photo unchanged)
    when rembg is not installed or the cut does not look right."""
    try:
        import numpy as np
        from PIL import Image

        def outline(pic):
            b = io.BytesIO()
            pic.save(b, "PNG", compress_level=1)
            a = helper.ask(do="cut", png=base64.b64encode(b.getvalue()).decode())
            return Image.open(io.BytesIO(base64.b64decode(a["png"])))
    except ImportError:
        return None
    try:
        im = _open_rgb(path, 2000)
        with _cut_lock:  # one at a time
            rgb = np.asarray(im)
            h, w = rgb.shape[:2]
            a = np.asarray(outline(im), "float32") / 255
            import cv2
            edge = np.median(np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]]), axis=0).astype("uint8")
            # When the part fills the picture (a PCB from close up) the model can take the most eye-catching thing ON
            # it (a piece of tape) for the part. Signs: a plain table at the edges, only a small piece kept of what
            # differs from the table, and the rest of it busy (a PCB) rather than plain (the paper under a screw).
            # Then it looks again with a margin of the table's colour around the photo, which finds the whole part.
            lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype("float32")
            b = max(4, int(0.03 * min(h, w)))
            border = np.concatenate([lab[:b].reshape(-1, 3), lab[-b:].reshape(-1, 3), lab[:, :b].reshape(-1, 3), lab[:, -b:].reshape(-1, 3)])
            med = np.median(border, axis=0)
            plain_edge = (np.linalg.norm(border - med, axis=1) < 20).mean() >= 0.6
            differs = np.linalg.norm(lab - med, axis=2) > 25
            kept = a > 0.5
            rest = differs & ~cv2.dilate(kept.astype("uint8"), np.ones((15, 15), "uint8")).astype(bool)
            busy = rest.any() and (cv2.Canny(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), 60, 160) > 0)[rest].mean() > 0.06
            if plain_edge and kept.mean() < 0.3 * max(differs.mean(), 1e-3) and busy:
                p = int(0.2 * max(h, w))
                big = np.empty((h + 2 * p, w + 2 * p, 3), "uint8")
                big[:] = edge
                big[p:p + h, p:p + w] = rgb
                a = np.asarray(outline(Image.fromarray(big)),
                               "float32")[p:p + h, p:p + w] / 255
        # holes inside the part's outline are filled (the model leaves patches on a busy PCB), unless the hole has the
        # table's colour (the hole of a washer or a bracket)
        solid = (a > 0.3).astype("uint8")
        cnts, hier = cv2.findContours(solid, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if hier is not None:
            lab_img = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype("float32")
            edge_lab = cv2.cvtColor(edge[None, None], cv2.COLOR_RGB2LAB)[0, 0].astype("float32")
            fill = np.zeros_like(solid)
            for k, cnt in enumerate(cnts):
                if hier[0][k][3] < 0:
                    continue  # an outline, not a hole
                hole = cv2.drawContours(np.zeros_like(solid), [cnt], -1, 1, -1).astype(bool)
                if hole.sum() and np.linalg.norm(lab_img[hole].mean(0) - edge_lab) > 22:
                    fill |= hole
            a = np.maximum(a, fill.astype("float32"))
            a[(a > 0.3) & (cv2.erode(solid | fill, np.ones((5, 5), "uint8")) > 0)] = 1.0  # solid inside, soft only at the edge
        cut = im.copy()
        cut.putalpha(Image.fromarray((np.clip(a, 0, 1) * 255).astype("uint8")))
        # only the part itself: other things in the picture (a cable lying next to it) are left out - pieces much
        # smaller than the biggest one, or far from it
        n, lab, st, _ = cv2.connectedComponentsWithStats((a > 0.5).astype("uint8"), connectivity=8)
        if n > 2:
            areas = st[1:, cv2.CC_STAT_AREA]
            main = 1 + int(areas.argmax())
            mx, my, mw, mh = st[main, :4]
            near = max(mw, mh) * 0.15
            keep = np.zeros(n, bool)
            for j in range(1, n):
                x, y, w2, h2 = st[j, :4]
                close = x < mx + mw + near and x + w2 > mx - near and y < my + mh + near and y + h2 > my - near
                keep[j] = j == main or (areas[j - 1] >= 0.15 * areas.max() and close)
            soft = cv2.dilate(keep[lab].astype("uint8"), np.ones((9, 9), "uint8"))  # keep the soft edge around what stays
            a = a * soft
            cut.putalpha(Image.fromarray((a * 255).astype("uint8")))
        cover = float((a > 0.5).mean())
        if not 0.005 <= cover <= 0.97:  # nothing found, or everything kept: leave the photo as it is
            return None
        folder, old = os.path.split(path)
        base, ext = os.path.splitext(old)
        os.replace(path, os.path.join(folder, f"orig_{base}{ext}"))
        return _save_cut(folder, base, im, a)
    except Exception:
        app.logger.exception("cut_background")
        if not os.path.exists(path):
            folder, old = os.path.split(path)
            base, ext = os.path.splitext(old)
            if os.path.exists(os.path.join(folder, f"orig_{base}{ext}")):
                os.replace(os.path.join(folder, f"orig_{base}{ext}"), path)
        return None


def _clean_mask(a):
    """What is kept (0..1) without specks. Newer iPhones change the pixels a web page reads from a drawn picture a
    little (against tracking), so a background painted on the phone comes back with faint dots all over it."""
    import numpy as np
    import cv2
    a = np.clip(np.asarray(a, "float32"), 0, 1)
    a = np.where(a < 0.06, 0, np.where(a > 0.94, 1, a)).astype("float32")
    n = cv2.connectedComponents((a > 0.5).astype("uint8"), connectivity=8)[0]
    if n > 200:  # dots everywhere: smooth them away, the part itself is solid
        k = cv2.medianBlur((a * 255).astype("uint8"), 7)
        k = cv2.medianBlur(np.where(k > 127, 255, 0).astype("uint8"), 7)
        n, lab, st, _ = cv2.connectedComponentsWithStats(k, connectivity=8)
        small = st[:, cv2.CC_STAT_AREA] < 0.0003 * k.size
        k[small[lab]] = 0
        a = cv2.GaussianBlur(k, (0, 0), 1).astype("float32") / 255
        a = np.where(a < 0.06, 0, np.where(a > 0.94, 1, a)).astype("float32")
    return a


def _save_cut(folder, base, im, a):
    """Write <base>.jpg (the part on white, cropped around it) and mask_<base>.png (what is kept, for editing by
    hand). `im` is the original (RGB, at most 2000 px), `a` 0..1 of the same size. Returns the file name."""
    import numpy as np
    from PIL import Image
    h, w = a.shape
    a = _clean_mask(a)
    mask = Image.fromarray((np.clip(a, 0, 1) * 255).astype("uint8"))
    mask.save(os.path.join(folder, f"mask_{base}.png"))
    white = Image.new("RGB", im.size, (255, 255, 255))
    white.paste(im, mask=mask)
    ys, xs = np.nonzero(a > 0.5)
    if len(xs):
        m = int(0.08 * max(np.ptp(xs), np.ptp(ys))) + 12
        white = white.crop((max(0, xs.min() - m), max(0, ys.min() - m), min(w, xs.max() + m + 1), min(h, ys.max() + m + 1)))
    white.save(os.path.join(folder, base + ".jpg"), "JPEG", quality=90)
    return base + ".jpg"


def _orig_of(pid, stored):
    """The original (with background) of a cut-out part photo, or None."""
    base = os.path.splitext(stored)[0]
    folder = part_folder(pid)
    try:
        for f in os.listdir(folder):
            if f.startswith(f"orig_{base}."):
                return f
    except OSError:
        pass
    return None


def _forget_photo(pid, fid, stored):
    _part_feat.pop(fid, None)
    _part_feat.pop(("views", fid), None)
    base = os.path.splitext(stored)[0]
    for name in (stored, f"thumb_{base}.jpg", f"feat_{base}.npz", f"feat_orig_{base}.npz", f"feat_cut_{base}.npz", f"mask_{base}.png",
                 _orig_of(pid, stored)):
        if not name:
            continue
        try:
            os.remove(os.path.join(part_folder(pid), name))
        except OSError:
            pass


def _focal35(data):
    """The lens's focal length in 35 mm terms, from the photo's details (most phone main cameras: about 26 mm)."""
    try:
        import io
        from PIL import Image
        f = Image.open(io.BytesIO(data)).getexif().get_ifd(0x8769).get(41989)
        return float(f) if f and 12 <= float(f) <= 200 else 26.0
    except Exception:
        return 26.0


def _camera_over_card(H, shape, f35, E):
    """Where the phone was when the photo was taken: the spot on the card under it (mm) and its height (mm).
    H turns photo points into the straightened view (E mm of paper around the card, MPX pixels per mm)."""
    import numpy as np
    h, w = shape[:2]
    f = f35 / 43.27 * np.hypot(w, h)
    K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1]])
    S = np.array([[MPX, 0, E * MPX], [0, MPX, E * MPX], [0, 0, 1]], "float64")
    B = np.linalg.inv(K) @ np.linalg.inv(H) @ S  # card mm -> camera rays
    lam = 1 / np.linalg.norm(B[:, 0])
    r1, r2, t = B[:, 0] * lam, B[:, 1] * lam, B[:, 2] * lam
    Rm = np.column_stack([r1, r2, np.cross(r1, r2)])
    C = -Rm.T @ t
    Z = abs(C[2])
    if not (60 <= Z <= 1500) or abs(np.linalg.norm(r2) - 1) > 0.15:
        return None
    return float(C[0]), float(C[1]), float(Z)


def _open_rgb(src, size=800):
    import io
    from PIL import Image, ImageOps
    try:
        from pillow_heif import register_heif_opener  # iPhone pictures
        register_heif_opener()
    except ImportError:
        pass
    im = Image.open(io.BytesIO(src) if isinstance(src, bytes) else src)
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((size, size))
    return im


_emb_model = None
_emb_lock = threading.Lock()


def _embed(rgb):
    """What the part looks like, as 960 numbers from a small AI image model (MobileNetV3, ImageNet): close for two
    photos of the same part even from another angle, in other light or on another background. None without PyTorch."""
    global _emb_model
    try:
        import numpy as np
        import torch
        import torchvision
    except ImportError:
        return None
    try:
        with _emb_lock:
            if _emb_model is None:
                torch.set_num_threads(4)
                net = torchvision.models.mobilenet_v3_large(weights="IMAGENET1K_V2").eval()
                _emb_model = torch.nn.Sequential(net.features, net.avgpool, torch.nn.Flatten())
            h, w = rgb.shape[:2]
            side = max(h, w)  # square, the part in the middle, the rest filled with the picture's edge colour
            pad = np.empty((side, side, 3), "uint8")
            pad[:] = np.median(np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]]), axis=0).astype("uint8")
            pad[(side - h) // 2:(side - h) // 2 + h, (side - w) // 2:(side - w) // 2 + w] = rgb
            import cv2
            x = cv2.resize(pad, (224, 224), interpolation=cv2.INTER_AREA).astype("float32") / 255
            x = (x - np.float32([0.485, 0.456, 0.406])) / np.float32([0.229, 0.224, 0.225])
            t = torch.from_numpy(np.ascontiguousarray(x.transpose(2, 0, 1)))[None]
            with torch.inference_mode():
                v = _emb_model(t)[0].numpy()
        return (v / (np.linalg.norm(v) or 1)).astype("float32")
    except Exception:
        app.logger.exception("embed")
        return None


_look_pool, _emb_pool, _match_pool = ThreadPoolExecutor(4), ThreadPoolExecutor(2), ThreadPoolExecutor(6)


def _img_features(src):
    import numpy as np
    im = _open_rgb(src)
    rgb = np.asarray(im)
    try:
        import cv2
    except ImportError:  # no OpenCV: colours only
        hsv = np.asarray(im.convert("HSV")).reshape(-1, 3)
        hist, _ = np.histogramdd(hsv, bins=[16, 8, 4], range=[[0, 256]] * 3)
        return {"hist": (hist / hist.sum()).astype("float32"), "shape": None, "des": None, "pts": None}
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    # the part itself: what differs from the background (judged from the picture's border)
    border = np.concatenate([hsv[:10].reshape(-1, 3), hsv[-10:].reshape(-1, 3), hsv[:, :10].reshape(-1, 3), hsv[:, -10:].reshape(-1, 3)])
    bg = np.median(border, axis=0)
    h, w = gray.shape
    centre = np.zeros((h, w), "uint8")
    cv2.ellipse(centre, (w // 2, h // 2), (int(w * 0.42), int(h * 0.42)), 0, 0, 360, 255, -1)
    near_bg = (np.abs(border[:, 1:].astype("int16") - bg[1:].astype("int16")) < 30).all(axis=1).mean()
    if near_bg < 0.7:  # the edges are busy (bench, other things): look at the middle of the picture
        mask = centre
    else:  # an even background: the part is what differs from it
        diff = np.abs(hsv.astype("int16") - bg.astype("int16"))
        diff[..., 0] = np.minimum(diff[..., 0], 180 - diff[..., 0])  # hue goes round
        mask = ((diff[..., 0] > 12) & (hsv[..., 1] > 40)) | (diff[..., 1] > 45) | (diff[..., 2] > 45)
        mask = cv2.morphologyEx(mask.astype("uint8") * 255, cv2.MORPH_OPEN, np.ones((5, 5), "uint8"))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), "uint8"))
        if mask.mean() < 2 or mask.mean() > 250:  # nothing stands out: the middle of the picture
            mask = centre
    # colour: mostly hue and strength (they stay the same in brighter or darker light), brightness only a little;
    # neighbouring shades overlap a bit, so a small change of light does not move a colour into another box
    hs = cv2.GaussianBlur(cv2.calcHist([hsv], [0, 1], mask, [18, 8], [0, 180, 0, 256]), (3, 3), 0)
    v = cv2.GaussianBlur(cv2.calcHist([hsv], [2], mask, [6], [0, 256]), (1, 3), 0)
    hist = np.concatenate([(hs / (hs.sum() or 1)).ravel() * 0.85, (v / (v.sum() or 1)).ravel() * 0.15]).astype("float32")
    ys, xs = np.nonzero(mask)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    crop = cv2.GaussianBlur(cv2.Canny(gray[y0:y1, x0:x1], 60, 160), (9, 9), 0)
    side = max(crop.shape)
    sq = np.zeros((side, side), "uint8")
    oy, ox = (side - crop.shape[0]) // 2, (side - crop.shape[1]) // 2
    sq[oy:oy + crop.shape[0], ox:ox + crop.shape[1]] = crop
    shape = cv2.resize(sq, (48, 48), interpolation=cv2.INTER_AREA).astype("float32")
    # details: lighting evened out first, only on the part (a little around it)
    eq = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(gray)
    near = cv2.dilate(mask, np.ones((25, 25), "uint8"))
    my, mx = int(0.08 * (y1 - y0)) + 4, int(0.08 * (x1 - x0)) + 4
    emb = _emb_pool.submit(_embed, rgb[max(0, y0 - my):min(h, y1 + my), max(0, x0 - mx):min(w, x1 + mx)])  # meanwhile
    kp, des = cv2.SIFT_create(nfeatures=600).detectAndCompute(eq, near)
    pts = np.float32([k.pt for k in kp]) if kp else None
    okp, odes = cv2.ORB_create(nfeatures=700).detectAndCompute(gray, None)
    return {"hist": hist, "shape": shape, "emb": emb.result(), "des": des if des is not None and len(des) > 1 else None, "pts": pts,
            "orb": odes if odes is not None and len(odes) > 1 else None, "norb": len(okp or []),
            "sharp": float(cv2.Laplacian(gray, cv2.CV_64F).var()), "bright": float(gray.mean())}


def _photo_features(fid, pid, stored):
    """Features of a part photo: from memory, else from its file next to the photo, else worked out (and saved)."""
    if fid in _part_feat:
        return _part_feat[fid]
    base = os.path.splitext(stored)[0]
    feat = _file_features(os.path.join(part_folder(pid), stored), os.path.join(part_folder(pid), f"feat_{base}.npz"))
    if feat is not None:
        _part_feat[fid] = feat
    return feat


def _photo_views(fid, pid, stored):
    """Every way a saved part photo can be compared: the photo as kept, and the same shot the other way round - its
    original with the background (when the kept one is cut out), or a cut-out of it (an older photo kept with its
    background). A new photo is compared both with and without its background, each with its like."""
    key = ("views", fid)
    if key in _part_feat:
        return _part_feat[key]
    main = _photo_features(fid, pid, stored)
    if main is None:
        return []
    views = [main]
    folder, base = part_folder(pid), os.path.splitext(stored)[0]
    orig = _orig_of(pid, stored)
    if orig:
        f = _file_features(os.path.join(folder, orig), os.path.join(folder, f"feat_orig_{base}.npz"))
    else:
        f = _file_features(None, os.path.join(folder, f"feat_cut_{base}.npz"), make=lambda: _cut_copy(os.path.join(folder, stored)))
    if f is not None:
        views.append(f)
    _part_feat[key] = views
    return views


def _cut_copy(path):
    """Features of a photo with its background removed, worked out on a copy (the photo itself is not changed)."""
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix="seakuda_feat_")
    try:
        q = os.path.join(tmp, "p" + (os.path.splitext(path)[1][:8] or ".jpg"))
        shutil.copy(path, q)
        name = cut_background(q)
        return _img_features(os.path.join(tmp, name)) if name else None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _cut_bytes(data):
    """Features of a new photo (bytes) with its background removed, or None."""
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".jpg", prefix="seakuda_q_")
    os.close(fd)
    try:
        with open(path, "wb") as f:
            f.write(data)
        return _cut_copy(path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _file_features(src, fpath, make=None):
    """Features of one picture, kept in `fpath` (.npz) so they are worked out only once. `make` instead of `src`:
    a function that works them out (None = it could not)."""
    import numpy as np
    feat = None
    try:
        z = np.load(fpath, allow_pickle=False)
        if int(z["v"]) == FEAT_VERSION and "none" in z:
            return None  # tried before: this picture could not be cut
        if int(z["v"]) == FEAT_VERSION:
            feat = {"hist": z["hist"], "shape": z["shape"] if z["shape"].size else None,
                    "des": z["des"].astype("float32") if z["des"].size else None, "pts": z["pts"] if z["pts"].size else None,
                    "orb": z["orb"] if z["orb"].size else None, "norb": int(z["norb"]),
                    "emb": z["emb"].astype("float32") if "emb" in z and z["emb"].size else None}
    except Exception:
        pass
    if feat is None:
        try:
            feat = make() if make else _img_features(src)
        except Exception:
            feat = None
        if feat is None:
            if make:  # could not be cut: remember that, so it is not tried again every time
                try:
                    np.savez_compressed(fpath, v=FEAT_VERSION, none=1)
                except Exception:
                    pass
            return None
        try:
            e = np.zeros(0, "float32")
            np.savez_compressed(fpath, v=FEAT_VERSION, hist=feat["hist"], shape=feat["shape"] if feat["shape"] is not None else e,
                                des=feat["des"].astype("float16") if feat["des"] is not None else e,
                                pts=feat["pts"] if feat["pts"] is not None else e,
                                orb=feat["orb"] if feat.get("orb") is not None else np.zeros(0, "uint8"), norb=feat.get("norb", 0),
                                emb=feat["emb"].astype("float16") if feat.get("emb") is not None else e)
        except Exception:
            pass
    return feat


def _quick_similarity(a, b):
    """0..1 from the colours and the outline of the part."""
    import numpy as np
    try:
        import cv2
    except ImportError:
        v = float(np.minimum(a["hist"], b["hist"]).sum())
        return v, v
    colour = max(0.0, 1 - float(cv2.compareHist(a["hist"], b["hist"], cv2.HISTCMP_BHATTACHARYYA)))
    outline = 0.0
    if a["shape"] is not None and b["shape"] is not None:
        outline = max(0.0, float(cv2.matchTemplate(a["shape"], b["shape"], cv2.TM_CCOEFF_NORMED)[0][0]))
    return 0.5 * colour + 0.5 * outline, colour


def _detail_similarity(a, b):
    """0..1 from details found in both pictures in the same arrangement (so not by chance)."""
    import numpy as np
    import cv2
    if a["des"] is None or b["des"] is None or a["pts"] is None or b["pts"] is None:
        return 0.0
    pairs = cv2.BFMatcher(cv2.NORM_L2).knnMatch(a["des"], b["des"].astype("float32"), k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < 6:
        return 0.0
    src = np.float32([a["pts"][m.queryIdx] for m in good])
    dst = np.float32([b["pts"][m.trainIdx] for m in good])
    _, inl = cv2.findHomography(src, dst, cv2.RANSAC, 6.0)
    n = int(inl.sum()) if inl is not None else 0
    return 0.0 if n < 6 else min(1.0, (n - 4) / 24)


def _orb_similarity(a, b):
    """0..1 from how many small corner patterns the two pictures share (quick, works on plain parts too)."""
    import cv2
    if a.get("orb") is None or b.get("orb") is None:
        return 0.0
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(a["orb"], b["orb"], k=2)
    good = sum(1 for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance)
    return min(1.0, good / max(12.0, 0.12 * min(a.get("norb", 0), b.get("norb", 0))))


def _ai_look(a, b):
    """0..1 from the AI model: about 0.84 (cosine) for two photos of the same part, under 0.6 for most other parts."""
    if a.get("emb") is None or b.get("emb") is None:
        return None
    return min(1.0, max(0.0, (float(a["emb"] @ b["emb"]) - 0.35) / 0.5))


def _part_score(q, feat, detailed=True):
    """0..1. Colours and outline of the part count first; shared details add to it only as far as the colours
    agree too, so a look-alike in another colour (a green cell vs a blue one) is not taken for it."""
    quick, colour = _quick_similarity(q, feat)
    try:
        detail = max(_detail_similarity(q, feat), _orb_similarity(q, feat)) if detailed else 0.0
    except Exception:
        detail = 0.0
    sc = (quick + 0.4 * detail * colour * colour) / 1.15
    if detailed and detail < 0.15:
        # no shared details at all (only a similar colour or rough outline): another part, however close the colours
        sc *= 0.8
    ai = _ai_look(q, feat)
    if ai is not None:
        # tested on 210 retaken photos of 70 parts (other angle, light, size, blur): the right part came first in
        # 93% with colours / outline / details alone, 99% together with the AI model (sure in 91% instead of 58%)
        sc = 0.5 * ai + 0.5 * sc
    return min(1.0, sc)


def warm_part_features():
    """Get every part photo ready for photo search when the app starts (in the background)."""
    try:  # load the picture tools now, so the first search does not wait for them
        import io
        from PIL import Image
        b = io.BytesIO()
        Image.new("RGB", (64, 48), (200, 200, 200)).save(b, "JPEG")
        _img_features(b.getvalue())
        import zxingcpp  # noqa: F401
    except Exception:
        pass
    try:
        conn = connect()
        for r in conn.execute("SELECT f.id, f.part_id, f.stored FROM part_photos f JOIN parts p ON p.id=f.part_id WHERE p.active=1").fetchall():
            _photo_views(r["id"], r["part_id"], r["stored"])
        conn.close()
    except Exception:
        pass


@app.post("/api/parts/identify/ready")
def identify_ready():
    """Someone is about to take a photo of a part: the program that removes the background starts now (it needs about
    10 s the first time), not when the photo arrives."""
    if not helper.p and time.time() - _warm.get("cut", 0) > 20:
        _warm["cut"] = time.time()

        def start():
            from PIL import Image
            b = io.BytesIO()
            Image.new("RGB", (64, 64), (200, 200, 200)).save(b, "PNG")
            with contextlib.suppress(Exception):
                helper.ask(do="cut", png=base64.b64encode(b.getvalue()).decode())
                helper.used = time.time()
        threading.Thread(target=start, daemon=True).start()
    return jsonify({"ok": True})


@app.post("/api/parts/identify")
def identify_part():
    got = request.files.get("photo")
    if not got:
        raise ApiError("No picture received.")
    data = got.read()
    c = db()
    warn = []
    look = _look_pool.submit(_img_features, data)  # what the part looks like, worked out while the label is looked for
    # 1. a label in the picture
    try:
        import zxingcpp
        for code in zxingcpp.read_barcodes(_open_rgb(data, 1600)):
            t = code.text.strip()
            m = re.fullmatch(r"SKP-(\d+)", t, re.I)
            ps = c.execute("SELECT * FROM parts WHERE id=? AND active=1", (int(m.group(1)),)).fetchall() if m else \
                c.execute("SELECT * FROM parts WHERE part_no=? COLLATE NOCASE AND active=1 AND part_no<>'' ORDER BY name COLLATE NOCASE", (t,)).fetchall()
            if ps:  # more than one when parts share the number
                return jsonify({"matches": [{**part_row(p, part_main_photo(c, p["id"])), "match": 100, "label": True} for p in ps],
                                "parts_with_photos": 1, "warn": []})
    except Exception:
        pass
    # 2. compare with the photos: first the new photo as taken (the saved photos also keep a copy with their background,
    # so like is compared with like). Only when that is not sure, also without its background, which takes longer;
    # the live camera (quick=1) never waits for that
    quick = request.form.get("quick") == "1"
    try:
        q = look.result()
    except Exception:
        raise ApiError("That picture could not be read. Please take it again.")
    if q.get("sharp") is not None and q["sharp"] < 40:
        warn.append("blurry")
    if q.get("bright") is not None and q["bright"] < 55:
        warn.append("dark")
    out, n = photo_matches(c, q)
    if n and not quick and not sure_match(out):
        cut = {}
        th = threading.Thread(target=lambda: cut.update(f=_cut_bytes(data)), daemon=True)
        th.start()
        th.join(timeout=8)
        if cut.get("f") is not None:
            out, n = photo_matches(c, [q, cut["f"]])
    return jsonify({"matches": out, "parts_with_photos": n, "warn": warn})


def sure_match(out):
    """The same rule as sureMatch in app.js: far enough ahead to be taken for the part."""
    if not out:
        return False
    m, gap = out[0]["match"], out[0].get("gap")
    return m >= 45 and (gap is None or gap >= 12) or m >= 40 and gap is not None and gap >= 25


def photo_matches(c, q, limit=5):
    """The parts whose photos look most like the features `q` (or the best of a list of them: the same photo with and
    without its background): [(part + match %), ...], and how many parts have photos.
    Tested on the store's photos (3 shots of a PCB, 2 of a screw): the same part from another shot scored 5-33% when
    a photo with its background was compared only with a cut-out one; 73-89% comparing like with like."""
    qs_all = q if isinstance(q, list) else [q]
    quick = {}  # part -> [(score, photo id, [(query, view)])]
    for ph in c.execute("""SELECT f.id, f.part_id, f.stored, f.ref FROM part_photos f JOIN parts p ON p.id=f.part_id
                           WHERE p.active=1""").fetchall():
        views = _photo_views(ph["id"], ph["part_id"], ph["stored"])
        if not views:
            continue
        best = 0.0
        for qq in qs_all:
            for feat in views:
                qs, col = _quick_similarity(qq, feat)
                ai = _ai_look(qq, feat)
                if ai is not None:
                    qs = 0.5 * qs + 0.5 * ai
                best = max(best, qs)
        quick.setdefault(ph["part_id"], []).append((best, ph["id"], [(qq, f) for qq in qs_all for f in views]))
    # the 25 closest parts by colour / outline (and every part with few photos) get the detailed check
    rank = sorted(quick, key=lambda pid: -max(x[0] for x in quick[pid]))
    # The detailed check is the slow part. Each pair's highest possible score is known beforehand, so the most promising
    # pairs go first and the rest is skipped as soon as nothing can still get into the best `limit` (the answer is the same)
    scores, todo = {pid: (0.0, None) for pid in rank}, []
    for k, pid in enumerate(rank):
        for _, fid, pairs in quick[pid]:
            for qq, feat in pairs:
                sc = _part_score(qq, feat, detailed=False)
                if k >= 25:
                    if sc > scores[pid][0]:
                        scores[pid] = (sc, fid)
                    continue
                gain = 0.4 * _quick_similarity(qq, feat)[1] ** 2 / 1.15 * (0.5 if _ai_look(qq, feat) is not None else 1)
                todo.append((min(1.0, sc + gain), pid, fid, qq, feat))
    todo.sort(key=lambda t: -t[0])
    while todo:
        floor = sorted((s for s, _ in scores.values()), reverse=True)[:limit]
        floor = floor[-1] if len(floor) == limit else 0.0
        todo = [t for t in todo if t[0] > max(floor, scores[t[1]][0])]
        now_, todo = todo[:6], todo[6:]
        for t, sc in zip(now_, _match_pool.map(lambda t: _part_score(t[3], t[4]), now_)):
            if sc > scores[t[1]][0]:
                scores[t[1]] = (sc, t[2])
    top = sorted(scores.items(), key=lambda kv: -kv[1][0])[:limit]
    out = []
    for pid, (sc, _) in top:
        p = c.execute("SELECT * FROM parts WHERE id=?", (pid,)).fetchone()
        photo = c.execute(FIRST_PHOTO, (pid,)).fetchone()[0]
        out.append({**part_row(p, photo), "match": round(100 * sc)})
    if out:  # how far the best one is ahead of the next: a clear lead means a sure match
        # with no other part to compare, there is no lead: only the match itself counts
        out[0]["gap"] = out[0]["match"] - out[1]["match"] if len(out) > 1 else None
    return out, len(quick)

def part_folder(pid):
    return os.path.join(FILES, "parts", str(int(pid)))


@app.post("/api/parts/<int:pid>/photos")
def add_part_photos(pid):
    w = (request.form.get("worker") or "").strip()
    if not w:
        raise ApiError("Please select your name (top right) before saving.")
    c = db()
    p = get_part(c, pid)
    got = request.files.getlist("files")
    if not got:
        raise ApiError("No picture received.")
    ref = 1 if request.form.get("ref") == "1" else 0
    old = None  # the photo this one replaces: the same photo, turned or cropped
    if request.form.get("replaces"):
        old = c.execute("SELECT * FROM part_photos WHERE id=? AND part_id=? AND ref=0", (request.form["replaces"], pid)).fetchone()
        if not old or len(got) != 1 or ref:
            raise ApiError("This photo was changed by someone else. Close and open the part again.")
    folder = part_folder(pid)
    os.makedirs(folder, exist_ok=True)
    names = []
    for f in got:
        name = os.path.basename((f.filename or "photo").replace("\\", "/")).strip() or "photo"
        if not (f.mimetype or "").lower().startswith("image/"):
            raise ApiError(f"{name} is not a picture.")
        ext = os.path.splitext(name)[1][:12]
        stored = os.urandom(12).hex() + "".join(ch for ch in ext if ch.isalnum() or ch == ".")
        path = os.path.join(folder, stored)
        f.save(path)
        size = os.path.getsize(path)
        if size > MAX_FILE_MB * 1024 * 1024:
            os.remove(path)
            raise ApiError(f"{name} is larger than {MAX_FILE_MB} MB.")
        mime = f.mimetype
        hand = request.files.get("mask")
        if not ref and hand:  # the background was already painted by hand (Add part): use that
            import numpy as np
            from PIL import Image
            im = _open_rgb(path, 2000)
            mk = Image.open(hand)
            mk = mk.getchannel("A") if mk.mode in ("RGBA", "LA") else mk.convert("L")
            a = np.asarray(mk.resize(im.size), "float32") / 255
            if (a > 0.5).mean() >= 0.002:
                base, ext = os.path.splitext(stored)
                os.replace(path, os.path.join(folder, f"orig_{base}{ext}"))
                stored, mime = _save_cut(folder, base, im, a), "image/jpeg"
                size = os.path.getsize(os.path.join(folder, stored))
        elif not ref and request.form.get("keep_bg") != "1":  # shown photos: the part on white, without the table around it
            cut = cut_background(path)
            if cut:
                stored, mime = cut, "image/jpeg"
                size = os.path.getsize(os.path.join(folder, stored))
        cur = c.execute("INSERT INTO part_photos(part_id, name, stored, size, mime, uploaded_by, uploaded_at, ref, pos) VALUES(?,?,?,?,?,?,?,?,?)",
                        (pid, name, stored, size, mime, old["uploaded_by"] if old else w, old["uploaded_at"] if old else now(), ref, (old["pos"] or old["id"]) if old else None))
        threading.Thread(target=_photo_views, args=(cur.lastrowid, pid, stored), daemon=True).start()  # ready for photo search
        names.append(name)
    if ref:  # keep the 12 newest learned pictures of a part
        for x in c.execute("SELECT id, stored FROM part_photos WHERE part_id=? AND ref=1 ORDER BY id DESC LIMIT -1 OFFSET 12", (pid,)).fetchall():
            c.execute("DELETE FROM part_photos WHERE id=?", (x["id"],))
            _forget_photo(pid, x["id"], x["stored"])
        log(c, w, "Photo search learned", f"{part_label(p)}: a confirmed picture is kept to find it better next time")
    elif old:
        c.execute("DELETE FROM part_photos WHERE id=?", (old["id"],))
        _forget_photo(pid, old["id"], old["stored"])
        log(c, w, "Part photo changed", f"{part_label(p)}: {old['name']} - turned or cropped")
    else:
        log(c, w, "Part photo added", f"{part_label(p)}: " + ", ".join(names))
    changed()
    return jsonify(part_payload(c, pid))


@app.get("/api/partphotos/<int:fid>")
def part_photo(fid):
    f = db().execute("SELECT * FROM part_photos WHERE id=?", (fid,)).fetchone()
    if not f:
        raise ApiError("Picture not found.", 404)
    folder = part_folder(f["part_id"])
    if request.args.get("thumb"):  # small copy for the list (about 15 KB instead of a 3 MB phone photo)
        tname = "thumb_" + os.path.splitext(f["stored"])[0] + ".jpg"
        if not os.path.exists(os.path.join(folder, tname)):
            try:
                from PIL import Image, ImageOps
                with Image.open(os.path.join(folder, f["stored"])) as im:
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    im.thumbnail((360, 360))
                    im.save(os.path.join(folder, tname), "JPEG", quality=80)
            except Exception:
                tname = None
        if tname:
            r = send_from_directory(folder, tname, mimetype="image/jpeg", max_age=86400)
            r.headers["X-Content-Type-Options"] = "nosniff"
            return r
    r = send_from_directory(folder, f["stored"], mimetype=f["mime"] or None, max_age=86400)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Content-Security-Policy"] = "sandbox"
    return r


@app.post("/api/partphotos/<int:fid>/original")
def part_photo_original(fid):
    """Put back the original of a cut-out photo (when the cut went wrong). A new picture id, so no old copy is shown."""
    w = need_worker(body())
    c = db()
    f = c.execute("SELECT * FROM part_photos WHERE id=?", (fid,)).fetchone()
    if not f:
        raise ApiError("Picture not found.", 404)
    p = get_part(c, f["part_id"])
    orig = _orig_of(f["part_id"], f["stored"])
    if not orig:
        raise ApiError("The original of this picture is not kept.")
    folder = part_folder(f["part_id"])
    stored = os.urandom(12).hex() + os.path.splitext(orig)[1]
    os.replace(os.path.join(folder, orig), os.path.join(folder, stored))
    ext = os.path.splitext(stored)[1].lower()
    mime = {".png": "image/png", ".heic": "image/heic", ".webp": "image/webp"}.get(ext, "image/jpeg")
    cur = c.execute("INSERT INTO part_photos(part_id, name, stored, size, mime, uploaded_by, uploaded_at, ref, pos) VALUES(?,?,?,?,?,?,?,0,?)",
                    (f["part_id"], f["name"], stored, os.path.getsize(os.path.join(folder, stored)), mime, f["uploaded_by"], f["uploaded_at"], f["pos"] or fid))
    c.execute("DELETE FROM part_photos WHERE id=?", (fid,))
    _forget_photo(f["part_id"], fid, f["stored"])
    threading.Thread(target=_photo_views, args=(cur.lastrowid, f["part_id"], stored), daemon=True).start()
    log(c, w, "Part photo changed", f"{part_label(p)}: {f['name']} - original with background put back")
    changed()
    return jsonify(part_payload(c, f["part_id"]))


# ---- smart background brush: the worker scribbles roughly over some background (or over a piece of the part to
# bring back); the whole area it belongs to is found (OpenCV GrabCut: colours inside vs outside, stopping at edges).
# Only the area joined to the stroke changes, so the rest of the picture stays as it was.
_smart_photos = {}  # token -> picture (small), for the strokes that follow in the same editor
_smart_lock = threading.Lock()


def _smart_area(rgb, mask, rem, keep, stroke, want_keep):
    """Where a stroke should take effect: like a magic wand, everything joined to the stroke that has the colour of
    what was painted over (the picture smoothed first, so the grain of a bench or the glare on it does not stop it),
    then its edge laid along the part's edge with GrabCut - which may only move it a little, never spread it."""
    import numpy as np
    import cv2
    h, w = mask.shape
    # only what can change: removing works on what is kept now, bringing back on what is removed now
    open_ = ~mask if want_keep else mask
    sm = cv2.bilateralFilter(cv2.GaussianBlur(rgb, (0, 0), 1.2), 9, 40, 7)
    lab = cv2.cvtColor(sm, cv2.COLOR_RGB2LAB).astype("float32")
    seed = stroke & open_
    if seed.sum() < 5:
        return None
    px = lab[seed]
    mu = np.median(px, axis=0)
    d = np.linalg.norm(lab - mu, axis=2)
    spread = float(np.percentile(np.linalg.norm(px - mu, axis=1), 90))
    t = min(38.0, max(14.0, 1.6 * spread + 8))  # wider when the painted area itself varies (glare on a bench)
    similar = (d < t) & open_
    # not across a clear edge: strong outlines in the picture stop it
    edges = cv2.Canny(cv2.cvtColor(sm, cv2.COLOR_RGB2GRAY), 50, 130) > 0
    similar &= ~cv2.dilate(edges.astype("uint8"), np.ones((2, 2), "uint8")).astype(bool) | seed
    similar = cv2.morphologyEx(similar.astype("uint8"), cv2.MORPH_CLOSE, np.ones((5, 5), "uint8")).astype(bool) & open_
    n, lab_ = cv2.connectedComponents(similar.astype("uint8"), connectivity=4)
    touch = np.unique(lab_[seed & (lab_ > 0)])
    region = np.isin(lab_, touch[touch > 0]) | seed
    # tidy the edge with GrabCut, only in a band around the region
    band = cv2.dilate(region.astype("uint8"), np.ones((15, 15), "uint8")).astype(bool) & open_
    gc = np.full((h, w), cv2.GC_BGD if want_keep else cv2.GC_FGD, "uint8")  # outside what can change: as it is
    if want_keep:  # bring back: the region becomes "part", the rest of what is removed stays removed
        gc[band] = cv2.GC_PR_BGD
        gc[region] = cv2.GC_PR_FGD
        gc[mask] = cv2.GC_FGD
        gc[keep] = cv2.GC_FGD
        gc[rem & ~stroke] = cv2.GC_BGD
        gc[seed] = cv2.GC_FGD
    else:
        gc[band] = cv2.GC_PR_FGD
        gc[region] = cv2.GC_PR_BGD
        gc[~mask] = cv2.GC_BGD
        gc[rem] = cv2.GC_BGD
        gc[keep & ~stroke] = cv2.GC_FGD
        gc[seed] = cv2.GC_BGD
    if (gc % 2 == 1).any() and (gc % 2 == 0).any():
        ys, xs = np.nonzero(band)
        m = 20
        y0, y1, x0, x1 = max(0, ys.min() - m), min(h, ys.max() + m + 1), max(0, xs.min() - m), min(w, xs.max() + m + 1)
        sub = gc[y0:y1, x0:x1].copy()
        try:
            bgm, fgm = np.zeros((1, 65), "float64"), np.zeros((1, 65), "float64")
            cv2.grabCut(cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2BGR), sub, None, bgm, fgm, 3, cv2.GC_INIT_WITH_MASK)
            fg = (sub == cv2.GC_FGD) | (sub == cv2.GC_PR_FGD)
            res = np.zeros((h, w), bool)
            res[y0:y1, x0:x1] = fg if want_keep else ~fg
            res &= band
            n, l2 = cv2.connectedComponents(res.astype("uint8"), connectivity=8)
            t2 = np.unique(l2[seed & (l2 > 0)])
            res = np.isin(l2, t2[t2 > 0])
            if res.sum() >= 0.5 * region.sum():  # GrabCut agrees, more or less: take its edge
                region = res | seed
        except cv2.error:
            pass
    return region & open_ | seed


@app.post("/api/photo/smart")
def photo_smart():
    """Fields: photo (once; afterwards token), mask (PNG, white = kept), hints (PNG: red = remove, green = keep,
    all strokes so far), last (PNG: the newest stroke). All at the same small size. Returns a PNG of the same size:
    red = remove there, green = bring back there, transparent = leave."""
    import io
    import numpy as np
    import cv2
    from PIL import Image
    token = request.form.get("token") or ""
    with _smart_lock:
        rgb = _smart_photos.get(token)
    if rgb is None:
        got = request.files.get("photo")
        if not got:
            raise ApiError("Please open the editor again.", 410)
        rgb = np.asarray(Image.open(got.stream).convert("RGB"))
        token = os.urandom(8).hex()
        with _smart_lock:
            _smart_photos[token] = rgb
            while len(_smart_photos) > 12:
                _smart_photos.pop(next(iter(_smart_photos)))

    def png(field, mode):
        f = request.files.get(field)
        if not f:
            raise ApiError("Missing " + field)
        im = Image.open(f.stream).convert(mode)
        if im.size != (rgb.shape[1], rgb.shape[0]):
            im = im.resize((rgb.shape[1], rgb.shape[0]), Image.NEAREST)
        return np.asarray(im)
    mask = png("mask", "L") > 127
    hints = png("hints", "RGBA")
    last = png("last", "RGBA")
    rem = (hints[..., 3] > 0) & (hints[..., 0] > 127)
    keep = (hints[..., 3] > 0) & (hints[..., 1] > 127) & ~rem
    stroke = last[..., 3] > 0
    want_keep = bool(((last[..., 1] > 127) & stroke).sum() > ((last[..., 0] > 127) & stroke).sum())
    paint = (0, 255, 0, 255) if want_keep else (255, 0, 0, 255)
    out = np.zeros(mask.shape + (4,), "uint8")
    out[stroke] = paint  # what was painted always counts
    try:
        area = _smart_area(rgb, mask, rem, keep, stroke, want_keep)
        if area is not None:
            out[area] = paint
    except Exception:
        app.logger.exception("smart brush")
    b = io.BytesIO()
    Image.fromarray(out, "RGBA").save(b, "PNG")
    r = Response(b.getvalue(), mimetype="image/png")
    r.headers["X-Token"] = token
    return r


@app.post("/api/photo/cut")
def photo_cut_preview():
    """What a photo looks like with its background removed (shown before the part is saved). Nothing is kept."""
    import base64
    import io
    import shutil
    import tempfile
    from PIL import Image
    got = request.files.get("photo")
    if not got:
        raise ApiError("No picture received.")
    tmp = tempfile.mkdtemp(prefix="seakuda_cut_")
    try:
        path = os.path.join(tmp, "p" + (os.path.splitext(got.filename or "")[1][:8] or ".jpg"))
        got.save(path)
        name = cut_background(path)
        if not name:
            return jsonify({"preview": None, "mask": None})
        with Image.open(os.path.join(tmp, name)) as im:
            im = im.convert("RGB")
            im.thumbnail((700, 700))
            b = io.BytesIO()
            im.save(b, "JPEG", quality=85)
        with Image.open(os.path.join(tmp, "mask_" + os.path.splitext(name)[0] + ".png")) as mk:  # for editing by hand
            mb = io.BytesIO()
            mk.convert("L").save(mb, "PNG", optimize=True)
        return jsonify({"preview": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode(),
                        "mask": "data:image/png;base64," + base64.b64encode(mb.getvalue()).decode()})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@app.get("/api/partphotos/<int:fid>/edit/<what>")
def part_photo_edit_src(fid, what):
    """For removing the background by hand: the original photo (as shown in the editor) and what is kept (mask)."""
    import io
    from PIL import Image
    f = db().execute("SELECT * FROM part_photos WHERE id=?", (fid,)).fetchone()
    if not f or what not in ("photo", "mask"):
        raise ApiError("Picture not found.", 404)
    folder = part_folder(f["part_id"])
    orig = _orig_of(f["part_id"], f["stored"])
    im = _open_rgb(os.path.join(folder, orig or f["stored"]), 2000)
    base = os.path.splitext(f["stored"])[0]
    buf = io.BytesIO()
    if what == "photo":
        im.save(buf, "JPEG", quality=90)
        mime = "image/jpeg"
    else:
        mp = os.path.join(folder, f"mask_{base}.png")
        m = Image.open(mp).convert("L") if orig and os.path.exists(mp) else Image.new("L", im.size, 255)
        if m.size != im.size:
            m = m.resize(im.size)
        m.save(buf, "PNG")
        mime = "image/png"
    r = app.response_class(buf.getvalue(), mimetype=mime)
    r.headers["Cache-Control"] = "no-store"
    return r


@app.get("/api/partphotos/<int:fid>/automask")
def part_photo_automask(fid):
    """The background worked out again (newest method) for the editor: a mask the worker can still change before saving."""
    import io
    import shutil
    import tempfile
    from PIL import Image
    f = db().execute("SELECT * FROM part_photos WHERE id=?", (fid,)).fetchone()
    if not f:
        raise ApiError("Picture not found.", 404)
    folder = part_folder(f["part_id"])
    src = os.path.join(folder, _orig_of(f["part_id"], f["stored"]) or f["stored"])
    tmp = tempfile.mkdtemp(prefix="seakuda_cut_")
    try:
        path = os.path.join(tmp, "p" + os.path.splitext(src)[1])
        _open_rgb(src, 2000).save(path, "JPEG", quality=95)
        if not cut_background(path):
            raise ApiError("The part could not be told from the background in this photo. Paint it by hand instead.")
        b = io.BytesIO()
        Image.open(os.path.join(tmp, "mask_p.png")).save(b, "PNG")
        r = app.response_class(b.getvalue(), mimetype="image/png")
        r.headers["Cache-Control"] = "no-store"
        return r
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@app.post("/api/partphotos/<int:fid>/mask")
def part_photo_mask(fid):
    """Save a background removed (or fixed) by hand. A new picture id, so no old copy is shown."""
    import numpy as np
    from PIL import Image
    w = (request.form.get("worker") or "").strip()
    if not w:
        raise ApiError("Please select your name (top right) before saving.")
    got = request.files.get("mask")
    if not got:
        raise ApiError("Nothing received.")
    c = db()
    f = c.execute("SELECT * FROM part_photos WHERE id=?", (fid,)).fetchone()
    if not f:
        raise ApiError("Picture not found.", 404)
    p = get_part(c, f["part_id"])
    folder = part_folder(f["part_id"])
    orig = _orig_of(f["part_id"], f["stored"]) or f["stored"]
    im = _open_rgb(os.path.join(folder, orig), 2000)
    m = Image.open(got)
    m = m.getchannel("A") if m.mode in ("RGBA", "LA") else m.convert("L")
    if m.size != im.size:
        m = m.resize(im.size)
    a = np.asarray(m, "float32") / 255
    if (a > 0.5).mean() < 0.002:
        raise ApiError("Nothing of the part is left. Paint back what belongs to the part, or cancel.")
    new_base = os.urandom(12).hex()
    ext = os.path.splitext(orig)[1]
    os.replace(os.path.join(folder, orig), os.path.join(folder, f"orig_{new_base}{ext}"))
    stored = _save_cut(folder, new_base, im, a)
    cur = c.execute("INSERT INTO part_photos(part_id, name, stored, size, mime, uploaded_by, uploaded_at, ref, pos) VALUES(?,?,?,?,?,?,?,0,?)",
                    (f["part_id"], f["name"], stored, os.path.getsize(os.path.join(folder, stored)), "image/jpeg", f["uploaded_by"], f["uploaded_at"], f["pos"] or fid))
    c.execute("DELETE FROM part_photos WHERE id=?", (fid,))
    _forget_photo(f["part_id"], fid, f["stored"])  # the original was moved away first, so it stays
    threading.Thread(target=_photo_views, args=(cur.lastrowid, f["part_id"], stored), daemon=True).start()
    log(c, w, "Part photo changed", f"{part_label(p)}: {f['name']} - background removed by hand")
    changed()
    return jsonify(part_payload(c, f["part_id"]))


@app.delete("/api/partphotos/<int:fid>")
def delete_part_photo(fid):
    w = need_worker(body())
    c = db()
    f = c.execute("SELECT * FROM part_photos WHERE id=?", (fid,)).fetchone()
    if not f:
        raise ApiError("Picture not found.", 404)
    p = get_part(c, f["part_id"])
    c.execute("DELETE FROM part_photos WHERE id=?", (fid,))
    _forget_photo(f["part_id"], fid, f["stored"])
    log(c, w, "Part photo removed", f"{part_label(p)}: {f['name']}")
    changed()
    return jsonify(part_payload(c, p["id"]))


# ---------------------------------------------------------------- production batches
# Production is not continuous: each run (e.g. 8 sets for one delivery) is a batch. New units and sets go into
# the current batch. A closed batch is kept forever and can be viewed, but is read-only.
def batch_brief(c, bid):
    b = c.execute("SELECT id, name, status FROM batches WHERE id=?", (bid,)).fetchone() if bid else None
    return dict(b, current=b["id"] == current_batch(c)["id"]) if b else None


def moved_units(c, bid, code, out=True):
    """How many units of a product made in this batch are now in another one (or, out=False, came from another one)."""
    here, there = ("home_batch", "batch_id") if out else ("batch_id", "home_batch")
    return rows(c.execute(f"""SELECT b.id, b.name, COUNT(*) n FROM units u JOIN batches b ON b.id=u.{there}
                              WHERE u.{here}=? AND u.{there}<>? AND u.product=? GROUP BY b.id ORDER BY b.id""", (bid, bid, code)))


def batch_list(c):
    cur = current_batch(c)["id"]
    out = []
    for b in c.execute("SELECT * FROM batches ORDER BY id DESC").fetchall():
        n = c.execute("SELECT COUNT(*) FROM units WHERE batch_id=?", (b["id"],)).fetchone()[0]
        out.append({**dict(b), "current": b["id"] == cur, "units": n, "sets": set_counts(c, b["id"])})
    return out


def batch_leftovers(c, bid):
    """What is not finished in a batch: sets that are not finished (a product missing, steps left or the
    battery not discharged), and units not scrapped that are not in a finished set (loose, or inside one of
    those sets). Finished sets and their units stay in the batch when it closes."""
    fin = excel_export.SET_FINISHED
    sets = [r[0] for r in c.execute(f"SELECT ss.id FROM ship_sets ss WHERE ss.batch_id=? AND NOT {fin}", (bid,))]
    units = [r[0] for r in c.execute(
        f"""SELECT id FROM units WHERE batch_id=? AND state IN ('active', 'hold')
            AND (set_id IS NULL OR set_id IN (SELECT ss.id FROM ship_sets ss WHERE NOT {fin}))""", (bid,))]
    return {"sets": sets, "units": units}


def clean_batch(c, d, bid=None):
    name = " ".join((d.get("name") or "").split())[:60]
    if not name:
        raise ApiError("Please enter the purchase number.")
    if c.execute("SELECT 1 FROM batches WHERE name=? COLLATE NOCASE AND id IS NOT ?", (name, bid)).fetchone():
        raise ApiError(f"Purchase number '{name}' is already used by another batch.")
    t = str(d.get("target_sets") or "").strip()
    if t and (not t.isdigit() or int(t) > 100000):
        raise ApiError("Number of sets must be a whole number.")
    due = (d.get("due") or "").strip()[:10]
    if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
        raise ApiError("Delivery date must look like 2027-01-31.")
    targets = d.get("targets") or {}
    if isinstance(targets, str):  # as stored in the database
        targets = json.loads(targets or "{}")
    codes = {r[0] for r in c.execute("SELECT code FROM products")}
    clean = {}
    for code, v in targets.items():
        v = str(v if v is not None else "").strip()
        if code in codes and v:
            if not v.isdigit() or int(v) > 100000:
                raise ApiError("Target units must be whole numbers.")
            if int(v):
                clean[code] = int(v)
    return {"name": name, "target_sets": int(t) if t else None, "customer": (d.get("customer") or "").strip()[:80],
            "due": due, "remark": (d.get("remark") or "").strip()[:300], "targets": json.dumps(clean) if clean else ""}


def close_batch(c, b, w, move_to=None):
    left = batch_leftovers(c, b["id"])
    moved = ""
    if move_to and (left["sets"] or left["units"]):
        to = get_batch(c, move_to)
        for sid in left["sets"]:
            c.execute("UPDATE ship_sets SET batch_id=? WHERE id=?", (to["id"], sid))
        for uid in left["units"]:
            c.execute("UPDATE units SET batch_id=? WHERE id=?", (to["id"], uid))
        moved = f"; moved {len(left['units'])} unfinished unit(s) and {len(left['sets'])} set(s) to {to['name']}"
    c.execute("UPDATE batches SET status='Closed', closed_by=?, closed_at=? WHERE id=?", (w, now(), b["id"]))
    log(c, w, "Batch closed", b["name"] + moved, batch=b["id"])


@app.get("/api/batches")
def list_batches():
    c = db()
    return jsonify([{**b, "leftovers": {k: len(v) for k, v in batch_leftovers(c, b["id"]).items()}} for b in batch_list(c)])


@app.post("/api/batches")
def create_batch():
    """Start a new batch: it becomes the current one of this device and of new devices. Optionally close the old current batch, moving what
    is unfinished in it into the new batch."""
    d = body()
    w = need_worker(d)
    c = db()
    f = clean_batch(c, d)
    old = current_batch(c)
    cur = c.execute("""INSERT INTO batches(name, target_sets, customer, due, remark, targets, created_by, created_at)
                       VALUES(?,?,?,?,?,?,?,?)""", (*f.values(), w, now()))
    bid = cur.lastrowid
    c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('current_batch', ?)", (str(bid),))
    log(c, w, "Batch started", f["name"] + (f" - {f['target_sets']} sets" if f["target_sets"] else "")
        + (f" for {f['customer']}" if f["customer"] else "") + (f", due {f['due']}" if f["due"] else ""), batch=bid)
    if d.get("close_current") and old["status"] == "Open":
        close_batch(c, old, w, bid if d.get("move_leftovers", True) else None)
    changed()
    return jsonify({"ok": True, "id": bid})


@app.patch("/api/batches/<int:bid>")
def edit_batch(bid):
    d = body()
    w = need_worker(d)
    c = db()
    b = get_batch(c, bid)
    f = clean_batch(c, {**dict(b), **d}, bid)
    c.execute("UPDATE batches SET name=?, target_sets=?, customer=?, due=?, remark=?, targets=? WHERE id=?", (*f.values(), bid))
    log(c, w, "Batch edited", b["name"] + (f" → {f['name']}" if f["name"] != b["name"] else ""), batch=bid)
    changed()
    return jsonify({"ok": True})


@app.post("/api/batches/<int:bid>/close")
def close_batch_route(bid):
    d = body()
    w = need_worker(d)
    c = db()
    b = get_batch(c, bid)
    if b["status"] == "Closed":
        raise ApiError(f"{b['name']} is already closed.")
    cur = current_batch(c)
    if cur["id"] == bid:
        raise ApiError(f"{b['name']} is the current batch. Start the next batch first (it can close this one for you).")
    close_batch(c, b, w, cur["id"] if d.get("move_leftovers") else None)
    changed()
    return jsonify({"ok": True})


@app.post("/api/batches/<int:bid>/reopen")
def reopen_batch(bid):
    d = body()
    w = need_worker(d)
    c = db()
    b = get_batch(c, bid)
    if b["status"] != "Closed":
        raise ApiError(f"{b['name']} is not closed.")
    c.execute("UPDATE batches SET status='Open', closed_by=NULL, closed_at=NULL WHERE id=?", (bid,))
    log(c, w, "Batch reopened", b["name"] + (f" ({d['reason']})" if d.get("reason") else ""), batch=bid)
    changed()
    return jsonify({"ok": True})


@app.get("/api/batches/<int:bid>/report")
def batch_report(bid):
    """Everything about one batch on one page: sets, units, first-pass yield and where units failed."""
    c = db()
    b = get_batch(c, bid)
    prods = []
    for p in c.execute("SELECT code, name, in_set FROM products ORDER BY sort").fetchall():
        st = {r["status"]: r["n"] for r in c.execute(
            "SELECT status, COUNT(*) n FROM units WHERE product=? AND batch_id=? GROUP BY status", (p["code"], bid))}
        done = c.execute("SELECT COUNT(*) FROM units WHERE product=? AND batch_id=? AND completed_at IS NOT NULL",
                         (p["code"], bid)).fetchone()[0]
        fp = c.execute("""SELECT COUNT(*) FROM units u WHERE product=? AND batch_id=? AND completed_at IS NOT NULL
                          AND NOT EXISTS (SELECT 1 FROM records r WHERE r.unit_id=u.id AND r.attempts>1)""",
                       (p["code"], bid)).fetchone()[0]
        fails = c.execute("""SELECT COUNT(*) FROM fail_events f JOIN units u ON u.id=f.unit_id
                             WHERE u.product=? AND u.batch_id=?""", (p["code"], bid)).fetchone()[0]
        prods.append({"code": p["code"], "name": p["name"], "moved_out": moved_units(c, bid, p["code"]),
                      "moved_in": moved_units(c, bid, p["code"], False), "total": sum(st.values()), "counts": st, "fails": fails,
                      "target": (json.loads(b["targets"]) if b["targets"] else {}).get(p["code"]),
                      "first_pass_yield": round(100 * fp / done, 1) if done else None})
    top = rows(c.execute("""SELECT s.id, s.name step, s.product, COUNT(*) n, COUNT(DISTINCT f.unit_id) units
                            FROM fail_events f JOIN units u ON u.id=f.unit_id JOIN steps s ON s.id=f.step_id
                            WHERE u.batch_id=? GROUP BY s.id ORDER BY n DESC, s.name LIMIT 6""", (bid,)))
    sets = rows(c.execute(f"""SELECT ss.id, ss.set_no, ss.serial, ss.status, ss.ship_ref, ss.shipped_at, ss.dis_soc, ss.dis_at,
                               {excel_export.SET_FINISHED} AS finished,
                               (SELECT COUNT(*) FROM set_files f WHERE f.set_id=ss.id AND LOWER(f.name) LIKE '%.csv') AS csv
                             FROM ship_sets ss WHERE ss.batch_id=? ORDER BY ss.set_no""", (bid,)))
    span = c.execute("SELECT MIN(created_at), MAX(completed_at) FROM units WHERE batch_id=?", (bid,)).fetchone()
    last_ship = c.execute("SELECT MAX(shipped_at) FROM ship_sets WHERE batch_id=?", (bid,)).fetchone()[0]
    return jsonify({"batch": {**dict(b), "current": b["id"] == current_batch(c)["id"]}, "products": prods,
                    "top_fails": top, "sets": sets, "set_counts": set_counts(c, bid),
                    "first_unit": span[0], "last_completed": span[1], "last_shipped": last_ship,
                    "leftovers": {k: len(v) for k, v in batch_leftovers(c, bid).items()}})


@app.post("/api/units/<int:uid>/batch")
def move_unit_batch(uid):
    """A unit is moved to another open batch (batch_id), or, without one, into the current batch. Its records, photos
    and history stay with it, and the batch it was made in still lists it. Packed units are taken out of the set first."""
    d = body()
    w = need_worker(d)
    c = db()
    u = get_unit(c, uid)
    to = get_batch(c, int(d["batch_id"])) if str(d.get("batch_id") or "").isdigit() else current_batch(c)
    if to["status"] == "Closed":
        raise ApiError(f"{to['name']} is closed. Reopen it first.")
    if u["batch_id"] == to["id"]:
        raise ApiError(f"{u['serial']} is already in {to['name']}.")
    if u["state"] in ("shipped", "scrapped"):
        raise ApiError(f"{u['serial']} is {u['state']} and stays in its batch.")
    if u["set_id"]:
        raise ApiError(f"{u['serial']} is packed in a set. Take it out of the set first.")
    old = c.execute("SELECT name FROM batches WHERE id=?", (u["batch_id"],)).fetchone()
    c.execute("UPDATE units SET batch_id=?, updated_at=?, updated_by=? WHERE id=?", (to["id"], now(), w, uid))
    log(c, w, "Moved to batch", f"{old['name'] if old else '?'} → {to['name']}", u["product"], u["serial"])
    changed()
    return unit_detail(uid)


@app.get("/download/excel/batch/<int:bid>")
def download_batch_excel(bid):
    c = db()
    b = get_batch(c, bid)
    import tempfile
    path = os.path.join(tempfile.gettempdir(), f"seakuda_batch_{bid}_{os.urandom(4).hex()}.xlsx")
    conn = connect()
    try:
        excel_export.build(conn, path, now(), batch_id=bid)
    finally:
        conn.close()
    with open(path, "rb") as fh:
        data = fh.read()
    os.remove(path)
    import io
    safe = re.sub(r"[^\w\- ]+", "", b["name"]).strip().replace(" ", "_") or f"Batch_{bid}"
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"Seakuda_{safe}_{today()}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- routes: log / excel
def log_parts(c, entries):
    """Which parts an activity line is about: [[the words in the line, part id]], so the page can open the part from there.
    Found by the part number, or by the whole name for a part without one. Parts taken out of the inventory have no link."""
    mine = [e for e in entries if (e["action"] or "").startswith(("Part ", "Parts list", "Stock ", "Photo search"))]
    if not mine:
        return entries
    numbers, names, pats = {}, {}, []
    for p in c.execute("SELECT id, part_no, name FROM parts WHERE active=1 ORDER BY id"):
        no, name = (p["part_no"] or "").strip(), p["name"].strip()
        if not no and not name:
            no = f"SKP-{p['id']}"
        if no:  # the number with the name first: parts can share a number
            if name:
                numbers[f"{no} {name}".lower()] = p["id"]
            numbers[no.lower()] = None if no.lower() in numbers else p["id"]  # shared and the name is not known: no link, never the wrong part
            if name:
                pats.append((len(no) + 1 + len(name), re.escape(f"{no} {name}") + r"(?![\w-])"))
            pats.append((len(no), re.escape(no) + r"(?![\w-])"))
        else:
            names[name.lower()] = p["id"]
            pats.append((len(name), re.escape(name) + r"(?=:| @| \(| x[\d.]|;|$)"))
    if not pats:
        return entries
    any_part = "(" + "|".join(p for _, p in sorted(pats, key=lambda x: -x[0])) + ")"
    first, listed = re.compile("^" + any_part, re.I), re.compile(r"(?:: |; )[+-]?" + any_part, re.I)
    for e in mine:
        got = []
        for m in (listed.finditer(e["detail"] or "") if e["action"].startswith("Parts list") else [first.match(e["detail"] or "")]):
            if m:
                t = m.group(1).lower()
                pid = names.get(t) or next((numbers[k] for k in sorted(numbers, key=len, reverse=True) if t == k or t.startswith(k + " ")), None)
                if pid:
                    got.append([m.group(1), pid])
        if got:
            e["parts"] = got
    return entries


@app.get("/api/log")
def get_log():
    c = db()
    where, args = ["1=1"], []
    for f in ("product", "worker"):
        if request.args.get(f):
            where.append(f"{f}=?"); args.append(request.args[f])
    if request.args.get("q"):
        q = f"%{request.args['q']}%"
        where.append("(serial LIKE ? OR action LIKE ? OR detail LIKE ? OR b.name LIKE ?)"); args += [q] * 4
    if request.args.get("date"):
        where.append("ts LIKE ?"); args.append(request.args["date"] + "%")
    n = min(max(request.args.get("limit", 1000, type=int), 1), 20000)
    return jsonify(log_parts(c, rows(c.execute(f"{LOG_SELECT} AND {' AND '.join(where)} ORDER BY log.id DESC LIMIT ?", args + [n]))))


@app.post("/api/export")
def export():
    excel.export_now()
    return jsonify(excel.status)


@app.get("/api/backup")
def backup_status():
    return jsonify(offsite.status)


@app.post("/api/backup")
def backup_run():
    st = offsite.backup_now()
    log(db(), body().get("worker") or "", "Backup made", st.get("message", ""))
    db().commit()
    if not st.get("ok"):
        raise ApiError(st.get("message") or "Backup failed.", 500)
    return jsonify(st)


# ---------------------------------------------------------------- camera barcode / QR decoding
_QR = None


def qr_formats(zxingcpp):
    """QR + Micro QR. New zxing-cpp wants a tuple (the old 'a | b' form warns); older versions need 'a | b'."""
    global _QR
    if _QR is None:
        from PIL import Image
        both = (zxingcpp.BarcodeFormat.QRCode, zxingcpp.BarcodeFormat.MicroQRCode)
        try:
            zxingcpp.read_barcodes(Image.new("L", (8, 8), 255), formats=both)
            _QR = both
        except TypeError:
            _QR = zxingcpp.BarcodeFormat.QRCode | zxingcpp.BarcodeFormat.MicroQRCode
    return _QR


SCAN_LOG = []  # last 30 camera reads, to see why a phone can't scan
SCAN_LOG_FILE = os.path.join(DATA, "scan_log.txt")


def scan_note(**info):
    """Remember a scan attempt (memory + data/scan_log.txt) so a phone that can't scan can be diagnosed."""
    info = {"at": now(), "from": client_ip(), "agent": request.headers.get("User-Agent", "")[:140], **info}
    SCAN_LOG.append(info)
    del SCAN_LOG[:-30]
    try:
        if os.path.exists(SCAN_LOG_FILE) and os.path.getsize(SCAN_LOG_FILE) > 2_000_000:
            os.replace(SCAN_LOG_FILE, SCAN_LOG_FILE + ".old")
        with open(SCAN_LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(info, ensure_ascii=False) + "\n")
    except OSError:
        pass


@app.get("/api/decode/log")
def decode_log():
    return jsonify(SCAN_LOG[::-1])


@app.post("/api/scan/report")
def scan_report():
    """The phone reports each step of a photo scan (and any error) here."""
    d = body()
    scan_note(event="phone", stage=str(d.get("stage", ""))[:40], detail=str(d.get("detail", ""))[:300])
    return jsonify({"ok": True})


@app.post("/api/decode")
def decode_image():
    """Phones send a camera frame or photo; we read any barcode / QR code in it (works offline)."""
    try:
        import io
        import zxingcpp
        from PIL import Image, ImageOps
        try:  # iPhone photos can be HEIC
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
    except ImportError:
        raise ApiError("Barcode reader not installed. Run: python -m pip install --user -r requirements.txt", 500)
    t0 = time.time()
    f = request.files.get("image")
    raw = f.read() if f else request.get_data()
    kind = (f.mimetype if f else request.content_type) or ""
    if not raw:
        scan_note(event="decode", error="no image received", type=kind)
        raise ApiError("No image received")
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw)))
    except Exception as e:
        scan_note(event="decode", error=f"cannot open picture: {e}", type=kind, bytes=len(raw), head=raw[:16].hex())
        raise ApiError("Could not read the picture (unsupported photo format).")
    img = img.convert("L")
    # Try a few sizes: phone photos are large and a barcode can be lost at any single scale.
    tries = [img]
    if max(img.size) > 1280:
        tries = []
        for size in (1280, 4000, 2000):
            if size < max(img.size) or size == 4000:
                t = img.copy()
                t.thumbnail((size, size))
                tries.append(t)
        w, h = img.size  # centre crop at full detail (where people aim)
        tries.append(img.crop((w // 6, h // 6, w - w // 6, h - h // 6)))
    # Labels carry a QR code (full serial) and a shorter 1D barcode: read the QR code only.
    QR = qr_formats(zxingcpp)
    w, h = img.size
    if max(img.size) <= 1280:  # live camera frame: also try the middle, where people aim
        tries.append(img.crop((w // 5, h // 5, w - w // 5, h - h // 5)))
    if max(img.size) <= 1000:  # small square from the live camera: enlarge + sharpen rescues slightly blurry codes
        from PIL import ImageFilter
        up = img.resize((img.width * 2, img.height * 2), Image.BICUBIC)
        tries += [up, up.filter(ImageFilter.UnsharpMask(radius=3, percent=200, threshold=0))]
    codes = []
    for t in tries:
        for binarizer in (zxingcpp.Binarizer.LocalAverage, zxingcpp.Binarizer.GlobalHistogram):
            codes = [r for r in zxingcpp.read_barcodes(t, formats=QR, binarizer=binarizer) if r.text.strip()]
            if codes:
                break
        if codes:
            break
    scan_note(event="decode", type=kind, size=f"{w}x{h}", bytes=len(raw), ms=int((time.time() - t0) * 1000),
              found=codes[0].text.strip() if codes else None)
    if not codes:
        return jsonify({"text": None, "all": []})
    return jsonify({"text": codes[0].text.strip(), "format": str(codes[0].format).split(".")[-1],
                    "all": [c.text.strip() for c in codes]})


# ---------------------------------------------------------------- main
def lan_ips():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(i for i in ips if not i.startswith("127."))


def open_window(url):
    """Open the app in its own window (Edge/Chrome app mode) so it feels like a desktop program."""
    import shutil
    import subprocess
    import webbrowser
    # Chrome first (the browser most people here actually use and have set up), Edge as fallback.
    candidates = [
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        shutil.which("chrome") or "",
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        shutil.which("msedge") or "",
    ]
    for exe in candidates:
        if exe and os.path.exists(exe):
            subprocess.Popen([exe, f"--app={url}", "--window-size=1440,900"])
            return
    webbrowser.open(url)


def ensure_cert():
    """Self-signed certificate so phones can use the live camera (browsers only allow it on HTTPS)."""
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    folder = os.path.join(DATA, "https")
    os.makedirs(folder, exist_ok=True)
    crt, key = os.path.join(folder, "seakuda.crt"), os.path.join(folder, "seakuda.key")
    ips = ["127.0.0.1"] + lan_ips()
    if os.path.exists(crt) and os.path.exists(key):
        try:
            cert = x509.load_pem_x509_certificate(open(crt, "rb").read())
            have = {str(i) for i in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)}
            if set(ips) <= have and cert.not_valid_after_utc > dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30):
                return crt, key
        except Exception:
            pass
    pk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Seakuda Production")])
    alt = [x509.DNSName("localhost"), x509.DNSName(socket.gethostname())] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(pk.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(start).not_valid_after(start + dt.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False).sign(pk, hashes.SHA256()))
    with open(key, "wb") as f:
        f.write(pk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    with open(crt, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return crt, key


def start_https(host, port):
    """Second listener on HTTPS (for phone cameras). Returns True if it started."""
    try:
        from cheroot import wsgi
        from cheroot.ssl.builtin import BuiltinSSLAdapter
        crt, key = ensure_cert()
    except Exception as e:  # missing components should never stop the main app
        print(f"  HTTPS      : not started ({e})")
        return False
    server = wsgi.Server((host, port), app, numthreads=8)
    server.ssl_adapter = BuiltinSSLAdapter(crt, key)
    threading.Thread(target=server.safe_start, daemon=True).start()
    return True


def keep_errors():
    """What goes wrong is written to data/error_log.txt (4 files of at most 1 MB), so it can be looked up later."""
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    out = [logging.StreamHandler()]
    with contextlib.suppress(OSError):
        out.append(logging.handlers.RotatingFileHandler(ERROR_LOG, maxBytes=1_000_000, backupCount=3, encoding="utf-8", delay=True))
    for h in out:
        h.setFormatter(fmt)
        logging.getLogger().addHandler(h)
    app.logger.setLevel(logging.INFO)
    logging.getLogger("waitress.queue").setLevel(logging.ERROR)  # "a request had to wait" is not an error
    threading.excepthook = lambda a: app.logger.error("in the background", exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    sys.excepthook = lambda *a: app.logger.critical("the website stopped", exc_info=a)
    app.logger.info("Seakuda started")


def full_speed(level):
    """Windows starts background programs slowly (low priority, saving power); this one has people waiting for it."""
    with contextlib.suppress(Exception):
        import ctypes
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = ctypes.c_void_p
        me = ctypes.c_void_p(k.GetCurrentProcess())
        k.SetPriorityClass(me, level)
        k.SetProcessInformation(me, 4, (ctypes.c_ulong * 3)(1, 1, 0), 12)  # no power saving for this program


if __name__ == "__main__":
    keep_errors()
    init_db()
    ensure_password(force="--reset-password" in os.sys.argv)
    auto_tick_existing_sets()
    excel.start()
    offsite.start()
    threading.Thread(target=warm_cycle_cache, daemon=True).start()
    threading.Thread(target=warm_part_features, daemon=True).start()
    threading.Thread(target=place_worker, daemon=True).start()
    port = int(CONFIG["port"])
    share = bool(CONFIG.get("share_on_lan", False))  # local only until you set this to true in config.json
    url = f"http://127.0.0.1:{port}"
    print("=" * 60)
    print("  SEAKUDA PRODUCTION")
    print(f"  Opening    : {url}")
    if share:
        https_port = int(CONFIG.get("https_port", 8443))
        use_https = CONFIG.get("https", True) and start_https("0.0.0.0", https_port)
        for ip in lan_ips():
            print(f"  On the LAN : http://{ip}:{port}")
            if use_https:
                print(f"  Phones     : https://{ip}:{https_port}   (live camera scanning)")
    else:
        print("  Mode       : this PC only (set share_on_lan in config.json to share)")
    print(f"  Excel file : {EXCEL_PATH}")
    print(f"  Backup     : {', '.join(offsite.folders)}  (daily)")
    print("  Keep this window open while using the app.")
    print("=" * 60)
    if "--no-window" not in os.sys.argv:
        threading.Timer(1.2, open_window, args=(url,)).start()
    full_speed(0x8000)  # the website answers before other programs and the picture work
    from waitress import serve
    serve(app, host="0.0.0.0" if share else "127.0.0.1", port=port, threads=8)
