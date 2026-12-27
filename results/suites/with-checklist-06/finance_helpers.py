"""
Shared pieces for the tests: building statements and databases, and using the
dashboard the way a person would.

`app_url` in conftest.py keeps its database at `tmp_path / "finance.db"` and only
builds it when the page is first opened. A browser test can therefore put its own
database there before it calls `open_app`, and read the file afterwards.
"""

import csv
import io
import re
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import Error as PageError
from playwright.sync_api import Page, expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

expect.set_options(timeout=20_000)

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"


# ---------------------------------------------------------------- statements


def statement(*rows, heading: str = HEADING) -> str:
    """A DBS/POSB export. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return heading + "\n" + out.getvalue()


def read_statement(text):
    """Run statement text (or bytes) through the real reading and cleaning code."""
    from core.transformer import extract, transform

    raw = text.encode("utf-8") if isinstance(text, str) else text
    return transform(extract(io.BytesIO(raw)))


# ----------------------------------------------------------------- databases


def build_database(path, *rows) -> str:
    """Create a dashboard database at `path` that holds only these statement rows."""
    from core.bootstrap import ensure_database

    source = Path(path).with_suffix(".source.csv")
    source.write_text(statement(*rows), encoding="utf-8")
    assert ensure_database(str(path), sample_csv=source) is True
    return str(path)


def import_rows(path, *rows) -> tuple[int, int]:
    """Import statement rows into an existing database. Returns (inserted, skipped)."""
    from core.loader import build_code_cache, load_transactions

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        result = load_transactions(
            conn, read_statement(statement(*rows)), build_code_cache(conn)
        )
        conn.commit()
        return result
    finally:
        conn.close()


def query(path, sql: str, params=()) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def execute(path, sql: str) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(sql)
        conn.commit()
    finally:
        conn.close()


def stored_transactions(path) -> list[tuple]:
    """(date, amount, description) of every stored transaction, oldest first."""
    return query(
        path,
        "SELECT transaction_date, amount, description FROM Transactions "
        "ORDER BY transaction_date, description, amount",
    )


def merchant_category(path, merchant: str) -> str:
    rows = query(
        path,
        "SELECT c.name FROM Merchants m JOIN Categories c USING (category_id) "
        "WHERE m.name = ?",
        (merchant,),
    )
    assert len(rows) == 1, f"{merchant!r} is stored {len(rows)} times"
    return rows[0][0]


def stored_budgets(path) -> dict[str, float]:
    """Budgets that are above zero."""
    return {
        category: limit
        for category, limit in query(path, "SELECT category, monthly_limit FROM Budgets")
        if limit
    }


# ------------------------------------------------------------- the dashboard


@contextmanager
def running_dashboard(folder):
    """Like `app_url` in conftest.py, for a dashboard that several tests share."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with open(Path(folder) / "server.log", "w", encoding="utf-8") as log:
        server = subprocess.Popen(
            [
                sys.executable, "-m", "streamlit", "run", "app.py",
                "--server.port", str(port), "--server.headless", "true",
                "--server.fileWatcherType", "none", "--browser.gatherUsageStats", "false",
                "--", "--db", str(Path(folder) / "finance.db"),
            ],
            cwd=PROJECT, stdout=log, stderr=subprocess.STDOUT,
        )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(f"{url}/_stcore/health", timeout=1)
                break
            except OSError:
                time.sleep(0.25)
        else:
            raise RuntimeError("The dashboard did not start")
        yield url
    finally:
        server.terminate()
        server.wait(timeout=15)


_IDLE = """() => {
    const app = document.querySelector('[data-testid="stApp"]');
    const idle = app
        && app.getAttribute('data-test-script-state') === 'notRunning'
        && !document.querySelector('[data-stale="true"]');
    if (!idle) { window.__idleSince = null; return false; }
    window.__idleSince = window.__idleSince || performance.now();
    return performance.now() - window.__idleSince > 300;
}"""


def settle(page: Page) -> None:
    """Wait until the dashboard has finished redrawing."""
    page.evaluate("() => { window.__idleSince = null; }")
    page.wait_for_function(_IDLE, timeout=30_000)


def expect_equal(read, expected, timeout: float = 15.0) -> None:
    """Check that `read()` gives `expected`, allowing the page some time to redraw."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            found = read()
        except Exception as error:      # for example, the table is not drawn yet
            found = error
        if found == expected or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    assert found == expected


def open_app(page: Page, url: str) -> None:
    page.set_default_timeout(20_000)
    page.goto(url)
    expect(page.get_by_role("heading", name="Monthly Budget Targets")).to_be_visible(
        timeout=30_000
    )
    settle(page)


def sidebar(page: Page):
    return page.get_by_test_id("stSidebar")


def main_area(page: Page):
    return page.get_by_test_id("stMain")


def metric(page: Page, label: str):
    return (
        page.get_by_test_id("stMetric")
        .filter(has_text=label)
        .get_by_test_id("stMetricValue")
    )


def expect_no_crash(page: Page) -> None:
    expect(page.get_by_test_id("stException")).to_have_count(0)


def upload(page: Page, content, name: str = "statement.csv") -> None:
    """Choose a file and press the import button."""
    raw = content.encode("utf-8") if isinstance(content, str) else content
    page.locator("input[type=file]").set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": raw}
    )
    press_import(page)


def press_import(page: Page) -> None:
    button = page.get_by_role("button", name="Process New Transactions")
    expect(button).to_be_visible()
    settle(page)
    button.click()


def expect_imported(page: Page, added: int, skipped: int = 0) -> None:
    message = sidebar(page).get_by_test_id("stAlert").filter(has_text="Processed successfully")
    expect(message).to_contain_text(f"{added} new transactions added")
    expect(message).to_contain_text(f"{skipped} duplicates skipped")
    settle(page)


# filters


def remove_filter(page: Page, value: str) -> None:
    """Take one month or category out of the sidebar filters."""
    sidebar(page).get_by_role("button", name=f"Remove {value}", exact=True).click()
    expect(
        sidebar(page).get_by_role("button", name=f"Remove {value}", exact=True)
    ).to_have_count(0)
    settle(page)


def selected_filters(page: Page) -> list[str]:
    names = sidebar(page).get_by_role("button", name=re.compile("^Remove ")).evaluate_all(
        "all => all.map(e => e.getAttribute('aria-label'))"
    )
    return [n.removeprefix("Remove ") for n in names]


def tick(page: Page, label: str) -> None:
    sidebar(page).get_by_text(label, exact=True).click()
    settle(page)


# charts


def chart(page: Page, title: str) -> dict[str, dict]:
    """The bars or points drawn in one chart, as {series: {label: value}}."""
    plot = page.locator(".js-plotly-plot").filter(has_text=title)
    expect(plot).to_have_count(1)
    series = plot.evaluate(
        """gd => gd._fullData.map(t => ({
            name: t.name || '',
            flat: t.orientation === 'h',
            x: Array.from(t.x || []),
            y: Array.from(t.y || []),
        }))"""
    )
    result: dict[str, dict] = {}
    for s in series:
        labels, values = (s["y"], s["x"]) if s["flat"] else (s["x"], s["y"])
        result.setdefault(s["name"], {}).update(
            {label: round(value, 2) for label, value in zip(labels, values)}
        )
    return result


def bars(page: Page, title: str) -> dict:
    """Every bar of a chart as {label: value}, with stacked series added together."""
    total: dict = {}
    for series in chart(page, title).values():
        for label, value in series.items():
            total[label] = round(total.get(label, 0) + value, 2)
    return total


# tables


def open_log(page: Page):
    """Open the transaction log and return its search box."""
    search = page.get_by_placeholder("e.g. Grab, Spotify")
    if not search.is_visible():
        page.get_by_text("Full Transaction Log").click()
        expect(search).to_be_visible()
        settle(page)
    return search


def search_log(page: Page, text: str) -> None:
    box = open_log(page)
    box.fill(text)
    box.press("Enter")
    settle(page)


def export_log(page: Page) -> list[dict]:
    """The rows of the transaction log, read from its own CSV export."""
    open_log(page)
    button = page.get_by_role("button", name="Export to CSV")
    # The table's floating toolbar can lie over this button, so use the keyboard.
    button.focus()
    with page.expect_download() as download:
        button.press("Enter")
    text = Path(download.value.path()).read_text(encoding="utf-8")
    settle(page)
    return list(csv.DictReader(io.StringIO(text)))


def log_table(page: Page):
    return page.get_by_test_id("stExpander").get_by_test_id("stDataFrame")


def budget_table(page: Page):
    return main_area(page).get_by_test_id("stDataFrame").last


def logged_merchants(page: Page) -> list[str]:
    """The merchants the transaction log has on screen, from top to bottom."""
    # A table without rows still draws one blank row.
    return [row[3] for row in table_rows(log_table(page)) if len(row) > 3 and any(row)]


def table_rows(table) -> list[list[str]]:
    """The rows a table has on screen."""
    expect(table.locator("canvas").first).to_be_attached()
    return table.locator("tbody tr").evaluate_all(
        "all => all.map(r => [...r.querySelectorAll('td')].map(c => c.innerText))"
    )


def _open_editor(page: Page, table, row: int, moves_right: int):
    """Open the editor of one cell with the keyboard, starting at the row's left edge."""
    editor = page.locator("#portal input")
    for _ in range(5):
        table.scroll_into_view_if_needed()
        table.click(position={"x": 60, "y": 35 + 35 * row + 17})
        for _ in range(moves_right):
            page.keyboard.press("ArrowRight")
        page.keyboard.press("Enter")
        try:
            editor.wait_for(state="visible", timeout=2_000)
            return editor
        except PageError:       # the table was still being redrawn, so try again
            page.keyboard.press("Escape")
            settle(page)
    raise AssertionError("The cell could not be opened for editing")


def type_budget(page: Page, category: str, limit) -> None:
    """Type a monthly limit into the budget table, without saving it."""
    settle(page)
    table = budget_table(page)
    expect(table.locator("td").first).to_be_attached()
    row = [r[0] for r in table_rows(table)].index(category)
    editor = _open_editor(page, table, row, moves_right=1)
    editor.fill(str(limit))
    page.keyboard.press("Enter")
    expect(editor).to_have_count(0)
    settle(page)


def save_budgets(page: Page) -> None:
    page.get_by_role("button", name="Save Budget Limits").click()


def expect_budgets_saved(page: Page) -> None:
    expect(page.get_by_text("Budgets successfully updated")).to_be_visible()
    settle(page)


def pick_category(page: Page, merchant: str, category: str) -> None:
    """Choose a new category for a merchant in the log, without saving it."""
    open_log(page)
    table = log_table(page)
    expect(table.locator("td").first).to_be_attached()
    row = logged_merchants(page).index(merchant)
    _open_editor(page, table, row, moves_right=4)
    option = page.get_by_role("option", name=category, exact=True)
    page.keyboard.type(category, delay=15)
    expect(option).to_be_visible()
    page.keyboard.press("Enter")
    expect(page.get_by_text("You have re-categorised")).to_be_visible()
    settle(page)


def save_categories(page: Page) -> None:
    page.get_by_role("button", name="Save Category Updates").click()


def expect_categories_saved(page: Page) -> None:
    expect(page.get_by_text("Categories successfully updated")).to_be_visible()
    settle(page)
