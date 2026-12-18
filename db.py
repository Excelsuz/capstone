import os
import sqlite3
import hashlib
import hmac
import shutil
import sys
from datetime import datetime


def get_db_path():
    module_dir = os.path.dirname(os.path.abspath(__file__))
    if not getattr(sys, "frozen", False):
        return os.path.join(module_dir, "supply.db")

    app_data_dir = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    data_dir = os.path.join(app_data_dir, "EVSU IGP Supply Office")
    os.makedirs(data_dir, exist_ok=True)

    path = os.path.join(data_dir, "supply.db")
    bundled_path = os.path.join(module_dir, "supply.db")
    if not os.path.exists(path) and os.path.isfile(bundled_path):
        shutil.copy2(bundled_path, path)
    return path


DB_PATH = get_db_path()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    salt BLOB NOT NULL,
    password_hash BLOB NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS supplies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    category TEXT DEFAULT '',
    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    reorder_level INTEGER NOT NULL DEFAULT 10 CHECK (reorder_level >= 0),
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    requester TEXT NOT NULL,
    office TEXT DEFAULT '',
    supply_id INTEGER NOT NULL REFERENCES supplies(id) ON DELETE RESTRICT,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    status TEXT NOT NULL DEFAULT 'Pending'
           CHECK (status IN ('Pending', 'Approved', 'Paid', 'Cancelled')),
    remarks TEXT DEFAULT '',
    order_date TEXT,
    paid_date TEXT
);

CREATE TABLE IF NOT EXISTS stock_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supply_id INTEGER NOT NULL REFERENCES supplies(id) ON DELETE CASCADE,
    movement TEXT NOT NULL CHECK (movement IN ('IN', 'OUT')),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    remarks TEXT DEFAULT '',
    order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
    created_at TEXT
);
"""


class DB:
    def __init__(self, path=DB_PATH):
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._remove_suppliers()
        self._migrate_paid_status()
        self.conn.commit()

    def _remove_suppliers(self):
        supplier_column = self.conn.execute("PRAGMA table_info(supplies)").fetchall()
        has_supplier_column = any(column[1] == "supplier_id" for column in supplier_column)
        has_unit_column = any(column[1] == "unit" for column in supplier_column)
        supplier_table = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'suppliers'"
        ).fetchone()

        if has_supplier_column or has_unit_column:
            self.conn.execute("PRAGMA foreign_keys = OFF")
            self.conn.execute("BEGIN")
            self.conn.execute(
                """
                CREATE TABLE supplies_without_suppliers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    category TEXT DEFAULT '',
                    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
                    reorder_level INTEGER NOT NULL DEFAULT 10 CHECK (reorder_level >= 0),
                    created_at TEXT
                )
                """
            )
            self.conn.execute(
                """
                INSERT INTO supplies_without_suppliers
                    (id, name, category, quantity, reorder_level, created_at)
                SELECT id, name, category, quantity, reorder_level, created_at
                FROM supplies
                """
            )
            self.conn.execute("DROP TABLE supplies")
            self.conn.execute(
                "ALTER TABLE supplies_without_suppliers RENAME TO supplies"
            )
            self.conn.execute("COMMIT")
            self.conn.execute("PRAGMA foreign_keys = ON")

        if supplier_table:
            self.conn.execute("DROP TABLE suppliers")

    def _migrate_paid_status(self):
        row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'orders'"
        ).fetchone()
        if row is None or "Delivered" not in row[0]:
            return

        self.conn.execute("PRAGMA foreign_keys = OFF")
        try:
            self.conn.execute("BEGIN")
            self.conn.execute(
                """
                CREATE TABLE orders_paid_migration (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    requester TEXT NOT NULL,
                    office TEXT DEFAULT '',
                    supply_id INTEGER NOT NULL REFERENCES supplies(id) ON DELETE RESTRICT,
                    quantity INTEGER NOT NULL CHECK (quantity > 0),
                    status TEXT NOT NULL DEFAULT 'Pending'
                           CHECK (status IN ('Pending', 'Approved', 'Paid', 'Cancelled')),
                    remarks TEXT DEFAULT '',
                    order_date TEXT,
                    paid_date TEXT
                )
                """
            )
            self.conn.execute(
                """
                INSERT INTO orders_paid_migration
                    (id, requester, office, supply_id, quantity, status, remarks,
                     order_date, paid_date)
                SELECT id, requester, office, supply_id, quantity,
                       CASE WHEN status = 'Delivered' THEN 'Paid' ELSE status END,
                       remarks, order_date, delivered_date
                FROM orders
                """
            )
            self.conn.execute(
                """
                UPDATE stock_movements
                SET remarks = 'Order #' || order_id || ' paid'
                WHERE order_id IN (SELECT id FROM orders WHERE status = 'Delivered')
                  AND remarks = 'Order #' || order_id || ' delivered'
                """
            )
            self.conn.execute("DROP TABLE orders")
            self.conn.execute(
                "ALTER TABLE orders_paid_migration RENAME TO orders"
            )
            self.conn.execute("COMMIT")
        finally:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            self.conn.execute("PRAGMA foreign_keys = ON")

    # ------------------------------------------------------------------ helpers
    def now(self):
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    def close(self):
        self.conn.commit()
        self.conn.close()

    # -------------------------------------------------------------------- users
    @staticmethod
    def _hash_password(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)

    def register(self, username, password):
        salt = os.urandom(16)
        try:
            with self.conn:
                self.conn.execute(
                    "INSERT INTO users (username, salt, password_hash) VALUES (?, ?, ?)",
                    (username, salt, self._hash_password(password, salt)),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def verify(self, username, password):
        row = self.conn.execute(
            "SELECT salt, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()

        if row is None:
            return False

        salt, stored_hash = row
        return hmac.compare_digest(stored_hash, self._hash_password(password, salt))

    # ------------------------------------------------------------------- products
    def add_product(self, name, category, qty, reorder):
        try:
            with self.conn:
                self.conn.execute(
                    """
                    INSERT INTO supplies
                    (name, category, quantity, reorder_level, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (name, category, qty, reorder, self.now()),
                )
        except sqlite3.IntegrityError:
            raise ValueError("A product with that name already exists.") from None

    def update_product(self, product_id, name, category, quantity, reorder):
        try:
            with self.conn:
                self.conn.execute(
                    """
                    UPDATE supplies
                    SET name = ?, category = ?, quantity = ?, reorder_level = ?
                    WHERE id = ?
                    """,
                    (name, category, quantity, reorder, product_id),
                )
        except sqlite3.IntegrityError:
            raise ValueError("A product with that name already exists.") from None

    def delete_product(self, product_id):
        try:
            with self.conn:
                self.conn.execute("DELETE FROM supplies WHERE id = ?", (product_id,))
        except sqlite3.IntegrityError:
            raise ValueError(
                "This product is used by existing orders.\nDelete those orders first."
            ) from None

    def get_products(self, search=""):
        like = f"%{search.strip()}%"
        return self.conn.execute(
            """
            SELECT
                s.id,
                s.name,
                s.category,
                s.quantity,
                s.reorder_level
            FROM supplies s
            WHERE s.name LIKE ?
               OR s.category LIKE ?
            ORDER BY s.name
            """,
            (like, like),
        ).fetchall()

    # NEW: Helper for reports (no search filter)
    def get_all_products(self):
        return self.conn.execute(
            """
            SELECT id, name, category, quantity, reorder_level
            FROM supplies
            ORDER BY name
            """
        ).fetchall()

    def get_product(self, product_id):
        return self.conn.execute(
            """
            SELECT
                id, name, category, quantity, reorder_level
            FROM supplies
            WHERE id = ?
            """,
            (product_id,),
        ).fetchone()

    def product_names(self):
        rows = self.conn.execute(
            "SELECT name, id FROM supplies ORDER BY name"
        ).fetchall()
        return dict(rows)

    def low_products(self):
        return self.conn.execute(
            """
            SELECT
                s.id, s.name, s.category, s.quantity, s.reorder_level
            FROM supplies s
            WHERE s.quantity <= s.reorder_level
            ORDER BY s.quantity - s.reorder_level, s.name
            """
        ).fetchall()

    # --------------------------------------------------------------------- orders
    def get_orders(self, search="", status="All"):
        like = f"%{search.strip()}%"
        query = """
            SELECT
                o.id, o.requester, o.office, s.name, o.quantity,
                o.status, o.order_date, COALESCE(o.paid_date, '')
            FROM orders o
            JOIN supplies s ON s.id = o.supply_id
            WHERE o.requester LIKE ? OR o.office LIKE ? OR s.name LIKE ?
        """
        args = [like, like, like]

        if status != "All":
            query += " AND o.status = ?"
            args.append(status)

        query += " ORDER BY o.id DESC"
        return self.conn.execute(query, args).fetchall()

    # NEW: Helper for reports
    def get_all_orders(self):
        return self.conn.execute(
            """
            SELECT
                o.id, o.requester, o.office, s.name, o.quantity,
                o.status, o.order_date, COALESCE(o.paid_date, '')
            FROM orders o
            JOIN supplies s ON s.id = o.supply_id
            ORDER BY o.id DESC
            """
        ).fetchall()

    def get_order(self, order_id):
        return self.conn.execute(
            """
            SELECT
                id, requester, office, supply_id, quantity, status, COALESCE(remarks, '')
            FROM orders
            WHERE id = ?
            """,
            (order_id,),
        ).fetchone()

    def add_order(self, requester, office, product_id, qty, remarks=""):
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO orders
                (requester, office, supply_id, quantity, remarks, order_date)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (requester, office or "", product_id, qty, remarks or "", self.now()),
            )

    def update_order(self, order_id, requester, office, product_id, qty, remarks=""):
        order = self.get_order(order_id)
        if order is None:
            raise ValueError("That order no longer exists.")
        if order[5] == "Paid":
            raise ValueError("Paid orders are locked and cannot be changed.")

        with self.conn:
            self.conn.execute(
                """
                UPDATE orders
                SET requester = ?, office = ?, supply_id = ?, quantity = ?, remarks = ?
                WHERE id = ?
                """,
                (requester, office or "", product_id, qty, remarks or "", order_id),
            )

    def delete_order(self, order_id):
        with self.conn:
            self.conn.execute("DELETE FROM orders WHERE id = ?", (order_id,))

    def mark_paid(self, order_id):
        order = self.get_order(order_id)
        if order is None:
            raise ValueError("That order no longer exists.")
        if order[5] == "Paid":
            raise ValueError("This order is already paid.")

        product_id = order[3]
        qty = order[4]

        row = self.conn.execute(
            "SELECT quantity FROM supplies WHERE id = ?", (product_id,)
        ).fetchone()

        if row is None:
            raise ValueError("That product no longer exists.")
        if row[0] < qty:
            raise ValueError(f"Not enough stock to process this order. Available: {row[0]}.")

        now = self.now()
        with self.conn:
            self.conn.execute(
                "UPDATE orders SET status = 'Paid', paid_date = ? WHERE id = ?",
                (now, order_id),
            )
            self.conn.execute(
                "UPDATE supplies SET quantity = quantity - ? WHERE id = ?", (qty, product_id)
            )
            self.conn.execute(
                """
                INSERT INTO stock_movements
                (supply_id, movement, quantity, remarks, order_id, created_at)
                VALUES (?, 'OUT', ?, ?, ?, ?)
                """,
                (product_id, qty, f"Order #{order_id} paid", order_id, now),
            )

    # ------------------------------------------------------------ stock movements
    def add_stock(self, product_id, movement, qty, remarks=""):
        if movement not in ("IN", "OUT"):
            raise ValueError("Invalid stock movement type.")

        row = self.conn.execute(
            "SELECT quantity FROM supplies WHERE id = ?", (product_id,)
        ).fetchone()

        if row is None:
            raise ValueError("That product no longer exists.")

        current = row[0]
        if qty <= 0:
            raise ValueError("Quantity must be greater than 0.")
        if movement == "OUT" and qty > current:
            raise ValueError(f"Not enough stock. Available: {current}.")

        new_qty = current + qty if movement == "IN" else current - qty

        with self.conn:
            self.conn.execute(
                "UPDATE supplies SET quantity = ? WHERE id = ?", (new_qty, product_id)
            )
            self.conn.execute(
                """
                INSERT INTO stock_movements
                (supply_id, movement, quantity, remarks, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (product_id, movement, qty, remarks or "", self.now()),
            )

    def get_movements(self, search=""):
        like = f"%{search.strip()}%"
        return self.conn.execute(
            """
            SELECT
                m.created_at, s.name, m.movement, m.quantity, COALESCE(m.remarks, '')
            FROM stock_movements m
            JOIN supplies s ON s.id = m.supply_id
            WHERE s.name LIKE ? OR m.remarks LIKE ?
            ORDER BY m.id DESC
            """,
            (like, like),
        ).fetchall()

    # NEW: Helper for reports
    def get_all_movements(self):
        return self.conn.execute(
            """
            SELECT
                m.created_at, s.name, m.movement, m.quantity, COALESCE(m.remarks, '')
            FROM stock_movements m
            JOIN supplies s ON s.id = m.supply_id
            ORDER BY m.id DESC
            """
        ).fetchall()

    # ---------------------------------------------------------------- dashboard
    def stats(self):
        def one(sql):
            return self.conn.execute(sql).fetchone()[0]

        return {
            "products": one("SELECT COUNT(*) FROM supplies"),
            "quantity": one("SELECT COALESCE(SUM(quantity), 0) FROM supplies"),
            "low": one("SELECT COUNT(*) FROM supplies WHERE quantity <= reorder_level"),
            "orders": one("SELECT COUNT(*) FROM orders"),
            "paid": one("SELECT COUNT(*) FROM orders WHERE status = 'Paid'"),
        }