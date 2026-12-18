import csv
import customtkinter as ctk
from tkinter import messagebox, ttk, filedialog

from db import DB


ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")


ACCENT = "#7a2339"
PAGE_BG = "#f7f3ec"
SIDEBAR = "#5b1426"
SIDEBAR_ACTIVE = "#721f3b"

STATUSES = ["Pending", "Approved", "Delivered", "Cancelled"]


def style_treeview():
    style = ttk.Style()
    style.theme_use("clam")
    style.configure(
        "Treeview",
        background="white",
        fieldbackground="white",
        rowheight=30,
        font=("Segoe UI", 11),
    )
    style.configure(
        "Treeview.Heading",
        background=ACCENT,
        foreground="white",
        font=("Segoe UI", 11, "bold"),
        relief="flat",
    )


def int_value(value, label, minimum=0):
    try:
        number = int(str(value).strip())
    except ValueError:
        raise ValueError(f"{label} must be a whole number.") from None
    if number < minimum:
        raise ValueError(f"{label} must be at least {minimum}.")
    return number


def stock_status(quantity, reorder_level):
    if quantity <= 0:
        return "Out"
    if quantity <= reorder_level:
        return "Low"
    return "OK"


def make_button(parent, text, command, color=ACCENT, width=110, text_color="white"):
    return ctk.CTkButton(
        parent,
        text=text,
        command=command,
        width=width,
        height=34,
        corner_radius=6,
        fg_color=color,
        hover_color=color,
        text_color=text_color,
    )


# ---------------------------------------------------------------------- widgets
class Table(ctk.CTkFrame):
    def __init__(self, master, columns):
        super().__init__(
            master,
            fg_color="white",
            corner_radius=8,
            border_width=1,
            border_color="#ddd6c8",
        )

        self.tree = ttk.Treeview(self, show="headings", selectmode="browse")
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)

        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.tree.tag_configure("odd", background="#faf7f2")
        self.tree.tag_configure("bad", foreground="#b3261e")
        self.tree.tag_configure("good", foreground="#1b7f3b")

        self.set_columns(columns)

    def set_columns(self, columns):
        self.tree.delete(*self.tree.get_children())
        self.tree["columns"] = [col[0] for col in columns]
        for name, width in columns:
            self.tree.heading(name, text=name)
            self.tree.column(name, width=width, stretch=True)

    def load(self, rows, tag_fn=None):
        self.tree.delete(*self.tree.get_children())
        for i, row in enumerate(rows):
            tags = ["odd"] if i % 2 == 1 else []
            if tag_fn:
                tag = tag_fn(row)
                if tag:
                    tags.append(tag)
            self.tree.insert("", "end", values=row, tags=tags)

    def selected_row(self):
        selection = self.tree.selection()
        if selection:
            return tuple(self.tree.item(selection[0])["values"])
        return None

    # NEW: Get all data currently in table for export
    def get_all_rows(self):
        return [self.tree.item(item)["values"] for item in self.tree.get_children()]

    def get_columns(self):
        return list(self.tree["columns"])


class FormDialog(ctk.CTkToplevel):
    def __init__(self, master, title, fields, submit, initial=None):
        super().__init__(master)
        self.title(title)
        self.resizable(False, False)
        self.configure(fg_color="white")

        self.submit_callback = submit
        self.initial = initial or {}
        self.widgets = {}

        body = ctk.CTkFrame(self, fg_color="white")
        body.pack(padx=24, pady=(18, 6), fill="both", expand=True)

        ctk.CTkLabel(
            body, text=title, font=ctk.CTkFont(size=18, weight="bold")
        ).pack(anchor="w")

        for field in fields:
            key = field[0]
            label = field[1]
            values = field[2] if len(field) > 2 else None

            ctk.CTkLabel(body, text=label, anchor="w", text_color="#6b6258").pack(
                fill="x", pady=(8, 2)
            )

            if values is not None:
                values = list(values)
                widget = ctk.CTkComboBox(body, values=values, state="readonly")
                if key in self.initial and self.initial[key] in values:
                    widget.set(str(self.initial[key]))
                elif values:
                    widget.set(values[0])
            else:
                widget = ctk.CTkEntry(body)
                widget.insert(0, str(self.initial.get(key, "")))

            widget.pack(fill="x")
            self.widgets[key] = widget

        self.error = ctk.CTkLabel(
            self, text="", text_color="#b3261e", wraplength=320
        )
        self.error.pack(padx=24, pady=(6, 0))

        buttons = ctk.CTkFrame(self, fg_color="white")
        buttons.pack(padx=24, pady=(10, 18), fill="x")

        make_button(buttons, "Save", self.save, width=110).pack(side="right")
        make_button(
            buttons,
            "Cancel",
            self.destroy,
            color="#e6e1d8",
            text_color="#222",
            width=110,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Escape>", lambda _e: self.destroy())
        self.transient(master)

        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_reqheight()) // 2
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")

        self.after(120, self.grab_set)

    def values(self):
        return {key: widget.get() for key, widget in self.widgets.items()}

    def save(self):
        try:
            self.submit_callback(self.values())
        except ValueError as error:
            self.error.configure(text=str(error))
        else:
            self.destroy()


def open_stock_dialog(app, movement, product_id=None, on_done=None):
    products = app.db.product_names()
    if not products:
        messagebox.showinfo("No products", "Add a product first.", parent=app)
        return

    values = list(products)
    by_id = {value: key for key, value in products.items()}
    preselect = by_id.get(product_id, values[0]) if product_id is not None else values[0]
    title = "Stock In" if movement == "IN" else "Stock Out"

    def submit(values):
        product_id = values["product"]
        app.db.add_stock(
            products[product_id],
            movement,
            int_value(values["qty"], "Quantity", 1),
            values["remarks"],
        )
        if on_done:
            on_done()

    FormDialog(
        app,
        title,
        [("product", "Product", values), ("qty", "Quantity"), ("remarks", "Remarks")],
        submit,
        initial={"product": preselect, "qty": "1"},
    )


# ----------------------------------------------------------------------- pages
class Page(ctk.CTkFrame):
    title = ""

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.db = app.db

        ctk.CTkLabel(
            self, text=self.title, font=ctk.CTkFont(size=22, weight="bold")
        ).pack(anchor="w", pady=(0, 10))

    def refresh(self):
        pass

    def toolbar(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 8))
        return bar

    def add_search(self, bar, placeholder):
        entry = ctk.CTkEntry(bar, placeholder_text=placeholder, width=250)
        entry.pack(side="left")
        entry.bind("<KeyRelease>", lambda _e: self.refresh())
        return entry

    def selected_id(self, table):
        row = table.selected_row()
        if row is None:
            messagebox.showinfo("Select a row", "Please select a row first.", parent=self.app)
            return None
        return int(row[0])


class DashboardPage(Page):
    title = "Dashboard"

    def __init__(self, master, app):
        super().__init__(master, app)
        self.stat_labels = {}
        specs = [
            ("products", "Products"),
            ("quantity", "Quantity In Stock"),
            ("low", "Low / Out Of Stock"),
            ("orders", "Orders"),
            ("delivered", "Delivered"),
        ]
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x")
        for i, (key, label) in enumerate(specs):
            row.grid_columnconfigure(i, weight=1)
            card = ctk.CTkFrame(
                row, fg_color="white", corner_radius=8, border_width=1, border_color="#ddd6c8"
            )
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))
            value = ctk.CTkLabel(card, text="0", font=ctk.CTkFont(size=22, weight="bold"))
            value.pack(pady=(12, 0))
            ctk.CTkLabel(card, text=label).pack(pady=(0, 10), padx=6)
            self.stat_labels[key] = value

        ctk.CTkLabel(
            self, text="Items needing restock", font=ctk.CTkFont(size=16, weight="bold")
        ).pack(anchor="w", pady=(16, 6))

        self.low_table = Table(self, [("Product", 220), ("Qty", 70), ("Reorder", 80)])
        self.low_table.pack(fill="both", expand=True)

    def refresh(self):
        stats = self.db.stats()
        for key, label in self.stat_labels.items():
            label.configure(text=str(stats[key]))
        self.low_table.load(
            [(row[1], row[3], row[4]) for row in self.db.low_products()], lambda _row: "bad"
        )


class ProductsPage(Page):
    title = "Products"
    COLUMNS = [
        ("ID", 60), ("Product", 200), ("Category", 130),
        ("Qty", 70), ("Reorder", 90), ("Status", 80),
    ]

    def __init__(self, master, app):
        super().__init__(master, app)
        bar = self.toolbar()
        self.search = self.add_search(bar, "Search products...")
        make_button(bar, "Delete", self.delete, color="#444444", width=90).pack(side="right")
        make_button(bar, "Edit", self.edit, color="#e6e1d8", text_color="#222", width=90).pack(side="right", padx=6)
        make_button(bar, "+ Add", self.add, width=100).pack(side="right", padx=(6, 0))
        self.table = Table(self, self.COLUMNS)
        self.table.pack(fill="both", expand=True)

    def refresh(self):
        rows = []
        for row in self.db.get_products(self.search.get()):
            rows.append((row[0], row[1], row[2], row[3], row[4], stock_status(row[3], row[4])))
        self.table.load(rows, lambda row: "bad" if row[5] != "OK" else "good")

    def add(self):
        def submit(fv):
            if not fv["name"]: raise ValueError("Product name is required.")
            self.db.add_product(fv["name"], fv["category"],
                                int_value(fv["quantity"], "Quantity"), int_value(fv["reorder"], "Reorder level"))
            self.refresh()
        FormDialog(self.app, "Add Product", [
            ("name", "Product name"), ("category", "Category"), ("quantity", "Quantity"),
            ("reorder", "Reorder level"),
        ], submit, initial={"quantity": "0", "reorder": "10"})

    def edit(self):
        row = self.table.selected_row()
        if row is None: return messagebox.showinfo("Select a row", "Please select a row first.", parent=self.app)
        pid = int(row[0])
        p = self.db.get_product(pid)
        if not p: return messagebox.showinfo("Missing", "Product not found.", parent=self.app)
        initial = {"name": p[1], "category": p[2], "quantity": str(p[3]), "reorder": str(p[4])}
        def submit(fv):
            if not fv["name"]: raise ValueError("Product name is required.")
            self.db.update_product(pid, fv["name"], fv["category"],
                                   int_value(fv["quantity"], "Quantity"), int_value(fv["reorder"], "Reorder level"))
            self.refresh()
        FormDialog(self.app, "Edit Product", [
            ("name", "Product name"), ("category", "Category"), ("quantity", "Quantity"), ("reorder", "Reorder level"),
        ], submit, initial=initial)

    def delete(self):
        row = self.table.selected_row()
        if row is None: return messagebox.showinfo("Select a row", "Please select a row first.", parent=self.app)
        pid, name = int(row[0]), row[1]
        if not messagebox.askyesno("Delete", f"Delete '{name}' and its history?", parent=self.app): return
        try: self.db.delete_product(pid)
        except ValueError as e: messagebox.showerror("Cannot delete", str(e), parent=self.app)
        self.refresh()


class OrdersPage(Page):
    title = "Orders"
    COLUMNS = [
        ("Order", 70), ("Requester", 150), ("Department", 130), ("Product", 180),
        ("Qty", 60), ("Status", 100), ("Ordered", 130), ("Delivered", 130),
    ]

    def __init__(self, master, app):
        super().__init__(master, app)
        bar = self.toolbar()
        self.search = self.add_search(bar, "Search orders...")
        self.status = ctk.CTkOptionMenu(bar, values=["All"] + STATUSES, width=140, command=lambda _v: self.refresh())
        self.status.pack(side="left", padx=8)
        make_button(bar, "Delete", self.delete, color="#444444", width=90).pack(side="right")
        make_button(bar, "Deliver", self.deliver, color="#e6e1d8", text_color="#222", width=90).pack(side="right", padx=6)
        make_button(bar, "Edit", self.edit, color="#e6e1d8", text_color="#222", width=90).pack(side="right", padx=6)
        make_button(bar, "+ New", self.add, width=100).pack(side="right", padx=(6, 0))
        self.table = Table(self, self.COLUMNS)
        self.table.pack(fill="both", expand=True)

    def refresh(self):
        rows = self.db.get_orders(self.search.get(), self.status.get())
        self.table.load(rows, lambda r: "good" if r[5] == "Delivered" else None)

    def _form(self, oid=None):
        products = self.db.product_names()
        if not products: return messagebox.showinfo("No products", "Add products first.", parent=self.app)
        vals = list(products)
        initial = {"qty": "1"}
        if oid is not None:
            o = self.db.get_order(oid)
            if not o: return messagebox.showinfo("Missing", "Order not found.", parent=self.app)
            if o[5] == "Delivered": return messagebox.showinfo("Locked", "Delivered orders cannot be edited.", parent=self.app)
            by_id = {v: k for k, v in products.items()}
            initial = {"requester": o[1], "department": o[2], "product": by_id.get(o[3], vals[0]), "qty": str(o[4]), "remarks": o[6]}
        def submit(fv):
            if not fv["requester"]: raise ValueError("Requester name is required.")
            pid = products[fv["product"]]; qty = int_value(fv["qty"], "Quantity", 1)
            if oid is None: self.db.add_order(fv["requester"], fv["department"], pid, qty, fv["remarks"])
            else: self.db.update_order(oid, fv["requester"], fv["department"], pid, qty, fv["remarks"])
            self.refresh()
        FormDialog(self.app, "Edit Order" if oid else "New Order", [
            ("requester", "Requester"), ("department", "Department"), ("product", "Product", vals),
            ("qty", "Quantity"), ("remarks", "Remarks"),
        ], submit, initial=initial)

    def add(self): self._form()
    def edit(self):
        row = self.table.selected_row()
        if row: self._form(int(row[0]))

    def deliver(self):
        row = self.table.selected_row()
        if not row: return messagebox.showinfo("Select", "Select a row first.", parent=self.app)
        oid = int(row[0])
        if row[5] == "Delivered": return messagebox.showinfo("Done", "Already delivered.", parent=self.app)
        try: self.db.deliver_order(oid)
        except ValueError as e: messagebox.showerror("Error", str(e), parent=self.app)
        self.refresh()

    def delete(self):
        row = self.table.selected_row()
        if not row: return
        oid = int(row[0])
        note = "\n\nDelivered order. Stock NOT restored." if row[5] == "Delivered" else ""
        if messagebox.askyesno("Delete", f"Delete order #{oid}?{note}", parent=self.app):
            self.db.delete_order(oid); self.refresh()


class StockPage(Page):
    title = "Stock Updates"
    COLUMNS = [("Date", 150), ("Product", 180), ("Type", 60), ("Qty", 60), ("Remarks", 260)]

    def __init__(self, master, app):
        super().__init__(master, app)
        bar = self.toolbar()
        self.search = self.add_search(bar, "Search...")
        make_button(bar, "Stock Out", lambda: self.move("OUT"), color="#444444", width=110).pack(side="right")
        make_button(bar, "Stock In", lambda: self.move("IN"), width=110).pack(side="right", padx=(0, 8))
        self.table = Table(self, self.COLUMNS)
        self.table.pack(fill="both", expand=True)

    def refresh(self):
        rows = self.db.get_movements(self.search.get())
        self.table.load(rows, lambda r: "good" if r[2] == "IN" else "bad")

    def move(self, m): open_stock_dialog(self.app, m, None, self.refresh)


class LowStockPage(Page):
    title = "Low Stock"
    COLUMNS = [("ID", 60), ("Product", 180), ("Qty", 70), ("Reorder", 90), ("Status", 80)]

    def __init__(self, master, app):
        super().__init__(master, app)
        bar = self.toolbar()
        self.summary = ctk.CTkLabel(bar, text="", text_color="#6b6258")
        self.summary.pack(side="left")
        make_button(bar, "Restock Selected", self.restock, width=150).pack(side="right")
        self.table = Table(self, self.COLUMNS)
        self.table.pack(fill="both", expand=True)

    def refresh(self):
        rows = []
        for r in self.db.low_products():
            rows.append((r[0], r[1], r[3], r[4], stock_status(r[3], r[4])))
        self.table.load(rows, lambda _: "bad")
        self.summary.configure(text=f"{len(rows)} item(s) need restocking" if rows else "All products are above reorder level.")

    def restock(self):
        row = self.table.selected_row()
        if row: open_stock_dialog(self.app, "IN", int(row[0]), self.refresh)


# -----------------------------------------------------------------------
# NEW: Reports Page
# -----------------------------------------------------------------------
class ReportsPage(Page):
    title = "Reports"
    REPORT_TYPES = ["Stock Levels", "Orders History", "Stock Movements"]

    def __init__(self, master, app):
        super().__init__(master, app)

        # Toolbar
        bar = self.toolbar()
        
        ctk.CTkLabel(bar, text="Report Type:", text_color="#6b6258").pack(side="left", padx=(0, 6))
        
        self.report_type = ctk.CTkOptionMenu(
            bar, values=self.REPORT_TYPES, width=180, 
            command=lambda _v: self.refresh()
        )
        self.report_type.pack(side="left")
        
        make_button(bar, "Export to CSV", self.export_csv, color="#2e7d32", width=130).pack(side="right")

        # Preview Table (columns change dynamically)
        self.table = Table(self, [("Data", 400)]) # Placeholder
        self.table.pack(fill="both", expand=True, pady=(10, 0))

    def refresh(self):
        rtype = self.report_type.get()
        
        if rtype == "Stock Levels":
            self._load_stock_levels()
        elif rtype == "Orders History":
            self._load_orders()
        elif rtype == "Stock Movements":
            self._load_movements()

    def _load_stock_levels(self):
        cols = [
            ("ID", 50), ("Product", 200), ("Category", 130), 
            ("Quantity", 80), ("Reorder", 80), ("Status", 80)
        ]
        self.table.set_columns(cols)
        rows = []
        for r in self.db.get_all_products():
            rows.append((r[0], r[1], r[2], r[3], r[4], stock_status(r[3], r[4])))
        self.table.load(rows, lambda r: "bad" if r[5] != "OK" else "good")

    def _load_orders(self):
        cols = [
            ("Order", 70), ("Requester", 150), ("Department", 130), ("Product", 180),
            ("Qty", 60), ("Status", 100), ("Ordered", 130), ("Delivered", 130)
        ]
        self.table.set_columns(cols)
        rows = self.db.get_all_orders()
        self.table.load(rows, lambda r: "good" if r[5] == "Delivered" else None)

    def _load_movements(self):
        cols = [("Date", 150), ("Product", 200), ("Type", 70), ("Qty", 70), ("Remarks", 300)]
        self.table.set_columns(cols)
        rows = self.db.get_all_movements()
        self.table.load(rows, lambda r: "good" if r[2] == "IN" else "bad")

    def export_csv(self):
        cols = self.table.get_columns()
        rows = self.table.get_all_rows()
        
        if not rows:
            messagebox.showinfo("Empty", "No data to export.", parent=self.app)
            return

        rtype = self.report_type.get().lower().replace(" ", "_")
        default_name = f"{rtype}_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        
        path = filedialog.asksaveasfilename(
            parent=self.app,
            defaultextension=".csv",
            filetypes=[("CSV Files", "*.csv")],
            initialfile=default_name,
            title="Save Report As"
        )
        
        if not path:
            return

        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(cols)
                writer.writerows(rows)
            messagebox.showinfo("Success", f"Report saved to:\n{path}", parent=self.app)
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save file:\n{e}", parent=self.app)


# ---------------------------------------------------------------------- main app
class MainApp(ctk.CTk):
    # UPDATED: Added ReportsPage
    PAGES = [
        DashboardPage,
        ProductsPage,
        OrdersPage,
        StockPage,
        LowStockPage,
        ReportsPage,
    ]

    def __init__(self, user="admin"):
        super().__init__()
        self.user = user
        self.logged_out = False
        self.db = DB()
        self.current = None

        self.title("EVSU | IGP Supply Office")
        self.geometry("1050x680")
        self.minsize(850, 520)
        self.configure(fg_color=PAGE_BG)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        style_treeview()
        self._build_sidebar()

        self.content = ctk.CTkFrame(self, fg_color="transparent")
        self.content.pack(side="left", fill="both", expand=True, padx=20, pady=18)

        self.frames = {}
        self.buttons = {}

        for page_class in self.PAGES:
            name = page_class.title
            self.frames[name] = page_class(self.content, self)

        self._build_nav()
        self.show("Dashboard")

    def _build_sidebar(self):
        self.sidebar = ctk.CTkFrame(self, width=210, fg_color=SIDEBAR)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        ctk.CTkLabel(
            self.sidebar, text=f"Hello, {self.user}", text_color="white",
            font=ctk.CTkFont(size=18, weight="bold")
        ).pack(pady=(24, 6))
        ctk.CTkLabel(
            self.sidebar, text="EVSU IGP SUPPLY", text_color="#f3c89b",
            font=ctk.CTkFont(size=12, weight="bold")
        ).pack(pady=(0, 18))

        ctk.CTkButton(
            self.sidebar, text="Log out", command=self.logout, height=38,
            fg_color="#b3241a", hover_color="#962016"
        ).pack(side="bottom", fill="x", padx=14, pady=(12, 16))

    def _build_nav(self):
        for page_class in self.PAGES:
            name = page_class.title
            button = ctk.CTkButton(
                self.sidebar, text=name, height=40, anchor="w",
                fg_color=SIDEBAR, hover_color="#681a33", text_color="white",
                command=lambda n=name: self.show(n)
            )
            button.pack(fill="x", padx=14, pady=2)
            self.buttons[name] = button

    def show(self, name):
        if self.current:
            self.frames[self.current].pack_forget()
        self.current = name
        frame = self.frames[name]
        frame.pack(fill="both", expand=True)
        frame.refresh()
        for nav_name, button in self.buttons.items():
            button.configure(fg_color=SIDEBAR_ACTIVE if nav_name == name else SIDEBAR)

    def logout(self):
        self.logged_out = True
        self.on_close()

    def on_close(self):
        self.db.close()
        self.destroy()


def run_main(user="admin", relaunch_login=None):
    app = MainApp(user)
    app.mainloop()
    if app.logged_out and relaunch_login:
        relaunch_login()


# ----------------------------------------------------------------------- login
class LoginApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.db = DB()
        self.mode = "login"
        self.next_user = None
        self._closed = False

        self.title("EVSU | IGP Supply Office")
        self.geometry("430x540")
        self.minsize(380, 500)
        self.configure(fg_color=PAGE_BG)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self._build()
        self._apply_mode()
        self.bind("<Return>", lambda _event: self.submit())

    def _build(self):
        card = ctk.CTkFrame(self, fg_color="white", corner_radius=16)
        card.pack(expand=True, fill="both", padx=22, pady=22)

        ctk.CTkLabel(
            card, text="EVSU | IGP Supply Office", font=ctk.CTkFont(size=18, weight="bold"),
            text_color=ACCENT
        ).pack(pady=(28, 6))

        self.title_label = ctk.CTkLabel(card, text="", font=ctk.CTkFont(size=28, weight="bold"))
        self.title_label.pack(pady=(8, 2))

        self.sub_label = ctk.CTkLabel(
            card, text="", font=ctk.CTkFont(size=14), text_color="#6b6258",
            wraplength=330, justify="center"
        )
        self.sub_label.pack(pady=(0, 18))

        self.username = ctk.CTkEntry(card, placeholder_text="Username", height=42)
        self.username.pack(fill="x", padx=28, pady=6)

        self.password = ctk.CTkEntry(card, placeholder_text="Password", show="•", height=42)
        self.password.pack(fill="x", padx=28, pady=6)

        self.confirm = ctk.CTkEntry(card, placeholder_text="Confirm password", show="•", height=42)

        self.message = ctk.CTkLabel(card, text="", text_color="#b3261e", font=ctk.CTkFont(size=13))
        self.message.pack(pady=(6, 6))

        self.button = ctk.CTkButton(
            card, text="Login", height=44, fg_color=ACCENT, hover_color="#5e1a2b",
            command=self.submit
        )
        self.button.pack(fill="x", padx=28, pady=(4, 8))

        self.switch = ctk.CTkButton(
            card, text="Register", fg_color="transparent", hover=False,
            text_color=ACCENT, command=self.switch_mode
        )
        self.switch.pack(pady=(8, 26))

    def _apply_mode(self):
        if self.mode == "login":
            title, subtitle, button, switch = "Welcome Back", "Sign in to the supply office.", "Login", "Don't have an account? Register"
            self.confirm.pack_forget()
        else:
            title, subtitle, button, switch = "Create Account", "Register a staff account.", "Register", "Already have an account? Sign in"
            self.confirm.pack(fill="x", padx=28, pady=6, after=self.password)

        self.title_label.configure(text=title)
        self.sub_label.configure(text=subtitle)
        self.button.configure(text=button)
        self.switch.configure(text=switch)

    def switch_mode(self):
        self.mode = "register" if self.mode == "login" else "login"
        self.password.delete(0, "end")
        self.confirm.delete(0, "end")
        self.message.configure(text="")
        self._apply_mode()

    def submit(self):
        username = self.username.get().strip()
        password = self.password.get()
        if not username or not password:
            self.message.configure(text="Enter username and password.")
            return

        if self.mode == "login":
            if self.db.verify(username, password):
                self.message.configure(text="Login successful.", text_color="#2e7d32")
                self.after(450, lambda: self.open_main(username))
            else:
                self.message.configure(text="Invalid username or password.", text_color="#ff0000")
                self.password.delete(0, "end")
        else:
            if len(username) < 3: self.message.configure(text="Username must be at least 3 characters.")
            elif len(password) < 6: self.message.configure(text="Password must be at least 6 characters.")
            elif password != self.confirm.get(): self.message.configure(text="Passwords do not match.")
            elif not self.db.register(username, password): self.message.configure(text="That username is already taken.")
            else:
                self.message.configure(text="Account created. You can sign in now.", text_color="#2e7d32")
                self.mode = "login"
                self.password.delete(0, "end")
                self.confirm.delete(0, "end")
                self._apply_mode()

    def open_main(self, username):
        self.next_user = username
        self.close_db()
        self.destroy()

    def close_db(self):
        if not self._closed:
            self._closed = True
            self.db.close()

    def on_close(self):
        self.close_db()
        self.destroy()

def run_app():
    login = LoginApp()
    login.mainloop()
    if login.next_user:
        run_main(login.next_user, relaunch_login=run_app)

if __name__ == "__main__":
    run_app()