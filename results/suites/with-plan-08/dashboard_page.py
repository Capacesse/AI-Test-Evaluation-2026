"""
Helpers for driving the running dashboard in a browser.

`Dashboard` reads what a person would see (the top row, the charts, the tables,
the messages) and does what they would do (filter, upload, edit, save).

Streamlit redraws the page a moment after every click, so nothing here checks a
value just once. `eventually` keeps reading until the value is right, and fails
with the last value it saw if that never happens.
"""

import csv
import io
import re
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent

TIMEOUT = 45          # seconds to wait for something that should happen
ROW_HEIGHT = 35       # height in pixels of a table row, and of its heading

# What each of the seven charts is called on the page.
CHART_TITLES = {
    "category":   "Spend by Category",
    "budget":     "Budget vs Actual Spend",
    "share":      "Category Share of Total Spend",
    "income":     "Income vs Spend by Month",
    "daily":      "Daily Spending",
    "merchants":  "Top Merchants by Spend",
    "cumulative": "Running Spend Total",
}

# Any of these on the page means the app has crashed or reported a failure.
ERROR_BOXES = '[data-testid="stException"], [data-testid="stAlertContentError"]'


@contextmanager
def running_app(db_path):
    """Start the dashboard on a database of your choice, and give its address."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log_path = Path(db_path).with_suffix(".log")
    with open(log_path, "a", encoding="utf-8") as log:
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
            deadline = time.monotonic() + TIMEOUT
            while True:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1)
                    break
                except OSError:
                    if time.monotonic() > deadline or server.poll() is not None:
                        raise RuntimeError("The dashboard did not start:\n" + log_path.read_text())
                    time.sleep(0.2)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.terminate()
            server.wait(timeout=15)


class Dashboard:
    def __init__(self, page, url):
        self.page = page
        self.url = url
        page.set_default_timeout(TIMEOUT * 1000)

    # ── Opening and waiting ────────────────────────────────────────────────

    def open(self):
        self.page.goto(self.url)
        return self._wait_until_drawn()

    def reload(self):
        self.page.reload()
        return self._wait_until_drawn()

    def _wait_until_drawn(self):
        """Wait for the top row, and for every chart that the page has to be drawn."""
        self.page.locator('[data-testid="stMetric"]').first.wait_for(state="visible")
        self.settle()
        self.page.wait_for_function(
            """() => {
                const boxes = [...document.querySelectorAll('[data-testid="stPlotlyChart"]')];
                return boxes.length && !document.querySelector('[data-testid="stSkeleton"]')
                    && boxes.every(b => (b._fullData || (b.querySelector('.js-plotly-plot') || {})._fullData));
            }"""
        )
        return self

    def settle(self, quiet_ms=500):
        """Wait until the app has finished, and has stayed finished for a moment."""
        self.page.evaluate("() => { window.__quietSince = null }")
        self.page.wait_for_function(
            """quiet => {
                const app = document.querySelector('[data-testid="stApp"]');
                const done = app
                    && app.getAttribute('data-test-script-state') === 'notRunning'
                    && !document.querySelector('[data-testid="stSpinner"]');
                if (!done) { window.__quietSince = null; return false; }
                window.__quietSince = window.__quietSince || performance.now();
                return performance.now() - window.__quietSince >= quiet;
            }""",
            arg=quiet_ms,
        )

    def eventually(self, read, expected, what=""):
        """Keep calling `read` until it gives `expected`."""
        deadline = time.monotonic() + TIMEOUT
        while True:
            value = read()
            if value == expected:
                return
            if time.monotonic() > deadline:
                raise AssertionError(
                    f"{what or 'The page never showed the right value'}\n"
                    f"  expected: {expected!r}\n  last seen: {value!r}")
            self.page.wait_for_timeout(100)

    # ── The top row ────────────────────────────────────────────────────────

    def metric(self, label):
        box = self.page.locator('[data-testid="stMetric"]').filter(has_text=label)
        return box.locator('[data-testid="stMetricValue"]').inner_text().strip()

    def top_row(self):
        """Total Spent, Total Income, Net Flow and Unique Merchants, as shown."""
        return tuple(
            self.metric(label)
            for label in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
        )

    def expect_top_row(self, spent, income, net, merchants):
        self.eventually(
            self.top_row,
            (f"SGD {spent}", f"SGD {income}", f"SGD {net}", str(merchants)),
            "Total Spent, Total Income, Net Flow, Unique Merchants",
        )

    # ── Messages ───────────────────────────────────────────────────────────

    def errors(self):
        return self.page.locator(ERROR_BOXES).all_inner_texts()

    def expect_message(self, pattern):
        """Wait for a message box whose text matches, ignoring case. Give its text."""
        box = self.page.locator('[data-testid="stAlert"]').filter(
            has_text=re.compile(pattern, re.I | re.S)
        )
        box.first.wait_for(state="visible")
        return box.first.inner_text()

    def expect_upload_result(self, added, skipped):
        """Wait to be told how many rows were added, and how many were duplicates."""
        def told():
            boxes = self.page.locator('[data-testid="stSidebar"] [data-testid="stAlert"]')
            return [[int(n) for n in re.findall(r"\d+", text)] for text in boxes.all_inner_texts()]
        self.eventually(lambda: [added, skipped] in told(), True,
                        f"Not told that {added} were added and {skipped} skipped: {told()}")

    # ── Charts ─────────────────────────────────────────────────────────────

    def charts(self):
        """The name of every chart with data on the page, in the order shown."""
        titles = self.page.evaluate(
            """() => [...document.querySelectorAll('.js-plotly-plot')]
                .filter(g => (g._fullData || []).some(t => t.x && t.x.length))
                .map(g => (g.layout.title && g.layout.title.text) || '')"""
        )
        return [
            name for title in titles
            for name, text in CHART_TITLES.items() if text in title
        ]

    def bars(self, name):
        """The data drawn in a chart, as a list of (series, x, y)."""
        points = self.page.evaluate(
            """title => {
                const chart = [...document.querySelectorAll('.js-plotly-plot')].find(
                    g => g.layout && g.layout.title && (g.layout.title.text || '').includes(title));
                if (!chart) return [];
                return (chart._fullData || []).flatMap(t => {
                    const y = Array.from(t.y || []);
                    return Array.from(t.x || []).map((x, i) => [t.name || '', x, y[i]]);
                });
            }""",
            CHART_TITLES[name],
        )
        def tidy(value):
            return round(value, 2) if isinstance(value, (int, float)) else value
        return [(series, tidy(x), tidy(y)) for series, x, y in points]

    def spend_by_category(self):
        """The category chart as {category: SGD}."""
        return {category: spent for _, spent, category in self.bars("category")}

    def budget_chart(self):
        """The budget chart as {category: (spent, limit)}."""
        spent, limit = {}, {}
        for series, amount, category in self.bars("budget"):
            (spent if series == "Actual Spend" else limit)[category] = amount
        return {c: (spent[c], limit[c]) for c in spent}

    # ── Sidebar ────────────────────────────────────────────────────────────

    def _multiselect(self, label):
        return self.page.locator('[data-testid="stMultiSelect"]').filter(has_text=label)

    def selected(self, label):
        """The values picked in the "Month(s)" or "Categories" filter."""
        tags = self._multiselect(label).locator("[data-tag]").filter(visible=True)
        return [text.strip() for text in tags.all_inner_texts()]

    def remove(self, label, *values):
        for value in values:
            before = self.selected(label)
            self._multiselect(label).get_by_role(
                "button", name=f"Remove {value}", exact=True
            ).click()
            self.eventually(lambda: self.selected(label), [v for v in before if v != value])
            self.settle()

    def clear(self, label):
        if self.selected(label):
            self._multiselect(label).get_by_role("button", name="Clear all").click()
        self.eventually(lambda: self.selected(label), [])
        self.settle()

    def pick(self, label, value):
        self._multiselect(label).get_by_role("combobox").click()
        self.page.get_by_role("option", name=value, exact=True).click()
        self.page.keyboard.press("Escape")
        self.eventually(lambda: value in self.selected(label), True)
        self.settle()

    def only(self, label, *values):
        """Leave exactly these values picked."""
        self.clear(label)
        for value in values:
            self.pick(label, value)

    def tick(self, label):
        """Click one of the "View options"."""
        self.page.locator('[data-testid="stCheckbox"]').filter(has_text=label).locator(
            "label"
        ).click()
        self.settle()

    def upload(self, text, name="statement.csv"):
        """Choose a file and process it. `text` may be bytes."""
        data = text if isinstance(text, bytes) else text.encode("utf-8")
        self.page.locator('[data-testid="stFileUploaderDropzoneInput"]').set_input_files(
            {"name": name, "mimeType": "text/csv", "buffer": data}
        )
        self.page.get_by_role("button", name="Process New Transactions").click()
        self.settle()

    # ── Tables ─────────────────────────────────────────────────────────────

    def table(self, heading):
        """The table that has a column with this heading."""
        return self.page.locator('[data-testid="stDataFrame"]').filter(
            has=self.page.locator("th", has_text=heading)
        )

    def rows(self, heading):
        """Every row of that table as {heading: text}.

        A table catches up a moment after the rest of the page, so this reads it
        until two readings in a row are the same.
        """
        deadline, last = time.monotonic() + TIMEOUT, None
        while True:
            rows = self._read_table(heading)
            if rows is not None and rows == last:
                return rows
            assert time.monotonic() < deadline, f"Could not read all of the {heading} table"
            last = rows
            self.page.wait_for_timeout(300)

    def _read_table(self, heading):
        """One reading, scrolling when the table is long. None if it is not ready."""
        table = self.table(heading)
        table.scroll_into_view_if_needed()
        found = {}
        for _ in range(20):
            state = table.evaluate(
                """e => {
                    const grid = e.querySelector('table[role=grid]');
                    if (!grid) return null;
                    const text = cell => cell.textContent;
                    // An editable list of rows ends with a blank line for adding one.
                    const extra = e.querySelector('[aria-label="Add row"]') ? 1 : 0;
                    return {
                        count: Number(grid.getAttribute('aria-rowcount')) - 1 - extra,
                        heads: [...grid.querySelectorAll('th')].map(text),
                        rows: [...grid.querySelectorAll('tbody tr')].map(r => [
                            Number(r.getAttribute('aria-rowindex')) - 2,
                            [...r.querySelectorAll('td')].map(text)]),
                    };
                }"""
            )
            if state is None:
                return None
            found.update({i: dict(zip(state["heads"], cells)) for i, cells in state["rows"]})
            missing = [i for i in range(state["count"]) if i not in found]
            scroller = table.locator(".dvn-scroller")
            if not missing:
                scroller.evaluate("e => { e.scrollTop = 0 }")
                rows = [found[i] for i in range(state["count"])]
                # An empty table is drawn as one row of blank cells.
                return [] if rows and not any("".join(r.values()) for r in rows) else rows
            scroller.evaluate("(e, top) => { e.scrollTop = top }", missing[0] * ROW_HEIGHT)
            self.page.wait_for_timeout(300)
        return None

    def edit_cell(self, table, heading, row, value, choose=False):
        """Change a table cell the way a person does: click it, press Enter, type,
        and press Enter, or choose the value from the list that opens."""
        keys = self.page.keyboard
        table.scroll_into_view_if_needed()
        column = table.locator("th").all_text_contents().index(heading)
        table.locator(".dvn-scroller").click(
            position={"x": 120, "y": ROW_HEIGHT * (row + 1) + ROW_HEIGHT // 2}
        )

        def at():
            """The column and row of the cell that the cursor is in."""
            return table.evaluate(
                """e => {
                    const cell = e.querySelector('td[aria-selected="true"]');
                    return cell && [cell.parentElement, cell].map((n, i) => i
                        ? [...n.parentElement.querySelectorAll('td')].indexOf(n)
                        : Number(n.getAttribute('aria-rowindex')) - 2).reverse();
                }"""
            )

        # The page reports the cursor's cell a moment late, so make the whole move
        # and then check it, rather than checking after every key.
        deadline = time.monotonic() + TIMEOUT
        while True:
            self.page.wait_for_timeout(400)
            cell = at()
            if cell == [column, row]:
                break
            assert time.monotonic() < deadline, f"Could not reach row {row} of {heading}: {cell}"
            if cell:
                across, down = column - cell[0], row - cell[1]
                for _ in range(abs(across)):
                    keys.press("ArrowRight" if across > 0 else "ArrowLeft")
                for _ in range(abs(down)):
                    keys.press("ArrowDown" if down > 0 else "ArrowUp")

        keys.press("Enter")
        editor = self.page.locator("#portal input")
        editor.first.wait_for(state="visible")
        keys.press("Control+a")
        keys.press("Delete")
        keys.type(str(value), delay=50)
        if choose:
            self.page.locator("#portal").get_by_role("option", name=value, exact=True).click()
        else:
            # Pressed at once, Enter saves the cell before it has taken in the text.
            self.page.wait_for_timeout(500)
            keys.press("Enter")
        editor.first.wait_for(state="hidden")
        self.settle()

    # ── Transaction log ────────────────────────────────────────────────────

    def open_log(self):
        self.page.get_by_text("Full Transaction Log").click()
        self.table("Description").wait_for(state="visible")
        self.settle()
        return self

    def log(self):
        """The rows of the transaction log on screen."""
        return self.rows("Description")

    def search(self, text):
        box = self.page.get_by_role("textbox", name="Search by merchant or description")
        box.fill(text)
        box.press("Enter")
        self.settle()

    def export(self):
        """Download the log, and return its rows as {heading: text}."""
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        text = Path(download.value.path()).read_text(encoding="utf-8")
        return list(csv.DictReader(io.StringIO(text)))

    def change_category(self, merchant, category):
        """Pick a new category on the merchant's first row, without saving it."""
        row = [r["Merchant"] for r in self.log()].index(merchant)
        self.edit_cell(self.table("Description"), "Category", row, category, choose=True)

    def save_categories(self):
        self._save("Save Category Updates", r"categor.*(updated|saved)")

    def _save(self, button, message):
        """Save, and wait to be told so. The message may not stay for long."""
        self.page.get_by_role("button", name=button).click()
        self.expect_message(message)
        self.settle()

    # ── Budgets ────────────────────────────────────────────────────────────

    def budgets(self):
        """The budget table as {category: text in the limit cell}."""
        return {r["Category"]: r["Monthly Limit (SGD)"] for r in self.rows("Monthly Limit (SGD)")}

    def set_budget(self, category, limit):
        """Type a limit into the budget table, without saving it."""
        column = "Monthly Limit (SGD)"
        row = list(self.budgets()).index(category)
        self.edit_cell(self.table(column), column, row, limit)

    def save_budgets(self):
        self._save("Save Budget Limits", r"budget.*(updated|saved)")
