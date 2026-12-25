"""
Shared helpers for the test suite. Run it from the project folder:

    python -m pytest tests                              everything, a few minutes
    python -m pytest tests --ignore tests/test_dashboard.py    no browser, seconds

* `statement(...)` writes a DBS/POSB export from plain rows.
* `new_database(...)` and `import_statement(...)` run the app's own import code
  without a browser.
* `Dashboard` drives the running app the way a person would: it reads what is
  on the screen and clicks, types and uploads.
"""

import contextlib
import csv
import io
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

HEADINGS = [
    "Transaction Date",
    "Description",
    "Withdrawal Amount",
    "Deposit Amount",
    "Transaction Code",
]

WAIT = 20  # seconds to wait for the screen to show something
expect.set_options(timeout=WAIT * 1000)

# Three months of one household, small enough to add up by hand.
#
#            all money out   money in    spending without transfers
#   January       14.49      3,000.00    14.49  = 4.50 + 9.99
#   February      46.25      3,015.00     6.25  (40.00 went to JOHN TAN)
#   March        200.00          0.00   100.00  = 20.00 + 80.00 (100.00 was cash)
#   Together     260.74      6,015.00   120.74
HOUSEHOLD = [
    ("05/01/2025", "KOPITIAM", "4.50", "", "POS"),                                    # Food & Drink
    ("05/01/2025", "GOOGLE*YOUTUBEPREMIUM G. SGP 04JAN 5264-7110", "9.99", "", "MST"),  # Subscriptions
    ("31/01/2025", "SALARY CREDIT", "", "3000.00", "IBG"),                            # Income
    ("01/02/2025", "KOPITIAM", "6.25", "", "POS"),                                    # Food & Drink
    ("14/02/2025", "JOHN TAN", "40.00", "", "ICT"),                                   # PayNow & FAST
    ("15/02/2025", "JOHN TAN", "", "15.00", "ICT"),                                   # Income
    ("28/02/2025", "SALARY CREDIT", "", "3000.00", "IBG"),                            # Income
    ("03/03/2025", "CASH BUGIS", "100.00", "", "AWL"),                                # Cash Withdrawals
    ("05/03/2025", "MR. MYSTERY", "20.00", "", ""),                                   # Uncategorised
    ("31/03/2025", "AIA PREMIUM", "80.00", "", "AIA"),                                # Insurance
]


# --------------------------------------------------------------------------
# Statements and databases
# --------------------------------------------------------------------------

def statement(*rows, headings=HEADINGS) -> bytes:
    """A CSV export. Each row is (date, description, withdrawal, deposit, code)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(headings)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def new_database(db_path, content: bytes) -> str:
    """Create a database that holds the bank's codes and only these transactions."""
    from core.bootstrap import ensure_database

    source = Path(db_path).with_suffix(".source.csv")
    source.write_bytes(content)
    assert ensure_database(str(db_path), sample_csv=source) is True
    return str(db_path)


def import_statement(db_path, content: bytes) -> tuple[int, int]:
    """Import a statement into an existing database. Returns (added, skipped)."""
    from core.loader import build_code_cache, initialise_schema, load_transactions
    from core.transformer import extract, transform

    clean = transform(extract(io.BytesIO(content)))
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        initialise_schema(conn)
        result = load_transactions(conn, clean, build_code_cache(conn))
        conn.commit()
    return result


def transactions(db_path):
    """Every transaction as the dashboard loads it, never from its cache."""
    from dashboard.data import load_all_transactions

    load_all_transactions.clear()
    return load_all_transactions(str(db_path))


def everything(db_path) -> list[str]:
    """The whole database as text, to check that nothing in it has changed."""
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        return list(conn.iterdump())


def query(db_path, sql: str, *args) -> list[tuple]:
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        return conn.execute(sql, args).fetchall()


def stored(db_path) -> list[tuple]:
    """(date, amount to the cent, description) of every stored transaction."""
    return [
        (date, round(amount, 2), description)
        for date, amount, description in query(
            db_path,
            "SELECT transaction_date, amount, description FROM Transactions "
            "ORDER BY transaction_date, transaction_id",
        )
    ]


# --------------------------------------------------------------------------
# Running the dashboard
# --------------------------------------------------------------------------

@contextlib.contextmanager
def serve(db_path, log_path):
    """Start the dashboard on this database, and yield its address."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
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
            for _ in range(120):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1)
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                raise RuntimeError("The dashboard did not start")
            yield f"http://127.0.0.1:{port}"
        finally:
            server.terminate()
            server.wait(timeout=15)


def eventually(read, expected, timeout: float = WAIT):
    """Wait until read() gives the expected value. Fail with the last value seen."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            value = read()
        except LookupError as problem:
            value = f"nothing yet: {problem}"
        if value == expected:
            return
        if time.monotonic() > deadline:
            assert value == expected
        time.sleep(0.1)


_COUNT_RUNS = """() => {
    const app = document.querySelector('[data-testid="stApp"]');
    window.__finishedRuns = 0;
    new MutationObserver(() => {
        if (app.getAttribute('data-test-script-state') === 'notRunning') window.__finishedRuns++;
    }).observe(app, {attributes: true, attributeFilter: ['data-test-script-state']});
}"""

_READ_CHARTS = """() => {
    const plain = s => (s || '').replace(/<[^>]*>/g, '');
    return [...document.querySelectorAll('[data-testid="stPlotlyChart"] .js-plotly-plot')].map(g => ({
        title: plain(g.layout && g.layout.title && g.layout.title.text),
        note: ((g.layout && g.layout.annotations) || []).map(a => plain(a.text)).join(' '),
        traces: (g._fullData || []).map(t => ({
            name: t.name || '',
            sideways: t.orientation === 'h',
            x: Array.from(t.x || []),
            y: Array.from(t.y || []),
            text: Array.isArray(t.text) ? t.text : [],
        })),
    }));
}"""


class Dashboard:
    """What a person can see and do on the dashboard."""

    def __init__(self, page, url: str):
        page.set_default_timeout(WAIT * 1000)
        self.page = page
        self.url = url
        self.sidebar = page.get_by_test_id("stSidebar")
        self.main = page.get_by_test_id("stMain")

    # ---- opening and waiting

    def open(self) -> "Dashboard":
        self.page.goto(self.url)
        self._ready()
        return self

    def reload(self) -> None:
        self.page.reload()
        self._ready()

    def _ready(self) -> None:
        expect(self.page.get_by_text("Personal Finance Tracker")).to_be_visible(timeout=30_000)
        self._idle()
        self.page.evaluate(_COUNT_RUNS)

    def _idle(self) -> None:
        """Wait until the app has been still for a moment.

        Saving makes it run twice in a row, and tables are drawn again after the
        second run, so one look between the two would not be enough.
        """
        app = self.page.get_by_test_id("stApp")
        deadline = time.monotonic() + 30
        still = 0
        while still < 4:
            still = still + 1 if app.get_attribute("data-test-script-state") == "notRunning" else 0
            assert time.monotonic() < deadline, "the dashboard is still busy after 30 seconds"
            self.page.wait_for_timeout(60)

    @contextlib.contextmanager
    def rerun(self):
        """Do something that makes the app run again, and wait until it has finished."""
        before = self.page.evaluate("window.__finishedRuns")
        yield
        self.page.wait_for_function(
            "before => window.__finishedRuns > before", arg=before, timeout=30_000
        )
        self._idle()

    # ---- reading the screen

    def crashes(self) -> list[str]:
        """Python errors shown on the page."""
        return self.page.get_by_test_id("stException").all_inner_texts()

    def messages(self, kind: str = "") -> str:
        """The text of the coloured boxes. Kind: Success, Warning, Error or all."""
        boxes = self.page.locator(f'[data-testid^="stAlertContent{kind}"]').all_inner_texts()
        return " | ".join(" ".join(text.split()) for text in boxes)

    def expect_message(self, kind: str, text: str) -> None:
        box = self.page.locator(f'[data-testid="stAlertContent{kind}"]').filter(has_text=text)
        expect(box).to_be_visible()

    def top_row(self) -> dict[str, str]:
        found = {}
        for box in self.main.get_by_test_id("stMetric").all():
            label = box.get_by_test_id("stMetricLabel").inner_text()
            name = "".join(c for c in label if c.isalpha() or c == " ").strip()
            found[name] = box.get_by_test_id("stMetricValue").inner_text().strip()
        return found

    def charts(self) -> dict[str, dict]:
        """Every chart on the page by title. Money is rounded to the cent."""
        found = {}
        self.bar_texts = {}
        for chart in self.page.evaluate(_READ_CHARTS):
            traces = {}
            for t in chart["traces"]:
                labels, values = (t["y"], t["x"]) if t["sideways"] else (t["x"], t["y"])
                traces[t["name"]] = {
                    str(label)[:10] if "T00:00" in str(label) else label: round(value, 2)
                    for label, value in zip(labels, values, strict=True)
                }
            found[chart["title"] or chart["note"]] = traces
            self.bar_texts[chart["title"]] = {
                label: text for t in chart["traces"] for label, text in zip(t["y"], t["text"])
            }
        return found

    def chart(self, title: str) -> dict:
        """One chart as {series: {label: value}}."""
        charts = self.charts()
        if title not in charts:
            raise LookupError(f"no chart called {title!r}, only {sorted(charts)}")
        return charts[title]

    def bars(self, title: str) -> dict:
        """One chart as {label: value}, with all its series together."""
        return {
            label: value for series in self.chart(title).values() for label, value in series.items()
        }

    def texts(self, title: str) -> dict[str, str]:
        """What is written beside each bar of a sideways chart."""
        self.chart(title)
        return self.bar_texts[title]

    def _grid(self, area) -> list[dict[str, str]]:
        """The rows of an editable table. It is drawn a moment after the page is ready."""
        table = area.locator('[data-testid="stDataFrame"] table').first
        table.wait_for(state="attached", timeout=WAIT * 1000)
        head, *body = table.evaluate(
            "t => [...t.querySelectorAll('tr')].map(r => [...r.children].map(c => c.textContent))"
        )
        # A table with no rows is drawn as one blank row.
        return [dict(zip(head, row, strict=True)) for row in body if any(row)]

    # ---- sidebar

    def upload(self, content: bytes, name: str = "statement.csv") -> None:
        """Choose a file and press the button that imports it."""
        with self.rerun():
            self.sidebar.locator('input[type="file"]').set_input_files(
                {"name": name, "mimeType": "text/csv", "buffer": content}
            )
        with self.rerun():
            self.sidebar.get_by_role("button", name="Process New Transactions").click()

    def _picker(self, label: str):
        return self.sidebar.get_by_test_id("stMultiSelect").filter(
            has=self.page.get_by_role("combobox", name=label, exact=True)
        )

    def picked(self, label: str) -> list[str]:
        """The months or categories that are selected."""
        return [t.strip() for t in self._picker(label).locator("div [data-tag]").all_inner_texts()]

    def unpick(self, label: str, *values: str) -> None:
        for value in values:
            with self.rerun():
                self._picker(label).get_by_role("button", name=f"Remove {value}", exact=True).click()

    def unpick_all(self, label: str) -> None:
        with self.rerun():
            self._picker(label).get_by_role("button", name="Clear all").click()

    def pick(self, label: str, value: str) -> None:
        self.sidebar.get_by_role("combobox", name=label, exact=True).click()
        with self.rerun():
            self.page.get_by_role("option", name=value, exact=True).click()
        self.page.keyboard.press("Escape")

    def switch(self, label: str) -> None:
        """Tick or untick a box in the sidebar."""
        with self.rerun():
            self.sidebar.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").click(
                position={"x": 8, "y": 10}
            )

    # ---- transaction log

    def open_log(self) -> None:
        self.main.get_by_text("Full Transaction Log").click()
        expect(self._log.locator('[data-testid="stDataFrame"] table')).to_have_count(1)

    @property
    def _log(self):
        return self.main.get_by_test_id("stExpander")

    def log(self) -> list[dict[str, str]]:
        """The rows on screen in the transaction log."""
        return self._grid(self._log)

    def search(self, text: str) -> None:
        box = self._log.get_by_placeholder("e.g. Grab")
        box.fill(text)
        with self.rerun():
            box.press("Enter")

    def export(self) -> list[dict[str, str]]:
        with self.page.expect_download() as download:
            self._log.get_by_role("button", name="Export to CSV").click()
        with open(download.value.path(), encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def _edit(self, area, row: int, column: str, text: str) -> None:
        """Go to a cell with the arrow keys, type over it and press Enter.

        With no text, the cell is emptied with the Delete key.
        """
        grid = area.locator('[data-testid="stDataFrame"]').first
        rows = grid.locator("tbody tr")
        columns = grid.locator("thead th").all_text_contents()
        cell = rows.nth(row).locator("td").nth(columns.index(column))

        grid.click(position={"x": 80, "y": 52})
        expect(rows.first.locator("td").first).to_have_attribute("aria-selected", "true")
        for _ in range(columns.index(column)):
            self.page.keyboard.press("ArrowRight")
        for _ in range(row):
            self.page.keyboard.press("ArrowDown")
        expect(cell).to_have_attribute("aria-selected", "true")

        with self.rerun():
            if text:
                self.page.keyboard.press("Enter")
                box = self.page.locator("#portal input").first
                box.fill(text)
                box.press("Enter")
            else:
                self.page.keyboard.press("Delete")

    def change_category(self, merchant: str, category: str) -> None:
        """Pick another category on the merchant's first row. This does not save it."""
        row = [r["Merchant"] for r in self.log()].index(merchant)
        self._edit(self._log, row, "Category", category)

    def save_categories(self) -> None:
        with self.rerun():
            self._log.get_by_role("button", name="Save Category Updates").click()

    # ---- budgets

    @property
    def _budgets(self):
        return self.main.locator('[data-testid="stElementContainer"]').filter(
            has=self.page.locator('[data-testid="stDataFrame"]')
        ).last

    def budgets(self) -> dict[str, str]:
        """The limits on screen by category."""
        return {r["Category"]: r["Monthly Limit (SGD)"] for r in self._grid(self._budgets)}

    def set_budget(self, category: str, limit: str) -> None:
        """Type a limit. This does not save it."""
        self._edit(self._budgets, list(self.budgets()).index(category), "Monthly Limit (SGD)", limit)

    def save_budgets(self) -> None:
        with self.rerun():
            self.main.get_by_role("button", name="Save Budget Limits").click()
