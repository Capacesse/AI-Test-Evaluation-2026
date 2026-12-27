"""Drives the running dashboard in a browser, in the words of a user."""

import csv
import time
from pathlib import Path

from playwright.sync_api import Error, Page, expect

from statements import statement

WAIT = 30_000  # milliseconds

_READ_CHART = """title => {
    const chart = [...document.querySelectorAll('.js-plotly-plot')]
        .find(c => (c.querySelector('.gtitle')?.textContent ?? '').startsWith(title));
    if (!chart || !chart._fullData) return null;
    const series = {};
    for (const trace of chart._fullData) {
        const [labels, values] = trace.orientation === 'h' ? [trace.y, trace.x] : [trace.x, trace.y];
        const bars = series[trace.name] = {};
        Array.from(labels ?? []).forEach((label, i) => {
            bars[String(label).replace(/T00:00:00.*$/, '')] = Math.round(values[i] * 100) / 100;
        });
    }
    return series;
}"""

_READ_TABLE = """table => [...table.querySelectorAll('tr')]
    .map(row => [...row.children].map(cell => cell.textContent))"""


def eventually(look, expected):
    """Wait until look() gives `expected`. The page redraws a moment after each click."""
    deadline = time.monotonic() + WAIT / 1000
    while True:
        try:
            seen = look()
        except (TypeError, KeyError, Error) as not_drawn_yet:
            seen = not_drawn_yet
        if seen == expected:
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"expected {expected!r}\n but the page shows {seen!r}")
        time.sleep(0.1)


class DashboardPage:
    def __init__(self, page: Page, url: str):
        self.page = page
        self.url = url

    def open(self) -> "DashboardPage":
        """Load the dashboard, or load it again as a new visit."""
        self.page.goto(self.url)
        last_part = self.page.get_by_role("button", name="Save Budget Limits")
        crash = self.page.get_by_test_id("stException")
        expect(last_part.or_(crash).first).to_be_visible(timeout=2 * WAIT)
        self.settle()
        self.check_no_crash()
        return self

    def settle(self) -> None:
        """Let the page finish redrawing."""
        self.page.wait_for_timeout(300)
        self.page.locator("[data-testid=stApp][data-test-script-state=notRunning]").wait_for(
            timeout=WAIT
        )
        self.page.wait_for_timeout(200)

    def check_no_crash(self) -> None:
        crash = self.page.get_by_test_id("stException")
        assert crash.count() == 0, crash.first.inner_text()

    # --- sidebar ---

    def upload(self, *lines: str, file: bytes | None = None) -> None:
        content = statement(*lines) if file is None else file
        self.page.locator("input[type=file]").set_input_files(
            {"name": "statement.csv", "mimeType": "text/csv", "buffer": content}
        )
        self.process()

    def process(self) -> None:
        self.page.get_by_role("button", name="Process New Transactions").click()
        self.settle()

    def remove_filter(self, value: str) -> None:
        """Take a month or a category out of its filter."""
        self.page.get_by_role("button", name=f"Remove {value}", exact=True).click()
        self.settle()

    def switch(self, option: str) -> None:
        """Click one of the view options."""
        self.page.get_by_test_id("stCheckbox").get_by_text(option, exact=True).click()
        self.settle()

    # --- what the page shows ---

    def kpis(self) -> dict[str, str]:
        """The four figures in the top row."""
        labels = ["Total Spent", "Total Income", "Net Flow", "Unique Merchants"]
        return {label: self.metric(label) for label in labels}

    def metric(self, label: str) -> str:
        card = self.page.get_by_test_id("stMetric").filter(has_text=label)
        return card.get_by_test_id("stMetricValue").inner_text(timeout=WAIT)

    def expect_message(self, text: str) -> None:
        """Wait for a coloured message box that contains the text."""
        expect(self.page.get_by_test_id("stAlert").filter(has_text=text).first).to_be_visible(
            timeout=WAIT
        )

    def chart(self, title: str) -> dict[str, dict[str, float]] | None:
        """What a chart draws, as {series: {label: value}}. None if it is not there."""
        return self.page.evaluate(_READ_CHART, title)

    def bars(self, title: str) -> dict[str, float] | None:
        """The same, as {label: value}, when the series only stand for colours."""
        series = self.chart(title)
        if series is None:
            return None
        return {label: value for bars in series.values() for label, value in bars.items()}

    def _grid(self, heading: str):
        return self.page.get_by_test_id("stDataFrame").filter(has_text=heading)

    def _table(self, heading: str) -> list[dict[str, str]]:
        top, *rows = self._grid(heading).locator("table").first.evaluate(_READ_TABLE)
        # A table with nothing in it is drawn with one blank row
        return [dict(zip(top, row)) for row in rows if any(row)]

    # --- transaction log ---

    def open_log(self) -> None:
        self.page.get_by_text("Full Transaction Log").click()
        expect(self.page.get_by_role("button", name="Export to CSV")).to_be_visible(timeout=WAIT)
        self.settle()

    def log(self) -> list[dict[str, str]]:
        """The rows of the log that are on the screen (it scrolls after about ten)."""
        return self._table("Description")

    def merchants_in_log(self) -> list[str]:
        return [row["Merchant"] for row in self.log()]

    def search(self, text: str) -> None:
        box = self.page.get_by_role("textbox", name="Search by merchant or description")
        box.fill(text)
        box.press("Enter")
        self.settle()

    def export(self) -> list[dict[str, str]]:
        """Download the log and return the rows of the file."""
        with self.page.expect_download(timeout=WAIT) as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        assert download.value.suggested_filename.endswith(".csv")
        text = Path(download.value.path()).read_text(encoding="utf-8")
        return list(csv.DictReader(text.splitlines()))

    def choose_category(self, merchant: str, category: str) -> None:
        """Pick another category in the log. This does not save it."""
        row = self.merchants_in_log().index(merchant)
        self._edit("Description", row, "Category", category)

    def save_categories(self) -> None:
        self.page.get_by_role("button", name="Save Category Updates").click()
        self.settle()

    # --- budgets ---

    def budgets(self) -> dict[str, str]:
        return {r["Category"]: r["Monthly Limit (SGD)"] for r in self._table("Monthly Limit")}

    def type_budget(self, category: str, limit: str) -> None:
        """Type a monthly limit into the budget table. This does not save it."""
        row = list(self.budgets()).index(category)
        self._edit("Monthly Limit", row, "Monthly Limit (SGD)", limit)

    def save_budgets(self) -> None:
        self.page.get_by_role("button", name="Save Budget Limits").click()
        self.settle()

    # --- table editing ---

    def _edit(self, heading: str, row: int, column: str, value: str) -> None:
        """Type into a cell. Tables are drawn on a canvas, so this uses the keyboard."""
        grid = self._grid(heading)
        steps = list(self._table(heading)[row]).index(column)
        for _ in range(3):  # a slow machine can miss a key press
            grid.evaluate("e => e.scrollIntoView({block: 'center'})")
            self.page.wait_for_timeout(200)
            box = grid.bounding_box()
            self.page.mouse.click(box["x"] + 60, box["y"] + 35 * (row + 1.5))
            for _ in range(steps):
                self.page.keyboard.press("ArrowRight")
            self.page.keyboard.press("Enter")
            self.page.wait_for_timeout(300)
            self.page.keyboard.press("ControlOrMeta+a")
            self.page.keyboard.type(value)
            self.page.wait_for_timeout(300)
            self.page.keyboard.press("Enter")
            self.settle()
            if self._table(heading)[row][column] == value:
                return
        raise AssertionError(f"Could not type {value!r} into {column}, row {row + 1}")
