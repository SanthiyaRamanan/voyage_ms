"""One-time: copy the data of your old MySQL dump into the new database (TiDB).
1) deploy once (or run  python init_db.py)  so the tables exist
2) set the DB_* variables (same as Render) in .env or the shell
3) python import_dump.py path/to/Dump.sql
Rows are written with REPLACE, so running it twice is harmless. Keep the dump file OUT of git."""
import re
import sys

from init_db import connect


def main(path):
    text = open(path, encoding="utf-8").read()
    inserts = re.findall(r"^INSERT INTO `(\w+)` VALUES .*;$", text, re.M)
    stmts = [m.group(0) for m in re.finditer(r"^INSERT INTO `\w+` VALUES .*;$", text, re.M)]
    con = connect()
    with con.cursor() as c:
        c.execute("SET FOREIGN_KEY_CHECKS=0")
        for s, t in zip(stmts, inserts):
            c.execute("REPLACE INTO" + s[len("INSERT INTO"):])
            print(f"{t}: {c.rowcount} rows")
        c.execute("SET FOREIGN_KEY_CHECKS=1")
    con.close()
    print("Done.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python import_dump.py Dump.sql")
    main(sys.argv[1])
