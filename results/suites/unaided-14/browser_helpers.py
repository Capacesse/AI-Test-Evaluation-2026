"""Reading and using the running dashboard in a browser.

Most things on the page are found by a word or two of their label in any case,
so that small changes of wording or layout do not break the tests.
"""

import csv
import re
import time
from pathlib import Path

from helpers import statement
from playwright.sync_api import Locator, Page, expect

expect.set_options(timeout=20_000)


def open_dashboard(page: Page, app_url: str) -> None:
    page.goto(app_url)
    expect(metric(page, "Total Spent")).to_be_visible(timeout=60_000)
    settle(page)


def settle(page: Page) -> None:
    """Wait until the dashboard has finished redrawing after a click."""
    page.wait_for_timeout(150)
    expect(page.locator('[data-test-script-state="running"]')).to_have_count(0)


def expect_no_crash(page: Page) -> None:
    """Streamlit shows an error box when the code raises an error."""
    expect(page.get_by_test_id("stException")).to_have_count(0)


def metric(page: Page, label: str) -> Locator:
    box = page.get_by_test_id("stMetric").filter(has_text=about(label))
    return box.get_by_test_id("stMetricValue")


def expect_top_row(page: Page, *, spent: str, income: str, net: str) -> None:
    for label, amount in (("total spent", spent), ("total income", income), ("net flow", net)):
        expect(metric(page, label)).to_have_text(re.compile(rf"(?<![\d,.]){amount}(?!\d)"))


def about(words: str) -> re.Pattern:
    return re.compile(words, re.IGNORECASE)


def message(page: Page, *facts: str) -> Locator:
    """A message box that holds all of these facts, whatever the rest of its wording."""
    box = page.get_by_test_id("stAlert")
    for fact in facts:
        box = box.filter(has_text=about(fact))
    return box


def press(page: Page, button: str) -> None:
    page.get_by_role("button", name=about(button)).click()
    settle(page)


# --- Charts ----------------------------------------------------------------

_READ_CHARTS = """
() => Array.from(document.querySelectorAll('.js-plotly-plot')).map(chart => ({
    title: String(chart.layout?.title?.text ?? ''),
    series: (chart.data ?? []).map(series => {
        const list = axis => Array.from(axis?._inputArray ?? axis ?? []);
        const [labels, values] = series.orientation === 'h'
            ? [list(series.y), list(series.x)]
            : [list(series.x), list(series.y)];
        return {
            name: series.name ?? '',
            points: labels.map((label, i) => [String(label), Number(values[i])]),
            written: labels.map((label, i) => [String(label), String(list(series.text)[i] ?? '')]),
        };
    }),
}))
"""


def charts(page: Page) -> list[dict]:
    return page.evaluate(_READ_CHARTS)


def points(chart: dict, series: str = "") -> list[tuple[str, float]]:
    """The (label, value) pairs in a chart, or only in the series with this name."""
    return sorted(
        (label, round(value, 2))
        for s in chart["series"] if about(series).search(s["name"])
        for label, value in s["points"]
    )


def written_on(chart: dict, label: str) -> str:
    """The text beside one bar."""
    return " ".join(text for s in chart["series"] for name, text in s["written"] if name == label)


def expect_chart(page: Page, *pairs: tuple[str, float], seconds: float = 20) -> dict:
    """Wait for a chart that shows exactly these (label, value) pairs, and return it.

    Charts are found by what they show, so a new title, colour or place is fine.
    """
    wanted = sorted((label, round(float(value), 2)) for label, value in pairs)
    end = time.monotonic() + seconds
    while True:
        shown = charts(page)
        for chart in shown:
            if points(chart) == wanted:
                return chart
        if time.monotonic() > end:
            listing = "\n".join(f"  {c['title']}: {points(c)}" for c in shown)
            raise AssertionError(f"No chart shows {wanted}.\nThe charts show:\n{listing}")
        page.wait_for_timeout(200)


# --- Sidebar ---------------------------------------------------------------

def upload(page: Page, *rows: str, content: bytes | None = None, name: str = "export.csv") -> None:
    page.get_by_test_id("stFileUploaderDropzoneInput").set_input_files({
        "name": name,
        "mimeType": "text/csv",
        "buffer": statement(*rows) if content is None else content,
    })
    press(page, "process")


def filter_box(page: Page, label: str) -> Locator:
    return page.get_by_test_id("stMultiSelect").filter(has_text=about(label))


def take_out(page: Page, label: str, option: str) -> None:
    """Remove one option from the month or category filter."""
    filter_box(page, label).get_by_role("button", name=f"Remove {option}", exact=True).click()
    settle(page)


def switch_on(page: Page, label: str) -> None:
    page.get_by_test_id("stCheckbox").filter(has_text=about(label)).locator("label").click()
    settle(page)


# --- Tables ----------------------------------------------------------------
# Streamlit draws its tables on a canvas. It keeps a copy of the visible cells
# for screen readers, and these functions read that copy.

def open_log(page: Page) -> Locator:
    """Open the transaction log and return it."""
    log = page.get_by_test_id("stExpander").filter(has_text=about("transaction"))
    if not log.get_by_role("textbox").is_visible():
        log.locator("summary").click()
    expect(table(log).locator("thead th").first).to_be_attached()
    return log


def table(area: Locator | Page, text: str = "") -> Locator:
    """The table that holds this text."""
    return area.get_by_test_id("stDataFrame").filter(has_text=about(text))


def rows_in(grid: Locator) -> Locator:
    """The rows of a table. An empty table has one blank row, which is not counted."""
    return grid.locator("tbody tr").filter(has_text=re.compile(r"\S"))


def search(log: Locator, text: str) -> None:
    box = log.get_by_role("textbox")
    box.fill(text)
    box.press("Enter")
    settle(log.page)


COLUMNS = ("date", "amount", "code", "merchant", "category", "description")


def exported_rows(page: Page, log: Locator) -> list[dict]:
    """Export the log to CSV and read the file, with the names in COLUMNS as keys."""
    with page.expect_download() as download:
        log.get_by_test_id("stDownloadButton").get_by_role("button").click()
    path = Path(download.value.path())
    with open(path, encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    return [
        {name: next(cell for heading, cell in row.items() if name in heading.lower())
         for name in COLUMNS}
        for row in rows
    ]


def edit_cell(page: Page, grid: Locator, row_text: str, heading: str, value: str) -> None:
    """Type a new value in a table, in the first row that holds row_text."""
    headings = grid.locator("thead th").all_text_contents()
    column = next(i for i, text in enumerate(headings) if about(heading).search(text))
    cell = grid.locator("tbody tr").filter(has_text=row_text).first.locator("td").nth(column)
    expect(cell).to_be_attached()

    for _ in range(3):
        _select(page, grid, cell)
        page.keyboard.press("Enter")
        editor = page.locator("#portal input").first
        expect(editor).to_be_visible()
        editor.fill(value)
        page.wait_for_timeout(300)
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        if cell.text_content() == value:
            return
        page.keyboard.press("Escape")
    raise AssertionError(f"Could not type {value!r} in {heading!r}. It shows {cell.text_content()!r}.")


def _select(page: Page, grid: Locator, cell: Locator) -> None:
    grid.scroll_into_view_if_needed()
    first = grid.locator("tbody td").first
    first.evaluate("cell => cell.focus()")
    page.wait_for_timeout(200)
    (column, row), (first_column, first_row) = (
        map(int, c.get_attribute("id").rsplit("-", 2)[1:]) for c in (cell, first)
    )
    for key, times in (("ArrowDown", row - first_row), ("ArrowRight", column - first_column)):
        for _ in range(times):
            page.keyboard.press(key)
    expect(cell).to_have_attribute("aria-selected", "true")
