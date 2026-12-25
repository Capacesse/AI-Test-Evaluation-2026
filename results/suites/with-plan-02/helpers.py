"""
Shared tools for the tests.

- Building statements and databases: `statement`, `new_database`, `import_statement`, `stored`.
- Starting the dashboard on a database of your choice: `running_dashboard`.
- Using the dashboard the way a person does: `Dashboard`.
"""

import contextlib
import csv
import io
import re
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import streamlit as st  # noqa: E402

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402
from dashboard.data import load_all_transactions  # noqa: E402

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"

DBS_COLUMNS = [
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
]


# ---------------------------------------------------------------- statements and databases

def out(date, description, amount, code=""):
    """A statement row for money going out."""
    return [date, description, amount, "", code]


def into(date, description, amount, code=""):
    """A statement row for money coming in."""
    return [date, description, "", amount, code]


def statement(*rows, columns=DBS_COLUMNS) -> bytes:
    """A bank export as the bytes of a CSV file."""
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return text.getvalue().encode("utf-8")


# Three months whose totals are easy to add up by hand:
#            spent (all)   income     spending views   merchants   rows
#   January      70.50    3000.00         30.50            2         2
#   February    175.25      25.00         75.25            2         2
#   March        45.74       0.00         45.74            3         3
#   together    291.49    3025.00        151.49            5         7
# The spending views leave out the 40.00 to JOHN TAN and the 100.00 from the ATM.
THREE_MONTHS = [
    out("05/01/2025", "GRAB* GPC-111111111111 SI SGP 05JAN 5264-7110-0000-0000", "10.00"),
    out("06/01/2025", "NTUC FAIRPRICE SI SGP 06JAN 5264-7110-0000-0000", "20.50", "POS"),
    into("25/01/2025", "ACME PAYROLL", "3000.00", "IBG"),
    out("26/01/2025", "JOHN TAN", "40.00", "ICT"),
    out("05/02/2025", "GRAB* GPC-222222222222 SI SGP 05FEB 5264-7110-0000-0000", "15.25"),
    out("14/02/2025", "ZARA ORCHARD", "60.00", "POS"),
    into("20/02/2025", "JOHN TAN", "25.00", "ICT"),
    out("21/02/2025", "ATM BUGIS", "100.00", "AWL"),
    out("01/03/2025", "NTUC FAIRPRICE SI SGP 01MAR 5264-7110-0000-0000", "30.75", "POS"),
    out("31/03/2025", "SPOTIFY", "9.99", "MST"),
    out("31/03/2025", "QXJ TRADING", "5.00"),
]


def read_statement(content: bytes):
    """What the import code makes of an uploaded file."""
    return transform(extract(io.BytesIO(content)))


def left_out(content: bytes) -> list[int]:
    """The line numbers of the rows that could not be read."""
    return read_statement(content).attrs["left_out"]


def new_database(path: Path, *rows) -> str:
    """A database built the way the app builds one, holding only these rows."""
    source = Path(path).with_suffix(".source.csv")
    source.write_bytes(statement(*rows))
    ensure_database(str(path), sample_csv=source)
    return str(path)


def import_statement(db_path: str, content: bytes) -> tuple[int, int]:
    """Import a file into a database. Returns (rows added, rows skipped)."""
    df = read_statement(content)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        initialise_schema(conn)
        counts = load_transactions(conn, df, build_code_cache(conn))
        conn.commit()
    finally:
        conn.close()
    return counts


def all_transactions(db_path: str):
    """Every stored transaction as the dashboard reads it, ignoring its cache."""
    st.cache_data.clear()
    return load_all_transactions(db_path)


def stored(db_path: str) -> list[tuple]:
    """(date, amount, merchant, category) of every stored transaction, sorted."""
    df = all_transactions(db_path)
    return sorted(
        (f"{r.transaction_date:%Y-%m-%d}", round(r.amount, 2), r.merchant, r.category)
        for r in df.itertuples()
    )


def dump(db_path) -> dict[str, list[tuple]]:
    """Every row of every table, to show that nothing at all has changed."""
    conn = sqlite3.connect(db_path)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        )]
        return {t: sorted(conn.execute(f'SELECT * FROM "{t}"').fetchall(), key=repr) for t in tables}
    finally:
        conn.close()


def check(read, expected, timeout=10):
    """Assert that read() gives this value, allowing the page a moment to get there."""
    deadline = time.monotonic() + timeout
    while (value := read()) != expected and time.monotonic() < deadline:
        time.sleep(0.2)
    assert value == expected, f"got {value!r}, expected {expected!r}"


# ---------------------------------------------------------------- the running dashboard

@contextlib.contextmanager
def running_dashboard(db_path):
    """Start the dashboard on this database file and give its address."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log_path = Path(db_path).with_suffix(".server.log")
    with open(log_path, "w", encoding="utf-8") as log:
        server = subprocess.Popen(
            [
                sys.executable, "-m", "streamlit", "run", "app.py",
                "--server.port", str(port),
                "--server.headless", "true",
                "--server.fileWatcherType", "none",
                "--browser.gatherUsageStats", "false",
                "--", "--db", str(db_path),
            ],
            cwd=PROJECT, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 60
            while True:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1)
                    break
                except OSError:
                    if time.monotonic() > deadline or server.poll() is not None:
                        raise RuntimeError(
                            f"The dashboard did not start:\n{log_path.read_text(encoding='utf-8')}"
                        ) from None
                    time.sleep(0.2)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.terminate()
            server.wait(timeout=15)


_SETTLED = """() => {
    const app = document.querySelector('[data-testid="stApp"]');
    const busy = !app
        || app.getAttribute('data-test-script-state') !== 'notRunning'
        || document.querySelector('[data-stale="true"], [data-testid="stSkeleton"]')
        || [...document.querySelectorAll('[data-testid="stPlotlyChart"]')].some(
            chart => !chart.querySelector('.js-plotly-plot')?._fullLayout);
    if (busy) { window.__quietSince = null; return false; }
    window.__quietSince = window.__quietSince ?? performance.now();
    return performance.now() - window.__quietSince > 300;
}"""

_CHARTS = """() => [...document.querySelectorAll('[data-testid="stPlotlyChart"] .js-plotly-plot')].map(
    chart => ({
        title: (chart._fullLayout?.title?.text ?? '').replace(/<[^>]*>/g, ''),
        notes: (chart._fullLayout?.annotations ?? []).map(a => a.text),
        series: (chart._fullData ?? []).map(s => ({
            name: s.name, x: Array.from(s.x ?? []), y: Array.from(s.y ?? []),
        })),
    })
)"""

_GRID = """grid => [...grid.querySelectorAll('table[role="grid"] tr')].map(
    row => [...row.querySelectorAll('th, td')].map(cell => cell.textContent)
)"""

_CURSOR = """grid => {
    const cell = grid.querySelector('td[aria-selected="true"]');
    return cell && [cell.parentElement.ariaRowIndex, cell.ariaColIndex].map(Number);
}"""

ROW_HEIGHT = 35
SEARCH_HINT = "e.g. Grab, Spotify"
CHART_TITLES = {
    "category": "Spend by Category",
    "budget": "Budget vs Actual Spend",
    "share": "Category Share of Total Spend",
    "income": "Income vs Spend by Month",
    "daily": "Daily Spending",
    "merchants": "Top Merchants by Spend",
    "running": "Running Spend Total",
}


def _sorted_rows(rows) -> list[tuple]:
    """(date, amount, merchant, category, code, description) of each row"""
    return sorted(
        (r["Date"], float(r["Amount (SGD)"]), r["Merchant"], r["Category"], r["Code"], r["Description"])
        for r in rows
    )


class Dashboard:
    """The open dashboard. Every read waits until the page has stopped changing."""

    def __init__(self, page, url):
        self.page = page
        page.set_default_timeout(20_000)
        page.goto(url)
        self._loaded()

    def reload(self):
        self.page.reload()
        self._loaded()

    def _loaded(self):
        self.page.get_by_text("Monthly Budget Targets").wait_for(timeout=60_000)
        self.page.locator(".js-plotly-plot").first.wait_for(timeout=60_000)
        self.settle()

    def settle(self):
        self.page.wait_for_function(_SETTLED)
        assert self.errors() == [], "the dashboard shows an error"

    def _acted(self):
        """Wait for the page to finish reacting to something just done to it."""
        self.page.evaluate("window.__quietSince = null")
        self.settle()

    def errors(self) -> list[str]:
        """Python errors shown on the page. These are never meant to appear."""
        return [e.inner_text() for e in self.page.get_by_test_id("stException").all()]

    def messages(self) -> str:
        """Everything the page is telling the user in its coloured boxes."""
        self.settle()
        return "\n".join(a.inner_text() for a in self.page.get_by_test_id("stAlert").all())

    def wait_for_message(self, text):
        """Wait until the page tells the user this."""
        self.page.get_by_test_id("stAlert").filter(has_text=text).first.wait_for()
        self.settle()

    # ------------------------------------------------ top row and caption

    def metric(self, name) -> str:
        self.settle()
        box = self.page.get_by_test_id("stMetric").filter(has_text=name)
        return box.get_by_test_id("stMetricValue").inner_text().strip()

    def top_row(self) -> tuple[float, float, float, int]:
        """(spent, income, net flow, unique merchants)"""
        money = [
            float(re.fullmatch(r"SGD (-?[\d,]+\.\d\d)", self.metric(name))[1].replace(",", ""))
            for name in ("Total Spent", "Total Income", "Net Flow")
        ]
        return (*money, int(self.metric("Unique Merchants").replace(",", "")))

    def expense_count(self) -> int:
        self.settle()
        caption = self.page.get_by_text(re.compile(r"Showing [\d,]+ expense transactions"))
        return int(re.search(r"Showing ([\d,]+)", caption.inner_text())[1].replace(",", ""))

    def total_transactions(self) -> int:
        """The number of stored transactions, from the foot of the sidebar."""
        self.settle()
        text = self.page.get_by_test_id("stSidebar").inner_text()
        return int(re.search(r"([\d,]+) total transactions", text)[1].replace(",", ""))

    # ------------------------------------------------ charts

    def charts(self) -> list[dict]:
        self.settle()
        return self.page.evaluate(_CHARTS)

    def chart(self, name) -> dict:
        found = [c for c in self.charts() if c["title"].startswith(CHART_TITLES[name])]
        assert len(found) == 1, f"expected one {CHART_TITLES[name]!r} chart, found {len(found)}"
        return found[0]

    def spend_by_category(self) -> dict[str, float]:
        """Category -> amount, from the first chart. Empty when nothing is shown."""
        charts = [c for c in self.charts() if c["title"].startswith(CHART_TITLES["category"])]
        return {
            category: round(amount, 2)
            for c in charts for s in c["series"] for category, amount in zip(s["y"], s["x"])
        }

    def budget_chart(self) -> dict[str, tuple[float, float]]:
        """Category -> (spent, limit for the months shown)"""
        series = {s["name"]: dict(zip(s["y"], s["x"])) for s in self.chart("budget")["series"]}
        spent, limit = series["Actual Spend"], series["Budget Limit"]
        return {c: (round(spent[c], 2), round(limit[c], 2)) for c in spent}

    # ------------------------------------------------ sidebar

    def _picker(self, label):
        return self.page.get_by_test_id("stMultiSelect").filter(has_text=label)

    def selected(self, label) -> list[str]:
        self.settle()
        tags = self._picker(label).locator('button[aria-label^="Remove "]')
        return [t.get_attribute("aria-label").removeprefix("Remove ") for t in tags.all()]

    def unselect(self, label, *values):
        for value in values:
            self.settle()
            # Clicked by script: under the mouse the tags move, and the list opens instead.
            button = self._picker(label).locator(f'button[aria-label="Remove {value}"]')
            button.evaluate("b => b.click()")
            self._acted()

    def select(self, label, *values):
        for value in values:
            self.settle()
            self._picker(label).get_by_role("combobox").click()
            self.page.get_by_role("option", name=value, exact=True).click()
            self.page.keyboard.press("Escape")
            self._acted()

    def select_only(self, label, *values):
        self.unselect(label, *[v for v in self.selected(label) if v not in values])
        assert sorted(self.selected(label)) == sorted(values)

    def toggle(self, label):
        self.settle()
        self.page.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").click()
        self._acted()

    def upload(self, content: bytes, name="statement.csv") -> str:
        """Upload a statement, process it, and return what the user is told."""
        self.settle()
        self.page.get_by_test_id("stFileUploader").locator("input[type=file]").set_input_files(
            {"name": name, "mimeType": "text/csv", "buffer": content}
        )
        self._acted()
        told = self.page.get_by_test_id("stSidebar").get_by_test_id("stAlert")
        told.first.wait_for(state="detached")  # what was said about an earlier file
        self.page.get_by_role("button", name="Process New Transactions").click()
        told.first.wait_for()
        self._acted()
        return "\n".join(message.inner_text() for message in told.all())

    # ------------------------------------------------ tables

    def _grid(self, column):
        return self.page.get_by_test_id("stDataFrame").filter(
            has=self.page.locator("th", has_text=re.compile(f"^{re.escape(column)}$"))
        )

    def _rows(self, column) -> list[dict]:
        self.settle()
        heading, *rows = self._grid(column).evaluate(_GRID)
        return [dict(zip(heading, r)) for r in rows if any(r)]

    def _go_to_cell(self, heading, column, row):
        """Put the cursor on one cell. The table is a drawing, so walk there with the keyboard."""
        self.settle()
        grid = self._grid(heading)
        grid.evaluate("g => g.scrollIntoView({block: 'center'})")
        target = [row + 2, grid.evaluate(_GRID)[0].index(column) + 1]
        at = None
        deadline = time.monotonic() + 15
        while at != target:
            assert time.monotonic() < deadline, f"could not reach {column}, row {row}: at {at}"
            if at is None:
                box = grid.bounding_box()
                self.page.mouse.click(box["x"] + box["width"] - 60, box["y"] + ROW_HEIGHT * 1.5)
            elif at[0] != target[0]:
                self.page.keyboard.press("ArrowDown" if at[0] < target[0] else "ArrowUp")
            else:
                self.page.keyboard.press("ArrowRight" if at[1] < target[1] else "ArrowLeft")
            before = at
            for _ in range(20):  # a second click too soon would open the cell instead
                self.page.wait_for_timeout(50)
                at = grid.evaluate(_CURSOR)
                if at != before:
                    break

    def _cell_editor(self):
        """Open the editor of the cell that the cursor is on."""
        self.page.keyboard.press("Enter")
        editor = self.page.locator("#portal input")
        editor.wait_for(state="attached")
        return editor

    # ------------------------------------------------ transaction log

    def open_log(self):
        self.settle()
        if not self.page.get_by_placeholder(SEARCH_HINT).is_visible():
            self.page.get_by_text("Full Transaction Log").click()
        self.page.get_by_placeholder(SEARCH_HINT).wait_for()
        self._acted()

    def search(self, text):
        box = self.page.get_by_placeholder(SEARCH_HINT)
        box.fill(text)
        box.press("Enter")
        self._acted()

    def log(self) -> list[tuple]:
        """The rows on screen in the transaction log, sorted. Up to 11 rows fit on it."""
        return _sorted_rows(self._rows("Merchant"))

    def rows_shown(self) -> int:
        """The number of rows that the log says it holds, on screen or further down."""
        self.settle()
        text = self.page.get_by_text(re.compile(r"[\d,]+ rows shown")).inner_text()
        return int(text.split()[0].replace(",", ""))

    def export(self) -> list[tuple]:
        """The same rows from the CSV that the export button gives."""
        self.settle()
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        with open(download.value.path(), encoding="utf-8", newline="") as f:
            return _sorted_rows(csv.DictReader(f))

    def pick_category(self, row, category):
        """Choose another category for one row of the log, without saving it yet."""
        self._go_to_cell("Merchant", "Category", row)
        editor = self._cell_editor()
        editor.fill(category)
        self.page.locator("#portal").get_by_text(category, exact=True).last.click()
        editor.wait_for(state="detached")
        self._acted()
        check(lambda: self._rows("Merchant")[row]["Category"], category)

    def save_categories(self):
        self.page.get_by_role("button", name="Save Category Updates").click()
        self._acted()

    # ------------------------------------------------ budgets

    def budgets(self) -> dict[str, float | None]:
        """Category -> monthly limit in the budget table. None is an empty cell."""
        return {
            r["Category"]: float(r["Monthly Limit (SGD)"]) if r["Monthly Limit (SGD)"] else None
            for r in self._rows("Monthly Limit (SGD)")
        }

    def type_budget(self, category, text):
        """Type a limit into the budget table, without saving it yet. "" clears it."""
        limit = "Monthly Limit (SGD)"
        row = list(self.budgets()).index(category)
        self._go_to_cell(limit, limit, row)
        if text == "":
            self.page.keyboard.press("Delete")
        else:
            editor = self._cell_editor()
            editor.fill(text)
            self.page.keyboard.press("Enter")
            self.page.wait_for_timeout(300)
            if editor.count():  # a limit that is not allowed keeps the editor open
                self.page.keyboard.press("Escape")
        self._acted()

    def save_budgets(self):
        self.page.get_by_role("button", name="Save Budget Limits").click()
        self._acted()
