import csv
import os
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime

import mysql.connector
import posix_ipc
from flask import Flask, redirect, render_template_string, request, url_for, flash


# ==================================================
# CONFIGURATION
# ==================================================

app = Flask(__name__)
app.secret_key = os.environ.get(
    "CANTEEN_SECRET_KEY",
    "local-canteen-demo-secret"
)

DB_CONFIG = {
    "host": "localhost",
    "user": "canteen",
    "password": "canteen_pw",
    "database": "canteen_db",
}

PROJECT_DIR = os.path.expanduser("~/canteen_project")
OS_HELPER_DIR = os.path.join(PROJECT_DIR, "os_helper")
MANAGER_PATH = os.path.join(OS_HELPER_DIR, "manager")

# One named semaphore shared by app instances on this Linux system.
SEMAPHORE_NAME = "/canteen_order_lock"


# ==================================================
# NAMED SEMAPHORE
# ==================================================

@contextmanager
def order_lock():
    semaphore = posix_ipc.Semaphore(
        SEMAPHORE_NAME,
        flags=posix_ipc.O_CREAT,
        initial_value=1,
    )

    try:
        semaphore.acquire()
        try:
            yield
        finally:
            semaphore.release()
    finally:
        semaphore.close()


# ==================================================
# DATABASE HELPERS
# ==================================================

def get_db():
    return mysql.connector.connect(**DB_CONFIG)


def rollback_quietly(connection):
    try:
        connection.rollback()
    except Exception:
        pass


# ==================================================
# HTML LAYOUT
# ==================================================

BASE_HTML = """
<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>Campus Canteen Preorders</title>
    <style>
        body {
            font-family: Arial, sans-serif;
            max-width: 1100px;
            margin: 30px auto;
            padding: 0 18px;
            color: #222;
        }
        nav a { margin-right: 18px; }
        table {
            border-collapse: collapse;
            width: 100%;
            margin: 16px 0;
        }
        th, td {
            border: 1px solid #ccc;
            padding: 8px;
            text-align: left;
        }
        th { background: #f1f1f1; }
        input, select, button {
            padding: 7px;
            margin: 4px 0;
        }
        .message {
            padding: 10px;
            background: #f2f2f2;
            margin: 12px 0;
        }
        .error { background: #ffe3e3; }
        .success { background: #e4ffe8; }
    </style>
</head>
<body>
    <h1>Campus Canteen Preorders</h1>
    <div style="padding:12px;background:#f1f5f9;border-left:4px solid #334155;margin-bottom:18px;">
      <strong>Project by: FAIZAN MAHMOOD</strong> — Roll No. 26I-8852
    </div>
    <nav>
        <a href="{{ url_for('home') }}">Student Ordering</a>
        <a href="{{ url_for('staff') }}">Staff Dashboard</a>
    </nav>

    {% with messages = get_flashed_messages(with_categories=true) %}
      {% for category, message in messages %}
        <div class="message {{ category }}">{{ message }}</div>
      {% endfor %}
    {% endwith %}

    {{ body|safe }}
</body>
</html>
"""


def render_page(body, **context):
    rendered_body = render_template_string(body, **context)
    return render_template_string(BASE_HTML, body=rendered_body)


# ==================================================
# STUDENT ORDERING
# ==================================================

@app.route("/", methods=["GET", "POST"])
def home():

    if request.method == "POST":

        student_id = request.form.get("student_id", "").strip()
        slot_text = request.form.get("slot_id", "").strip()

        try:
            slot_id = int(slot_text)
        except ValueError:
            flash("Please select a valid pickup slot.", "error")
            return redirect(url_for("home"))

        # Input names are quantity_<item_id>_slot_<slot_id>.
        # Only quantities for the selected pickup slot are used.
        requested_items = {}

        for key, value in request.form.items():

            if not key.startswith("quantity_"):
                continue

            try:
                parts = key.split("_")

                if len(parts) != 4 or parts[0] != "quantity" or parts[2] != "slot":
                    raise ValueError

                item_id = int(parts[1])
                input_slot_id = int(parts[3])
                quantity = int(value or 0)

            except ValueError:
                flash("Invalid item quantity field.", "error")
                return redirect(url_for("home"))

            if quantity < 0:
                flash("Quantity cannot be negative.", "error")
                return redirect(url_for("home"))

            if input_slot_id == slot_id and quantity > 0:
                requested_items[item_id] = quantity

        if not student_id:
            flash("Please select a student.", "error")
            return redirect(url_for("home"))

        if not requested_items:
            flash("Choose at least one item for the selected slot.", "error")
            return redirect(url_for("home"))

        connection = None
        cursor = None

        try:
            # Acquire semaphore before starting the transaction.
            with order_lock():

                connection = get_db()
                connection.start_transaction()
                cursor = connection.cursor()

                cursor.execute(
                    "SELECT student_id FROM Students WHERE student_id = %s",
                    (student_id,),
                )
                if cursor.fetchone() is None:
                    raise ValueError("Student was not found.")

                cursor.execute(
                    "SELECT slot_id FROM PickupSlots WHERE slot_id = %s",
                    (slot_id,),
                )
                if cursor.fetchone() is None:
                    raise ValueError("Pickup slot was not found.")

                # Validate stock for every requested item first.
                item_details = []

                for item_id, quantity in requested_items.items():

                    cursor.execute(
                        """
                        SELECT m.item_id, m.item_name, m.current_price,
                               ss.available_quantity
                        FROM MenuItems AS m
                        JOIN SlotStock AS ss
                          ON ss.item_id = m.item_id
                        WHERE m.item_id = %s
                          AND ss.slot_id = %s
                        FOR UPDATE
                        """,
                        (item_id, slot_id),
                    )

                    row = cursor.fetchone()

                    if row is None:
                        raise ValueError(
                            f"Item {item_id} is not available in this slot."
                        )

                    available = int(row[3])

                    if quantity > available:
                        raise ValueError(
                            f"Not enough stock for {row[1]}. "
                            f"Available: {available}; requested: {quantity}."
                        )

                    item_details.append(
                        (item_id, quantity, row[2], row[1])
                    )

                # Allocate the next ID while holding the named semaphore.
                cursor.execute(
                    "SELECT COALESCE(MAX(order_id), 0) + 1 FROM Orders"
                )
                order_id = int(cursor.fetchone()[0])

                cursor.execute(
                    """
                    INSERT INTO Orders
                        (order_id, student_id, slot_id, placed_at, status)
                    VALUES (%s, %s, %s, %s, 'confirmed')
                    """,
                    (order_id, student_id, slot_id, datetime.now()),
                )

                # Reserve stock and insert order lines.
                for line_no, (item_id, quantity, price, item_name) in enumerate(
                    item_details, start=1
                ):

                    cursor.execute(
                        """
                        UPDATE SlotStock
                        SET available_quantity = available_quantity - %s
                        WHERE slot_id = %s
                          AND item_id = %s
                          AND available_quantity >= %s
                        """,
                        (quantity, slot_id, item_id, quantity),
                    )

                    if cursor.rowcount != 1:
                        raise ValueError(
                            f"Stock changed while reserving {item_name}. "
                            "Please try again."
                        )

                    cursor.execute(
                        """
                        INSERT INTO OrderItems
                            (order_id, line_no, item_id, quantity, unit_price)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (order_id, line_no, item_id, quantity, price),
                    )

                # Order and all stock changes succeed together.
                connection.commit()

            flash(f"Order #{order_id} placed successfully.", "success")
            return redirect(url_for("home"))

        except Exception as error:
            if connection:
                rollback_quietly(connection)
            flash(str(error), "error")
            return redirect(url_for("home"))

        finally:
            if cursor:
                cursor.close()
            if connection:
                connection.close()

    # GET: show students, pickup slots, menu, and stock.
    connection = get_db()
    cursor = connection.cursor(dictionary=True)

    cursor.execute(
        """
        SELECT student_id, student_name, roll_number
        FROM Students
        ORDER BY student_name
        """
    )
    students = cursor.fetchall()

    cursor.execute(
        """
        SELECT slot_id, service_date, start_time, end_time
        FROM PickupSlots
        ORDER BY service_date, start_time
        """
    )
    slots = cursor.fetchall()

    cursor.execute(
        """
        SELECT m.item_id, m.item_name, c.category_name,
               m.current_price, ss.slot_id, ss.available_quantity
        FROM MenuItems AS m
        JOIN Categories AS c
          ON c.category_id = m.category_id
        JOIN SlotStock AS ss
          ON ss.item_id = m.item_id
        ORDER BY ss.slot_id, c.category_name, m.item_name
        """
    )
    stock_rows = cursor.fetchall()

    cursor.close()
    connection.close()

    body = """
    <h2>Place an Order</h2>

    <form method="post">
        <label>Student:</label><br>
        <select name="student_id" required>
            <option value="">Choose student</option>
            {% for student in students %}
              <option value="{{ student.student_id }}">
                {{ student.student_name }} ({{ student.roll_number }})
              </option>
            {% endfor %}
        </select>

        <br><label>Pickup slot:</label><br>
        <select name="slot_id" required>
            <option value="">Choose pickup slot</option>
            {% for slot in slots %}
              <option value="{{ slot.slot_id }}">
                Slot {{ slot.slot_id }} — {{ slot.service_date }}
                {{ slot.start_time }} to {{ slot.end_time }}
              </option>
            {% endfor %}
        </select>

        <h3>Menu and available stock</h3>
        <p>Enter quantities only in rows matching your selected pickup slot.</p>

        <table>
          <tr>
            <th>Item</th>
            <th>Category</th>
            <th>Price</th>
            <th>Slot</th>
            <th>Available</th>
            <th>Quantity</th>
          </tr>

          {% for item in stock_rows %}
          <tr>
            <td>{{ item.item_name }}</td>
            <td>{{ item.category_name }}</td>
            <td>{{ "%.2f"|format(item.current_price) }}</td>
            <td>{{ item.slot_id }}</td>
            <td>{{ item.available_quantity }}</td>
            <td>
              <input
                type="number"
                min="0"
                max="{{ item.available_quantity }}"
                name="quantity_{{ item.item_id }}_slot_{{ item.slot_id }}"
                value="0">
            </td>
          </tr>
          {% endfor %}
        </table>

        <button type="submit">Place Order</button>
    </form>

    <hr>
    <h2>View or Cancel My Orders</h2>
    <p>Select your student record to view your orders. Only confirmed orders can be cancelled.</p>
    <form method="post" action="{{ url_for('student_orders') }}">
      <select name="student_id" required>
        <option value="">Choose student</option>
        {% for student in students %}
          <option value="{{ student.student_id }}">{{ student.student_name }} ({{ student.roll_number }})</option>
        {% endfor %}
      </select>
      <button type="submit">Show My Orders</button>
    </form>
    """

    return render_page(
        body,
        students=students,
        slots=slots,
        stock_rows=stock_rows,
    )


# ==================================================
# STUDENT ORDER HISTORY AND CANCELLATION
# ==================================================

@app.route("/student/orders", methods=["POST"])
def student_orders():
    student_id = request.form.get("student_id", "").strip()
    if not student_id:
        flash("Please select a student.", "error")
        return redirect(url_for("home"))

    connection = get_db()
    cursor = connection.cursor(dictionary=True)
    cursor.execute("SELECT student_id, student_name, roll_number FROM Students WHERE student_id = %s", (student_id,))
    student = cursor.fetchone()
    if student is None:
        cursor.close()
        connection.close()
        flash("Student was not found.", "error")
        return redirect(url_for("home"))

    cursor.execute("""
        SELECT o.order_id, o.slot_id, o.placed_at, o.status,
               COALESCE(SUM(oi.quantity * oi.unit_price), 0) AS order_total,
               COALESCE(SUM(oi.quantity), 0) AS portions
        FROM Orders o LEFT JOIN OrderItems oi ON oi.order_id = o.order_id
        WHERE o.student_id = %s
        GROUP BY o.order_id, o.slot_id, o.placed_at, o.status
        ORDER BY o.placed_at DESC, o.order_id DESC
    """, (student_id,))
    orders = cursor.fetchall()
    cursor.close()
    connection.close()

    body = """
      <h2>Orders for {{ student.student_name }} ({{ student.roll_number }})</h2>
      <p><a href="{{ url_for('home') }}">Back to ordering</a></p>
      <table><tr><th>Order</th><th>Pickup slot</th><th>Placed</th><th>Portions</th><th>Total</th><th>Status</th><th>Action</th></tr>
      {% for order in orders %}<tr>
        <td>{{ order.order_id }}</td><td>{{ order.slot_id }}</td><td>{{ order.placed_at }}</td>
        <td>{{ order.portions }}</td><td>{{ '%.2f'|format(order.order_total) }}</td><td>{{ order.status }}</td><td>
        {% if order.status == 'confirmed' %}
          <form method="post" action="{{ url_for('student_cancel_order', order_id=order.order_id) }}">
            <input type="hidden" name="student_id" value="{{ student.student_id }}">
            <button type="submit">Cancel order</button>
          </form>
        {% else %}—{% endif %}</td></tr>{% endfor %}
      </table>
    """
    return render_page(body, student=student, orders=orders)


@app.route("/student/cancel/<int:order_id>", methods=["POST"])
def student_cancel_order(order_id):
    student_id = request.form.get("student_id", "").strip()
    connection = None
    cursor = None
    try:
        with order_lock():
            connection = get_db()
            connection.start_transaction()
            cursor = connection.cursor()
            cursor.execute("SELECT student_id, status, slot_id FROM Orders WHERE order_id = %s FOR UPDATE", (order_id,))
            order = cursor.fetchone()
            if order is None or str(order[0]) != student_id:
                raise ValueError("Order not found for this student.")
            if order[1] != "confirmed":
                raise ValueError("Only confirmed orders can be cancelled.")
            cursor.execute("SELECT item_id, quantity FROM OrderItems WHERE order_id = %s", (order_id,))
            for item_id, quantity in cursor.fetchall():
                cursor.execute("UPDATE SlotStock SET available_quantity = available_quantity + %s WHERE slot_id = %s AND item_id = %s", (quantity, order[2], item_id))
                if cursor.rowcount != 1:
                    raise ValueError("Could not restore stock for an order item.")
            cursor.execute("UPDATE Orders SET status = 'cancelled' WHERE order_id = %s AND status = 'confirmed'", (order_id,))
            if cursor.rowcount != 1:
                raise ValueError("Order status changed; cancellation stopped.")
            connection.commit()
        flash(f"Order #{order_id} cancelled; stock restored.", "success")
    except Exception as error:
        if connection:
            rollback_quietly(connection)
        flash(str(error), "error")
    finally:
        if cursor: cursor.close()
        if connection: connection.close()
    return redirect(url_for("home"))


# ==================================================
# STAFF DASHBOARD
# ==================================================

@app.route("/staff")
def staff():

    connection = get_db()
    cursor = connection.cursor(dictionary=True)

    cursor.execute("SELECT status, COUNT(*) AS order_count FROM Orders GROUP BY status")
    status_counts = {row["status"]: row["order_count"] for row in cursor.fetchall()}
    cursor.execute("SELECT COALESCE(SUM(oi.quantity * oi.unit_price), 0) AS total FROM OrderItems oi JOIN Orders o ON o.order_id = oi.order_id WHERE o.status <> 'cancelled'")
    order_total = cursor.fetchone()["total"] or 0

    cursor.execute(
        """
        SELECT o.order_id, o.student_id, s.student_name,
               o.slot_id, o.placed_at, o.status,
               COALESCE(SUM(oi.quantity), 0) AS portions
        FROM Orders AS o
        JOIN Students AS s
          ON s.student_id = o.student_id
        LEFT JOIN OrderItems AS oi
          ON oi.order_id = o.order_id
        GROUP BY o.order_id, o.student_id, s.student_name,
                 o.slot_id, o.placed_at, o.status
        ORDER BY o.placed_at DESC, o.order_id DESC
        """
    )
    orders = cursor.fetchall()

    cursor.close()
    connection.close()

    body = """
    <h2>Staff Dashboard</h2>
    <p><strong>Order counts:</strong> Confirmed {{ status_counts.get('confirmed', 0) }} | Preparing {{ status_counts.get('preparing', 0) }} | Ready {{ status_counts.get('ready', 0) }} | Collected {{ status_counts.get('collected', 0) }} | Cancelled {{ status_counts.get('cancelled', 0) }}</p>
    <p><strong>Total value of non-cancelled orders:</strong> {{ '%.2f'|format(order_total) }}</p>
    <p>Reload this page to fetch the latest information from MySQL.</p>

    <h3>Run a read-only SQL query</h3>
    <form method="post" action="{{ url_for('run_sql') }}">
      <textarea name="sql_query" rows="4" style="width:100%;" placeholder="Enter a SELECT query" required>{{ sql_query or '' }}</textarea><br>
      <button type="submit">Run SQL</button>
    </form>
    {% if sql_error %}<p class="message error">{{ sql_error }}</p>{% endif %}
    {% if sql_columns %}
      <table><tr>{% for column in sql_columns %}<th>{{ column }}</th>{% endfor %}</tr>
      {% for row in sql_rows %}<tr>{% for value in row %}<td>{{ value }}</td>{% endfor %}</tr>{% endfor %}</table>
      {% if not sql_rows %}<p>Query ran successfully; no rows returned.</p>{% endif %}
    {% endif %}

    <form method="post" action="{{ url_for('prepare_orders') }}">
        <button type="submit">Prepare Confirmed Orders</button>
    </form>

    <table>
      <tr>
        <th>Order</th>
        <th>Student</th>
        <th>Slot</th>
        <th>Placed</th>
        <th>Portions</th>
        <th>Status</th>
        <th>Action</th>
      </tr>

      {% for order in orders %}
      <tr>
        <td>{{ order.order_id }}</td>
        <td>{{ order.student_name }} ({{ order.student_id }})</td>
        <td>{{ order.slot_id }}</td>
        <td>{{ order.placed_at }}</td>
        <td>{{ order.portions }}</td>
        <td>{{ order.status }}</td>
        <td>
          {% if order.status == 'confirmed' %}
            <form method="post"
                  action="{{ url_for('cancel_order', order_id=order.order_id) }}">
              <button type="submit">Cancel</button>
            </form>
          {% elif order.status == 'ready' %}
            <form method="post"
                  action="{{ url_for('collect_order', order_id=order.order_id) }}">
              <button type="submit">Mark Collected</button>
            </form>
          {% endif %}
        </td>
      </tr>
      {% endfor %}
    </table>
    """

    return render_page(body, orders=orders, status_counts=status_counts, order_total=order_total, sql_query="", sql_error=None, sql_columns=None, sql_rows=None)


# ==================================================
# READ-ONLY SQL QUERY PANEL (SELECT only)
# ==================================================

@app.route("/staff/sql", methods=["POST"])
def run_sql():
    sql_query = request.form.get("sql_query", "").strip()
    if not sql_query:
        flash("Enter a SQL query.", "error")
        return redirect(url_for("staff"))
    normalized = sql_query.rstrip(";").lstrip().lower()
    if not normalized.startswith("select ") or ";" in normalized:
        flash("For safety, this panel accepts one SELECT query only.", "error")
        return redirect(url_for("staff"))
    connection = None
    cursor = None
    try:
        connection = get_db()
        cursor = connection.cursor()
        cursor.execute(sql_query)
        sql_columns = [description[0] for description in (cursor.description or [])]
        sql_rows = cursor.fetchall()
        cursor.close()
        connection.close()
        connection = None
        cursor = None
        # Display the live query results on a dedicated results page.
        body = """<h2>SQL Query Results</h2><p><a href="{{ url_for('staff') }}">Back to Staff Dashboard</a></p><pre>{{ query }}</pre>
          {% if columns %}<table><tr>{% for c in columns %}<th>{{ c }}</th>{% endfor %}</tr>{% for row in rows %}<tr>{% for value in row %}<td>{{ value }}</td>{% endfor %}</tr>{% endfor %}</table>{% if not rows %}<p>Query ran successfully; no rows returned.</p>{% endif %}{% endif %}"""
        return render_page(body, query=sql_query, columns=sql_columns, rows=sql_rows)
    except Exception as error:
        flash(f"SQL error: {error}", "error")
        return redirect(url_for("staff"))
    finally:
        if cursor: cursor.close()
        if connection: connection.close()


# ==================================================
# CANCEL CONFIRMED ORDER AND RESTORE STOCK ONCE
# ==================================================

@app.route("/staff/cancel/<int:order_id>", methods=["POST"])
def cancel_order(order_id):

    connection = None
    cursor = None

    try:
        with order_lock():

            connection = get_db()
            connection.start_transaction()
            cursor = connection.cursor()

            cursor.execute(
                """
                SELECT status, slot_id
                FROM Orders
                WHERE order_id = %s
                FOR UPDATE
                """,
                (order_id,),
            )
            order = cursor.fetchone()

            if order is None:
                raise ValueError(f"Order #{order_id} was not found.")

            status, slot_id = order

            if status != "confirmed":
                raise ValueError("Only confirmed orders can be cancelled.")

            cursor.execute(
                """
                SELECT item_id, quantity
                FROM OrderItems
                WHERE order_id = %s
                """,
                (order_id,),
            )
            order_lines = cursor.fetchall()

            for item_id, quantity in order_lines:

                cursor.execute(
                    """
                    UPDATE SlotStock
                    SET available_quantity = available_quantity + %s
                    WHERE slot_id = %s AND item_id = %s
                    """,
                    (quantity, slot_id, item_id),
                )

                if cursor.rowcount != 1:
                    raise ValueError(
                        "Could not restore stock for an order item."
                    )

            cursor.execute(
                """
                UPDATE Orders
                SET status = 'cancelled'
                WHERE order_id = %s AND status = 'confirmed'
                """,
                (order_id,),
            )

            if cursor.rowcount != 1:
                raise ValueError("Order status changed; cancellation stopped.")

            connection.commit()

        flash(f"Order #{order_id} cancelled; stock restored.", "success")

    except Exception as error:
        if connection:
            rollback_quietly(connection)
        flash(str(error), "error")

    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()

    return redirect(url_for("staff"))


# ==================================================
# PREPARE CONFIRMED ORDERS USING OS HELPER
# ==================================================

@app.route("/staff/prepare", methods=["POST"])
def prepare_orders():

    claimed_orders = []
    connection = None
    cursor = None

    # Phase 1: claim orders as preparing under the named semaphore.
    try:
        with order_lock():

            connection = get_db()
            connection.start_transaction()
            cursor = connection.cursor()

            cursor.execute(
                """
                SELECT order_id
                FROM Orders
                WHERE status = 'confirmed'
                ORDER BY order_id
                FOR UPDATE
                """
            )
            claimed_orders = [int(row[0]) for row in cursor.fetchall()]

            if not claimed_orders:
                connection.commit()
                flash("There are no confirmed orders to prepare.", "message")
                return redirect(url_for("staff"))

            placeholders = ",".join(["%s"] * len(claimed_orders))

            cursor.execute(
                f"""
                UPDATE Orders
                SET status = 'preparing'
                WHERE status = 'confirmed'
                  AND order_id IN ({placeholders})
                """,
                tuple(claimed_orders),
            )

            if cursor.rowcount != len(claimed_orders):
                raise ValueError("Could not claim every selected order.")

            connection.commit()

    except Exception as error:
        if connection:
            rollback_quietly(connection)
        flash(f"Could not claim orders: {error}", "error")
        return redirect(url_for("staff"))

    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()

    # Phase 2: write a unique batch CSV and run manager.
    # The named semaphore is NOT held while the helper runs.
    batch_path = None
    helper_success = False
    helper_output = ""

    try:
        connection = get_db()
        cursor = connection.cursor()

        portions_by_order = {}

        for order_id in claimed_orders:
            cursor.execute(
                """
                SELECT COALESCE(SUM(quantity), 0)
                FROM OrderItems
                WHERE order_id = %s
                """,
                (order_id,),
            )
            portions_by_order[order_id] = int(cursor.fetchone()[0])

        with tempfile.NamedTemporaryFile(
            mode="w",
            newline="",
            suffix=".csv",
            prefix="canteen_batch_",
            dir=OS_HELPER_DIR,
            delete=False,
        ) as batch_file:

            batch_path = batch_file.name
            writer = csv.writer(batch_file)
            writer.writerow(["order_id", "portions"])

            for order_id in claimed_orders:
                portions = portions_by_order[order_id]

                if portions <= 0:
                    raise ValueError(
                        f"Order #{order_id} has no order-item portions."
                    )

                writer.writerow([order_id, portions])

        result = subprocess.run(
            [MANAGER_PATH, batch_path, "joinable"],
            cwd=OS_HELPER_DIR,
            capture_output=True,
            text=True,
            timeout=300,
        )

        helper_output = (result.stdout or "") + (result.stderr or "")
        helper_success = (result.returncode == 0)

    except Exception as error:
        helper_output = str(error)
        helper_success = False

    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()
        if batch_path and os.path.exists(batch_path):
            os.remove(batch_path)

    # Phase 3: finalize statuses under the named semaphore.
    connection = None
    cursor = None

    try:
        with order_lock():

            connection = get_db()
            connection.start_transaction()
            cursor = connection.cursor()

            placeholders = ",".join(["%s"] * len(claimed_orders))
            new_status = "ready" if helper_success else "confirmed"

            cursor.execute(
                f"""
                UPDATE Orders
                SET status = %s
                WHERE status = 'preparing'
                  AND order_id IN ({placeholders})
                """,
                (new_status, *claimed_orders),
            )

            connection.commit()

        if helper_success:
            flash(
                "Preparation succeeded. Orders marked ready: "
                + ", ".join(map(str, claimed_orders)),
                "success",
            )
        else:
            flash(
                "The OS helper failed. Claimed orders were returned to "
                "confirmed. Details: " + helper_output[-1500:],
                "error",
            )

    except Exception as error:
        if connection:
            rollback_quietly(connection)
        flash(f"Could not finalize preparation: {error}", "error")

    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()

    return redirect(url_for("staff"))


# ==================================================
# MARK READY ORDER AS COLLECTED
# ==================================================

@app.route("/staff/collect/<int:order_id>", methods=["POST"])
def collect_order(order_id):

    connection = None
    cursor = None

    try:
        with order_lock():

            connection = get_db()
            connection.start_transaction()
            cursor = connection.cursor()

            cursor.execute(
                """
                UPDATE Orders
                SET status = 'collected'
                WHERE order_id = %s AND status = 'ready'
                """,
                (order_id,),
            )

            if cursor.rowcount != 1:
                raise ValueError("Only ready orders can be collected.")

            connection.commit()

        flash(f"Order #{order_id} marked collected.", "success")

    except Exception as error:
        if connection:
            rollback_quietly(connection)
        flash(str(error), "error")

    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()

    return redirect(url_for("staff"))


# ==================================================
# RUN APP
# ==================================================

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)