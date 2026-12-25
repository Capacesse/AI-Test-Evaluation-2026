"""
The running dashboard, used through a browser. Test plan, sections 1 and 4 to 7.

Expected numbers are added up by hand, either from bank_export_sample.csv or
from HOUSEHOLD in helpers.py. Every test also fails if the page shows a Python
error at the end.
"""

import pytest
from pandas import DataFrame
from playwright.sync_api import expect

from helpers import (
    HOUSEHOLD, Dashboard, eventually, everything, new_database, query, serve, statement, transactions,
)

from dashboard.data import save_budgets  # after helpers, which finds the app

JAN, FEB, MAR, APR = "2025-01", "2025-02", "2025-03", "2025-04"
MONTHS, CATEGORIES = "Month(s)", "Categories"
TRANSFERS, INCOME = "Include Transfers / PayNow", "Include Income & Credits"

SPEND = "Spend by Category"
SHARE = "Category Share of Total Spend"
IN_OUT = "Income vs Spend by Month"
DAILY = "Daily Spending"
MERCHANTS = "Top Merchants by Spend"
RUNNING = "Running Spend Total (SGD)"
BUDGET = "Budget vs Actual Spend (SGD)"
BUDGET_3 = "Budget vs Actual Spend over 3 months (SGD)"


@pytest.fixture
def db(tmp_path):
    """The file that app_url uses as its database. It does not exist yet."""
    return tmp_path / "finance.db"


@pytest.fixture
def first_start(page, app_url):
    """The dashboard as a new user sees it, with the sample statement."""
    dash = Dashboard(page, app_url).open()
    yield dash
    assert dash.crashes() == []


@pytest.fixture
def dash(page, app_url, db):
    """The dashboard on a database that holds the HOUSEHOLD statement."""
    new_database(db, statement(*HOUSEHOLD))
    dash = Dashboard(page, app_url).open()
    yield dash
    assert dash.crashes() == []


@pytest.fixture(scope="module")
def shared_page(browser, tmp_path_factory):
    folder = tmp_path_factory.mktemp("shared")
    db = new_database(folder / "finance.db", statement(*HOUSEHOLD))
    with serve(db, folder / "server.log") as url:
        context = browser.new_context(viewport={"width": 1400, "height": 1000})
        yield Dashboard(context.new_page(), url)
        context.close()


@pytest.fixture
def view(shared_page):
    """The HOUSEHOLD dashboard for tests that save nothing.

    They share one server, which is quicker. Each test opens the page anew, so
    the filters and the search start fresh.
    """
    yield shared_page.open()
    assert shared_page.crashes() == []


def top_row(spent: str, income: str, net: str, merchants: int) -> dict[str, str]:
    return {
        "Total Spent": f"SGD {spent}",
        "Total Income": f"SGD {income}",
        "Net Flow": f"SGD {net}",
        "Unique Merchants": str(merchants),
    }


ALL_MONTHS = top_row("260.74", "6,015.00", "5,754.26", 4)
ALL_SPENDING = {"Food & Drink": 10.75, "Subscriptions": 9.99, "Uncategorised": 20.00, "Insurance": 80.00}


def brief(rows: list[dict[str, str]]) -> list[tuple]:
    """Rows of the log as (date, amount, category), in a fixed order."""
    return sorted((r["Date"], float(r["Amount (SGD)"]), r["Category"]) for r in rows)


OUTGOING = [
    ("2025-01-05", -9.99, "Subscriptions"),
    ("2025-01-05", -4.50, "Food & Drink"),
    ("2025-02-01", -6.25, "Food & Drink"),
    ("2025-02-14", -40.00, "PayNow & FAST"),
    ("2025-03-03", -100.00, "Cash Withdrawals"),
    ("2025-03-05", -20.00, "Uncategorised"),
    ("2025-03-31", -80.00, "Insurance"),
]
INCOMING = [
    ("2025-01-31", 3000.00, "Income"),
    ("2025-02-15", 15.00, "Income"),
    ("2025-02-28", 3000.00, "Income"),
]


# --------------------------------------------------------------------------
# Starting the app
# --------------------------------------------------------------------------

def test_first_start_shows_the_sample_statement(first_start):
    dash = first_start
    # out: 45.30 + 9.99 + 14.20 + 18.50 + 50.00 + 23.10 + 15.98 + 200.00 + 3.98 + 145.00 + 22.40
    # in: 3500.00 + 1.20
    eventually(dash.top_row, top_row("548.45", "3,501.20", "2,952.75", 9))
    assert dash.picked(MONTHS) == [JAN]
    expect(dash.sidebar.get_by_text("13 total transactions")).to_be_visible()
    # 9 of the 13 rows have a code that is on the bank's list: not the 3 blank ones, nor BP
    expect(dash.sidebar.get_by_test_id("stMetricValue")).to_have_text("69%")
    assert dash.messages("Error") == ""

    dash.open_log()
    eventually(lambda: [(d, a) for d, a, _ in brief(dash.log())], [
        ("2025-01-02", -45.30), ("2025-01-03", -9.99), ("2025-01-04", -14.20), ("2025-01-05", -18.50),
        ("2025-01-06", -50.00), ("2025-01-08", -23.10), ("2025-01-09", -15.98), ("2025-01-10", -200.00),
        ("2025-01-11", -3.98), ("2025-01-12", -145.00), ("2025-01-15", -22.40),
    ])


def test_seven_charts_show_the_sample_statement(first_start):
    """298.45 is spent without the PayLah! top-up (50.00) and the cash (200.00)."""
    dash = first_start
    spent = {
        "Food & Drink": 67.70,        # 45.30 + 22.40
        "Subscriptions": 29.95,       # 9.99 + 15.98 + 3.98
        "Transport": 32.70,           # 14.20 + 18.50
        "Health & Wellness": 23.10,
        "Utilities": 145.00,
    }
    eventually(lambda: dash.bars(SPEND), spent)
    eventually(lambda: sorted(dash.charts()), sorted([SPEND, SHARE, IN_OUT, DAILY, MERCHANTS, RUNNING, BUDGET]))
    assert sum(dash.bars(SPEND).values()) == pytest.approx(298.45)

    assert dash.texts(SPEND) == {
        "Food & Drink": "SGD 68", "Subscriptions": "SGD 30", "Transport": "SGD 33", "Health & Wellness": "SGD 23",
        "Utilities": "SGD 145",
    }
    assert dash.texts(SHARE)["Food & Drink"] == "22.7%"
    assert dash.bars(SHARE) == pytest.approx(
        {"Food & Drink": 22.7, "Subscriptions": 10.0, "Transport": 11.0, "Health & Wellness": 7.7, "Utilities": 48.6},
        abs=0.051,
    )
    assert dash.chart(IN_OUT) == {"Income": {JAN: 3501.20}, "Spend": {JAN: 548.45}}
    assert dash.chart(DAILY) == {
        "Food & Drink": {2: 45.30, 15: 22.40},
        "Subscriptions": {3: 9.99, 9: 15.98, 11: 3.98},
        "Transport": {4: 14.20, 5: 18.50},
        "Health & Wellness": {8: 23.10},
        "Utilities": {12: 145.00},
    }
    assert sorted(dash.bars(MERCHANTS).values()) == [3.98, 9.99, 14.20, 15.98, 18.50, 22.40, 23.10, 45.30, 145.00]
    assert dash.bars(RUNNING) == {
        "2025-01-02": 45.30, "2025-01-03": 55.29, "2025-01-04": 69.49, "2025-01-05": 87.99, "2025-01-08": 111.09,
        "2025-01-09": 127.07, "2025-01-11": 131.05, "2025-01-12": 276.05, "2025-01-15": 298.45,
    }
    assert dash.chart(BUDGET) == {"Actual Spend": spent, "Budget Limit": dict.fromkeys(spent, 0)}


def test_starting_again_keeps_everything(page, app_url, db):
    """No sample data is added to a database that is already there."""
    new_database(db, statement(*HOUSEHOLD))
    before = everything(db)
    dash = Dashboard(page, app_url).open()
    eventually(dash.top_row, ALL_MONTHS)
    expect(dash.sidebar.get_by_text("10 total transactions")).to_be_visible()
    assert dash.crashes() == []
    assert everything(db) == before


# --------------------------------------------------------------------------
# Filters, totals and charts
# --------------------------------------------------------------------------

def test_the_charts_agree_with_the_transactions(view):
    """Three months and one shop visited twice, which the sample does not have."""
    eventually(lambda: view.bars(SPEND), ALL_SPENDING)
    eventually(lambda: len(view.charts()), 7)
    assert view.bars(MERCHANTS) == {
        "AIA PREMIUM": 80.00, "MR. MYSTERY": 20.00, "KOPITIAM": 10.75, "YOUTUBE PREMIUM": 9.99,
    }
    assert view.chart(IN_OUT) == {
        "Income": {JAN: 3000.00, FEB: 3015.00},
        "Spend": {JAN: 14.49, FEB: 46.25, MAR: 200.00},
    }
    assert view.chart(DAILY) == {
        "Food & Drink": {1: 6.25, 5: 4.50},
        "Subscriptions": {5: 9.99},
        "Uncategorised": {5: 20.00},
        "Insurance": {31: 80.00},
    }
    assert view.bars(RUNNING) == {
        "2025-01-05": 14.49, "2025-02-01": 20.74, "2025-03-05": 40.74, "2025-03-31": 120.74,
    }
    assert view.bars(SHARE) == pytest.approx(
        {"Insurance": 66.3, "Uncategorised": 16.6, "Food & Drink": 8.9, "Subscriptions": 8.3}, abs=0.051
    )
    assert view.chart(BUDGET_3)["Actual Spend"] == ALL_SPENDING


def test_month_filter(view):
    eventually(view.top_row, ALL_MONTHS)
    assert view.picked(MONTHS) == [JAN, FEB, MAR]
    expect(view.main.get_by_text(f"Showing 5 expense transactions · {JAN}, {FEB}, {MAR}")).to_be_visible()

    view.unpick(MONTHS, MAR)  # several
    eventually(view.top_row, top_row("60.74", "6,015.00", "5,954.26", 2))
    eventually(lambda: view.bars(SPEND), {"Food & Drink": 10.75, "Subscriptions": 9.99})

    view.unpick(MONTHS, JAN)  # one
    eventually(view.top_row, top_row("46.25", "3,015.00", "2,968.75", 1))
    eventually(lambda: view.bars(SPEND), {"Food & Drink": 6.25})
    eventually(lambda: view.chart(IN_OUT), {"Income": {FEB: 3015.00}, "Spend": {FEB: 46.25}})

    view.unpick(MONTHS, FEB)  # none, which means all
    eventually(view.top_row, ALL_MONTHS)
    eventually(lambda: view.bars(SPEND), ALL_SPENDING)

    view.pick(MONTHS, MAR)  # more out than in
    eventually(view.top_row, top_row("200.00", "0.00", "-200.00", 2))
    view.open_log()
    eventually(lambda: brief(view.log()), [row for row in OUTGOING if row[0] >= MAR])


def test_category_filter(view):
    view.open_log()
    eventually(lambda: view.bars(SPEND), ALL_SPENDING)

    view.unpick(CATEGORIES, "Insurance")
    eventually(lambda: view.bars(SPEND), {k: v for k, v in ALL_SPENDING.items() if k != "Insurance"})
    eventually(lambda: view.bars(MERCHANTS), {"MR. MYSTERY": 20.00, "KOPITIAM": 10.75, "YOUTUBE PREMIUM": 9.99})
    eventually(lambda: max(view.bars(RUNNING).values()), 40.74)  # 120.74 - 80.00
    eventually(lambda: brief(view.log()), OUTGOING[:-1])
    # the money totals are for the months, whatever the categories
    eventually(view.top_row, top_row("260.74", "6,015.00", "5,754.26", 3))

    view.unpick_all(CATEGORIES)  # none, which means all
    eventually(lambda: view.bars(SPEND), ALL_SPENDING)
    eventually(lambda: brief(view.log()), OUTGOING)


def test_transfers_and_income_are_hidden_until_switched_on(view):
    with_transfers = {**ALL_SPENDING, "PayNow & FAST": 40.00, "Cash Withdrawals": 100.00}
    view.open_log()
    eventually(lambda: view.bars(SPEND), ALL_SPENDING)
    eventually(lambda: brief(view.log()), OUTGOING)

    view.switch(TRANSFERS)  # transfers alone
    eventually(lambda: view.bars(SPEND), with_transfers)
    eventually(lambda: max(view.bars(RUNNING).values()), 260.74)
    eventually(view.top_row, {**ALL_MONTHS, "Unique Merchants": "6"})
    eventually(lambda: brief(view.log()), OUTGOING)

    view.switch(INCOME)  # both
    eventually(lambda: brief(view.log()), sorted(OUTGOING + INCOMING))
    eventually(lambda: view.bars(SPEND), with_transfers)

    view.switch(TRANSFERS)  # income alone
    eventually(lambda: view.bars(SPEND), ALL_SPENDING)
    eventually(lambda: [row for row in brief(view.log()) if row[1] > 0], INCOMING)
    eventually(view.top_row, ALL_MONTHS)


def test_filters_that_leave_nothing_to_show(view):
    view.open_log()
    view.unpick_all(CATEGORIES)
    view.pick(CATEGORIES, "Income")
    eventually(view.top_row, {**ALL_MONTHS, "Unique Merchants": "0"})
    expect(view.main.get_by_text("Showing 0 expense transactions")).to_be_visible()
    expect(view.page.get_by_test_id("stPlotlyChart")).to_have_count(7)
    eventually(view.log, [])
    assert view.crashes() == [] and view.messages("Error") == ""
    assert view.export() == []

    view.unpick(MONTHS, JAN, FEB)  # March has no income at all
    eventually(view.top_row, top_row("200.00", "0.00", "-200.00", 0))
    view.switch(INCOME)
    eventually(view.log, [])


# --------------------------------------------------------------------------
# Uploading a statement
# --------------------------------------------------------------------------

def test_upload_updates_the_totals_and_the_month_filter(dash):
    eventually(dash.top_row, ALL_MONTHS)
    dash.upload(statement(
        ("10/04/2025", "KOPITIAM", "1,003.30", "", "POS"),
        ("11/04/2025", "ACME PTE LTD", "", "100.00", "SAL"),
        HOUSEHOLD[-1],  # already there
    ))
    dash.expect_message("Success", "2 new transactions added")
    dash.expect_message("Success", "1 duplicates skipped")
    assert dash.messages("Error") == ""

    def check():
        eventually(dash.top_row, top_row("1,264.04", "6,115.00", "4,850.96", 4))
        eventually(lambda: dash.picked(MONTHS), [JAN, FEB, MAR, APR])
        eventually(lambda: dash.bars(SPEND), {**ALL_SPENDING, "Food & Drink": 1014.05})
        expect(dash.sidebar.get_by_text("12 total transactions")).to_be_visible()

    check()
    dash.reload()
    check()


def test_uploading_the_same_file_twice_adds_nothing(dash, db):
    before = everything(db)
    dash.upload(statement(*HOUSEHOLD))
    dash.expect_message("Success", "0 new transactions added")
    dash.expect_message("Success", "10 duplicates skipped")
    eventually(dash.top_row, ALL_MONTHS)
    expect(dash.sidebar.get_by_text("10 total transactions")).to_be_visible()
    assert everything(db) == before


def test_upload_tells_which_lines_were_left_out(dash):
    dash.upload(statement(
        ("10/04/2025", "KOPITIAM", "3.30", "", "POS"),       # line 2
        ("31/04/2025", "BAD DATE", "500.00", "", "POS"),     # line 3
        ("12/04/2025", "KOPITIAM", "0.70", "", "POS"),       # line 4
        ("13/04/2025", "BAD AMOUNT", "five", "", "POS"),     # line 5
    ))
    dash.expect_message("Success", "2 new transactions added")
    dash.expect_message("Warning", "2 row(s) left out")
    dash.expect_message("Warning", "lines 3 and 5")
    eventually(dash.top_row, {**ALL_MONTHS, "Total Spent": "SGD 264.74", "Net Flow": "SGD 5,750.26"})
    expect(dash.sidebar.get_by_text("12 total transactions")).to_be_visible()


def test_a_rejected_file_is_explained_and_changes_nothing(dash, db):
    before = everything(db)
    no_deposits = statement(
        ("10/04/2025", "KOPITIAM", "3.30", "POS"),
        headings=["Transaction Date", "Description", "Withdrawal Amount", "Transaction Code"],
    )
    for file, reason in [
        (b"", "Error"),
        (no_deposits, "deposit"),
        (statement(), "no transactions"),
        (b"name,age\nBob,42\n", "Unsupported"),
    ]:
        dash.upload(file)
        dash.expect_message("Error", reason)
        assert "Processed" not in dash.messages("Success")
        assert everything(db) == before
    eventually(dash.top_row, ALL_MONTHS)
    dash.reload()
    eventually(dash.top_row, ALL_MONTHS)


# --------------------------------------------------------------------------
# The transaction log
# --------------------------------------------------------------------------

def test_the_log_shows_each_transaction_newest_first(view):
    view.open_log()
    eventually(lambda: brief(view.log()), OUTGOING)
    dates = [row["Date"] for row in view.log()]
    assert dates == sorted(dates, reverse=True)
    assert view.log()[0] == {
        "Date": "2025-03-31", "Amount (SGD)": "-80", "Code": "AIA", "Merchant": "AIA PREMIUM",
        "Category": "Insurance", "Description": "AIA PREMIUM",
    }


@pytest.fixture
def searched(view):
    """Search the log, and check which merchants are left."""
    view.open_log()

    def run(text, expected):
        view.search(text)
        eventually(lambda: sorted(row["Merchant"] for row in view.log()), expected)
        assert view.crashes() == []

    return run


def test_search(searched):
    searched("KOPITIAM", ["KOPITIAM", "KOPITIAM"])
    searched("kopi", ["KOPITIAM", "KOPITIAM"])          # part of the name, in lower case
    searched("youtube prem", ["YOUTUBE PREMIUM"])       # only in the merchant name
    searched("04jan", ["YOUTUBE PREMIUM"])              # only in the description
    searched("no such shop", [])
    searched("", [
        "AIA PREMIUM", "CASH BUGIS", "JOHN TAN", "KOPITIAM", "KOPITIAM", "MR. MYSTERY", "YOUTUBE PREMIUM",
    ])


def test_search_takes_symbols_as_typed(searched):
    """These would match everything, or fail, if they were read as a pattern."""
    searched(".", ["MR. MYSTERY", "YOUTUBE PREMIUM"])   # the bank writes "GOOGLE*YOUTUBEPREMIUM G. ..."
    searched("K.PITIAM", [])
    searched("MYSTERY|KOPITIAM", [])
    searched("(", [])
    searched("*", ["YOUTUBE PREMIUM"])


def test_the_export_holds_the_rows_on_screen(view):
    def rows(found):
        return [{**row, "Amount (SGD)": float(row["Amount (SGD)"])} for row in found]

    view.open_log()
    eventually(lambda: brief(view.log()), OUTGOING)
    assert brief(view.export()) == OUTGOING
    assert rows(view.export()) == rows(view.log())

    view.search("kopi")
    eventually(lambda: brief(view.log()), [OUTGOING[1], OUTGOING[2]])
    assert rows(view.export()) == rows(view.log())
    view.search("")

    view.switch(INCOME)
    view.unpick(MONTHS, MAR, JAN)
    february = [OUTGOING[2], OUTGOING[3], INCOMING[1], INCOMING[2]]
    eventually(lambda: brief(view.log()), sorted(february))
    assert rows(view.export()) == rows(view.log())


def test_changing_a_category(dash, db):
    def kopitiam():
        return [row["Category"] for row in dash.log() if row["Merchant"] == "KOPITIAM"]

    moved = {**ALL_SPENDING, "Entertainment": 10.75}
    del moved["Food & Drink"]

    dash.open_log()
    before = everything(db)
    dash.change_category("KOPITIAM", "Entertainment")
    dash.expect_message("Warning", "re-categorised 1 transaction(s)")
    assert everything(db) == before, "nothing may be stored before it is saved"

    dash.save_categories()
    dash.expect_message("Success", "Categories successfully updated")
    eventually(kopitiam, ["Entertainment", "Entertainment"])  # both, though one was changed
    eventually(lambda: dash.bars(SPEND), moved)
    eventually(dash.top_row, ALL_MONTHS)

    dash.reload()
    dash.open_log()
    eventually(kopitiam, ["Entertainment", "Entertainment"])
    eventually(lambda: dash.bars(SPEND), moved)
    assert [row for row in brief(dash.log()) if row[2] != "Entertainment"] == [
        row for row in OUTGOING if row[2] != "Food & Drink"
    ]
    in_file = transactions(db).query("merchant == 'KOPITIAM'")
    assert in_file["category"].tolist() == ["Entertainment", "Entertainment"]


def test_changing_two_categories_at_once_updates_the_totals(dash):
    """Moving a shop to Transfers takes it out of the spending."""
    dash.open_log()
    dash.change_category("MR. MYSTERY", "Transfers")
    dash.change_category("AIA PREMIUM", "Banking Fees")
    dash.save_categories()
    dash.expect_message("Success", "Categories successfully updated")
    eventually(
        lambda: dash.bars(SPEND), {"Food & Drink": 10.75, "Subscriptions": 9.99, "Banking Fees": 80.00}
    )
    eventually(dash.top_row, {**ALL_MONTHS, "Unique Merchants": "3"})


def test_uncategorised_transactions_are_pointed_out(dash):
    dash.expect_message("Warning", "1 uncategorised transactions")
    dash.expect_message("Warning", "SGD -20.00")
    dash.open_log()
    dash.change_category("MR. MYSTERY", "Shopping")
    dash.save_categories()
    dash.expect_message("Success", "All transactions are categorised")


# --------------------------------------------------------------------------
# Budgets
# --------------------------------------------------------------------------

def limits(dash) -> dict[str, float]:
    """The limits on screen, without the categories that have none."""
    return {name: float(limit) for name, limit in dash.budgets().items() if float(limit or 0)}


def test_every_spending_category_has_a_budget_row(view):
    eventually(lambda: sorted(view.budgets()), sorted(ALL_SPENDING))
    assert limits(view) == {}


def test_setting_changing_and_clearing_a_limit(dash):
    for typed, shown in [("100", {"Food & Drink": 100.00}), ("12.50", {"Food & Drink": 12.50}), ("", {})]:
        dash.set_budget("Food & Drink", typed)
        dash.save_budgets()
        dash.expect_message("Success", "Budgets successfully updated")
        eventually(lambda: limits(dash), shown)
        dash.reload()
        eventually(lambda: limits(dash), shown)
        # the chart multiplies the limit by the three months shown
        eventually(lambda: dash.chart(BUDGET_3)["Budget Limit"]["Food & Drink"], shown.get("Food & Drink", 0) * 3)
        eventually(lambda: dash.chart(BUDGET_3)["Actual Spend"], ALL_SPENDING)


def test_unusual_limits(page, app_url, db):
    new_database(db, statement(*HOUSEHOLD))
    save_budgets(str(db), DataFrame({"category": ["Subscriptions"], "monthly_limit": [7.50]}))
    dash = Dashboard(page, app_url).open()
    eventually(lambda: limits(dash), {"Subscriptions": 7.50})

    dash.set_budget("Subscriptions", "0")
    dash.set_budget("Insurance", "123456789.99")
    dash.set_budget("Uncategorised", "-5")
    dash.save_budgets()
    dash.expect_message("Success", "Budgets successfully updated")
    dash.reload()
    eventually(lambda: limits(dash).get("Insurance"), 123456789.99)
    assert "Subscriptions" not in limits(dash)
    assert query(db, "SELECT COUNT(*) FROM Budgets WHERE monthly_limit < 0") == [(0,)], "no limit can be negative"
    assert dash.crashes() == []


def test_a_limit_that_is_not_saved_is_not_kept(view):
    view.set_budget("Food & Drink", "100")
    eventually(lambda: limits(view), {"Food & Drink": 100.00})
    view.reload()
    eventually(lambda: limits(view), {})


def test_the_budget_chart_follows_the_filters(dash):
    dash.set_budget("Food & Drink", "10.25")
    dash.save_budgets()
    eventually(lambda: dash.chart(BUDGET_3), {
        "Actual Spend": ALL_SPENDING,
        "Budget Limit": {"Food & Drink": 30.75, "Subscriptions": 0, "Uncategorised": 0, "Insurance": 0},
    })

    dash.unpick(MONTHS, JAN)
    eventually(lambda: dash.chart("Budget vs Actual Spend over 2 months (SGD)")["Budget Limit"]["Food & Drink"], 20.50)

    dash.unpick(MONTHS, FEB)  # nothing was spent on food in March, but the limit still counts
    eventually(lambda: dash.chart(BUDGET), {
        "Actual Spend": {"Food & Drink": 0, "Uncategorised": 20.00, "Insurance": 80.00},
        "Budget Limit": {"Food & Drink": 10.25, "Uncategorised": 0, "Insurance": 0},
    })


def test_an_upload_keeps_budgets_and_chosen_categories(dash):
    dash.open_log()
    dash.change_category("KOPITIAM", "Entertainment")
    dash.save_categories()
    dash.set_budget("Insurance", "90")
    dash.save_budgets()
    dash.upload(statement(("10/04/2025", "KOPITIAM", "3.30", "", "POS")))
    dash.expect_message("Success", "1 new transactions added")
    eventually(lambda: dash.bars(SPEND)["Entertainment"], 14.05)  # 4.50 + 6.25 + 3.30
    eventually(lambda: limits(dash), {"Insurance": 90.00})
