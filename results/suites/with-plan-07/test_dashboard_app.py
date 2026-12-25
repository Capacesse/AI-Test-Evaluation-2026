"""
The running dashboard, used in a browser the way a person uses it (test plan, sections 1 and 4 to 7).

Expected figures are worked out by hand from bank_export_sample.csv and from THREE_MONTHS in
helpers.py. A test that needs its own data builds the database before opening the page, because
the app only creates one if there is none.
"""

import re

import pandas as pd
import pytest
from playwright.sync_api import expect

from dashboard.data import save_budgets
from helpers import (
    HEADINGS,
    THREE_MONTHS,
    Dashboard,
    contents,
    merchant_categories,
    new_database,
    saved_budgets,
    statement,
    stored,
)

SAMPLE_TOP_ROW = {
    "Total Spent": "SGD 548.45",
    "Total Income": "SGD 3,501.20",
    "Net Flow": "SGD 2,952.75",
    "Unique Merchants": "9",
}
# Without the PayLah top-up (50.00) and the cash withdrawal (200.00).
SAMPLE_SPENDING = {
    "Food & Drink": 67.70,         # 45.30 + 22.40
    "Transport": 32.70,            # 14.20 + 18.50
    "Subscriptions": 29.95,        # 9.99 + 15.98 + 3.98
    "Health & Wellness": 23.10,
    "Utilities": 145.00,
}
ALL_MONTHS_TOP_ROW = {
    "Total Spent": "SGD 580.29",
    "Total Income": "SGD 6,030.00",
    "Net Flow": "SGD 5,449.71",
    "Unique Merchants": "3",
}
ALL_MONTHS_SPENDING = {"Food & Drink": 100.35, "Subscriptions": 49.94, "Shopping": 250.00}


@pytest.fixture
def db(tmp_path):
    """Where the running app keeps its database. The app creates it on the first visit."""
    return tmp_path / "finance.db"


@pytest.fixture
def sample(page, app_url, db):
    """The dashboard on its first start, showing the sample data."""
    return Dashboard(page, app_url)


@pytest.fixture
def three_months(page, app_url, db):
    """The dashboard with a database that holds THREE_MONTHS."""
    new_database(db, *THREE_MONTHS)
    return Dashboard(page, app_url)


# --- Starting -----------------------------------------------------------------

def test_the_first_start_shows_the_sample_data(sample, db):
    expect(sample.page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    assert sample.errors() == []
    assert sample.top_row() == SAMPLE_TOP_ROW
    assert sample.expense_count() == 9
    assert sample.picked("Month") == ["2025-01"]
    assert len(stored(db)) == 13


def test_starting_with_an_existing_database_shows_it_and_changes_nothing(page, app_url, db):
    new_database(db, *THREE_MONTHS)
    save_budgets(str(db), pd.DataFrame({"category": ["Shopping"], "monthly_limit": [75.5]}))
    before = contents(db)

    dashboard = Dashboard(page, app_url)
    assert dashboard.top_row() == ALL_MONTHS_TOP_ROW
    assert dashboard.budgets()["Shopping"] == 75.5
    dashboard.reload()

    assert dashboard.errors() == []
    assert contents(db) == before


def test_a_database_without_transactions_is_explained(page, app_url, db):
    new_database(db)

    page.goto(app_url)

    expect(page.get_by_test_id("stAlert")).to_contain_text("no transactions", timeout=40_000)
    expect(page.get_by_test_id("stException")).to_have_count(0)


# --- Uploading a statement ----------------------------------------------------

FEBRUARY = statement(
    ("03/02/2025", "KOPI CORNER", "1,000.55", "", "POS"),       # Shopping
    ("04/02/2025", "SPOTIFY", "10.00", "", "MST"),              # Subscriptions
    ("05/02/2025", "SALARY CREDIT FEB", "", "3,600.00", "IBG"),
)


def test_an_upload_is_confirmed_shown_and_kept(sample, db):
    sample.upload(FEBRUARY)

    expect(sample.page.get_by_text(re.compile(r"\b3 new transactions"))).to_be_visible()
    expect(sample.page.get_by_text(re.compile("left out"))).to_have_count(0)
    with_february = {
        "Total Spent": "SGD 1,559.00",       # 548.45 + 1,000.55 + 10.00
        "Total Income": "SGD 7,101.20",      # 3,501.20 + 3,600.00
        "Net Flow": "SGD 5,542.20",
        "Unique Merchants": "11",
    }
    spending = {**SAMPLE_SPENDING, "Subscriptions": 39.95, "Shopping": 1000.55}
    sample.eventually(sample.top_row, with_february)
    sample.eventually(sample.category_spend, spending)
    assert sample.picked("Month") == ["2025-01", "2025-02"]

    sample.reload()

    assert sample.top_row() == with_february
    assert sample.category_spend() == spending
    assert sample.picked("Month") == ["2025-01", "2025-02"]
    assert len(stored(db)) == 16


def test_uploading_the_same_file_again_adds_nothing(sample, db):
    sample.upload(FEBRUARY)
    expect(sample.page.get_by_text(re.compile(r"\b3 new transactions"))).to_be_visible()
    before = contents(db)
    sample.reload()

    sample.upload(FEBRUARY)

    message = sample.page.get_by_text(re.compile(r"\b0 new transactions"))
    expect(message).to_be_visible()
    expect(message).to_contain_text("3 duplicates")
    assert contents(db) == before


def test_the_user_is_told_which_lines_were_left_out(sample, db):
    sample.upload(statement(
        ("03/02/2025", "KOPI CORNER", "4.00", "", "POS"),
        ("31/02/2025", "KOPI CORNER", "5.00", "", "POS"),
        ("04/02/2025", "KOPI CORNER", "6.00", "", "POS"),
        ("05/02/2025", "KOPI CORNER", "six", "", "POS"),
    ))

    expect(sample.page.get_by_text(re.compile(r"\b2 new transactions"))).to_be_visible()
    expect(sample.page.get_by_text(re.compile(r"\blines 3 and 5\b"))).to_be_visible()
    assert [row[:2] for row in stored(db)][13:] == [("2025-02-03", -4.00), ("2025-02-04", -6.00)]


REJECTED = {
    "a missing column": (
        statement(("03/02/2025", "KOPI", "4.00", "POS"), headings=[h for h in HEADINGS if h != "Deposit Amount"]),
        "deposit",
    ),
    "headings only": (statement(), "no transactions"),
    "an empty file": (b"", "empty|no columns|no transactions"),
    "another kind of CSV": (b"Name,Phone\nAlex,91234567\n", "statement"),
    "a picture": (b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe", "error"),
}


def test_a_rejected_file_is_explained_and_changes_nothing(sample, db):
    before = contents(db)

    for name, (content, reason) in REJECTED.items():
        sample.upload(content)

        error = sample.page.get_by_test_id("stAlertContentError")
        expect(error, name).to_contain_text(re.compile(reason, re.IGNORECASE))
        expect(sample.page.get_by_text(re.compile("new transactions")), name).to_have_count(0)
        assert contents(db) == before, name
        sample.reload()
        assert sample.top_row() == SAMPLE_TOP_ROW, name


def test_an_unknown_shop_is_listed_for_review(sample):
    expect(sample.page.get_by_text("All transactions are categorised")).to_be_visible()

    sample.upload(statement(
        ("03/02/2025", "ZENITH", "4.00", "", ""),
        ("04/02/2025", "ZENITH", "5.50", "", ""),
        ("05/02/2025", "ORION", "2.00", "", "QQQ"),
    ))

    review = sample.page.get_by_text(re.compile("3 uncategorised transactions"))
    expect(review).to_be_visible()
    expect(review.locator("xpath=..")).to_contain_text("-11.50")
    sample.eventually(
        lambda: [tuple(row.values()) for row in sample.rows("Total_SGD")],
        [("ZENITH", "2", "-9.5"), ("ORION", "1", "-2")],
    )


# --- The seven charts ---------------------------------------------------------

def test_all_seven_charts_show_the_sample_spending(sample):
    charts = sample.charts()

    assert len(charts) == 7
    assert all(chart["visible"] for chart in charts.values())
    assert sample.bars("Spend by Category") == SAMPLE_SPENDING
    assert sample.budget_chart() == {
        "Actual Spend": SAMPLE_SPENDING, "Budget Limit": dict.fromkeys(SAMPLE_SPENDING, 0),
    }
    # Each category out of 298.45.
    assert sample.bars("Category Share of Total Spend") == {
        "Food & Drink": 22.7, "Transport": 11.0, "Subscriptions": 10.0, "Health & Wellness": 7.7,
        "Utilities": 48.6,
    }
    assert charts["Income vs Spend by Month"]["points"] == {
        "Income": {"2025-01": 3501.20}, "Spend": {"2025-01": 548.45},
    }
    assert charts["Daily Spending"]["points"] == {
        "Food & Drink": {2: 45.30, 15: 22.40},
        "Transport": {4: 14.20, 5: 18.50},
        "Subscriptions": {3: 9.99, 9: 15.98, 11: 3.98},
        "Health & Wellness": {8: 23.10},
        "Utilities": {12: 145.00},
    }
    # Spotify's name still holds a reference number, so look at the first word only.
    merchants = {n.split()[0]: total for n, total in sample.bars("Top Merchants by Spend").items()}
    assert merchants == {
        "FAIRPRICE": 45.30, "SPOTIFY": 9.99, "COMFORT": 14.20, "GRAB": 18.50, "WATSONS": 23.10,
        "NETFLIX.COM": 15.98, "YOUTUBE": 3.98, "SINGAPORE": 145.00, "FOOD": 22.40,
    }
    running = sample.bars("Running Spend Total (SGD)")
    assert {day[:10]: total for day, total in running.items()} == {
        "2025-01-02": 45.30, "2025-01-03": 55.29, "2025-01-04": 69.49, "2025-01-05": 87.99,
        "2025-01-08": 111.09, "2025-01-09": 127.07, "2025-01-11": 131.05, "2025-01-12": 276.05,
        "2025-01-15": 298.45,
    }


# --- Filters ------------------------------------------------------------------

def test_choosing_months(three_months):
    dashboard = three_months
    assert dashboard.picked("Month") == ["2025-01", "2025-02", "2025-03"]
    assert dashboard.top_row() == ALL_MONTHS_TOP_ROW
    assert dashboard.category_spend() == ALL_MONTHS_SPENDING

    dashboard.unpick("Month", "2025-01")
    dashboard.eventually(dashboard.top_row, {
        "Total Spent": "SGD 424.21", "Total Income": "SGD 3,030.00", "Net Flow": "SGD 2,605.79",
        "Unique Merchants": "3",
    })
    dashboard.eventually(
        dashboard.category_spend, {"Food & Drink": 60.25, "Subscriptions": 33.96, "Shopping": 250.00}
    )

    dashboard.unpick("Month", "2025-02")
    dashboard.eventually(dashboard.top_row, {
        "Total Spent": "SGD 78.23", "Total Income": "SGD 30.00", "Net Flow": "SGD -48.23",
        "Unique Merchants": "2",
    })
    dashboard.eventually(dashboard.category_spend, {"Food & Drink": 60.25, "Subscriptions": 17.98})
    dashboard.eventually(
        lambda: dashboard.charts()["Income vs Spend by Month"]["points"],
        {"Income": {"2025-03": 30.00}, "Spend": {"2025-03": 78.23}},
    )

    # With no month chosen, the filter is off.
    dashboard.unpick_all("Month")
    dashboard.eventually(dashboard.top_row, ALL_MONTHS_TOP_ROW)
    dashboard.eventually(dashboard.category_spend, ALL_MONTHS_SPENDING)

    dashboard.pick("Month", "2025-02")
    dashboard.eventually(
        dashboard.category_spend, {"Subscriptions": 15.98, "Shopping": 250.00}
    )
    assert dashboard.errors() == []


def test_removing_a_category_lowers_the_spending_by_exactly_that_category(three_months):
    dashboard = three_months
    assert dashboard.expense_count() == 6
    dashboard.open_log()

    dashboard.unpick("Categories", "Subscriptions")

    without = {"Food & Drink": 100.35, "Shopping": 250.00}
    dashboard.eventually(dashboard.category_spend, without)
    dashboard.eventually(dashboard.expense_count, 3)
    dashboard.eventually(lambda: dashboard.budget_chart()["Actual Spend"], without)
    dashboard.eventually(lambda: max(dashboard.bars("Running Spend Total (SGD)").values()), 350.35)
    dashboard.eventually(lambda: "NETFLIX.COM" in dashboard.merchants_in_log(), False)
    # The money totals are for the months. Only the number of merchants follows the categories.
    dashboard.eventually(dashboard.top_row, {**ALL_MONTHS_TOP_ROW, "Unique Merchants": "2"})

    dashboard.pick("Categories", "Subscriptions")

    dashboard.eventually(dashboard.category_spend, ALL_MONTHS_SPENDING)


def test_transfers_and_income_are_hidden_until_switched_on(sample):
    with_transfers = {**SAMPLE_SPENDING, "Transfers": 50.00, "Cash Withdrawals": 200.00}
    money = {k: v for k, v in SAMPLE_TOP_ROW.items() if k != "Unique Merchants"}
    income = ["INTEREST CREDIT", "SALARY CREDIT JAN 2025"]
    sample.open_log()

    def income_in_log():
        return sorted(set(sample.merchants_in_log()) & set(income))

    assert sample.category_spend() == SAMPLE_SPENDING
    assert income_in_log() == []

    sample.switch("Include Transfers / PayNow")
    sample.eventually(sample.category_spend, with_transfers)
    sample.eventually(sample.expense_count, 11)
    sample.eventually(sample.top_row, {**money, "Unique Merchants": "11"})
    assert income_in_log() == []

    sample.switch("Include Transfers / PayNow")
    sample.switch("Include Income & Credits")
    sample.eventually(income_in_log, income)
    sample.eventually(sample.category_spend, SAMPLE_SPENDING)

    sample.switch("Include Transfers / PayNow")
    sample.eventually(sample.category_spend, with_transfers)
    assert income_in_log() == income
    assert sample.log_length() == 13
    sample.eventually(sample.top_row, {**money, "Unique Merchants": "11"})


def test_filters_that_leave_nothing_to_show_are_not_an_error(sample):
    sample.open_log()

    sample.unpick_all("Categories")
    sample.pick("Categories", "Income")

    sample.eventually(sample.expense_count, 0)
    expect(sample.page.get_by_text("0 rows shown", exact=True)).to_be_visible()
    sample.settle()
    assert sample.errors() == []
    assert len(sample.charts()) == 7
    assert sample.top_row() == {**SAMPLE_TOP_ROW, "Unique Merchants": "0"}
    assert sample.export() == []


# --- The transaction log ------------------------------------------------------

def test_the_log_lists_the_newest_transaction_first(three_months):
    three_months.open_log()

    assert [(row["Date"], row["Merchant"], row["Amount (SGD)"], row["Category"]) for row in three_months.log()] == [
        ("2025-03-09", "FAIRPRICE BEDOK", "-60.25", "Food & Drink"),
        ("2025-03-06", "NETFLIX.COM", "-17.98", "Subscriptions"),
        ("2025-02-20", "ATM CASH WITHDRAWAL", "-80", "Cash Withdrawals"),
        ("2025-02-14", "IKEA TAMPINES", "-250", "Shopping"),
        ("2025-02-06", "NETFLIX.COM", "-15.98", "Subscriptions"),
        ("2025-01-28", "TRANSFER TO ALEX", "-100", "PayNow & FAST"),
        ("2025-01-06", "NETFLIX.COM", "-15.98", "Subscriptions"),
        ("2025-01-05", "FAIRPRICE BEDOK", "-40.1", "Food & Drink"),
    ]


def test_searching_the_log(sample):
    sample.open_log()
    everything = sample.merchants_in_log()
    assert len(everything) == 11

    for text, merchants in [
        ("flix", ["NETFLIX.COM"]),               # part of a name, in lower case
        ("Food Pan", ["FOOD PANDA"]),
        ("xtra jurong", ["FAIRPRICE"]),          # only in the description
        ("zzz", []),
        (".", ["NETFLIX.COM"]),                  # taken as typed, not as a pattern
        ("(", []),
        ("GRAB*", ["GRAB"]),
        ("", everything),
    ]:
        sample.search(text)
        sample.eventually(sample.merchants_in_log, merchants)
        assert sample.log_length() == len(merchants)
        assert sample.errors() == []


def test_the_export_holds_exactly_the_rows_on_screen(sample):
    sample.open_log()
    first_word = [merchant.split()[0] for merchant in sample.merchants_in_log()]
    exported = sample.export()
    assert [row["Merchant"].split()[0] for row in exported] == first_word
    assert len(exported) == 11

    sample.unpick("Categories", "Transport")
    sample.search("sgp 0")      # Card payments on the 1st to 9th.
    expected = [
        ("2025-01-09", -15.98, "MST", "Subscriptions"),
        ("2025-01-08", -23.10, "POS", "Health & Wellness"),
        ("2025-01-03", -9.99, "MST", "Subscriptions"),
        ("2025-01-02", -45.30, "POS", "Food & Drink"),
    ]

    def on_screen():
        return [(r["Date"], float(r["Amount (SGD)"]), r["Code"], r["Category"]) for r in sample.log()]

    sample.eventually(on_screen, expected)
    exported = sample.export()
    assert [(r["Date"], float(r["Amount (SGD)"]), r["Code"], r["Category"]) for r in exported] == expected
    assert exported[1]["Merchant"] == "WATSONS"
    assert exported[1]["Description"] == "WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000"


def test_changing_a_category_moves_every_transaction_of_the_merchant(three_months, db):
    dashboard = three_months
    categories_before = merchant_categories(db)
    dashboard.open_log()

    dashboard.change_category("NETFLIX.COM", "Entertainment")
    dashboard.page.get_by_role("button", name="Save Category Updates").click()

    expect(dashboard.page.get_by_text(re.compile("categor.* (updated|saved)", re.I))).to_be_visible()
    moved = {"Food & Drink": 100.35, "Entertainment": 49.94, "Shopping": 250.00}

    def netflix():
        return [row["Category"] for row in dashboard.log() if row["Merchant"] == "NETFLIX.COM"]

    dashboard.eventually(netflix, ["Entertainment"] * 3)
    dashboard.eventually(dashboard.category_spend, moved)
    assert merchant_categories(db) == {**categories_before, "NETFLIX.COM": "Entertainment"}

    dashboard.reload()

    assert dashboard.category_spend() == moved
    assert dashboard.top_row() == ALL_MONTHS_TOP_ROW
    dashboard.open_log()
    assert netflix() == ["Entertainment"] * 3


def test_a_category_change_that_is_not_saved_changes_nothing(three_months, db):
    before = contents(db)
    three_months.open_log()

    three_months.change_category("NETFLIX.COM", "Entertainment")
    expect(three_months.page.get_by_text(re.compile("re-categorised 1 transaction"))).to_be_visible()
    three_months.reload()

    assert three_months.category_spend() == ALL_MONTHS_SPENDING
    assert contents(db) == before


# --- Budgets ------------------------------------------------------------------

def test_a_limit_can_be_set_changed_and_cleared(sample, db):
    def limit_everywhere():
        """The limit in the table, in the chart and in the database."""
        return (
            sample.budgets()["Food & Drink"],
            sample.budget_chart()["Budget Limit"]["Food & Drink"],
            saved_budgets(db).get("Food & Drink") or 0,
        )

    assert sample.budgets() == dict.fromkeys(SAMPLE_SPENDING, 0)

    for typed, limit in [("300.50", 300.50), ("67.70", 67.70), ("", 0)]:
        sample.type_budget("Food & Drink", typed)
        sample.eventually(lambda: sample.budgets()["Food & Drink"], limit)
        sample.save_budgets()
        sample.eventually(limit_everywhere, (limit, limit, limit))
        sample.reload()
        assert limit_everywhere() == (limit, limit, limit)
        assert sample.errors() == []

    assert sample.budget_chart()["Actual Spend"] == SAMPLE_SPENDING


def test_unusual_limits(sample, db):
    # Neither -75 nor 0 changes the table, so there is nothing to wait for after typing them.
    # They come first and last to keep the redraw after one edit from disturbing the next.
    sample.type_budget("Food & Drink", "-75")
    sample.type_budget("Utilities", "9999999.99")
    sample.eventually(lambda: sample.budgets()["Utilities"], 9999999.99)
    sample.type_budget("Transport", "0.05")
    sample.eventually(lambda: sample.budgets()["Transport"], 0.05)
    sample.type_budget("Subscriptions", "0")
    sample.save_budgets()
    sample.reload()

    shown = sample.budgets()
    assert (shown["Utilities"], shown["Transport"], shown["Subscriptions"]) == (9999999.99, 0.05, 0)
    assert min(shown.values()) >= 0
    assert min(saved_budgets(db).values()) >= 0
    assert sample.errors() == []


def test_the_budget_chart_multiplies_the_limit_by_the_months_shown(page, app_url, db):
    new_database(db, *THREE_MONTHS)
    save_budgets(str(db), pd.DataFrame({
        "category": ["Food & Drink", "Shopping", "Education"], "monthly_limit": [33.45, 300.0, 20.0],
    }))
    dashboard = Dashboard(page, app_url)

    # Education has a budget and no spending. Subscriptions has spending and no budget.
    assert dashboard.budget_chart() == {
        "Actual Spend": {**ALL_MONTHS_SPENDING, "Education": 0},
        "Budget Limit": {"Food & Drink": 100.35, "Shopping": 900.00, "Education": 60.00, "Subscriptions": 0},
    }

    dashboard.unpick("Month", "2025-02")
    dashboard.eventually(dashboard.budget_chart, {
        "Actual Spend": {"Food & Drink": 100.35, "Subscriptions": 33.96, "Shopping": 0, "Education": 0},
        "Budget Limit": {"Food & Drink": 66.90, "Shopping": 600.00, "Education": 40.00, "Subscriptions": 0},
    })

    dashboard.unpick("Month", "2025-01")
    dashboard.eventually(dashboard.budget_chart, {
        "Actual Spend": {"Food & Drink": 60.25, "Subscriptions": 17.98, "Shopping": 0, "Education": 0},
        "Budget Limit": {"Food & Drink": 33.45, "Shopping": 300.00, "Education": 20.00, "Subscriptions": 0},
    })
    # The table keeps showing the limit for one month.
    assert dashboard.budgets()["Food & Drink"] == 33.45
