"""What a person can see and do on the dashboard, for the browser tests."""

import csv
import re
import time

from playwright.sync_api import Error, Page, expect

WAIT = 30  # seconds. Below the app's 60-second cache, so stale figures are noticed.

_CHARTS = """() => [...document.querySelectorAll('.js-plotly-plot')].map(plot => ({
    title: (plot.layout?.title?.text || '').replace(/<[^>]*>/g, ''),
    series: (plot._fullData || []).map(s => {
        const x = Array.from(s.x || []), y = Array.from(s.y || []);
        return {name: s.name, labels: s.orientation === 'h' ? y : x, values: s.orientation === 'h' ? x : y};
    }),
}))"""

# Tables are drawn on a canvas. The canvas holds a plain table for screen readers.
_ROWS = """table => {
    const text = (row, cells) => [...row.querySelectorAll(cells)].map(cell => cell.textContent);
    const grid = table.querySelector('canvas table');
    const names = text(grid, 'th');
    const rows = [...grid.querySelectorAll('tbody tr')];
    if (!rows.length) throw new Error('The table is being drawn');
    return rows.map(row => text(row, 'td'))
        .filter(cells => cells.some(cell => cell))  // an empty table shows one blank row
        .map(cells => Object.fromEntries(cells.map((cell, i) => [names[i], cell])));
}"""

_SELECTED = """table => {
    const cell = table.querySelector('canvas td[aria-selected=true]');
    return cell && [Number(cell.closest('tr').ariaRowIndex) - 2, Number(cell.ariaColIndex) - 1];
}"""


def eventually(look, expected):
    """Look until the expected thing is there, because the page redraws in steps."""
    deadline = time.monotonic() + WAIT
    while True:
        try:
            seen = look()
        except Error as error:  # an element was replaced while it was being read
            seen = error
        if seen == expected:
            return
        if time.monotonic() > deadline:
            assert seen == expected
        time.sleep(0.2)


class Dashboard:
    def __init__(self, page: Page):
        self.page = page
        page.set_default_timeout(WAIT * 1000)

    def open(self, url: str) -> "Dashboard":
        self.page.goto(url)
        expect(self.page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible(timeout=60_000)
        self.settle()
        return self

    def reload(self) -> None:
        self.open(self.page.url)

    def settle(self) -> None:
        """Wait until the app has finished reacting, and check that it did not crash."""
        self.page.wait_for_timeout(250)
        expect(self.page.get_by_test_id("stApp")).to_have_attribute(
            "data-test-script-state", "notRunning", timeout=WAIT * 1000
        )
        crash = self.page.get_by_test_id("stException")
        assert crash.count() == 0, crash.first.inner_text()

    # Reading

    def metric(self, label: str) -> float:
        box = self.page.get_by_test_id("stMetric").filter(has_text=label)
        text = box.get_by_test_id("stMetricValue").inner_text()
        return float(re.sub(r"[^\d.\-]", "", text))

    def top_row(self) -> dict[str, float]:
        labels = ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
        return {label: self.metric(label) for label in labels}

    def charts(self) -> list[dict]:
        return self.page.evaluate(_CHARTS)

    def chart(self, title: str) -> dict:
        """{(series, label): value} of the chart with this in its title, without the zeros."""
        found = [chart for chart in self.charts() if title.lower() in chart["title"].lower()]
        assert len(found) <= 1, f"More than one chart is called {title!r}"
        return {
            (series["name"], label): round(value, 2)
            for chart in found
            for series in chart["series"]
            for label, value in zip(series["labels"], series["values"])
            if value
        }

    def totals(self, title: str) -> dict:
        """{label: value} of a chart, adding up its series."""
        totals = {}
        for (_, label), value in self.chart(title).items():
            totals[label] = round(totals.get(label, 0) + value, 2)
        return totals

    def table(self, heading: str):
        """The table that has a column with this heading."""
        return self.page.get_by_test_id("stDataFrame").filter(
            has=self.page.locator("th", has_text=re.compile(heading))
        )

    def rows(self, heading: str) -> list[dict[str, str]]:
        return self.table(heading).evaluate(_ROWS)

    def log(self, *columns: str) -> list:
        """The transaction log, as sorted values of one or more columns."""
        rows = self.rows("Description")
        if len(columns) == 1:
            return sorted(row[columns[0]] for row in rows)
        return sorted(tuple(row[column] for column in columns) for row in rows)

    def limits(self) -> dict[str, float]:
        """The budget table."""
        return {
            row["Category"]: float(next(value for name, value in row.items() if "Limit" in name))
            for row in self.rows("Limit")
        }

    def expect_message(self, pattern: str):
        """The user is told something. The wording may change, so patterns stay loose."""
        message = self.page.get_by_test_id("stAlert").filter(has_text=re.compile(pattern, re.I | re.S))
        expect(message.first).to_be_visible()
        return message.first.inner_text()

    # Doing

    def keep_only(self, filter_name: str, value: str) -> None:
        """Remove every other value from a sidebar filter."""
        box = self.page.get_by_test_id("stMultiSelect").filter(has_text=filter_name)
        others = box.get_by_role("button", name=re.compile(rf"^Remove (?!{re.escape(value)}$)"))
        while others.count():
            left = others.count() - 1
            others.first.click()
            expect(others).to_have_count(left)
            self.settle()

    def switch_on(self, option: str) -> None:
        self.page.get_by_test_id("stCheckbox").filter(has_text=option).click()
        self.settle()

    def open_log(self) -> None:
        self.page.get_by_text("Full Transaction Log").click()
        expect(self.page.get_by_label("Search by merchant")).to_be_visible()
        self.settle()

    def search(self, text: str) -> None:
        box = self.page.get_by_label("Search by merchant")
        box.fill(text)
        box.press("Enter")
        self.settle()

    def export(self) -> list[dict[str, str]]:
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        with open(download.value.path(), encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def _start_editing(self, heading: str, row: dict[str, str], column: str):
        """Open the editor of one cell, and return its input box."""
        eventually(lambda: any(row.items() <= r.items() for r in self.rows(heading)), True)
        rows = self.rows(heading)
        target = [
            next(i for i, r in enumerate(rows) if row.items() <= r.items()),
            next(i for i, name in enumerate(rows[0]) if column in name),
        ]
        table = self.table(heading)
        table.scroll_into_view_if_needed()

        # Click a cell of the first row, then walk to the target with the arrow keys
        table.click(position={"x": 200, "y": 52})
        self.page.wait_for_timeout(500)
        eventually(lambda: (table.evaluate(_SELECTED) or [None])[0], 0)
        down, right = (there - here for there, here in zip(target, table.evaluate(_SELECTED)))
        for key in ["ArrowDown"] * down + ["ArrowRight"] * right + ["ArrowLeft"] * -right:
            self.page.keyboard.press(key)
        eventually(lambda: table.evaluate(_SELECTED), target)

        self.page.keyboard.press("Enter")
        editor = self.page.locator("#portal input")
        expect(editor).to_be_visible()
        return editor

    def set_category(self, merchant: str, category: str) -> None:
        editor = self._start_editing("Description", {"Merchant": merchant}, "Category")
        editor.press_sequentially(category)
        self.page.get_by_role("option", name=category, exact=True).click()
        self.settle()

    def set_limit(self, category: str, amount: str) -> None:
        editor = self._start_editing("Limit", {"Category": category}, "Limit")
        editor.fill(amount)
        editor.press("Enter")
        self.settle()

    def press(self, button: str) -> None:
        self.page.get_by_role("button", name=button).click()
        self.settle()

    def upload(self, name: str, data: bytes) -> None:
        self.page.get_by_test_id("stFileUploader").locator("input[type=file]").set_input_files(
            {"name": name, "mimeType": "text/csv", "buffer": data}
        )
        expect(self.page.get_by_test_id("stSidebar").get_by_text(name)).to_be_visible()
        self.settle()
        self.press("Process New Transactions")
