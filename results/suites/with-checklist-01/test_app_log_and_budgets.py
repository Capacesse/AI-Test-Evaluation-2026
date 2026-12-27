"""The transaction log and the budget table in the running dashboard: searching, exporting and saving."""

import csv
import io
import sqlite3

import pytest
from playwright.sync_api import expect

from helpers import Dashboard, build_database, eventually, merchant_category, query

ROWS = [
    "05/01/2025,FAIRPRICE XTRA JURONG SI SGP 05JAN 5264-7110-0000-0000,40.00,,POS",
    "06/01/2025,GRAB* GPC-000000000000 SI SGP 06JAN 5264-7110-0000-0000,10.00,,",
    "07/01/2025,ACME PAYROLL,,3000.00,IBG",
    "05/02/2025,FAIRPRICE XTRA BISHAN,60.00,,POS",
    "12/02/2025,JOE'S (BAR),7.50,,",
]


@pytest.fixture
def db(tmp_path) -> str:
    return build_database(tmp_path / "finance.db", *ROWS)


@pytest.fixture
def dashboard(db, page, app_url) -> Dashboard:
    return Dashboard(page, app_url).open()


@pytest.fixture
def second_tab(db, browser, app_url):
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    yield Dashboard(context.new_page(), app_url)
    context.close()


@pytest.fixture
def busy_database(db):
    """Another program is writing, so the app cannot save."""
    other = sqlite3.connect(db, isolation_level=None)

    def start():
        other.execute("BEGIN IMMEDIATE")

    yield start
    if other.in_transaction:
        other.execute("ROLLBACK")
    other.close()


def saved_limits(db) -> dict[str, float]:
    return {name: limit for name, limit in query(db, "SELECT category, monthly_limit FROM Budgets") if limit}


# ── The log ──────────────────────────────────────────────────────────────────

def test_the_log_lists_transactions_newest_first(dashboard):
    dashboard.open_log()
    dashboard.toggle("Include Income & Credits")
    dashboard.expect_log_count(5)
    rows = dashboard.log_rows()
    assert [row["Date"] for row in rows] == ["2025-02-12", "2025-02-05", "2025-01-07", "2025-01-06", "2025-01-05"]
    assert rows[2] == {
        "Date": "2025-01-07", "Amount (SGD)": "3000", "Code": "IBG", "Merchant": "ACME PAYROLL",
        "Category": "Income", "Description": "ACME PAYROLL",
    }
    assert rows[4]["Description"] == "FAIRPRICE XTRA JURONG SI SGP 05JAN 5264-7110-0000-0000"


def test_only_the_category_can_be_edited_in_the_log(dashboard):
    dashboard.open_log()
    assert len(dashboard.log_rows()) == 4
    cells = dashboard.cells(dashboard.log_grid)
    editable = cells.evaluate_all(
        "cells => cells.filter(c => c.ariaReadOnly === 'false' || c.getAttribute('aria-readonly') === 'false')"
        ".map(c => c.getAttribute('aria-colindex'))"
    )
    assert set(editable) == {"5"}   # the Category column


def test_search_matches_the_merchant_or_description_as_typed(dashboard):
    dashboard.open_log()
    for text, found in (
        ("fAiRpRiCe", ["2025-02-05", "2025-01-05"]),   # merchant, any case
        ("jurong", ["2025-01-05"]),                    # only in the description
        ("GRAB*", ["2025-01-06"]),                     # not a pattern, just text
        ("joe's (bar)", ["2025-02-12"]),
        ("(", ["2025-02-12"]),
        (".", []),
        ("FAIR|GRAB", []),
        ("nothing like this", []),
    ):
        dashboard.search(text)
        dashboard.expect_log_count(len(found))
        if found:
            eventually(lambda: [row["Date"] for row in dashboard.log_rows()], found)
    dashboard.search("")
    dashboard.expect_log_count(4)
    dashboard.assert_no_crash()


def test_the_export_holds_what_the_log_shows(dashboard):
    dashboard.open_log()
    dashboard.toggle("Include Income & Credits")
    everything = list(csv.DictReader(io.StringIO(dashboard.export_log())))
    assert [row["Amount (SGD)"] for row in everything] == ["-7.5", "-60.0", "3000.0", "-10.0", "-40.0"]

    dashboard.search("fairprice")
    dashboard.expect_log_count(2)
    assert dashboard.export_log().splitlines() == [
        "Date,Amount (SGD),Code,Merchant,Category,Description",
        "2025-02-05,-60.0,POS,FAIRPRICE,Food & Drink,FAIRPRICE XTRA BISHAN",
        "2025-01-05,-40.0,POS,FAIRPRICE,Food & Drink,FAIRPRICE XTRA JURONG SI SGP 05JAN 5264-7110-0000-0000",
    ]

    dashboard.search("")
    dashboard.remove_filter("2025-02")
    dashboard.expect_log_count(3)
    assert "2025-02" not in dashboard.export_log()


# ── Changing a category ──────────────────────────────────────────────────────

def test_a_changed_category_is_saved_and_shown_everywhere(dashboard, second_tab, db):
    dashboard.expect_bars("Spend by Category", {"Food & Drink": 100.0, "Transport": 10.0, "Uncategorised": 7.5})
    dashboard.open_log()
    dashboard.search("jurong")
    dashboard.expect_log_count(1)
    dashboard.pick_category(0, "Education")
    assert merchant_category(db, "FAIRPRICE") == "Food & Drink"   # not until it is saved

    dashboard.save_categories()
    expect(dashboard.categories_saved).to_be_visible()
    assert merchant_category(db, "FAIRPRICE") == "Education"
    assert merchant_category(db, "GRAB") == "Transport"

    # The change is for the merchant, so both FAIRPRICE rows move.
    after = {"Education": 100.0, "Transport": 10.0, "Uncategorised": 7.5}
    dashboard.expect_bars("Spend by Category", after)
    dashboard.search("fairprice")
    eventually(lambda: [row["Category"] for row in dashboard.log_rows()], ["Education", "Education"])
    assert "Education" in dashboard.budgets()
    dashboard.assert_no_crash()

    second_tab.open().expect_bars("Spend by Category", after)
    dashboard.reload().expect_bars("Spend by Category", after)


def test_categorising_a_merchant_clears_it_from_the_review(dashboard, db):
    review = dashboard.main.get_by_test_id("stAlert").filter(has_text="uncategorised transactions")
    expect(review).to_be_visible()
    dashboard.open_log()
    dashboard.search("joe's")
    dashboard.expect_log_count(1)
    dashboard.pick_category(0, "Entertainment")
    dashboard.save_categories()
    expect(dashboard.main.get_by_text("All transactions are categorised")).to_be_visible()
    expect(review).to_have_count(0)
    assert merchant_category(db, "JOE'S (BAR)") == "Entertainment"


def test_an_unsaved_category_never_moves_to_another_merchant(dashboard, db):
    before = query(db, "SELECT * FROM Merchants")
    dashboard.open_log()
    dashboard.search("jurong")
    dashboard.expect_log_count(1)
    dashboard.pick_category(0, "Education")
    dashboard.search("grab")
    eventually(lambda: [(r["Merchant"], r["Category"]) for r in dashboard.log_rows()], [("GRAB", "Transport")])
    expect(dashboard.log.get_by_role("button", name="Save Category Updates")).to_have_count(0)
    assert query(db, "SELECT * FROM Merchants") == before


def test_a_category_that_could_not_be_saved_is_not_called_saved(dashboard, db, busy_database):
    dashboard.open_log()
    dashboard.search("jurong")
    dashboard.expect_log_count(1)
    dashboard.pick_category(0, "Education")
    busy_database()
    dashboard.save_categories()
    expect(dashboard.failure).to_be_visible()
    expect(dashboard.categories_saved).to_have_count(0)
    assert merchant_category(db, "FAIRPRICE") == "Food & Drink"


# ── Budgets ──────────────────────────────────────────────────────────────────

def test_each_spending_category_has_a_budget_row(dashboard):
    assert dashboard.budgets() == {"Uncategorised": "0", "Food & Drink": "0", "Transport": "0"}


def test_a_saved_budget_is_kept_and_compared_with_spending(dashboard, second_tab, db):
    dashboard.type_budget("Food & Drink", "200.50")
    eventually(lambda: dashboard.budgets()["Food & Drink"], "200.5")
    assert saved_limits(db) == {}   # not until it is saved

    dashboard.save_budgets()
    expect(dashboard.budget_saved).to_be_visible()
    assert saved_limits(db) == {"Food & Drink": 200.5}

    # Two months are shown, so the limit counts twice.
    two_months = {"Food & Drink": 401.0, "Transport": 0.0, "Uncategorised": 0.0}
    dashboard.expect_bars("Budget vs Actual Spend over 2 months (SGD)", two_months, series="Budget Limit")
    dashboard.remove_filter("2025-02")
    dashboard.expect_bars(
        "Budget vs Actual Spend (SGD)", {"Food & Drink": 200.5, "Transport": 0.0}, series="Budget Limit"
    )

    for view in (dashboard.reload(), second_tab.open()):
        view.expect_bars("Budget vs Actual Spend over 2 months (SGD)", two_months, series="Budget Limit")
        assert view.budgets()["Food & Drink"] == "200.5"
    dashboard.assert_no_crash()


def test_changing_one_budget_keeps_the_others(dashboard, db):
    for category, amount in (("Food & Drink", "100"), ("Transport", "50"), ("Food & Drink", "120")):
        dashboard.type_budget(category, amount)
        eventually(lambda: dashboard.budgets()[category], amount)
        dashboard.save_budgets()
        expect(dashboard.budget_saved).to_be_visible()
        eventually(lambda: saved_limits(db).get(category), float(amount))
    assert saved_limits(db) == {"Food & Drink": 120.0, "Transport": 50.0}


def test_a_budget_cannot_be_negative(dashboard, db):
    dashboard.type_budget("Transport", "-50")
    dashboard.page.keyboard.press("Escape")
    dashboard.save_budgets()
    dashboard.assert_no_crash()
    assert all(limit >= 0 for limit in saved_limits(db).values())


def test_a_tab_left_open_does_not_undo_a_newer_budget(dashboard, second_tab, db):
    second_tab.open()
    dashboard.type_budget("Food & Drink", "100")
    dashboard.save_budgets()
    expect(dashboard.budget_saved).to_be_visible()

    second_tab.save_budgets()
    expect(second_tab.budget_saved).to_be_visible()
    assert saved_limits(db) == {"Food & Drink": 100.0}
    eventually(lambda: second_tab.budgets()["Food & Drink"], "100")


def test_a_budget_that_could_not_be_saved_is_not_called_saved(dashboard, db, busy_database):
    dashboard.type_budget("Transport", "50")
    dashboard.save_budgets()
    expect(dashboard.budget_saved).to_be_visible()

    dashboard.type_budget("Transport", "75")
    busy_database()
    dashboard.save_budgets()
    expect(dashboard.failure).to_be_visible()
    expect(dashboard.budget_saved).to_have_count(0)
    assert saved_limits(db) == {"Transport": 50.0}
