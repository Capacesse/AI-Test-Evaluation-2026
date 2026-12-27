"""Shared helpers: build statements and databases, and drive the dashboard like a person."""

import csv
import io
import re
import sqlite3
import sys
import time
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

# Two months with spending, income, a transfer, a cash withdrawal and one unknown merchant.
TWO_MONTHS = (
    "10/03/2025,FAIRPRICE XTRA JURONG SI SGP 10MAR 5264-7110-0000-0000,40.00,,POS",
    "10/03/2025,FAIRPRICE XTRA JURONG SI SGP 10MAR 5264-7110-0000-0000,15.00,,POS",
    "12/03/2025,NETFLIX.COM SI SGP 12MAR 5264-7110-0000-0000,20.00,,MST",
    "15/03/2025,EMPLOYER PTE LTD,,2000.00,IBG",
    "20/03/2025,PAYNOW TO ALEX,300.00,,ICT",
    "02/04/2025,FAIRPRICE XTRA JURONG SI SGP 02APR 5264-7110-0000-0000,60.00,,POS",
    "03/04/2025,ATM CASH WITHDRAWAL,100.00,,AWL",
    "05/04/2025,ZZTOP PARTS,7.50,,",
    "06/04/2025,PAYNOW TO ALEX,,25.00,ICT",
)


def statement(*rows: str, heading: str = HEADING) -> str:
    """The text of a DBS/POSB export with these rows."""
    return "\n".join([heading, *rows]) + "\n"


def query(db, sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def execute(db, sql: str) -> None:
    conn = sqlite3.connect(db)
    try:
        conn.execute(sql)
        conn.commit()
    finally:
        conn.close()


def build_database(db, *rows: str):
    """Create a database at `db` from these statement rows, the way the app does on first run."""
    from core.bootstrap import ensure_database

    csv_file = Path(db).with_name("seed.csv")
    csv_file.write_text(statement(*rows), encoding="utf-8")
    assert ensure_database(str(db), sample_csv=csv_file)
    return db


def import_statement(db, *rows: str) -> tuple[int, int]:
    """Add statement rows to an existing database. Returns (inserted, skipped)."""
    from core.loader import build_code_cache, load_transactions
    from core.transformer import extract, transform

    clean = transform(extract(io.BytesIO(statement(*rows).encode("utf-8"))))
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        result = load_transactions(conn, clean, build_code_cache(conn))
        conn.commit()
        return result
    finally:
        conn.close()


def eventually(read, check, timeout: float = 20.0):
    """Poll `read()` until `check(value)` is true, and return the value."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = read()
            ok = check(value)
        except AssertionError as error:
            value, ok = error, False
        if ok:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Still not as expected after {timeout:.0f} s. Last value: {value!r}")
        time.sleep(0.15)


_CHARTS = """() => [...document.querySelectorAll('.js-plotly-plot')].map(g => ({
  title: (g.layout?.title?.text || '').replace(/<[^>]*>/g, ''),
  traces: (g._fullData || []).map(t => ({
    name: t.name, points: Array.from(t.x || []).map((x, i) => [x, t.y[i]])
  }))
}))"""

_GRID_ROWS = """g => [...g.querySelectorAll('table [role=row]')]
  .map(r => [...r.children].map(c => c.textContent))"""

_FIND_CELL = """(g, a) => {
  const rows = [...g.querySelectorAll('table [role=row]')];
  const head = [...rows[0].children].map(c => c.textContent);
  const key = head.indexOf(a.key), col = head.indexOf(a.column);
  const i = rows.findIndex((r, n) => n && r.children[key]?.textContent === a.value);
  return i < 0 ? null : {id: rows[i].children[col].id, share: (col + 0.5) / head.length};
}"""

_SELECTED = """g => {
  const s = [...g.querySelectorAll('[role=gridcell][aria-selected=true]')];
  return s.length === 1 ? s[0].id : null;
}"""


class Dashboard:
    """One browser page on the running dashboard."""

    def __init__(self, page, url: str):
        self.page = page
        self.url = url
        self.dialogs: list[str] = []
        page.on("dialog", lambda d: (self.dialogs.append(d.message), d.dismiss()))

    # --- opening and waiting -------------------------------------------------

    def open(self) -> "Dashboard":
        self.page.goto(self.url)
        self.page.get_by_text("Monthly Budget Targets").wait_for(timeout=60_000)
        self.settle()
        eventually(
            lambda: (self.charts(), self.page.get_by_test_id("stPlotlyChart").count()),
            lambda found: found[1] > 0 and len(found[0]) == found[1] and all(c["traces"] for c in found[0]),
            30,
        )
        return self

    def settle(self) -> None:
        """Wait until the app has stopped working on the last action."""
        time.sleep(0.4)
        self.page.wait_for_function(
            "() => document.querySelector('[data-testid=stApp]')"
            "?.dataset.testScriptState === 'notRunning'",
            timeout=30_000,
        )

    # --- what the screen shows -----------------------------------------------

    def metrics(self) -> dict[str, str]:
        found = {}
        for m in self.page.get_by_test_id("stMain").get_by_test_id("stMetric").all():
            label = m.get_by_test_id("stMetricLabel").inner_text()
            found[re.sub(r"[^\w ]", "", label).strip()] = m.get_by_test_id("stMetricValue").inner_text()
        return found

    def money(self, label: str) -> float:
        return float(re.sub(r"[^\d.-]", "", self.metrics()[label]))

    def charts(self) -> list[dict]:
        return self.page.evaluate(_CHARTS)

    def chart(self, title: str) -> dict[str, dict]:
        """One chart as {trace name: {label: amount}}. Horizontal bars are read by their label."""
        match = [c for c in self.charts() if title.lower() in c["title"].lower()]
        assert match, f"no chart titled {title!r}"
        return {
            t["name"]: {(y if isinstance(y, str) else x): (x if isinstance(y, str) else y)
                        for x, y in t["points"]}
            for t in match[0]["traces"]
        }

    def spend_by_category(self) -> dict[str, float]:
        bars = self.chart("Spend by Category")
        return {label: round(v, 2) for t in bars.values() for label, v in t.items()}

    def messages(self, kind: str) -> list[str]:
        """Text of the boxes of one kind: Success, Warning or Error."""
        return self.page.get_by_test_id(f"stAlertContent{kind}").all_inner_texts()

    def wait_message(self, kind: str, pattern: str) -> str:
        found = eventually(
            lambda: [t for t in self.messages(kind) if re.search(pattern, t, re.I | re.S)], bool
        )
        return found[0]

    def crashed(self) -> list[str]:
        return self.page.get_by_test_id("stException").all_inner_texts()

    def total_transactions(self) -> int:
        text = self.page.get_by_test_id("stSidebar").get_by_text("total transactions").inner_text()
        return int(re.search(r"([\d,]+) total transactions", text).group(1).replace(",", ""))

    # --- sidebar -------------------------------------------------------------

    def choose_file(self, name: str, data) -> None:
        payload = data if isinstance(data, bytes) else data.encode("utf-8")
        self.page.locator("[data-testid=stFileUploader] input[type=file]").set_input_files(
            {"name": name, "mimeType": "text/csv", "buffer": payload}
        )
        self.page.get_by_test_id("stFileUploader").get_by_text(name).wait_for()
        self.settle()

    def upload(self, name: str, data) -> None:
        self.choose_file(name, data)
        self.page.get_by_role("button", name="Process New Transactions").click()
        self.settle()

    def _filter(self, label: str):
        return self.page.get_by_test_id("stSidebar").get_by_test_id("stMultiSelect").filter(has_text=label)

    def options_chosen(self, label: str) -> list[str]:
        return [e.get_attribute("title") for e in self._filter(label).locator("[data-tag] span[title]").all()]

    def deselect(self, label: str, option: str) -> None:
        self._filter(label).get_by_role("button", name=f"Remove {option}", include_hidden=True).click()
        self.settle()

    def tick(self, label: str) -> None:
        self.page.get_by_test_id("stSidebar").get_by_text(label, exact=True).click()
        self.settle()

    # --- tables --------------------------------------------------------------

    def _grid(self, column: str):
        """The table that has a column of this name."""
        def read():
            for grid in self.page.get_by_test_id("stDataFrame").all():
                rows = grid.evaluate(_GRID_ROWS)
                if len(rows) > 1 and column in rows[0]:
                    return grid
            return None
        return eventually(read, lambda g: g is not None)

    def table(self, column: str) -> list[dict]:
        head, *rows = self._grid(column).evaluate(_GRID_ROWS)
        return [dict(zip(head, r)) for r in rows]

    def edit_cell(self, key: str, value: str, column: str):
        """Open the editor of the cell in `column`, on the row where `key` is `value`.

        The table is drawn on a canvas, so this clicks along the row until the table
        reports that the right cell is selected, and then presses Enter.
        """
        grid, across, seen = self._grid(column), None, None
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            where = eventually(
                lambda: grid.evaluate(_FIND_CELL, {"key": key, "value": value, "column": column}), bool
            )
            want_col, want_row = map(int, re.findall(r"\d+", where["id"]))
            grid.scroll_into_view_if_needed()
            time.sleep(0.4)
            box = grid.bounding_box()
            if across is None or not 0 < across < box["width"]:
                across = box["width"] * where["share"]
            self.page.mouse.click(box["x"] + across, box["y"] + 35 * (want_row + 1) + 17)
            for _ in range(12):                 # the table reports its selection a moment later
                time.sleep(0.1)
                now = grid.evaluate(_SELECTED)
                if now == where["id"] or (now and now != seen):
                    break
            seen = now
            if now == where["id"]:
                self.page.keyboard.press("Enter")
                editor = self.page.locator("#portal input").first
                try:
                    editor.wait_for(state="attached", timeout=2_000)
                    return editor
                except PlaywrightTimeout:
                    seen = None
            elif now:
                across += 40 if int(re.findall(r"\d+", now)[0]) < want_col else -40
            self.page.keyboard.press("Escape")
        raise AssertionError(f"could not open the {column} cell for {value}")

    def set_budget(self, category: str, limit: str) -> None:
        editor = self.edit_cell("Category", category, "Monthly Limit (SGD)")
        editor.fill(limit)
        editor.press("Enter")
        self.settle()

    def delete_budget(self, category: str) -> None:
        grid = self._grid("Monthly Limit (SGD)")
        row = list(self.budgets()).index(category)
        grid.scroll_into_view_if_needed()
        time.sleep(0.5)
        box = grid.bounding_box()
        self.page.mouse.click(box["x"] + 15, box["y"] + 35 * (row + 1) + 17)    # the box that ticks a row
        time.sleep(0.5)
        self.page.keyboard.press("Delete")
        eventually(self.budgets, lambda b: category not in b)

    def budgets(self) -> dict[str, float]:
        return {r["Category"]: float(r["Monthly Limit (SGD)"] or 0) for r in self.table("Monthly Limit (SGD)")}

    def save_budgets(self) -> None:
        self.page.get_by_role("button", name="Save Budget Limits").click()
        self.settle()

    def open_log(self) -> None:
        self.page.get_by_text("Full Transaction Log").click()
        self._grid("Description")

    def rows_shown(self) -> int:
        text = self.page.get_by_test_id("stExpander").get_by_text("rows shown").inner_text()
        return int(re.search(r"([\d,]+) rows shown", text).group(1).replace(",", ""))

    def search(self, text: str) -> None:
        box = self.page.get_by_label("Search by merchant or description")
        box.fill(text)
        box.press("Enter")
        self.settle()

    def change_category(self, merchant: str, category: str) -> None:
        self.edit_cell("Merchant", merchant, "Category")
        self.page.locator("#portal [role=option]").get_by_text(category, exact=True).click()
        self.settle()

    def save_categories(self) -> None:
        self.page.get_by_role("button", name="Save Category Updates").click()
        self.settle()

    def export(self) -> list[dict]:
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        text = Path(download.value.path()).read_text(encoding="utf-8")
        return list(csv.DictReader(io.StringIO(text)))
