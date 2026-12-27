"""The running dashboard: first visit, headline numbers, charts and filters."""

import pytest
from finance_helpers import (
    bars,
    build_database,
    chart,
    execute,
    expect_equal,
    expect_no_crash,
    export_log,
    log_table,
    main_area,
    metric,
    open_app,
    open_log,
    query,
    remove_filter,
    search_log,
    selected_filters,
    settle,
    sidebar,
    table_rows,
    tick,
)
from playwright.sync_api import expect

CHART_TITLES = [
    "Spend by Category",
    "Budget vs Actual Spend",
    "Category Share of Total Spend",
    "Income vs Spend by Month",
    "Daily Spending",
    "Top Merchants by Spend",
    "Running Spend Total",
]

TWO_MONTHS = [
    ("05/01/2025", "FAIRPRICE", "100.00", "", "POS"),        # Food & Drink
    ("20/01/2025", "NETFLIX", "15.00", "", "MST"),           # Subscriptions
    ("25/01/2025", "ATM CASH", "200.00", "", "AWL"),         # Cash Withdrawals
    ("28/01/2025", "SALARY CREDIT", "", "3,000.00", "IBG"),   # Income
    ("05/02/2025", "FAIRPRICE", "30.00", "", "POS"),
    ("06/02/2025", "GRAB", "1,012.50", "", ""),              # Transport
    ("07/02/2025", "JOHN TAN", "40.00", "", "ICT"),          # PayNow & FAST
    ("08/02/2025", "JOHN TAN", "", "25.00", "ICT"),          # Income
]


@pytest.fixture
def two_months(page, app_url, tmp_path):
    """The dashboard, open on January and February."""
    build_database(tmp_path / "finance.db", *TWO_MONTHS)
    open_app(page, app_url)
    return page


def expect_metrics(page, spent, income, net, merchants):
    expect(metric(page, "Total Spent")).to_have_text(spent)
    expect(metric(page, "Total Income")).to_have_text(income)
    expect(metric(page, "Net Flow")).to_have_text(net)
    expect(metric(page, "Unique Merchants")).to_have_text(merchants)


# --------------------------------------------------------------- first visit


def test_a_first_visit_shows_the_sample_statement(page, app_url, tmp_path):
    open_app(page, app_url)
    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    expect_metrics(page, "SGD 548.45", "SGD 3,501.20", "SGD 2,952.75", "9")
    expect(sidebar(page).get_by_text("13 total transactions")).to_be_visible()
    expect(page.get_by_text("Showing 9 expense transactions")).to_be_visible()
    expect(page.get_by_text("All transactions are categorised")).to_be_visible()
    expect_no_crash(page)
    assert query(tmp_path / "finance.db", "SELECT COUNT(*) FROM Transactions") == [(13,)]


def test_all_seven_charts_show_the_sample_numbers(page, app_url):
    open_app(page, app_url)
    expect(page.locator(".js-plotly-plot")).to_have_count(7)
    for title in CHART_TITLES:
        expect(page.locator(".js-plotly-plot").filter(has_text=title)).to_be_visible()

    by_category = {
        "Utilities": 145, "Food & Drink": 67.7, "Transport": 32.7,
        "Subscriptions": 29.95, "Health & Wellness": 23.1,
    }
    expect_equal(lambda: bars(page, "Spend by Category"), by_category)
    expect_equal(lambda: chart(page, "Budget vs Actual Spend")["Actual Spend"], by_category)
    expect_equal(lambda: bars(page, "Category Share of Total Spend"), {
        "Utilities": 48.6, "Food & Drink": 22.7, "Transport": 11.0,
        "Subscriptions": 10.0, "Health & Wellness": 7.7,
    })
    expect_equal(lambda: chart(page, "Income vs Spend by Month"), {
        "Income": {"2025-01": 3501.2}, "Spend": {"2025-01": 548.45},
    })
    expect_equal(lambda: bars(page, "Daily Spending"), {
        2: 45.3, 3: 9.99, 4: 14.2, 5: 18.5, 8: 23.1, 9: 15.98, 11: 3.98, 12: 145, 15: 22.4,
    })
    expect_equal(lambda: chart(page, "Daily Spending")["Food & Drink"], {2: 45.3, 15: 22.4})
    merchants = bars(page, "Top Merchants by Spend")
    assert len(merchants) == 9
    assert merchants["SINGAPORE POWER SERVICES"] == 145
    assert merchants["FAIRPRICE"] == 45.3
    running = {day[:10]: total for day, total in bars(page, "Running Spend Total").items()}
    assert running["2025-01-02"] == 45.3
    assert running["2025-01-03"] == 55.29
    assert running["2025-01-15"] == 298.45
    assert list(running.values()) == sorted(running.values())


def test_an_existing_database_is_shown_and_not_replaced(two_months, tmp_path):
    page = two_months
    expect_metrics(page, "SGD 1,397.50", "SGD 3,025.00", "SGD 1,627.50", "3")
    expect(sidebar(page).get_by_text("8 total transactions")).to_be_visible()
    assert query(tmp_path / "finance.db", "SELECT COUNT(*) FROM Transactions") == [(8,)]


def test_spending_more_than_income_shows_a_negative_net_flow(page, app_url, tmp_path):
    build_database(
        tmp_path / "finance.db",
        ("05/01/2025", "FAIRPRICE", "1,500.00", "", "POS"),
        ("06/01/2025", "SALARY CREDIT", "", "300.00", "IBG"),
    )
    open_app(page, app_url)
    expect_metrics(page, "SGD 1,500.00", "SGD 300.00", "SGD -1,200.00", "1")


def test_a_database_without_transactions_is_explained(page, app_url, tmp_path):
    db = build_database(tmp_path / "finance.db", ("05/01/2025", "ACME", "1", "", "POS"))
    execute(db, "DELETE FROM Transactions")
    page.goto(app_url)
    expect(page.get_by_test_id("stAlert").first).to_contain_text("no transactions")
    expect_no_crash(page)


def test_a_database_from_before_budgets_existed_still_opens(page, app_url, tmp_path):
    db = build_database(tmp_path / "finance.db", *TWO_MONTHS)
    execute(db, "DROP TABLE Budgets")
    open_app(page, app_url)
    expect(metric(page, "Total Spent")).to_have_text("SGD 1,397.50")
    expect_no_crash(page)


# ------------------------------------------------------------------- filters


def test_everything_is_selected_at_first(two_months):
    expect_equal(lambda: selected_filters(two_months), [
        "2025-01", "2025-02",
        "Cash Withdrawals", "Food & Drink", "Income", "PayNow & FAST", "Subscriptions",
        "Transport",
    ])


def test_month_filter_changes_every_number(two_months):
    page = two_months
    remove_filter(page, "2025-01")
    expect_metrics(page, "SGD 1,082.50", "SGD 25.00", "SGD -1,057.50", "2")
    february = {"Food & Drink": 30, "Transport": 1012.5}
    expect_equal(lambda: bars(page, "Spend by Category"), february)
    expect_equal(lambda: chart(page, "Budget vs Actual Spend")["Actual Spend"], february)
    expect_equal(lambda: chart(page, "Income vs Spend by Month"), {
        "Income": {"2025-02": 25}, "Spend": {"2025-02": 1082.5},
    })
    expect_equal(lambda: bars(page, "Daily Spending"), {5: 30, 6: 1012.5})
    expect_equal(lambda: bars(page, "Top Merchants by Spend"), {"FAIRPRICE": 30, "GRAB": 1012.5})
    expect_equal(lambda: list(bars(page, "Running Spend Total").values()), [30, 1042.5])
    assert {row["Date"][:7] for row in export_log(page)} == {"2025-02"}


def test_category_filter_changes_charts_and_log(two_months):
    page = two_months
    remove_filter(page, "Food & Drink")
    expect_equal(lambda: bars(page, "Spend by Category"), {"Subscriptions": 15, "Transport": 1012.5})
    expect_equal(lambda: bars(page, "Top Merchants by Spend"), {"NETFLIX": 15, "GRAB": 1012.5})
    assert "FAIRPRICE" not in {row["Merchant"] for row in export_log(page)}
    # The headline totals are for the selected months, whatever the category.
    expect_metrics(page, "SGD 1,397.50", "SGD 3,025.00", "SGD 1,627.50", "2")


def test_transfers_are_hidden_until_switched_on(two_months):
    page = two_months
    plain = {"Food & Drink": 130, "Subscriptions": 15, "Transport": 1012.5}
    expect_equal(lambda: bars(page, "Spend by Category"), plain)
    tick(page, "Include Transfers / PayNow")
    expect_equal(lambda: bars(page, "Spend by Category"), plain | {"Cash Withdrawals": 200, "PayNow & FAST": 40})
    expect_equal(lambda: bars(page, "Top Merchants by Spend")["ATM CASH"], 200)
    tick(page, "Include Transfers / PayNow")
    expect_equal(lambda: bars(page, "Spend by Category"), plain)


def test_income_is_hidden_until_switched_on(two_months):
    page = two_months
    assert all(float(row["Amount (SGD)"]) < 0 for row in export_log(page))
    tick(page, "Include Income & Credits")
    income = [r for r in export_log(page) if float(r["Amount (SGD)"]) > 0]
    assert [(r["Date"], r["Merchant"], float(r["Amount (SGD)"]), r["Category"]) for r in income] == [
        ("2025-02-08", "JOHN TAN", 25, "Income"),
        ("2025-01-28", "SALARY CREDIT", 3000, "Income"),
    ]
    assert "Income" not in bars(page, "Spend by Category")


def test_a_selection_without_spending_does_not_break_the_page(page, app_url, tmp_path):
    build_database(
        tmp_path / "finance.db",
        ("05/01/2025", "FAIRPRICE", "10.00", "", "POS"),
        ("06/02/2025", "SALARY CREDIT", "", "300.00", "IBG"),
    )
    open_app(page, app_url)
    remove_filter(page, "2025-01")
    expect_metrics(page, "SGD 0.00", "SGD 300.00", "SGD 300.00", "0")
    expect(page.get_by_text("No expense data for selected filters.").first).to_be_visible()
    assert export_log(page) == []
    expect_no_crash(page)


def test_clearing_a_filter_shows_everything(two_months):
    page = two_months
    remove_filter(page, "2025-01")
    remove_filter(page, "2025-02")
    expect_metrics(page, "SGD 1,397.50", "SGD 3,025.00", "SGD 1,627.50", "3")
    expect_no_crash(page)


# ----------------------------------------------------------- the review list


def test_unknown_merchants_are_listed_for_review(page, app_url, tmp_path):
    build_database(
        tmp_path / "finance.db",
        ("05/01/2025", "FAIRPRICE", "10.00", "", "POS"),
        ("06/01/2025", "UNHEARD OF", "7.50", "", ""),
        ("07/01/2025", "UNHEARD OF", "2.50", "", ""),
        ("08/01/2025", "NOBODY KNOWS", "20.00", "", "ZZZ"),
    )
    open_app(page, app_url)
    warning = main_area(page).get_by_test_id("stAlert").first
    expect(warning).to_contain_text("3 uncategorised transactions")
    expect(warning).to_contain_text("30.00")
    table = main_area(page).get_by_test_id("stDataFrame").first
    rows = [(name, int(n), float(total)) for name, n, total in table_rows(table)]
    assert rows == [("NOBODY KNOWS", 1, -20), ("UNHEARD OF", 2, -10)]


# -------------------------------------------------------- places and screens


@pytest.mark.parametrize("zone", ["America/Los_Angeles", "Pacific/Kiritimati"])
def test_dates_do_not_move_with_the_time_zone(browser, app_url, zone):
    context = browser.new_context(viewport={"width": 1400, "height": 1000}, timezone_id=zone)
    page = context.new_page()
    open_app(page, app_url)
    search_log(page, "netflix")
    expect_equal(lambda: table_rows(log_table(page))[0][0], "2025-01-09")
    assert export_log(page)[0]["Date"] == "2025-01-09"
    expect_equal(lambda: bars(page, "Daily Spending")[9], 15.98)
    first_day = next(iter(bars(page, "Running Spend Total")))
    assert first_day.startswith("2025-01-02")
    context.close()


def test_the_page_fits_on_a_phone(browser, app_url):
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    page = context.new_page()
    open_app(page, app_url)
    if page.get_by_test_id("stSidebarCollapseButton").is_visible():
        page.get_by_test_id("stSidebarCollapseButton").get_by_role("button").click()
        settle(page)
    for label in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants"):
        value = metric(page, label)
        value.scroll_into_view_if_needed()
        box = value.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
    for plot in page.locator(".js-plotly-plot").all():
        box = plot.bounding_box()
        assert box["width"] > 200 and box["x"] >= 0 and box["x"] + box["width"] <= 391
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    open_log(page)
    expect_no_crash(page)
    context.close()
