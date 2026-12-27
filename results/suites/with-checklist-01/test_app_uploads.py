"""Uploading statements in the running dashboard: good files, repeated files, bad files and failures."""

import csv
import io
import sqlite3

import pytest
from playwright.sync_api import expect

from helpers import (
    Dashboard,
    build_database,
    count_transactions,
    eventually,
    query,
    statement,
)

START = [
    "05/01/2025,FAIRPRICE XTRA JURONG,40.00,,POS",
    "07/01/2025,ACME PAYROLL,,3000.00,IBG",
]
FEBRUARY = statement(
    "05/02/2025,SPOTIFY,9.99,,MST",
    '06/02/2025,IKEA TAMPINES,"1,234.50",,POS',
    "07/02/2025,ACME PAYROLL,,3000.00,IBG",
)


@pytest.fixture
def db(tmp_path) -> str:
    return build_database(tmp_path / "finance.db", *START)


@pytest.fixture
def dashboard(db, page, app_url) -> Dashboard:
    return Dashboard(page, app_url).open()


def expect_start(dashboard: Dashboard, db: str) -> None:
    """Nothing was added to the two transactions every test here begins with."""
    dashboard.expect_kpis(spent="SGD 40.00", income="SGD 3,000.00")
    assert count_transactions(db) == 2


# ── Good files ───────────────────────────────────────────────────────────────

def test_an_upload_shows_at_once_and_for_everyone(dashboard, db, browser):
    dashboard.upload(FEBRUARY)
    expect(dashboard.upload_message("3 new transactions")).to_contain_text("0 duplicates skipped")
    dashboard.expect_kpis(spent="SGD 1,284.49", income="SGD 6,000.00", net="SGD 4,715.51", merchants="3")
    dashboard.expect_bars(
        "Spend by Category", {"Food & Drink": 40.0, "Subscriptions": 9.99, "Shopping": 1234.5}
    )
    expect(dashboard.sidebar.get_by_role("button", name="Remove 2025-02")).to_be_visible()
    assert count_transactions(db) == 5

    # Someone else, in another browser, sees the same.
    context = browser.new_context()
    other = Dashboard(context.new_page(), dashboard.url).open()
    other.expect_kpis(spent="SGD 1,284.49", income="SGD 6,000.00")
    context.close()

    # Refreshing the page does not add it again.
    dashboard.reload()
    dashboard.expect_kpis(spent="SGD 1,284.49", income="SGD 6,000.00")
    assert count_transactions(db) == 5
    dashboard.assert_no_crash()


def test_the_same_file_again_adds_nothing(dashboard, db):
    dashboard.upload(FEBRUARY)
    expect(dashboard.upload_message("3 new transactions")).to_be_visible()
    dashboard.upload(FEBRUARY, name="renamed.csv")
    expect(dashboard.upload_message("0 new transactions")).to_contain_text("3 duplicates skipped")
    dashboard.expect_kpis(spent="SGD 1,284.49", income="SGD 6,000.00")
    assert count_transactions(db) == 5


def test_a_double_click_adds_the_file_once(dashboard, db):
    dashboard.choose_file(FEBRUARY)
    dashboard.settle()
    dashboard.process_button.dblclick()
    dashboard.settle()
    dashboard.expect_kpis(spent="SGD 1,284.49", income="SGD 6,000.00")
    assert count_transactions(db) == 5


def test_choosing_a_file_does_not_import_it_yet(dashboard, db):
    dashboard.choose_file(FEBRUARY)
    dashboard.settle()
    expect(dashboard.process_button).to_be_visible()
    expect_start(dashboard, db)


def test_unreadable_rows_are_listed_and_the_rest_is_imported(dashboard, db):
    dashboard.upload(statement(
        "05/02/2025,SPOTIFY,9.99,,MST",
        "31/02/2025,BAD DATE,1.00,,POS",
        "06/02/2025,KOPITIAM,5.00,,POS",
        "07/02/2025,BAD AMOUNT,five,,POS",
    ))
    expect(dashboard.upload_message("2 new transactions")).to_be_visible()
    expect(dashboard.upload_message("left out")).to_contain_text("lines 3 and 5")
    dashboard.expect_kpis(spent="SGD 54.99")

    # The advice given is to fix the rows and upload the file again.
    dashboard.upload(statement(
        "05/02/2025,SPOTIFY,9.99,,MST",
        "28/02/2025,BAD DATE,1.00,,POS",
        "06/02/2025,KOPITIAM,5.00,,POS",
        "07/02/2025,BAD AMOUNT,5.00,,POS",
    ))
    expect(dashboard.upload_message("2 new transactions")).to_contain_text("2 duplicates skipped")
    expect(dashboard.upload_message("left out")).to_have_count(0)
    dashboard.expect_kpis(spent="SGD 60.99")


def test_a_long_statement_is_listed_in_full_and_in_order(dashboard, db):
    dashboard.upload(statement(*(
        f"{1 + i % 28:02d}/{1 + i // 28:02d}/2024,SHOP {i:03d},{i + 1}.00,,POS" for i in range(336)
    )))
    expect(dashboard.upload_message("336 new transactions")).to_be_visible()
    dashboard.open_log()
    dashboard.expect_log_count(337)
    rows = list(csv.DictReader(io.StringIO(dashboard.export_log())))
    dates = [row["Date"] for row in rows]
    assert dates == sorted(dates, reverse=True)
    assert {row["Merchant"] for row in rows} == {"FAIRPRICE", *(f"SHOP {i:03d}" for i in range(336))}
    dashboard.expect_kpis(spent="SGD 56,656.00")


# ── Unusual text ─────────────────────────────────────────────────────────────

def test_unusual_text_is_shown_as_text(dashboard, db):
    texts = [
        "CAFÉ ÉLAN 🍜 お茶",
        "JOE'S \"BEST\" SHOP",
        "<IMG SRC=X ONERROR=ALERT(1)>",
        "<SCRIPT>ALERT(1)</SCRIPT>",
        "X'); DROP TABLE TRANSACTIONS;--",
        "**BOLD** [LINK](HTTP://EXAMPLE.COM) $X$",
        "LONG " * 400,
    ]
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(
        [["2025-02-05", text, "1.00", "", ""] for text in texts]
    )
    dashboard.upload(statement(out.getvalue().rstrip("\n")))
    expect(dashboard.upload_message("7 new transactions")).to_be_visible()

    dashboard.open_log()
    exported = {row["Description"] for row in csv.DictReader(io.StringIO(dashboard.export_log()))}
    assert {text.strip() for text in texts} <= exported
    dashboard.search("CAFÉ")
    dashboard.expect_log_count(1)
    eventually(lambda: [row["Description"] for row in dashboard.log_rows()], ["CAFÉ ÉLAN 🍜 お茶"])
    assert count_transactions(db) == 9
    dashboard.assert_no_crash()  # also fails if any uploaded script ran


# ── Files that cannot be used ────────────────────────────────────────────────

def test_unusable_files_are_refused_with_a_reason_and_change_nothing(dashboard, db):
    for name, content, reason in (
        ("contacts.csv", b"Name,Phone\nAda,123\n", "Unsupported CSV format"),
        ("heading.csv", statement(), "no transactions"),
        ("unreadable.csv", statement("bad,A,1,,POS", "05/01/2025,B,x,,POS"), "lines 2 and 3"),
        ("empty.csv", b"", "Error"),
        ("photo.csv", b"\x89PNG\r\n\x1a\n\x00\xff\xfe", "Error"),
    ):
        dashboard.upload(content, name=name)
        expect(dashboard.upload_message(reason)).to_be_visible()
        expect(dashboard.upload_message("Processed successfully")).to_have_count(0)
        expect_start(dashboard, db)
        dashboard.assert_no_crash()

    # The app still works afterwards.
    dashboard.upload(FEBRUARY)
    expect(dashboard.upload_message("3 new transactions")).to_be_visible()
    assert count_transactions(db) == 5


def test_only_csv_files_can_be_chosen(dashboard, db):
    dashboard.choose_file(FEBRUARY, name="statement.pdf", mime="application/pdf")
    expect(dashboard.sidebar.get_by_text("not allowed")).to_be_visible()
    expect(dashboard.process_button).to_have_count(0)
    expect_start(dashboard, db)


# ── When saving fails ────────────────────────────────────────────────────────

def test_an_upload_that_fails_halfway_adds_nothing(dashboard, db):
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TRIGGER disk_full BEFORE INSERT ON Transactions WHEN NEW.description = 'ACME PAYROLL' "
        "BEGIN SELECT RAISE(ABORT, 'disk full'); END"
    )
    conn.commit()
    before = query(db, "SELECT * FROM Merchants")

    dashboard.upload(FEBRUARY)
    expect(dashboard.upload_message("Error")).to_be_visible()
    expect(dashboard.upload_message("Processed successfully")).to_have_count(0)
    expect_start(dashboard, db)
    assert query(db, "SELECT * FROM Merchants") == before

    # Once the cause is gone, the same file imports in full.
    conn.execute("DROP TRIGGER disk_full")
    conn.commit()
    conn.close()
    dashboard.upload(FEBRUARY)
    expect(dashboard.upload_message("3 new transactions")).to_be_visible()
    assert count_transactions(db) == 5


def test_an_upload_while_the_database_is_busy_is_not_called_a_success(dashboard, db):
    busy = sqlite3.connect(db, isolation_level=None)
    busy.execute("BEGIN IMMEDIATE")
    try:
        dashboard.upload(FEBRUARY)
        expect(dashboard.upload_message("Error")).to_be_visible()
        expect(dashboard.upload_message("Processed successfully")).to_have_count(0)
    finally:
        busy.execute("ROLLBACK")
        busy.close()
    expect_start(dashboard, db)
