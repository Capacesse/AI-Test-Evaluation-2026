"""
Test plan, sections 1, 5, 6 and 7, in the running dashboard: starting it, uploading
statements, changing categories and setting budgets.

After each save these tests check what the user is told, what the screen shows, and
what is still there after a reload.
"""

import sqlite3

import pytest

from dashboard_page import Dashboard, running_app
from helpers import THREE_MONTHS, contents, import_statement, new_database, statement

MONTHS, CATEGORIES = "Month(s)", "Categories"

# The sample file, added up by hand.
SAMPLE_TOP_ROW = ("548.45", "3,501.20", "2,952.75", 9)
SAMPLE_SPENDING = {
    "Food & Drink": 67.70,           # 45.30 + 22.40
    "Utilities": 145.00,
    "Transport": 32.70,              # 14.20 + 18.50
    "Subscriptions": 29.95,          # 9.99 + 15.98 + 3.98
    "Health & Wellness": 23.10,
}


@pytest.fixture
def fresh(page, app_url):
    """The dashboard on its first start, showing the sample data."""
    return Dashboard(page, app_url).open()


@pytest.fixture
def three_months(page, tmp_path):
    """The dashboard on a database that holds THREE_MONTHS."""
    path = tmp_path / "three_months.db"
    conn = new_database(path)
    import_statement(conn, THREE_MONTHS)
    conn.close()
    with running_app(path) as url:
        yield Dashboard(page, url).open()


def query(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


# ── Starting ───────────────────────────────────────────────────────────────

def test_the_first_start_shows_the_sample_data(fresh, tmp_path):
    fresh.expect_top_row(*SAMPLE_TOP_ROW)
    assert fresh.errors() == []
    assert len(fresh.charts()) == 7
    assert fresh.metric("Code Coverage") == "69%"       # 9 of 13: three are blank, BP is unknown
    assert fresh.spend_by_category() == SAMPLE_SPENDING
    assert fresh.selected(MONTHS) == ["2025-01"]
    assert set(fresh.selected(CATEGORIES)) == {
        *SAMPLE_SPENDING, "Income", "Transfers", "Cash Withdrawals"}
    assert {c: float(limit) for c, limit in fresh.budgets().items()} == dict.fromkeys(SAMPLE_SPENDING, 0)
    fresh.open_log()
    assert len(fresh.log()) == 11
    fresh.tick("Include Income")
    assert len(fresh.log()) == 13
    assert query(tmp_path / "finance.db", "SELECT COUNT(*) FROM Transactions") == [(13,)]


def test_starting_again_changes_nothing(page, tmp_path):
    path = tmp_path / "mine.db"
    conn = new_database(path)
    import_statement(conn, THREE_MONTHS)
    conn.execute("UPDATE Merchants SET category_id = (SELECT category_id FROM Categories "
                 "WHERE name = 'Entertainment') WHERE name = 'IKEA TAMPINES'")
    conn.execute("INSERT INTO Budgets VALUES ('Entertainment', 123.45)")
    conn.commit()
    conn.close()
    before = contents(path)
    for _ in range(2):
        with running_app(path) as url:
            dash = Dashboard(page, url).open()
            dash.expect_top_row("439.98", "3,245.50", "2,805.52", 3)
            assert dash.budget_chart()["Entertainment"] == (269.95, 370.35)     # 3 x 123.45
            assert dash.errors() == []
        assert contents(path) == before


def test_a_database_with_no_transactions_is_explained(page, tmp_path):
    path = tmp_path / "empty.db"
    new_database(path).close()
    with running_app(path) as url:
        dash = Dashboard(page, url)
        page.goto(url)
        dash.expect_message("no transactions")
        assert page.locator('[data-testid="stException"]').count() == 0


# ── Uploading ──────────────────────────────────────────────────────────────

FEB_4 = ("04/02/2025", "KOPITIAM BEDOK SI SGP 04FEB 5264-7110-0000-0000", "1,012.80", "", "POS")
FEB_5 = ("05/02/2025", "SALARY ACME", "", "2,000.00", "SAL")
MAR_1 = ("01/03/2025", "IKEA TAMPINES", "100.05", "", "POS")
MAR_2 = ("02/03/2025", "IKEA TAMPINES", "0.95", "", "POS")


def test_an_upload_adds_new_rows_once_and_updates_the_page(fresh, tmp_path):
    fresh.upload(statement(FEB_4, FEB_5, MAR_1))
    fresh.expect_upload_result(added=3, skipped=0)

    # 548.45 + 1,012.80 + 100.05 out, 3,501.20 + 2,000.00 in, and two new shops
    after = ("1,661.30", "5,501.20", "3,839.90", 11)
    all_months = ["2025-01", "2025-02", "2025-03"]
    spending = {**SAMPLE_SPENDING, "Food & Drink": 1080.50, "Shopping": 100.05}
    fresh.expect_top_row(*after)
    fresh.eventually(lambda: fresh.selected(MONTHS), all_months)
    fresh.eventually(fresh.spend_by_category, spending)

    fresh.upload(statement(FEB_4, FEB_5, MAR_1))                # the same file again
    fresh.expect_upload_result(added=0, skipped=3)
    fresh.expect_top_row(*after)

    fresh.upload(statement(FEB_5, MAR_1, MAR_2), "overlap.csv")  # one row is new
    fresh.expect_upload_result(added=1, skipped=2)
    after = ("1,662.25", "5,501.20", "3,838.95", 11)
    fresh.expect_top_row(*after)

    fresh.reload()
    fresh.expect_top_row(*after)
    assert fresh.selected(MONTHS) == all_months
    assert fresh.spend_by_category() == {**spending, "Shopping": 101.00}
    assert query(tmp_path / "finance.db", "SELECT COUNT(*) FROM Transactions") == [(17,)]


def test_unreadable_rows_are_named_and_the_rest_is_stored(fresh):
    fresh.upload(statement(
        FEB_4, ("31/02/2025", "BAD DATE", "5.00", "", "POS"), MAR_1,
        ("02/03/2025", "BAD AMOUNT", "five", "", "POS"), MAR_2))
    fresh.expect_upload_result(added=3, skipped=0)
    fresh.expect_message(r"lines 3 and 5\b")
    after = ("1,662.25", "3,501.20", "1,838.95", 11)            # 548.45 + 1,113.80
    fresh.expect_top_row(*after)
    fresh.reload()
    fresh.expect_top_row(*after)


def test_a_rejected_file_changes_nothing_and_says_why(fresh, tmp_path):
    before = contents(tmp_path / "finance.db")
    no_deposit = "Transaction Date,Description,Withdrawal Amount,Transaction Code\n04/02/2025,SHOP,5.00,POS\n"
    for name, text, reason in [
        ("missing column", no_deposit, r"error.*deposit"),
        ("headings only", statement(), r"error.*no transactions"),
        ("empty", "\n", r"error.*\w+"),
        ("not a statement", "name,age\nSam,30\n", r"error.*unsupported"),
        ("a picture", b"\x89PNG\r\n\x1a\n\x00\xff\xfe\x00", r"error.*\w+"),
        ("unreadable", statement(("x", "SHOP", "5.00", "", "POS"), ("y", "SHOP", "5.00", "", "POS")),
         r"error.*lines 2 and 3"),
    ]:
        fresh.upload(text, f"{name}.csv")
        fresh.expect_message(reason)
        assert len(fresh.errors()) == 1, name
        assert contents(tmp_path / "finance.db") == before, name
        fresh.expect_top_row(*SAMPLE_TOP_ROW)
    fresh.reload()
    fresh.expect_top_row(*SAMPLE_TOP_ROW)

    fresh.upload(statement(FEB_4))                              # a good file still works
    fresh.expect_upload_result(added=1, skipped=0)


def test_unknown_shops_are_listed_for_review(fresh):
    fresh.expect_message("all transactions are categorised")
    fresh.upload(statement(
        ("04/02/2025", "QWERTY TRADING", "5.00", "", "QQQ"),
        ("05/02/2025", "QWERTY TRADING", "7.50", "", ""), FEB_4))
    fresh.expect_upload_result(added=3, skipped=0)
    fresh.expect_message(r"2 uncategorised.*-12\.50")
    (row,) = fresh.rows("Total_SGD")
    assert (row["merchant"], row["Count"], float(row["Total_SGD"])) == ("QWERTY TRADING", "2", -12.50)
    fresh.eventually(fresh.spend_by_category, {
        **SAMPLE_SPENDING, "Food & Drink": 1080.50, "Uncategorised": 12.50})


# ── Changing a category ────────────────────────────────────────────────────

def test_a_new_category_moves_every_transaction_of_the_merchant(three_months):
    dash = three_months.open_log()
    dash.change_category("IKEA TAMPINES", "Entertainment")       # one of its two rows
    dash.save_categories()

    spending = {"Entertainment": 269.95, "Food & Drink": 20.05, "Subscriptions": 19.98}

    def check():
        dash.eventually(dash.spend_by_category, spending)
        dash.expect_top_row("439.98", "3,245.50", "2,805.52", 3)
        assert sorted((r["Merchant"], r["Category"]) for r in dash.log()) == [
            ("ATM CASH WITHDRAWAL", "Cash Withdrawals"),
            ("IKEA TAMPINES", "Entertainment"), ("IKEA TAMPINES", "Entertainment"),
            ("JOHN TAN", "PayNow & FAST"),
            ("KOPITIAM BEDOK", "Food & Drink"), ("KOPITIAM BEDOK", "Food & Drink"),
            ("SPOTIFY", "Subscriptions"), ("SPOTIFY", "Subscriptions")]
        assert "Entertainment" in dash.selected(CATEGORIES)
        assert "Entertainment" in dash.budgets() and "Shopping" not in dash.budgets()

    check()
    dash.reload().open_log()
    check()


def test_moving_a_transfer_to_a_spending_category_raises_the_spending(three_months):
    dash = three_months.open_log()
    dash.change_category("ATM CASH WITHDRAWAL", "Shopping")
    dash.expect_message(r"1 transaction")                       # a warning before saving
    dash.save_categories()
    for after_reload in (False, True):
        if after_reload:
            dash.reload()
        dash.eventually(dash.spend_by_category, {
            "Shopping": 369.95, "Food & Drink": 20.05, "Subscriptions": 19.98})
        dash.expect_top_row("439.98", "3,245.50", "2,805.52", 4)


def test_a_category_that_is_not_saved_is_forgotten(three_months):
    dash = three_months.open_log()
    dash.change_category("IKEA TAMPINES", "Entertainment")
    dash.reload()
    assert dash.spend_by_category() == {
        "Shopping": 269.95, "Food & Drink": 20.05, "Subscriptions": 19.98}


# ── Budgets ────────────────────────────────────────────────────────────────

def limits(dash):
    """The budget table as numbers. A blank limit counts as none."""
    return {c: float(text.replace(",", "") or 0) for c, text in dash.budgets().items()}


def test_setting_changing_and_clearing_a_limit(three_months):
    dash = three_months
    assert limits(dash) == {"Shopping": 0, "Food & Drink": 0, "Subscriptions": 0}
    for typed, monthly, three_months_limit in [
        ("100.55", 100.55, 301.65),      # set, with cents
        ("80", 80.00, 240.00),           # changed
        ("", 0, 0),                      # cleared
        ("1234567890.12", 1234567890.12, 3703703670.36),     # very large
        ("0", 0, 0),
    ]:
        dash.set_budget("Shopping", typed)
        dash.save_budgets()
        for after_reload in (False, True):
            if after_reload:
                dash.reload()
            dash.eventually(lambda: dash.budget_chart()["Shopping"], (269.95, three_months_limit))
            assert limits(dash) == {"Shopping": monthly, "Food & Drink": 0, "Subscriptions": 0}, typed
            assert dash.errors() == []


def test_a_negative_limit_is_never_saved(three_months, tmp_path):
    dash = three_months
    dash.set_budget("Shopping", "-50")
    dash.save_budgets()
    dash.reload()
    assert min(limits(dash).values()) >= 0
    assert query(tmp_path / "three_months.db", "SELECT * FROM Budgets WHERE monthly_limit < 0") == []
    assert dash.errors() == []


def test_budgets_are_kept_when_other_things_change(three_months):
    dash = three_months
    dash.set_budget("Shopping", "100")
    dash.save_budgets()
    dash.set_budget("Food & Drink", "5.5")
    dash.save_budgets()
    dash.upload(statement(("07/04/2025", "KOPITIAM BEDOK", "2.00", "", "POS")))
    dash.expect_upload_result(added=1, skipped=0)
    dash.eventually(dash.budget_chart, {                        # now four months
        "Shopping": (269.95, 400.00), "Food & Drink": (22.05, 22.00), "Subscriptions": (19.98, 0)})
    dash.reload()
    assert limits(dash) == {"Shopping": 100.00, "Food & Drink": 5.50, "Subscriptions": 0}
