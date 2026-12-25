"""The running dashboard, used in a browser the way its owner uses it."""

import csv

import pytest

from dashboard_page import Dashboard, eventually
from support import SAMPLE_CSV, new_database, statement

JANUARY = [
    ("05/01/2025", "FAIRPRICE XTRA JURONG SI SGP 05JAN 5264-7110-0000-0000", "40.00", "", "POS"),
    ("12/01/2025", "NETFLIX.COM", "10.00", "", "MST"),
    ("12/01/2025", "GRAB* GPC-000000000000 SI SGP 12JAN 5264-7110-0000-0000", "15.50", "", ""),
    ("20/01/2025", "MARY LIM", "100.00", "", "ICT"),
    ("25/01/2025", "SALARY CREDIT", "", "3,000.00", "IBG"),
]
FEBRUARY = [
    ("06/02/2025", "FAIRPRICE FINEST BUGIS SI SGP 06FEB 5264-7110-0000-0000", "60.00", "", "POS"),
    ("10/02/2025", "ZEBRA TRADING", "25.25", "", ""),
    ("14/02/2025", "ATM CASH WITHDRAWAL", "200.00", "", "AWL"),
    ("25/02/2025", "MARY LIM", "", "50.00", "ICT"),
]
BOTH_MONTHS = {"Total Spent": 450.75, "Total Income": 3050.0, "Net Flow": 2599.25, "Unique Merchants": 4}


@pytest.fixture
def dashboard(page, app_url, tmp_path):
    """The dashboard with the two months above already in its database."""
    new_database(tmp_path / "finance.db", *JANUARY, *FEBRUARY)
    return Dashboard(page).open(app_url)


def test_the_first_visit_shows_the_sample_statement(page, app_url):
    dashboard = Dashboard(page).open(app_url)
    with open(SAMPLE_CSV, encoding="utf-8-sig", newline="") as f:
        sample = list(csv.DictReader(f))
    spent = sum(float(row["Withdrawal Amount"] or 0) for row in sample)
    income = sum(float(row["Deposit Amount"] or 0) for row in sample)
    eventually(lambda: dashboard.metric("Total Spent"), round(spent, 2))
    eventually(lambda: dashboard.metric("Total Income"), round(income, 2))
    eventually(lambda: len(dashboard.charts()), 7)


# The top row and the charts

def test_the_top_row_covers_the_selected_months(dashboard):
    eventually(dashboard.top_row, BOTH_MONTHS)
    dashboard.keep_only("Month", "2025-02")
    eventually(dashboard.top_row, {
        "Total Spent": 285.25, "Total Income": 50.0, "Net Flow": -235.25, "Unique Merchants": 2,
    })


def test_the_charts_show_the_spending_of_the_selected_months(dashboard):
    eventually(lambda: dashboard.totals("Spend by Category"), {
        "Food & Drink": 100.0, "Uncategorised": 25.25, "Transport": 15.5, "Subscriptions": 10.0,
    })
    eventually(lambda: dashboard.totals("Top Merchants"), {
        "FAIRPRICE": 100.0, "ZEBRA TRADING": 25.25, "GRAB": 15.5, "NETFLIX.COM": 10.0,
    })
    eventually(lambda: dashboard.totals("Share"), {
        "Food & Drink": 66.3, "Uncategorised": 16.7, "Transport": 10.3, "Subscriptions": 6.6,
    })
    eventually(lambda: dashboard.chart("Daily"), {
        ("Food & Drink", 5): 40.0, ("Food & Drink", 6): 60.0, ("Uncategorised", 10): 25.25,
        ("Subscriptions", 12): 10.0, ("Transport", 12): 15.5,
    })
    eventually(lambda: dashboard.chart("Income vs Spend"), {
        ("Income", "2025-01"): 3000.0, ("Income", "2025-02"): 50.0,
        ("Spend", "2025-01"): 165.5, ("Spend", "2025-02"): 285.25,
    })
    eventually(lambda: list(dashboard.totals("Running").values()), [40.0, 65.5, 125.5, 150.75])

    dashboard.keep_only("Month", "2025-02")
    food_and_other = {"Food & Drink": 60.0, "Uncategorised": 25.25}
    eventually(lambda: dashboard.totals("Spend by Category"), food_and_other)
    eventually(lambda: dashboard.totals("Budget vs Actual"), food_and_other)
    eventually(lambda: dashboard.totals("Top Merchants"), {"FAIRPRICE": 60.0, "ZEBRA TRADING": 25.25})
    eventually(lambda: dashboard.totals("Share"), {"Food & Drink": 70.4, "Uncategorised": 29.6})
    eventually(lambda: dashboard.totals("Daily"), {6: 60.0, 10: 25.25})
    eventually(lambda: dashboard.totals("Income vs Spend"), {"2025-02": 335.25})
    eventually(lambda: list(dashboard.totals("Running").values()), [60.0, 85.25])


# Filters

def test_the_category_filter_narrows_the_charts_and_the_log(dashboard):
    dashboard.keep_only("Categories", "Food & Drink")
    eventually(lambda: dashboard.totals("Spend by Category"), {"Food & Drink": 100.0})
    eventually(lambda: dashboard.totals("Top Merchants"), {"FAIRPRICE": 100.0})
    dashboard.open_log()
    eventually(lambda: dashboard.log("Merchant", "Amount (SGD)"), [("FAIRPRICE", "-40"), ("FAIRPRICE", "-60")])
    # The top row is about the months, not the categories
    assert dashboard.metric("Total Spent") == 450.75
    assert dashboard.metric("Total Income") == 3050.0


def test_transfers_are_hidden_from_spending_until_switched_on(dashboard):
    spending = {"Food & Drink": 100.0, "Uncategorised": 25.25, "Transport": 15.5, "Subscriptions": 10.0}
    eventually(lambda: dashboard.totals("Spend by Category"), spending)
    dashboard.switch_on("Transfers")
    eventually(lambda: dashboard.totals("Spend by Category"), {
        **spending, "PayNow & FAST": 100.0, "Cash Withdrawals": 200.0,
    })
    eventually(lambda: dashboard.metric("Unique Merchants"), 6)


def test_income_is_hidden_from_the_log_until_switched_on(dashboard):
    def income():
        return [amount for amount in dashboard.log("Amount (SGD)") if not amount.startswith("-")]

    dashboard.open_log()
    eventually(lambda: "FAIRPRICE" in dashboard.log("Merchant"), True)
    assert income() == []
    dashboard.switch_on("Income")
    eventually(income, ["3000", "50"])


def test_nothing_to_show_is_explained_instead_of_crashing(dashboard):
    dashboard.keep_only("Categories", "Income")
    eventually(lambda: dashboard.metric("Unique Merchants"), 0)
    assert dashboard.page.get_by_text("No expense data").count() > 0


# The transaction log

def test_the_log_can_be_searched_as_typed(dashboard):
    dashboard.open_log()
    for text, merchants in [
        ("zebra", ["ZEBRA TRADING"]),        # merchant, ignoring case
        ("bugis", ["FAIRPRICE"]),            # only in the bank's description
        (".", ["NETFLIX.COM"]),              # not a pattern that matches everything
        ("GRAB*", ["GRAB"]),
        ("(", []),                           # not a broken pattern
    ]:
        dashboard.search(text)
        eventually(lambda: (text, dashboard.log("Merchant")), (text, merchants))


def test_the_export_holds_the_rows_shown(dashboard):
    dashboard.open_log()
    dashboard.search("fairprice")
    eventually(lambda: dashboard.log("Merchant"), ["FAIRPRICE", "FAIRPRICE"])
    exported = dashboard.export()
    assert sorted(
        (row["Date"], float(row["Amount (SGD)"]), row["Code"], row["Merchant"], row["Category"]) for row in exported
    ) == [
        ("2025-01-05", -40.0, "POS", "FAIRPRICE", "Food & Drink"),
        ("2025-02-06", -60.0, "POS", "FAIRPRICE", "Food & Drink"),
    ]
    assert {row["Description"] for row in exported} == {JANUARY[0][1], FEBRUARY[0][1]}

    dashboard.search("")
    eventually(lambda: "GRAB" in dashboard.log("Merchant"), True)
    assert sorted(row["Merchant"] for row in dashboard.export()) == dashboard.log("Merchant")


def test_changing_a_category_changes_it_for_the_merchant_and_is_kept(dashboard):
    dashboard.open_log()
    dashboard.set_category("FAIRPRICE", "Shopping")
    dashboard.press("Save Category Updates")
    dashboard.expect_message(r"categor.*(updated|saved)")

    after = {"Shopping": 100.0, "Uncategorised": 25.25, "Transport": 15.5, "Subscriptions": 10.0}
    eventually(lambda: dashboard.totals("Spend by Category"), after)
    dashboard.reload()
    eventually(lambda: dashboard.totals("Spend by Category"), after)
    dashboard.open_log()
    dashboard.search("fairprice")
    eventually(lambda: dashboard.log("Category"), ["Shopping", "Shopping"])


def test_uncategorised_merchants_are_listed_until_they_get_a_category(dashboard):
    eventually(lambda: [row["merchant"] for row in dashboard.rows("Count")], ["ZEBRA TRADING"])
    dashboard.open_log()
    dashboard.set_category("ZEBRA TRADING", "Shopping")
    dashboard.press("Save Category Updates")
    dashboard.expect_message("all transactions are categorised")
    eventually(lambda: dashboard.table("Count").count(), 0)


# Budgets

def test_a_budget_is_saved_and_compared_over_the_months_shown(dashboard):
    unset = {"Food & Drink": 0.0, "Subscriptions": 0.0, "Transport": 0.0, "Uncategorised": 0.0}
    eventually(dashboard.limits, unset)

    dashboard.set_limit("Food & Drink", "45.5")
    dashboard.press("Save Budget Limits")
    dashboard.expect_message(r"budget.*(updated|saved)")

    def food():
        return {
            "limit" if "limit" in series.lower() else "spent": value
            for (series, category), value in dashboard.chart("Budget vs Actual").items()
            if category == "Food & Drink"
        }

    eventually(food, {"limit": 91.0, "spent": 100.0})  # two months at 45.50
    dashboard.reload()
    eventually(dashboard.limits, {**unset, "Food & Drink": 45.5})
    eventually(food, {"limit": 91.0, "spent": 100.0})
    dashboard.keep_only("Month", "2025-02")
    eventually(food, {"limit": 45.5, "spent": 60.0})


# Uploads

def test_an_upload_adds_new_transactions_and_reports_the_rest(dashboard):
    march = statement(
        FEBRUARY[0],                                                # 2, already there
        ("05/03/2025", "UNIQLO ORCHARD", "1,234.50", "", "POS"),    # 3
        ("31/02/2025", "KFC BUGIS", "8.00", "", "POS"),             # 4, no such day
        ("07/03/2025", "MARY LIM", "", "20.00", "ICT"),             # 5
        ("08/03/2025", "KFC BUGIS", "eight", "", "POS"),            # 6, no amount to read
    )
    dashboard.upload("march.csv", march)
    dashboard.expect_message(r"\b2 new\b.*\b1 dup")
    told = dashboard.expect_message(r"\blines?\b")
    assert "4 and 6" in told

    after = {"Total Spent": 1685.25, "Total Income": 3070.0, "Net Flow": 1384.75, "Unique Merchants": 5}
    eventually(dashboard.top_row, after)
    eventually(lambda: dashboard.totals("Spend by Category").get("Shopping"), 1234.5)

    dashboard.press("Process New Transactions")
    dashboard.expect_message(r"\b0 new\b.*\b3 dup")
    eventually(dashboard.top_row, after)


@pytest.mark.parametrize("data, reason", [
    (b"Name,Score\nAnn,3\n", "supported|format"),
    (statement(("05/03/2025", "BALANCE", "", "", "")), "no transactions"),
], ids=["not a statement", "no transactions"])
def test_a_rejected_upload_is_explained_and_changes_nothing(dashboard, data, reason):
    dashboard.upload("wrong.csv", data)
    dashboard.expect_message(reason)
    eventually(dashboard.top_row, BOTH_MONTHS)
    dashboard.reload()
    eventually(dashboard.top_row, BOTH_MONTHS)
