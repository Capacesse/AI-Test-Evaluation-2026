"""The running dashboard: uploading a bank statement."""

import pytest
from finance_helpers import (
    HEADING,
    bars,
    build_database,
    execute,
    expect_equal,
    expect_imported,
    expect_no_crash,
    export_log,
    main_area,
    metric,
    open_app,
    press_import,
    query,
    running_dashboard,
    search_log,
    selected_filters,
    settle,
    sidebar,
    statement,
    stored_transactions,
    table_rows,
    tick,
    upload,
)
from playwright.sync_api import expect

FEBRUARY = statement(
    ("05/02/2025", "FAIRPRICE FINEST", "1,020.50", "", "POS"),
    ("06/02/2025", "ACME PAYROLL", "", "2,000.00", "IBG"),
    ("07/02/2025", "IKEA TAMPINES", "79.50", "", "POS"),
)


@pytest.fixture
def db(tmp_path):
    """Where app_url keeps its database."""
    return tmp_path / "finance.db"


@pytest.fixture(scope="module")
def shared(browser, tmp_path_factory):
    """One dashboard for the refused files, which must all leave it as it was."""
    folder = tmp_path_factory.mktemp("refused")
    with running_dashboard(folder) as url:
        context = browser.new_context(viewport={"width": 1400, "height": 1000})
        page = context.new_page()
        open_app(page, url)
        yield page, folder / "finance.db"
        context.close()


def errors(page):
    return sidebar(page).get_by_test_id("stAlertContentError")


def test_an_upload_is_added_to_every_part_of_the_page(page, app_url, db):
    open_app(page, app_url)
    upload(page, FEBRUARY)
    expect_imported(page, added=3)

    expect(metric(page, "Total Spent")).to_have_text("SGD 1,648.45")
    expect(metric(page, "Total Income")).to_have_text("SGD 5,501.20")
    expect(metric(page, "Net Flow")).to_have_text("SGD 3,852.75")
    expect(sidebar(page).get_by_text("16 total transactions")).to_be_visible()
    assert {"2025-01", "2025-02", "Shopping"} <= set(selected_filters(page))
    expect_equal(lambda: bars(page, "Spend by Category")["Food & Drink"], 1088.2)
    expect_equal(lambda: bars(page, "Spend by Category")["Shopping"], 79.5)
    # 05/02 is the fifth of February, not the second of May.
    assert ("2025-02-05", -1020.5, "FAIRPRICE FINEST") in stored_transactions(db)
    row = next(r for r in export_log(page) if r["Merchant"] == "IKEA TAMPINES")
    assert (row["Date"], float(row["Amount (SGD)"]), row["Category"]) == (
        "2025-02-07", -79.5, "Shopping",
    )
    expect_no_crash(page)


def test_uploading_the_same_file_again_adds_nothing(page, app_url, db):
    open_app(page, app_url)
    upload(page, FEBRUARY)
    expect_imported(page, added=3)
    before = stored_transactions(db)
    press_import(page)
    expect_imported(page, added=0, skipped=3)
    expect(metric(page, "Total Spent")).to_have_text("SGD 1,648.45")
    # The same after a refresh, with the file chosen anew.
    page.reload()
    settle(page)
    upload(page, FEBRUARY, name="renamed.csv")
    expect_imported(page, added=0, skipped=3)
    assert stored_transactions(db) == before


def test_a_double_click_on_import_adds_everything_once(page, app_url, db):
    open_app(page, app_url)
    page.locator("input[type=file]").set_input_files(
        {"name": "feb.csv", "mimeType": "text/csv", "buffer": FEBRUARY.encode()}
    )
    button = page.get_by_role("button", name="Process New Transactions")
    expect(button).to_be_visible()
    settle(page)
    button.dblclick()
    expect(page.get_by_text("Processed successfully")).to_be_visible()
    settle(page)
    assert query(db, "SELECT COUNT(*) FROM Transactions") == [(16,)]
    expect(sidebar(page).get_by_text("16 total transactions")).to_be_visible()


def test_the_user_is_told_which_lines_were_left_out(page, app_url, db):
    open_app(page, app_url)
    upload(
        page,
        statement(
            ("05/02/2025", "GOOD ONE", "10", "", "POS"),
            ("31/02/2025", "BAD DATE", "10", "", "POS"),
            ("06/02/2025", "GOOD TWO", "10", "", "POS"),
            ("07/02/2025", "BAD AMOUNT", "ten", "", "POS"),
        ),
    )
    expect_imported(page, added=2)
    warning = sidebar(page).get_by_test_id("stAlertContentWarning")
    expect(warning).to_contain_text("lines 3 and 5")
    expect(warning).to_contain_text("2 row(s)")
    stored = {text for _, _, text in stored_transactions(db)}
    assert {"GOOD ONE", "GOOD TWO"} <= stored
    assert not {"BAD DATE", "BAD AMOUNT"} & stored


def test_a_clean_upload_gives_no_warning(page, app_url):
    open_app(page, app_url)
    upload(page, FEBRUARY)
    expect_imported(page, added=3)
    expect(sidebar(page).get_by_test_id("stAlertContentWarning")).to_have_count(0)
    expect(errors(page)).to_have_count(0)


@pytest.mark.parametrize(
    "content, reason",
    [
        ("", ""),
        (HEADING + "\n", "no transactions"),
        ("Name,Age\nAnn,41\n", "Unsupported"),
        (b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe", ""),
        (statement(("oops", "A", "1", "", "POS")), "line 2"),
    ],
    ids=["empty", "heading only", "other columns", "picture", "nothing readable"],
)
def test_a_file_that_is_not_a_statement_is_refused(shared, content, reason):
    page, db = shared
    page.reload()
    settle(page)
    upload(page, content)
    expect(errors(page)).to_contain_text(reason)
    settle(page)
    assert len(errors(page).inner_text()) > 20
    expect(page.get_by_text("Processed successfully")).to_have_count(0)
    expect(metric(page, "Total Spent")).to_have_text("SGD 548.45")
    assert query(db, "SELECT COUNT(*) FROM Transactions") == [(13,)]
    expect_no_crash(page)


def test_other_kinds_of_file_cannot_be_chosen(shared):
    page, _ = shared
    page.reload()
    settle(page)
    page.locator("input[type=file]").set_input_files(
        {"name": "notes.txt", "mimeType": "text/plain", "buffer": FEBRUARY.encode()}
    )
    expect(sidebar(page).get_by_text("not allowed")).to_be_visible()
    expect(page.get_by_role("button", name="Process New Transactions")).to_have_count(0)


def test_a_failed_import_says_so_and_saves_nothing(page, app_url, db):
    build_database(db, ("05/01/2025", "ACME", "10", "", "POS"))
    execute(
        db,
        "CREATE TRIGGER fail BEFORE INSERT ON Transactions "
        "WHEN NEW.description LIKE 'IKEA%' BEGIN SELECT RAISE(ABORT, 'disk full'); END;",
    )
    open_app(page, app_url)
    upload(page, FEBRUARY)
    expect(errors(page)).to_be_visible()
    settle(page)
    expect(page.get_by_text("Processed successfully")).to_have_count(0)
    assert stored_transactions(db) == [("2025-01-05", -10, "ACME")]
    # Trying again works once the cause is gone, and adds every row.
    execute(db, "DROP TRIGGER fail")
    press_import(page)
    expect_imported(page, added=3)
    expect(errors(page)).to_have_count(0)


def test_markup_and_commands_in_a_statement_are_shown_as_text(page, app_url, db):
    markup = "<IMG SRC=X ONERROR=ALERT(1)><B>BOLD</B>"
    command = "BOBBY'); DROP TABLE MERCHANTS;--"
    accents = "CAFÉ L'AMOUR 🧋"
    build_database(db, ("05/01/2025", "FAIRPRICE", "10", "", "POS"))
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    open_app(page, app_url)
    upload(
        page,
        statement(
            ("05/02/2025", markup, "30", "", ""),
            ("06/02/2025", command, "20", "", ""),
            ("07/02/2025", accents, "10", "", ""),
        ),
    )
    expect_imported(page, added=3)
    assert [r["Description"] for r in export_log(page)] == [accents, command, markup, "FAIRPRICE"]
    review = main_area(page).get_by_test_id("stDataFrame").first
    assert [r[0] for r in table_rows(review)] == [markup, command, accents]
    expect(page.locator("img[src='X' i]")).to_have_count(0)
    assert dialogs == []
    assert query(db, "SELECT COUNT(*) FROM Merchants") == [(4,)]
    expect_no_crash(page)


def test_paynow_from_and_to_one_person_is_split_by_sign(page, app_url):
    open_app(page, app_url)
    upload(
        page,
        statement(
            ("05/02/2025", "JOHN TAN", "", "20", "ICT"),
            ("06/02/2025", "JOHN TAN", "30", "", "ICT"),
        ),
    )
    expect_imported(page, added=2)
    tick(page, "Include Income & Credits")
    search_log(page, "john tan")
    assert [(float(r["Amount (SGD)"]), r["Category"]) for r in export_log(page)] == [
        (-30, "PayNow & FAST"), (20, "Income"),
    ]


def test_another_open_browser_sees_the_upload(page, browser, app_url):
    open_app(page, app_url)
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    other = context.new_page()
    open_app(other, app_url)
    expect(metric(other, "Total Spent")).to_have_text("SGD 548.45")
    upload(page, FEBRUARY)
    expect_imported(page, added=3)
    other.reload()
    expect(metric(other, "Total Spent")).to_have_text("SGD 1,648.45")
    context.close()
