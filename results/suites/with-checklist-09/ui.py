"""Drives the running dashboard the way a person does, and reads back what it shows."""

import time

from playwright.sync_api import expect

SLOW = 30_000
_ROW = 35  # height of a table row, in pixels

DATE, AMOUNT, CODE, MERCHANT, CATEGORY, DESCRIPTION = range(6)

_CHART_DATA = """
(key) => {
    const chart = document.querySelector(`.st-key-${key} .js-plotly-plot`);
    if (!chart || !chart._fullData) return null;
    return chart._fullData.map(t => ({
        name: t.name, x: Array.from(t.x || []), y: Array.from(t.y || []),
    }));
}
"""


def eventually(read, expected, timeout=15.0):
    """Wait until read() gives the expected value. Fails with the last value seen."""
    deadline = time.monotonic() + timeout
    while True:
        value = read()
        if value == expected:
            return
        assert time.monotonic() < deadline, f"Expected {expected!r}, but the page still shows {value!r}"
        time.sleep(0.1)


class Dashboard:
    def __init__(self, page, url):
        self.page = page
        self.url = url
        self.dialogs = []
        page.on("dialog", lambda d: (self.dialogs.append(d.message), d.dismiss()))

    # Loading ---------------------------------------------------------------

    def open(self):
        self.page.goto(self.url)
        expect(self.page.get_by_role("button", name="Save Budget Limits")).to_be_visible(timeout=SLOW)
        self.settle()
        return self

    def settle(self):
        """Wait until the app has been idle for a moment."""
        app = self.page.locator('[data-testid="stApp"]')
        quiet = 0
        deadline = time.monotonic() + 30
        while quiet < 4:
            assert time.monotonic() < deadline, "The dashboard did not finish loading"
            idle = app.get_attribute("data-test-script-state") == "notRunning"
            quiet = quiet + 1 if idle else 0
            self.page.wait_for_timeout(100)

    # What the page says ----------------------------------------------------

    def text(self):
        return self.page.locator('[data-testid="stApp"]').inner_text()

    def alerts(self):
        return [a.inner_text() for a in self.page.locator('[data-testid="stAlert"]').all()]

    def assert_no_crash(self):
        expect(self.page.locator('[data-testid="stException"]')).to_have_count(0)
        assert "Traceback" not in self.text()

    def metric(self, label):
        tile = self.page.locator('[data-testid="stMetric"]').filter(has_text=label)
        return tile.locator('[data-testid="stMetricValue"]').inner_text().strip()

    def totals(self):
        return {name: self.metric(name) for name in ("Total Spent", "Total Income", "Net Flow")}

    def expect_metric(self, label, value):
        eventually(lambda: self.metric(label), value)

    # Charts ----------------------------------------------------------------

    def chart(self, key):
        """The chart's series as {name: {label: value}}, rounded to cents."""
        traces = self.page.evaluate(_CHART_DATA, key)
        if traces is None:
            return None
        series = {}
        for t in traces:
            pairs = zip(t["y"], t["x"]) if t["y"] and isinstance(t["y"][0], str) else zip(t["x"], t["y"])
            points = series.setdefault(t["name"] or "", {})
            for label, value in pairs:
                if isinstance(label, str):
                    label = label.removesuffix("T00:00:00.000000").removesuffix("T00:00:00")
                points[label] = round(points.get(label, 0) + value, 2)
        return series

    def bars(self, key):
        """The chart's bars as one {label: value}, whatever series they are in."""
        merged = {}
        for points in (self.chart(key) or {}).values():
            for label, value in points.items():
                merged[label] = round(merged.get(label, 0) + value, 2)
        return merged

    def expect_bars(self, key, expected):
        eventually(lambda: self.bars(key), expected)

    def chart_title(self, key):
        return self.page.locator(f".st-key-{key} .gtitle").text_content()

    # Sidebar ---------------------------------------------------------------

    def choose_file(self, content, name="statement.csv", mime="text/csv"):
        self.page.locator('[data-testid="stFileUploader"] input[type="file"]').set_input_files(
            {"name": name, "mimeType": mime, "buffer": content}
        )

    def process_button(self):
        return self.page.get_by_role("button", name="Process New Transactions")

    def upload(self, content, name="statement.csv"):
        self.choose_file(content, name)
        expect(self.process_button()).to_be_visible(timeout=SLOW)
        self.settle()
        self.process_button().click()

    def upload_ok(self, content, added, skipped=0):
        self.upload(content)
        expect(self.page.get_by_text(f"{added} new transactions added")).to_be_visible(timeout=SLOW)
        expect(self.page.get_by_text(f"{skipped} duplicates skipped")).to_be_visible()
        self.settle()

    def options_chosen(self, label):
        box = self.page.locator('[data-testid="stMultiSelect"]').filter(has_text=label)
        return [t.strip() for t in box.get_by_role("group", name="Selected values").inner_text().split("\n") if t.strip()]

    def add_option(self, label, name):
        box = self.page.locator('[data-testid="stMultiSelect"]').filter(has_text=label)
        box.get_by_role("combobox").click()
        self.page.get_by_role("option", name=name, exact=True).click()
        self.page.keyboard.press("Escape")
        expect(self.page.get_by_role("button", name=f"Remove {name}", exact=True)).to_be_visible()
        self.settle()

    def remove_option(self, *names):
        for name in names:
            self.page.get_by_role("button", name=f"Remove {name}", exact=True).click()
            expect(self.page.get_by_role("button", name=f"Remove {name}", exact=True)).to_have_count(0)
            self.settle()

    def switch(self, label):
        self.page.locator('[data-testid="stCheckbox"]').filter(has_text=label).locator("label").click()
        self.settle()

    # Tables ----------------------------------------------------------------

    def cell(self, key, col, row):
        return self.page.locator(f".st-key-{key} [data-testid='glide-cell-{col}-{row}']")

    def rows(self, key, *cols):
        """The rows drawn on screen. The table draws only those that fit."""
        return self.page.evaluate(
            """([key, cols]) => {
                const out = [];
                for (let r = 0; ; r++) {
                    const cells = cols.map(c => document.querySelector(
                        `.st-key-${key} [data-testid="glide-cell-${c}-${r}"]`));
                    if (cells.some(c => !c)) return out;
                    out.push(cells.map(c => c.textContent));
                }
            }""",
            [key, list(cols)],
        )

    def _row_of(self, key, col, name):
        """The row that holds this name, once the table has been drawn."""
        names = []
        deadline = time.monotonic() + 15
        while name not in names:
            assert time.monotonic() < deadline, f"{name!r} is not in the table: {names}"
            self.page.wait_for_timeout(100)
            names = [n for (n,) in self.rows(key, col)]
        return names.index(name)

    def _edit(self, key, col, row):
        """Select a cell with the mouse and arrow keys, and open its editor."""
        table = self.page.locator(f".st-key-{key}")
        table.scroll_into_view_if_needed()
        self.page.wait_for_timeout(200)
        start = 0 if key == "txn_log_editor" else 1  # the budget table has a row-marker column
        box = table.locator("canvas").first.bounding_box()
        self.page.mouse.click(box["x"] + 60, box["y"] + _ROW * (row + 1) + _ROW / 2)
        for c in range(start, col + 1):
            expect(self.cell(key, c, row)).to_have_attribute("aria-selected", "true")
            if c < col:
                self.page.keyboard.press("ArrowRight")
        self.page.keyboard.press("Enter")

    # Transaction log -------------------------------------------------------

    def open_log(self):
        self.page.get_by_text("Full Transaction Log").click()
        expect(self.cell("txn_log_editor", 0, 0)).to_be_attached(timeout=SLOW)
        self.settle()
        return self

    def log(self, *cols):
        return self.rows("txn_log_editor", *(cols or range(6)))

    def search(self, text):
        box = self.page.get_by_placeholder("e.g. Grab, Spotify")
        box.fill(text)
        box.press("Enter")

    def export(self):
        """Download the export and return its text."""
        with self.page.expect_download() as download:
            self.page.get_by_role("button", name="Export to CSV").click()
        with open(download.value.path(), encoding="utf-8", newline="") as f:
            return f.read()

    def recategorise(self, merchant, category):
        """Pick a new category for a merchant's first row, without saving."""
        self.settle()
        row = self._row_of("txn_log_editor", MERCHANT, merchant)
        self._edit("txn_log_editor", CATEGORY, row)
        self.page.get_by_role("option", name=category, exact=True).click()
        eventually(lambda: self.cell("txn_log_editor", CATEGORY, row).text_content(), category)
        expect(self.page.get_by_text("You have re-categorised")).to_be_visible(timeout=SLOW)
        self.settle()

    def save_categories(self):
        self.page.get_by_role("button", name="Save Category Updates").click()

    # Budgets ---------------------------------------------------------------

    def budgets(self):
        """The monthly limits as {category: limit}, once the table has been drawn."""
        expect(self.cell("budget_editor", 2, 0)).to_be_attached(timeout=SLOW)
        return {name: float(limit or 0) for name, limit in self.rows("budget_editor", 1, 2)}

    def expect_budget(self, category, limit):
        eventually(lambda: self.budgets().get(category), limit)

    def type_budget(self, category, amount):
        """Type a monthly limit, without saving."""
        self.settle()
        row = self._row_of("budget_editor", 1, category)
        self._edit("budget_editor", 2, row)
        editor = self.page.locator("#portal input")
        expect(editor).to_be_editable()
        editor.fill(str(amount))
        self.page.keyboard.press("Enter")
        self.settle()

    def save_budgets(self):
        self.page.get_by_role("button", name="Save Budget Limits").click()
