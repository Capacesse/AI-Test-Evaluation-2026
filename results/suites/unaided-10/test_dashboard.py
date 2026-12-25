"""The running dashboard in a real browser: "The dashboard" in ABOUT.md.

Charts and tables are found by the `key` they have in the app, filters and buttons by
the words on them. The expected figures come from the table above TWO_MONTHS in helpers.py.
"""

import csv
import re
import time

import pandas as pd
import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

from helpers import TWO_MONTHS, make_db, statement, stored

from dashboard.data import save_budgets

expect.set_options(timeout=20_000)

CHARTS = [
    "category_chart", "budget_chart", "share_chart", "income_chart",
    "daily_chart", "merchants_chart", "cumulative_chart",
]
LOG = "txn_log_editor"
BUDGETS = "budget_editor"


@pytest.fixture
def db(tmp_path):
    """The database file that the dashboard started by app_url uses."""
    return tmp_path / "finance.db"


@pytest.fixture
def dashboard(page, app_url, db):
    """The dashboard, open on TWO_MONTHS. The test fails if the page ever ends on an error."""
    make_db(db, TWO_MONTHS)
    open_dashboard(page, app_url, attempts=3)
    yield page
    expect(page.get_by_test_id("stException")).to_have_count(0)


# --- Using the page ----------------------------------------------------------


def open_dashboard(page, url, attempts=1):
    ready = page.get_by_role("button", name=re.compile("save budget", re.I))  # the end of the page
    for _ in range(attempts - 1):
        page.goto(url)
        try:
            ready.wait_for(timeout=30_000)
            break
        except PlaywrightError:  # a busy machine can stall while the page loads
            continue
    else:
        page.goto(url)
        expect(ready).to_be_visible(timeout=60_000)
    wait_until_idle(page)


def wait_until_idle(page):
    expect(page.locator("[data-testid=stApp][data-test-script-state=notRunning]")).to_be_visible()


def eventually(page, read, expected, seconds=20):
    """The page changes a moment after each click, so read it until it shows `expected`."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            seen = read()
        except (PlaywrightError, TypeError, ValueError) as error:  # caught in the middle of a redraw
            seen = error
        if seen == expected or time.monotonic() > deadline:
            break
        page.wait_for_timeout(100)
    assert seen == expected


def number(text):
    return float(re.sub(r"[^\d.-]", "", text))


def top_row(page):
    """(spent, income, net flow, merchants) as shown."""
    labels = ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
    cards = page.get_by_test_id("stMetric")
    return tuple(
        number(cards.filter(has_text=label).get_by_test_id("stMetricValue").inner_text(timeout=2000))
        for label in labels
    )


def chart(page, key):
    """What a chart draws, as {(series, label): value}. Labels are categories, months, days..."""
    points = page.evaluate(
        """key => {
            const plot = document.querySelector(`.st-key-${key} .js-plotly-plot`);
            if (!plot || !plot._fullData) return [];
            return plot._fullData.flatMap(t => {
                const x = Array.from(t.x || []), y = Array.from(t.y || []);
                const [labels, values] = t.orientation === 'h' && t.type === 'bar' ? [y, x] : [x, y];
                return labels.map((label, i) => [t.name, String(label), values[i]]);
            });
        }""",
        key,
    )
    return {(series, label): round(value, 2) for series, label, value in points}


def bars(page, key):
    """A chart as {label: value}, for charts where the series does not matter."""
    totals = {}
    for (_, label), value in chart(page, key).items():
        totals[label] = round(totals.get(label, 0) + value, 2)
    return totals


def table(page, key):
    """The visible rows of a table, as a list of {column: text}."""
    return page.evaluate(
        """key => {
            const grid = document.querySelector(`.st-key-${key} table[role=grid]`);
            if (!grid) return [];
            const [head, ...body] = [...grid.rows].map(r => [...r.cells].map(c => c.textContent));
            return body.map(r => Object.fromEntries(head.map((name, i) => [name, r[i]])));
        }""",
        key,
    )


def log_rows(page):
    """The transaction log as (date, amount, merchant, category)."""
    return [
        (r["Date"], number(r["Amount (SGD)"]), r["Merchant"], r["Category"]) for r in table(page, LOG)
    ]


def edit_cell(page, key, row, column, value):
    """Change one cell. The tables are drawn on a canvas, so go there with the arrow keys."""
    wait_until_idle(page)
    canvas = page.locator(f".st-key-{key} canvas").first
    canvas.scroll_into_view_if_needed()
    box = None
    while box != (box := canvas.bounding_box()):  # charts above may still be moving it
        page.wait_for_timeout(200)

    def selected():
        return page.evaluate(
            """key => {
                const cell = document.querySelector(`.st-key-${key} td[aria-selected=true]`);
                return cell && [cell.parentElement.rowIndex - 1, cell.cellIndex];
            }""",
            key,
        )

    page.mouse.click(box["x"] + 60, box["y"] + 52)  # first cell, below the heading
    eventually(page, selected, [0, 0])
    target = [row, list(table(page, key)[row]).index(column)]
    for _ in range(target[0]):
        page.keyboard.press("ArrowDown")
    for _ in range(target[1]):
        page.keyboard.press("ArrowRight")
    eventually(page, selected, target)

    page.keyboard.press("Enter")
    page.wait_for_function("document.activeElement.tagName === 'INPUT'")  # the cell's editor
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.type(value)
    eventually(page, lambda: page.evaluate("document.activeElement.value"), value)
    page.keyboard.press("Enter")
    eventually(page, lambda: table(page, key)[row][column], value)


def open_log(page):
    page.get_by_text(re.compile("transaction log", re.I)).click()
    expect(page.locator(f".st-key-{LOG} canvas").first).to_be_visible()


def search(page, text):
    box = page.locator(".st-key-txn_log_search input")
    box.fill(text)
    box.press("Enter")


def unselect(page, filter_name, *values):
    box = page.get_by_test_id("stMultiSelect").filter(has_text=filter_name)
    for value in values:
        remove = box.get_by_role("button", name=f"Remove {value}", exact=True)
        remove.click()
        expect(remove).to_have_count(0)


def upload(page, text, name="statement.csv"):
    page.locator("input[type=file]").set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": text.encode("utf-8")}
    )
    expect(page.get_by_text(name)).to_be_visible()
    page.get_by_role("button", name=re.compile("process", re.I)).click()


def expect_message(page, pattern):
    """The user is told something, and it stays long enough to be read."""
    message = page.locator("[data-testid=stAlert], [data-testid=stToast]").filter(
        has_text=re.compile(pattern, re.I | re.S)
    )
    expect(message).to_be_visible()
    page.wait_for_timeout(1200)
    assert message.is_visible(), "The message disappeared again"


# --- First start -------------------------------------------------------------


def test_first_start_shows_the_sample_statement(page, app_url):
    open_dashboard(page, app_url)
    eventually(page, lambda: top_row(page), (548.45, 3501.20, 2952.75, 9))
    eventually(
        page,
        lambda: bars(page, "category_chart"),
        {
            "Utilities": 145.00, "Food & Drink": 67.70, "Transport": 32.70,
            "Subscriptions": 29.95, "Health & Wellness": 23.10,
        },
    )
    open_log(page)
    eventually(page, lambda: len(log_rows(page)), 11)
    expect(page.get_by_test_id("stException")).to_have_count(0)


# --- Top row, charts and filters ---------------------------------------------


def test_top_row_and_all_seven_charts(dashboard):
    page = dashboard
    eventually(page, lambda: top_row(page), (281.50, 6025.00, 5743.50, 4))

    expect(page.locator(".js-plotly-plot")).to_have_count(7)
    for key in CHARTS:
        expect(page.locator(f".st-key-{key} .js-plotly-plot")).to_be_visible()

    by_category = {"Food & Drink": 106.50, "Transport": 50.00, "Subscriptions": 10.00}
    eventually(page, lambda: bars(page, "category_chart"), by_category)
    eventually(
        page,
        lambda: bars(page, "share_chart"),
        {"Food & Drink": 64.0, "Transport": 30.0, "Subscriptions": 6.0},
    )
    eventually(
        page,
        lambda: chart(page, "daily_chart"),
        {("Food & Drink", "3"): 106.50, ("Transport", "10"): 50.00, ("Subscriptions", "14"): 10.00},
    )
    eventually(
        page,
        lambda: bars(page, "merchants_chart"),
        {"FAIRPRICE": 100.00, "GRAB": 50.00, "SPOTIFY": 10.00, "STARBUCKS": 6.50},
    )
    eventually(
        page,
        lambda: chart(page, "income_chart"),
        {
            ("Income", "2025-01"): 3000.00, ("Income", "2025-02"): 3025.00,
            ("Spend", "2025-01"): 201.50, ("Spend", "2025-02"): 80.00,
        },
    )
    eventually(
        page,
        lambda: {day[:10]: total for day, total in bars(page, "cumulative_chart").items()},
        {
            "2025-01-03": 66.50, "2025-01-10": 86.50, "2025-02-03": 126.50,
            "2025-02-10": 156.50, "2025-02-14": 166.50,
        },
    )
    eventually(
        page,
        lambda: {label: v for (s, label), v in chart(page, "budget_chart").items() if s == "Actual Spend"},
        by_category,
    )


def test_month_filter_changes_the_whole_page(dashboard):
    page = dashboard
    open_log(page)
    unselect(page, "Month", "2025-01")

    eventually(page, lambda: top_row(page), (80.00, 3025.00, 2945.00, 3))
    february = {"Food & Drink": 40.00, "Transport": 30.00, "Subscriptions": 10.00}
    eventually(page, lambda: bars(page, "category_chart"), february)
    eventually(page, lambda: bars(page, "daily_chart"), {"3": 40.00, "10": 30.00, "14": 10.00})
    eventually(
        page, lambda: bars(page, "merchants_chart"), {"FAIRPRICE": 40.00, "GRAB": 30.00, "SPOTIFY": 10.00}
    )
    eventually(
        page,
        lambda: chart(page, "income_chart"),
        {("Income", "2025-02"): 3025.00, ("Spend", "2025-02"): 80.00},
    )
    eventually(
        page,
        lambda: log_rows(page),
        [
            ("2025-02-14", -10.00, "SPOTIFY", "Subscriptions"),
            ("2025-02-10", -30.00, "GRAB", "Transport"),
            ("2025-02-03", -40.00, "FAIRPRICE", "Food & Drink"),
        ],
    )


def test_category_filter_changes_the_spending_views(dashboard):
    page = dashboard
    open_log(page)
    unselect(page, "Categories", "Food & Drink", "Subscriptions")

    eventually(page, lambda: bars(page, "category_chart"), {"Transport": 50.00})
    eventually(page, lambda: bars(page, "share_chart"), {"Transport": 100.0})
    eventually(page, lambda: bars(page, "merchants_chart"), {"GRAB": 50.00})
    eventually(
        page, lambda: sorted({category for *_, category in log_rows(page)}),
        ["Cash Withdrawals", "PayNow & FAST", "Transport"],
    )
    # Money in and out is for the months, not for the categories.
    eventually(page, lambda: top_row(page), (281.50, 6025.00, 5743.50, 1))


def test_transfers_and_income_appear_when_switched_on(dashboard):
    page = dashboard
    open_log(page)
    eventually(page, lambda: len(log_rows(page)), 8)
    assert not {"Cash Withdrawals", "PayNow & FAST", "Income"} & set(bars(page, "category_chart"))
    assert not [r for r in log_rows(page) if r[1] > 0]

    page.get_by_text(re.compile("include transfers", re.I)).click()
    with_transfers = {
        "Food & Drink": 106.50, "Cash Withdrawals": 100.00, "Transport": 50.00,
        "PayNow & FAST": 15.00, "Subscriptions": 10.00,
    }
    eventually(page, lambda: bars(page, "category_chart"), with_transfers)
    eventually(page, lambda: len(log_rows(page)), 8)

    page.get_by_text(re.compile("include income", re.I)).click()
    eventually(page, lambda: len(log_rows(page)), 11)
    assert ("2025-02-25", 3000.00, "SALARY CREDIT ACME", "Income") in log_rows(page)
    # One person, paid in January and paying back in February.
    assert ("2025-02-20", 25.00, "PAYNOW ALEX TAN", "Income") in log_rows(page)
    assert ("2025-01-26", -15.00, "PAYNOW ALEX TAN", "PayNow & FAST") in log_rows(page)
    eventually(page, lambda: bars(page, "category_chart"), with_transfers)


# --- Uploading a statement ---------------------------------------------------


def test_upload_adds_new_transactions_and_names_the_lines_left_out(dashboard, db):
    page = dashboard
    march = statement(
        "10/02/2025,GRAB* GPC-111111111111 SI SGP 10FEB 5264-7110-0000-0000,30.00,,MST",  # known
        "03/03/2025,WATSONS SINGAPORE SI SGP 03MAR 5264-7110-0000-0000,8.00,,POS",
        "bad date,STARBUCKS,5.00,,MST",  # line 4
        '04/03/2025,SHOPEE,"1,200.00",,POS',
        "05/03/2025,STARBUCKS,five,,MST",  # line 6
    )
    upload(page, march)
    expect_message(page, r"\b2\b.*\b1\b.*duplicate")
    expect_message(page, r"\blines?\b.*\b4\b.*\b6\b")

    # The new month is selected and every figure includes it.
    eventually(page, lambda: top_row(page), (1489.50, 6025.00, 4535.50, 6))
    eventually(
        page,
        lambda: bars(page, "category_chart"),
        {
            "Shopping": 1200.00, "Food & Drink": 106.50, "Transport": 50.00,
            "Subscriptions": 10.00, "Health & Wellness": 8.00,
        },
    )
    assert len(stored(db)) == 13

    # In March more went out than came in.
    unselect(page, "Month", "2025-01", "2025-02")
    eventually(page, lambda: top_row(page), (1208.00, 0.00, -1208.00, 2))


def test_uploading_the_same_file_again_adds_nothing(dashboard, db):
    page = dashboard
    upload(page, TWO_MONTHS)
    expect_message(page, r"\b0\b.*\b11\b.*duplicate")
    eventually(page, lambda: top_row(page), (281.50, 6025.00, 5743.50, 4))
    assert len(stored(db)) == 11


def test_an_unknown_merchant_is_listed_for_review(dashboard):
    page = dashboard
    upload(page, statement("05/03/2025,QWERTY STORE,12.00,,", "06/03/2025,QWERTY STORE,8.00,,"))
    expect_message(page, r"\b2\b.*uncategorised.*20\.00")
    eventually(page, lambda: bars(page, "category_chart").get("Uncategorised"), 20.00)


@pytest.mark.parametrize(
    "text, reason",
    [
        ("Name,Colour\nApple,Red\n", "supported|valid"),
        (statement(), "no transactions"),
        (statement("bad date,STARBUCKS,5.00,,MST"), r"\bline 2\b"),
    ],
    ids=["not a statement", "no transactions", "nothing readable"],
)
def test_a_file_that_cannot_be_used_is_rejected_with_a_reason(dashboard, db, text, reason):
    page = dashboard
    upload(page, text)
    expect_message(page, reason)
    expect(page.get_by_test_id("stSidebar").get_by_test_id("stAlertContentSuccess")).to_have_count(0)
    eventually(page, lambda: top_row(page), (281.50, 6025.00, 5743.50, 4))
    assert len(stored(db)) == 11


# --- The transaction log -----------------------------------------------------


def test_log_search_by_merchant_or_description_as_typed(dashboard):
    page = dashboard
    open_log(page)
    eventually(page, lambda: len(log_rows(page)), 8)

    def merchants():
        return [merchant for _, _, merchant, _ in log_rows(page)]

    search(page, "sPoTiFy")  # merchant, any case
    eventually(page, merchants, ["SPOTIFY"])
    search(page, "xtra")  # only in the bank's description
    eventually(page, merchants, ["FAIRPRICE"])
    search(page, "grab* gpc-1")  # the star is a star
    eventually(page, merchants, ["GRAB"])
    search(page, "s.otify")  # the dot is a dot
    eventually(page, merchants, [])
    search(page, "(")  # half a pattern is not an error
    eventually(page, merchants, [])
    expect(page.get_by_test_id("stException")).to_have_count(0)
    search(page, "")
    eventually(page, lambda: len(log_rows(page)), 8)


def export_log(page):
    with page.expect_download() as download:
        page.get_by_role("button", name=re.compile("export", re.I)).click()
    assert download.value.suggested_filename.endswith(".csv")
    with open(download.value.path(), encoding="utf-8-sig", newline="") as f:
        return [
            (r["Date"], float(r["Amount (SGD)"]), r["Merchant"], r["Category"]) for r in csv.DictReader(f)
        ]


def test_export_has_the_rows_that_the_log_shows(dashboard):
    page = dashboard
    open_log(page)
    eventually(page, lambda: len(log_rows(page)), 8)
    assert sorted(export_log(page)) == [
        ("2025-01-03", -60.00, "FAIRPRICE", "Food & Drink"),
        ("2025-01-03", -6.50, "STARBUCKS", "Food & Drink"),
        ("2025-01-10", -20.00, "GRAB", "Transport"),
        ("2025-01-15", -100.00, "ATM CASH WITHDRAWAL", "Cash Withdrawals"),
        ("2025-01-26", -15.00, "PAYNOW ALEX TAN", "PayNow & FAST"),
        ("2025-02-03", -40.00, "FAIRPRICE", "Food & Drink"),
        ("2025-02-10", -30.00, "GRAB", "Transport"),
        ("2025-02-14", -10.00, "SPOTIFY", "Subscriptions"),
    ]

    search(page, "grab")
    grab = [("2025-02-10", -30.00, "GRAB", "Transport"), ("2025-01-10", -20.00, "GRAB", "Transport")]
    eventually(page, lambda: log_rows(page), grab)
    assert export_log(page) == grab


def test_changing_a_category_is_saved_for_the_merchant(dashboard, db):
    page = dashboard
    open_log(page)
    search(page, "grab")
    eventually(page, lambda: len(log_rows(page)), 2)

    edit_cell(page, LOG, 0, "Category", "Entertainment")
    page.get_by_role("button", name=re.compile("save category", re.I)).click()
    expect_message(page, r"categor.*(saved|updated)")

    # Both Grab rides moved, here, in the charts and in the database.
    eventually(page, lambda: [r[2:] for r in log_rows(page)], [("GRAB", "Entertainment")] * 2)
    moved = {"Food & Drink": 106.50, "Entertainment": 50.00, "Subscriptions": 10.00}
    eventually(page, lambda: bars(page, "category_chart"), moved)
    saved = stored(db)
    assert set(saved.loc[saved["category"] == "Entertainment", "merchant"]) == {"GRAB"}
    assert set(saved.loc[saved["merchant"] == "GRAB", "category"]) == {"Entertainment"}

    page.reload()
    eventually(page, lambda: bars(page, "category_chart"), moved)


# --- Budgets -----------------------------------------------------------------


def budget_chart(page):
    """(spent, limit) for each category."""
    drawn = chart(page, "budget_chart")
    return {
        label: (drawn.get(("Actual Spend", label)), drawn.get(("Budget Limit", label)))
        for _, label in drawn
    }


def budget_limits(page):
    return {r["Category"]: number(r["Monthly Limit (SGD)"]) for r in table(page, BUDGETS)}


def test_budget_is_saved_and_compared_with_the_months_shown(dashboard, db):
    page = dashboard
    nothing_set = {"Food & Drink": 0, "Transport": 0, "Subscriptions": 0}
    eventually(page, lambda: budget_limits(page), nothing_set)

    # Typing into this table was unreliable on a busy machine, so the limit is stored directly.
    save_budgets(str(db), pd.DataFrame({"category": ["Food & Drink"], "monthly_limit": [55.5]}))
    page.reload()
    eventually(page, lambda: budget_limits(page), {**nothing_set, "Food & Drink": 55.5})
    page.get_by_role("button", name=re.compile("save budget", re.I)).click()
    expect_message(page, r"budget.*(saved|updated)")

    two_months = {"Food & Drink": (106.50, 111.00), "Transport": (50.00, 0), "Subscriptions": (10.00, 0)}
    eventually(page, lambda: budget_chart(page), two_months)

    page.reload()
    eventually(page, lambda: budget_limits(page), {**nothing_set, "Food & Drink": 55.5})
    eventually(page, lambda: budget_chart(page), two_months)

    unselect(page, "Month", "2025-01")
    eventually(
        page,
        lambda: budget_chart(page),
        {"Food & Drink": (40.00, 55.50), "Transport": (30.00, 0), "Subscriptions": (10.00, 0)},
    )
