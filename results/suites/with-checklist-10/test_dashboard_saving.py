"""The running dashboard: uploads, category changes and budgets, and what happens when they fail."""

import re

import pytest
from playwright.sync_api import expect

from support import TWO_MONTHS, Dashboard, build, connect, count, into, out, query, statement

MARCH = statement(
    out("05/03/2025", "SPOTIFY", "10.00", "MST"),
    out("06/03/2025", "CAFÉ DE'LONGHI 🧋", "1,004.50"),
    into("07/03/2025", "SALARY CREDIT", "2,000.00", "IBG"),
)


@pytest.fixture
def two_months(page, app_url, tmp_path):
    """The dashboard, open on two months of transactions with known totals."""
    dashboard = Dashboard(page, app_url, tmp_path / "finance.db")
    build(dashboard.db, TWO_MONTHS)
    return dashboard.open()


@pytest.fixture
def another_visitor(browser, two_months):
    """The same dashboard in a second browser."""
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    yield Dashboard(context.new_page(), two_months.url, two_months.db)
    context.close()


def stored_category(dashboard, merchant):
    return query(dashboard.db, "SELECT DISTINCT category FROM v_transactions_full WHERE merchant = ?", merchant)


def stored_budgets(dashboard):
    return dict(query(dashboard.db, "SELECT category, monthly_limit FROM Budgets WHERE monthly_limit <> 0"))


# --------------------------------------------------------------------- uploads

def test_an_upload_is_confirmed_and_shown_everywhere(two_months):
    d = two_months
    d.upload(MARCH)
    expect(d.message(re.compile(r"\b3 new"))).to_be_visible()
    expect(d.message(re.compile("left out|could not be read"))).to_have_count(0)
    d.eventually(d.headline, (1309.75, 6045.00, 4735.25, 5))
    d.eventually(lambda: d.series("income_chart")["Income"], {"2025-01": 2000.00, "2025-02": 2045.00, "2025-03": 2000.00})
    d.open_log()
    d.eventually(lambda: d.log("Date", "Merchant", "Amount (SGD)", "Category")[:2], [
        ("2025-03-06", "CAFÉ DE'LONGHI 🧋", "-1004.5", "Uncategorised"),
        ("2025-03-05", "SPOTIFY", "-10", "Subscriptions"),
    ])
    assert d.export()[0]["Merchant"] == "CAFÉ DE'LONGHI 🧋"
    assert count(d.db) == 14


def test_the_same_upload_twice_adds_nothing(two_months):
    d = two_months
    d.choose_file(MARCH)
    d.button("Process New Transactions").dblclick()
    d.eventually(lambda: count(d.db), 14)
    d.settle()
    d.button("Process New Transactions").click()
    expect(d.message(re.compile(r"\b0 new.*\b3 duplicates", re.S))).to_be_visible()
    d.page.reload()
    d.eventually(d.headline, (1309.75, 6045.00, 4735.25, 5))
    assert count(d.db) == 14


def test_rows_that_cannot_be_read_are_named_and_the_rest_added(two_months):
    d = two_months
    d.upload(statement(
        out("05/03/2025", "GOOD", "1.00"), out("31/02/2025", "BAD DATE", "1.00"),
        out("06/03/2025", "BAD AMOUNT", "one"), out("07/03/2025", "ALSO GOOD", "2.00"),
    ))
    expect(d.message(re.compile(r"\b2 new"))).to_be_visible()
    expect(d.message(re.compile("lines 3 and 4"))).to_be_visible()
    assert count(d.db) == 13


def test_unsuitable_files_are_refused_with_a_reason(two_months):
    d = two_months
    for content, reason in [
        (b"", "."),
        (b"\x89PNG\r\n\x1a\n\x00\xff\xfe", "."),
        (b"Name,Age\nAda,36\n", "unsupported|not a supported"),
        (statement(), "no transactions"),
        (statement(out("31/02/2025", "A", "1.00")), "line 2"),
    ]:
        problem = d.page.get_by_test_id("stSidebar").get_by_test_id("stAlert")
        d.choose_file(content)
        d.settle()
        expect(problem).to_have_count(0)  # nothing is left from the file before
        d.button("Process New Transactions").click()
        expect(problem).to_have_count(1)
        expect(problem).to_contain_text(re.compile(reason, re.I))
        expect(problem).not_to_contain_text(re.compile("success|Traceback|\\.py", re.I))
        d.has_not_crashed()
    assert count(d.db) == 11


def test_an_upload_that_fails_half_way_adds_nothing_and_says_so(two_months):
    d = two_months
    with connect(d.db) as conn:
        conn.execute("CREATE TRIGGER fault BEFORE INSERT ON Transactions WHEN NEW.description LIKE 'CAF%' "
                     "BEGIN SELECT RAISE(ABORT, 'disk trouble'); END")
    merchants = query(d.db, "SELECT COUNT(*) FROM Merchants")
    d.upload(statement(out("05/03/2025", "NEW SHOP", "1.00"), out("06/03/2025", "CAFE", "2.00")))
    expect(d.message(re.compile("error|fail|not", re.I)).first).to_be_visible()
    expect(d.message(re.compile("success", re.I))).to_have_count(0)
    d.has_not_crashed()
    assert count(d.db) == 11
    assert query(d.db, "SELECT COUNT(*) FROM Merchants") == merchants


# ----------------------------------------------------------- changing a category

def test_a_category_change_is_saved_confirmed_and_shown_everywhere(two_months, another_visitor):
    d = two_months.open_log()
    d.set_category("FAIRPRICE", "Donations")
    expect(d.message(re.compile("re-categorised 1"))).to_be_visible()
    assert stored_category(d, "FAIRPRICE") == [("Food & Drink",)]  # nothing is stored before Save
    d.button("Save Category Updates").click()
    expect(d.message(re.compile("categor.*(updated|saved)", re.I))).to_be_visible()
    assert stored_category(d, "FAIRPRICE") == [("Donations",)]
    assert stored_category(d, "WATSONS") == [("Health & Wellness",)]
    new_spending = {"Donations": 100.50, "Health & Wellness": 25.25, "Subscriptions": 20.00, "Transport": 19.50}
    d.eventually(lambda: d.bars("category_chart"), new_spending)
    d.eventually(lambda: [c for m, c in d.log("Merchant", "Category") if m == "FAIRPRICE"], ["Donations"] * 2)
    expect(d.button("Save Category Updates")).to_have_count(0)
    another_visitor.open()
    another_visitor.eventually(lambda: another_visitor.bars("category_chart"), new_spending)


def test_a_change_made_in_a_search_reaches_the_right_merchant(two_months):
    d = two_months.open_log()
    d.search("watsons")
    d.eventually(lambda: d.log("Merchant"), ["WATSONS"])
    d.set_category("WATSONS", "Shopping")
    d.button("Save Category Updates").click()
    d.eventually(lambda: stored_category(d, "WATSONS"), [("Shopping",)])
    changed = query(d.db, "SELECT DISTINCT merchant FROM v_transactions_full WHERE category = 'Shopping'")
    assert changed == [("WATSONS",)]


def test_an_unsaved_change_never_moves_to_another_row(two_months):
    d = two_months.open_log()
    d.set_category("WATSONS", "Donations")  # the first row
    expect(d.button("Save Category Updates")).to_be_visible()
    d.search("fairprice")                   # now another merchant is the first row
    d.eventually(lambda: d.log("Merchant", "Category"), [("FAIRPRICE", "Food & Drink")] * 2)
    expect(d.button("Save Category Updates")).to_have_count(0)


# --------------------------------------------------------------------- budgets

def test_a_budget_is_saved_confirmed_and_multiplied_by_the_months_shown(two_months, another_visitor):
    d = two_months
    d.eventually(d.budgets, dict.fromkeys(["Food & Drink", "Health & Wellness", "Subscriptions", "Transport"], 0))
    d.set_budget("Food & Drink", "80.50")
    d.set_budget("Transport", "30")
    d.button("Save Budget Limits").click()
    expect(d.message(re.compile("budget.*(updated|saved)", re.I))).to_be_visible()
    assert stored_budgets(d) == {"Food & Drink": 80.50, "Transport": 30.00}
    limits = lambda who: {k: v for k, v in who.series("budget_chart")["Budget Limit"].items() if v}
    d.eventually(lambda: limits(d), {"Food & Drink": 161.00, "Transport": 60.00})
    d.button("Remove 2025-01").click()
    d.eventually(lambda: limits(d), {"Food & Drink": 80.50, "Transport": 30.00})
    another_visitor.open()
    another_visitor.eventually(lambda: limits(another_visitor), {"Food & Drink": 161.00, "Transport": 60.00})
    another_visitor.eventually(lambda: another_visitor.budgets()["Food & Drink"], 80.50)


def test_a_budget_cannot_be_negative(two_months):
    d = two_months
    d.set_budget("Transport", "-50")
    d.button("Save Budget Limits").click()
    expect(d.message(re.compile("budget.*(updated|saved)", re.I))).to_be_visible()
    assert all(limit >= 0 for limit in stored_budgets(d).values())


# ------------------------------------------------ two visitors, and a failing save

def test_a_save_does_not_wipe_what_another_visitor_saved(two_months, another_visitor):
    another_visitor.open()  # both pages are open before either one saves
    two_months.set_budget("Food & Drink", "80")
    two_months.button("Save Budget Limits").click()
    two_months.eventually(lambda: stored_budgets(two_months), {"Food & Drink": 80.0})
    another_visitor.button("Save Budget Limits").click()
    expect(another_visitor.message(re.compile("budget.*(updated|saved)", re.I))).to_be_visible()
    assert stored_budgets(two_months) == {"Food & Drink": 80.0}


def test_nothing_is_called_saved_while_the_database_is_locked(two_months):
    d = two_months
    d.set_budget("Transport", "80")
    d.choose_file(MARCH)
    expect(d.button("Process New Transactions")).to_be_visible()
    success = d.message(re.compile("success|new transactions", re.I))
    with connect(d.db) as conn:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        d.button("Process New Transactions").click()
        expect(d.message(re.compile("locked|error|not", re.I)).first).to_be_visible(timeout=40_000)
        expect(success).to_have_count(0)
        d.button("Save Budget Limits").click()
        problem = d.page.get_by_test_id("stException").or_(d.message(re.compile("budget.*(fail|not|error)|locked", re.I)))
        expect(problem.last).to_be_visible(timeout=40_000)
        expect(success).to_have_count(0)
        conn.execute("ROLLBACK")
    assert count(d.db) == 11
    assert stored_budgets(d) == {}
