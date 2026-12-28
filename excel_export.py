"""Builds the Excel record workbook from the database. The Excel file is an output only:
it is rewritten after every change, so edits made in Excel will be overwritten."""
import os

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

NAVY = "1F3A5F"
HEAD = PatternFill("solid", fgColor=NAVY)
HEAD_FONT = Font(bold=True, color="FFFFFF")
PASS = PatternFill("solid", fgColor="D9F2E3")
FAIL = PatternFill("solid", fgColor="F9D6D5")
DONE = PatternFill("solid", fgColor="E8F0FB")
NA = PatternFill("solid", fgColor="E5E7EB")
STATUS_FILL = {
    "Completed": PASS, "Shipped": PatternFill("solid", fgColor="C9E7D6"),
    "Failed": FAIL, "Scrapped": PatternFill("solid", fgColor="E0E0E0"),
    "On Hold": PatternFill("solid", fgColor="FFF0C2"), "In Progress": DONE,
}
THIN = Border(bottom=Side(style="thin", color="D0D7E2"))
STATUSES = ["New", "In Progress", "Failed", "On Hold", "Completed", "Shipped", "Scrapped"]


def _header(ws, row, values, height=30):
    for i, v in enumerate(values, 1):
        c = ws.cell(row=row, column=i, value=v)
        c.fill, c.font = HEAD, HEAD_FONT
        c.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = height


def _widths(ws, widths):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _clean(v):
    """Text with control characters (e.g. the separator inside some QR codes) cannot go into Excel: drop them."""
    return ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v


def _table(ws, header, data, widths):
    _header(ws, 1, header)
    for r in data:
        ws.append([_clean(v) for v in r])
    _widths(ws, widths)
    ws.freeze_panes = "A2"
    if data:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(header))}{len(data) + 1}"


# A set is finished when one of every set product is packed, every one of them has all its steps done
# and the battery was discharged for shipping (or the set was shipped). Use with the table alias "ss".
SET_FINISHED = """(ss.status='Shipped' OR (COALESCE(ss.dis_at,'') <> '' AND
    (SELECT COUNT(*) FROM units u JOIN products p ON p.code=u.product
     WHERE u.set_id=ss.id AND p.in_set=1 AND u.status='Completed') >= (SELECT COUNT(*) FROM products WHERE in_set=1)))"""


def _val(step, rec):
    if not rec or not rec["done"]:
        return None
    if rec["result"] == "N/A":
        return "N/A"
    if step["kind"] == "check" and rec["result"] == "FAIL":
        return "FAIL"
    if step["kind"] == "check":
        return "✓"
    if step["kind"] == "number":
        try:
            return float(rec["value"])
        except (TypeError, ValueError):
            return rec["value"]
    return rec["value"]


def build(conn, path, ts, batch_id=None):
    """The whole record, or (batch_id) only the units, sets and activity of one production batch."""
    wb = Workbook()
    products = conn.execute("SELECT * FROM products ORDER BY sort").fetchall()
    has_batches = "batch_id" in [r[1] for r in conn.execute("PRAGMA table_info(units)")]
    bnames = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM batches")} if has_batches else {}
    ub = " AND u.batch_id=?" if batch_id else ""  # filter on units (alias u)
    ba = (batch_id,) if batch_id else ()
    title = f" - {bnames.get(batch_id, '')}" if batch_id else ""

    # ---- Summary
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "SEAKUDA PRODUCTION - RECORD SUMMARY" + title.upper()
    ws["A1"].font = Font(bold=True, size=16, color=NAVY)
    ws["A2"] = f"Generated automatically: {ts}   (do not edit - this file is rewritten by the app)"
    ws["A2"].font = Font(italic=True, color="777777")
    _header(ws, 4, ["Product", "Total"] + STATUSES)
    for i, p in enumerate(products, 5):
        counts = {r[0]: r[1] for r in conn.execute(
            f"SELECT status, COUNT(*) FROM units u WHERE product=?{ub} GROUP BY status", (p["code"], *ba))}
        ws.cell(row=i, column=1, value=p["name"]).font = Font(bold=True)
        ws.cell(row=i, column=2, value=sum(counts.values()))
        for j, s in enumerate(STATUSES, 3):
            ws.cell(row=i, column=j, value=counts.get(s, 0))
    _widths(ws, [16, 10] + [13] * len(STATUSES))

    # ---- one sheet per product (one row per unit, one column per process step)
    for p in products:
        sh = wb.create_sheet(p["name"][:31])
        steps = conn.execute(
            """SELECT * FROM steps WHERE product=? AND (active=1 OR id IN (SELECT step_id FROM records))
               ORDER BY sort, id""", (p["code"],)).fetchall()
        base = ["Serial No.", "Purchase No.", "Made In Purchase No.", "Work Order No.", "Status", "Progress", "Next Step / Failed At", "Created By", "Created At",
                "Completed At", "Ship Ref", "Shipped At", "Remark"]
        heads = base + [f"{n}. {s['name']}" + (f" ({s['unit']})" if s["unit"] else "")
                        + ("" if s["active"] else " [disabled]") for n, s in enumerate(steps, 1)]
        _header(sh, 1, heads, height=60)
        units = conn.execute(f"SELECT * FROM units u WHERE product=?{ub} ORDER BY created_at, serial", (p["code"], *ba)).fetchall()
        for r, u in enumerate(units, 2):
            recs = {x["step_id"]: x for x in conn.execute("SELECT * FROM records WHERE unit_id=?", (u["id"],))}
            vals = [u["serial"], bnames.get(u["batch_id"], "") if has_batches else "", bnames.get(u["home_batch"], "") if has_batches and "home_batch" in u.keys() else "", u["work_order"] if "work_order" in u.keys() else "", u["status"], f"{u['done_count']}/{u['total_count']}",
                    ("FAILED at: " + u["fail_step"]) if u["fail_step"] else u["next_step"], u["created_by"], u["created_at"], u["completed_at"], u["ship_ref"],
                    u["shipped_at"], u["remark"]]
            for c, v in enumerate(vals, 1):
                sh.cell(row=r, column=c, value=_clean(v))
            sh.cell(row=r, column=5).fill = STATUS_FILL.get(u["status"], PatternFill())
            if u["fail_step"]:
                sh.cell(row=r, column=7).fill = FAIL
            for k, s in enumerate(steps):
                rec = recs.get(s["id"])
                cell = sh.cell(row=r, column=len(base) + 1 + k, value=_clean(_val(s, rec)))
                cell.alignment = Alignment(horizontal="center")
                if rec:
                    cell.fill = FAIL if rec["result"] == "FAIL" else PASS if rec["result"] == "PASS" else NA if rec["result"] == "N/A" else DONE
        _widths(sh, [18, 14, 14, 16, 13, 9, 24, 13, 19, 19, 14, 19, 24] + [14] * len(steps))
        sh.freeze_panes = "B2"
        if units:
            sh.auto_filter.ref = f"A1:{get_column_letter(len(heads))}{len(units) + 1}"

    # ---- Shipping sets (one row per set, one column per product's serial number)
    sh = wb.create_sheet("Sets")
    set_products = [p for p in products if p["in_set"]]
    sets = conn.execute("SELECT * FROM ship_sets" + (" WHERE batch_id=?" if batch_id else "") + " ORDER BY id DESC", ba).fetchall()
    data = []
    for ss in sets:
        ser = {r["product"]: r["serial"] for r in conn.execute("SELECT product, serial FROM units WHERE set_id=?", (ss["id"],))}
        data.append((ss["set_no"], bnames.get(ss["batch_id"], "") if has_batches else "", ss["serial"] if "serial" in ss.keys() else "", ss["status"], ss["ship_ref"]) + tuple(ser.get(p["code"], "") for p in set_products)
                    + ((f"{ss['dis_soc']}%" if ss["dis_soc"] else "") if "dis_soc" in ss.keys() else "",
                       ss["dis_by"] if "dis_by" in ss.keys() else "", ss["dis_at"] if "dis_at" in ss.keys() else "")
                    + (ss["created_by"], ss["created_at"], ss["shipped_by"], ss["shipped_at"], ss["remark"]))
    _table(sh, ["Set Name", "Purchase No.", "Set Serial No.", "Status", "DO / Invoice"] + [p["name"] for p in set_products]
           + ["Discharged To", "Discharged By", "Discharged At", "Created By", "Created At", "Shipped By", "Shipped At", "Remark"], data,
           [18, 12, 22, 10, 16] + [22] * len(set_products) + [13, 13, 19, 13, 19, 13, 19, 24])

    # ---- Test details (long format: one row per recorded step - best for pivot tables)
    data = conn.execute(
        """SELECT p.name, u.serial, s.sort, s.name, s.kind, r.value, s.unit, s.min, s.max,
                  r.result, r.attempts, r.remark, r.done_by, r.done_at
           FROM records r JOIN units u ON u.id=r.unit_id JOIN steps s ON s.id=r.step_id
           JOIN products p ON p.code=u.product WHERE 1=1{ub} ORDER BY r.done_at""".format(ub=ub), ba).fetchall()
    sh = wb.create_sheet("Test Details")
    _table(sh, ["Product", "Serial No.", "Seq", "Process / Test", "Type", "Value", "Unit",
                "Min", "Max", "Result", "Attempts", "Remark", "Done By", "Done At"],
           [tuple(x) for x in data], [10, 18, 6, 30, 9, 12, 7, 8, 8, 8, 9, 24, 14, 19])
    for i, x in enumerate(data, 2):
        if x[9] in ("PASS", "FAIL", "N/A"):
            sh.cell(row=i, column=10).fill = {"PASS": PASS, "FAIL": FAIL, "N/A": NA}[x[9]]

    # ---- Attachments (files themselves are in data/attachments/<unit id>/)
    data = conn.execute(
        """SELECT p.name, u.serial, s.name, a.name, ROUND(a.size / 1024.0, 1), a.uploaded_by, a.uploaded_at
           FROM attachments a JOIN units u ON u.id=a.unit_id JOIN steps s ON s.id=a.step_id
           JOIN products p ON p.code=u.product WHERE 1=1{ub} ORDER BY a.id DESC""".format(ub=ub), ba).fetchall()
    sh = wb.create_sheet("Attachments")
    _table(sh, ["Product", "Serial No.", "Process / Test", "File", "Size (KB)", "Attached By", "Attached At"],
           [tuple(x) for x in data], [10, 22, 30, 40, 10, 14, 19])

    # ---- Batches (production runs)
    if has_batches:
        sh = wb.create_sheet("Batches", 1)
        data = []
        for b in conn.execute("SELECT * FROM batches" + (" WHERE id=?" if batch_id else "") + " ORDER BY id", ba):
            n = lambda q: conn.execute(q, (b["id"],)).fetchone()[0]
            data.append((b["name"], b["status"], b["customer"], b["due"], b["target_sets"],
                         n("SELECT COUNT(*) FROM ship_sets WHERE batch_id=?"),
                         n(f"SELECT COUNT(*) FROM ship_sets ss WHERE ss.batch_id=? AND {SET_FINISHED}"),
                         n("SELECT COUNT(*) FROM units WHERE batch_id=?"),
                         n("SELECT COUNT(*) FROM units WHERE batch_id=? AND status='Failed'"),
                         b["created_by"], b["created_at"], b["closed_by"], b["closed_at"], b["remark"]))
        _table(sh, ["Purchase No.", "Status", "Customer", "Delivery Date", "Planned Sets", "Sets", "Sets Finished", "Units",
                    "Units Failed Now", "Started By", "Started At", "Closed By", "Closed At", "Remark"], data,
               [16, 9, 18, 13, 12, 8, 12, 8, 14, 13, 19, 13, 19, 30])

    # ---- Sequences
    sh = wb.create_sheet("Process Sequences")
    data = conn.execute(
        """SELECT p.name, s.sort, s.name, s.kind, s.unit, s.min, s.max, s.instructions,
                  CASE s.active WHEN 1 THEN 'Yes' ELSE 'No' END, s.created_by, s.created_at
           FROM steps s JOIN products p ON p.code=s.product ORDER BY p.sort, s.sort, s.id""").fetchall()
    _table(sh, ["Product", "Order", "Process / Test", "Type", "Unit", "Min", "Max", "Instructions", "Active",
                "Created By", "Created At"], [tuple(x) for x in data], [10, 7, 32, 9, 7, 8, 8, 40, 7, 13, 19])

    # ---- Activity log
    # ---- Inventory (parts in the store) and every stock change: only in the main file
    if not batch_id:
        inventory_sheets(wb, conn)

    sh = wb.create_sheet("Activity Log")
    data = conn.execute("""SELECT ts, worker, product, serial, action, detail, b.name FROM log
                           LEFT JOIN batches b ON b.id=log.batch_id WHERE action<>'Current batch changed' ORDER BY log.id DESC""").fetchall()
    if batch_id:  # only what happened to this batch's units and sets (and the batch itself)
        sers = {r[0].lower() for r in conn.execute("SELECT serial FROM units WHERE batch_id=?", ba)}
        names = [r[0] for r in conn.execute("SELECT set_no FROM ship_sets WHERE batch_id=?", ba)] + [bnames.get(batch_id, "\0")]
        data = [x for x in data if (x[3] or "").lower() in sers
                or (not x[3] and any(n and n in (x[5] or "") for n in names))]
    _table(sh, ["Time", "Worker", "Product", "Serial No.", "Action", "Detail", "Batch"], [tuple(x) for x in data],
           [19, 14, 10, 18, 22, 70, 22])

    tmp = path + ".tmp.xlsx"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    wb.save(tmp)
    try:
        os.replace(tmp, path)
    except PermissionError:
        os.remove(tmp)
        raise


def inventory_sheets(wb, conn):
    """Inventory (parts in the store) and Stock Moves (every stock change) sheets."""
    if not conn.execute("SELECT name FROM sqlite_master WHERE name='parts'").fetchone():
        return
    n = lambda v: None if v is None else int(v) if float(v).is_integer() else v
    sh = wb.create_sheet("Inventory")
    data = [(p["part_no"], p["name"], p["category"], n(p["qty"]), p["unit"], n(p["min_qty"]),
             "LOW" if p["min_qty"] is not None and p["qty"] <= p["min_qty"] else "", p["location"], p["description"],
             p["updated_by"], p["updated_at"])
            for p in conn.execute("SELECT * FROM parts WHERE active=1 ORDER BY name COLLATE NOCASE")]
    _table(sh, ["Part No.", "Name", "Category", "Quantity", "Unit", "Low-stock Level", "Low", "Location",
                "Description", "Last Change By", "Last Change At"], data, [16, 30, 14, 10, 7, 14, 6, 18, 40, 14, 19])
    for i, r in enumerate(data, 2):
        if r[6]:
            sh.cell(row=i, column=7).fill = FAIL
    if conn.execute("SELECT name FROM sqlite_master WHERE name='bom'").fetchone():
        owners = [(r["code"], r["name"], r["item_no"] if "item_no" in r.keys() else "") for r in conn.execute("SELECT * FROM products ORDER BY sort")]
        if conn.execute("SELECT name FROM sqlite_master WHERE name='bom_groups'").fetchone():
            owners += [(r["code"], r["name"], r["item_no"] if "item_no" in r.keys() else "")
                       for r in conn.execute("SELECT * FROM bom_groups WHERE active=1 ORDER BY name COLLATE NOCASE")]
        data = []
        for code, name, no in owners:
            lines = conn.execute("""SELECT p.part_no, p.name, b.qty, p.unit, p.qty AS stock FROM bom b JOIN parts p ON p.id=b.part_id
                                    WHERE b.product=? AND p.active=1 ORDER BY p.name COLLATE NOCASE""", (code,)).fetchall()
            for ln in lines or [None]:
                data.append((name, no, *(ln and (ln["part_no"], ln["name"], n(ln["qty"]), ln["unit"], n(ln["stock"])) or ("", "", None, "", None))))
        sh = wb.create_sheet("Parts Lists")
        _table(sh, ["Product", "Product No.", "Part No.", "Part", "Per Unit", "Unit", "In Stock"], data, [20, 18, 16, 30, 9, 7, 10])
    sh = wb.create_sheet("Stock Moves")
    data = [(m["at"], m["worker"], m["part_no"], m["name"], n(m["delta"]), n(m["qty_after"]), m["unit"], m["reason"])
            for m in conn.execute("""SELECT m.*, p.part_no, p.name, p.unit FROM part_moves m JOIN parts p ON p.id=m.part_id
                                     ORDER BY m.id DESC""")]
    _table(sh, ["Time", "Worker", "Part No.", "Name", "Change", "Stock After", "Unit", "Reason / Used For"], data,
           [19, 14, 16, 30, 10, 12, 7, 40])


def build_inventory(conn, path, ts):
    """Only the inventory, for the Export button on the Inventory page."""
    wb = Workbook()
    wb.remove(wb.active)
    inventory_sheets(wb, conn)
    wb.save(path)
