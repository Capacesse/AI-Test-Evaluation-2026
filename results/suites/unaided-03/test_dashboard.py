"""
The running dashboard, used through a browser as its owner would.

Most tests open it on the three months in helpers.py, where the expected figures are explained.
"""

import re
import sqlite3
from contextlib import closing

import pytest
from playwright.sync_api import expect

from helpers import (
    THREE_MONTHS, THREE_MONTHS_ROWS, Dashboard, count_transactions, make_database,
    merchant_categories, query, statement,
)

from core.loader import initialise_schema

SPENT_BY_CATEGORY = {
    "Insurance": 200.0, "Food & Drink": 106.25, "Transport": 37.0, "Subscriptions": 31.0,
    "Uncategorised": 9.75,
}
SPENT_IN_FEBRUARY = {
    "Insurance": 200.0, "Food & Drink": 60.0, "Subscriptions": 15.5, "Uncategorised": 9.75,
}


@pytest.fixture
def db(tmp_path):
    """The database file that the dashboard uses."""
    return tmp_path / "finance.db"


@pytest.fixture
def dash(page, app_url, db):
    """The dashboard, open on the three months in helpers.py."""
    make_database(db)
    return Dashboard(page, app_url).open()


def figures(spent, income, net, merchants) -> dict[str, str]:
    return {"Total Spent": f"SGD {spent}", "Total Income": f"SGD {income}",
            "Net Flow": f"SGD {net}", "Unique Merchants": merchants}


def brief(rows) -> list[tuple]:
    return [(r["Date"], float(r["Amount (SGD)"]), r["Merchant"], r["Category"]) for r in rows]


# --------------------------------------------------------------------------- starting


def test_with_no_database_it_starts_from_the_sample(page, app_url, db):
    assert not db.exists()
    dash = Dashboard(page, app_url).open()

    dash.eventually(dash.figures, figures("548.45", "3,501.20", "2,952.75", "9"))
    dash.eventually(lambda: dash.bars("Spend by Category"), {
        "Utilities": 145.0, "Food & Drink": 67.7, "Transport": 32.7, "Subscriptions": 29.95,
        "Health & Wellness": 23.1,
    })
    assert "13 total transactions" in dash.captions()
    assert "All transactions are categorised" in dash.alerts()
    assert count_transactions(db) == 13


def test_a_database_with_no_transactions_says_so(page, app_url, db):
    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)
    page.goto(app_url)
    expect(page.get_by_test_id("stAlert")).to_contain_text("no transactions", timeout=60_000)
    expect(page.get_by_test_id("stException")).to_have_count(0)


# ------------------------------------------------------------------ figures and charts


def test_headline_figures_and_all_seven_charts(dash):
    dash.eventually(dash.figures, figures("564.00", "6,112.00", "5,548.00", "6"))
    assert "Showing 9 expense transactions · 2025-01, 2025-02, 2025-03" in dash.captions()
    assert "15 total transactions" in dash.captions()
    assert dash.figure("Code Coverage") == "80%"

    dash.eventually(lambda: dash.bars("Spend by Category"), SPENT_BY_CATEGORY)
    assert dash.bar_labels("Spend by Category")["Food & Drink"] == "SGD 106"
    assert dash.bars("Category Share") == {
        "Insurance": 52.1, "Food & Drink": 27.7, "Transport": 9.6, "Subscriptions": 8.1,
        "Uncategorised": 2.5,
    }
    assert dash.bar_labels("Category Share")["Insurance"] == "52.1%"
    assert dash.chart("Budget vs Actual") == {
        "Actual Spend": SPENT_BY_CATEGORY, "Budget Limit": dict.fromkeys(SPENT_BY_CATEGORY, 0),
    }
    assert dash.chart("Income vs Spend") == {
        "Income": {"2025-01": 3000.0, "2025-02": 12.0, "2025-03": 3100.0},
        "Spend": {"2025-01": 191.75, "2025-02": 285.25, "2025-03": 87.0},
    }
    assert dash.chart("Daily Spending") == {
        "Food & Drink": {3: 100.0, 10: 6.25}, "Subscriptions": {3: 31.0}, "Transport": {5: 37.0},
        "Insurance": {10: 200.0}, "Uncategorised": {20: 9.75},
    }
    assert dash.chart("Top Merchants") == {
        "Food & Drink": {"KOPITIAM BISHAN": 6.25, "FAIRPRICE": 100.0},
        "Uncategorised": {"MYSTERY KIOSK (A+B)": 9.75}, "Subscriptions": {"NETFLIX.COM": 31.0},
        "Transport": {"GRAB": 37.0}, "Insurance": {"AIA PREMIUM": 200.0},
    }
    assert dash.bars("Running Spend Total") == {
        "2025-01-03": 55.5, "2025-01-10": 61.75, "2025-02-03": 137.25, "2025-02-10": 337.25,
        "2025-02-20": 347.0, "2025-03-05": 384.0,
    }


# ---------------------------------------------------------------------------- filters


def test_the_month_filter_applies_everywhere(dash):
    dash.open_log()
    dash.deselect("2025-01")
    dash.eventually(dash.figures, figures("372.25", "3,112.00", "2,739.75", "5"))

    dash.deselect("2025-03")
    dash.eventually(dash.figures, figures("285.25", "12.00", "-273.25", "4"))
    assert "Showing 4 expense transactions · 2025-02" in dash.captions()

    dash.eventually(lambda: dash.bars("Spend by Category"), SPENT_IN_FEBRUARY)
    assert set(dash.bars("Category Share")) == set(SPENT_IN_FEBRUARY)
    assert dash.chart("Budget vs Actual")["Actual Spend"] == SPENT_IN_FEBRUARY
    assert dash.chart("Income vs Spend") == {
        "Income": {"2025-02": 12.0}, "Spend": {"2025-02": 285.25},
    }
    assert dash.chart("Daily Spending")["Food & Drink"] == {3: 60.0}
    assert dash.bars("Top Merchants")["FAIRPRICE"] == 60.0
    assert dash.bars("Running Spend Total") == {
        "2025-02-03": 75.5, "2025-02-10": 275.5, "2025-02-20": 285.25,
    }
    assert {row["Date"][:7] for row in dash.export()} == {"2025-02"}


def test_the_category_filter_narrows_the_spending_views(dash):
    dash.open_log()
    dash.deselect("Insurance")

    rest = {k: v for k, v in SPENT_BY_CATEGORY.items() if k != "Insurance"}
    dash.eventually(lambda: dash.bars("Spend by Category"), rest)
    assert dash.bars("Running Spend Total")["2025-03-05"] == 184.0
    assert "AIA PREMIUM" not in dash.bars("Top Merchants")
    # The money totals are for the months, whatever the category.
    assert dash.figures() == figures("564.00", "6,112.00", "5,548.00", "5")
    assert len(dash.export()) == 11
    assert "Insurance" not in {row["Category"] for row in dash.export()}


def test_transfers_are_hidden_until_switched_on(dash):
    dash.eventually(lambda: dash.bars("Spend by Category"), SPENT_BY_CATEGORY)

    dash.tick("Include Transfers / PayNow")
    dash.eventually(lambda: dash.bars("Spend by Category"), {
        **SPENT_BY_CATEGORY, "PayNow & FAST": 30.0, "Cash Withdrawals": 100.0, "Transfers": 50.0,
    })
    assert dash.bars("Running Spend Total")["2025-03-05"] == 564.0
    assert dash.figures() == figures("564.00", "6,112.00", "5,548.00", "9")

    dash.tick("Include Transfers / PayNow")
    dash.eventually(lambda: dash.bars("Spend by Category"), SPENT_BY_CATEGORY)


def test_income_is_hidden_until_switched_on(dash):
    dash.open_log()
    assert all(float(row["Amount (SGD)"]) < 0 for row in dash.export())

    dash.tick("Include Income & Credits")
    dash.eventually(lambda: dash.row_count(dash.log), 15)
    assert brief(dash.rows(dash.log))[0] == ("2025-03-25", 3100.0, "SALARY ACME", "Income")
    # Money in is still not spending.
    assert dash.bars("Spend by Category") == SPENT_BY_CATEGORY


def test_a_month_without_spending_is_shown_as_empty(page, app_url, db):
    make_database(db, statement(
        ("2025-01-05", "KOPITIAM", "5.00", "", "POS"),
        ("2025-02-05", "SALARY ACME", "", "100.00", "IBG"),
    ))
    dash = Dashboard(page, app_url).open()
    dash.deselect("2025-01")

    dash.eventually(dash.figures, figures("0.00", "100.00", "100.00", "0"))
    notes = [note for chart in dash.charts() for note in chart["notes"]]
    assert notes.count("No expense data for selected filters.") == 2
    assert dash.chart("Income vs Spend") == {"Income": {"2025-02": 100.0}}
    expect(page.locator(".js-plotly-plot")).to_have_count(7)


# ----------------------------------------------------------------------------- upload


def test_an_uploaded_statement_appears_at_once_and_only_once(dash, db):
    data = statement(
        ("05/04/2025", "TOAST BOX", "5.00", "", "POS"),
        ("06/04/2025", "ANYTOWN CLINIC", "1,080.00", "", "POS"),
        ("07/04/2025", "PAYNOW BOB", "", "10.00", "ICT"),
        THREE_MONTHS_ROWS[0],
    )
    dash.upload(data)

    dash.eventually(lambda: bool(re.search(
        r"\b3 new transactions\b.*\b1 duplicates?\b", dash.alerts())), True)
    assert "left out" not in dash.alerts()
    dash.eventually(dash.figures, figures("1,649.00", "6,122.00", "4,473.00", "8"))
    assert "18 total transactions" in dash.captions()
    assert dash.chart("Income vs Spend")["Spend"]["2025-04"] == 1085.0
    assert dash.bars("Spend by Category")["Health & Wellness"] == 1080.0
    assert count_transactions(db) == 18

    # The message belongs to that upload, so the next action clears it.
    dash.tick("Include Income & Credits")
    dash.eventually(lambda: "new transactions" in dash.alerts(), False)

    dash.upload(data, "again.csv")
    dash.eventually(lambda: bool(re.search(
        r"\b0 new transactions\b.*\b4 duplicates?\b", dash.alerts())), True)
    assert count_transactions(db) == 18
    assert dash.figures() == figures("1,649.00", "6,122.00", "4,473.00", "8")


def test_the_user_is_told_which_lines_were_left_out(dash, db):
    dash.upload(statement(
        ("05/04/2025", "TOAST BOX", "5.00", "", "POS"),
        ("31/02/2025", "BAD DATE", "6.00", "", "POS"),
        ("06/04/2025", "TOAST BOX", "7.00", "", "POS"),
        ("07/04/2025", "BAD AMOUNT", "8.x0", "", "POS"),
    ))
    dash.eventually(lambda: "lines 3 and 5" in dash.alerts(), True)
    assert re.search(r"\b2 new transactions\b", dash.alerts())
    assert re.search(r"\b2 row", dash.alerts())
    assert query(db, "SELECT description FROM Transactions WHERE transaction_date > '2025-03-31' "
                     "ORDER BY transaction_date") == [("TOAST BOX",), ("TOAST BOX",)]


def test_a_file_that_cannot_be_used_is_refused_with_the_reason(dash, db):
    before = dash.figures()
    for name, data, reason in [
        ("contacts.csv", b"Name,Phone\nAlice,123\n", "Unsupported CSV format"),
        ("heading.csv", statement(), "no transactions"),
        ("unreadable.csv", statement(("nope", "SHOP", "1.00", "", "")), "line 2"),
        ("wide.csv", statement(("05/04/2025", "SHOP", "1.00", "", "POS", "")), "more columns"),
    ]:
        dash.upload(data, name)
        dash.eventually(lambda: reason in dash.alerts(), True)
        assert "Processed successfully" not in dash.alerts(), name
        assert count_transactions(db) == 15, name
        assert dash.figures() == before, name

    # A good file still works afterwards.
    dash.upload(statement(("05/04/2025", "TOAST BOX", "5.00", "", "POS")), "good.csv")
    dash.eventually(lambda: "1 new transactions" in dash.alerts(), True)
    assert count_transactions(db) == 16


# -------------------------------------------------------------------- transaction log


def test_the_log_lists_and_exports_the_transactions(dash):
    dash.open_log()
    newest = [
        ("2025-03-05", -18.5, "GRAB", "Transport"),
        ("2025-03-05", -18.5, "GRAB", "Transport"),
        ("2025-03-01", -50.0, "TOP-UP TO PAYLAH! : 91234567", "Transfers"),
        ("2025-02-20", -9.75, "MYSTERY KIOSK (A+B)", "Uncategorised"),
        ("2025-02-10", -200.0, "AIA PREMIUM", "Insurance"),
    ]
    assert brief(dash.rows(dash.log))[:5] == newest
    assert dash.row_count(dash.log) == 12

    exported = dash.export()
    assert list(exported[0]) == ["Date", "Amount (SGD)", "Code", "Merchant", "Category", "Description"]
    assert brief(exported)[:5] == newest
    assert len(exported) == 12
    assert round(sum(float(row["Amount (SGD)"]) for row in exported), 2) == -564.0
    assert exported[4]["Code"] == "AIA"
    assert exported[0]["Description"].startswith("GRAB* GPC-000000000000 SI SGP 05MAR")

    # One person who both paid and was paid is Income one way and PayNow the other.
    dash.tick("Include Income & Credits")
    dash.search("alice")
    dash.eventually(lambda: brief(dash.rows(dash.log)), [
        ("2025-02-15", 12.0, "PAYNOW ALICE TAN", "Income"),
        ("2025-01-15", -30.0, "PAYNOW ALICE TAN", "PayNow & FAST"),
    ])


def test_the_log_can_be_searched(page, app_url, db):
    make_database(db, statement(
        ("2025-01-06", "MCDONALDS 123 SGP 06JAN", "6.00", "", "POS"),  # shown as MCDONALD'S
        ("2025-01-05", "GRAB* GPC-000000000000 SGP 05JAN", "5.00", "", ""),
        ("2025-01-04", "GRABFOOD BISHAN", "4.00", "", ""),             # shown as GRAB FOOD
        ("2025-01-03", "FOOD PANDA", "3.00", "", ""),
        ("2025-01-02", "NETFLIX.COM", "2.00", "", ""),
        ("2025-01-01", "CAFÉ [A|B] (S)", "1.00", "", ""),
    ))
    mcd, grab, grab_food, panda, netflix, cafe = (
        "MCDONALD'S", "GRAB", "GRAB FOOD", "FOOD PANDA", "NETFLIX.COM", "CAFÉ [A|B]")
    dash = Dashboard(page, app_url).open()
    dash.open_log()

    for text, found in [
        ("mcdonald's", [mcd]),                      # only in the merchant
        ("mcdonalds", [mcd]),                       # only in the description
        ("Food", [grab_food, panda]),               # any case
        ("grab*", [grab]),                          # signs stand for themselves
        ("[", [cafe]),
        (" food", [grab_food]),                     # spaces count
        ("nothing like this", []),
        ("", [mcd, grab, grab_food, panda, netflix, cafe]),
    ]:
        dash.search(text)
        dash.eventually(lambda: (text, dash.row_count(dash.log)), (text, len(found)))
        assert [r["Merchant"] for r in dash.rows(dash.log)] == found, text
        assert [r["Merchant"] for r in dash.export()] == found, text


def test_changing_a_category_applies_to_the_whole_merchant(dash, db):
    before = merchant_categories(db)
    dash.open_log()
    dash.search("fairprice")
    dash.eventually(lambda: dash.row_count(dash.log), 2)

    dash.edit(dash.log, 1, "Category", "Shopping")
    dash.eventually(lambda: "re-categorised 1 transaction" in dash.alerts(), True)
    assert merchant_categories(db) == before, "nothing is stored before Save is pressed"

    dash.page.get_by_role("button", name="Save Category Updates").click()
    dash.eventually(lambda: "Categories successfully updated" in dash.alerts(), True)
    assert merchant_categories(db) == {**before, "FAIRPRICE": "Shopping"}
    dash.eventually(lambda: [r["Category"] for r in dash.rows(dash.log)], ["Shopping", "Shopping"])

    after = {**SPENT_BY_CATEGORY, "Food & Drink": 6.25, "Shopping": 100.0}
    dash.eventually(lambda: dash.bars("Spend by Category"), after)
    dash.open()  # and it is still so for the next visitor
    dash.eventually(lambda: dash.bars("Spend by Category"), after)


def test_uncategorised_merchants_are_listed_until_they_get_a_category(page, app_url, db):
    make_database(db, statement(
        ("2025-01-05", "MYSTERY KIOSK", "9.75", "", ""),
        ("2025-02-06", "MYSTERY KIOSK", "5.25", "", ""),
        ("2025-02-07", "ODD SHOP", "40.00", "", ""),
        ("2025-02-08", "KOPITIAM", "3.00", "", "POS"),
    ))
    dash = Dashboard(page, app_url).open()
    review = dash.table("Count", "Total_SGD")
    odd_shop = {"merchant": "ODD SHOP", "Count": "1", "Total_SGD": "-40"}
    assert dash.rows(review) == [
        odd_shop, {"merchant": "MYSTERY KIOSK", "Count": "2", "Total_SGD": "-15"},
    ]
    assert re.search(r"\b3 uncategorised\b.*SGD -55\.00", dash.alerts())

    dash.open_log()
    dash.search("mystery")
    dash.eventually(lambda: dash.row_count(dash.log), 2)
    dash.edit(dash.log, 0, "Category", "Entertainment")
    dash.page.get_by_role("button", name="Save Category Updates").click()

    dash.eventually(lambda: dash.rows(review), [odd_shop])
    assert re.search(r"\b1 uncategorised\b.*SGD -40\.00", dash.alerts())
    assert merchant_categories(db)["MYSTERY KIOSK"] == "Entertainment"


# ---------------------------------------------------------------------------- budgets


def test_budgets_are_saved_and_compared_with_spending(dash, db):
    limits = dash.rows(dash.budgets)
    assert {r["Category"]: r["Monthly Limit (SGD)"] for r in limits} == dict.fromkeys(
        SPENT_BY_CATEGORY, "0"), "every spending category has a row, and no other"

    food = [r["Category"] for r in limits].index("Food & Drink")
    dash.edit(dash.budgets, food, "Monthly Limit (SGD)", "50.25")
    dash.page.get_by_role("button", name="Save Budget Limits").click()

    dash.eventually(lambda: "Budgets successfully updated" in dash.alerts(), True)
    assert dict(query(db, "SELECT category, monthly_limit FROM Budgets"))["Food & Drink"] == 50.25

    def compared():
        chart = dash.chart("Budget vs Actual")
        return chart["Budget Limit"]["Food & Drink"], chart["Actual Spend"]["Food & Drink"]

    dash.eventually(compared, (150.75, 106.25))           # three months shown

    # The limits are kept for the next visit, and follow the months chosen.
    dash.open()
    assert "Budgets successfully updated" not in dash.alerts()
    dash.eventually(compared, (150.75, 106.25))
    dash.deselect("2025-03")
    dash.eventually(compared, (100.5, 106.25))
    dash.deselect("2025-01")
    dash.eventually(compared, (50.25, 60.0))
    kept = {r["Category"]: r["Monthly Limit (SGD)"] for r in dash.rows(dash.budgets)}
    assert kept["Food & Drink"] == "50.25"
    assert len(kept) == len(SPENT_BY_CATEGORY)
