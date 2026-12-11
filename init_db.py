"""Creates the tables and starter data. Safe to run on every deploy (idempotent).
Uses the same DB_* environment variables as app.py:  python init_db.py"""
import os
import sys

import pymysql
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

load_dotenv()


def connect():
    kw = {}
    if os.getenv("DB_SSL", "").strip().lower() in ("1", "true", "yes"):
        import certifi
        kw.update(ssl_ca=os.getenv("DB_SSL_CA") or certifi.where(), ssl_verify_cert=True, ssl_verify_identity=True)
    return pymysql.connect(
        host=os.getenv("DB_HOST", "localhost"), port=int(os.getenv("DB_PORT", 3306)),
        user=os.getenv("DB_USER", "root"), password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_NAME", "voyage_db"), autocommit=True, **kw)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    sql = open(os.path.join(here, "schema.sql"), encoding="utf-8").read()
    # drop "-- comment" lines and split into single statements
    lines = [l for l in sql.splitlines() if not l.strip().startswith("--")]
    stmts = [s.strip() for s in "\n".join(lines).split(";") if s.strip()]
    con = connect()
    with con.cursor() as c:
        for s in stmts:
            c.execute(s)
        c.execute("INSERT INTO ports (name) SELECT %s FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM ports WHERE name=%s)", ("Chennai", "Chennai"))
        for p in ("Mumbai", "Singapore", "Dubai", "Colombo"):
            c.execute("INSERT INTO ports (name) SELECT %s FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM ports WHERE name=%s)", (p, p))
        c.execute("SELECT COUNT(*) FROM pricing_rates")
        if c.fetchone()[0] == 0:   # starter slabs (rupees per tonne per month) - edit them in the database any time
            c.executemany("INSERT INTO pricing_rates (min_tons, max_tons, price_per_ton) VALUES (%s,%s,%s)",
                          [(0, 1000, 5), (1000, 5000, 4), (5000, None, 3)])
        c.execute("SELECT COUNT(*) FROM users WHERE role='super_admin'")
        if c.fetchone()[0] == 0:
            pw = os.getenv("SUPERADMIN_PASSWORD", "").strip()
            if not pw:
                pw = "Admin@123"
                print("WARNING: SUPERADMIN_PASSWORD not set, using the default 'Admin@123'. Change it.", file=sys.stderr)
            c.execute("INSERT INTO users (company_id, role, full_name, username, password_hash) VALUES (NULL,'super_admin','Super Admin','superadmin',%s)",
                      (generate_password_hash(pw),))
            print("Super Admin created: superadmin")
    con.close()
    print("Database ready.")


if __name__ == "__main__":
    main()
