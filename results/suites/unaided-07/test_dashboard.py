"""
The running dashboard, used in a real browser the way its owner uses it.

Each test starts its own server with its own database in a temporary folder.
The server makes that database when the page first opens, so a test can put
one there beforehand to choose what the dashboard shows.
"""

import re

import pytest
from playwright.sync_api import expect

from helpers import (
    SAMPLE,
    TWO_MONTHS,
    alerts,
    count_transactions,
    create_database,
    edit_cell,
    expect_chart,
    expect_eventually,
    export,
    kpi,
    open_dashboard,
    open_log,
    query,
    read_chart,
    read_grid,
    remove_filter,
    search,
    settle,
    statement,
    tick,
    upload,
)

@pytest.fixture
def db(tmp_path):
    """Where the server of this test keeps its database."""
    return tmp_path / "finance.db"


@pytest.fixture
def two_months(db, app_url, page):
    """The dashboard, open on the TWO_MONTHS statement."""
    create_database(db, TWO_MONTHS)
    open_dashboard(page, app_url)
    return page


def expect_totals(page, spent, income, net, merchants):
    expect(kpi(page, "Total Spent")).to_have_text(f"SGD {spent}")
    expect(kpi(page, "Total Income")).to_have_text(f"SGD {income}")
    expect(kpi(page, "Net Flow")).to_have_text(f"SGD {net}")
    expect(kpi(page, "Unique Merchants")).to_have_text(str(merchants))


def budget_table(page):
    return page.get_by_test_id("stMain").get_by_test_id("stDataFrame").last


# ------------------------------------------------------------ opening the app


def test_first_visit_shows_the_sample_statement(page, app_url, db):
    assert not db.exists()

    open_dashboard(page, app_url)

    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    expect_totals(page, spent="548.45", income="3,501.20", net="2,952.75", merchants=9)
    expect(page.get_by_test_id("stSidebar").get_by_text("13 total transactions")).to_be_visible()
    assert count_transactions(db) == 13


def test_existing_database_is_shown_and_not_replaced_by_the_sample(two_months, db):
    expect_totals(two_months, spent="480.00", income="3,080.00", net="2,600.00", merchants=3)
    assert count_transactions(db) == 10


def test_net_flow_is_negative_when_more_goes_out_than_comes_in(page, app_url, db):
    create_database(
        db, statement("05/01/2025,FAIRPRICE,1500.00,,POS", "06/01/2025,SALARY CREDIT,,400.00,IBG")
    )
    open_dashboard(page, app_url)
    expect_totals(page, spent="1,500.00", income="400.00", net="-1,100.00", merchants=1)


# --------------------------------------------------------------------- charts


def test_the_seven_charts(two_months):
    page = two_months
    expect(page.locator(".js-plotly-plot")).to_have_count(7)

    expect_chart(
        page,
        "Spend by Category",
        {"Food & Drink": 100, "Transport": 35, "Subscriptions": 15},
    )
    expect_chart(
        page,
        "Category Share of Total Spend",
        {"Food & Drink": 66.7, "Transport": 23.3, "Subscriptions": 10.0},
    )
    # The 5th of January and the 5th of February are the same day of the month.
    expect_chart(
        page,
        "Daily Spending",
        {
            ("Food & Drink", 5): 100,
            ("Transport", 5): 10,
            ("Transport", 6): 25,
            ("Subscriptions", 20): 15,
        },
        by_series=True,
    )
    expect_chart(
        page,
        "Income vs Spend by Month",
        {
            ("Income", "2025-01"): 3000,
            ("Income", "2025-02"): 80,
            ("Spend", "2025-01"): 65,
            ("Spend", "2025-02"): 415,
        },
        by_series=True,
    )
    expect_chart(
        page,
        "Top Merchants by Spend",
        {
            ("Food & Drink", "FAIRPRICE"): 100,
            ("Transport", "GRAB"): 35,
            ("Subscriptions", "NETFLIX.COM"): 15,
        },
        by_series=True,
    )
    expect_chart(
        page,
        "Budget vs Actual Spend",
        {
            ("Actual Spend", "Food & Drink"): 100,
            ("Actual Spend", "Transport"): 35,
            ("Actual Spend", "Subscriptions"): 15,
            ("Budget Limit", "Food & Drink"): 0,
            ("Budget Limit", "Transport"): 0,
            ("Budget Limit", "Subscriptions"): 0,
        },
        by_series=True,
    )
    running = read_chart(page, "Running Spend Total")
    assert {day[:10]: total for day, total in running.items()} == pytest.approx(
        {"2025-01-05": 50, "2025-01-20": 65, "2025-02-05": 125, "2025-02-06": 150}
    )


# -------------------------------------------------------------------- filters


def test_month_filter_applies_to_the_whole_page(two_months):
    page = two_months
    log = open_log(page)

    remove_filter(page, "2025-02")

    expect_totals(page, spent="65.00", income="3,000.00", net="2,935.00", merchants=3)
    expect(page.get_by_text("Showing 3 expense transactions · 2025-01")).to_be_visible()
    expect_chart(
        page, "Spend by Category", {"Food & Drink": 40, "Transport": 10, "Subscriptions": 15}
    )
    expect_chart(
        page,
        "Income vs Spend by Month",
        {("Income", "2025-01"): 3000, ("Spend", "2025-01"): 65},
        by_series=True,
    )
    expect_chart(page, "Top Merchants by Spend", {"FAIRPRICE": 40, "GRAB": 10, "NETFLIX.COM": 15})
    expect_eventually(page, lambda: {row["Date"][:7] for row in export(page, log)}, {"2025-01"})


def test_category_filter_applies_to_the_spending_views_but_not_the_totals(two_months):
    page = two_months
    log = open_log(page)

    remove_filter(page, "Food & Drink")

    expect_chart(page, "Spend by Category", {"Transport": 35, "Subscriptions": 15})
    expect_chart(page, "Category Share of Total Spend", {"Transport": 70, "Subscriptions": 30})
    expect_chart(page, "Top Merchants by Spend", {"GRAB": 35, "NETFLIX.COM": 15})
    expect_eventually(
        page, lambda: "Food & Drink" in {row["Category"] for row in export(page, log)}, False
    )
    # The totals are for the selected months, whatever the category.
    expect(kpi(page, "Total Spent")).to_have_text("SGD 480.00")
    expect(kpi(page, "Total Income")).to_have_text("SGD 3,080.00")


def test_transfers_join_the_spending_views_only_when_switched_on(two_months):
    page = two_months
    spending = {"Food & Drink": 100, "Transport": 35, "Subscriptions": 15}
    expect_chart(page, "Spend by Category", spending)

    tick(page, "Include Transfers")

    with_transfers = {**spending, "PayNow & FAST": 100, "Cash Withdrawals": 200, "Transfers": 30}
    expect_chart(page, "Spend by Category", with_transfers)
    expect(kpi(page, "Unique Merchants")).to_have_text("6")

    tick(page, "Include Transfers")
    expect_chart(page, "Spend by Category", spending)


def test_income_joins_the_log_only_when_switched_on(two_months):
    page = two_months
    log = open_log(page)

    def income():
        rows = export(page, log)
        return sorted(float(row["Amount (SGD)"]) for row in rows if row["Category"] == "Income")

    assert income() == []
    tick(page, "Include Income")
    expect_eventually(page, income, [80, 3000])


# ------------------------------------------------------------ transaction log


def test_log_search_and_export(page, app_url, db):
    create_database(
        db,
        statement(
            # The bank writes MCDONALDS and the log shows MCDONALD'S, so each
            # spelling can only be found in one of the two columns.
            "01/01/2025,MCDONALDS BEDOK SI SGP 01JAN 5264-7110-0000-0000,8.00,,POS",
            "02/01/2025,GRAB* GPC-000000000000 SI SGP 02JAN 5264-7110-0000-0000,12.50,,",
            "03/01/2025,GRAB*FOOD SI SGP 03JAN 5264-7110-0000-0000,20.00,,",
            "04/01/2025,H&M (ORCHARD) SI SGP 04JAN 5264-7110-0000-0000,49.90,,POS",
        ),
    )
    open_dashboard(page, app_url)
    log = open_log(page)
    table = log.get_by_test_id("stDataFrame")

    def expect_found(text, *dates):
        """The table, the row count and the export all show just these transactions."""
        search(page, log, text)
        expect(log.get_by_text(f"{len(dates)} rows shown", exact=True)).to_be_visible()
        expect_eventually(
            page, lambda: [row["Date"] for row in read_grid(table) or [] if row["Date"]], [*dates]
        )
        expect_eventually(page, lambda: [row["Date"] for row in export(page, log)], [*dates])

    expect_found("mcdonald's", "2025-01-01")  # only in the merchant name
    expect_found("Bedok", "2025-01-01")  # only in the description
    expect_found("grab", "2025-01-03", "2025-01-02")
    # Symbols mean themselves. They are not wildcards or patterns.
    expect_found("(orchard)", "2025-01-04")
    expect_found("(", "2025-01-04")
    expect_found("g.ab")
    expect_found("", "2025-01-04", "2025-01-03", "2025-01-02", "2025-01-01")

    expect_found("GRAB*F", "2025-01-03")
    assert export(page, log) == [
        {
            "Date": "2025-01-03",
            "Amount (SGD)": "-20.0",
            "Code": "",
            "Merchant": "GRAB FOOD",
            "Category": "Food & Drink",
            "Description": "GRAB*FOOD SI SGP 03JAN 5264-7110-0000-0000",
        }
    ]


def test_changing_a_merchants_category(two_months, app_url, db):
    page = two_months
    log = open_log(page)
    expect(page.get_by_role("button", name="Save Category Updates")).to_have_count(0)

    # Change one of the two GRAB rows, below others in the table.
    edit_cell(page, log.get_by_test_id("stDataFrame"), "Category", "GRAB", "Shopping")
    expect_chart(page, "Spend by Category", {"Food & Drink": 100, "Transport": 35, "Subscriptions": 15})
    page.get_by_role("button", name="Save Category Updates").click()

    expect(alerts(page, "Categories successfully updated")).to_be_visible()
    settle(page)
    expect_chart(page, "Spend by Category", {"Food & Drink": 100, "Shopping": 35, "Subscriptions": 15})

    def categories_of(merchant):
        return [row["Category"] for row in export(page, log) if row["Merchant"] == merchant]

    expect_eventually(page, lambda: categories_of("GRAB"), ["Shopping", "Shopping"])
    assert categories_of("FAIRPRICE") == ["Food & Drink", "Food & Drink"]

    # It is still there on the next visit, and for transactions imported later.
    upload(page, "march.csv", statement("01/03/2025,GRAB* GPC-222222222222 SI SGP 01MAR 5264,5.00,,"))
    open_dashboard(page, app_url)
    expect_chart(page, "Spend by Category", {"Food & Drink": 100, "Shopping": 40, "Subscriptions": 15})


# -------------------------------------------------------------------- budgets


def test_budgets(two_months, app_url, db):
    page = two_months
    table = budget_table(page)
    # Only spending categories get a budget: no income, no transfers.
    expect_eventually(
        page,
        lambda: sorted(row["Category"] for row in read_grid(table) or []),
        ["Food & Drink", "Subscriptions", "Transport"],
    )

    edit_cell(page, table, "Monthly Limit (SGD)", "Food & Drink", "45.50")
    page.get_by_role("button", name="Save Budget Limits").click()

    expect(alerts(page, "Budgets successfully updated")).to_be_visible()
    settle(page)
    assert query(db, "SELECT monthly_limit FROM Budgets WHERE category = 'Food & Drink'") == [(45.5,)]

    # It is still there on the next visit, and the other limits are untouched.
    open_dashboard(page, app_url)
    expect_eventually(
        page,
        lambda: {
            row["Category"]: float(row["Monthly Limit (SGD)"]) for row in read_grid(table) or []
        },
        {"Food & Drink": 45.5, "Subscriptions": 0, "Transport": 0},
    )

    # The chart multiplies the limit by the number of months shown.
    def limit():
        shown = read_chart(page, "Budget vs Actual Spend", by_series=True) or {}
        return (
            shown.get(("Budget Limit", "Food & Drink")),
            shown.get(("Actual Spend", "Food & Drink")),
        )

    expect_eventually(page, limit, (91, 100))
    remove_filter(page, "2025-01")
    expect_eventually(page, limit, (45.5, 60))


# -------------------------------------------------------------------- uploads


def test_upload_adds_transactions_once(page, app_url, db):
    open_dashboard(page, app_url)

    upload(page, "two_months.csv", TWO_MONTHS)

    expect(alerts(page, "10 new transactions")).to_be_visible()
    expect(alerts(page, "0 duplicates")).to_be_visible()
    expect(alerts(page, "left out")).to_have_count(0)
    # The sample and the upload together.
    expect_totals(page, spent="1,028.45", income="6,581.20", net="5,552.75", merchants=9)
    assert count_transactions(db) == 23

    upload(page, "two_months.csv", TWO_MONTHS)

    expect(alerts(page, "10 duplicates")).to_be_visible()
    expect(alerts(page, re.compile(r"\b0 new transactions"))).to_be_visible()
    expect_totals(page, spent="1,028.45", income="6,581.20", net="5,552.75", merchants=9)

    upload(page, "sample_again.csv", SAMPLE.read_bytes())

    expect(alerts(page, "13 duplicates")).to_be_visible()
    expect(alerts(page, re.compile(r"\b0 new transactions"))).to_be_visible()
    assert count_transactions(db) == 23

    # The new month can be chosen, and everything is still there on the next visit.
    open_dashboard(page, app_url)
    remove_filter(page, "2025-01")
    expect(kpi(page, "Total Spent")).to_have_text("SGD 415.00")


def test_upload_tells_which_lines_were_left_out(page, app_url, db):
    open_dashboard(page, app_url)

    upload(
        page,
        "bad_rows.csv",
        statement(
            "01/03/2025,FAIRPRICE,10.00,,POS",  # line 2
            "31/02/2025,FAIRPRICE,20.00,,POS",
            "02/03/2025,FAIRPRICE,30.00,,POS",
            "03/03/2025,FAIRPRICE,ten dollars,,POS",  # line 5
            "04/03/2025,NOTHING PAID,,,POS",
        ),
    )

    expect(alerts(page, "2 new transactions")).to_be_visible()
    expect(alerts(page, "lines 3 and 5")).to_be_visible()
    march = query(
        db, "SELECT amount FROM Transactions WHERE transaction_date >= '2025-03' ORDER BY amount"
    )
    assert march == [(-30.0,), (-10.0,)]


def test_rejected_uploads_change_nothing_and_say_why(page, app_url, db):
    open_dashboard(page, app_url)
    before = query(db, "SELECT * FROM Transactions")

    for name, content, reason in [
        ("contacts.csv", "Name,Phone\nJane,91234567\n", "Unsupported"),
        ("heading_only.csv", statement(), "no transactions"),
        ("unreadable.csv", statement("yesterday,FAIRPRICE,10.00,,POS"), "line 2"),
        ("empty.csv", "", "Error"),
        ("picture.csv", b"\x89PNG\r\n\x1a\n\x00\xff\xfe", "Error"),
    ]:
        upload(page, name, content)
        expect(alerts(page, reason)).to_be_visible()
        expect(alerts(page, "new transactions")).to_have_count(0)
        assert query(db, "SELECT * FROM Transactions") == before, name


# ------------------------------------------------------- uncategorised review


def test_uncategorised_transactions_are_listed(page, app_url, db):
    open_dashboard(page, app_url)
    expect(alerts(page, "All transactions are categorised")).to_be_visible()

    upload(
        page,
        "mystery.csv",
        statement("01/02/2025,XYZZY TRADING,7.00,,", "02/02/2025,XYZZY TRADING,5.50,,"),
    )

    expect(alerts(page, "2 uncategorised transactions")).to_be_visible()
    expect(alerts(page, "-12.50")).to_be_visible()
    expect(alerts(page, "All transactions are categorised")).to_have_count(0)
    review = page.get_by_test_id("stMain").get_by_test_id("stDataFrame").first
    expect_eventually(
        page,
        lambda: [(row["merchant"], row["Count"]) for row in read_grid(review) or []],
        [("XYZZY TRADING", "2")],
    )
