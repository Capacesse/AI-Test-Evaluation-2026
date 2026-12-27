"""The running dashboard, used through a browser the way its owner uses it.

Most tests put the TWO_MONTHS statement from helpers.py in the database before
opening the page. The rest start from the sample statement.
"""

import csv
import re
import time

import pytest
from playwright.sync_api import expect

from helpers import (
    HEADING, TWO_MONTHS, category_of, count_transactions, new_database, query, statement,
)

expect.set_options(timeout=20_000)

CHARTS = [
    "category_chart", "budget_chart", "share_chart", "income_chart",
    "daily_chart", "merchants_chart", "cumulative_chart",
]
SPENT_BY_CATEGORY = {
    "Shopping": 1234.50, "Food & Drink": 100.25, "Transport": 15.50,
    "Uncategorised": 12.00, "Subscriptions": 9.90,
}


@pytest.fixture
def db(tmp_path):
    """The database file of the dashboard that app_url starts."""
    return tmp_path / "finance.db"


@pytest.fixture
def two_months(page, app_url, db):
    """The dashboard, open on the TWO_MONTHS statement."""
    new_database(db, TWO_MONTHS)
    open_dashboard(page, app_url)
    return page


# --- using the page ---------------------------------------------------------------

def settle(page):
    """Wait until the app has finished reacting to the last action."""
    page.wait_for_timeout(400)
    page.wait_for_function(
        "() => { const app = document.querySelector('[data-testid=stApp]').dataset;"
        " return app.testScriptState === 'notRunning'"
        " && app.testConnectionState === 'CONNECTED'; }",
        timeout=30_000,
    )


def open_dashboard(page, url):
    page.goto(url)
    expect(page.locator(".js-plotly-plot")).to_have_count(len(CHARTS), timeout=60_000)
    settle(page)
    expect(page.locator('[data-testid="stException"]')).to_have_count(0)


def eventually(page, read, expected, timeout=20):
    """Wait until read() gives the expected value. Fail with what it gave instead."""
    deadline = time.monotonic() + timeout
    while (seen := read()) != expected and time.monotonic() < deadline:
        page.wait_for_timeout(200)
    assert seen == expected


def top_row(page) -> dict[str, float]:
    """The numbers in the top row, without their currency."""
    texts = page.evaluate(
        "() => [...document.querySelectorAll('[data-testid=stMetric]')].map(m => ["
        " m.querySelector('[data-testid=stMetricLabel]').innerText,"
        " m.querySelector('[data-testid=stMetricValue]').innerText])"
    )
    return {
        name: float(re.sub(r"[^\d.-]", "", value))
        for name in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
        for label, value in texts if name in label
    }


def figures(spent, income, net, merchants) -> dict[str, float]:
    return {
        "Total Spent": spent, "Total Income": income,
        "Net Flow": net, "Unique Merchants": merchants,
    }


def chart(page, key) -> dict[str, dict]:
    """What a chart draws, as {series: {label: value}}."""
    traces = page.evaluate(
        """key => {
            const types = {f8: Float64Array, f4: Float32Array, i8: BigInt64Array,
                i4: Int32Array, i2: Int16Array, i1: Int8Array,
                u4: Uint32Array, u2: Uint16Array, u1: Uint8Array};
            const plain = v => {
                if (v == null) return [];
                if (typeof v.bdata !== 'string') return Array.from(v);
                const bytes = Uint8Array.from(atob(v.bdata), c => c.charCodeAt(0));
                return Array.from(new types[v.dtype](bytes.buffer), Number);
            };
            const plot = document.querySelector(`.st-key-${key} .js-plotly-plot`);
            if (!plot || !plot.data) return [];
            return plot.data.map(t => ({
                name: t.name || '',
                labels: plain(t.orientation === 'h' ? t.y : t.x),
                values: plain(t.orientation === 'h' ? t.x : t.y),
            }));
        }""",
        key,
    )
    return {
        t["name"]: {label: round(value, 2) for label, value in zip(t["labels"], t["values"])}
        for t in traces
    }


def spending_by_category(page) -> dict[str, float]:
    """The category chart, where every category is a series with one bar."""
    return {label: value for bars in chart(page, "category_chart").values()
            for label, value in bars.items()}


def budget_chart(page) -> tuple[dict, dict]:
    """The budget chart's bars: (what was spent, the limits)."""
    series = chart(page, "budget_chart")
    limits = [bars for name, bars in series.items() if re.search("limit|budget", name, re.I)]
    spent = [bars for name, bars in series.items() if re.search("spen[dt]", name, re.I)]
    return (spent[0], limits[0]) if len(spent) == len(limits) == 1 else ({}, {})


def table(page, key) -> list[dict[str, str]]:
    """The rows an editable table shows. An empty one draws a blank row, which is skipped."""
    return page.evaluate(
        """key => {
            const grid = document.querySelector(`.st-key-${key} table`);
            if (!grid) return [];
            const names = [...grid.querySelectorAll('th')].map(h => h.textContent);
            return [...grid.querySelectorAll('tbody tr')]
                .map(row => [...row.querySelectorAll('td')].map(cell => cell.textContent))
                .filter(cells => cells.some(text => text))
                .map(cells => Object.fromEntries(cells.map((text, i) => [names[i], text])));
        }""",
        key,
    )


def edit_cell(page, key, row, column, text):
    """Type a new value in one cell of an editable table."""
    grid = page.locator(f".st-key-{key}")
    grid.scroll_into_view_if_needed()
    settle(page)
    names = grid.locator("th").all_text_contents()
    cell = grid.locator("tbody tr").nth(row).locator("td").nth(names.index(column))

    def selected():    # the first focus can land on the first cell instead
        cell.evaluate("cell => cell.focus()")
        page.wait_for_timeout(200)
        return cell.get_attribute("aria-selected")

    eventually(page, selected, "true")
    cell.evaluate("cell => cell.click()")
    editor = page.locator("#portal input")
    editor.fill(text)
    editor.press("Enter")
    expect(editor).to_have_count(0)
    page.wait_for_timeout(500)    # the table sends an edit after a short pause
    settle(page)


def open_log(page):
    page.get_by_text("Full Transaction Log").click()
    expect(page.locator(".st-key-txn_log_editor table")).to_be_attached()
    settle(page)


def search_log(page, text):
    box = page.get_by_label("Search by merchant or description")
    box.fill(text)
    box.press("Enter")
    settle(page)


def export_log(page) -> list[dict[str, str]]:
    """The rows of the CSV file behind the export button."""
    with page.expect_download() as download:
        page.get_by_role("button", name="Export to CSV").click()
    with open(download.value.path(), encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    settle(page)
    return rows


def choose_file(page, name, content):
    """Choose a file in the sidebar, without processing it."""
    if isinstance(content, str):
        content = content.encode("utf-8")
    page.locator('[data-testid="stFileUploader"] input[type="file"]').set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": content}
    )
    expect(page.locator('[data-testid="stFileUploader"]')).to_contain_text(name)
    settle(page)


def process(page):
    page.get_by_role("button", name="Process New Transactions").click()
    settle(page)


def message(page, kind, pattern):
    """A message box of a kind (Success, Warning or Error) with this text."""
    return page.locator(f'[data-testid="stAlertContent{kind}"]').filter(
        has_text=re.compile(pattern, re.IGNORECASE)
    )


def deselect(page, name):
    page.get_by_test_id("stSidebar").get_by_label(f"Remove {name}", exact=True).click()
    settle(page)


def switch(page, name):
    page.get_by_test_id("stSidebar").get_by_text(name, exact=True).click()
    settle(page)


# --- opening the dashboard -----------------------------------------------------------

def test_the_first_visit_shows_the_sample_statement(page, app_url, db):
    assert not db.exists()
    open_dashboard(page, app_url)

    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    eventually(page, lambda: top_row(page), figures(548.45, 3501.20, 2952.75, 9))
    for key in CHARTS:
        expect(page.locator(f".st-key-{key} .js-plotly-plot")).to_be_visible()
    assert spending_by_category(page) == {
        "Utilities": 145.00, "Food & Drink": 67.70, "Transport": 32.70,
        "Subscriptions": 29.95, "Health & Wellness": 23.10,
    }
    expect(message(page, "Success", "all transactions are categorised")).to_be_visible()
    assert count_transactions(db) == 13


def test_an_existing_database_is_shown_and_not_replaced(two_months, db):
    eventually(two_months, lambda: top_row(two_months), figures(1652.15, 3045.00, 1392.85, 5))
    assert count_transactions(db) == 11


# --- charts -----------------------------------------------------------------------------

def test_the_seven_charts(two_months):
    page = two_months
    assert spending_by_category(page) == SPENT_BY_CATEGORY

    assert budget_chart(page) == (SPENT_BY_CATEGORY, dict.fromkeys(SPENT_BY_CATEGORY, 0.0))

    shares = {c: v for bars in chart(page, "share_chart").values() for c, v in bars.items()}
    assert shares == pytest.approx({
        "Shopping": 89.97, "Food & Drink": 7.31, "Transport": 1.13,
        "Uncategorised": 0.87, "Subscriptions": 0.72,
    }, abs=0.06)

    assert chart(page, "income_chart") == {
        "Income": {"2025-01": 3000.00, "2025-02": 45.00},
        "Spend": {"2025-01": 265.65, "2025-02": 1386.50},
    }
    assert chart(page, "daily_chart") == {
        "Food & Drink": {5: 100.25}, "Subscriptions": {5: 9.90}, "Uncategorised": {5: 12.00},
        "Transport": {12: 15.50}, "Shopping": {14: 1234.50},
    }
    assert chart(page, "merchants_chart") == {
        "Shopping": {"CORNER STORE": 1234.50}, "Food & Drink": {"FAIRPRICE": 100.25},
        "Transport": {"GRAB": 15.50}, "Uncategorised": {"MYSTERY PLACE": 12.00},
        "Subscriptions": {"SPOTIFY": 9.90},
    }
    (running_total,) = chart(page, "cumulative_chart").values()
    assert {str(day)[:10]: total for day, total in running_total.items()} == {
        "2025-01-05": 50.15, "2025-01-12": 65.65, "2025-02-05": 137.65, "2025-02-14": 1372.15,
    }


def test_uncategorised_transactions_are_pointed_out(two_months):
    expect(message(two_months, "Warning", r"\b1 uncategorised.*12\.00")).to_be_visible()


# --- filters ------------------------------------------------------------------------------

def test_the_month_filter_changes_the_whole_page(two_months):
    page = two_months
    deselect(page, "2025-02")
    eventually(page, lambda: top_row(page), figures(265.65, 3000.00, 2734.35, 3))
    eventually(page, lambda: spending_by_category(page), {
        "Food & Drink": 40.25, "Transport": 15.50, "Subscriptions": 9.90,
    })
    eventually(page, lambda: chart(page, "income_chart"), {
        "Income": {"2025-01": 3000.00}, "Spend": {"2025-01": 265.65},
    })
    open_log(page)
    eventually(page, lambda: {r["Date"][:7] for r in table(page, "txn_log_editor")}, {"2025-01"})


def test_spending_more_than_was_earned_is_a_negative_flow(two_months):
    deselect(two_months, "2025-01")
    eventually(two_months, lambda: top_row(two_months), figures(1386.50, 45.00, -1341.50, 3))


def test_the_category_filter_changes_the_spending_views(two_months):
    page = two_months
    deselect(page, "Shopping")
    left = {c: v for c, v in SPENT_BY_CATEGORY.items() if c != "Shopping"}
    eventually(page, lambda: spending_by_category(page), left)
    # The totals are for the selected months, whatever the category.
    eventually(page, lambda: top_row(page), figures(1652.15, 3045.00, 1392.85, 4))
    eventually(page, lambda: chart(page, "merchants_chart"), {
        "Food & Drink": {"FAIRPRICE": 100.25}, "Transport": {"GRAB": 15.50},
        "Uncategorised": {"MYSTERY PLACE": 12.00}, "Subscriptions": {"SPOTIFY": 9.90},
    })
    open_log(page)
    log = [row["Merchant"] for row in table(page, "txn_log_editor")]
    assert "FAIRPRICE" in log and "CORNER STORE" not in log


def test_transfers_join_the_spending_views_when_switched_on(two_months):
    page = two_months
    transfers = {"Cash Withdrawals": 200.00, "PayNow & FAST": 30.00, "Transfers": 50.00}
    switch(page, "Include Transfers / PayNow")
    eventually(page, lambda: spending_by_category(page), SPENT_BY_CATEGORY | transfers)
    switch(page, "Include Transfers / PayNow")
    eventually(page, lambda: spending_by_category(page), SPENT_BY_CATEGORY)


def test_income_joins_the_log_when_switched_on(two_months):
    page = two_months

    def income():
        return sorted(
            (row["Merchant"], float(row["Amount (SGD)"]))
            for row in table(page, "txn_log_editor") if float(row["Amount (SGD)"]) > 0
        )

    open_log(page)
    assert income() == []
    switch(page, "Include Income & Credits")
    eventually(page, income, [("JOHN TAN", 45.00), ("SALARY CREDIT", 3000.00)])
    assert spending_by_category(page) == SPENT_BY_CATEGORY


# --- the transaction log --------------------------------------------------------------------

def test_searching_the_log(two_months):
    page = two_months
    open_log(page)
    everything = len(table(page, "txn_log_editor"))

    for typed, found in [
        ("fairprice", ["2025-02-05", "2025-01-05"]),    # a merchant, ignoring case
        ("05feb", ["2025-02-05"]),                      # only in the description
        ("GRAB* gpc", ["2025-01-12"]),                  # as typed, not as a pattern
        ("sp.tify", []),
        ("(", []),
    ]:
        search_log(page, typed)
        eventually(page, lambda: [row["Date"] for row in table(page, "txn_log_editor")], found)
        assert [row["Date"] for row in export_log(page)] == found, typed
        expect(page.locator('[data-testid="stException"]')).to_have_count(0)

    search_log(page, "")
    eventually(page, lambda: len(table(page, "txn_log_editor")), everything)


def test_exporting_the_log(two_months):
    page = two_months
    deselect(page, "2025-02")
    switch(page, "Include Income & Credits")
    open_log(page)
    eventually(page, lambda: len(table(page, "txn_log_editor")), 5)
    rows = export_log(page)
    assert [
        (r["Date"], float(r["Amount (SGD)"]), r["Code"], r["Merchant"], r["Category"])
        for r in sorted(rows, key=lambda r: (r["Date"], r["Merchant"]))
    ] == [
        ("2025-01-05", -40.25, "POS", "FAIRPRICE", "Food & Drink"),
        ("2025-01-05", -9.90, "MST", "SPOTIFY", "Subscriptions"),
        ("2025-01-12", -15.50, "", "GRAB", "Transport"),
        ("2025-01-25", 3000.00, "IBG", "SALARY CREDIT", "Income"),
        ("2025-01-28", -200.00, "AWL", "ATM CASH WITHDRAWAL", "Cash Withdrawals"),
    ]
    assert [r["Date"] for r in rows] == sorted((r["Date"] for r in rows), reverse=True)
    assert any(r["Description"].startswith("NTUC FAIRPRICE SI SGP 05JAN") for r in rows)


def test_changing_a_category_in_the_log(two_months, app_url, db):
    page = two_months
    saved = message(page, "Success", r"categor\w+.*(updated|saved)")
    after = {**SPENT_BY_CATEGORY, "Utilities": 100.25}
    del after["Food & Drink"]

    def shown():
        return [r["Category"] for r in table(page, "txn_log_editor") if r["Merchant"] == "FAIRPRICE"]

    open_log(page)
    merchants = [row["Merchant"] for row in table(page, "txn_log_editor")]
    edit_cell(page, "txn_log_editor", merchants.index("FAIRPRICE"), "Category", "Utilities")
    expect(saved).to_have_count(0)
    assert category_of(db, "FAIRPRICE") == "Food & Drink"

    page.get_by_role("button", name="Save Category Updates").click()
    expect(saved).to_be_visible()
    eventually(page, shown, ["Utilities", "Utilities"])
    eventually(page, lambda: spending_by_category(page), after)
    assert category_of(db, "FAIRPRICE") == "Utilities"
    assert category_of(db, "CORNER STORE") == "Shopping"

    open_dashboard(page, app_url)
    eventually(page, lambda: spending_by_category(page), after)


# --- budgets -----------------------------------------------------------------------------------

def test_setting_a_budget(two_months, app_url, db):
    page = two_months
    saved = message(page, "Success", "budget")

    def limits():
        return {row["Category"]: float(row["Monthly Limit (SGD)"]) for row in table(page, "budget_editor")}

    def charted():
        """The Food & Drink bars of the budget chart: spending and limit."""
        return [bars.get("Food & Drink") for bars in budget_chart(page)]

    eventually(page, limits, dict.fromkeys(SPENT_BY_CATEGORY, 0.0))
    expect(saved).to_have_count(0)
    row = list(limits()).index("Food & Drink")
    edit_cell(page, "budget_editor", row, "Monthly Limit (SGD)", "150.5")
    page.get_by_role("button", name="Save Budget Limits").click()
    expect(saved).to_be_visible()
    eventually(page, charted, [100.25, 301.00])    # two months are shown
    stored = query(db, "SELECT category, monthly_limit FROM Budgets WHERE monthly_limit > 0")
    assert stored == [("Food & Drink", 150.50)]

    open_dashboard(page, app_url)
    eventually(page, limits, {**dict.fromkeys(SPENT_BY_CATEGORY, 0.0), "Food & Drink": 150.50})
    eventually(page, charted, [100.25, 301.00])
    deselect(page, "2025-02")
    eventually(page, charted, [40.25, 150.50])


# --- uploading a statement ------------------------------------------------------------------------

def test_uploading_a_statement(page, app_url, db):
    open_dashboard(page, app_url)
    february = statement(
        "05/02/2025,CORNER STORE,\"1,000.50\",,POS",
        "06/02/2025,JOHN TAN,,45.00,ICT",
        "07/02/2025,NTUC FAIRPRICE,20.00,,POS",
    )
    after = figures(1568.95, 3546.20, 1977.25, 10)

    choose_file(page, "february.csv", february)
    process(page)
    expect(message(page, "Success", r"processed.*\b3 new")).to_be_visible()
    expect(message(page, "Warning", "left out")).to_have_count(0)
    eventually(page, lambda: top_row(page), after)
    eventually(page, lambda: chart(page, "income_chart").get("Income"),
               {"2025-01": 3501.20, "2025-02": 45.00})
    assert count_transactions(db) == 16

    process(page)
    expect(message(page, "Success", r"\b0 new.*\b3 duplicate")).to_be_visible()
    eventually(page, lambda: top_row(page), after)
    assert count_transactions(db) == 16


def test_uploading_a_statement_with_unreadable_rows(page, app_url, db):
    open_dashboard(page, app_url)
    choose_file(page, "february.csv", statement(
        "05/02/2025,CORNER STORE,10.00,,POS",
        "31/02/2025,CORNER STORE,20.00,,POS",
        "07/02/2025,CORNER STORE,30.00,,POS",
        "08/02/2025,CORNER STORE,forty,,POS",
    ))
    process(page)
    expect(message(page, "Success", r"\b2 new")).to_be_visible()
    expect(message(page, "Warning", r"\b3\b\D+\b5\b")).to_be_visible()
    eventually(page, lambda: top_row(page), figures(588.45, 3501.20, 2912.75, 10))
    assert count_transactions(db) == 15


def test_files_that_cannot_be_imported_are_refused_with_a_reason(page, app_url, db):
    open_dashboard(page, app_url)
    error = page.locator('[data-testid="stAlertContentError"]')
    for name, content, reason in [
        ("people.csv", "Name,Age\nAnn,30\n", "unsupported|not supported|not a"),
        ("heading.csv", HEADING + "\n", "no transactions"),
        ("empty.csv", "", r"\w+"),
        ("picture.csv", b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe", r"\w+"),
    ]:
        choose_file(page, name, content)
        expect(error).to_have_count(0)
        process(page)
        expect(error).to_have_count(1)
        expect(error).to_contain_text(re.compile(reason, re.IGNORECASE))
        expect(message(page, "Success", "processed")).to_have_count(0)
        assert count_transactions(db) == 13
    assert top_row(page) == figures(548.45, 3501.20, 2952.75, 9)
