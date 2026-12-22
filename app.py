import os, sqlite3, csv, io, re
from datetime import datetime, date
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, send_file, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
import psycopg
from psycopg.rows import dict_row

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(APP_DIR, "office_breakfast.db"))
DATABASE_URL = os.environ.get("DATABASE_URL", "")
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key-before-production")
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

class HybridRow(dict):
    # Supports both row["column"] and list(row), as used by the CSV export.
    def __iter__(self):
        return iter(self.values())

def hybrid_row(cursor, values):
    return HybridRow({col.name: value for col, value in zip(cursor.description, values)})

class PostgresConnection:
    def __init__(self, connection):
        self.connection = connection
    def execute(self, sql, params=()):
        sql = sql.replace("?", "%s")
        return self.connection.execute(sql, params)
    def executescript(self, script):
        # Schema statements are simple CREATE TABLE statements separated by semicolons.
        for statement in script.split(";"):
            statement = statement.strip()
            if statement:
                statement = statement.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
                self.connection.execute(statement)
    def commit(self): self.connection.commit()
    def close(self): self.connection.close()

def db():
    if DATABASE_URL:
        url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
        return PostgresConnection(psycopg.connect(url, row_factory=hybrid_row))
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con

def init_db():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        display_name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('admin','user')),
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS restaurants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        phone TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE IF NOT EXISTS menu_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        price REAL NOT NULL,
        active INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id),
        restaurant_id INTEGER NOT NULL REFERENCES restaurants(id),
        order_date TEXT NOT NULL,
        payment_method TEXT NOT NULL CHECK(payment_method IN ('Cash','InstaPay')),
        payment_status TEXT NOT NULL DEFAULT 'unpaid' CHECK(payment_status IN ('unpaid','paid')),
        status TEXT NOT NULL DEFAULT 'new',
        created_at TEXT NOT NULL,
        total REAL NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
        menu_item_id INTEGER REFERENCES menu_items(id),
        item_name TEXT NOT NULL,
        unit_price REAL NOT NULL,
        quantity INTEGER NOT NULL,
        line_total REAL NOT NULL
    );
    """)
    if not con.execute("SELECT id FROM users WHERE role='admin'").fetchone():
        con.execute("INSERT INTO users(username,display_name,password_hash,role,created_at) VALUES(?,?,?,?,?)",
                    ("admin","Administrator",generate_password_hash(os.environ.get("ADMIN_PASSWORD", "Admin@12345")),"admin",datetime.now().isoformat(timespec="seconds")))
    con.commit()
    con.close()

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper

def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login"))
        if session.get("role") != "admin":
            abort(403)
        return fn(*args, **kwargs)
    return wrapper

@app.context_processor
def inject_globals():
    return {"current_user": session.get("display_name"), "is_admin": session.get("role") == "admin"}

@app.route("/")
def index():
    if not session.get("user_id"):
        return redirect(url_for("login"))
    return redirect(url_for("admin_dashboard" if session.get("role") == "admin" else "new_order"))

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username","").strip()
        password = request.form.get("password","")
        con = db()
        user = con.execute("SELECT * FROM users WHERE username=? AND active=1", (username,)).fetchone()
        con.close()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session.update(user_id=user["id"], username=user["username"], display_name=user["display_name"], role=user["role"])
            return redirect(url_for("index"))
        flash("اسم المستخدم أو كلمة المرور غير صحيحة.")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/order", methods=["GET","POST"])
@login_required
def new_order():
    con = db()
    restaurants = con.execute("SELECT * FROM restaurants WHERE active=1 ORDER BY name").fetchall()
    selected_restaurant = request.args.get("restaurant_id", type=int)
    items = []
    if selected_restaurant:
        items = con.execute("SELECT * FROM menu_items WHERE restaurant_id=? AND active=1 ORDER BY name", (selected_restaurant,)).fetchall()
    if request.method == "POST":
        rid = request.form.get("restaurant_id", type=int)
        method = request.form.get("payment_method")
        if method not in ("Cash","InstaPay"):
            flash("اختار طريقة دفع صحيحة.")
            con.close()
            return redirect(url_for("new_order"))
        restaurant = con.execute("SELECT * FROM restaurants WHERE id=? AND active=1", (rid,)).fetchone()
        if not restaurant:
            flash("المطعم غير متاح.")
            con.close()
            return redirect(url_for("new_order"))
        selected = []
        for key, value in request.form.items():
            if key.startswith("qty_"):
                try:
                    item_id, qty = int(key[4:]), int(value)
                except ValueError:
                    continue
                if qty > 0:
                    item = con.execute("SELECT * FROM menu_items WHERE id=? AND restaurant_id=? AND active=1", (item_id,rid)).fetchone()
                    if item:
                        selected.append((item, min(qty,99)))
        if not selected:
            flash("اختار صنف واحد على الأقل.")
            con.close()
            return redirect(url_for("new_order", restaurant_id=rid))
        total = sum(float(i["price"])*q for i,q in selected)
        now = datetime.now()
        cur = con.execute("INSERT INTO orders(user_id,restaurant_id,order_date,payment_method,created_at,total) VALUES(?,?,?,?,?,?) RETURNING id",
                          (session["user_id"],rid,date.today().isoformat(),method,now.isoformat(timespec="seconds"),total))
        oid = cur.fetchone()["id"]
        for item, qty in selected:
            con.execute("INSERT INTO order_items(order_id,menu_item_id,item_name,unit_price,quantity,line_total) VALUES(?,?,?,?,?,?)",
                        (oid,item["id"],item["name"],item["price"],qty,float(item["price"])*qty))
        con.commit()
        con.close()
        flash("تم تسجيل طلبك بنجاح.")
        return redirect(url_for("my_orders"))
    con.close()
    return render_template("order.html", restaurants=restaurants, items=items, selected_restaurant=selected_restaurant)

@app.route("/my-orders")
@login_required
def my_orders():
    con = db()
    orders = con.execute("""SELECT o.*, r.name restaurant_name FROM orders o
                         JOIN restaurants r ON r.id=o.restaurant_id WHERE o.user_id=?
                         ORDER BY o.created_at DESC""", (session["user_id"],)).fetchall()
    details = {}
    for o in orders:
        details[o["id"]] = con.execute("SELECT * FROM order_items WHERE order_id=?", (o["id"],)).fetchall()
    con.close()
    return render_template("my_orders.html", orders=orders, details=details)

@app.route("/admin")
@admin_required
def admin_dashboard():
    day = request.args.get("day") or date.today().isoformat()
    con = db()
    stats = con.execute("""SELECT COUNT(*) orders_count, COALESCE(SUM(total),0) total,
                        SUM(CASE WHEN payment_status='paid' THEN 1 ELSE 0 END) paid_count,
                        SUM(CASE WHEN payment_status='unpaid' THEN 1 ELSE 0 END) unpaid_count
                        FROM orders WHERE order_date=?""", (day,)).fetchone()
    orders = con.execute("""SELECT o.*, u.display_name, r.name restaurant_name
                         FROM orders o JOIN users u ON u.id=o.user_id
                         JOIN restaurants r ON r.id=o.restaurant_id
                         WHERE o.order_date=? ORDER BY r.name,u.display_name,o.created_at""", (day,)).fetchall()
    items = {o["id"]: con.execute("SELECT * FROM order_items WHERE order_id=?", (o["id"],)).fetchall() for o in orders}
    totals = con.execute("""SELECT r.id,r.name,COUNT(o.id) count,COALESCE(SUM(o.total),0) total
                          FROM restaurants r LEFT JOIN orders o ON o.restaurant_id=r.id AND o.order_date=?
                          WHERE r.active=1 GROUP BY r.id ORDER BY r.name""", (day,)).fetchall()
    con.close()
    return render_template("admin.html", day=day, stats=stats, orders=orders, items=items, totals=totals)

@app.route("/admin/payment/<int:order_id>", methods=["POST"])
@admin_required
def toggle_payment(order_id):
    con = db()
    row = con.execute("SELECT payment_status FROM orders WHERE id=?", (order_id,)).fetchone()
    if row:
        new_status = "paid" if row["payment_status"] == "unpaid" else "unpaid"
        con.execute("UPDATE orders SET payment_status=? WHERE id=?", (new_status,order_id))
        con.commit()
    con.close()
    return redirect(request.referrer or url_for("admin_dashboard"))

@app.route("/admin/users", methods=["GET","POST"])
@admin_required
def manage_users():
    con = db()
    if request.method == "POST":
        username = request.form.get("username","").strip()
        display_name = request.form.get("display_name","").strip()
        password = request.form.get("password","")
        if not username or not display_name or len(password) < 8:
            flash("أدخل اسم المستخدم والاسم الظاهر وكلمة مرور 8 أحرف على الأقل.")
        else:
            try:
                con.execute("INSERT INTO users(username,display_name,password_hash,role,created_at) VALUES(?,?,?,?,?)",
                            (username,display_name,generate_password_hash(password),"user",datetime.now().isoformat(timespec="seconds")))
                con.commit()
                flash("تم إنشاء حساب الموظف.")
            except (sqlite3.IntegrityError, psycopg.IntegrityError):
                flash("اسم المستخدم مستخدم بالفعل.")
    users = con.execute("SELECT id,username,display_name,active,created_at FROM users WHERE role='user' ORDER BY display_name").fetchall()
    con.close()
    return render_template("users.html", users=users)

@app.route("/admin/users/<int:user_id>/toggle", methods=["POST"])
@admin_required
def toggle_user(user_id):
    con = db()
    con.execute("UPDATE users SET active=CASE active WHEN 1 THEN 0 ELSE 1 END WHERE id=? AND role='user'", (user_id,))
    con.commit()
    con.close()
    return redirect(url_for("manage_users"))

@app.route("/admin/restaurants", methods=["GET","POST"])
@admin_required
def restaurants():
    con = db()
    if request.method == "POST":
        name = request.form.get("name","").strip()
        phone = request.form.get("phone","").strip()
        notes = request.form.get("notes","").strip()
        if name:
            con.execute("INSERT INTO restaurants(name,phone,notes) VALUES(?,?,?)", (name,phone,notes))
            con.commit()
            flash("تمت إضافة المطعم.")
    rows = con.execute("SELECT * FROM restaurants ORDER BY name").fetchall()
    con.close()
    return render_template("restaurants.html", restaurants=rows)

@app.route("/admin/restaurants/<int:rid>/toggle", methods=["POST"])
@admin_required
def toggle_restaurant(rid):
    con = db()
    con.execute("UPDATE restaurants SET active=CASE active WHEN 1 THEN 0 ELSE 1 END WHERE id=?", (rid,))
    con.commit()
    con.close()
    return redirect(url_for("restaurants"))

@app.route("/admin/menu/<int:rid>", methods=["GET","POST"])
@admin_required
def menu(rid):
    con = db()
    restaurant = con.execute("SELECT * FROM restaurants WHERE id=?", (rid,)).fetchone()
    if not restaurant:
        con.close()
        abort(404)
    if request.method == "POST":
        name = request.form.get("name","").strip()
        try: price = float(request.form.get("price",""))
        except ValueError: price = -1
        if name and price >= 0:
            con.execute("INSERT INTO menu_items(restaurant_id,name,price) VALUES(?,?,?)", (rid,name,price))
            con.commit()
            flash("تمت إضافة الصنف.")
        else:
            flash("راجع اسم الصنف والسعر.")
    items = con.execute("SELECT * FROM menu_items WHERE restaurant_id=? ORDER BY name", (rid,)).fetchall()
    con.close()
    return render_template("menu.html", restaurant=restaurant, items=items)

@app.route("/admin/menu-item/<int:item_id>/toggle", methods=["POST"])
@admin_required
def toggle_item(item_id):
    con = db()
    con.execute("UPDATE menu_items SET active=CASE active WHEN 1 THEN 0 ELSE 1 END WHERE id=?", (item_id,))
    con.commit()
    con.close()
    return redirect(request.referrer or url_for("restaurants"))

@app.route("/admin/export")
@admin_required
def export_csv():
    day = request.args.get("day") or date.today().isoformat()
    con = db()
    rows = con.execute("""SELECT o.id,o.order_date,u.display_name,r.name restaurant_name,
                       oi.item_name,oi.quantity,oi.unit_price,oi.line_total,o.payment_method,
                       CASE o.payment_status WHEN 'paid' THEN 'مدفوع' ELSE 'لم يدفع' END payment_status
                       FROM orders o JOIN users u ON u.id=o.user_id JOIN restaurants r ON r.id=o.restaurant_id
                       JOIN order_items oi ON oi.order_id=o.id WHERE o.order_date=? ORDER BY r.name,u.display_name""", (day,)).fetchall()
    con.close()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["رقم الطلب","التاريخ","الموظف","المطعم","الصنف","الكمية","سعر الوحدة","الإجمالي","طريقة الدفع","حالة الدفع"])
    for row in rows: writer.writerow(list(row))
    data = io.BytesIO(("\ufeff"+output.getvalue()).encode("utf-8"))
    return send_file(data, mimetype="text/csv; charset=utf-8", as_attachment=True, download_name=f"breakfast_orders_{day}.csv")

@app.route("/health")
def health():
    return "Office Breakfast is running", 200

# Initialize schema for both local execution and cloud WSGI deployment.
init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
