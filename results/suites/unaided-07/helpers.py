"""
Shared pieces for the tests: writing bank exports, filling databases and
driving the running dashboard.
"""

import csv
import io
import sqlite3
import sys
import time
from contextlib import closing, suppress
from pathlib import Path

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database
from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform

# Patient enough for a slow or busy machine. A page that is right never waits this long.
PATIENCE = 20  # seconds
expect.set_options(timeout=PATIENCE * 1000)

SAMPLE = PROJECT / "bank_export_sample.csv"
HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"


# ---------------------------------------------------------------- statements


def statement(*rows, heading=HEADING):
    """The text of a bank export with these rows."""
    return "\n".join([heading, *rows]) + "\n"


# Two months with every kind of transaction the dashboard treats differently.
#
#   Spending   January: Food & Drink 40, Transport 10, Subscriptions 15
#              February: Food & Drink 60, Transport 25
#   Transfers  February: PayNow 100, cash 200, PayLah! top-up 30
#   Income     January: 3000   February: 80
TWO_MONTHS = statement(
    "05/01/2025,FAIRPRICE XTRA JURONG SI SGP 05JAN 5264-7110-0000-0000,40.00,,POS",
    "05/01/2025,GRAB* GPC-000000000000 SI SGP 05JAN 5264-7110-0000-0000,10.00,,",
    "20/01/2025,NETFLIX.COM SI SGP 20JAN 5264-7110-0000-0000,15.00,,MST",
    '25/01/2025,SALARY CREDIT JAN 2025,,"3,000.00",IBG',
    "05/02/2025,FAIRPRICE FINEST BEDOK SI SGP 05FEB 5264-7110-0000-0000,60.00,,POS",
    "06/02/2025,GRAB* GPC-111111111111 SI SGP 06FEB 5264-7110-0000-0000,25.00,,",
    "07/02/2025,PAYNOW TO JOHN TAN,100.00,,ICT",
    "08/02/2025,PAYNOW FROM JANE LIM,,80.00,ICT",
    "09/02/2025,ATM CASH WITHDRAWAL,200.00,,AWL",
    "10/02/2025,TOP-UP TO PAYLAH! : 91234567,30.00,,ITR",
)


def read_statement(text):
    """Read and clean an export the way the app does."""
    raw = text if isinstance(text, bytes) else text.encode("utf-8")
    return transform(extract(io.BytesIO(raw)))


# ----------------------------------------------------------------- databases


def create_database(db_path, text):
    """Make a new database that holds only this export. Returns its path as text."""
    source = Path(db_path).with_name(f"{Path(db_path).stem}_source.csv")
    source.write_text(text, encoding="utf-8")
    assert ensure_database(str(db_path), sample_csv=source)
    return str(db_path)


def import_statement(db_path, text):
    """Add an export to a database, as an upload does. Returns (added, skipped)."""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        initialise_schema(conn)
        counts = load_transactions(conn, read_statement(text), build_code_cache(conn))
        conn.commit()
    return counts


def query(db_path, sql, *values):
    """The rows a query returns."""
    with closing(sqlite3.connect(db_path)) as conn:
        return conn.execute(sql, values).fetchall()


def count_transactions(db_path):
    return query(db_path, "SELECT COUNT(*) FROM Transactions")[0][0]


# ------------------------------------------------------------- the dashboard


def open_dashboard(page, url):
    """Open the dashboard and wait until all of it is there."""
    page.goto(url)
    # The save button is the last thing on the page.
    expect(page.get_by_role("button", name="Save Budget Limits")).to_be_visible(timeout=60_000)
    settle(page)


def settle(page):
    """Wait until the dashboard has finished reacting, and check it did not crash."""
    app = '[data-testid="stApp"][data-test-connection-state="CONNECTED"]'
    idle = '[data-test-script-state="notRunning"]'
    with suppress(PlaywrightTimeout):  # the update may already be over, or not be needed
        page.locator(f"{app}:not({idle})").wait_for(state="attached", timeout=500)
    page.locator(app + idle).wait_for(state="attached", timeout=30_000)
    page.wait_for_function(
        "() => !document.querySelector('[data-testid=stSkeleton], [data-stale=true]')"
    )
    expect(page.get_by_test_id("stException")).to_have_count(0)


def expect_eventually(page, read, expected):
    """Check what read() returns, giving the page a moment to redraw first."""
    deadline = time.monotonic() + PATIENCE
    while (shown := read()) != expected and time.monotonic() < deadline:
        page.wait_for_timeout(100)
    assert shown == expected, f"The page shows {shown}, not {expected}"


def kpi(page, label):
    """The figure under one heading of the top row."""
    metric = page.get_by_test_id("stMain").get_by_test_id("stMetric").filter(has_text=label)
    return metric.get_by_test_id("stMetricValue")


def alerts(page, text):
    """The coloured messages on the page that contain this text."""
    return page.get_by_test_id("stAlert").filter(has_text=text)


def upload(page, name, content):
    """Upload a file in the sidebar and process it."""
    raw = content if isinstance(content, bytes) else content.encode("utf-8")
    page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": raw}
    )
    expect(page.get_by_test_id("stFileUploader").get_by_text(name)).to_be_visible()
    settle(page)
    page.get_by_role("button", name="Process New Transactions").click()
    settle(page)


def remove_filter(page, value):
    """Take a month or category out of its sidebar filter."""
    page.get_by_test_id("stSidebar").get_by_role("button", name=f"Remove {value}").click()
    settle(page)


def tick(page, label):
    """Switch a sidebar option on or off."""
    page.get_by_test_id("stSidebar").get_by_test_id("stCheckbox").filter(has_text=label).click()
    settle(page)


# Charts are read from the data that the browser drew, not from the Python code.
_READ_CHART = """title => {
    const plots = Array.from(document.querySelectorAll('.js-plotly-plot'));
    const plot = plots.find(p => p.layout?.title?.text?.includes(title));
    if (!plot || !plot._fullData) return null;
    return plot._fullData.flatMap(trace => {
        const [labels, values] = trace.orientation === 'h' ? [trace.y, trace.x] : [trace.x, trace.y];
        return Array.from(labels, (label, i) => [trace.name, label, values[i]]);
    });
}"""


def read_chart(page, title, by_series=False):
    """What a chart shows: {label: value}, or {(series, label): value} by series."""
    points = page.evaluate(_READ_CHART, title)
    if points is None:
        return None
    shown = {}
    for series, label, value in points:
        key = (series, label) if by_series else label
        shown[key] = shown.get(key, 0) + value
    return shown


def expect_chart(page, title, expected, by_series=False):
    """Check the figures a chart shows."""
    expect_eventually(
        page, lambda: read_chart(page, title, by_series), pytest.approx(expected, abs=0.01)
    )


# Tables are drawn on a canvas. Beside it the browser keeps a hidden copy for
# screen readers, which is what the tests read.
_READ_GRID = """grid => {
    const text = cells => Array.from(cells, cell => cell.textContent);
    const table = grid.querySelector('canvas table');
    if (!table) return null;
    const headings = text(table.querySelectorAll('th'));
    return Array.from(table.querySelectorAll('tbody tr'), row => {
        const cells = text(row.querySelectorAll('td'));
        return Object.fromEntries(headings.map((heading, i) => [heading, cells[i]]));
    });
}"""

_FIND_CELL = """(grid, [heading, rowText]) => {
    const texts = cells => Array.from(cells, cell => cell.textContent);
    const table = grid.querySelector('canvas table');
    const column = texts(table.querySelectorAll('th')).indexOf(heading);
    const row = Array.from(table.querySelectorAll('tbody tr'))
        .find(r => texts(r.querySelectorAll('td')).includes(rowText));
    return row.querySelectorAll('td')[column].id;
}"""


def read_grid(grid):
    """The rows a table shows, as {heading: text}. Long tables show only the first ones."""
    return grid.evaluate(_READ_GRID)


def edit_cell(page, grid, heading, row_text, value):
    """Change one cell by keyboard: under this heading, in the row that shows this text."""
    expect_eventually(
        page,
        lambda: any(row_text in row.values() for row in read_grid(grid) or []),
        True,
    )
    target = grid.evaluate(_FIND_CELL, [heading, row_text])
    selected = grid.locator('canvas td[aria-selected="true"]')

    grid.click(position={"x": 100, "y": 52})  # somewhere in the first row
    expect(selected).to_have_count(1)
    column, row = map(int, selected.get_attribute("id").split("-")[-2:])
    to_column, to_row = map(int, target.split("-")[-2:])
    for _ in range(abs(to_column - column)):
        page.keyboard.press("ArrowRight" if to_column > column else "ArrowLeft")
    for _ in range(to_row - row):
        page.keyboard.press("ArrowDown")
    expect(selected).to_have_id(target)

    old_text = selected.text_content()
    page.keyboard.press("Enter")  # opens the cell's editor
    editor = page.locator("#portal input")
    expect(editor).to_be_focused()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type(value)
    expect(editor).to_have_value(value)
    page.wait_for_timeout(250)  # the editor takes the text in a moment after showing it
    page.keyboard.press("Enter")
    expect(grid.locator(f"#{target}")).not_to_have_text(old_text)
    settle(page)


def open_log(page):
    """Unfold the transaction log and return it."""
    log = page.get_by_test_id("stExpander").filter(has_text="Full Transaction Log")
    log.get_by_text("Full Transaction Log").click()
    expect(log.get_by_test_id("stDataFrame")).to_be_visible()
    settle(page)
    return log


def search(page, log, text):
    """Search the transaction log."""
    box = log.get_by_test_id("stTextInput").locator("input")
    box.fill(text)
    box.press("Enter")
    settle(page)


def export(page, log):
    """Export the log and return the rows of the file."""
    with page.expect_download() as download:
        # By keyboard, because the table's own toolbar can cover the button.
        log.get_by_role("button", name="Export to CSV").press("Enter")
    assert download.value.suggested_filename.endswith(".csv")
    text = Path(download.value.path()).read_text(encoding="utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))
