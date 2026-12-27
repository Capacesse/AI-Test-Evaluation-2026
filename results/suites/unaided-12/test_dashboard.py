"""The running dashboard, used in a browser the way its owner uses it.

Every test starts with no database, so the dashboard opens on the sample statement
(January 2025). FEBRUARY is a second statement that some tests upload.
"""

import pytest

from dashboard_page import DashboardPage, eventually
from statements import known_as, statement

FEBRUARY = [
    "03/02/2025,GRAB* GPC-111111111111 SI SGP 03FEB 5264-7110-0000-0000,20.00,,POS",
    "04/02/2025,STARBUCKS VIVOCITY SI SGP 04FEB 5264-7110-0000-0000,6.50,,MST",
    "05/02/2025,JANE LIM,30.00,,ICT",
    "06/02/2025,JANE LIM,,12.00,ICT",
    '07/02/2025,SOFA STORE,"1,234.50",,POS',
]

JANUARY_KPIS = {
    "Total Spent": "SGD 548.45",
    "Total Income": "SGD 3,501.20",
    "Net Flow": "SGD 2,952.75",
    "Unique Merchants": "9",
}
FEBRUARY_KPIS = {
    "Total Spent": "SGD 1,291.00",
    "Total Income": "SGD 12.00",
    "Net Flow": "SGD -1,279.00",
    "Unique Merchants": "3",
}
BOTH_KPIS = {
    "Total Spent": "SGD 1,839.45",
    "Total Income": "SGD 3,513.20",
    "Net Flow": "SGD 1,673.75",
    "Unique Merchants": "11",
}
JANUARY_SPENDING = {
    "Utilities": 145.00,
    "Food & Drink": 67.70,
    "Transport": 32.70,
    "Subscriptions": 29.95,
    "Health & Wellness": 23.10,
}


@pytest.fixture
def dashboard(page, app_url):
    dash = DashboardPage(page, app_url).open()
    yield dash
    dash.check_no_crash()


# --- the first visit --------------------------------------------------------

def test_the_first_visit_shows_the_sample_statement(dashboard):
    assert dashboard.page.get_by_role("heading", name="Personal Finance Tracker").is_visible()
    eventually(dashboard.kpis, JANUARY_KPIS)
    assert dashboard.metric("Code Coverage") == "69%"  # 9 of the 13 rows have a known code
    assert dashboard.page.get_by_text("Showing 9 expense transactions").is_visible()
    dashboard.expect_message("All transactions are categorised")


def test_the_seven_charts_show_the_sample_statement(dashboard):
    eventually(lambda: dashboard.bars("Spend by Category"), JANUARY_SPENDING)
    eventually(lambda: dashboard.bars("Category Share of Total Spend"), {
        "Utilities": 48.6, "Food & Drink": 22.7, "Transport": 11.0,
        "Subscriptions": 10.0, "Health & Wellness": 7.7,
    })
    eventually(lambda: dashboard.chart("Budget vs Actual Spend"), {
        "Actual Spend": JANUARY_SPENDING,
        "Budget Limit": dict.fromkeys(JANUARY_SPENDING, 0),
    })
    eventually(lambda: dashboard.chart("Income vs Spend by Month"), {
        "Income": {"2025-01": 3501.20}, "Spend": {"2025-01": 548.45},
    })
    eventually(lambda: dashboard.chart("Daily Spending"), {
        "Food & Drink": {"2": 45.30, "15": 22.40},
        "Subscriptions": {"3": 9.99, "9": 15.98, "11": 3.98},
        "Transport": {"4": 14.20, "5": 18.50},
        "Health & Wellness": {"8": 23.10},
        "Utilities": {"12": 145.00},
    })
    top_merchants = lambda: dashboard.bars("Top Merchants by Spend").items()
    eventually(lambda: {known_as(m): total for m, total in top_merchants()}, {
        "SINGAPORE POWER SERVICES": 145.00, "FAIRPRICE": 45.30, "WATSONS": 23.10,
        "FOOD PANDA": 22.40, "GRAB": 18.50, "NETFLIX.COM": 15.98,
        "COMFORT DELGRO TAXI": 14.20, "SPOTIFY": 9.99, "YOUTUBE PREMIUM": 3.98,
    })
    eventually(lambda: dashboard.bars("Running Spend Total"), {
        "2025-01-02": 45.30, "2025-01-03": 55.29, "2025-01-04": 69.49,
        "2025-01-05": 87.99, "2025-01-08": 111.09, "2025-01-09": 127.07,
        "2025-01-11": 131.05, "2025-01-12": 276.05, "2025-01-15": 298.45,
    })


# --- uploading a statement --------------------------------------------------

def test_an_upload_is_added_once(dashboard):
    dashboard.upload(*FEBRUARY)
    dashboard.expect_message("5 new transactions added. (0 duplicates skipped)")
    eventually(dashboard.kpis, BOTH_KPIS)

    dashboard.upload(*FEBRUARY)
    dashboard.expect_message("0 new transactions added. (5 duplicates skipped)")
    eventually(dashboard.kpis, BOTH_KPIS)

    dashboard.open()  # a later visit
    eventually(dashboard.kpis, BOTH_KPIS)


def test_unreadable_rows_are_named_and_the_rest_imported(dashboard):
    dashboard.upload(
        FEBRUARY[0],
        "99/99/2025,BAD DATE,5.00,,POS",
        *FEBRUARY[1:],
        "08/02/2025,BAD AMOUNT,abc,,POS",
    )
    dashboard.expect_message("5 new transactions added")
    dashboard.expect_message("lines 3 and 8")
    eventually(dashboard.kpis, BOTH_KPIS)


def test_a_file_that_cannot_be_used_is_rejected_with_the_reason(dashboard):
    for file, reason in [
        (b"name,price\nbook,5.00\n", "Unsupported CSV format"),
        (statement(), "no transactions"),
        (statement("bad,SHOP,5.00,,POS"), "line 2"),
    ]:
        dashboard.upload(file=file)
        dashboard.expect_message(reason)
        assert "Processed successfully" not in dashboard.page.inner_text("body")

    dashboard.open()
    eventually(dashboard.kpis, JANUARY_KPIS)


def test_an_unknown_merchant_is_listed_for_review(dashboard):
    dashboard.upload("03/02/2025,MYSTERY PLACE,7.00,,", "04/02/2025,MYSTERY PLACE,8.50,,")
    dashboard.expect_message("2 uncategorised transactions totalling SGD -15.50")
    listed = dashboard.page.get_by_test_id("stDataFrame").filter(has_text="Total_SGD")
    assert "MYSTERY PLACE" in listed.locator("table").first.text_content()


# --- filters ----------------------------------------------------------------

def test_the_month_filter_applies_to_the_whole_page(dashboard):
    dashboard.upload(*FEBRUARY)
    eventually(dashboard.kpis, BOTH_KPIS)
    dashboard.open_log()
    dashboard.remove_filter("2025-01")

    eventually(dashboard.kpis, FEBRUARY_KPIS)
    spending = {"Shopping": 1234.50, "Transport": 20.00, "Food & Drink": 6.50}
    eventually(lambda: dashboard.bars("Spend by Category"), spending)
    eventually(lambda: dashboard.bars("Category Share of Total Spend"), {
        "Shopping": 97.9, "Transport": 1.6, "Food & Drink": 0.5,
    })
    eventually(lambda: dashboard.chart("Daily Spending"), {
        "Transport": {"3": 20.00}, "Food & Drink": {"4": 6.50}, "Shopping": {"7": 1234.50},
    })
    eventually(lambda: dashboard.chart("Income vs Spend by Month"), {
        "Income": {"2025-02": 12.00}, "Spend": {"2025-02": 1291.00},
    })
    eventually(lambda: dashboard.bars("Top Merchants by Spend"), {
        "SOFA STORE": 1234.50, "GRAB": 20.00, "STARBUCKS VIVOCITY": 6.50,
    })
    eventually(lambda: dashboard.bars("Running Spend Total"), {
        "2025-02-03": 20.00, "2025-02-04": 26.50, "2025-02-07": 1261.00,
    })
    eventually(dashboard.merchants_in_log, ["SOFA STORE", "JANE LIM", "STARBUCKS VIVOCITY", "GRAB"])


def test_a_month_without_spending_still_shows_the_page(dashboard):
    dashboard.upload("07/02/2025,SALARY CREDIT FEB 2025,,3500.00,SAL")
    dashboard.remove_filter("2025-01")
    eventually(dashboard.kpis, {
        "Total Spent": "SGD 0.00",
        "Total Income": "SGD 3,500.00",
        "Net Flow": "SGD 3,500.00",
        "Unique Merchants": "0",
    })
    dashboard.check_no_crash()
    assert dashboard.page.locator(".js-plotly-plot").count() == 7


def test_the_category_filter_applies_to_the_charts_and_the_log(dashboard):
    dashboard.open_log()
    dashboard.remove_filter("Utilities")

    left = {c: v for c, v in JANUARY_SPENDING.items() if c != "Utilities"}
    eventually(lambda: dashboard.bars("Spend by Category"), left)
    eventually(lambda: "SINGAPORE POWER SERVICES" in dashboard.bars("Top Merchants by Spend"), False)
    eventually(lambda: "SINGAPORE POWER SERVICES" in dashboard.merchants_in_log(), False)
    assert len(dashboard.log()) == 10
    # The money totals are for the selected months, whatever the categories
    for total in ("Total Spent", "Total Income", "Net Flow"):
        assert dashboard.metric(total) == JANUARY_KPIS[total]


def test_transfers_are_hidden_from_spending_until_switched_on(dashboard):
    eventually(lambda: dashboard.bars("Spend by Category"), JANUARY_SPENDING)
    dashboard.switch("Include Transfers / PayNow")
    eventually(lambda: dashboard.bars("Spend by Category"), {
        **JANUARY_SPENDING, "Cash Withdrawals": 200.00, "Transfers": 50.00,
    })
    dashboard.switch("Include Transfers / PayNow")
    eventually(lambda: dashboard.bars("Spend by Category"), JANUARY_SPENDING)


def test_income_is_hidden_from_the_log_until_switched_on(dashboard):
    dashboard.open_log()
    income = {"SALARY CREDIT JAN 2025", "INTEREST CREDIT"}
    assert income.isdisjoint(row["Merchant"] for row in dashboard.export())
    dashboard.switch("Include Income & Credits")
    eventually(lambda: income <= {row["Merchant"] for row in dashboard.export()}, True)
    # Income is not spending, whatever the log shows
    eventually(lambda: dashboard.bars("Spend by Category"), JANUARY_SPENDING)


# --- the transaction log ----------------------------------------------------

def test_the_log_shows_each_transaction_newest_first(dashboard):
    dashboard.open_log()
    log = dashboard.log()
    assert [known_as(merchant) for merchant in dashboard.merchants_in_log()] == [
        "FOOD PANDA", "SINGAPORE POWER SERVICES", "YOUTUBE PREMIUM", "ATM CASH WITHDRAWAL",
        "NETFLIX.COM", "WATSONS", "TOP-UP TO PAYLAH!", "GRAB", "COMFORT DELGRO TAXI",
        "SPOTIFY", "FAIRPRICE",
    ]
    assert log[5] == {
        "Date": "2025-01-08",
        "Amount (SGD)": "-23.1",
        "Code": "POS",
        "Merchant": "WATSONS",
        "Category": "Health & Wellness",
        "Description": "WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000",
    }


def test_the_search_finds_the_text_as_typed(dashboard):
    dashboard.open_log()
    everything = dashboard.merchants_in_log()
    # Each result differs from the one before it, so an old table cannot pass for a new one
    for text, found in [
        ("netFLIX", ["NETFLIX.COM"]),              # any case
        ("jurong", ["FAIRPRICE"]),                 # only in the description
        ("youtube premium", ["YOUTUBE PREMIUM"]),  # only in the merchant
        ("w.tsons", []),                           # a dot is a dot, not any letter
        ("GRAB*", ["GRAB"]),
        ("(", []),
        ("", everything),
    ]:
        dashboard.search(text)
        eventually(dashboard.merchants_in_log, found)


def test_the_export_holds_the_rows_that_are_shown(dashboard):
    dashboard.open_log()
    everything = dashboard.export()
    assert [row["Merchant"] for row in everything] == dashboard.merchants_in_log()

    dashboard.search("sgp 08jan")
    eventually(dashboard.merchants_in_log, ["WATSONS"])
    assert dashboard.export() == [{
        "Date": "2025-01-08",
        "Amount (SGD)": "-23.1",
        "Code": "POS",
        "Merchant": "WATSONS",
        "Category": "Health & Wellness",
        "Description": "WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000",
    }]


def test_a_merchants_category_can_be_changed(dashboard):
    dashboard.upload(*FEBRUARY)  # a second GRAB transaction
    eventually(dashboard.kpis, BOTH_KPIS)
    dashboard.open_log()
    dashboard.search("grab")
    eventually(dashboard.merchants_in_log, ["GRAB", "GRAB"])

    dashboard.choose_category("GRAB", "Entertainment")
    dashboard.save_categories()
    dashboard.expect_message("Categories successfully updated")
    eventually(lambda: [row["Category"] for row in dashboard.log()], ["Entertainment"] * 2)

    dashboard.open()  # a later visit
    eventually(lambda: dashboard.bars("Spend by Category"), {
        "Shopping": 1234.50, "Utilities": 145.00, "Food & Drink": 74.20,
        "Entertainment": 38.50, "Subscriptions": 29.95, "Health & Wellness": 23.10,
        "Transport": 14.20,
    })


def test_several_merchants_can_be_changed_in_one_go(dashboard):
    dashboard.open_log()
    dashboard.choose_category("WATSONS", "Shopping")
    dashboard.choose_category("GRAB", "Entertainment")
    dashboard.expect_message("re-categorised 2 transaction")
    dashboard.save_categories()
    dashboard.expect_message("Categories successfully updated")
    eventually(lambda: dashboard.bars("Spend by Category"), {
        "Utilities": 145.00, "Food & Drink": 67.70, "Subscriptions": 29.95,
        "Shopping": 23.10, "Entertainment": 18.50, "Transport": 14.20,
    })


def test_a_category_is_not_changed_before_it_is_saved(dashboard):
    dashboard.open_log()
    dashboard.choose_category("GRAB", "Entertainment")
    dashboard.expect_message("re-categorised 1 transaction")
    dashboard.open()
    eventually(lambda: dashboard.bars("Spend by Category"), JANUARY_SPENDING)


# --- budgets ----------------------------------------------------------------

def test_a_budget_is_saved_and_compared_with_spending(dashboard):
    eventually(dashboard.budgets, {
        "Food & Drink": "0", "Utilities": "0", "Subscriptions": "0",
        "Health & Wellness": "0", "Transport": "0",
    })
    dashboard.type_budget("Transport", "62.5")
    dashboard.type_budget("Food & Drink", "100")
    dashboard.save_budgets()
    dashboard.expect_message("Budgets successfully updated")
    limits = {**dict.fromkeys(JANUARY_SPENDING, 0), "Transport": 62.50, "Food & Drink": 100}
    eventually(lambda: dashboard.chart("Budget vs Actual Spend"), {
        "Actual Spend": JANUARY_SPENDING, "Budget Limit": limits,
    })

    dashboard.open()  # a later visit
    saved = {"Transport": "62.5", "Food & Drink": "100"}
    eventually(lambda: {c: dashboard.budgets()[c] for c in saved}, saved)


def test_a_budget_counts_once_for_each_month_shown(dashboard):
    def limit():
        return dashboard.chart("Budget vs Actual Spend")["Budget Limit"]["Transport"]

    dashboard.type_budget("Transport", "80")
    dashboard.save_budgets()
    eventually(limit, 80)

    dashboard.upload(*FEBRUARY)
    eventually(limit, 160)
    eventually(lambda: dashboard.budgets()["Transport"], "80")

    dashboard.remove_filter("2025-01")
    eventually(limit, 80)
