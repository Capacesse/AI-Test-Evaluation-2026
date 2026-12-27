"""
Shared pieces for the tests: bank statements, databases, and the controls of the
running dashboard. If a button or heading in the app is renamed, change it here.
"""

import csv
import io
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402
from transaction_codes_loader import parse_codes_file, seed_transaction_codes  # noqa: E402

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_FILE = PROJECT / "DBS Transaction Codes & Descriptions.txt"
expect.set_options(timeout=20_000)

COLUMNS = [
    "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
]

# Three months with every kind of transaction. The totals in the tests are worked out by hand.
BOOK = [
    ("05/01/2025", "FAIRPRICE", "40.00", "", "POS"),
    ("05/01/2025", "GRAB* GPC-000000000000 SI SGP 05JAN 5264-7110-0000-0000", "10.00", "", ""),
    ("20/01/2025", "SALARY CREDIT", "", "3,000.00", "IBG"),
    ("21/01/2025", "PAYNOW TO JOHN", "25.00", "", "ICT"),
    ("22/01/2025", "ATM WITHDRAWAL", "100.00", "", "AWL"),
    ("23/01/2025", "TOP-UP TO PAYLAH!", "30.00", "", "ITR"),
    ("05/02/2025", "FAIRPRICE", "60.00", "", "POS"),
    ("10/02/2025", "SPOTIFY", "9.90", "", "MST"),
    ("11/02/2025", "PAYNOW FROM MARY", "", "15.00", "ICT"),
    ("05/03/2025", "ZORGBLATT", "7.10", "", ""),
]


# Statements and databases

def statement(*rows) -> bytes:
    """A DBS/POSB export with these rows. The first row is on line 2 of the file."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def read(data: bytes):
    """Read and clean a statement, as an upload does."""
    return transform(extract(io.BytesIO(data)))


def connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def new_database(db_path, *statements: bytes) -> str:
    """Create a database with the bank's codes, and import these statements into it."""
    conn = connect(db_path)
    initialise_schema(conn)
    seed_transaction_codes(conn, parse_codes_file(str(CODES_FILE)))
    conn.commit()
    conn.close()
    for data in statements:
        import_statement(db_path, data)
    return str(db_path)


def import_statement(db_path, data: bytes) -> tuple[int, int]:
    """Import a statement, and return how many rows were added and skipped."""
    conn = connect(db_path)
    try:
        counts = load_transactions(conn, read(data), build_code_cache(conn))
        conn.commit()
        return counts
    finally:
        conn.close()


def query(db_path, sql: str, *params) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return [tuple(row) for row in conn.execute(sql, params)]
    finally:
        conn.close()


def stored(db_path) -> list[tuple]:
    """Every saved transaction as (date, amount, merchant, category), oldest first."""
    return query(
        db_path,
        """
        SELECT t.transaction_date, t.amount, m.name, c.name
        FROM Transactions t
        JOIN Merchants m ON m.merchant_id = t.merchant_id
        JOIN Categories c ON c.category_id = m.category_id
        ORDER BY t.transaction_date, t.transaction_id
        """,
    )


def merchant_categories(db_path) -> dict[str, str]:
    return {merchant: category for _, _, merchant, category in stored(db_path)}


# The running dashboard

def eventually(read_value, expected, timeout: float = 20):
    """Wait until the page shows the expected value. Fail with the last value if it never does."""
    end = time.monotonic() + timeout
    value = read_value()
    while value != expected and time.monotonic() < end:
        time.sleep(0.15)
        value = read_value()
    assert value == expected, f"The dashboard shows {value!r}, but {expected!r} was expected"


def open_dashboard(page, url: str) -> None:
    page.goto(url)
    expect(page.get_by_role("button", name="Save Budget Limits")).to_be_visible(timeout=60_000)
    settle(page)
    eventually(lambda: len(budget_table(page)) > 0, True)  # the last table on the page is drawn


def settle(page) -> None:
    """Wait until the dashboard has finished redrawing."""
    page.wait_for_function(
        """() => {
            const app = document.querySelector('[data-testid="stApp"]');
            return app && app.getAttribute('data-test-script-state') === 'notRunning';
        }""",
        timeout=30_000,
    )


def metric(page, label: str) -> str:
    """The figure under a heading in the top row, such as 'SGD 548.45'."""
    box = page.get_by_test_id("stMetric").filter(has_text=label)
    return box.get_by_test_id("stMetricValue").inner_text().strip()


def metrics(page) -> dict[str, str]:
    names = ["Total Spent", "Total Income", "Net Flow", "Unique Merchants"]
    return {name: metric(page, name) for name in names}


def alert(page, text):
    """The coloured message box that holds this text."""
    return page.get_by_test_id("stAlert").filter(has_text=text)


def upload_message(page):
    """The message under the upload box in the sidebar."""
    return page.get_by_test_id("stSidebar").get_by_test_id("stAlert").first


def chart(page, title: str) -> dict[str, dict]:
    """What a chart draws, as {name of the series: {label: value}}."""
    charts = page.evaluate(
        """() => [...document.querySelectorAll('.js-plotly-plot')].map(g => JSON.stringify({
            title: (g.layout && g.layout.title && g.layout.title.text) || '',
            series: (g._fullData || []).map(t => ({
                name: t.name || '', sideways: t.orientation === 'h',
                x: Array.from(t.x || []), y: Array.from(t.y || []),
            })),
        }))"""
    )
    found = [c for c in map(json.loads, charts) if title.lower() in c["title"].lower()]
    if len(found) != 1:
        return {}
    result = {}
    for s in found[0]["series"]:
        labels, values = (s["y"], s["x"]) if s["sideways"] else (s["x"], s["y"])
        labels = [re.sub(r"T00:00:00.*$", "", str(label)) for label in labels]
        result[s["name"]] = {k: round(float(v), 2) for k, v in zip(labels, values)}
    return result


def merged(series: dict[str, dict]) -> dict:
    """The bars of a chart that draws one series per colour, as one dictionary."""
    return {label: value for bars in series.values() for label, value in bars.items()}


def upload(page, data: bytes, name: str = "statement.csv") -> None:
    """Choose a statement in the sidebar and press the button that imports it."""
    page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": data}
    )
    process(page)


def process(page) -> None:
    page.get_by_role("button", name="Process New Transactions").click()
    page.wait_for_timeout(300)
    settle(page)


def remove_filter(page, value: str) -> None:
    """Take a month or category out of the sidebar's filters."""
    page.get_by_test_id("stSidebar").get_by_role("button", name=f"Remove {value}").click()
    page.wait_for_timeout(300)
    settle(page)


def switch_on(page, label: str) -> None:
    page.get_by_test_id("stSidebar").get_by_text(label).click()
    page.wait_for_timeout(300)
    settle(page)


def open_log(page) -> None:
    page.get_by_text("Full Transaction Log").click()
    expect(page.get_by_placeholder("Grab, Spotify")).to_be_visible()


def search(page, text: str) -> None:
    box = page.get_by_placeholder("Grab, Spotify")
    box.fill(text)
    box.press("Enter")
    page.wait_for_timeout(300)
    settle(page)


def grid_with(page, heading: str):
    """The table that has a column with this heading."""
    column = page.locator('[role="columnheader"]').get_by_text(heading, exact=True)
    return page.get_by_test_id("stDataFrame").filter(has=column)


def table(grid) -> list[dict]:
    """The rows of a table as dictionaries, in the order shown."""
    return grid.evaluate(
        """g => {
            const names = {};
            g.querySelectorAll('[role=columnheader]').forEach(
                h => { names[h.getAttribute('aria-colindex')] = h.textContent; });
            return [...g.querySelectorAll('tbody [role=row]')].map(row => {
                const cells = {};
                row.querySelectorAll('[role=gridcell]').forEach(
                    c => { cells[names[c.getAttribute('aria-colindex')]] = c.textContent; });
                return cells;
            }).filter(cells => Object.values(cells).some(text => text !== ''));
        }"""
    )


def log_table(page) -> list[dict]:
    """The rows of the transaction log. Empty while it is redrawn."""
    grid = grid_with(page, "Merchant")
    return table(grid.last) if grid.count() else []


def log_merchants(page) -> list[str]:
    return sorted(row["Merchant"] for row in log_table(page))


def soon(check, timeout: float = 4) -> bool:
    """Whether something becomes true within a few seconds."""
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def edit_cell(page, grid, row: int, heading: str, value: str) -> None:
    """Type a new value into a table, as a person would: click the row, move across, type."""
    headings = grid.locator('[role="columnheader"]')
    expect(headings.get_by_text(heading, exact=True)).to_be_attached()
    across = headings.all_text_contents().index(heading)
    cells = grid.locator('tbody [role="row"]').nth(row).locator('[role="gridcell"]')
    first, wanted = cells.first.get_attribute("id"), cells.nth(across).get_attribute("id")
    editor = page.locator("#portal input")

    def selected() -> list[str]:
        return grid.evaluate("g => [...g.querySelectorAll('[role=gridcell][aria-selected=true]')].map(c => c.id)")

    for _ in range(5):  # a click can be lost while the page is still moving, so look before typing
        grid.scroll_into_view_if_needed()
        page.wait_for_timeout(200)
        grid.click(position={"x": 100, "y": 35 + 35 * row + 17})
        if soon(lambda: selected() == [first]):
            for _ in range(across):
                page.keyboard.press("ArrowRight")
            if soon(lambda: selected() == [wanted]):
                page.keyboard.press("Enter")
                if soon(lambda: editor.count() > 0):
                    break
        page.keyboard.press("Escape")
    else:
        raise AssertionError(f"Could not open {heading!r} in row {row + 1} for editing")

    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type(value)
    page.wait_for_timeout(300)
    page.keyboard.press("Enter")
    expect(editor).to_have_count(0)
    page.wait_for_timeout(1000)  # the table sends its changes to the app after a short pause
    settle(page)


def set_budget(page, category: str, limit: str) -> None:
    settle(page)
    page.wait_for_timeout(500)
    listed = []

    def is_listed() -> bool:
        listed[:] = budget_table(page)
        return category in listed

    eventually(is_listed, True)
    edit_cell(page, grid_with(page, "Monthly Limit (SGD)"), listed.index(category), "Monthly Limit (SGD)", limit)


def budget_table(page) -> dict[str, float]:
    """The monthly limit of each category, in the order shown. Empty while the table is redrawn."""
    grid = grid_with(page, "Monthly Limit (SGD)")
    rows = table(grid) if grid.count() == 1 else []
    return {row["Category"]: float(re.sub(r"[^\d.-]", "", row["Monthly Limit (SGD)"])) for row in rows}
