"""Small helpers shared by the tests: make statements and databases, and read the page."""

import csv
import io
import re
import sqlite3
import sys
import time
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, initialise_schema, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402

SAMPLE_CSV = PROJECT / "bank_export_sample.csv"
CODES_TXT = PROJECT / "DBS Transaction Codes & Descriptions.txt"

expect.set_options(timeout=20_000)  # patient enough for a busy computer

DBS_HEADING = (
    "Transaction Date",
    "Description",
    "Withdrawal Amount",
    "Deposit Amount",
    "Transaction Code",
)


# ---------------------------------------------------------------- statements

def statement(*rows, heading=DBS_HEADING) -> bytes:
    """A bank export as bytes. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(heading)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def clean(source) -> "pd.DataFrame":  # noqa: F821
    """Run a statement (bytes) through the same two steps as the app."""
    return transform(extract(io.BytesIO(source)))


def clean_rows(*rows):
    return clean(statement(*rows))


# ----------------------------------------------------------------- databases

def connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def query(db_path, sql, *params) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def count_transactions(db_path) -> int:
    return query(db_path, "SELECT COUNT(*) FROM Transactions")[0][0]


def make_db(db_path, *rows) -> str:
    """Build a database from these statement rows instead of the sample file."""
    source = Path(db_path).with_name("make_db_source.csv")
    source.write_bytes(statement(*rows))
    assert ensure_database(str(db_path), sample_csv=source) is True
    source.unlink()
    return str(db_path)


def import_rows(db_path, *rows) -> tuple[int, int]:
    """Import more rows into an existing database. Returns (inserted, skipped)."""
    conn = connect(db_path)
    try:
        initialise_schema(conn)
        result = load_transactions(conn, clean_rows(*rows), build_code_cache(conn))
        conn.commit()
        return result
    finally:
        conn.close()


# ------------------------------------------------------------------ the page

def settle(page, quiet_ms: int = 400, timeout: float = 60) -> None:
    """Wait until the dashboard has finished drawing and stays that way for a moment."""
    ready = """() => {
        const app = document.querySelector('[data-testid="stApp"]');
        return !!app
            && app.getAttribute('data-test-connection-state') === 'CONNECTED'
            && app.getAttribute('data-test-script-state') === 'notRunning'
            && !document.querySelector('[data-testid="stSkeleton"]');
    }"""
    deadline = time.monotonic() + timeout
    quiet_since = None
    while time.monotonic() < deadline:
        if page.evaluate(ready):
            quiet_since = quiet_since or time.monotonic()
            if (time.monotonic() - quiet_since) * 1000 >= quiet_ms:
                return
        else:
            quiet_since = None
        page.wait_for_timeout(50)
    raise AssertionError("The dashboard did not finish drawing")


def open_dashboard(page, url) -> None:
    page.goto(url)
    page.get_by_role("button", name="Save Budget Limits").wait_for(timeout=60_000)
    settle(page)


def eventually(page, read, expected, timeout: float = 15):
    """Read a value again and again until it is the expected one, then return it."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = read()
        except Exception as error:  # the page can be redrawn while it is being read
            value = error
        if value == expected:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Expected {expected!r}, but the page shows {value!r}")
        page.wait_for_timeout(100)


def metric(page, label: str) -> str:
    box = page.get_by_test_id("stMetric").filter(has_text=label)
    return box.get_by_test_id("stMetricValue").inner_text().strip()


def headline(page) -> dict[str, str]:
    """The four figures in the top row."""
    return {
        label: metric(page, label)
        for label in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
    }


def assert_no_crash(page) -> None:
    """Streamlit shows an uncaught error as an stException box."""
    assert page.get_by_test_id("stException").count() == 0, (
        page.get_by_test_id("stException").first.inner_text()
    )


# charts

def chart_titles(page) -> list[str]:
    titles = page.evaluate(
        """() => [...document.querySelectorAll('.js-plotly-plot')].map(
            g => (g._fullLayout && g._fullLayout.title && g._fullLayout.title.text) || '')"""
    )
    return [re.sub(r"<[^>]+>", "", t) for t in titles]


def chart(page, title: str) -> dict[str, dict]:
    """What a chart draws, as {series: {label: amount}}, for bars in either direction."""
    series = page.evaluate(
        """(title) => {
            const plain = g => ((g._fullLayout && g._fullLayout.title.text) || '').replace(/<[^>]+>/g, '');
            const g = [...document.querySelectorAll('.js-plotly-plot')].find(g => plain(g).startsWith(title));
            if (!g) return null;
            return g._fullData.map(t => ({
                name: t.name, sideways: t.orientation === 'h' && t.type === 'bar',
                x: Array.from(t.x || []), y: Array.from(t.y || [])}));
        }""",
        title,
    )
    assert series is not None, f"No chart is titled {title!r}. Titles: {chart_titles(page)}"
    result = {}
    for s in series:
        labels, amounts = (s["y"], s["x"]) if s["sideways"] else (s["x"], s["y"])
        result[s["name"]] = {
            str(label): round(float(amount), 2) for label, amount in zip(labels, amounts)
        }
    return result


def bars(page, title: str) -> dict[str, float]:
    """The bars of a chart with one bar for each label, as {label: amount}."""
    merged = {}
    for values in chart(page, title).values():
        merged.update(values)
    return merged


# tables

def grid_rows(grid) -> list[list[str]]:
    """The text of each row on screen in a Streamlit table. An empty table draws one blank row."""
    rows = grid.evaluate(
        """e => [...e.querySelectorAll('tbody tr')].map(
            r => [...r.querySelectorAll('[role=gridcell]')].map(c => c.textContent))"""
    )
    return [row for row in rows if any(row)]


def _wait_until(page, condition, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        page.wait_for_timeout(50)
    return False


def type_into_cell(page, grid, row: int, column: int, text: str) -> str:
    """Type into one cell of a Streamlit table with the keyboard. Returns what it shows then."""
    cells = grid.locator("tbody tr").nth(row).locator("[role=gridcell]")

    def selected() -> list[int]:
        # The readable copy of the table follows the drawn one after a short delay.
        return cells.evaluate_all(
            "cs => cs.flatMap((c, i) => c.getAttribute('aria-selected') === 'true' ? [i] : [])"
        )

    for _ in range(5):
        page.keyboard.press("Escape")
        grid.evaluate("e => e.scrollIntoView({block: 'center'})")
        page.wait_for_timeout(150)
        # The table is drawn on a canvas: a 35-pixel heading, then 35 pixels a row.
        grid.click(position={"x": 90, "y": 35 + 35 * row + 17})
        if not _wait_until(page, lambda: len(selected()) == 1):
            continue
        step = column - selected()[0]
        for _ in range(abs(step)):
            page.keyboard.press("ArrowRight" if step > 0 else "ArrowLeft")
        if _wait_until(page, lambda: selected() == [column]):
            break
    else:
        raise AssertionError(f"Could not select row {row}, column {column}")
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    page.keyboard.press("Control+a")
    page.keyboard.type(text)
    page.wait_for_timeout(300)
    page.keyboard.press("Enter")
    page.wait_for_timeout(400)
    settle(page)
    _wait_until(page, lambda: cells.nth(column).text_content() == text)
    return cells.nth(column).text_content()


def edit_cell(page, grid, row: int, column: int, text: str) -> None:
    """Change one cell, and try again if the page was redrawn under the keyboard."""
    for _ in range(3):
        if type_into_cell(page, grid, row, column, text) == text:
            return
    raise AssertionError(
        f"Could not set row {row}, column {column} to {text!r}. The table shows {grid_rows(grid)}"
    )


def open_log(page):
    """Open the transaction log and return the section and its table."""
    section = page.get_by_test_id("stExpander").filter(has_text="Full Transaction Log")
    grid = section.get_by_test_id("stDataFrame")
    if not grid.is_visible():
        section.locator("summary").click()
    grid.wait_for()
    settle(page)
    return section, grid


def budget_table(page):
    return page.get_by_test_id("stDataFrame").last


def search_log(page, text: str) -> None:
    box = page.get_by_label("Search by merchant or description")
    box.fill(text)
    box.press("Enter")
    page.wait_for_timeout(200)
    settle(page)


def export_log(page) -> list[dict[str, str]]:
    """Press the export button and read the file that arrives."""
    button = page.get_by_test_id("stDownloadButton").get_by_role("button")
    for attempt in range(3):
        settle(page)
        try:
            with page.expect_download(timeout=10_000) as waiting:
                button.click()
            break
        except PlaywrightTimeout:  # the button was redrawn under the mouse
            if attempt == 2:
                raise
    text = Path(waiting.value.path()).read_bytes().decode("utf-8-sig")
    settle(page)
    return list(csv.DictReader(io.StringIO(text)))


# uploads and filters

def sidebar(page):
    return page.get_by_test_id("stSidebar")


def choose_file(page, content: bytes, name: str = "statement.csv") -> None:
    sidebar(page).locator("input[type=file]").first.set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": content}
    )


def upload(page, content: bytes, name: str = "statement.csv") -> None:
    choose_file(page, content, name)
    page.get_by_role("button", name="Process New Transactions").click()
    page.wait_for_timeout(300)
    settle(page)


def deselect(page, filter_label: str, option: str) -> None:
    """Remove one choice from a filter in the sidebar."""
    box = sidebar(page).get_by_test_id("stMultiSelect").filter(has_text=filter_label)
    box.get_by_role("button", name=f"Remove {option}", exact=True).click()
    page.wait_for_timeout(200)
    settle(page)


def tick(page, label: str) -> None:
    sidebar(page).get_by_text(label, exact=True).click()
    page.wait_for_timeout(200)
    settle(page)
