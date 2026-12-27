"""What the running dashboard saves: uploads, categories and budgets."""

import csv
import io

import pytest
from playwright.sync_api import expect

from helpers import categories_of, connect, create_ledger, query, statement, stored
from ui import CATEGORY, MERCHANT, SLOW, Dashboard, eventually

SAMPLE_TOTALS = {"Total Spent": "SGD 548.45", "Total Income": "SGD 3,501.20", "Net Flow": "SGD 2,952.75"}
FEBRUARY = statement(
    ("05/02/2025", "GRAB* GPC-111111111111 SI SGP 05FEB 5264-7110-0000-0000", "1,234.50", "", ""),
    ("06/02/2025", "KOPITIAM", "4.00", "", "POS"),
    ("06/02/2025", "KOPITIAM", "4.00", "", "POS"),
    ("07/02/2025", "SALARY CREDIT FEB 2025", "", "3,600.00", "IBG"),
)
WITH_FEBRUARY = {"Total Spent": "SGD 1,790.95", "Total Income": "SGD 7,101.20", "Net Flow": "SGD 5,310.25"}


@pytest.fixture
def db(tmp_path):
    """The database file that the running dashboard uses."""
    return tmp_path / "finance.db"


@pytest.fixture
def sample(page, app_url):
    """The dashboard, open on the sample statement."""
    return Dashboard(page, app_url).open()


@pytest.fixture
def dashboard(page, app_url, db):
    """The dashboard, open on the two-month ledger from helpers.py."""
    create_ledger(db)
    return Dashboard(page, app_url).open()


@pytest.fixture
def second_person(browser, app_url):
    """The same dashboard, in a browser that shares nothing with the first."""
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    yield Dashboard(context.new_page(), app_url)
    context.close()


# Uploading a statement ----------------------------------------------------------------------

def test_uploading_a_statement(sample, second_person, db):
    app = sample
    app.upload_ok(FEBRUARY, added=4)
    app.assert_no_crash()
    assert app.totals() == WITH_FEBRUARY
    assert app.options_chosen("Month(s)") == ["2025-01", "2025-02"]
    assert app.bars("category_chart")["Transport"] == 1267.2
    assert not any("left out" in a for a in app.alerts())

    # The same file again adds nothing, and says so.
    app.upload_ok(FEBRUARY, added=0, skipped=4)
    assert app.totals() == WITH_FEBRUARY

    # It is stored: after a refresh, and for everyone.
    app.open()
    assert app.totals() == WITH_FEBRUARY
    assert second_person.open().totals() == WITH_FEBRUARY
    assert len(stored(db)) == 17


def test_the_user_is_told_which_lines_were_left_out(sample, db):
    app = sample
    app.upload_ok(statement(
        ("01/02/2025", "GOOD", "1.00", "", "POS"),
        ("31/02/2025", "BAD DATE", "2.00", "", "POS"),
        ("02/02/2025", "GOOD TOO", "4.00", "", "POS"),
        ("03/02/2025", "BAD AMOUNT", "8.0.0", "", "POS"),
        ("04/02/2025", "NO AMOUNT", "", "", "POS"),
    ), added=2)
    warning = " ".join(a for a in app.alerts() if "left out" in a)
    assert "2 row(s) left out" in warning
    assert "lines 3 and 5" in warning
    assert [d for _, _, d in stored(db)[-2:]] == ["GOOD", "GOOD TOO"]
    app.assert_no_crash()


def test_files_that_are_not_statements_are_rejected(sample, db):
    app = sample
    heading = statement()
    for name, content, reason in [
        ("other.csv", b"name,age\nann,30\n", "Unsupported CSV format"),
        ("empty.csv", b"", "Error parsing the CSV file"),
        ("heading.csv", heading, "no transactions"),
        ("zero.csv", heading + b"01/02/2025,CARD CHECK,0.00,,POS\n", "no transactions"),
        ("unreadable.csv", heading + b"32/02/2025,SHOP,1.00,,POS\n", "line 2"),
        ("picture.csv", b"\x89PNG\r\n\x1a\n\x00\xff\xfe", "Error parsing the CSV file"),
    ]:
        app.upload(content, name)
        expect(app.page.get_by_text(reason), name).to_be_visible(timeout=SLOW)
        app.settle()
        app.assert_no_crash()
        assert not any("successfully" in a for a in app.alerts()), name
        assert app.totals() == SAMPLE_TOTALS, name
    assert len(stored(db)) == 13
    # A good file still works afterwards.
    app.upload_ok(FEBRUARY, added=4)
    # Other kinds of file cannot even be chosen.
    app.open()
    app.choose_file(b"%PDF-1.4", name="statement.pdf", mime="application/pdf")
    expect(app.page.get_by_text("not allowed")).to_be_visible(timeout=SLOW)
    expect(app.process_button()).to_have_count(0)


def test_an_import_that_fails_halfway_stores_nothing(sample, db):
    app = sample
    merchants = categories_of(db)
    conn = connect(db)
    conn.execute(
        "CREATE TRIGGER fail BEFORE INSERT ON Transactions WHEN NEW.amount > 3000 "
        "BEGIN SELECT RAISE(ABORT, 'the disk is full'); END"
    )
    conn.commit()
    app.upload(FEBRUARY)   # the last row fails
    expect(app.page.get_by_text("the disk is full")).to_be_visible(timeout=SLOW)
    app.settle()
    app.assert_no_crash()
    assert not any("successfully" in a for a in app.alerts())
    assert len(stored(db)) == 13
    assert categories_of(db) == merchants
    # Once the cause is gone, the same file is imported in full, and a double-click imports it once.
    conn.execute("DROP TRIGGER fail")
    conn.commit()
    conn.close()
    app.process_button().dblclick()
    expect(app.page.get_by_text("Processed successfully")).to_be_visible(timeout=SLOW)
    eventually(app.totals, WITH_FEBRUARY)
    app.settle()
    assert app.totals() == WITH_FEBRUARY
    assert len(stored(db)) == 17


def test_unusual_text_is_shown_as_written_and_never_run(sample, db):
    app = sample
    names = ["<IMG SRC=X ONERROR=ALERT(1)>", "<SCRIPT>ALERT(2)</SCRIPT>", "O'BRIEN'S CAFÉ 🍜", "'); DROP TABLE X;--"]
    app.upload_ok(statement(
        *[(f"{day:02}/02/2025", name, "5.00", "", "") for day, name in enumerate(names, 1)],
        ("05/02/2025", "VERY LONG NAME " * 40, "5.00", "", ""),
    ), added=5)
    app.open_log()
    assert set(names) <= {m for (m,) in app.log(MERCHANT)}
    app.recategorise("O'BRIEN'S CAFÉ 🍜", "Food & Drink")
    app.save_categories()
    expect(app.page.get_by_text("Categories successfully updated")).to_be_visible(timeout=SLOW)
    app.settle()
    exported = {r["Description"]: r["Category"] for r in csv.DictReader(io.StringIO(app.export()))}
    assert set(names) <= set(exported)
    assert exported["O'BRIEN'S CAFÉ 🍜"] == "Food & Drink"
    assert app.dialogs == []
    assert app.page.locator('img[src="x" i]').count() == 0
    app.assert_no_crash()


# Changing a category --------------------------------------------------------------------------

def test_changing_a_merchants_category(dashboard, second_person, db):
    app = dashboard.open_log()
    other = second_person.open()
    assert other.bars("category_chart")["Transport"] == 32.5

    app.recategorise("GRAB", "Shopping")
    assert categories_of(db)["GRAB"] == "Transport"   # not stored before it is saved
    app.save_categories()
    expect(app.page.get_by_text("Categories successfully updated")).to_be_visible(timeout=SLOW)

    # Every transaction of this merchant, and no other, has moved.
    after = {"Food & Drink": 74.5, "Shopping": 32.5, "Uncategorised": 12.25, "Subscriptions": 10}
    app.expect_bars("category_chart", after)
    eventually(lambda: [c for m, c in app.log(MERCHANT, CATEGORY) if m == "GRAB"], ["Shopping"] * 3)
    assert app.totals()["Total Spent"] == "SGD 339.25"
    app.expect_budget("Shopping", 0)   # a category with spending can be given a limit
    app.assert_no_crash()

    # It is stored: after a refresh, and for everyone.
    assert app.open().bars("category_chart") == after
    assert other.open().bars("category_chart") == after


def test_changes_reach_the_right_merchants(dashboard, db):
    before = categories_of(db)
    app = dashboard.open_log()
    # In search results the row numbers differ from those in the full log.
    app.search("spotify")
    eventually(lambda: app.log(MERCHANT), [["SPOTIFY"]])
    app.recategorise("SPOTIFY", "Entertainment")
    app.save_categories()
    app.expect_bars("category_chart", {
        "Food & Drink": 74.5, "Transport": 32.5, "Uncategorised": 12.25, "Entertainment": 10,
    })
    assert categories_of(db) == {**before, "SPOTIFY": "Entertainment"}

    # Several changes can be saved together.
    app.search("")
    eventually(lambda: len(app.log(MERCHANT)), 10)
    app.recategorise("ZZYZX TRADING", "Education")
    app.recategorise("FAIRPRICE", "Shopping")
    expect(app.page.get_by_text("re-categorised 2 transaction")).to_be_visible(timeout=SLOW)
    app.save_categories()
    app.expect_bars("category_chart", {"Shopping": 74.5, "Transport": 32.5, "Education": 12.25, "Entertainment": 10})
    expect(app.page.get_by_text("Categories successfully updated")).to_be_visible(timeout=SLOW)
    expect(app.page.get_by_text("All transactions are categorised")).to_be_visible(timeout=SLOW)
    assert categories_of(db) == {
        **before, "SPOTIFY": "Entertainment", "ZZYZX TRADING": "Education", "FAIRPRICE": "Shopping",
    }


def test_a_category_that_could_not_be_saved_is_not_reported_as_saved(dashboard, db):
    app = dashboard.open_log()
    conn = connect(db)
    conn.execute("CREATE TRIGGER fail BEFORE UPDATE ON Merchants BEGIN SELECT RAISE(ABORT, 'the disk is full'); END")
    conn.commit()
    conn.close()
    app.recategorise("GRAB", "Shopping")
    app.save_categories()
    expect(app.page.get_by_text("the disk is full").first).to_be_visible(timeout=SLOW)
    assert "successfully" not in app.text()
    assert categories_of(db)["GRAB"] == "Transport"


# Budgets --------------------------------------------------------------------------------------------

def test_setting_a_budget(dashboard, second_person, db):
    app = dashboard
    assert app.budgets() == {"Uncategorised": 0, "Transport": 0, "Food & Drink": 0, "Subscriptions": 0}
    app.type_budget("Transport", "40.50")
    app.save_budgets()
    expect(app.page.get_by_text("Budgets successfully updated")).to_be_visible(timeout=SLOW)
    app.assert_no_crash()
    # Two months are shown, so the chart compares with twice the monthly limit.
    limits = {"Uncategorised": 0, "Transport": 81, "Food & Drink": 0, "Subscriptions": 0}
    eventually(lambda: app.chart("budget_chart")["Budget Limit"], limits)
    assert app.chart("budget_chart")["Actual Spend"]["Transport"] == 32.5
    assert "2 months" in app.chart_title("budget_chart")

    # A second limit does not disturb the first.
    app.type_budget("Food & Drink", "100")
    app.save_budgets()
    eventually(lambda: app.chart("budget_chart")["Budget Limit"], {**limits, "Food & Drink": 200})

    # With one month shown, the limit counts once.
    app.remove_option("2025-02")
    eventually(lambda: app.chart("budget_chart")["Budget Limit"],
               {"Transport": 40.5, "Food & Drink": 100, "Subscriptions": 0})
    assert "months" not in app.chart_title("budget_chart")

    # They are stored: after a refresh, and for everyone.
    expected = {"Uncategorised": 0, "Transport": 40.5, "Food & Drink": 100, "Subscriptions": 0}
    assert app.open().budgets() == expected
    assert second_person.open().budgets() == expected
    assert len(query(db, "SELECT * FROM Budgets")) == 4


def test_an_older_database_gets_budgets_that_cannot_be_negative(page, app_url, db):
    create_ledger(db)
    conn = connect(db)
    conn.execute("DROP TABLE Budgets")   # databases from before budgets do not have this table
    conn.commit()
    conn.close()
    app = Dashboard(page, app_url).open()
    app.assert_no_crash()
    app.expect_budget("Transport", 0)
    app.type_budget("Transport", "-50")
    app.save_budgets()
    expect(page.get_by_text("Budgets successfully updated")).to_be_visible(timeout=SLOW)
    assert min(app.budgets().values()) >= 0
    assert query(db, "SELECT COUNT(*), MIN(monthly_limit) >= 0 FROM Budgets") == [(4, 1)]


def test_a_budget_outlives_its_category_and_new_uploads(dashboard, db):
    app = dashboard
    app.type_budget("Transport", "40")
    app.save_budgets()
    expect(app.page.get_by_text("Budgets successfully updated")).to_be_visible(timeout=SLOW)
    app.upload_ok(FEBRUARY, added=4)
    app.expect_budget("Transport", 40)
    # Nothing is left in Transport, but the limit that was set for it stays.
    app.open_log()
    app.recategorise("GRAB", "Shopping")
    app.save_categories()
    expect(app.page.get_by_text("Categories successfully updated")).to_be_visible(timeout=SLOW)
    app.settle()
    app.expect_budget("Shopping", 0)
    app.expect_budget("Transport", 40)


def test_a_budget_that_could_not_be_saved_is_not_reported_as_saved(dashboard, db):
    app = dashboard
    app.type_budget("Transport", "40")
    blocker = connect(db)
    blocker.isolation_level = None
    blocker.execute("BEGIN IMMEDIATE")   # another program is writing, so the save has to give up
    app.save_budgets()
    expect(app.page.get_by_text("database is locked").first).to_be_visible(timeout=SLOW)
    assert "successfully" not in app.text()
    blocker.execute("ROLLBACK")
    blocker.close()
    assert query(db, "SELECT COUNT(*) FROM Budgets") == [(0,)]
    assert len(stored(db)) == 12


def test_a_page_opened_earlier_does_not_undo_someone_elses_budget(dashboard, second_person, db):
    app, other = dashboard, second_person.open()
    app.type_budget("Transport", "40")
    app.save_budgets()
    expect(app.page.get_by_text("Budgets successfully updated")).to_be_visible(timeout=SLOW)
    other.save_budgets()   # this page still showed no limits
    expect(other.page.get_by_text("Budgets successfully updated")).to_be_visible(timeout=SLOW)
    other.settle()
    other.expect_budget("Transport", 40)
    app.open().expect_budget("Transport", 40)
