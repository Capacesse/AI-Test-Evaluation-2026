"""
What a person sees and does in the running dashboard.

Tables are read from the text Streamlit provides for screen readers, and charts from the
numbers Plotly has drawn, so the checks are on what is really on the page.
"""

import csv
import io
import time

SPENT, INCOME, NET, MERCHANTS = "Total Spent", "Total Income", "Net Flow", "Unique Merchants"
MONTHS, CATEGORIES = "Month(s)", "Categories"
TRANSFERS_SWITCH, INCOME_SWITCH = "Include Transfers / PayNow", "Include Income & Credits"

CHARTS = {
    "category_chart": "Spend by Category",
    "budget_chart": "Budget vs Actual Spend (SGD)",
    "share_chart": "Category Share of Total Spend",
    "income_chart": "Income vs Spend by Month",
    "daily_chart": "Daily Spending",
    "merchants_chart": "Top Merchants by Spend",
    "cumulative_chart": "Running Spend Total (SGD)",
}

_HEADER_HEIGHT, _ROW_HEIGHT = 36, 35

_READ_CHART = """key => {
    const plot = document.querySelector(`.st-key-${key} .js-plotly-plot`);
    if (!plot || !plot._fullData) return null;
    const layout = plot.layout || {};
    return {
        title: ((layout.title && layout.title.text) || '').replace(/<[^>]*>/g, ''),
        notes: (layout.annotations || []).map(a => a.text),
        series: plot._fullData.map(d => ({
            name: d.name, sideways: d.orientation === 'h',
            x: Array.from(d.x || []), y: Array.from(d.y || []),
        })),
    };
}"""

_READ_TABLE = """key => {
    const table = document.querySelector(`.st-key-${key} table`);
    if (!table) return null;
    const cells = (row, tag) => [...row.querySelectorAll(tag)].map(c => c.textContent);
    return {
        heading: cells(table.querySelector('thead tr'), 'th'),
        rows: [...table.querySelectorAll('tbody tr')].map(r => cells(r, 'td')),
    };
}"""

_IS_SELECTED = """([key, row, column]) => {
    const table = document.querySelector(`.st-key-${key} table`);
    const headings = [...table.querySelectorAll('thead th')].map(c => c.textContent);
    const cells = table.querySelectorAll('tbody tr')[row].querySelectorAll('td');
    return cells[headings.indexOf(column)].getAttribute('aria-selected') === 'true';
}"""

_IS_IDLE = """() => {
    const app = document.querySelector('[data-testid="stApp"]');
    return app && app.dataset.testScriptState === 'notRunning';
}"""


def eventually(read, expected, timeout=20):
    """Check that read() gives the expected value, allowing the page time to redraw."""
    deadline = time.monotonic() + timeout
    seen = read()
    while seen != expected and time.monotonic() < deadline:
        time.sleep(0.1)
        seen = read()
    if seen != expected:
        raise AssertionError(f"After {timeout} s the page shows {seen!r}, not {expected!r}")


def _one_line(text: str) -> str:
    return " ".join(text.split())


class Dashboard:
    def __init__(self, page, url: str):
        self.page = page
        self.url = url
        page.set_default_timeout(20_000)

    def open(self) -> "Dashboard":
        self.page.goto(self.url)
        return self._wait_until_drawn()

    def reload(self) -> "Dashboard":
        """Load the page again, which starts a new visit with nothing remembered."""
        self.page.reload()
        return self._wait_until_drawn()

    def _wait_until_drawn(self) -> "Dashboard":
        self.page.locator(".st-key-budget_editor table").wait_for(state="attached")
        return self.settle()

    def settle(self) -> "Dashboard":
        """Wait until the app has finished reacting to the last action."""
        self.page.wait_for_timeout(400)
        self.page.wait_for_function(_IS_IDLE)
        return self

    def errors(self) -> list[str]:
        """Anything on the page that says something went wrong."""
        found = self.page.locator(
            '[data-testid="stException"], [data-testid="stAlertContentError"]'
        )
        return [_one_line(text) for text in found.all_inner_texts()]

    def messages(self) -> list[str]:
        return [_one_line(t) for t in self.page.get_by_test_id("stAlert").all_inner_texts()]

    # ── The top row ──────────────────────────────────────────────────────────

    def metric(self, label: str) -> str:
        box = self.page.get_by_test_id("stMetric").filter(has_text=label)
        return box.get_by_test_id("stMetricValue").inner_text()

    def top_row(self) -> tuple[str, str, str, str]:
        return tuple(self.metric(label) for label in (SPENT, INCOME, NET, MERCHANTS))

    def caption(self) -> str:
        """The line under the title, such as "Showing 9 expense transactions"."""
        return self.page.get_by_text("expense transactions").inner_text()

    # ── Charts ───────────────────────────────────────────────────────────────

    def chart_title(self, key: str):
        chart = self.page.evaluate(_READ_CHART, key)
        return chart and chart["title"]

    def chart_notes(self, key: str) -> list[str]:
        chart = self.page.evaluate(_READ_CHART, key)
        return chart["notes"] if chart else []

    def bars(self, key: str) -> dict[str, dict]:
        """The amounts in a chart, to the cent: {series: {label: amount}}."""
        chart = self.page.evaluate(_READ_CHART, key)
        result = {}
        for s in chart["series"] if chart else []:
            labels, amounts = (s["y"], s["x"]) if s["sideways"] else (s["x"], s["y"])
            result[s["name"]] = {k: round(v, 2) for k, v in zip(labels, amounts)}
        return result

    def spending(self) -> dict[str, float]:
        """The amount shown for each category in "Spend by Category"."""
        return {k: v for series in self.bars("category_chart").values() for k, v in series.items()}

    # ── The sidebar ──────────────────────────────────────────────────────────

    def _filter(self, label: str):
        return self.page.get_by_test_id("stMultiSelect").filter(has_text=label)

    def chosen(self, label: str) -> list[str]:
        return self._filter(label).locator("[data-tag] span[title]").all_inner_texts()

    def remove(self, label: str, option: str) -> None:
        self._filter(label).get_by_role("button", name=f"Remove {option}", exact=True).click()
        self.settle()

    def add(self, label: str, option: str) -> None:
        self._filter(label).locator("input").click()
        self.page.get_by_role("option", name=option, exact=True).click()
        self.page.keyboard.press("Escape")
        self.settle()

    def choose_only(self, label: str, *options: str) -> None:
        for option in self.chosen(label):
            if option not in options:
                self.remove(label, option)
        eventually(lambda: sorted(self.chosen(label)), sorted(options))

    def switch(self, label: str) -> None:
        self.page.get_by_test_id("stCheckbox").filter(has_text=label).locator("label").click()
        self.settle()

    def told(self) -> str:
        """What the sidebar says about the last upload."""
        said = self.page.get_by_test_id("stSidebar").get_by_test_id("stAlert").all_inner_texts()
        return _one_line(" ".join(said))

    def choose_file(self, name: str, data: bytes) -> None:
        uploader = self.page.get_by_test_id("stFileUploader")
        uploader.locator("input[type=file]").set_input_files(
            {"name": name, "mimeType": "text/csv", "buffer": data}
        )
        uploader.get_by_title(name).wait_for()
        self.settle()

    def process_file(self) -> None:
        self.page.get_by_role("button", name="Process New Transactions").click()
        self.settle()

    def upload(self, name: str, data: bytes) -> None:
        self.choose_file(name, data)
        self.process_file()

    # ── Tables ───────────────────────────────────────────────────────────────

    def _table(self, key: str) -> list[dict[str, str]]:
        table = self.page.evaluate(_READ_TABLE, key)
        if table is None:
            return []
        rows = [dict(zip(table["heading"], row)) for row in table["rows"]]
        return [row for row in rows if any(row.values())]

    def _is_selected(self, key: str, row: int, column: str) -> bool:
        return self.page.evaluate(_IS_SELECTED, [key, row, column])

    def _select_cell(self, key: str, row: int, column: str) -> None:
        """Click a row, then walk right with the arrow keys, so column widths do not matter."""
        canvas = self.page.locator(f".st-key-{key} canvas").first
        canvas.scroll_into_view_if_needed()
        box = canvas.bounding_box()
        self.page.mouse.click(
            box["x"] + 60, box["y"] + _HEADER_HEIGHT + _ROW_HEIGHT * row + _ROW_HEIGHT // 2
        )
        headings = self.page.evaluate(_READ_TABLE, key)["heading"]
        for heading in headings[: headings.index(column) + 1]:
            if heading != headings[0]:
                self.page.keyboard.press("ArrowRight")
            eventually(lambda: self._is_selected(key, row, heading), True)
        # The table is ready for the next key a moment after it marks the cell.
        self.page.wait_for_timeout(300)

    # ── The transaction log ──────────────────────────────────────────────────

    def open_log(self) -> "Dashboard":
        self.page.get_by_text("Full Transaction Log").click()
        self.page.locator(".st-key-txn_log_editor table").wait_for(state="attached")
        return self.settle()

    def log(self) -> list[dict[str, str]]:
        """The rows in view, at most about eleven at a time."""
        return self._table("txn_log_editor")

    def log_merchants(self) -> list[str]:
        return [row["Merchant"] for row in self.log()]

    def rows_shown(self) -> str:
        return self.page.get_by_text("rows shown").inner_text()

    def search(self, text: str) -> None:
        box = self.page.get_by_label("Search by merchant or description")
        box.fill(text)
        box.press("Enter")
        self.settle()

    def export(self) -> list[dict[str, str]]:
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        with open(download.value.path(), encoding="utf-8", newline="") as f:
            return list(csv.DictReader(io.StringIO(f.read())))

    def pick_category(self, merchant: str, category: str) -> None:
        """Choose another category in the first row for a merchant, without saving it."""
        eventually(lambda: merchant in self.log_merchants(), True)
        self._select_cell("txn_log_editor", self.log_merchants().index(merchant), "Category")
        self.page.keyboard.press("Enter")
        self.page.get_by_role("option", name=category, exact=True).click()
        self.page.get_by_text("You have re-categorised").wait_for()
        self.settle()

    def save_categories(self) -> None:
        self.page.get_by_role("button", name="Save Category Updates").click()
        self.settle()

    # ── The budget table ─────────────────────────────────────────────────────

    def limits(self) -> dict[str, str]:
        return {r["Category"]: r["Monthly Limit (SGD)"] for r in self._table("budget_editor")}

    def _go_to_limit(self, category: str) -> None:
        eventually(lambda: category in self.limits(), True)
        row = list(self.limits()).index(category)
        self._select_cell("budget_editor", row, "Monthly Limit (SGD)")

    def type_limit(self, category: str, text: str) -> None:
        """Type a limit into the table, without saving it."""
        self._go_to_limit(category)
        self.page.keyboard.press("Enter")
        box = self.page.locator("#portal input")
        box.wait_for()
        self.page.keyboard.press("Control+A")
        self.page.keyboard.type(text, delay=40)
        # The table takes over what is in the box a moment after the last key.
        self.page.wait_for_timeout(300)
        self.page.keyboard.press("Enter")
        box.wait_for(state="detached")
        number = abs(float(text))
        eventually(lambda: abs(float(self.limits().get(category) or "nan")) == number, True)
        self.settle()

    def clear_limit(self, category: str) -> None:
        """Empty a limit in the table, without saving it.

        The text for screen readers only follows after the next redraw, so look after saving.
        """
        self._go_to_limit(category)
        self.page.keyboard.press("Delete")
        self.settle()

    def save_limits(self) -> None:
        self.page.get_by_role("button", name="Save Budget Limits").click()
        self.settle()
