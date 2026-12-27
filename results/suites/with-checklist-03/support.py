"""
Shared helpers for the test suite.

* statements   - build a bank export in memory
* databases    - build and read a test database
* charts       - read the numbers behind a chart
* browser page - open the dashboard, edit its tables, read its messages
"""

import base64
import csv
import re
import sqlite3
import sys
from io import BytesIO, StringIO
from pathlib import Path

import numpy as np
from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database  # noqa: E402
from core.loader import build_code_cache, load_transactions  # noqa: E402
from core.transformer import extract, transform  # noqa: E402

APP = PROJECT / "app.py"
SAMPLE = PROJECT / "bank_export_sample.csv"
CODES = PROJECT / "DBS Transaction Codes & Descriptions.txt"

expect.set_options(timeout=30_000)


# ── statements ──────────────────────────────────────────────────────────────

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

# Three months with every kind of transaction. The totals used in the tests are
# worked out by hand from these rows:
#
#             spent    income   spending without transfers and cash
#   January   255.50   3000.00   55.50
#   February  102.25   3145.00   72.25
#   March     107.00      0.00  107.00
#   all       464.75   6145.00  234.75
ROWS = [
    # date,        description,                   out,      in,        code
    ("05/01/2025", "FAIRPRICE XTRA JURONG",       "40.00",  "",        "POS"),  # Food & Drink
    ("05/01/2025", "NETFLIX.COM",                 "15.50",  "",        "MST"),  # Subscriptions
    ("20/01/2025", "SALARY CREDIT JAN 2025",      "",       "3000.00", "IBG"),  # Income
    ("21/01/2025", "ATM CASH WITHDRAWAL",         "200.00", "",        "AWL"),  # Cash Withdrawals
    ("05/02/2025", "FAIRPRICE FINEST BEDOK",      "60.00",  "",        "POS"),  # Food & Drink
    ("06/02/2025", "GRAB* GPC-000000000000 SI SGP 06FEB 5264-7110-0000-0000",
                                                  "12.25",  "",        ""),     # Transport
    ("07/02/2025", "PAYNOW TRANSFER ALEX",        "30.00",  "",        "ICT"),  # PayNow & FAST
    ("08/02/2025", "PAYNOW TRANSFER ALEX",        "",       "45.00",   "ICT"),  # Income
    ("10/02/2025", "SALARY CREDIT FEB 2025",      "",       "3100.00", "IBG"),  # Income
    ("10/03/2025", "ZZYZX TRADING",               "99.00",  "",        "POS"),  # Shopping
    ("11/03/2025", "MYSTERY PAYEE",               "8.00",   "",        ""),     # Uncategorised
]


def statement(*rows, heading: str = HEADING) -> bytes:
    """A DBS/POSB export. Each row is (date, description, out, in, code)."""
    out = StringIO()
    out.write(heading + "\n")
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().encode("utf-8")


def read_statement(*rows):
    """The cleaned rows of a statement, as the app would import them."""
    return transform(extract(BytesIO(statement(*rows))))


def numbers(text: str) -> list[int]:
    """The whole numbers in a message, so that tests do not depend on its wording."""
    return [int(n) for n in re.findall(r"\d+", text)]


# ── databases ───────────────────────────────────────────────────────────────

def connect(db) -> sqlite3.Connection:
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def make_db(db, *rows) -> str:
    """Create a database that holds these statement rows, the way the app does it."""
    source = Path(db).with_suffix(".source.csv")
    source.write_bytes(statement(*(rows or ROWS)))
    ensure_database(str(db), sample_csv=source, codes_path=CODES)
    source.unlink()
    return str(db)


def import_rows(db, *rows) -> tuple[int, int]:
    """Import more rows into a database. Returns (added, skipped)."""
    conn = connect(db)
    try:
        result = load_transactions(conn, read_statement(*rows), build_code_cache(conn))
        conn.commit()
        return result
    finally:
        conn.close()


def query(db, sql: str, *args) -> list[tuple]:
    conn = connect(db)
    try:
        return [tuple(row) for row in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def stored(db) -> list[tuple]:
    """Every stored transaction as (date, amount, description), oldest first."""
    return query(
        db,
        "SELECT transaction_date, amount, description FROM Transactions "
        "ORDER BY transaction_date, transaction_id",
    )


def merchant_category(db, merchant: str) -> str:
    rows = query(
        db,
        "SELECT c.name FROM Merchants m JOIN Categories c USING (category_id) WHERE m.name = ?",
        merchant,
    )
    assert len(rows) == 1, f"Expected one merchant called {merchant!r}, found {len(rows)}"
    return rows[0][0]


def saved_budgets(db) -> dict[str, float]:
    return dict(query(db, "SELECT category, monthly_limit FROM Budgets"))


# ── charts ──────────────────────────────────────────────────────────────────

class Chart:
    """The numbers behind one chart, read from the page or from the app script."""

    def __init__(self, title: str, traces: list[dict]):
        self.title = re.sub(r"<[^>]+>", "", title or "")
        self.traces = traces

    @staticmethod
    def _pairs(trace):
        labels, values = trace["x"], trace["y"]
        if trace.get("orientation") == "h":
            labels, values = values, labels
        return zip(labels, values)

    def totals(self, series: str | None = None) -> dict:
        """Label -> value, rounded to cents, summed over the series or one named series."""
        out: dict = {}
        for trace in self.traces:
            if series and not re.search(series, trace.get("name") or "", re.I):
                continue
            for label, value in self._pairs(trace):
                out[label] = round(out.get(label, 0) + value, 2)
        return out

    def printed(self) -> dict[str, float]:
        """Label -> the number printed on the bar, for charts that print one."""
        out = {}
        for trace in self.traces:
            for (label, _), text in zip(self._pairs(trace), trace.get("text") or []):
                out[label] = float(re.sub(r"[^\d.]", "", text))
        return out

    def by_day(self) -> dict[str, float]:
        """Date (YYYY-MM-DD) -> value, for a chart with a date axis."""
        return {str(label)[:10]: value for label, value in self.totals().items()}


def _plain(values) -> list:
    """Plotly packs numbers as base64. Unpack them to a plain list."""
    if isinstance(values, dict) and "bdata" in values:
        return np.frombuffer(base64.b64decode(values["bdata"]), dtype=values["dtype"]).tolist()
    return list(values if values is not None else [])


def chart_from_spec(spec: dict) -> Chart:
    title = (spec.get("layout", {}).get("title") or {}).get("text", "")
    traces = [
        {
            "name": t.get("name"),
            "orientation": t.get("orientation"),
            "x": _plain(t.get("x")),
            "y": _plain(t.get("y")),
            "text": t.get("text"),
        }
        for t in spec["data"]
    ]
    return Chart(title, traces)


CHARTS = {
    "category": r"spend by category",
    "budget": r"budget",
    "share": r"share",
    "income": r"income",
    "daily": r"daily",
    "merchants": r"merchant",
    "running": r"running|cumulative",
}


def pick_chart(charts: list[Chart], name: str) -> Chart:
    found = [c for c in charts if re.search(CHARTS[name], c.title, re.I)]
    assert len(found) == 1, f"Expected one {name} chart among {[c.title for c in charts]}"
    return found[0]


# ── browser page ────────────────────────────────────────────────────────────

def settle(page) -> None:
    """Wait until the app has finished running and nothing on the page is out of date."""
    for _ in range(2):   # twice, because a click takes a moment to start the app
        page.wait_for_function(
            """() => {
                const app = document.querySelector('[data-testid=stApp]');
                return app && app.getAttribute('data-test-script-state') !== 'running'
                    && !document.querySelector('[data-stale=true]');
            }""",
            timeout=60_000,
        )
        page.wait_for_timeout(150)


def open_dashboard(page, url: str) -> None:
    page.goto(url)
    expect(page.get_by_text("Total Spent")).to_be_visible(timeout=60_000)
    expect(page.locator(".js-plotly-plot")).to_have_count(7, timeout=60_000)
    settle(page)


def kpi(page, name: str):
    """The value under one of the headline figures."""
    return (
        page.locator("[data-testid=stMetric]")
        .filter(has_text=name)
        .locator("[data-testid=stMetricValue]")
    )


def page_charts(page) -> list[Chart]:
    raw = page.evaluate(
        """() => [...document.querySelectorAll('.js-plotly-plot')].map(g => ({
            title: ((g.layout || {}).title || {}).text || '',
            traces: (g._fullData || []).map(t => ({
                name: t.name, orientation: t.orientation,
                x: Array.from(t.x || []), y: Array.from(t.y || []),
            })),
        }))"""
    )
    return [Chart(c["title"], c["traces"]) for c in raw]


def wait_for_chart(page, name: str, check, message: str) -> None:
    """Charts redraw a moment after the page. Wait until `check(chart)` is true."""
    shown = []
    for _ in range(100):
        # while the page redraws, a chart can be there twice for a moment
        found = [c for c in page_charts(page) if re.search(CHARTS[name], c.title, re.I)]
        shown = [c.totals() for c in found]
        if len(found) == 1 and check(found[0]):
            return
        page.wait_for_timeout(200)
    raise AssertionError(f"{message}. The chart shows {shown}")


def upload(page, content: bytes, name: str = "statement.csv", mime: str = "text/csv") -> None:
    page.locator("[data-testid=stSidebar] input[type=file]").set_input_files(
        {"name": name, "mimeType": mime, "buffer": content}
    )


def process_button(page):
    return page.get_by_role("button", name="Process New Transactions")


def open_log(page) -> None:
    page.get_by_text("Full Transaction Log").click()
    expect(log_grid(page)).to_be_visible()
    settle(page)


def log_grid(page):
    return page.locator("[data-testid=stExpander] [data-testid=stDataFrame]")


def budget_grid(page):
    """The budget table is the last table on the page."""
    return page.locator("[data-testid=stDataFrame]").last


def grid_rows(grid) -> list[list[str]]:
    return grid.locator("canvas").first.evaluate(
        """c => [...c.querySelectorAll('tbody tr')].map(
            r => [...r.querySelectorAll('td')].map(td => td.textContent))"""
    )


def wait_for_rows(page, grid, check, message: str) -> list[list[str]]:
    rows = []
    for _ in range(100):
        rows = grid_rows(grid)
        if check(rows):
            return rows
        page.wait_for_timeout(200)
    raise AssertionError(f"{message}. The table shows {rows}")


def _headings(grid) -> dict[str, int]:
    """Column heading -> the column number the table itself uses for its cells."""
    return grid.locator("canvas").first.evaluate(
        """c => {
            const names = [...c.querySelectorAll('thead th')].map(th => th.textContent.trim());
            const cells = [...c.querySelectorAll('tbody tr:first-child td')];
            return Object.fromEntries(
                cells.map((td, i) => [names[i], Number(td.id.split('-')[2])]));
        }"""
    )


def select_cell(page, grid, row: int, heading: str) -> None:
    """Select a table cell with a click on the first cell, then the arrow keys."""
    grid.scroll_into_view_if_needed()
    columns = _headings(grid)
    first = min(columns.values())
    target = next(c for name, c in columns.items() if re.search(heading, name, re.I))
    box = grid.locator("canvas").first.bounding_box()

    def selected(c, r):
        expect(grid.locator(f"[id='glide-cell-{c}-{r}']")).to_have_attribute(
            "aria-selected", "true"
        )

    # A table with a column of tick boxes numbers its cells from 1.
    page.mouse.click(box["x"] + (20 if first == 0 else 60), box["y"] + 35 + 17)
    selected(first, 0)
    for c in range(first + 1, target + 1):
        page.keyboard.press("ArrowRight")
        selected(c, 0)
    for r in range(1, row + 1):
        page.keyboard.press("ArrowDown")
        selected(target, r)


def _row_of(page, grid, text: str) -> int:
    rows = wait_for_rows(
        page, grid, lambda rows: any(text in row for row in rows), f"No row with {text!r}"
    )
    return next(i for i, row in enumerate(rows) if text in row)


def type_in_cell(page, grid, row_text: str, heading: str, value: str) -> None:
    """Type into the column whose heading matches, in the first row with `row_text`."""
    settle(page)
    select_cell(page, grid, _row_of(page, grid, row_text), heading)
    page.keyboard.press("Enter")
    box = page.locator("#portal input").last
    expect(box).to_be_visible()
    expect(box).to_be_focused()
    box.fill(value)
    page.wait_for_timeout(250)
    page.keyboard.press("Enter")
    expect(page.locator("#portal input")).to_have_count(0)


def edit_cell(page, grid, row_text: str, heading: str, value: str) -> None:
    """Type a value into a cell, and wait until the table shows it."""
    type_in_cell(page, grid, row_text, heading, value)
    wait_for_rows(
        page,
        grid,
        lambda rows: any(row_text in r and value in r for r in rows),
        f"{value!r} did not appear next to {row_text!r}",
    )
    page.wait_for_timeout(500)   # the table needs a moment to pass the edit on to the app
    settle(page)


def save_problem(page):
    """Whatever the app shows when a save goes wrong."""
    wording = re.compile(r"error|fail|could not|couldn't|locked|busy|try again", re.I)
    return page.locator("[data-testid=stException]").or_(
        page.locator("[data-testid=stAlert]").filter(has_text=wording)
    )
