"""Starting process/test sequences. These are EXAMPLES - edit them in the app (Sequences page)."""

PRODUCTS = [("BATTERY", "Battery"), ("UPS", "UPS"), ("LCD", "LCD"), ("CRADLE", "Cradle")]

# (name, kind, unit, min, max, instructions)   kind: check | number | passfail | text
STEPS = {"BATTERY": [], "UPS": [], "LCD": [], "CRADLE": []}  # add steps in the app (Process & Tests page)


def seed(conn, ts):
    for i, (code, name) in enumerate(PRODUCTS):
        conn.execute("INSERT INTO products(code, name, sort) VALUES (?,?,?)", (code, name, i))
        for j, (sname, kind, unit, lo, hi, instr) in enumerate(STEPS[code]):
            conn.execute(
                """INSERT INTO steps(product, name, kind, unit, min, max, instructions, sort, created_by, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (code, sname, kind, unit, lo, hi, instr, (j + 1) * 10, "system", ts))
