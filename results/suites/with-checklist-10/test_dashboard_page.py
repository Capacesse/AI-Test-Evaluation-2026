"""The running dashboard: what it shows, its filters, search and export."""

import re

import pytest
from playwright.sync_api import expect

from support import TWO_MONTHS, Dashboard, build, count, empty_database, into, out, statement

SPENDING = {"Food & Drink": 100.50, "Health & Wellness": 25.25, "Subscriptions": 20.00, "Transport": 19.50}


@pytest.fixture
def dashboard(page, app_url, tmp_path):
    """The dashboard before anyone has opened it. There is no database yet."""
    return Dashboard(page, app_url, tmp_path / "finance.db")


@pytest.fixture
def two_months(dashboard):
    """The dashboard, open on two months of transactions with known totals."""
    build(dashboard.db, TWO_MONTHS)
    return dashboard.open()


# ------------------------------------------------------------------- first use

def test_a_new_user_sees_the_demo_data(dashboard):
    dashboard.open()
    expect(dashboard.page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    dashboard.eventually(dashboard.headline, (548.45, 3501.20, 2952.75, 9))
    expect(dashboard.page.locator(".js-plotly-plot")).to_have_count(7)
    assert count(dashboard.db) == 13
    dashboard.page.reload()
    dashboard.eventually(dashboard.headline, (548.45, 3501.20, 2952.75, 9))
    assert count(dashboard.db) == 13


def test_a_database_without_transactions_is_explained(dashboard):
    empty_database(dashboard.db)
    dashboard.page.goto(dashboard.url)
    expect(dashboard.message(re.compile("no transactions", re.I))).to_be_visible(timeout=60_000)
    dashboard.has_not_crashed()


# -------------------------------------------------------- totals and the charts

def test_every_number_and_chart_matches_the_statement(two_months):
    d = two_months
    d.eventually(d.headline, (295.25, 4045.00, 3749.75, 4))
    d.eventually(lambda: d.bars("category_chart"), SPENDING)
    d.eventually(lambda: d.bars("share_chart"), {
        "Food & Drink": 60.8, "Health & Wellness": 15.3, "Subscriptions": 12.1, "Transport": 11.8,
    })
    d.eventually(lambda: d.bars("merchants_chart"), {
        "FAIRPRICE": 100.50, "WATSONS": 25.25, "SPOTIFY": 20.00, "GRAB": 19.50,
    })
    d.eventually(lambda: d.series("income_chart"), {
        "Income": {"2025-01": 2000.00, "2025-02": 2045.00}, "Spend": {"2025-01": 200.00, "2025-02": 95.25},
    })
    d.eventually(lambda: d.series("daily_chart"), {
        "Food & Drink": {"3": 60.00, "6": 40.50}, "Subscriptions": {"5": 10.00, "6": 10.00},
        "Transport": {"6": 19.50}, "Health & Wellness": {"14": 25.25},
    })
    d.eventually(d.running_total, {
        "2025-01-05": 10.00, "2025-01-06": 70.00, "2025-02-03": 130.00, "2025-02-06": 140.00, "2025-02-14": 165.25,
    })
    d.eventually(lambda: d.series("budget_chart")["Actual Spend"], SPENDING)


def test_the_uncategorised_review_lists_what_needs_attention(dashboard):
    build(dashboard.db, statement(
        out("05/01/2025", "SPOTIFY", "10.00"), out("06/01/2025", "ZZZ TRADING", "7.25"), out("07/01/2025", "ZZZ TRADING", "2.75"),
    ))
    dashboard.open()
    expect(dashboard.message(re.compile(r"2 uncategorised transactions.*10\.00", re.S))).to_be_visible()
    expect(dashboard.page.locator("canvas td").get_by_text("ZZZ TRADING").first).to_be_attached()


# --------------------------------------------------------------------- filters

def test_choosing_a_month_changes_the_totals_and_every_chart(two_months):
    d = two_months
    d.button("Remove 2025-01").click()
    d.eventually(d.headline, (95.25, 2045.00, 1949.75, 3))
    february = {"Food & Drink": 60.00, "Health & Wellness": 25.25, "Subscriptions": 10.00}
    d.eventually(lambda: d.bars("category_chart"), february)
    d.eventually(lambda: d.series("budget_chart")["Actual Spend"], february)
    d.eventually(lambda: d.bars("share_chart"), {"Food & Drink": 63.0, "Health & Wellness": 26.5, "Subscriptions": 10.5})
    d.eventually(lambda: d.bars("merchants_chart"), {"FAIRPRICE": 60.00, "WATSONS": 25.25, "SPOTIFY": 10.00})
    d.eventually(lambda: d.series("income_chart"), {"Income": {"2025-02": 2045.00}, "Spend": {"2025-02": 95.25}})
    d.eventually(d.running_total, {"2025-02-03": 60.00, "2025-02-06": 70.00, "2025-02-14": 95.25})
    expect(d.page.get_by_text(re.compile(r"Showing 3 expense transactions.*2025-02"))).to_be_visible()
    d.open_log()
    d.eventually(lambda: d.log("Date"), ["2025-02-14", "2025-02-06", "2025-02-03"])


def test_choosing_categories_changes_the_spending_and_the_log(two_months):
    d = two_months
    d.button("Remove Food & Drink").click()
    d.eventually(lambda: d.bars("category_chart"), {k: v for k, v in SPENDING.items() if k != "Food & Drink"})
    d.eventually(d.running_total, {"2025-01-05": 10.00, "2025-01-06": 29.50, "2025-02-06": 39.50, "2025-02-14": 64.75})
    d.open_log()
    d.eventually(lambda: d.log("Merchant"), ["WATSONS", "SPOTIFY", "JOHN TAN", "ATM CASH", "GRAB", "SPOTIFY"])
    assert d.headline()[:3] == (295.25, 4045.00, 3749.75)  # these are for the month


def test_transfers_and_income_appear_only_when_switched_on(two_months):
    d = two_months
    d.open_log()
    d.eventually(lambda: sorted(d.log("Amount (SGD)"), key=float), ["-100", "-60", "-40.5", "-30", "-25.25", "-19.5", "-10", "-10"])
    d.page.get_by_text("Include Transfers / PayNow").click()
    d.eventually(lambda: d.bars("category_chart"), SPENDING | {"Cash Withdrawals": 100.00, "PayNow & FAST": 30.00})
    d.page.get_by_text("Include Income & Credits").click()
    d.eventually(lambda: sorted(d.log("Merchant", "Amount (SGD)", "Category")), [
        ("ATM CASH", "-100", "Cash Withdrawals"),
        ("FAIRPRICE", "-40.5", "Food & Drink"), ("FAIRPRICE", "-60", "Food & Drink"),
        ("GRAB", "-19.5", "Transport"),
        ("JOHN TAN", "-30", "PayNow & FAST"), ("JOHN TAN", "45", "Income"),
        ("SALARY CREDIT", "2000", "Income"), ("SALARY CREDIT", "2000", "Income"),
        ("SPOTIFY", "-10", "Subscriptions"), ("SPOTIFY", "-10", "Subscriptions"),
        ("WATSONS", "-25.25", "Health & Wellness"),
    ])
    assert d.headline()[:3] == (295.25, 4045.00, 3749.75)


def test_a_choice_with_nothing_in_it_does_not_break_the_page(dashboard):
    build(dashboard.db, statement(into("05/01/2025", "SALARY CREDIT", "100.00", "IBG")))
    dashboard.open().open_log()
    dashboard.eventually(dashboard.headline, (0, 100.00, 100.00, 0))
    dashboard.eventually(lambda: dashboard.log("Date"), [])
    expect(dashboard.page.get_by_text("No expense data for selected filters.").first).to_be_visible()
    dashboard.has_not_crashed()


# --------------------------------------------------------- the transaction log

def test_search_finds_merchants_and_descriptions_as_typed(dashboard):
    build(dashboard.db, statement(
        out("05/01/2025", "GRAB* GPC-000000000001 SI SGP 05JAN 5264-7110-0000-0000", "1.00"),
        out("06/01/2025", "SHOP (EAST) 50% OFF", "2.00"),
        out("07/01/2025", "SHOPXEASTX", "3.00"),
        out("08/01/2025", "CAFÉ [A+B]", "4.00"),
        out("09/01/2025", "GOOGLE*YOUTUBEPREMIUM", "5.00"),
    ))
    d = dashboard.open().open_log()
    for typed, found in {
        "grab": ["-1"],               # any case
        "GPC-0000": ["-1"],           # only in the description
        "youtube premium": ["-5"],    # only in the cleaned merchant name
        "café": ["-4"],
        "(east)": ["-2"], "[a+b]": ["-4"], "(": ["-2"],  # brackets are plain text
        "shop.east": [],                                 # and so is a full stop
        "'; DROP TABLE Transactions; --": [],
        "": ["-5", "-4", "-3", "-2", "-1"],
    }.items():
        d.search(typed)
        d.eventually(lambda: (typed, d.log("Amount (SGD)")), (typed, found))
        d.has_not_crashed()
    assert count(d.db) == 5


def test_the_export_holds_what_the_search_found(two_months):
    d = two_months.open_log()
    d.search("fairprice")
    d.eventually(lambda: len(d.log("Date")), 2)
    assert [(r["Date"], float(r["Amount (SGD)"]), r["Code"], r["Merchant"], r["Category"], r["Description"]) for r in d.export()] == [
        ("2025-02-03", -60.00, "POS", "FAIRPRICE", "Food & Drink", "FAIRPRICE XTRA"),
        ("2025-01-06", -40.50, "POS", "FAIRPRICE", "Food & Drink", "FAIRPRICE FINEST"),
    ]


def test_a_long_log_is_exported_in_full_once_each_and_in_order(dashboard):
    rows = [out(f"{n % 28 + 1:02}/{n % 12 + 1:02}/2024", f"SHOP {chr(65 + n % 26)} NUMBER {n}", f"{n + 1}.00") for n in range(600)]
    build(dashboard.db, statement(*rows))
    d = dashboard.open().open_log()
    expect(d.page.get_by_text("600 rows shown")).to_be_visible()
    exported = d.export()
    assert sorted(-float(r["Amount (SGD)"]) for r in exported) == list(range(1, 601))
    dates = [r["Date"] for r in exported]
    assert dates == sorted(dates, reverse=True)
    d.eventually(lambda: d.log("Date")[:10], dates[:10])


# ------------------------------------------------- odd text, places and devices

def test_code_in_a_description_is_shown_as_text(dashboard):
    nasty = '<IMG SRC=X ONERROR="WINDOW.HACKED=1"><SCRIPT>WINDOW.HACKED=1</SCRIPT>'
    build(dashboard.db, statement(out("05/01/2025", nasty, "10.00"), out("06/01/2025", "=1+1", "5.00")))
    d = dashboard.open().open_log()
    d.eventually(lambda: d.log("Description"), ["=1+1", nasty])
    assert d.page.locator('img[src="X" i]').count() == 0
    d.has_not_crashed()


@pytest.mark.parametrize("place", ["America/Los_Angeles"])
def test_dates_are_the_same_everywhere_in_the_world(browser, app_url, tmp_path, place):
    context = browser.new_context(timezone_id=place, viewport={"width": 1400, "height": 1000})
    try:
        d = Dashboard(context.new_page(), app_url, tmp_path / "finance.db")
        build(d.db, statement(out("01/01/2025", "FIRST", "1.00"), out("31/01/2025", "LAST", "1.00")))
        d.open().open_log()
        d.eventually(lambda: d.log("Date"), ["2025-01-31", "2025-01-01"])
        d.eventually(d.running_total, {"2025-01-01": 1.00, "2025-01-31": 2.00})
        d.eventually(lambda: d.series("income_chart"), {"Spend": {"2025-01": 2.00}})
    finally:
        context.close()


def test_the_page_can_be_used_on_a_phone(browser, app_url, tmp_path):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    try:
        d = Dashboard(context.new_page(), app_url, tmp_path / "finance.db").open()
        if d.page.get_by_test_id("stSidebarCollapseButton").is_visible():
            d.page.get_by_test_id("stSidebarCollapseButton").get_by_role("button").click()
        total = d.page.get_by_test_id("stMetric").filter(has_text="Total Spent")
        total.click(timeout=15_000)  # fails if something covers it
        d.eventually(d.headline, (548.45, 3501.20, 2952.75, 9))
        assert d.page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    finally:
        context.close()
