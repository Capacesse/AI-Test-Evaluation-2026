"""Uses the running dashboard as a person does: read the page, click, type, upload.

The charts and tables are found by the `key` that app.py and dashboard/tables.py give them.
"""

import csv
import io
import re
import time
from pathlib import Path

from playwright.sync_api import Page, expect

TIMEOUT = 30_000
expect.set_options(timeout=TIMEOUT)

# Plotly keeps the figures that it has drawn on the chart element.
_READ_CHART = """key => {
    const plot = document.querySelector(`.st-key-${key} .js-plotly-plot`);
    if (!plot || !plot._fullData) return null;
    return plot._fullData.map(t => ({
        name: t.name || '', across: t.orientation === 'h',
        x: Array.from(t.x || []), y: Array.from(t.y || []),
    }));
}"""

# Tables are drawn on a canvas, which holds a plain table for screen readers.
_READ_TABLE = """key => {
    const table = document.querySelector(`.st-key-${key} canvas table`);
    if (!table) return null;
    const heading = {};
    for (const th of table.querySelectorAll('th')) heading[th.ariaColIndex] = th.textContent;
    return [...table.querySelectorAll('tbody tr')].map(tr => Object.fromEntries(
        [...tr.querySelectorAll('td')].map(td => [heading[td.ariaColIndex], td.textContent])));
}"""


def money(amount: float) -> re.Pattern:
    """Matches this exact amount in a text: 5.00 does not match 15.00 or -5.00."""
    return re.compile(rf"(?<![\d,.\-]){re.escape(f'{amount:,.2f}')}(?!\d)")


def eventually(read, expected) -> None:
    """Wait until read() returns the expected value, because the page updates in steps."""
    deadline = time.monotonic() + TIMEOUT / 1000
    while (actual := read()) != expected and time.monotonic() < deadline:
        time.sleep(0.1)
    assert actual == expected


class Dashboard:
    def __init__(self, page: Page, url: str):
        page.set_default_timeout(TIMEOUT)
        self.page, self.url = page, url
        self.main = page.get_by_test_id("stMain")
        self.sidebar = page.get_by_test_id("stSidebar")

    def open(self) -> "Dashboard":
        """Visit the page, or visit it again as a new visitor."""
        self.page.goto(self.url)
        expect(self.page.get_by_role("button", name="Save Budget Limits")).to_be_visible()
        self.check_no_crash()
        return self

    def check_no_crash(self) -> None:
        expect(self.page.get_by_test_id("stApp")).to_have_attribute(
            "data-test-script-state", "notRunning")
        expect(self.page.get_by_test_id("stException")).to_have_count(0)

    # ------------------------------------------------------------ the top row

    def metric(self, name: str):
        return self.page.get_by_test_id("stMetric").filter(has_text=name).get_by_test_id(
            "stMetricValue")

    def expect_top_row(self, spent, income, net, merchants) -> None:
        expect(self.metric("Total Spent")).to_have_text(money(spent))
        expect(self.metric("Total Income")).to_have_text(money(income))
        expect(self.metric("Net Flow")).to_have_text(money(net))
        expect(self.metric("Unique Merchants")).to_have_text(str(merchants))

    # ------------------------------------------------------------ messages

    def success(self, area=None):
        return (area or self.page).get_by_test_id("stAlertContentSuccess")

    def warning(self, area=None):
        return (area or self.page).get_by_test_id("stAlertContentWarning")

    def error(self, area=None):
        return (area or self.page).get_by_test_id("stAlertContentError")

    # ------------------------------------------------------------ charts

    def chart_series(self, key: str) -> dict:
        """What a chart shows, as {series: {label: value}}."""
        result = {}
        for trace in self.page.evaluate(_READ_CHART, key) or []:
            labels, values = trace["x"], trace["y"]
            if trace["across"]:
                labels, values = values, labels
            points = result.setdefault(trace["name"], {})
            for label, value in zip(labels, values):
                points[str(label)[:40]] = round(value, 2)
        return result

    def chart(self, key: str) -> dict:
        """What a chart shows, as {label: value}, with its series added up."""
        total = {}
        for points in self.chart_series(key).values():
            for label, value in points.items():
                total[label] = round(total.get(label, 0) + value, 2)
        return total

    def expect_chart(self, key: str, expected: dict) -> None:
        eventually(lambda: self.chart(key), expected)

    def expect_series(self, key: str, expected: dict) -> None:
        eventually(lambda: self.chart_series(key), expected)

    def expect_limit(self, category: str, amount: float) -> None:
        """The limit that the budget chart shows for a category."""
        eventually(
            lambda: self.chart_series("budget_chart").get("Budget Limit", {}).get(category),
            amount)

    # ------------------------------------------------------------ sidebar

    def remove_filter(self, value: str) -> None:
        self.sidebar.get_by_role("button", name=f"Remove {value}", exact=True).click()
        expect(self.sidebar.get_by_role("button", name=f"Remove {value}", exact=True)
               ).to_have_count(0)

    def switch(self, label: str) -> None:
        self.sidebar.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").click()

    def filter_choices(self, name: str) -> list[str]:
        """The values that are selected in a filter."""
        box = self.sidebar.get_by_test_id("stMultiSelect").filter(has_text=name)
        return box.locator("[data-tag]").all_inner_texts()

    def upload(self, text: str | bytes, name: str = "statement.csv") -> None:
        content = text.encode("utf-8") if isinstance(text, str) else text
        # Wait for the file to arrive. An earlier click would process the previous file again.
        with self.page.expect_response(
                lambda r: "upload_file" in r.url and r.request.method in ("PUT", "POST")):
            self.sidebar.locator("input[type=file]").set_input_files(
                {"name": name, "mimeType": "text/csv", "buffer": content})
        expect(self.sidebar).to_contain_text(name)
        expect(self.sidebar.get_by_role("progressbar")).to_have_count(0)
        self.sidebar.get_by_role("button", name="Process New Transactions").click()

    # ------------------------------------------------------------ tables

    def table(self, key: str) -> list[dict]:
        return self.page.evaluate(_READ_TABLE, key) or []

    def open_log(self) -> None:
        self.page.get_by_text("Full Transaction Log").click()
        expect(self.page.locator(".st-key-txn_log_editor canvas").first).to_be_visible()

    def log_column(self, column: str) -> list[str]:
        return [row[column] for row in self.table("txn_log_editor")]

    def search(self, text: str) -> None:
        box = self.page.locator(".st-key-txn_log_search input")
        box.fill(text)
        box.press("Enter")

    def export_log(self) -> list[dict]:
        self.check_no_crash()
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        assert download.value.suggested_filename.endswith(".csv")
        text = Path(download.value.path()).read_text(encoding="utf-8")
        return list(csv.DictReader(io.StringIO(text)))

    def edit_cell(self, key: str, row: str, column: str, value: str, menu: bool = False) -> None:
        """Change one cell of a table. `row` is the text of any cell in the first such row.

        With menu=True the value is chosen from the cell's menu.
        """
        def exactly(text):
            return re.compile(rf"^\s*{re.escape(text)}\s*$")

        grid = self.page.locator(f".st-key-{key} canvas").first
        grid.scroll_into_view_if_needed()
        start = grid.locator("tbody td").first
        row_index = grid.locator("tbody tr").filter(
            has=self.page.locator("td", has_text=exactly(row))
        ).first.get_attribute("aria-rowindex")
        column_index = grid.locator("th", has_text=exactly(column)).get_attribute("aria-colindex")
        cell = grid.locator(f"tr[aria-rowindex='{row_index}'] td[aria-colindex='{column_index}']")

        for attempt in range(3):
            start.focus()
            self.page.keyboard.press("ControlOrMeta+Home")
            expect(start).to_have_attribute("aria-selected", "true")
            for _ in range(int(column_index) - int(start.get_attribute("aria-colindex"))):
                self.page.keyboard.press("ArrowRight")
            for _ in range(int(row_index) - 2):        # row 1 is the heading
                self.page.keyboard.press("ArrowDown")
            expect(cell).to_have_attribute("aria-selected", "true")

            # The table's editor loses text that is typed before it is ready, or that is followed
            # by Enter at once. So type at the speed of a person, and type again if needed.
            self.page.keyboard.press("Enter")
            editor = self.page.locator("#portal")
            expect(editor.locator("input:focus")).to_be_attached()
            self.page.keyboard.press("ControlOrMeta+a")
            self.page.keyboard.type(value, delay=30)
            if menu:
                expect(editor.get_by_role("option", name=value, exact=True)).to_be_visible()
            self.page.wait_for_timeout(400)
            self.page.keyboard.press("Enter")
            expect(editor.locator("input")).to_have_count(0)
            try:
                expect(cell).to_have_text(value, timeout=5_000)
                return
            except AssertionError:
                if attempt == 2:
                    raise
