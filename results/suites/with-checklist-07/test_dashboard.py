"""The running dashboard, used through a real browser."""

import re
import sqlite3

import pandas as pd
import pytest

from helpers import TWO_MONTHS, Dashboard, build_database, eventually, execute, query, statement

from dashboard.data import save_budgets

SAVED = r"saved|updated|success"


@pytest.fixture
def db(tmp_path):
    """The database that `app_url` uses. It does not exist until the first visit, or until a test makes it."""
    return tmp_path / "finance.db"


@pytest.fixture
def sample(page, app_url, db):
    """The dashboard on its first visit, with the sample data."""
    return Dashboard(page, app_url).open()


@pytest.fixture
def app(page, app_url, db):
    """The dashboard with two months of known transactions."""
    build_database(db, *TWO_MONTHS)
    return Dashboard(page, app_url).open()


def numbers(text: str) -> list[int]:
    return [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", text)]


def failure_shown(app) -> str:
    """The user is told something went wrong, by a message or by an error box."""
    return " ".join(eventually(lambda: app.messages("Error") + app.crashed(), bool))


def told_saved(app) -> list[str]:
    return [t for t in app.messages("Success") if re.search(SAVED, t, re.I)]


# --- what the page shows ----------------------------------------------------

def test_the_first_visit_shows_the_sample_statement(sample):
    assert sample.page.get_by_role("heading", name="Personal Finance Tracker").is_visible()
    assert sample.crashed() == [] and sample.messages("Error") == []
    assert sample.total_transactions() == 13
    assert sample.metrics() == {
        "Total Spent": "SGD 548.45", "Total Income": "SGD 3,501.20",
        "Net Flow": "SGD 2,952.75", "Unique Merchants": "9",
    }
    assert sample.spend_by_category() == {
        "Utilities": 145.00, "Food & Drink": 67.70, "Transport": 32.70, "Subscriptions": 29.95,
        "Health & Wellness": 23.10,
    }


def test_the_seven_charts_show_the_right_figures(app):
    assert app.spend_by_category() == {"Food & Drink": 115, "Subscriptions": 20, "Uncategorised": 7.5}
    shares = {k: v for t in app.chart("Share").values() for k, v in t.items()}
    assert shares == {"Food & Drink": 80.7, "Subscriptions": 14.0, "Uncategorised": 5.3}
    assert app.chart("Income vs Spend") == {
        "Income": {"2025-03": 2000, "2025-04": 25}, "Spend": {"2025-03": 375, "2025-04": 167.5}}
    assert app.chart("Daily") == {
        "Food & Drink": {2: 60, 10: 55}, "Subscriptions": {12: 20}, "Uncategorised": {5: 7.5}}
    merchants = {k: v for t in app.chart("Top Merchants").values() for k, v in t.items()}
    assert merchants == {"FAIRPRICE": 115, "NETFLIX.COM": 20, "ZZTOP PARTS": 7.5}
    running = {str(k)[:10]: v for t in app.chart("Running").values() for k, v in t.items()}
    assert running == {"2025-03-10": 55, "2025-03-12": 75, "2025-04-02": 135, "2025-04-05": 142.5}
    assert app.chart("Budget vs Actual")["Actual Spend"] == {
        "Food & Drink": 115, "Subscriptions": 20, "Uncategorised": 7.5}


def test_uncategorised_transactions_are_pointed_out(app):
    text = app.wait_message("Warning", "uncategorised")
    assert numbers(text)[0] == 1 and "7.50" in text
    assert [r["merchant"] for r in app.table("Count")] == ["ZZTOP PARTS"]


def test_choosing_months_changes_every_figure(app):
    assert (app.money("Total Spent"), app.money("Total Income"), app.money("Net Flow")) == (542.5, 2025, 1482.5)
    app.deselect("Month(s)", "2025-03")
    eventually(app.spend_by_category, lambda c: c == {"Food & Drink": 60, "Uncategorised": 7.5})
    assert (app.money("Total Spent"), app.money("Total Income"), app.money("Net Flow")) == (167.5, 25, -142.5)
    assert app.metrics()["Unique Merchants"] == "2"
    assert app.chart("Income vs Spend") == {"Income": {"2025-04": 25}, "Spend": {"2025-04": 167.5}}
    app.open_log()
    assert {r["Date"][:7] for r in app.export()} == {"2025-04"}


def test_choosing_categories_filters_the_spending_and_the_log(app):
    app.deselect("Categories", "Food & Drink")
    eventually(app.spend_by_category, lambda c: c == {"Subscriptions": 20, "Uncategorised": 7.5})
    app.open_log()
    assert "Food & Drink" not in {r["Category"] for r in app.export()}
    # The top row is for the selected months, whatever the categories.
    assert (app.money("Total Spent"), app.money("Total Income")) == (542.5, 2025)


def test_transfers_and_income_stay_hidden_until_switched_on(app):
    app.open_log()
    assert "EMPLOYER" not in {r["Merchant"] for r in app.export()}
    app.tick("Include Transfers / PayNow")
    eventually(app.spend_by_category, lambda c: c == {
        "PayNow & FAST": 300, "Food & Drink": 115, "Cash Withdrawals": 100, "Subscriptions": 20,
        "Uncategorised": 7.5})
    app.tick("Include Income & Credits")
    rows = eventually(app.export, lambda r: len(r) == len(TWO_MONTHS))
    assert {(r["Merchant"], r["Category"]) for r in rows if float(r["Amount (SGD)"]) > 0} == {
        ("EMPLOYER", "Income"), ("PAYNOW TO ALEX", "Income")}


@pytest.mark.parametrize("zone", ["Pacific/Honolulu", "Pacific/Kiritimati"])
def test_dates_do_not_shift_in_other_time_zones(browser, app_url, db, zone):
    build_database(db, "31/12/2024,LAST SHOP,1.00,,POS", "01/01/2025,FIRST SHOP,2.00,,POS")
    context = browser.new_context(timezone_id=zone, locale="en-US", viewport={"width": 1400, "height": 1000})
    try:
        app = Dashboard(context.new_page(), app_url).open()
        app.open_log()
        assert {r["Merchant"]: r["Date"] for r in app.table("Description")} == {
            "FIRST SHOP": "2025-01-01", "LAST SHOP": "2024-12-31"}
        assert app.options_chosen("Month(s)") == ["2024-12", "2025-01"]
        assert app.chart("Daily") == {"Shopping": {31: 1, 1: 2}}
        assert [str(k)[:10] for t in app.chart("Running").values() for k in t] == ["2024-12-31", "2025-01-01"]
    finally:
        context.close()


def test_the_page_works_on_a_phone(page, app_url, db):
    build_database(db, *TWO_MONTHS)
    page.set_viewport_size({"width": 390, "height": 844})
    app = Dashboard(page, app_url).open()
    assert app.crashed() == []
    assert page.evaluate("document.documentElement.scrollWidth") <= 390, "no sideways scrolling"
    for chart in page.get_by_test_id("stPlotlyChart").all():
        box = chart.bounding_box()
        assert 200 < box["width"] <= 390
    assert app.money("Total Spent") == 542.5
    # With the sidebar closed, nothing covers the figures.
    page.get_by_test_id("stSidebarCollapseButton").get_by_role("button").click()
    eventually(lambda: page.get_by_test_id("stMain").get_by_test_id("stMetric").first.evaluate("""m => {
        m.scrollIntoView({block: 'center'});
        const b = m.getBoundingClientRect();
        return m.contains(document.elementFromPoint(b.x + 20, b.y + b.height / 2));
    }"""), bool)


def test_an_empty_database_explains_itself(page, app_url, db):
    build_database(db, *TWO_MONTHS)
    execute(db, "DELETE FROM Transactions")
    page.goto(app_url)
    app = Dashboard(page, app_url)
    assert "no transactions" in app.wait_message("Error", ".")
    assert app.crashed() == []


# --- the transaction log ----------------------------------------------------

def test_search_ignores_case_and_takes_the_text_as_typed(sample):
    sample.open_log()
    assert sample.rows_shown() == 11
    for text, merchants in [
        ("spotify", ["SPOTIFY P1D2E3F4"]),
        ("grab.*", []),
        ("YouTube Premium", ["YOUTUBE PREMIUM"]),       # only in the merchant's name
        ("[(", []),
        ("jurong", ["FAIRPRICE"]),                      # only in the bank's description
        (".", ["NETFLIX.COM"]),                         # a full stop, not "any character"
        ("' OR 1=1 --", []),
        ("grab*", ["GRAB"]),
    ]:
        sample.search(text)
        eventually(lambda: [r["Merchant"] for r in sample.export()], lambda found: found == merchants)
        assert sample.rows_shown() == len(merchants), text
        assert sample.crashed() == [], text
    sample.search("")
    eventually(sample.rows_shown, lambda n: n == 11)


def test_the_export_holds_exactly_what_the_log_shows(app):
    app.open_log()
    rows = app.export()
    assert [(r["Date"], float(r["Amount (SGD)"]), r["Code"], r["Merchant"], r["Category"]) for r in rows[:4]] == [
        ("2025-04-05", -7.5, "", "ZZTOP PARTS", "Uncategorised"),
        ("2025-04-03", -100.0, "AWL", "ATM CASH WITHDRAWAL", "Cash Withdrawals"),
        ("2025-04-02", -60.0, "POS", "FAIRPRICE", "Food & Drink"),
        ("2025-03-20", -300.0, "ICT", "PAYNOW TO ALEX", "PayNow & FAST"),
    ]
    assert rows[0]["Description"] == "ZZTOP PARTS"
    assert len(rows) == app.rows_shown() == 7


def test_changing_a_category_is_saved_and_shown_everywhere(app, browser, db):
    app.open_log()
    app.change_category("FAIRPRICE", "Shopping")
    app.save_categories()
    app.wait_message("Success", f"categor.*({SAVED})")
    expected = {"Shopping": 115, "Subscriptions": 20, "Uncategorised": 7.5}
    eventually(app.spend_by_category, lambda c: c == expected)
    by_merchant = {r["Merchant"]: r["Category"] for r in app.export()}
    assert by_merchant["FAIRPRICE"] == "Shopping"
    assert by_merchant["NETFLIX.COM"] == "Subscriptions", "other merchants keep theirs"
    assert "Shopping" in app.options_chosen("Categories") and "Food & Drink" not in app.options_chosen("Categories")

    context = browser.new_context()             # another device
    try:
        assert Dashboard(context.new_page(), app.url).open().spend_by_category() == expected
    finally:
        context.close()


def test_a_category_change_that_fails_is_not_reported_as_saved(app, db):
    app.open_log()
    execute(db, "CREATE TRIGGER broken BEFORE UPDATE ON Merchants BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    app.change_category("NETFLIX.COM", "Entertainment")
    app.save_categories()
    failure_shown(app)
    assert told_saved(app) == []
    assert query(db, "SELECT c.name FROM Merchants m JOIN Categories c USING (category_id) "
                     "WHERE m.name = 'NETFLIX.COM'") == [("Subscriptions",)]


# --- uploading a statement --------------------------------------------------

MAY = statement(
    "05/05/2025,KOPITIAM,4.50,,POS",
    "05/05/2025,KOPITIAM,4.50,,POS",
    "someday,BAD DATE,1.00,,POS",
    "06/05/2025,BAD AMOUNT,abc,,POS",
    '07/05/2025,BONUS PAY,,"1,234.50",IBG',
)


def test_uploading_a_statement_adds_it_and_says_what_happened(app):
    app.upload("may.csv", MAY)
    assert numbers(app.wait_message("Success", "process|added|import"))[:2] == [3, 0]
    assert re.search(r"\b4\b\D+\b5\b", app.wait_message("Warning", "read on")), "the lines left out are named"
    assert app.total_transactions() == len(TWO_MONTHS) + 3
    assert app.options_chosen("Month(s)") == ["2025-03", "2025-04", "2025-05"]
    eventually(app.spend_by_category, lambda c: c["Food & Drink"] == 124)
    assert (app.money("Total Spent"), app.money("Total Income")) == (551.5, 3259.5)

    # The same file again, and then a refresh, add nothing.
    app.page.get_by_role("button", name="Process New Transactions").click()
    assert numbers(eventually(lambda: app.messages("Success"), lambda m: m and numbers(m[0])[0] == 0)[0])[:2] == [0, 3]
    assert app.total_transactions() == len(TWO_MONTHS) + 3
    app.open()
    assert app.total_transactions() == len(TWO_MONTHS) + 3
    assert app.money("Total Spent") == 551.5


def test_a_double_click_does_not_import_twice(app, db):
    app.choose_file("may.csv", MAY)
    app.page.get_by_role("button", name="Process New Transactions").dblclick()
    app.wait_message("Success", "process|added|import")
    app.settle()
    assert app.crashed() == []
    assert query(db, "SELECT COUNT(*), SUM(description = 'KOPITIAM') FROM Transactions") == [(len(TWO_MONTHS) + 3, 2)]


def test_files_that_are_not_statements_are_refused_and_change_nothing(app, db):
    before = query(db, "SELECT * FROM Transactions ORDER BY 1")
    for name, content, reason in [
        ("empty.csv", b"", "."),
        ("picture.csv", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe", "."),
        ("shopping list.csv", "item,count\neggs,12\n", "unsupported|statement"),
        ("heading only.csv", statement(), "no transactions"),
        ("unreadable.csv", statement("x,A,1.00,,POS"), "line 2"),
    ]:
        app.upload(name, content)
        shown = eventually(lambda: app.messages("Error"), lambda m: any(re.search(reason, t, re.I) for t in m))
        assert "Traceback" not in " ".join(shown), name
        assert app.crashed() == [] and app.messages("Success") == [], name
    assert query(db, "SELECT * FROM Transactions ORDER BY 1") == before
    assert app.money("Total Spent") == 542.5, "the page still works"


def test_an_upload_that_fails_halfway_stores_nothing_and_can_be_repeated(app, db):
    execute(db, "CREATE TRIGGER broken BEFORE INSERT ON Transactions WHEN NEW.description = 'BONUS PAY' "
                "BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    app.upload("may.csv", MAY)
    failure_shown(app)
    assert app.messages("Success") == []
    assert query(db, "SELECT COUNT(*) FROM Transactions") == [(len(TWO_MONTHS),)]
    assert query(db, "SELECT * FROM Merchants WHERE name = 'KOPITIAM'") == []
    execute(db, "DROP TRIGGER broken")
    app.page.get_by_role("button", name="Process New Transactions").click()
    assert numbers(app.wait_message("Success", "process|added|import"))[:2] == [3, 0]


def test_unusual_text_is_shown_as_plain_text(app):
    shop = "<img src=x onerror=alert(1)> O'NEIL CAFÉ 🍰"
    app.upload("may.csv", statement(
        f"05/05/2025,{shop},900.00,,POS",
        "06/05/2025,X'); DROP TABLE Transactions;--,800.00,,POS",
    ))
    app.wait_message("Success", "process|added|import")
    eventually(app.spend_by_category, lambda c: c.get("Food & Drink") == 1015 or c.get("Shopping"))
    app.open_log()
    app.search("o'neil café 🍰")
    eventually(app.rows_shown, lambda n: n == 1)
    assert app.export()[0]["Description"] == shop.upper()
    app.search("drop table")
    eventually(app.rows_shown, lambda n: n == 1)
    assert app.dialogs == [], "nothing in the file ran as code"
    assert app.page.locator("img[src=x], img[src=X]").count() == 0
    assert app.crashed() == [] and app.total_transactions() == len(TWO_MONTHS) + 2


def test_a_long_statement_is_shown_and_exported_in_full(app):
    app.upload("year.csv", statement(*(f"{1 + i % 28:02d}/{1 + i % 12:02d}/2024,STALL {i},{1 + i}.00,,POS"
                                       for i in range(800))))
    assert numbers(app.wait_message("Success", "process|added|import"))[:2] == [800, 0]
    app.open_log()
    eventually(app.rows_shown, lambda n: n == 807)
    rows = app.export()
    assert len(rows) == 807 and len({r["Merchant"] for r in rows if "STALL" in r["Merchant"]}) == 800
    dates = [r["Date"] for r in rows]
    assert dates == sorted(dates, reverse=True)
    biggest = {k for t in app.chart("Top Merchants").values() for k in t}
    assert biggest == {f"STALL {i}" for i in range(788, 800)}, "the largest of all, not of the first few"


# --- budgets ----------------------------------------------------------------

def test_a_budget_is_saved_and_compared_for_the_months_shown(app, browser):
    assert app.budgets() == {"Food & Drink": 0, "Subscriptions": 0, "Uncategorised": 0}
    app.set_budget("Food & Drink", "100")
    app.save_budgets()
    app.wait_message("Success", f"budget.*({SAVED})")
    eventually(lambda: app.chart("Budget vs Actual")["Budget Limit"]["Food & Drink"], lambda v: v == 200)
    app.set_budget("Subscriptions", "12.50")
    app.save_budgets()
    eventually(lambda: app.chart("Budget vs Actual")["Budget Limit"]["Subscriptions"], lambda v: v == 25)

    app.open()                                  # after a refresh
    saved = {"Food & Drink": 100, "Subscriptions": 12.5, "Uncategorised": 0}
    assert app.budgets() == saved
    app.deselect("Month(s)", "2025-03")         # one month: once the limit
    chart = eventually(lambda: app.chart("Budget vs Actual"), lambda c: c["Budget Limit"]["Food & Drink"] == 100)
    assert chart["Actual Spend"]["Food & Drink"] == 60

    context = browser.new_context(viewport={"width": 1400, "height": 1000})     # another device
    try:
        assert Dashboard(context.new_page(), app.url).open().budgets() == saved
    finally:
        context.close()


def test_removing_one_budget_keeps_the_others(app, db):
    save_budgets(str(db), pd.DataFrame({"category": ["Food & Drink", "Subscriptions"], "monthly_limit": [100.0, 30.0]}))
    app.open()
    app.delete_budget("Food & Drink")
    app.save_budgets()
    app.wait_message("Success", f"budget.*({SAVED})")
    app.open()
    assert app.budgets() == {"Food & Drink": 0, "Subscriptions": 30, "Uncategorised": 0}
    assert app.chart("Budget vs Actual")["Budget Limit"]["Food & Drink"] == 0, "the removed limit no longer counts"


def test_a_budget_cannot_be_negative(app):
    app.set_budget("Subscriptions", "-5")
    assert app.budgets()["Subscriptions"] >= 0


def test_saving_budgets_does_not_undo_what_someone_else_saved(app, browser, db):
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    try:
        other = Dashboard(context.new_page(), app.url).open()       # opened before the first save
        app.set_budget("Food & Drink", "500")
        app.save_budgets()
        app.wait_message("Success", f"budget.*({SAVED})")
        other.save_budgets()
        other.wait_message("Success", f"budget.*({SAVED})")
        assert dict(query(db, "SELECT category, monthly_limit FROM Budgets"))["Food & Drink"] == 500
    finally:
        context.close()


def test_a_budget_that_could_not_be_saved_is_not_reported_as_saved(app, db):
    app.set_budget("Food & Drink", "100")
    app.save_budgets()
    app.wait_message("Success", f"budget.*({SAVED})")
    app.set_budget("Food & Drink", "999")
    busy = sqlite3.connect(db, isolation_level=None)
    busy.execute("BEGIN IMMEDIATE")             # another program is writing to the database
    try:
        app.page.get_by_role("button", name="Save Budget Limits").click()
        failure_shown(app)
        assert told_saved(app) == []
    finally:
        busy.execute("ROLLBACK")
        busy.close()
    assert dict(query(db, "SELECT category, monthly_limit FROM Budgets"))["Food & Drink"] == 100


def test_a_database_from_an_older_version_opens_and_saves(page, app_url, db):
    build_database(db, *TWO_MONTHS)
    execute(db, "DROP TABLE Budgets")
    app = Dashboard(page, app_url).open()
    assert app.crashed() == [] and app.money("Total Spent") == 542.5
    app.set_budget("Subscriptions", "30")
    app.save_budgets()
    app.wait_message("Success", f"budget.*({SAVED})")
    assert dict(query(db, "SELECT category, monthly_limit FROM Budgets"))["Subscriptions"] == 30
