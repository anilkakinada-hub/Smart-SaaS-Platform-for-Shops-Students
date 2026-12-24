from __future__ import annotations

import os
import secrets
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

import mysql.connector
from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

# ---------------------------------------------------------------------------
# App & Security Configuration
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SECRET_KEY_FILE = os.path.join(BASE_DIR, ".secret_key")


def _load_secret_key() -> str:
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    if os.path.exists(SECRET_KEY_FILE):
        with open(SECRET_KEY_FILE, "r", encoding="utf-8") as fh:
            key = fh.read().strip()
            if key:
                return key
    key = secrets.token_hex(32)
    try:
        with open(SECRET_KEY_FILE, "w", encoding="utf-8") as fh:
            fh.write(key)
    except OSError:
        pass
    return key


app = Flask(__name__)
app.secret_key = _load_secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=14),
)

DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "user": os.environ.get("DB_USER", "root"),
    "password": os.environ.get("DB_PASSWORD", "Inventory123"),
    "database": os.environ.get("DB_NAME", "inventory_db"),
}

EXPENSE_CATEGORIES = [
    "Food & Snacks",
    "Books & Stationery",
    "Transport",
    "Groceries",
    "Hostel & Rent",
    "Utilities",
    "Entertainment",
    "General",
]

LOW_STOCK_THRESHOLD = 10


def get_db():
    return mysql.connector.connect(**DB_CONFIG)


# ---------------------------------------------------------------------------
# Idempotent Database Migration (Preserves ALL Existing Data)
# ---------------------------------------------------------------------------
def _column_exists(cur, table: str, column: str) -> bool:
    cur.execute(
        """
        SELECT COUNT(*)
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s
        """,
        (DB_CONFIG["database"], table, column),
    )
    return cur.fetchone()[0] > 0


def init_db() -> None:
    db = get_db()
    cur = db.cursor()
    try:
        # 1. Users table (separate namespace per role)
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INT AUTO_INCREMENT PRIMARY KEY,
                username VARCHAR(80) NOT NULL,
                full_name VARCHAR(120) NOT NULL,
                password_hash VARCHAR(255) NOT NULL,
                role ENUM('shopkeeper', 'student') NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE KEY uniq_username_role (username, role)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )

        # 2. Ensure items table exists with ownership & metadata columns
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id INT AUTO_INCREMENT PRIMARY KEY,
                name VARCHAR(100),
                quantity INT,
                price DECIMAL(10, 2)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        if not _column_exists(cur, "items", "user_id"):
            cur.execute("ALTER TABLE items ADD COLUMN user_id INT NULL AFTER id")
        if not _column_exists(cur, "items", "low_stock_threshold"):
            cur.execute("ALTER TABLE items ADD COLUMN low_stock_threshold INT NOT NULL DEFAULT 10")
        if not _column_exists(cur, "items", "updated_at"):
            cur.execute(
                "ALTER TABLE items ADD COLUMN updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP "
                "ON UPDATE CURRENT_TIMESTAMP"
            )

        # 3. Ensure purchases table exists with ownership & category columns
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS purchases (
                id INT AUTO_INCREMENT PRIMARY KEY,
                item VARCHAR(100),
                quantity INT,
                unit_price DECIMAL(10, 2),
                bought_on DATE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        if not _column_exists(cur, "purchases", "user_id"):
            cur.execute("ALTER TABLE purchases ADD COLUMN user_id INT NULL AFTER id")
        if not _column_exists(cur, "purchases", "category"):
            cur.execute("ALTER TABLE purchases ADD COLUMN category VARCHAR(60) NOT NULL DEFAULT 'General'")
        if not _column_exists(cur, "purchases", "created_at"):
            cur.execute("ALTER TABLE purchases ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP")

        # 4. Stock history audit table
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS stock_history (
                id INT AUTO_INCREMENT PRIMARY KEY,
                user_id INT NOT NULL,
                item_id INT NULL,
                item_name VARCHAR(100) NOT NULL,
                action VARCHAR(30) NOT NULL,
                quantity_change INT NOT NULL,
                new_quantity INT NOT NULL,
                unit_price DECIMAL(10, 2) NOT NULL,
                note VARCHAR(255) NOT NULL DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_stock_history_user (user_id, created_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )

        # 5. Seed starter accounts only if missing so existing records stay accessible
        cur.execute("SELECT id FROM users WHERE role = 'shopkeeper' ORDER BY id ASC LIMIT 1")
        row = cur.fetchone()
        if row:
            default_shop_id = row[0]
        else:
            cur.execute(
                "INSERT INTO users (username, full_name, password_hash, role) VALUES (%s, %s, %s, 'shopkeeper')",
                ("owner", "Shop Owner", generate_password_hash("Shop@1234")),
            )
            default_shop_id = cur.lastrowid

        cur.execute("SELECT id FROM users WHERE role = 'student' ORDER BY id ASC LIMIT 1")
        row = cur.fetchone()
        if row:
            default_student_id = row[0]
        else:
            cur.execute(
                "INSERT INTO users (username, full_name, password_hash, role) VALUES (%s, %s, %s, 'student')",
                ("student", "Demo Student", generate_password_hash("Study@1234")),
            )
            default_student_id = cur.lastrowid

        # 6. Attach orphaned legacy rows to starter accounts (never deletes data)
        cur.execute("UPDATE items SET user_id = %s WHERE user_id IS NULL", (default_shop_id,))
        cur.execute("UPDATE purchases SET user_id = %s WHERE user_id IS NULL", (default_student_id,))

        # 7. Seed initial stock_history entries once if table is empty and items exist
        cur.execute("SELECT COUNT(*) FROM stock_history")
        if cur.fetchone()[0] == 0:
            cur.execute("SELECT id, user_id, name, quantity, price FROM items WHERE user_id IS NOT NULL")
            existing_items = cur.fetchall()
            for item_id, uid, name, qty, price in existing_items:
                cur.execute(
                    """
                    INSERT INTO stock_history
                        (user_id, item_id, item_name, action, quantity_change, new_quantity, unit_price, note)
                    VALUES (%s, %s, %s, 'initial', %s, %s, %s, 'Migrated existing inventory item')
                    """,
                    (uid, item_id, name or "Unnamed", int(qty or 0), int(qty or 0), price or Decimal("0.00")),
                )

        db.commit()
    finally:
        cur.close()
        db.close()


# ---------------------------------------------------------------------------
# Helpers & Role Guards
# ---------------------------------------------------------------------------
def _parse_int(value: str, default: int | None = None, min_val: int | None = None) -> int | None:
    try:
        num = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if min_val is not None and num < min_val:
        return default
    return num


def _parse_decimal(value: str, default: Decimal | None = None, min_val: Decimal | None = None) -> Decimal | None:
    try:
        num = Decimal(str(value).strip()).quantize(Decimal("0.01"))
    except (TypeError, ValueError, InvalidOperation):
        return default
    if min_val is not None and num < min_val:
        return default
    return num


def role_required(required_role: str):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user_id = session.get("user_id")
            user_role = session.get("role")
            if not user_id or not user_role:
                flash("Please sign in to access that dashboard.", "info")
                login_endpoint = "shop_login" if required_role == "shopkeeper" else "student_login"
                return redirect(url_for(login_endpoint))
            if user_role != required_role:
                if user_role == "shopkeeper":
                    flash("You are signed in as a Shopkeeper. Sign out first to open the Student Tracker.", "warning")
                    return redirect(url_for("shop_dashboard"))
                flash("You are signed in as a Student. Sign out first to open the Shop Tracker.", "warning")
                return redirect(url_for("student_dashboard"))
            return view(*args, **kwargs)

        return wrapped

    return decorator


def _login_user(user_row, role: str, remember: bool) -> None:
    session.clear()
    session.permanent = remember
    session["user_id"] = user_row[0]
    session["username"] = user_row[1]
    session["full_name"] = user_row[2]
    session["role"] = role


@app.context_processor
def inject_globals():
    return {
        "current_user": {
            "id": session.get("user_id"),
            "username": session.get("username"),
            "full_name": session.get("full_name"),
            "role": session.get("role"),
        }
        if session.get("user_id")
        else None,
        "expense_categories": EXPENSE_CATEGORIES,
        "today_iso": date.today().isoformat(),
    }


@app.template_filter("inr")
def format_inr(value) -> str:
    try:
        num = Decimal(str(value or 0))
    except InvalidOperation:
        num = Decimal("0")
    return f"{num:,.2f}"


# ---------------------------------------------------------------------------
# Landing & Logout Routes
# ---------------------------------------------------------------------------
@app.route("/")
def landing():
    return render_template("landing.html")


@app.route("/logout", methods=["GET", "POST"])
def logout():
    role = session.get("role")
    session.clear()
    flash("You have been signed out safely.", "success")
    if role == "shopkeeper":
        return redirect(url_for("shop_login"))
    if role == "student":
        return redirect(url_for("student_login"))
    return redirect(url_for("landing"))


# ---------------------------------------------------------------------------
# Shopkeeper Authentication
# ---------------------------------------------------------------------------
@app.route("/shop/login", methods=["GET", "POST"])
def shop_login():
    if session.get("user_id") and session.get("role") == "shopkeeper":
        return redirect(url_for("shop_dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        remember = request.form.get("remember") == "on"

        if not username or not password:
            flash("Please enter both your username and password.", "error")
            return render_template("auth_shop.html", mode="login", last_username=username)

        db = get_db()
        cur = db.cursor()
        try:
            cur.execute(
                "SELECT id, username, full_name, password_hash FROM users WHERE username = %s AND role = 'shopkeeper'",
                (username,),
            )
            user = cur.fetchone()
        finally:
            cur.close()
            db.close()

        if not user or not check_password_hash(user[3], password):
            flash("Invalid shopkeeper username or password.", "error")
            return render_template("auth_shop.html", mode="login", last_username=username)

        _login_user(user, "shopkeeper", remember)
        flash(f"Welcome back, {user[2]}!", "success")
        return redirect(url_for("shop_dashboard"))

    return render_template("auth_shop.html", mode="login", last_username="")


@app.route("/shop/register", methods=["GET", "POST"])
def shop_register():
    if session.get("user_id") and session.get("role") == "shopkeeper":
        return redirect(url_for("shop_dashboard"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if len(full_name) < 2 or len(full_name) > 120:
            flash("Please enter a valid shop or owner name (2–120 characters).", "error")
            return render_template("auth_shop.html", mode="register", last_name=full_name, last_username=username)
        if len(username) < 3 or len(username) > 80 or " " in username:
            flash("Username must be 3–80 characters with no spaces.", "error")
            return render_template("auth_shop.html", mode="register", last_name=full_name, last_username=username)
        if len(password) < 6:
            flash("Password must be at least 6 characters long.", "error")
            return render_template("auth_shop.html", mode="register", last_name=full_name, last_username=username)
        if password != confirm:
            flash("Passwords do not match.", "error")
            return render_template("auth_shop.html", mode="register", last_name=full_name, last_username=username)

        db = get_db()
        cur = db.cursor()
        try:
            cur.execute("SELECT id FROM users WHERE username = %s AND role = 'shopkeeper'", (username,))
            if cur.fetchone():
                flash("That shopkeeper username is already taken.", "error")
                return render_template("auth_shop.html", mode="register", last_name=full_name, last_username=username)

            pw_hash = generate_password_hash(password)
            cur.execute(
                "INSERT INTO users (username, full_name, password_hash, role) VALUES (%s, %s, %s, 'shopkeeper')",
                (username, full_name, pw_hash),
            )
            new_id = cur.lastrowid
            db.commit()
        finally:
            cur.close()
            db.close()

        _login_user((new_id, username, full_name), "shopkeeper", True)
        flash("Shop account created! Start adding your products below.", "success")
        return redirect(url_for("shop_dashboard"))

    return render_template("auth_shop.html", mode="register", last_name="", last_username="")


# ---------------------------------------------------------------------------
# Student Authentication
# ---------------------------------------------------------------------------
@app.route("/student/login", methods=["GET", "POST"])
def student_login():
    if session.get("user_id") and session.get("role") == "student":
        return redirect(url_for("student_dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        remember = request.form.get("remember") == "on"

        if not username or not password:
            flash("Please enter both your username and password.", "error")
            return render_template("auth_student.html", mode="login", last_username=username)

        db = get_db()
        cur = db.cursor()
        try:
            cur.execute(
                "SELECT id, username, full_name, password_hash FROM users WHERE username = %s AND role = 'student'",
                (username,),
            )
            user = cur.fetchone()
        finally:
            cur.close()
            db.close()

        if not user or not check_password_hash(user[3], password):
            flash("Invalid student username or password.", "error")
            return render_template("auth_student.html", mode="login", last_username=username)

        _login_user(user, "student", remember)
        flash(f"Welcome back, {user[2]}!", "success")
        return redirect(url_for("student_dashboard"))

    return render_template("auth_student.html", mode="login", last_username="")


@app.route("/student/register", methods=["GET", "POST"])
def student_register():
    if session.get("user_id") and session.get("role") == "student":
        return redirect(url_for("student_dashboard"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if len(full_name) < 2 or len(full_name) > 120:
            flash("Please enter your full name (2–120 characters).", "error")
            return render_template("auth_student.html", mode="register", last_name=full_name, last_username=username)
        if len(username) < 3 or len(username) > 80 or " " in username:
            flash("Username must be 3–80 characters with no spaces.", "error")
            return render_template("auth_student.html", mode="register", last_name=full_name, last_username=username)
        if len(password) < 6:
            flash("Password must be at least 6 characters long.", "error")
            return render_template("auth_student.html", mode="register", last_name=full_name, last_username=username)
        if password != confirm:
            flash("Passwords do not match.", "error")
            return render_template("auth_student.html", mode="register", last_name=full_name, last_username=username)

        db = get_db()
        cur = db.cursor()
        try:
            cur.execute("SELECT id FROM users WHERE username = %s AND role = 'student'", (username,))
            if cur.fetchone():
                flash("That student username is already taken.", "error")
                return render_template("auth_student.html", mode="register", last_name=full_name, last_username=username)

            pw_hash = generate_password_hash(password)
            cur.execute(
                "INSERT INTO users (username, full_name, password_hash, role) VALUES (%s, %s, %s, 'student')",
                (username, full_name, pw_hash),
            )
            new_id = cur.lastrowid
            db.commit()
        finally:
            cur.close()
            db.close()

        _login_user((new_id, username, full_name), "student", True)
        flash("Student account created! Your expenses are completely private.", "success")
        return redirect(url_for("student_dashboard"))

    return render_template("auth_student.html", mode="register", last_name="", last_username="")


# ---------------------------------------------------------------------------
# Shopkeeper Dashboard & Inventory CRUD
# ---------------------------------------------------------------------------
@app.route("/shop/dashboard")
@role_required("shopkeeper")
def shop_dashboard():
    user_id = session["user_id"]
    query = request.args.get("q", "").strip()
    stock_filter = request.args.get("filter", "all").strip()

    db = get_db()
    cur = db.cursor()
    try:
        # Summary stats always reflect the full shop inventory for this user
        cur.execute(
            "SELECT id, name, quantity, price, low_stock_threshold, updated_at FROM items "
            "WHERE user_id = %s ORDER BY name ASC",
            (user_id,),
        )
        all_rows = cur.fetchall()

        total_products = len(all_rows)
        total_units = 0
        stock_value = Decimal("0.00")
        low_stock_items = []
        filtered_stock = []

        for item_id, name, qty, price, threshold, updated_at in all_rows:
            qty = int(qty or 0)
            price = Decimal(str(price or 0))
            threshold = int(threshold or LOW_STOCK_THRESHOLD)
            total = qty * price
            is_low = qty < threshold

            total_units += qty
            stock_value += total

            item_dict = {
                "id": item_id,
                "name": name,
                "qty": qty,
                "price": price,
                "total": total,
                "threshold": threshold,
                "low": is_low,
                "out": qty == 0,
                "updated_at": updated_at,
            }
            if is_low:
                low_stock_items.append(item_dict)

            if query and query.lower() not in (name or "").lower():
                continue
            if stock_filter == "low" and not is_low:
                continue
            if stock_filter == "in_stock" and is_low:
                continue
            filtered_stock.append(item_dict)

        cur.execute(
            """
            SELECT item_name, action, quantity_change, new_quantity, unit_price, note, created_at
            FROM stock_history
            WHERE user_id = %s
            ORDER BY created_at DESC, id DESC
            LIMIT 6
            """,
            (user_id,),
        )
        recent_history = [
            {
                "item_name": r[0],
                "action": r[1],
                "qty_change": r[2],
                "new_qty": r[3],
                "unit_price": r[4],
                "note": r[5],
                "created_at": r[6],
            }
            for r in cur.fetchall()
        ]
    finally:
        cur.close()
        db.close()

    return render_template(
        "shop_dashboard.html",
        stock=filtered_stock,
        low_stock_items=low_stock_items,
        recent_history=recent_history,
        total_products=total_products,
        total_units=total_units,
        stock_value=stock_value,
        low_stock_count=len(low_stock_items),
        query=query,
        stock_filter=stock_filter,
        today=date.today().strftime("%A, %d %B %Y"),
    )


@app.route("/shop/add", methods=["POST"])
@app.route("/add", methods=["POST"])
@role_required("shopkeeper")
def shop_add():
    user_id = session["user_id"]
    name = request.form.get("name", "").strip()
    qty = _parse_int(request.form.get("quantity"), min_val=0)
    price = _parse_decimal(request.form.get("price"), min_val=Decimal("0"))
    threshold = _parse_int(request.form.get("threshold", str(LOW_STOCK_THRESHOLD)), default=LOW_STOCK_THRESHOLD, min_val=1)

    if not name or len(name) > 100 or qty is None or price is None:
        flash("Please provide a valid product name, quantity (0+), and price (0+).", "error")
        return redirect(url_for("shop_dashboard"))

    db = get_db()
    cur = db.cursor()
    try:
        cur.execute(
            "INSERT INTO items (user_id, name, quantity, price, low_stock_threshold) VALUES (%s, %s, %s, %s, %s)",
            (user_id, name, qty, price, threshold),
        )
        new_item_id = cur.lastrowid
        cur.execute(
            """
            INSERT INTO stock_history
                (user_id, item_id, item_name, action, quantity_change, new_quantity, unit_price, note)
            VALUES (%s, %s, %s, 'added', %s, %s, %s, 'New product added')
            """,
            (user_id, new_item_id, name, qty, qty, price),
        )
        db.commit()
    finally:
        cur.close()
        db.close()

    flash(f'Added "{name}" ({qty} units) to inventory.', "success")
    return redirect(url_for("shop_dashboard"))


@app.route("/shop/update/<int:item_id>", methods=["POST"])
@role_required("shopkeeper")
def shop_update(item_id: int):
    user_id = session["user_id"]
    name = request.form.get("name", "").strip()
    qty = _parse_int(request.form.get("quantity"), min_val=0)
    price = _parse_decimal(request.form.get("price"), min_val=Decimal("0"))
    threshold = _parse_int(request.form.get("threshold", str(LOW_STOCK_THRESHOLD)), default=LOW_STOCK_THRESHOLD, min_val=1)
    note = request.form.get("note", "").strip()[:255] or "Product details updated"

    if not name or len(name) > 100 or qty is None or price is None:
        flash("Invalid product details. Please check name, quantity, and price.", "error")
        return redirect(url_for("shop_dashboard"))

    db = get_db()
    cur = db.cursor()
    try:
        cur.execute("SELECT quantity FROM items WHERE id = %s AND user_id = %s", (item_id, user_id))
        row = cur.fetchone()
        if not row:
            flash("Product not found.", "error")
            return redirect(url_for("shop_dashboard"))

        old_qty = int(row[0] or 0)
        diff = qty - old_qty
        cur.execute(
            """
            UPDATE items
            SET name = %s, quantity = %s, price = %s, low_stock_threshold = %s
            WHERE id = %s AND user_id = %s
            """,
            (name, qty, price, threshold, item_id, user_id),
        )
        cur.execute(
            """
            INSERT INTO stock_history
                (user_id, item_id, item_name, action, quantity_change, new_quantity, unit_price, note)
            VALUES (%s, %s, %s, 'updated', %s, %s, %s, %s)
            """,
            (user_id, item_id, name, diff, qty, price, note),
        )
        db.commit()
    finally:
        cur.close()
        db.close()

    flash(f'Updated "{name}".', "success")
    return redirect(url_for("shop_dashboard"))


@app.route("/shop/adjust/<int:item_id>", methods=["POST"])
@role_required("shopkeeper")
def shop_adjust(item_id: int):
    user_id = session["user_id"]
    delta = _parse_int(request.form.get("delta"))
    if delta is None or delta == 0:
        return redirect(url_for("shop_dashboard"))

    db = get_db()
    cur = db.cursor()
    try:
        cur.execute(
            "SELECT name, quantity, price FROM items WHERE id = %s AND user_id = %s",
            (item_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            flash("Product not found.", "error")
            return redirect(url_for("shop_dashboard"))

        name, old_qty, price = row
        old_qty = int(old_qty or 0)
        new_qty = max(0, old_qty + delta)
        actual_change = new_qty - old_qty
        if actual_change == 0:
            return redirect(url_for("shop_dashboard"))

        action = "restocked" if actual_change > 0 else "sold"
        note = "Quick restock" if actual_change > 0 else "Quick stock deduction"
        cur.execute("UPDATE items SET quantity = %s WHERE id = %s AND user_id = %s", (new_qty, item_id, user_id))
        cur.execute(
            """
            INSERT INTO stock_history
                (user_id, item_id, item_name, action, quantity_change, new_quantity, unit_price, note)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (user_id, item_id, name, action, actual_change, new_qty, price, note),
        )
        db.commit()
    finally:
        cur.close()
        db.close()

    flash(f'"{name}" stock updated to {new_qty}.', "success")
    return redirect(url_for("shop_dashboard"))


@app.route("/shop/delete/<int:item_id>", methods=["POST"])
@role_required("shopkeeper")
def shop_delete(item_id: int):
    user_id = session["user_id"]
    db = get_db()
    cur = db.cursor()
    try:
        cur.execute("SELECT name, quantity, price FROM items WHERE id = %s AND user_id = %s", (item_id, user_id))
        row = cur.fetchone()
        if not row:
            flash("Product not found.", "error")
            return redirect(url_for("shop_dashboard"))

        name, old_qty, price = row
        cur.execute("DELETE FROM items WHERE id = %s AND user_id = %s", (item_id, user_id))
        cur.execute(
            """
            INSERT INTO stock_history
                (user_id, item_id, item_name, action, quantity_change, new_quantity, unit_price, note)
            VALUES (%s, NULL, %s, 'deleted', %s, 0, %s, 'Removed from inventory')
            """,
            (user_id, name, -int(old_qty or 0), price),
        )
        db.commit()
    finally:
        cur.close()
        db.close()

    flash(f'Removed "{name}" from inventory.', "info")
    return redirect(url_for("shop_dashboard"))


@app.route("/shop/history")
@role_required("shopkeeper")
def shop_history():
    user_id = session["user_id"]
    query = request.args.get("q", "").strip()
    action_filter = request.args.get("action", "all").strip()

    sql = """
        SELECT item_name, action, quantity_change, new_quantity, unit_price, note, created_at
        FROM stock_history
        WHERE user_id = %s
    """
    params: list = [user_id]
    if query:
        sql += " AND (item_name LIKE %s OR note LIKE %s)"
        like = f"%{query}%"
        params.extend([like, like])
    if action_filter != "all":
        sql += " AND action = %s"
        params.append(action_filter)
    sql += " ORDER BY created_at DESC, id DESC LIMIT 200"

    db = get_db()
    cur = db.cursor()
    try:
        cur.execute(sql, tuple(params))
        history = [
            {
                "item_name": r[0],
                "action": r[1],
                "qty_change": r[2],
                "new_qty": r[3],
                "unit_price": r[4],
                "note": r[5],
                "created_at": r[6],
            }
            for r in cur.fetchall()
        ]
    finally:
        cur.close()
        db.close()

    return render_template(
        "shop_history.html",
        history=history,
        query=query,
        action_filter=action_filter,
    )


# ---------------------------------------------------------------------------
# Student Expense Dashboard & Records
# ---------------------------------------------------------------------------
@app.route("/student/dashboard")
@role_required("student")
def student_dashboard():
    user_id = session["user_id"]
    today = date.today()
    month_start = today.replace(day=1)
    week_start = today - timedelta(days=6)

    query = request.args.get("q", "").strip()
    category_filter = request.args.get("category", "all").strip()
    range_filter = request.args.get("range", "today").strip()

    db = get_db()
    cur = db.cursor()
    try:
        # 1. Summary stats for this student only
        cur.execute(
            "SELECT COALESCE(SUM(quantity * unit_price), 0), COUNT(*) FROM purchases "
            "WHERE user_id = %s AND bought_on = %s",
            (user_id, today),
        )
        today_total, today_count = cur.fetchone()
        today_total = Decimal(str(today_total or 0))

        cur.execute(
            "SELECT COALESCE(SUM(quantity * unit_price), 0), COUNT(DISTINCT bought_on) FROM purchases "
            "WHERE user_id = %s AND bought_on >= %s",
            (user_id, month_start),
        )
        month_total, active_days = cur.fetchone()
        month_total = Decimal(str(month_total or 0))
        daily_avg = (month_total / active_days).quantize(Decimal("0.01")) if active_days else Decimal("0.00")

        cur.execute(
            "SELECT COALESCE(SUM(quantity * unit_price), 0), COUNT(*) FROM purchases WHERE user_id = %s",
            (user_id,),
        )
        all_time_total, total_entries = cur.fetchone()
        all_time_total = Decimal(str(all_time_total or 0))

        # 2. Filtered purchase list
        sql = """
            SELECT id, item, quantity, unit_price, category, bought_on
            FROM purchases
            WHERE user_id = %s
        """
        params: list = [user_id]
        if range_filter == "today":
            sql += " AND bought_on = %s"
            params.append(today)
        elif range_filter == "week":
            sql += " AND bought_on >= %s"
            params.append(week_start)
        elif range_filter == "month":
            sql += " AND bought_on >= %s"
            params.append(month_start)

        if query:
            sql += " AND item LIKE %s"
            params.append(f"%{query}%")
        if category_filter != "all":
            sql += " AND category = %s"
            params.append(category_filter)
        sql += " ORDER BY bought_on DESC, id DESC"

        cur.execute(sql, tuple(params))
        purchases = []
        filtered_total = Decimal("0.00")
        for pid, item, qty, unit, cat, bought_on in cur.fetchall():
            qty = int(qty or 0)
            unit = Decimal(str(unit or 0))
            total = qty * unit
            filtered_total += total
            purchases.append(
                {
                    "id": pid,
                    "item": item,
                    "qty": qty,
                    "price": unit,
                    "total": total,
                    "category": cat or "General",
                    "bought_on": bought_on,
                }
            )

        # 3. Chart data: last 7 days spending trend
        cur.execute(
            """
            SELECT bought_on, SUM(quantity * unit_price)
            FROM purchases
            WHERE user_id = %s AND bought_on >= %s
            GROUP BY bought_on
            ORDER BY bought_on ASC
            """,
            (user_id, week_start),
        )
        day_map = {r[0]: float(r[1] or 0) for r in cur.fetchall()}
        chart_days = []
        chart_day_totals = []
        for i in range(6, -1, -1):
            d = today - timedelta(days=i)
            chart_days.append(d.strftime("%d %b"))
            chart_day_totals.append(round(day_map.get(d, 0.0), 2))

        # 4. Chart data: category breakdown (current month)
        cur.execute(
            """
            SELECT category, SUM(quantity * unit_price)
            FROM purchases
            WHERE user_id = %s AND bought_on >= %s
            GROUP BY category
            ORDER BY SUM(quantity * unit_price) DESC
            """,
            (user_id, month_start),
        )
        cat_rows = cur.fetchall()
        chart_categories = [r[0] or "General" for r in cat_rows]
        chart_cat_totals = [round(float(r[1] or 0), 2) for r in cat_rows]
    finally:
        cur.close()
        db.close()

    return render_template(
        "student_dashboard.html",
        purchases=purchases,
        filtered_total=filtered_total,
        today=today.strftime("%A, %d %B %Y"),
        today_total=today_total,
        today_count=today_count,
        month_total=month_total,
        daily_avg=daily_avg,
        all_time_total=all_time_total,
        total_entries=total_entries,
        query=query,
        category_filter=category_filter,
        range_filter=range_filter,
        chart_days=chart_days,
        chart_day_totals=chart_day_totals,
        chart_categories=chart_categories,
        chart_cat_totals=chart_cat_totals,
    )


@app.route("/student/add", methods=["POST"])
@app.route("/buy", methods=["POST"])
@role_required("student")
def student_add():
    user_id = session["user_id"]
    item = request.form.get("item", "").strip()
    qty = _parse_int(request.form.get("quantity"), min_val=1)
    price = _parse_decimal(request.form.get("price"), min_val=Decimal("0"))
    category = request.form.get("category", "General").strip() or "General"
    if category not in EXPENSE_CATEGORIES:
        category = "General"

    bought_on_raw = request.form.get("bought_on", "").strip()
    try:
        bought_on = datetime.strptime(bought_on_raw, "%Y-%m-%d").date() if bought_on_raw else date.today()
    except ValueError:
        bought_on = date.today()

    if not item or len(item) > 100 or qty is None or price is None:
        flash("Please enter a valid item name, quantity (1+), and price (0+).", "error")
        return redirect(url_for("student_dashboard"))

    db = get_db()
    cur = db.cursor()
    try:
        cur.execute(
            """
            INSERT INTO purchases (user_id, item, quantity, unit_price, category, bought_on)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (user_id, item, qty, price, category, bought_on),
        )
        db.commit()
    finally:
        cur.close()
        db.close()

    flash(f'Recorded "{item}" (₹{qty * price:.2f}).', "success")
    return redirect(url_for("student_dashboard"))


@app.route("/student/edit/<int:purchase_id>", methods=["POST"])
@role_required("student")
def student_edit(purchase_id: int):
    user_id = session["user_id"]
    item = request.form.get("item", "").strip()
    qty = _parse_int(request.form.get("quantity"), min_val=1)
    price = _parse_decimal(request.form.get("price"), min_val=Decimal("0"))
    category = request.form.get("category", "General").strip() or "General"
    if category not in EXPENSE_CATEGORIES:
        category = "General"
    bought_on_raw = request.form.get("bought_on", "").strip()
    try:
        bought_on = datetime.strptime(bought_on_raw, "%Y-%m-%d").date() if bought_on_raw else date.today()
    except ValueError:
        bought_on = date.today()

    if not item or len(item) > 100 or qty is None or price is None:
        flash("Invalid expense details.", "error")
        return redirect(url_for("student_dashboard"))

    db = get_db()
    cur = db.cursor()
    try:
        cur.execute(
            """
            UPDATE purchases
            SET item = %s, quantity = %s, unit_price = %s, category = %s, bought_on = %s
            WHERE id = %s AND user_id = %s
            """,
            (item, qty, price, category, bought_on, purchase_id, user_id),
        )
        if cur.rowcount == 0:
            flash("Expense record not found.", "error")
        else:
            db.commit()
            flash(f'Updated "{item}".', "success")
    finally:
        cur.close()
        db.close()

    return redirect(url_for("student_dashboard"))


@app.route("/student/delete/<int:purchase_id>", methods=["POST"])
@role_required("student")
def student_delete(purchase_id: int):
    user_id = session["user_id"]
    db = get_db()
    cur = db.cursor()
    try:
        cur.execute("DELETE FROM purchases WHERE id = %s AND user_id = %s", (purchase_id, user_id))
        if cur.rowcount == 0:
            flash("Expense record not found.", "error")
        else:
            db.commit()
            flash("Expense deleted.", "info")
    finally:
        cur.close()
        db.close()

    return redirect(url_for("student_dashboard"))


@app.route("/student/records")
@app.route("/records")
@role_required("student")
def student_records():
    user_id = session["user_id"]
    db = get_db()
    cur = db.cursor()
    try:
        cur.execute(
            """
            SELECT bought_on, COUNT(*), SUM(quantity * unit_price)
            FROM purchases
            WHERE user_id = %s
            GROUP BY bought_on
            ORDER BY bought_on DESC
            """,
            (user_id,),
        )
        daily_rows = cur.fetchall()

        days = []
        monthly_map: dict[str, dict] = defaultdict(lambda: {"total": Decimal("0.00"), "count": 0, "days": 0})
        grand_total = Decimal("0.00")

        for d, count, total in daily_rows:
            total = Decimal(str(total or 0))
            grand_total += total
            days.append(
                {
                    "date_iso": d.isoformat(),
                    "day": d.strftime("%A, %d %B %Y"),
                    "count": count,
                    "total": total,
                    "is_today": d == date.today(),
                }
            )
            month_label = d.strftime("%B %Y")
            monthly_map[month_label]["total"] += total
            monthly_map[month_label]["count"] += int(count)
            monthly_map[month_label]["days"] += 1

        monthly_summary = [
            {"month": m, "total": v["total"], "count": v["count"], "days": v["days"]}
            for m, v in monthly_map.items()
        ]
    finally:
        cur.close()
        db.close()

    return render_template(
        "student_records.html",
        days=days,
        monthly_summary=monthly_summary,
        grand_total=grand_total,
    )


# Ensure schema is migrated cleanly whenever the app loads
try:
    init_db()
except Exception as exc:  # pragma: no cover
    print(f"[SmartTrack DB Init Warning] {exc}")


if __name__ == "__main__":
    app.run(debug=True)
