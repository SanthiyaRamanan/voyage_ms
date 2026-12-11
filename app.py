import calendar
import io
import os
import re
import uuid
from datetime import datetime, date, timedelta
from urllib.parse import quote, urlencode
from decimal import Decimal, ROUND_HALF_UP
from functools import wraps

import pymysql
from dotenv import load_dotenv
from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template, request,
                   send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()
app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-change-me")
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024          # max photo size 4 MB (stored in the database)
UPLOAD_DIR = os.path.join(app.root_path, "uploads")           # private folder, not under /static

APP_CODE = "XXX"
SEAT_RATE = os.getenv("SEAT_RATE", "10")        # subscription: rupees per passenger seat per month
PASSENGER_TYPES = ["Passenger Ship", "Ferry", "Cruise Ship"]
CARGO_TYPES = ["Container Ship", "Bulk Carrier", "Tanker", "General Cargo", "Ro-Ro"]
SHIP_TYPES = CARGO_TYPES + PASSENGER_TYPES
COMPANY_TYPES = ["Cargo", "Passenger"]
SEAT_TYPES = {  # seat type -> (seat number prefix, description)
    "Economy": ("E", "Normal passenger seat, individual seat number"),
    "Premium": ("P", "Reclining seat, more legroom"),
    "Shared Cabin": ("S", "Shared room, bunk berth for each passenger"),
    "Private Cabin": ("C", "Separate private cabin"),
    "Suite": ("U", "Luxury cabin with large bedroom and balcony")}
# cargo voyage: captain's allowed next steps for each voyage status
NEXT_STATUS = {"Planned": ["Departed"], "Ready": ["Departed"], "In Transit": ["Delayed", "Arrived"], "Delayed": ["Arrived"]}
TRIAL_DAYS = 30                       # free trial starts when the Super Admin approves the company
BILLING_MONTHS = (1, 3, 6, 12)        # periods a company can pay for
try:                                  # flat 1-month test pack (set TEST_PACK_PRICE=0 in .env to hide it)
    TEST_PACK_PRICE = Decimal(os.getenv("TEST_PACK_PRICE", "1") or 0)
except Exception:
    TEST_PACK_PRICE = Decimal(0)
# mock = test mode, a button confirms the payment.  upi = real UPI QR, the Super Admin confirms it.
PAYMENT_MODE = os.getenv("PAYMENT_MODE", "mock").strip().lower()
UPI_ID = os.getenv("UPI_ID", "").strip()
UPI_NAME = os.getenv("UPI_NAME", "Voyage Management").strip()
# SQL: companies (alias c) whose free trial or paid period has not ended yet
SUB_OK = ("EXISTS (SELECT 1 FROM subscriptions sb WHERE sb.company_id=c.id "
          "AND GREATEST(sb.trial_end, COALESCE(sb.paid_until, '1000-01-01')) >= CURDATE())")
HOME = {"super_admin": "admin", "company_admin": "company", "customer": "customer", "captain": "captain"}


# ---------- database helpers ----------
def db():
    if "db" not in g:
        kwargs = {}
        if os.getenv("DB_SSL", "").strip().lower() in ("1", "true", "yes"):
            import certifi                # TiDB Cloud needs TLS; verify the server certificate
            kwargs.update(ssl_ca=os.getenv("DB_SSL_CA") or certifi.where(), ssl_verify_cert=True, ssl_verify_identity=True)
        g.db = pymysql.connect(
            host=os.getenv("DB_HOST", "localhost"), port=int(os.getenv("DB_PORT", 3306)),
            user=os.getenv("DB_USER", "root"), password=os.getenv("DB_PASSWORD", ""),
            database=os.getenv("DB_NAME", "voyage_db"),
            cursorclass=pymysql.cursors.DictCursor, autocommit=True, **kwargs)
    return g.db


@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d:
        d.close()


def q(sql, args=(), one=False):
    with db().cursor() as c:
        c.execute(sql, args)
        return c.fetchone() if one else c.fetchall()


def x(sql, args=()):
    with db().cursor() as c:
        c.execute(sql, args)
        return c.lastrowid


def count(sql, args=()):
    return q(sql, args, one=True)["n"]


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def day(v):
    try:
        return datetime.strptime(v, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def company_seq(code):
    """XXXA003 -> 3 (position of the company in the A-Z scheme)"""
    return (ord(code[3]) - 65) * 25 + int(code[4:])


# ---------- subscription: pricing + trial ----------
def money(v):
    return Decimal(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@app.template_filter("inr")
def inr(v):
    """675000 -> 6,75,000.00 (Indian digit grouping)"""
    whole, frac = f"{money(v or 0):.2f}".split(".")
    neg = whole.startswith("-")
    whole = whole.lstrip("-")
    if len(whole) > 3:
        whole = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", whole[:-3]) + "," + whole[-3:]
    return ("-" if neg else "") + whole + "." + frac


def rate_for(tons):
    """price per tonne per month for a ship of this capacity (slab: min_tons <= tons < max_tons)"""
    r = q("SELECT price_per_ton FROM pricing_rates WHERE min_tons<=%s AND (max_tons IS NULL OR %s<max_tons) "
          "ORDER BY min_tons DESC LIMIT 1", (tons, tons), one=True)
    return money(r["price_per_ton"]) if r else Decimal("0.00")


def company_cost(cid, months=1):
    """Cost for one company: every non-inactive ship = capacity (t) x slab rate per tonne per month.
    -> {lines:[{ship_id,name,tons,rate,monthly}], ships, tons, monthly, months, total}"""
    lines, tons_sum, monthly = [], Decimal("0"), Decimal("0.00")
    for s in q("SELECT ship_id, name, capacity, ship_type, (SELECT COUNT(*) FROM ship_seats st WHERE st.ship_id=ships.id) seats "
               "FROM ships WHERE company_id=%s AND status<>'Inactive' ORDER BY id", (cid,)):
        if s["ship_type"] in PASSENGER_TYPES:      # passenger ship: charged per seat
            t, rate = Decimal(s["seats"]), money(SEAT_RATE)
        else:                                      # cargo ship: charged per tonne
            t = Decimal(s["capacity"] or 0)
            rate = rate_for(t)
        m = money(t * rate)
        lines.append({"ship_id": s["ship_id"], "name": s["name"], "tons": t, "rate": rate, "monthly": m})
        tons_sum += t
        monthly += m
    return {"lines": lines, "ships": len(lines), "tons": tons_sum, "monthly": monthly,
            "months": months, "total": money(monthly * months)}


def start_trial(cid):
    """Called on approval. INSERT IGNORE so reactivating a company never restarts its trial."""
    today = date.today()
    x("INSERT IGNORE INTO subscriptions(company_id, trial_start, trial_end) VALUES(%s,%s,%s)",
      (cid, today, today + timedelta(days=TRIAL_DAYS)))


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def apply_payment(pid, ref=None):
    """Mark a payment Paid and extend the subscription. Safe to call twice: only the first call counts.
    The paid period starts after whatever the company still has (trial or earlier payment).
    A payment gateway webhook will call this same function."""
    with db().cursor() as c:
        c.execute("UPDATE payments SET status='Paid', paid_at=NOW(), gateway_ref=COALESCE(%s, gateway_ref) "
                  "WHERE id=%s AND status IN ('Created','Submitted')", (ref, pid))
        if c.rowcount != 1:
            return False
    p = q("SELECT * FROM payments WHERE id=%s", (pid,), one=True)
    sub_state(p["company_id"])                       # makes sure the subscription row exists
    sub = q("SELECT * FROM subscriptions WHERE company_id=%s", (p["company_id"],), one=True)
    base = max(date.today(), sub["trial_end"], sub["paid_until"] or date.today())
    x("UPDATE subscriptions SET paid_until=%s WHERE company_id=%s", (add_months(base, p["period_months"]), p["company_id"]))
    return True


def upi_uri(p):
    """The text inside the QR code: opens any UPI app with the amount already filled in."""
    return "upi://pay?" + urlencode({"pa": UPI_ID or "test@upi", "pn": UPI_NAME, "am": f"{money(p['amount']):.2f}",
                                     "cu": "INR", "tn": f"Subscription order {p['id']}", "tr": f"SUB{p['id']}"},
                                    quote_via=quote, safe="@")


def sub_state(cid):
    """-> {status: Trial|Active|Expired, access: bool, days_left, trial_end, paid_until}"""
    row = q("SELECT * FROM subscriptions WHERE company_id=%s", (cid,), one=True)
    if not row:                                  # company approved before subscriptions existed
        start_trial(cid)
        row = q("SELECT * FROM subscriptions WHERE company_id=%s", (cid,), one=True)
    today = date.today()
    paid, trial = row["paid_until"], row["trial_end"]
    if paid and paid >= today:
        status, end = "Active", paid
    elif trial >= today:
        status, end = "Trial", trial
    else:
        status, end = "Expired", max(trial, paid) if paid else trial
    return {"status": status, "access": status != "Expired", "days_left": max((end - today).days, 0),
            "trial_start": row["trial_start"], "trial_end": trial, "paid_until": paid}


def track(rows):
    """voyage_updates rows (newest first) -> oldest-first list of map points"""
    return [{"lat": float(u["latitude"]), "lng": float(u["longitude"]), "status": u["status"],
             "live": u["status"] == "Live", "time": u["created_at"].strftime("%d %b %H:%M")}
            for u in reversed(rows[:300]) if u["latitude"] is not None]


def timelines(by_voyage):
    """-> (timeline rows without the automatic 'Live' points, map tracks that include them)"""
    return ({k: [u for u in v if u["status"] != "Live"] for k, v in by_voyage.items()},
            {k: track(v) for k, v in by_voyage.items()})


def save_photo(f):
    """Save an uploaded JPG/PNG/WEBP under a random name; checks the real file header, not just the extension."""
    head = f.read(12)
    f.seek(0)
    if head[:3] == b"\xff\xd8\xff":
        ext = "jpg"
    elif head[:8] == b"\x89PNG\r\n\x1a\n":
        ext = "png"
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        ext = "webp"
    else:
        raise ValueError("Upload a JPG, PNG or WEBP photo.")
    name = f"{uuid.uuid4().hex}.{ext}"
    # stored in the database, because the web server's disk is wiped on every deploy
    x("INSERT INTO uploads(name, mime, data) VALUES(%s,%s,%s)",
      (name, {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[ext], f.read()))
    return name


def send_upload(name):
    """Serve an upload from the database; older files may still be on disk."""
    row = q("SELECT mime, data FROM uploads WHERE name=%s", (name,), one=True)
    if row:
        return Response(row["data"], mimetype=row["mime"], headers={"Cache-Control": "private, max-age=86400"})
    return send_from_directory(UPLOAD_DIR, name)


def go(endpoint, tab=None, msg=None, cat="success"):
    if msg:
        flash(msg, cat)
    return redirect(url_for(endpoint) + (f"#{tab}" if tab else ""))


@app.errorhandler(413)
def too_large(_):
    flash("File is too large (maximum 4 MB).", "danger")
    return redirect(request.referrer or url_for("login"))


# ---------- passenger routine ----------
_migrated = False


@app.before_request
def migrate():
    """Adds the new ship columns once, so no Workbench step is needed."""
    global _migrated
    if _migrated or request.endpoint == "static":
        return
    have = {r["c"] for r in q("SELECT COLUMN_NAME AS c FROM information_schema.COLUMNS "
                              "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='ships'")}
    for col, ddl in (("current_port_id", "INT NULL"), ("route_from_id", "INT NULL"), ("route_to_id", "INT NULL"),
                     ("depart_time", "TIME NULL"), ("arrive_time", "TIME NULL"), ("arrive_day", "INT NOT NULL DEFAULT 0")):
        if col not in have:
            x(f"ALTER TABLE ships ADD COLUMN {col} {ddl}")
    # passenger ships no longer use captains / assignments
    x("UPDATE captain_assignments a JOIN ships s ON s.id=a.ship_id SET a.active=0, a.ended_at=NOW() "
      "WHERE a.active=1 AND s.ship_type IN %s", (tuple(PASSENGER_TYPES),))
    x("UPDATE ships SET status='Available' WHERE ship_type IN %s AND status IN ('Assigned','On Voyage')",
      (tuple(PASSENGER_TYPES),))
    if not q("SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
             "AND TABLE_NAME='payments' AND COLUMN_NAME='seen_by_admin'"):
        x("ALTER TABLE payments ADD COLUMN seen_by_admin TINYINT(1) NOT NULL DEFAULT 0")
    _migrated = True


@app.template_filter("clock")
def clock(t):
    """TIME column (timedelta) -> 06:30 PM"""
    return (datetime(2000, 1, 1) + t).strftime("%I:%M %p") if t is not None else "-"


@app.template_filter("hhmm")
def hhmm(t):
    return (datetime(2000, 1, 1) + t).strftime("%H:%M") if t is not None else ""


def sailing(d, ship):
    """-> (departure datetime, arrival datetime) of the ship's routine on date d"""
    start = datetime(d.year, d.month, d.day)
    dep = start + ship["depart_time"]
    arr = start + ship["arrive_time"] + timedelta(days=ship["arrive_day"])
    return dep, arr if arr > dep else arr + timedelta(days=1)


def read_routine(f):
    """-> (from, to, depart, arrive, day) from the form, or None if invalid"""
    a, b, dep, arr, plus = (f.get(k, "") for k in ("route_from_id", "route_to_id", "depart_time", "arrive_time", "arrive_day"))
    ok = a != b and dep and arr and plus.isdigit() and int(plus) <= 7 \
        and count("SELECT COUNT(*) n FROM ports WHERE id IN (%s,%s)", (a, b)) == 2
    return (int(a), int(b), dep, arr, int(plus)) if ok else None


def upcoming_bookings(ship_id):
    return count("SELECT COUNT(*) n FROM bookings WHERE ship_id=%s AND booking_type='Travel' "
                 "AND status IN ('Pending','Approved') AND preferred_date>=CURDATE()", (ship_id,))


def is_passenger_company():
    return my_ship_types() == PASSENGER_TYPES


@app.before_request
def cargo_only():
    if request.endpoint in ("add_captain", "assign", "add_voyage") and "uid" in session:
        u = q("SELECT c.company_type t FROM users u JOIN companies c ON c.id=u.company_id WHERE u.id=%s",
              (session["uid"],), one=True)
        if u and u["t"] == "Passenger":
            abort(403)


# ---------- security: JWT-style gate = session + role + company check on EVERY request ----------
def role_required(*roles, allow_expired=False):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **k):
            if "uid" not in session:
                return redirect(url_for("login"))
            u = q("SELECT u.*, c.status AS cstatus, c.company_id AS ccode, c.logo AS clogo, c.company_type FROM users u "
                  "LEFT JOIN companies c ON c.id=u.company_id WHERE u.id=%s", (session["uid"],), one=True)
            if not u or not u["is_active"]:
                session.clear()
                return redirect(url_for("login"))
            if u["role"] not in roles:
                abort(403)
            if u["role"] in ("company_admin", "captain") and u["cstatus"] != "Approved":
                session.clear()
                flash("Your company is not active. Contact the Super Admin.", "danger")
                return redirect(url_for("login"))
            if u["role"] in ("company_admin", "captain"):
                g.sub = sub_state(u["company_id"])
                if not g.sub["access"] and not allow_expired:
                    if u["role"] == "company_admin":
                        flash("Your free trial has ended. Please subscribe to continue.", "warning")
                        return redirect(url_for("subscription"))
                    session.clear()
                    flash("Your company's subscription has expired. Contact your company admin.", "danger")
                    return redirect(url_for("login"))
            g.user = u
            return f(*a, **k)
        return wrapper
    return deco


# ---------- public pages ----------
@app.route("/", methods=["GET", "POST"])
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        f = request.form
        u = q("SELECT u.*, c.status AS cstatus, c.company_id AS ccode FROM users u "
              "LEFT JOIN companies c ON c.id=u.company_id WHERE u.username=%s", (f["username"].strip(),), one=True)
        if not u or not check_password_hash(u["password_hash"], f["password"]):
            flash("Wrong username or password.", "danger")
        elif not u["is_active"]:
            flash("This account is deactivated.", "danger")
        elif u["role"] == "captain" and u["ccode"] != f.get("company_code", "").strip().upper():
            flash("Company ID does not match this captain.", "danger")
        elif u["role"] in ("company_admin", "captain") and u["cstatus"] != "Approved":
            flash(f"Your company status is {u['cstatus']}. Login is allowed only after approval.", "warning")
        else:
            session.clear()
            session["uid"] = u["id"]
            return redirect(url_for(HOME[u["role"]]))
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/register/company", methods=["GET", "POST"])
def register_company():
    if request.method == "POST":
        f = {k: v.strip() for k, v in request.form.items()}
        logo = request.files.get("logo")
        need = ["name", "company_type", "country", "city", "address", "email", "phone",
                "admin_name", "admin_email", "admin_mobile", "username", "password"]
        if any(not f.get(k) for k in need):
            flash("Please fill all fields.", "danger")
        elif f["company_type"] not in COMPANY_TYPES:
            flash("Choose a company type: Cargo or Passenger.", "danger")
        elif not (logo and logo.filename):
            flash("Please upload your company logo.", "danger")
        elif f["password"] != f.get("confirm") or len(f["password"]) < 6:
            flash("Passwords must match and be at least 6 characters.", "danger")
        elif count("SELECT COUNT(*) n FROM users WHERE username=%s", (f["username"],)):
            flash("Username already taken.", "danger")
        else:
            try:
                logo_name = save_photo(logo)
            except ValueError as e:
                flash(str(e), "danger")
                return render_template("register_company.html")
            cid = x("INSERT INTO companies(name,company_type,country,city,address,email,phone,logo) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                    (f["name"], f["company_type"], f["country"], f["city"], f["address"], f["email"], f["phone"], logo_name))
            x("INSERT INTO users(company_id,role,full_name,email,mobile,username,password_hash) "
              "VALUES(%s,'company_admin',%s,%s,%s,%s,%s)",
              (cid, f["admin_name"], f["admin_email"], f["admin_mobile"], f["username"],
               generate_password_hash(f["password"])))
            return go("login", msg="Registration sent. You can log in after the Super Admin approves it.")
    return render_template("register_company.html")


@app.route("/register/customer", methods=["GET", "POST"])
def register_customer():
    if request.method == "POST":
        f = {k: v.strip() for k, v in request.form.items()}
        if any(not f.get(k) for k in ["full_name", "email", "mobile", "username", "password"]):
            flash("Please fill all fields.", "danger")
        elif f["password"] != f.get("confirm") or len(f["password"]) < 6:
            flash("Passwords must match and be at least 6 characters.", "danger")
        elif count("SELECT COUNT(*) n FROM users WHERE username=%s", (f["username"],)):
            flash("Username already taken.", "danger")
        else:
            x("INSERT INTO users(role,full_name,email,mobile,username,password_hash) VALUES('customer',%s,%s,%s,%s,%s)",
              (f["full_name"], f["email"], f["mobile"], f["username"], generate_password_hash(f["password"])))
            return go("login", msg="Account created. Please log in.")
    return render_template("register_customer.html")


# ---------- Super Admin ----------
@app.route("/admin")
@role_required("super_admin")
def admin():
    counts = {
        "Total companies": count("SELECT COUNT(*) n FROM companies"),
        "Pending": count("SELECT COUNT(*) n FROM companies WHERE status='Pending'"),
        "Approved": count("SELECT COUNT(*) n FROM companies WHERE status='Approved'"),
        "Rejected": count("SELECT COUNT(*) n FROM companies WHERE status='Rejected'"),
        "Ships": count("SELECT COUNT(*) n FROM ships"),
        "Voyages": count("SELECT COUNT(*) n FROM voyages"),
    }
    companies = q("SELECT c.*, u.full_name admin_name, u.email admin_email FROM companies c "
                  "LEFT JOIN users u ON u.company_id=c.id AND u.role='company_admin' ORDER BY c.id DESC")
    pay_sql = "SELECT p.*, c.name company FROM payments p JOIN companies c ON c.id=p.company_id "
    alerts = q(pay_sql + "WHERE p.status='Submitted' OR (p.status='Paid' AND p.seen_by_admin=0) ORDER BY p.id DESC")
    payments = q(pay_sql + "WHERE p.status IN ('Paid','Submitted') ORDER BY p.id DESC LIMIT 50")
    m = q("SELECT COALESCE(SUM(amount),0) total, COALESCE(SUM(IF(paid_at >= DATE_FORMAT(CURDATE(),'%Y-%m-01'), amount, 0)),0) month "
          "FROM payments WHERE status='Paid'", None, one=True)
    subs = q("SELECT c.name, c.company_type, s.paid_until, GREATEST(s.trial_end, COALESCE(s.paid_until, s.trial_end)) ends, "
             "(SELECT COUNT(*) FROM ships sh WHERE sh.company_id=c.id) ships FROM companies c "
             "JOIN subscriptions s ON s.company_id=c.id WHERE c.status='Approved' ORDER BY ends")
    for r in subs:
        r["days"] = (r["ends"] - date.today()).days
        r["state"] = "Expired" if r["days"] < 0 else ("Active" if r["paid_until"] and r["paid_until"] >= date.today() else "Trial")
    ship_stats = q("SELECT ship_type label, COUNT(*) n FROM ships GROUP BY ship_type ORDER BY n DESC")
    users = q("SELECT u.id, u.role, u.full_name, u.username, u.email, u.mobile, u.is_active, u.created_at, "
              "c.id cid, c.name company, c.company_id ccode, "
              "(SELECT COUNT(*) FROM bookings b WHERE b.customer_id=u.id) bookings "
              "FROM users u LEFT JOIN companies c ON c.id=u.company_id ORDER BY u.id DESC")
    return render_template("admin.html", counts=counts, companies=companies, alerts=alerts, payments=payments,
                           money_in=m, subs=subs, ship_stats=ship_stats, users=users)


@app.route("/admin/company/<int:cid>")
@role_required("super_admin")
def admin_company(cid):
    co = q("SELECT * FROM companies WHERE id=%s", (cid,), one=True)
    if not co:
        abort(404)
    sub = q("SELECT *, GREATEST(trial_end, COALESCE(paid_until, trial_end)) ends FROM subscriptions WHERE company_id=%s",
            (cid,), one=True)
    if sub:
        sub["days"] = (sub["ends"] - date.today()).days
        sub["state"] = "Expired" if sub["days"] < 0 else (
            "Active" if sub["paid_until"] and sub["paid_until"] >= date.today() else "Trial")
    counts = {
        "Ships": count("SELECT COUNT(*) n FROM ships WHERE company_id=%s", (cid,)),
        "Captains": count("SELECT COUNT(*) n FROM users WHERE company_id=%s AND role='captain'", (cid,)),
        "Bookings": count("SELECT COUNT(*) n FROM bookings WHERE company_id=%s", (cid,)),
        "Active voyages": count("SELECT COUNT(*) n FROM voyages WHERE company_id=%s "
                                "AND status NOT IN ('Completed','Cancelled')", (cid,)),
        "Completed voyages": count("SELECT COUNT(*) n FROM voyages WHERE company_id=%s AND status='Completed'", (cid,)),
    }
    staff = q("SELECT u.*, s.ship_id ship_code FROM users u "
              "LEFT JOIN captain_assignments a ON a.captain_id=u.id AND a.active=1 "
              "LEFT JOIN ships s ON s.id=a.ship_id WHERE u.company_id=%s ORDER BY u.role DESC, u.id", (cid,))
    ships = q("SELECT s.*, cp.name port, rf.name route_from, rt.name route_to, u.full_name captain FROM ships s "
              "LEFT JOIN ports cp ON cp.id=s.current_port_id LEFT JOIN ports rf ON rf.id=s.route_from_id "
              "LEFT JOIN ports rt ON rt.id=s.route_to_id "
              "LEFT JOIN captain_assignments a ON a.ship_id=s.id AND a.active=1 "
              "LEFT JOIN users u ON u.id=a.captain_id WHERE s.company_id=%s ORDER BY s.id", (cid,))
    bookings = q("SELECT b.*, u.id uid, u.full_name customer, sp.name src, dp.name dst FROM bookings b "
                 "JOIN users u ON u.id=b.customer_id JOIN ports sp ON sp.id=b.source_port_id "
                 "JOIN ports dp ON dp.id=b.dest_port_id WHERE b.company_id=%s ORDER BY b.id DESC LIMIT 50", (cid,))
    payments = q("SELECT * FROM payments WHERE company_id=%s ORDER BY id DESC", (cid,))
    return render_template("admin_company.html", co=co, sub=sub, counts=counts, staff=staff, ships=ships,
                           bookings=bookings, payments=payments)


@app.route("/admin/user/<int:uid>")
@role_required("super_admin")
def admin_user(uid):
    u = q("SELECT u.*, c.name company, c.company_id ccode FROM users u "
          "LEFT JOIN companies c ON c.id=u.company_id WHERE u.id=%s", (uid,), one=True)
    if not u:
        abort(404)
    u.pop("password_hash", None)
    bookings = q("SELECT b.*, c.id cid, c.name company, sp.name src, dp.name dst, "
                 "(SELECT bp.status FROM booking_payments bp WHERE bp.booking_id=b.id) pay_status FROM bookings b "
                 "JOIN companies c ON c.id=b.company_id JOIN ports sp ON sp.id=b.source_port_id "
                 "JOIN ports dp ON dp.id=b.dest_port_id WHERE b.customer_id=%s ORDER BY b.id DESC", (uid,))
    assignments = q("SELECT a.*, s.ship_id ship_code, s.name ship_name FROM captain_assignments a "
                    "JOIN ships s ON s.id=a.ship_id WHERE a.captain_id=%s ORDER BY a.id DESC", (uid,))
    return render_template("admin_user.html", u=u, bookings=bookings, assignments=assignments)


@app.post("/admin/payments/seen")
@role_required("super_admin")
def admin_payments_seen():
    x("UPDATE payments SET seen_by_admin=1 WHERE status='Paid'")
    return go("admin", "overview")


@app.post("/admin/payments/<int:pid>/<action>")
@role_required("super_admin")
def admin_payment_action(pid, action):
    """UPI mode: Super Admin checks the UTR in the bank, then confirms or rejects."""
    if not q("SELECT id FROM payments WHERE id=%s AND status='Submitted'", (pid,), one=True):
        return go("admin", "payments", "Nothing to confirm.", "danger")
    if action == "confirm":
        apply_payment(pid)
        x("UPDATE payments SET seen_by_admin=1 WHERE id=%s", (pid,))
        return go("admin", "payments", "Payment confirmed. Subscription extended.")
    if action == "reject":
        x("UPDATE payments SET status='Failed' WHERE id=%s", (pid,))
        return go("admin", "payments", "Payment rejected.", "warning")
    abort(404)


@app.post("/admin/company/<int:cid>/<action>")
@role_required("super_admin")
def admin_company_action(cid, action):
    co = q("SELECT * FROM companies WHERE id=%s", (cid,), one=True)
    if not co:
        abort(404)
    if action == "approve" and co["status"] == "Pending":
        n = count("SELECT COUNT(*) n FROM companies WHERE company_id IS NOT NULL")
        if n >= 650:
            return go("admin", "companies", "All 650 Company IDs are used.", "danger")
        code = f"{APP_CODE}{chr(65 + n // 25)}{n % 25 + 1:03d}"
        x("UPDATE companies SET status='Approved', company_id=%s WHERE id=%s", (code, cid))
        start_trial(cid)
        return go("admin", "companies", f"Approved. Company ID: {code}. Free trial: {TRIAL_DAYS} days.")
    if action == "reject" and co["status"] == "Pending":
        x("UPDATE companies SET status='Rejected' WHERE id=%s", (cid,))
    elif action == "suspend" and co["status"] == "Approved":
        x("UPDATE companies SET status='Suspended' WHERE id=%s", (cid,))
    elif action == "reactivate" and co["status"] == "Suspended":
        x("UPDATE companies SET status='Approved' WHERE id=%s", (cid,))
    else:
        return go("admin", "companies", "That action is not allowed for the current status.", "danger")
    return go("admin", "companies", "Company updated.")


# ---------- Company Admin ----------
def my_ship_types():
    """A Cargo company can add cargo ships only, a Passenger company passenger ships only."""
    t = q("SELECT company_type FROM companies WHERE id=%s", (g.user["company_id"],), one=True)
    return PASSENGER_TYPES if t and t["company_type"] == "Passenger" else CARGO_TYPES


def seat_setup(cid):
    """ship id -> {seat type: (count, price)} for the seat form on the Ships tab"""
    out = {}
    for r in q("SELECT st.ship_id, st.seat_type, COUNT(*) n, MAX(st.price) price FROM ship_seats st "
               "JOIN ships s ON s.id=st.ship_id WHERE s.company_id=%s GROUP BY st.ship_id, st.seat_type", (cid,)):
        out.setdefault(r["ship_id"], {})[r["seat_type"]] = (r["n"], r["price"])
    return out


@app.route("/company")
@role_required("company_admin")
def company():
    c = g.user["company_id"]
    counts = {
        "Ships": count("SELECT COUNT(*) n FROM ships WHERE company_id=%s", (c,)),
        "Captains": count("SELECT COUNT(*) n FROM users WHERE company_id=%s AND role='captain'", (c,)),
        "Pending bookings": count("SELECT COUNT(*) n FROM bookings WHERE company_id=%s AND status='Pending'", (c,)),
        "Active voyages": count("SELECT COUNT(*) n FROM voyages WHERE company_id=%s AND status NOT IN ('Completed','Cancelled')", (c,)),
        "Completed voyages": count("SELECT COUNT(*) n FROM voyages WHERE company_id=%s AND status='Completed'", (c,)),
    }
    passenger = is_passenger_company()
    if passenger:
        counts = {
            "Ships": counts["Ships"],
            "Daily routines": count("SELECT COUNT(*) n FROM ships WHERE company_id=%s AND depart_time IS NOT NULL", (c,)),
            "Upcoming bookings": count("SELECT COUNT(*) n FROM bookings WHERE company_id=%s AND status='Approved' "
                                       "AND preferred_date>=CURDATE()", (c,)),
        }
    ships = q("SELECT s.*, u.full_name captain, cp.name port, rf.name route_from, rt.name route_to FROM ships s "
              "LEFT JOIN ports cp ON cp.id=s.current_port_id LEFT JOIN ports rf ON rf.id=s.route_from_id "
              "LEFT JOIN ports rt ON rt.id=s.route_to_id "
              "LEFT JOIN captain_assignments a ON a.ship_id=s.id AND a.active=1 "
              "LEFT JOIN users u ON u.id=a.captain_id WHERE s.company_id=%s ORDER BY s.id", (c,))
    captains = q("SELECT u.*, s.ship_id ship_code FROM users u "
                 "LEFT JOIN captain_assignments a ON a.captain_id=u.id AND a.active=1 "
                 "LEFT JOIN ships s ON s.id=a.ship_id WHERE u.company_id=%s AND u.role='captain' ORDER BY u.id", (c,))
    history = q("SELECT a.*, u.full_name captain, s.ship_id ship_code, s.name ship_name FROM captain_assignments a "
                "JOIN users u ON u.id=a.captain_id JOIN ships s ON s.id=a.ship_id "
                "WHERE a.company_id=%s ORDER BY a.id DESC", (c,))
    bookings = q("SELECT b.*, u.full_name customer, sp.name src, dp.name dst, rs.depart_time, "
                 "(SELECT v.id FROM voyages v WHERE v.booking_id=b.id AND v.status<>'Cancelled') voyage_id, "
                 "(SELECT s2.ship_id FROM voyages v JOIN ships s2 ON s2.id=v.ship_id WHERE v.booking_id=b.id AND v.status<>'Cancelled') asg_ship_code, "
                 "(SELECT s2.name FROM voyages v JOIN ships s2 ON s2.id=v.ship_id WHERE v.booking_id=b.id AND v.status<>'Cancelled') asg_ship_name, "
                 "(SELECT cu.full_name FROM voyages v JOIN captain_assignments ca ON ca.ship_id=v.ship_id AND ca.active=1 "
                 " JOIN users cu ON cu.id=ca.captain_id WHERE v.booking_id=b.id AND v.status<>'Cancelled') asg_captain, "
                 "b.ship_id req_ship, rs.ship_id req_ship_code, rs.name req_ship_name, "
                 "(SELECT COUNT(*) FROM voyages v WHERE v.booking_id=b.id) has_voyage, "
                 "(SELECT GROUP_CONCAT(st.seat_no ORDER BY st.id SEPARATOR ', ') FROM seat_bookings sb JOIN ship_seats st ON st.id=sb.ship_seat_id WHERE sb.booking_id=b.id) seats, "
                 "(SELECT bp.status FROM booking_payments bp WHERE bp.booking_id=b.id) pay_status, "
                 "(SELECT bp.gateway_ref FROM booking_payments bp WHERE bp.booking_id=b.id) pay_ref "
                 "FROM bookings b JOIN users u ON u.id=b.customer_id JOIN ports sp ON sp.id=b.source_port_id "
                 "JOIN ports dp ON dp.id=b.dest_port_id LEFT JOIN ships rs ON rs.id=b.ship_id "
                 "WHERE b.company_id=%s ORDER BY b.id DESC", (c,))
    voyages = q("SELECT v.*, s.ship_id ship_code, s.name ship_name, sp.name src, dp.name dst, "
                "cg.id cargo_id, cg.status cargo_status FROM voyages v JOIN ships s ON s.id=v.ship_id "
                "JOIN ports sp ON sp.id=v.source_port_id JOIN ports dp ON dp.id=v.dest_port_id "
                "LEFT JOIN cargo cg ON cg.booking_id=v.booking_id WHERE v.company_id=%s ORDER BY v.id DESC", (c,))
    updates = {}
    for u in q("SELECT vu.*, us.full_name captain FROM voyage_updates vu JOIN users us ON us.id=vu.created_by "
               "WHERE vu.company_id=%s ORDER BY vu.id DESC", (c,)):
        updates.setdefault(u["voyage_id"], []).append(u)
    updates, tracks = timelines(updates)
    ship_pax = {}                      # ship id -> upcoming booked seats
    if passenger:
        for r in q("SELECT sb.passenger_name, sb.age, sb.gender, sb.travel_date, st.seat_no, st.seat_type, st.ship_id, "
                   "b.id bid, b.status, u.full_name customer, sp.name src, dp.name dst, bp.status pay_status, bp.gateway_ref pay_ref "
                   "FROM seat_bookings sb JOIN ship_seats st ON st.id=sb.ship_seat_id JOIN bookings b ON b.id=sb.booking_id "
                   "JOIN users u ON u.id=b.customer_id JOIN ports sp ON sp.id=b.source_port_id JOIN ports dp ON dp.id=b.dest_port_id "
                   "LEFT JOIN booking_payments bp ON bp.booking_id=b.id "
                   "WHERE b.company_id=%s AND sb.travel_date>=CURDATE() ORDER BY sb.travel_date, st.id", (c,)):
            ship_pax.setdefault(r["ship_id"], []).append(r)
    return render_template("company.html", ship_pax=ship_pax, counts=counts, ships=ships, captains=captains, history=history,
                           bookings=bookings, voyages=voyages, updates=updates,
                           tracks=tracks, ship_types=my_ship_types(), passenger_types=PASSENGER_TYPES,
                           seat_types=SEAT_TYPES, seat_setup=seat_setup(c),
                           passenger=passenger, ports=q("SELECT * FROM ports ORDER BY name"))


@app.route("/company/subscription")
@role_required("company_admin", allow_expired=True)
def subscription():
    months = int(request.args.get("months", 1)) if request.args.get("months", "1").isdigit() else 1
    if months not in BILLING_MONTHS:
        months = 1
    history = q("SELECT * FROM payments WHERE company_id=%s ORDER BY id DESC LIMIT 10", (g.user["company_id"],))
    return render_template("subscription.html", bill=company_cost(g.user["company_id"], months), months=months,
                           billing_months=BILLING_MONTHS, rates=q("SELECT * FROM pricing_rates ORDER BY min_tons"),
                           test_price=TEST_PACK_PRICE if TEST_PACK_PRICE > 0 else None, history=history)


@app.post("/company/subscription/pay")
@role_required("company_admin", allow_expired=True)
def subscription_pay():
    """Pay now: the amount is always calculated here on the server, never taken from the browser."""
    cid, f = g.user["company_id"], request.form
    plan = f.get("plan")
    months = int(f["months"]) if f.get("months", "").isdigit() else 1
    if months not in BILLING_MONTHS:
        months = 1
    if plan == "test" and TEST_PACK_PRICE > 0:
        amount, months = money(TEST_PACK_PRICE), 1
    elif plan == "fleet":
        amount = company_cost(cid, months)["total"]
    else:
        return go("subscription", None, "Choose a plan first.", "danger")
    if amount <= 0:
        return go("subscription", None, "Nothing to pay yet. Add your ships first.", "danger")
    pid = x("INSERT INTO payments(company_id, amount, period_months, plan, gateway) VALUES(%s,%s,%s,%s,%s)",
            (cid, amount, months, plan, PAYMENT_MODE))
    return redirect(url_for("subscription_pay_page", pid=pid))


def my_payment(pid):
    p = q("SELECT * FROM payments WHERE id=%s AND company_id=%s", (pid, g.user["company_id"]), one=True)
    if not p:
        abort(404)
    return p


@app.route("/company/subscription/pay/<int:pid>")
@role_required("company_admin", allow_expired=True)
def subscription_pay_page(pid):
    p = my_payment(pid)
    return render_template("pay.html", p=p, mode=PAYMENT_MODE, upi_ready=bool(UPI_ID) or PAYMENT_MODE == "mock",
                           sub=sub_state(g.user["company_id"]))


@app.route("/company/subscription/pay/<int:pid>/qr.svg")
@role_required("company_admin", allow_expired=True)
def subscription_qr(pid):
    import segno
    p = my_payment(pid)
    if p["status"] != "Created":
        abort(404)
    buf = io.BytesIO()
    segno.make(upi_uri(p), error="m").save(buf, kind="svg", scale=6, border=2, dark="#002366")
    return Response(buf.getvalue(), mimetype="image/svg+xml", headers={"Cache-Control": "no-store"})


@app.post("/company/subscription/pay/<int:pid>/reference")
@role_required("company_admin", allow_expired=True)
def subscription_reference(pid):
    """UPI mode: company types the 12-digit UTR after paying; the Super Admin then checks it against the bank."""
    p = my_payment(pid)
    ref = request.form.get("reference", "").strip()
    if PAYMENT_MODE != "upi" or p["status"] != "Created":
        abort(403)
    if not re.fullmatch(r"\d{12}", ref):
        flash("Enter the 12-digit UPI reference (UTR) shown in your payment app.", "danger")
    else:
        x("UPDATE payments SET status='Submitted', gateway_ref=%s WHERE id=%s AND status='Created'", (ref, pid))
        flash("Reference received. Your subscription starts after the Super Admin confirms the payment.", "success")
    return redirect(url_for("subscription_pay_page", pid=pid))


@app.post("/company/subscription/pay/<int:pid>/test-confirm")
@role_required("company_admin", allow_expired=True)
def subscription_test_confirm(pid):
    """TEST MODE ONLY. Refused unless PAYMENT_MODE=mock, so it can never grant free access in production."""
    my_payment(pid)
    if PAYMENT_MODE != "mock":
        abort(403)
    if apply_payment(pid, ref=f"TEST-{pid}"):
        flash("Test payment successful. Subscription activated.", "success")
    return redirect(url_for("subscription_pay_page", pid=pid))


@app.post("/company/subscription/pay/<int:pid>/cancel")
@role_required("company_admin", allow_expired=True)
def subscription_cancel(pid):
    my_payment(pid)
    x("UPDATE payments SET status='Failed' WHERE id=%s AND status='Created'", (pid,))
    return go("subscription", None, "Payment cancelled.", "warning")


@app.post("/company/logo")
@role_required("company_admin")
def change_logo():
    f = request.files.get("logo")
    if not (f and f.filename):
        return go("company", "overview", "Choose an image first.", "danger")
    try:
        name = save_photo(f)
    except ValueError as e:
        return go("company", "overview", str(e), "danger")
    x("UPDATE companies SET logo=%s WHERE id=%s", (name, g.user["company_id"]))
    return go("company", "overview", "Company logo updated.")


@app.post("/company/ships")
@role_required("company_admin")
def add_ship():
    c, f = g.user["company_id"], request.form
    cap = 0 if is_passenger_company() else num(f.get("capacity"))
    if not f.get("name", "").strip() or cap is None or (cap <= 0 and not is_passenger_company()) or f.get("ship_type") not in my_ship_types():
        return go("company", "ships", "Enter a valid name, type and capacity. Your company type decides which ship types you can add.", "danger")
    n = count("SELECT COUNT(*) n FROM ships WHERE company_id=%s", (c,)) + 1
    if n > 99:
        return go("company", "ships", "Ship limit (99) reached for this company.", "danger")
    code = f"{company_seq(g.user['ccode']):03d}S{n:02d}"      # 003S01, 003S02 ...
    if is_passenger_company():
        r = read_routine(f)
        if not r:
            return go("company", "ships", "Set different From/To ports and both times.", "danger")
        x("INSERT INTO ships(company_id,ship_id,name,ship_type,capacity,route_from_id,route_to_id,depart_time,arrive_time,arrive_day) "
          "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", (c, code, f["name"].strip(), f["ship_type"], cap) + r)
    else:
        if not count("SELECT COUNT(*) n FROM ports WHERE id=%s", (f.get("port_id"),)):
            return go("company", "ships", "Choose the ship's current port.", "danger")
        x("INSERT INTO ships(company_id,ship_id,name,ship_type,capacity,current_port_id) VALUES(%s,%s,%s,%s,%s,%s)",
          (c, code, f["name"].strip(), f["ship_type"], cap, f["port_id"]))
    return go("company", "ships", f"Ship added with ID {code}.")


@app.post("/company/ships/<int:sid>/routine")
@role_required("company_admin")
def ship_routine(sid):
    s = q("SELECT * FROM ships WHERE id=%s AND company_id=%s", (sid, g.user["company_id"]), one=True)
    r = read_routine(request.form)
    if not s or s["ship_type"] not in PASSENGER_TYPES or not r:
        return go("company", "ships", "Set different From/To ports and both times.", "danger")
    if s["route_from_id"] and (s["route_from_id"], s["route_to_id"]) != r[:2] and upcoming_bookings(sid):
        return go("company", "ships", "Route cannot change while there are upcoming bookings. Times can.", "danger")
    x("UPDATE ships SET route_from_id=%s, route_to_id=%s, depart_time=%s, arrive_time=%s, arrive_day=%s WHERE id=%s", r + (sid,))
    return go("company", "ships", "Daily routine saved.")


@app.post("/company/ships/<int:sid>/edit")
@role_required("company_admin")
def edit_ship(sid):
    f = request.form
    cap = 0 if is_passenger_company() else num(f.get("capacity"))
    if cap is None or (cap <= 0 and not is_passenger_company()) or f.get("ship_type") not in my_ship_types() or not f.get("name", "").strip():
        return go("company", "ships", "Invalid ship details.", "danger")
    x("UPDATE ships SET name=%s, ship_type=%s, capacity=%s WHERE id=%s AND company_id=%s",
      (f["name"].strip(), f["ship_type"], cap, sid, g.user["company_id"]))
    if f.get("port_id"):
        x("UPDATE ships SET current_port_id=%s WHERE id=%s AND company_id=%s AND status<>'On Voyage'",
          (f["port_id"], sid, g.user["company_id"]))
    return go("company", "ships", "Ship updated.")


@app.post("/company/ships/<int:sid>/toggle")
@role_required("company_admin")
def toggle_ship(sid):
    c = g.user["company_id"]
    s = q("SELECT * FROM ships WHERE id=%s AND company_id=%s", (sid, c), one=True)
    if not s:
        abort(404)
    if s["status"] == "Inactive":
        x("UPDATE ships SET status='Available' WHERE id=%s", (sid,))
    elif s["status"] == "Available" and upcoming_bookings(sid):
        return go("company", "ships", "This ship has upcoming bookings.", "danger")
    elif s["status"] == "Available":
        x("UPDATE ships SET status='Inactive' WHERE id=%s", (sid,))
    else:
        return go("company", "ships", "End the captain assignment / voyage before deactivating.", "danger")
    return go("company", "ships", "Ship status changed.")


@app.post("/company/captains")
@role_required("company_admin")
def add_captain():
    f = {k: v.strip() for k, v in request.form.items()}
    if any(not f.get(k) for k in ["full_name", "email", "mobile", "license_no", "username", "password"]):
        return go("company", "captains", "Please fill all captain fields.", "danger")
    if count("SELECT COUNT(*) n FROM users WHERE username=%s", (f["username"],)):
        return go("company", "captains", "Username already taken.", "danger")
    n = count("SELECT COUNT(*) n FROM users WHERE company_id=%s AND role='captain'", (g.user["company_id"],)) + 1
    if n > 99:
        return go("company", "captains", "Captain limit (99) reached for this company.", "danger")
    emp = f"{company_seq(g.user['ccode']):03d}CAP{n:02d}"      # 003CAP01, 003CAP02 ...
    x("INSERT INTO users(company_id,role,full_name,employee_id,email,mobile,license_no,username,password_hash) "
      "VALUES(%s,'captain',%s,%s,%s,%s,%s,%s,%s)",
      (g.user["company_id"], f["full_name"], emp, f["email"], f["mobile"], f["license_no"],
       f["username"], generate_password_hash(f["password"])))
    return go("company", "captains", f"Captain created with ID {emp}. Login uses Company ID {g.user['ccode']} + username.")


@app.post("/company/assign")
@role_required("company_admin")
def assign():
    c, f = g.user["company_id"], request.form
    cap = q("SELECT id FROM users WHERE id=%s AND company_id=%s AND role='captain' AND is_active=1",
            (f.get("captain_id"), c), one=True)
    ship = q("SELECT id, status FROM ships WHERE id=%s AND company_id=%s", (f.get("ship_id"), c), one=True)
    if not cap or not ship or ship["status"] != "Available":
        return go("company", "assign", "Choose a valid captain and an Available ship.", "danger")
    if count("SELECT COUNT(*) n FROM captain_assignments WHERE active=1 AND (ship_id=%s OR captain_id=%s)",
             (ship["id"], cap["id"])):
        return go("company", "assign", "Ship or captain already has an active assignment.", "danger")
    x("INSERT INTO captain_assignments(company_id,ship_id,captain_id) VALUES(%s,%s,%s)", (c, ship["id"], cap["id"]))
    x("UPDATE ships SET status='Assigned' WHERE id=%s", (ship["id"],))
    return go("company", "assign", "Captain assigned.")


@app.post("/company/assign/<int:aid>/end")
@role_required("company_admin")
def end_assign(aid):
    c = g.user["company_id"]
    a = q("SELECT a.*, s.status sstatus FROM captain_assignments a JOIN ships s ON s.id=a.ship_id "
          "WHERE a.id=%s AND a.company_id=%s AND a.active=1", (aid, c), one=True)
    if not a:
        abort(404)
    if a["sstatus"] == "On Voyage":
        return go("company", "assign", "Ship is on a voyage. Complete the voyage first.", "danger")
    if count("SELECT COUNT(*) n FROM voyages WHERE ship_id=%s AND status IN ('Planned','Ready','In Transit','Delayed','Arrived')",
             (a["ship_id"],)):
        return go("company", "assign", "This ship has an open voyage. Complete or cancel it first.", "danger")
    x("UPDATE captain_assignments SET active=0, ended_at=NOW() WHERE id=%s", (aid,))
    x("UPDATE ships SET status='Available' WHERE id=%s", (a["ship_id"],))
    return go("company", "assign", "Assignment ended. History is kept.")


@app.post("/company/bookings/<int:bid>/<action>")
@role_required("company_admin")
def booking_action(bid, action):
    b = q("SELECT * FROM bookings WHERE id=%s AND company_id=%s", (bid, g.user["company_id"]), one=True)
    if not b:
        abort(404)
    if b["status"] != "Pending" or action not in ("approve", "reject"):
        return go("company", "bookings", "Only pending bookings can be approved or rejected.", "danger")
    x("UPDATE bookings SET status=%s WHERE id=%s", ("Approved" if action == "approve" else "Rejected", bid))
    if action == "approve":
        x("UPDATE cargo SET status='Approved' WHERE booking_id=%s", (bid,))
    elif b["booking_type"] == "Travel":
        x("DELETE FROM seat_bookings WHERE booking_id=%s", (bid,))
    return go("company", "bookings", f"Booking {action}d.")


@app.post("/company/voyages")
@role_required("company_admin")
def add_voyage():
    c, f = g.user["company_id"], request.form
    b = q("SELECT * FROM bookings WHERE id=%s AND company_id=%s AND status='Approved' AND booking_type='Cargo'", (f.get("booking_id"), c), one=True)
    s = q("SELECT * FROM ships WHERE id=%s AND company_id=%s", (f.get("ship_id"), c), one=True)
    dep, eta = day(f.get("departure_date")), day(f.get("eta"))
    if not b or not s or not dep or not eta or eta < dep:
        return go("company", "voyages", "Choose an approved booking, a ship, and valid dates (ETA after departure).", "danger")
    if count("SELECT COUNT(*) n FROM voyages WHERE booking_id=%s", (b["id"],)):
        return go("company", "voyages", "This booking already has a voyage.", "danger")
    if s["status"] != "Assigned" or not count("SELECT COUNT(*) n FROM captain_assignments WHERE ship_id=%s AND active=1", (s["id"],)):
        return go("company", "voyages", "Blocked: this ship has no active captain.", "danger")
    x("INSERT INTO voyages(company_id,booking_id,ship_id,source_port_id,dest_port_id,departure_date,eta) VALUES(%s,%s,%s,%s,%s,%s,%s)",
      (c, b["id"], s["id"], b["source_port_id"], b["dest_port_id"], dep, eta))
    x("UPDATE cargo SET status='Awaiting Loading' WHERE booking_id=%s", (b["id"],))
    return go("company", "voyages", "Voyage created.")


@app.post("/company/voyages/<int:vid>/<action>")
@role_required("company_admin")
def voyage_action(vid, action):
    v = q("SELECT * FROM voyages WHERE id=%s AND company_id=%s", (vid, g.user["company_id"]), one=True)
    if not v:
        abort(404)
    if action == "cancel" and v["status"] in ("Planned", "Ready"):
        x("UPDATE voyages SET status='Cancelled' WHERE id=%s", (vid,))
        x("UPDATE cargo SET status='Approved' WHERE booking_id=%s", (v["booking_id"],))
        x("UPDATE ships SET status='Assigned' WHERE id=%s", (v["ship_id"],))
    else:
        return go("company", "voyages", "Only Planned or Ready voyages can be cancelled.", "danger")
    return go("company", "voyages", "Voyage cancelled.")


# ---------- Customer ----------
@app.route("/customer")
@role_required("customer")
def customer():
    uid = g.user["id"]
    companies = q("SELECT c.*, (SELECT COUNT(*) FROM ships s WHERE s.company_id=c.id "
                  "AND s.status IN ('Available','Assigned')) ships FROM companies c WHERE c.status='Approved' AND c.company_type='Cargo' AND " + SUB_OK + " ORDER BY c.name")
    bookings = q("SELECT b.*, c.name company, sp.name src, dp.name dst, cg.status cargo_status, "
                 "rs.name ship_name, rs.ship_id ship_code FROM bookings b "
                 "JOIN companies c ON c.id=b.company_id JOIN ports sp ON sp.id=b.source_port_id "
                 "JOIN ports dp ON dp.id=b.dest_port_id LEFT JOIN cargo cg ON cg.booking_id=b.id "
                 "LEFT JOIN ships rs ON rs.id=b.ship_id WHERE b.customer_id=%s AND b.booking_type='Cargo' ORDER BY b.id DESC", (uid,))
    trips = my_trips(uid)
    now, notices = datetime.now(), []
    for t in trips:
        if t["status"] != "Approved" or t["pay_status"] != "Paid" or t["depart_time"] is None:
            continue
        dep, arr = sailing(t["preferred_date"], t)
        if arr < now:
            continue
        mins = int((dep - now).total_seconds() // 60)
        left = (f"in {mins // 1440} day(s)" if mins >= 1440 else f"in {mins // 60} h {mins % 60} m") if mins > 0 else "already departed"
        notices.append({"t": t, "dep": dep, "arr": arr, "left": left})
    notices.sort(key=lambda n: n["dep"])
    voyages = q("SELECT v.*, s.name ship_name, s.ship_id ship_code, sp.name src, dp.name dst, cg.status cargo_status "
                "FROM voyages v JOIN bookings b ON b.id=v.booking_id JOIN ships s ON s.id=v.ship_id "
                "JOIN ports sp ON sp.id=v.source_port_id JOIN ports dp ON dp.id=v.dest_port_id "
                "LEFT JOIN cargo cg ON cg.booking_id=b.id WHERE b.customer_id=%s ORDER BY v.id DESC", (uid,))
    updates = {}
    for u in q("SELECT vu.* FROM voyage_updates vu JOIN voyages v ON v.id=vu.voyage_id "
               "JOIN bookings b ON b.id=v.booking_id WHERE b.customer_id=%s ORDER BY vu.id DESC", (uid,)):
        updates.setdefault(u["voyage_id"], []).append(u)
    updates, tracks = timelines(updates)
    return render_template("customer.html", companies=companies, bookings=bookings,
                           voyages=voyages, updates=updates, tracks=tracks, trips=trips, notices=notices)


@app.route("/customer/company/<int:cid>")
@role_required("customer")
def company_ships(cid):
    """Step 2: customer enters the capacity needed -> ships of this company that can carry it."""
    co = q("SELECT c.* FROM companies c WHERE c.id=%s AND c.status='Approved' AND c.company_type='Cargo' AND " + SUB_OK, (cid,), one=True)
    if not co:
        abort(404)
    raw = request.args.get("capacity", "")
    cap, ships = num(raw), None
    if cap is not None and cap > 0:
        ships = q("SELECT * FROM ships WHERE company_id=%s AND status IN ('Available','Assigned') "
                  "AND capacity>=%s AND ship_type NOT IN %s ORDER BY capacity", (cid, cap, tuple(PASSENGER_TYPES)))
    elif raw:
        flash("Enter a valid capacity in tonnes.", "danger")
    return render_template("company_ships.html", co=co, cap=cap, ships=ships,
                           ports=q("SELECT * FROM ports ORDER BY name"),
                           src=request.args.get("source_port_id", ""))


@app.route("/customer/book/<int:sid>")
@role_required("customer")
def book_page(sid):
    """Step 3: booking form for the chosen ship."""
    ship = q("SELECT s.*, c.name company_name, c.company_id company_code FROM ships s "
             "JOIN companies c ON c.id=s.company_id WHERE s.id=%s AND c.status='Approved' "
             "AND s.status IN ('Available','Assigned') AND " + SUB_OK, (sid,), one=True)
    if not ship:
        abort(404)
    return render_template("book.html", ship=ship, ports=q("SELECT * FROM ports ORDER BY name"),
                           weight=num(request.args.get("weight")),
                           src=request.args.get("source_port_id", ""))


@app.post("/customer/bookings")
@role_required("customer")
def add_booking():
    f = request.form
    s = q("SELECT s.*, c.status cstatus FROM ships s JOIN companies c ON c.id=s.company_id WHERE s.id=%s AND c.company_type='Cargo' AND " + SUB_OK,
          (f.get("ship_id"),), one=True)
    if not s or s["cstatus"] != "Approved" or s["status"] not in ("Available", "Assigned"):
        return go("customer", "companies", "That ship is not available for booking.", "danger")

    def back(msg):
        flash(msg, "danger")
        return redirect(url_for("book_page", sid=s["id"], weight=f.get("weight", ""),
                                source_port_id=f.get("source_port_id", "")))
    sp, dp = f.get("source_port_id"), f.get("dest_port_id")
    w, d = num(f.get("weight")), day(f.get("preferred_date"))
    if sp == dp or not w or w <= 0 or not d or not f.get("description", "").strip() \
            or count("SELECT COUNT(*) n FROM ports WHERE id IN (%s,%s)", (sp, dp)) != 2:
        return back("Check ports (must differ), cargo, weight and date.")
    if w > float(s["capacity"]):
        return back(f"Cargo weight is more than this ship's capacity ({s['capacity']} t).")
    bid = x("INSERT INTO bookings(company_id,ship_id,customer_id,source_port_id,dest_port_id,description,weight,preferred_date) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)", (s["company_id"], s["id"], g.user["id"], sp, dp, f["description"].strip(), w, d))
    x("INSERT INTO cargo(company_id,booking_id) VALUES(%s,%s)", (s["company_id"], bid))
    return go("customer", "bookings", f"Booking submitted for {s['name']}. Waiting for company approval.")


@app.post("/customer/bookings/<int:bid>/cancel")
@role_required("customer")
def cancel_booking(bid):
    b = q("SELECT id FROM bookings WHERE id=%s AND customer_id=%s AND status='Pending'", (bid, g.user["id"]), one=True)
    if not b:
        return go("customer", "bookings", "Only pending bookings can be cancelled.", "danger")
    x("UPDATE bookings SET status='Cancelled' WHERE id=%s", (bid,))
    x("DELETE FROM seat_bookings WHERE booking_id=%s", (bid,))          # free the seats of a travel booking
    return go("customer", "bookings", "Booking cancelled.")


# ---------- Travel (passenger seat booking) ----------
def seat_rows(ship_id, travel_date):
    """All seats of a ship with a 'taken' flag for one travel date."""
    return q("SELECT st.*, (SELECT COUNT(*) FROM seat_bookings sb WHERE sb.ship_seat_id=st.id AND sb.travel_date=%s) taken "
             "FROM ship_seats st WHERE st.ship_id=%s ORDER BY FIELD(st.seat_type,'Economy','Premium','Shared Cabin','Private Cabin','Suite'), st.id",
             (travel_date, ship_id))


def my_trips(uid):
    return q("SELECT b.*, c.name company, s.name ship_name, s.ship_id ship_code, s.depart_time, s.arrive_time, s.arrive_day, sp.name src, dp.name dst, "
             "(SELECT GROUP_CONCAT(st.seat_no ORDER BY st.id SEPARATOR ', ') FROM seat_bookings sb "
             " JOIN ship_seats st ON st.id=sb.ship_seat_id WHERE sb.booking_id=b.id) seats, "
             "bp.id pay_id, bp.amount, bp.status pay_status FROM bookings b JOIN companies c ON c.id=b.company_id "
             "JOIN ships s ON s.id=b.ship_id JOIN ports sp ON sp.id=b.source_port_id JOIN ports dp ON dp.id=b.dest_port_id "
             "LEFT JOIN booking_payments bp ON bp.booking_id=b.id "
             "WHERE b.customer_id=%s AND b.booking_type='Travel' ORDER BY b.id DESC", (uid,))


def my_trip(bid):
    t = q("SELECT b.*, c.name company, s.name ship_name, s.ship_id ship_code, s.ship_type, s.depart_time, s.arrive_time, s.arrive_day, sp.name src, dp.name dst, "
          "bp.id pay_id, bp.amount, bp.status pay_status, bp.gateway_ref, bp.paid_at FROM bookings b "
          "JOIN companies c ON c.id=b.company_id JOIN ships s ON s.id=b.ship_id "
          "JOIN ports sp ON sp.id=b.source_port_id JOIN ports dp ON dp.id=b.dest_port_id "
          "LEFT JOIN booking_payments bp ON bp.booking_id=b.id "
          "WHERE b.id=%s AND b.customer_id=%s AND b.booking_type='Travel'", (bid, g.user["id"]), one=True)
    if not t:
        abort(404)
    return t


def travel_upi_uri(t):
    return "upi://pay?" + urlencode({"pa": UPI_ID or "test@upi", "pn": UPI_NAME, "am": f"{money(t['amount']):.2f}",
                                     "cu": "INR", "tn": f"Travel booking {t['id']}", "tr": f"TRV{t['id']}"},
                                    quote_via=quote, safe="@")


@app.post("/company/ships/<int:sid>/seats")
@role_required("company_admin")
def ship_seats_setup(sid):
    """Company sets how many seats of each of the 5 types a passenger ship has, and the price of each."""
    s = q("SELECT * FROM ships WHERE id=%s AND company_id=%s", (sid, g.user["company_id"]), one=True)
    if not s or s["ship_type"] not in PASSENGER_TYPES:
        return go("company", "ships", "Seats can only be set for passenger ships.", "danger")
    for t, (pre, _) in SEAT_TYPES.items():
        key = t.lower().replace(" ", "_")
        n, price = num(request.form.get(key + "_count")) or 0, num(request.form.get(key + "_price")) or 0
        n = int(n)
        if n < 0 or n > 500 or price < 0:
            return go("company", "ships", f"Invalid {t} seat count or price.", "danger")
        have = q("SELECT id FROM ship_seats WHERE ship_id=%s AND seat_type=%s ORDER BY id", (sid, t))
        for i in range(len(have), n):                                   # add missing seats: E1, E2 ...
            x("INSERT INTO ship_seats(ship_id,seat_type,seat_no,price) VALUES(%s,%s,%s,%s)", (sid, t, f"{pre}{i + 1}", price))
        for row in have[n:]:                                            # remove extra seats, only if never booked
            if not count("SELECT COUNT(*) n FROM seat_bookings WHERE ship_seat_id=%s", (row["id"],)):
                x("DELETE FROM ship_seats WHERE id=%s", (row["id"],))
        x("UPDATE ship_seats SET price=%s WHERE ship_id=%s AND seat_type=%s", (price, sid, t))
    return go("company", "ships", "Seat layout saved.")


@app.route("/customer/travel")
@role_required("customer")
def travel_companies():
    """Travel step 1: companies that have at least one passenger ship."""
    companies = q("SELECT c.*, (SELECT COUNT(*) FROM ships s WHERE s.company_id=c.id AND s.ship_type IN %s "
                  "AND s.status='Available' AND s.depart_time IS NOT NULL) ships FROM companies c WHERE c.status='Approved' AND c.company_type='Passenger' AND " + SUB_OK +
                  " HAVING ships > 0 ORDER BY c.name", (tuple(PASSENGER_TYPES),))
    return render_template("travel_companies.html", companies=companies)


@app.route("/customer/travel/company/<int:cid>")
@role_required("customer")
def travel_ships(cid):
    """Travel step 2: route + date -> passenger ships with seats left per type."""
    co = q("SELECT c.* FROM companies c WHERE c.id=%s AND c.status='Approved' AND c.company_type='Passenger' AND " + SUB_OK, (cid,), one=True)
    if not co:
        abort(404)
    f = request.args
    d, ships = day(f.get("travel_date")), None
    if f.get("source_port_id") and f.get("dest_port_id") and d:
        if f["source_port_id"] == f["dest_port_id"] or d < date.today():
            flash("Ports must differ and the date cannot be in the past.", "danger")
        else:
            ships = q("SELECT * FROM ships WHERE company_id=%s AND ship_type IN %s AND status='Available' "
                      "AND route_from_id=%s AND route_to_id=%s AND depart_time IS NOT NULL ORDER BY depart_time",
                      (cid, tuple(PASSENGER_TYPES), f["source_port_id"], f["dest_port_id"]))
            ships = [s for s in ships if sailing(d, s)[0] > datetime.now()]
            for s in ships:
                s["left"] = q("SELECT st.seat_type, COUNT(*) total, SUM(NOT EXISTS(SELECT 1 FROM seat_bookings sb "
                              "WHERE sb.ship_seat_id=st.id AND sb.travel_date=%s)) free, MIN(st.price) price "
                              "FROM ship_seats st WHERE st.ship_id=%s GROUP BY st.seat_type", (d, s["id"]))
    return render_template("travel_ships.html", co=co, ships=ships, ports=q("SELECT * FROM ports ORDER BY name"),
                           src=f.get("source_port_id", ""), dst=f.get("dest_port_id", ""), tdate=f.get("travel_date", ""))


def runs(ship, sp, dp, d):
    """True if the ship's routine covers this route and has not left yet on date d."""
    return ship["depart_time"] is not None and (str(ship["route_from_id"]), str(ship["route_to_id"])) == (sp, dp) \
        and sailing(d, ship)[0] > datetime.now()


@app.route("/customer/travel/book/<int:sid>")
@role_required("customer")
def travel_seat_page(sid):
    """Travel step 3: seat map for the chosen ship and date."""
    ship = q("SELECT s.*, c.name company_name FROM ships s JOIN companies c ON c.id=s.company_id WHERE s.id=%s AND "
             "c.status='Approved' AND c.company_type='Passenger' AND s.ship_type IN %s AND s.status IN ('Available','Assigned') AND " + SUB_OK,
             (sid, tuple(PASSENGER_TYPES)), one=True)
    d, sp, dp = day(request.args.get("travel_date")), request.args.get("source_port_id"), request.args.get("dest_port_id")
    if not ship or not d or d < date.today() or not sp or not dp or sp == dp:
        abort(404)
    if not runs(ship, sp, dp, d):
        abort(404)
    dep, arr = sailing(d, ship)
    seats = {}
    for r in seat_rows(sid, d):
        seats.setdefault(r["seat_type"], []).append(r)
    return render_template("travel_seats.html", ship=ship, seats=seats, seat_types=SEAT_TYPES, tdate=d, sp=sp, dp=dp, dep=dep, arr=arr,
                           src_name=q("SELECT name FROM ports WHERE id=%s", (sp,), one=True),
                           dst_name=q("SELECT name FROM ports WHERE id=%s", (dp,), one=True))


@app.post("/customer/travel/bookings")
@role_required("customer")
def add_travel_booking():
    f = request.form
    s = q("SELECT s.* FROM ships s JOIN companies c ON c.id=s.company_id WHERE s.id=%s AND c.status='Approved' AND "
          "c.company_type='Passenger' AND s.ship_type IN %s AND s.status IN ('Available','Assigned') AND " + SUB_OK, (f.get("ship_id"), tuple(PASSENGER_TYPES)), one=True)
    if not s:
        return go("customer", "home", "That ship is not available.", "danger")
    sp, dp, d = f.get("source_port_id"), f.get("dest_port_id"), day(f.get("travel_date"))
    back = url_for("travel_seat_page", sid=s["id"], travel_date=f.get("travel_date"), source_port_id=sp, dest_port_id=dp)
    seat_ids = f.getlist("seat_id")
    if not d or d < date.today() or sp == dp or not seat_ids or len(seat_ids) > 6 \
            or count("SELECT COUNT(*) n FROM ports WHERE id IN (%s,%s)", (sp, dp)) != 2:
        flash("Choose 1 to 6 seats and a valid route and date.", "danger")
        return redirect(back)
    if not runs(s, sp, dp, d):
        flash("This ship does not sail that route at that time.", "danger")
        return redirect(url_for("travel_companies"))
    seats, people = [], []
    for sid in seat_ids:
        st = q("SELECT * FROM ship_seats WHERE id=%s AND ship_id=%s", (sid, s["id"]), one=True)
        name, age = f.get(f"name_{sid}", "").strip(), num(f.get(f"age_{sid}"))
        if not st or not name or age is None or not 0 < age < 120:
            flash("Enter name and age for every selected seat.", "danger")
            return redirect(back)
        seats.append(st)
        people.append((st["id"], name, int(age), f.get(f"gender_{sid}", "Other")[:10]))
    bid = x("INSERT INTO bookings(company_id,ship_id,customer_id,source_port_id,dest_port_id,booking_type,description,preferred_date) "
            "VALUES(%s,%s,%s,%s,%s,'Travel',%s,%s)", (s["company_id"], s["id"], g.user["id"], sp, dp, f"{len(seats)} seat(s)", d))
    try:
        for seat_id, name, age, gender in people:   # UNIQUE(ship_seat_id, travel_date) stops two people getting one seat
            x("INSERT INTO seat_bookings(booking_id,ship_seat_id,travel_date,passenger_name,age,gender) VALUES(%s,%s,%s,%s,%s,%s)",
              (bid, seat_id, d, name, age, gender))
    except pymysql.err.IntegrityError:
        x("DELETE FROM seat_bookings WHERE booking_id=%s", (bid,))
        x("DELETE FROM bookings WHERE id=%s", (bid,))
        flash("Sorry, one of those seats was just taken. Please choose again.", "danger")
        return redirect(back)
    total = money(sum(Decimal(st["price"]) for st in seats))      # price always calculated on the server
    x("INSERT INTO booking_payments(booking_id,amount,gateway) VALUES(%s,%s,%s)", (bid, total, PAYMENT_MODE))
    return redirect(url_for("travel_pay_page", bid=bid))


@app.route("/customer/travel/<int:bid>/pay")
@role_required("customer")
def travel_pay_page(bid):
    t = my_trip(bid)
    return render_template("travel_pay.html", t=t, mode=PAYMENT_MODE, upi_ready=bool(UPI_ID) or PAYMENT_MODE == "mock")


@app.route("/customer/travel/<int:bid>/qr.svg")
@role_required("customer")
def travel_qr(bid):
    import segno
    t = my_trip(bid)
    if t["pay_status"] != "Created":
        abort(404)
    buf = io.BytesIO()
    segno.make(travel_upi_uri(t), error="m").save(buf, kind="svg", scale=6, border=2, dark="#002366")
    return Response(buf.getvalue(), mimetype="image/svg+xml", headers={"Cache-Control": "no-store"})


def mark_trip_paid(bid, ref=None):
    """Paid -> booking becomes Approved (seats confirmed). Safe to call twice."""
    with db().cursor() as c:
        c.execute("UPDATE booking_payments SET status='Paid', paid_at=NOW(), gateway_ref=COALESCE(%s, gateway_ref) "
                  "WHERE booking_id=%s AND status IN ('Created','Submitted')", (ref, bid))
        if c.rowcount != 1:
            return False
    x("UPDATE bookings SET status='Approved' WHERE id=%s", (bid,))
    return True


@app.post("/customer/travel/<int:bid>/reference")
@role_required("customer")
def travel_reference(bid):
    t, ref = my_trip(bid), request.form.get("reference", "").strip()
    if PAYMENT_MODE != "upi" or t["pay_status"] != "Created":
        abort(403)
    if not re.fullmatch(r"\d{12}", ref):
        flash("Enter the 12-digit UPI reference (UTR) shown in your payment app.", "danger")
    else:
        x("UPDATE booking_payments SET status='Submitted', gateway_ref=%s WHERE booking_id=%s AND status='Created'", (ref, bid))
        flash("Reference received. Your seats are confirmed once the company verifies the payment.", "success")
    return redirect(url_for("travel_pay_page", bid=bid))


@app.post("/customer/travel/<int:bid>/test-confirm")
@role_required("customer")
def travel_test_confirm(bid):
    my_trip(bid)
    if PAYMENT_MODE != "mock":                      # TEST MODE ONLY
        abort(403)
    if mark_trip_paid(bid, ref=f"TEST-{bid}"):
        t = my_trip(bid)
        when = f" {t['ship_name']} leaves {t['src']} on {t['preferred_date']:%d %b} at {clock(t['depart_time'])}." if t["depart_time"] is not None else ""
        flash("Seats booked." + when, "success")
    return redirect(url_for("travel_receipt", bid=bid))


@app.post("/customer/travel/<int:bid>/cancel")
@role_required("customer")
def travel_cancel(bid):
    t = my_trip(bid)
    if t["pay_status"] in ("Created",) and t["status"] == "Pending":
        x("UPDATE booking_payments SET status='Failed' WHERE booking_id=%s", (bid,))
        x("UPDATE bookings SET status='Cancelled' WHERE id=%s", (bid,))
        x("DELETE FROM seat_bookings WHERE booking_id=%s", (bid,))
    return go("customer", "trips", "Travel booking cancelled.", "warning")


CODE39 = {"0": "nnnwwnwnn", "1": "wnnwnnnnw", "2": "nnwwnnnnw", "3": "wnwwnnnnn", "4": "nnnwwnnnw", "5": "wnnwwnnnn",
          "6": "nnwwwnnnn", "7": "nnnwnnwnw", "8": "wnnwnnwnn", "9": "nnwwnnwnn", "A": "wnnnnwnnw", "B": "nnwnnwnnw",
          "C": "wnwnnwnnn", "D": "nnnnwwnnw", "E": "wnnnwwnnn", "F": "nnwnwwnnn", "G": "nnnnnwwnw", "H": "wnnnnwwnn",
          "I": "nnwnnwwnn", "J": "nnnnwwwnn", "K": "wnnnnnnww", "L": "nnwnnnnww", "M": "wnwnnnnwn", "N": "nnnnwnnww",
          "O": "wnnnwnnwn", "P": "nnwnwnnwn", "Q": "nnnnnnwww", "R": "wnnnnnwwn", "S": "nnwnnnwwn", "T": "nnnnwnwwn",
          "U": "wwnnnnnnw", "V": "nwwnnnnnw", "W": "wwwnnnnnn", "X": "nwnnwnnnw", "Y": "wwnnwnnnn", "Z": "nwwnwnnnn",
          "-": "nwnnnnwnw", "*": "nwnnwnwnn"}


def barcode_svg(text, h=46):
    """Code 39 barcode as inline SVG (scannable, no extra package needed)."""
    x_pos, bars = 0, []
    for ch in f"*{text.upper()}*":
        for i, w in enumerate(CODE39[ch]):
            width = 3 if w == "w" else 1
            if i % 2 == 0:                                   # even positions are bars, odd are spaces
                bars.append(f'<rect x="{x_pos}" y="0" width="{width}" height="{h}"/>')
            x_pos += width
        x_pos += 1                                           # gap between characters
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {x_pos} {h}" preserveAspectRatio="none" '
            f'width="100%" height="{h}" fill="#000">{"".join(bars)}</svg>')


@app.route("/customer/travel/<int:bid>/receipt")
@role_required("customer")
def travel_receipt(bid):
    import segno
    t = my_trip(bid)
    if t["pay_status"] != "Paid":
        return redirect(url_for("travel_pay_page", bid=bid))
    pax = q("SELECT sb.*, st.seat_no, st.seat_type, st.price FROM seat_bookings sb JOIN ship_seats st ON st.id=sb.ship_seat_id "
            "WHERE sb.booking_id=%s ORDER BY st.id", (bid,))
    voyage = None
    if t["depart_time"] is not None:
        dep, arr = sailing(t["preferred_date"], t)
        voyage = {"departure_date": f"{dep:%d %b %I:%M %p}", "eta": f"{arr:%d %b %I:%M %p}"}
    rno = f"SS-{bid:06d}"
    detail = (f"SEA SYNC {rno} | {t['company']} | Ship {t['ship_code']} {t['ship_name']} | {t['src']} to {t['dst']} | "
              f"Date {t['preferred_date']} | Seats {', '.join(p['seat_no'] for p in pax)} | "
              f"Passengers {', '.join(p['passenger_name'] for p in pax)} | Paid INR {t['amount']}")
    qr = segno.make(detail, error="m").svg_inline(scale=4, border=1, dark="#000", omitsize=True)
    return render_template("travel_receipt.html", t=t, pax=pax, voyage=voyage, rno=rno, qr=qr, barcode=barcode_svg(rno))


@app.post("/company/travel/<int:bid>/confirm-payment")
@role_required("company_admin")
def travel_confirm_payment(bid):
    """UPI mode: company checks the UTR in its bank, then confirms."""
    if not q("SELECT id FROM bookings WHERE id=%s AND company_id=%s AND booking_type='Travel'", (bid, g.user["company_id"]), one=True):
        abort(404)
    ok = mark_trip_paid(bid)
    return go("company", "bookings", "Payment confirmed. Seats are booked." if ok else "Nothing to confirm.", "success" if ok else "danger")


# ---------- Captain ----------
def my_ship():
    return q("SELECT s.* FROM captain_assignments a JOIN ships s ON s.id=a.ship_id "
             "WHERE a.captain_id=%s AND a.active=1 AND a.company_id=%s", (g.user["id"], g.user["company_id"]), one=True)


@app.route("/captain")
@role_required("captain")
def captain():
    ship = my_ship()
    voyages, updates = [], {}
    if ship:
        voyages = q("SELECT v.*, sp.name src, dp.name dst, cg.status cargo_status, b.description FROM voyages v "
                    "JOIN bookings b ON b.id=v.booking_id JOIN ports sp ON sp.id=v.source_port_id "
                    "JOIN ports dp ON dp.id=v.dest_port_id LEFT JOIN cargo cg ON cg.booking_id=b.id "
                    "WHERE v.ship_id=%s AND v.company_id=%s ORDER BY v.id DESC", (ship["id"], g.user["company_id"]))
        for u in q("SELECT vu.* FROM voyage_updates vu JOIN voyages v ON v.id=vu.voyage_id "
                   "WHERE v.ship_id=%s AND v.company_id=%s ORDER BY vu.id DESC", (ship["id"], g.user["company_id"])):
            updates.setdefault(u["voyage_id"], []).append(u)
    updates, tracks = timelines(updates)
    return render_template("captain.html", ship=ship, voyages=voyages, updates=updates, next_status=NEXT_STATUS, tracks=tracks)


@app.post("/captain/voyages/<int:vid>/update")
@role_required("captain")
def captain_update(vid):
    ship, f = my_ship(), request.form
    v = q("SELECT * FROM voyages WHERE id=%s AND company_id=%s", (vid, g.user["company_id"]), one=True)
    if not ship or not v or v["ship_id"] != ship["id"]:
        abort(403)
    st = f.get("status", "")
    lat, lng = num(f.get("latitude")), num(f.get("longitude"))
    if v["status"] in ("Completed", "Cancelled"):
        return go("captain", None, "This voyage is closed.", "danger")
    if (lat is None) != (lng is None) or (lat is not None and not (-90 <= lat <= 90 and -180 <= lng <= 180)):
        return go("captain", None, "Enter both latitude (-90..90) and longitude (-180..180).", "danger")
    file = request.files.get("photo")
    has_photo = bool(file and file.filename)
    if not st and lat is None and not has_photo:
        return go("captain", None, "Choose a voyage status, location or photo.", "danger")

    if st and st not in NEXT_STATUS.get(v["status"], []):
        return go("captain", None, f"Cannot set '{st}' while the voyage is {v['status']}.", "danger")
    photo = None
    if has_photo:
        try:
            photo = save_photo(file)
        except ValueError as e:
            return go("captain", None, str(e), "danger")

    if st == "Departed":
        x("UPDATE voyages SET status='In Transit' WHERE id=%s", (vid,))
        x("UPDATE ships SET status='On Voyage' WHERE id=%s", (ship["id"],))
        x("UPDATE cargo SET status='In Transit' WHERE booking_id=%s", (v["booking_id"],))
    elif st == "Delayed":
        x("UPDATE voyages SET status='Delayed' WHERE id=%s", (vid,))
    elif st == "Arrived":                      # arrival delivers the cargo and closes the voyage
        x("UPDATE voyages SET status='Completed' WHERE id=%s", (vid,))
        x("UPDATE cargo SET status='Delivered' WHERE booking_id=%s", (v["booking_id"],))
        x("UPDATE ships SET status='Assigned', current_port_id=%s WHERE id=%s", (v["dest_port_id"], ship["id"]))
    label = st or ("Location" if lat is not None else "Photo")
    x("INSERT INTO voyage_updates(company_id,voyage_id,status,latitude,longitude,note,photo,created_by) "
      "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
      (g.user["company_id"], vid, label, lat, lng, f.get("note", "").strip()[:250], photo, g.user["id"]))
    return go("captain", None, "Cargo delivered. Voyage completed." if st == "Arrived" else "Update saved.")


@app.post("/captain/voyages/<int:vid>/location")
@role_required("captain")
def captain_live(vid):
    """Called every minute by the browser while the captain has auto-share switched on."""
    ship = my_ship()
    v = q("SELECT * FROM voyages WHERE id=%s AND company_id=%s", (vid, g.user["company_id"]), one=True)
    if not ship or not v or v["ship_id"] != ship["id"]:
        abort(403)
    lat, lng = num(request.form.get("latitude")), num(request.form.get("longitude"))
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return jsonify(ok=False, error="Invalid location."), 400
    if v["status"] not in ("Ready", "In Transit", "Delayed"):
        return jsonify(ok=False, stop=True, error="Voyage is not active. Auto-share stopped."), 409
    if not count("SELECT COUNT(*) n FROM voyage_updates WHERE voyage_id=%s AND status='Live' "
                 "AND created_at > NOW() - INTERVAL 20 SECOND", (vid,)):
        x("INSERT INTO voyage_updates(company_id,voyage_id,status,latitude,longitude,note,created_by) "
          "VALUES(%s,%s,'Live',%s,%s,'Auto location',%s)", (g.user["company_id"], vid, lat, lng, g.user["id"]))
    return jsonify(ok=True)


@app.route("/api/voyages/<int:vid>/track")
@role_required("company_admin", "captain", "customer")
def api_track(vid):
    u = g.user
    if u["role"] == "customer":
        v = q("SELECT v.id FROM voyages v JOIN bookings b ON b.id=v.booking_id WHERE v.id=%s AND b.customer_id=%s",
              (vid, u["id"]), one=True)
    elif u["role"] == "captain":
        s = my_ship()
        v = s and q("SELECT id FROM voyages WHERE id=%s AND ship_id=%s AND company_id=%s",
                    (vid, s["id"], u["company_id"]), one=True)
    else:
        v = q("SELECT id FROM voyages WHERE id=%s AND company_id=%s", (vid, u["company_id"]), one=True)
    if not v:
        abort(404)
    rows = q("SELECT status, latitude, longitude, created_at FROM voyage_updates WHERE voyage_id=%s "
             "ORDER BY id DESC LIMIT 300", (vid,))
    return jsonify(track(rows))


@app.route("/logo/<int:cid>")
def company_logo(cid):
    c = q("SELECT logo FROM companies WHERE id=%s AND logo IS NOT NULL", (cid,), one=True)
    if not c:
        abort(404)
    return send_upload(c["logo"])


@app.route("/photos/<int:upid>")
@role_required("company_admin", "captain")
def photo(upid):
    u = q("SELECT photo FROM voyage_updates WHERE id=%s AND company_id=%s AND photo IS NOT NULL",
          (upid, g.user["company_id"]), one=True)
    if not u:
        abort(404)
    return send_upload(u["photo"])


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG") == "1")
