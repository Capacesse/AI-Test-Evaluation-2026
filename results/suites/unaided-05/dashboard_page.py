"""Reads and drives the running dashboard the way its owner would.

Charts and tables are read by their numbers, not by their titles, colours or
position, so restyling the page does not break the tests.
"""

import csv
import io
import re
import time

from playwright.sync_api import TimeoutError as NotShown

WAIT_SECONDS = 30
OPEN_SECONDS = 60
EDIT_PAUSE_MS = 700  # Tables send what was typed in them after a short pause

_READ_CHARTS = """
() => [...document.querySelectorAll('.js-plotly-plot')].map(chart =>
    (chart._fullData || []).map(series => {
        const sideways = series.orientation === 'h';
        return {
            name: series.name || '',
            labels: Array.from((sideways ? series.y : series.x) || []),
            values: Array.from((sideways ? series.x : series.y) || []),
            captions: Array.isArray(series.text) ? series.text : [],
        };
    }))
"""

_READ_GRID = """
table => {
    const cells = row => [...row.children].map(cell => cell.textContent);
    const names = cells(table.querySelector('thead tr'));
    return [...table.querySelectorAll('tbody tr')].map(row =>
        Object.fromEntries(cells(row).map((text, i) => [names[i], text])));
}
"""


def number(text):
    """The number in a text such as "SGD -1,234.50"."""
    return float(re.sub(r"[^\d.-]", "", text))


class Dashboard:
    def __init__(self, page, url):
        self.page = page
        self.url = url

    def open(self):
        """Load the page afresh, as a new visit, down to its last button."""
        self.page.goto(self.url)
        for part in (
            self.page.get_by_text("Total Spent").first,
            self.page.get_by_role("button", name=re.compile("save budget", re.I)),
        ):
            part.wait_for(timeout=OPEN_SECONDS * 1000)
        return self

    def eventually(self, read, expected):
        """Wait for the page to catch up, then check what `read` returns."""
        deadline = time.monotonic() + WAIT_SECONDS
        seen = read()
        while seen != expected and time.monotonic() < deadline:
            self.page.wait_for_timeout(150)
            seen = read()
        assert seen == expected, f"Expected {expected}, but the page shows {seen}"

    def press(self, name):
        """Press the button whose text contains `name`."""
        button = self.page.get_by_role("button", name=re.compile(name, re.I))
        button.press("Enter", timeout=WAIT_SECONDS * 1000)

    # --- The top row and the messages ---

    def top_row(self):
        def value(label):
            card = self.page.get_by_test_id("stMetric").filter(has_text=label)
            return number(card.get_by_test_id("stMetricValue").inner_text())

        return {
            label: value(label)
            for label in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
        }

    def messages(self, kind=""):
        """Texts of the message boxes. `kind` is Success, Warning or Error."""
        boxes = self.page.locator(f'[data-testid^="stAlertContent{kind}"]')
        return boxes.all_inner_texts()

    def wait_for_message(self, kind, already_there=()):
        """The next message of this kind that is not in `already_there`."""
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            new = [text for text in self.messages(kind) if text not in already_there]
            if new:
                return new[0]
            self.page.wait_for_timeout(100)
        raise AssertionError(f"No {kind} message was shown. On the page: {self.messages()}")

    def crash(self):
        return self.page.get_by_test_id("stException").all_inner_texts()

    # --- The sidebar ---

    def upload(self, content, name="statement.csv"):
        data = content if isinstance(content, bytes) else content.encode()
        self.page.locator('input[type="file"]').set_input_files(
            files=[{"name": name, "mimeType": "text/csv", "buffer": data}]
        )
        self.page.get_by_test_id("stFileUploader").get_by_text(name).first.wait_for()
        self.press("process")

    def leave_out(self, *choices):
        """Take months or categories out of the sidebar filters."""
        for choice in choices:
            remove = self.page.get_by_role("button", name=f"Remove {choice}", exact=True)
            remove.click()
            remove.wait_for(state="detached")

    def switch_on(self, words):
        box = self.page.get_by_test_id("stCheckbox").filter(has_text=re.compile(words, re.I))
        box.locator("label").click()

    # --- The charts ---

    def charts(self):
        """Every chart as {series name: {label: value}}. Empty bars are left out."""
        return [
            {
                _series_name(series["name"]): {
                    _label(label): round(value, 2)
                    for label, value in zip(series["labels"], series["values"])
                    if value
                }
                for series in chart
            }
            for chart in self.page.evaluate(_READ_CHARTS)
        ]

    def chart_totals(self):
        """Every chart as {label: value}, adding up series that share a label."""
        totals = []
        for chart in self.charts():
            total = {}
            for points in chart.values():
                for label, value in points.items():
                    total[label] = round(total.get(label, 0) + value, 2)
            totals.append(total)
        return totals

    def bar_captions(self):
        """(caption, value) for each bar that has a caption written on it."""
        return [
            (caption, value)
            for chart in self.page.evaluate(_READ_CHARTS)
            for series in chart
            for caption, value in zip(series["captions"], series["values"])
        ]

    def expect_chart(self, points):
        """One of the charts must show exactly these values."""
        self._expect_in(self.chart_totals, points)

    def expect_two_series_chart(self, **series):
        self._expect_in(self.charts, series)

    def _expect_in(self, read, expected):
        deadline = time.monotonic() + WAIT_SECONDS
        shown = read()
        while expected not in shown and time.monotonic() < deadline:
            self.page.wait_for_timeout(150)
            shown = read()
        assert expected in shown, f"Expected a chart with {expected}, but they show {shown}"

    # --- The transaction log ---

    @property
    def log(self):
        return self.page.get_by_test_id("stExpander").filter(has_text="Transaction Log")

    def open_log(self):
        if self.log.locator("details").get_attribute("open") is None:
            self.log.locator("summary").click()
        self.log.locator("canvas table").first.wait_for(state="attached")

    def log_rows(self):
        """The rows on screen, as dictionaries keyed by column heading."""
        rows = self.log.locator("canvas table").first.evaluate(_READ_GRID)
        return [row for row in rows if any(row.values())]  # An empty table has a blank row

    def log_column(self, column):
        return sorted(row[column] for row in self.log_rows())

    def search(self, text):
        box = self.log.get_by_role("textbox").first
        box.fill(text)
        box.press("Enter")

    def export_log(self):
        with self.page.expect_download() as download:
            self.press("export")
        with open(download.value.path(), encoding="utf-8-sig", newline="") as file:
            return list(csv.DictReader(io.StringIO(file.read())))

    def choose_category(self, merchant, category):
        """Pick a category for the first row of this merchant, without saving."""
        row = [r["Merchant"] for r in self.log_rows()].index(merchant)
        self._go_to_cell(self.log, "Category", row)
        self.page.keyboard.press("Enter")
        self.page.locator("#portal input").first.wait_for(state="attached")
        self.page.keyboard.type(category)
        self.page.get_by_role("option", name=category).first.wait_for()
        self.page.keyboard.press("Enter")
        self._edit_received()

    def merchants_to_review(self):
        """Merchants in the list of uncategorised transactions."""
        found = self.page.locator("canvas table").evaluate_all(
            "tables => tables.map(" + _READ_GRID + ")"
        )
        return [
            row["merchant"] for rows in found for row in rows if row.get("merchant")
        ]

    # --- The budget table ---

    @property
    def budget_table(self):
        return self.page.get_by_test_id("stDataFrame").filter(
            has=self.page.locator("th", has_text="Monthly Limit")
        )

    def budget_limits(self):
        self.budget_table.locator("canvas table").wait_for(state="attached")
        rows = self.budget_table.locator("canvas table").evaluate(_READ_GRID)
        return {
            row["Category"]: number(row["Monthly Limit (SGD)"])
            for row in rows
            if row["Category"]
        }

    def type_budget(self, category, limit):
        """Type a limit in the budget table, without saving."""
        row = list(self.budget_limits()).index(category)
        self._go_to_cell(self.budget_table, "Monthly Limit (SGD)", row)
        self.page.keyboard.press("Enter")
        editor = self.page.locator("#portal input")
        editor.fill(str(limit))
        editor.press("Enter")
        self._edit_received()

    def _edit_received(self):
        """Wait until the app has taken in what was just typed in a table."""
        self.page.wait_for_timeout(EDIT_PAUSE_MS)
        self.page.locator(
            '[data-testid="stApp"]:not([data-test-script-state="running"])'
        ).wait_for(timeout=WAIT_SECONDS * 1000)

    def _go_to_cell(self, area, column, row):
        """Click the first row of a table, then walk to a cell with the arrow keys."""
        canvas = area.locator("canvas").first
        selected = area.locator('td[aria-selected="true"]').first
        for _ in range(5):
            canvas.evaluate("e => e.scrollIntoView({block: 'center'})")
            self.page.wait_for_timeout(300)
            canvas.click(position={"x": 120, "y": 52}, force=True)
            try:
                selected.wait_for(state="attached", timeout=3000)
                break
            except NotShown:  # The page was still moving. Click again.
                continue
        target = area.locator("th", has_text=column).first
        goal = (int(target.get_attribute("aria-colindex")), row + 2)

        def here():
            return (
                int(selected.get_attribute("aria-colindex")),
                int(selected.locator("..").get_attribute("aria-rowindex")),
            )

        # One key at a time: on a busy machine the table can miss keys or answer late
        deadline = time.monotonic() + WAIT_SECONDS
        settled = 0
        while settled < 2 and time.monotonic() < deadline:
            across, down = goal[0] - here()[0], goal[1] - here()[1]
            settled = 0 if across or down else settled + 1
            if across:
                self.page.keyboard.press("ArrowRight" if across > 0 else "ArrowLeft")
            elif down:
                self.page.keyboard.press("ArrowDown" if down > 0 else "ArrowUp")
            self.page.wait_for_timeout(300)
        assert here() == goal, f"Could not reach {column}, row {row + 1}"


def _series_name(name):
    for word, short in (("income", "income"), ("limit|budget", "limit"), ("spen[dt]", "spent")):
        if re.search(word, name, re.I):
            return short
    return name


def _label(label):
    """Dates come as 2025-01-02T00:00:00. Keep the day."""
    return re.sub(r"^(\d{4}-\d\d-\d\d)T.*$", r"\1", str(label))
