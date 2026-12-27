"""The running dashboard: uploading statements, changing categories and saving budgets."""

import re
import sqlite3

import pytest
from playwright.sync_api import expect

from finance_helpers import (
    assert_no_crash,
    bars,
    budget_table,
    chart,
    chart_titles,
    choose_file,
    count_transactions,
    edit_cell,
    eventually,
    export_log,
    grid_rows,
    headline,
    make_db,
    open_dashboard,
    open_log,
    query,
    search_log,
    settle,
    sidebar,
    statement,
    type_into_cell,
    upload,
)

FEBRUARY = statement(
    ("03/02/2025", "UNIQLO BUGIS", "1,059.90", "", "POS"),
    ("04/02/2025", "GRAB* GPC-111111111111 SI SGP 04FEB 5264-7110-0000-0000", "10.00", "", ""),
    ("05/02/2025", "SALARY CREDIT FEB 2025", "", "3,500.00", "IBG"),
)
SAMPLE_HEADLINE = {
    "Total Spent": "SGD 548.45",
    "Total Income": "SGD 3,501.20",
    "Net Flow": "SGD 2,952.75",
    "Unique Merchants": "9",
}


def notices(page):
    return sidebar(page).get_by_test_id("stAlert")


def run_sql(db, sql) -> None:
    conn = sqlite3.connect(db)
    conn.executescript(sql)
    conn.commit()
    conn.close()


# --------------------------------------------------------------------- uploads

def test_an_upload_is_confirmed_stored_and_shown(page, app_url, tmp_path):
    db = tmp_path / "finance.db"
    open_dashboard(page, app_url)
    upload(page, FEBRUARY)
    expect(notices(page)).to_have_count(1)
    expect(notices(page)).to_contain_text(re.compile(r"success.*\b3 new.*\b0 dup", re.I | re.S))
    assert count_transactions(db) == 16
    after = {
        "Total Spent": "SGD 1,618.35",
        "Total Income": "SGD 7,001.20",
        "Net Flow": "SGD 5,382.85",
        "Unique Merchants": "10",
    }
    eventually(page, lambda: headline(page), after)
    # The new month is included in the charts straight away
    assert bars(page, "Spend by Category")["Shopping"] == 1059.9
    assert bars(page, "Top Merchants by Spend")["GRAB"] == 28.5
    assert_no_crash(page)

    # The same file again, and a refresh: nothing is added
    upload(page, FEBRUARY)
    expect(notices(page)).to_contain_text(re.compile(r"\b0 new.*\b3 dup", re.I | re.S))
    page.reload()
    open_dashboard(page, app_url)
    assert headline(page) == after
    assert count_transactions(db) == 16


def test_a_double_click_does_not_import_twice(page, app_url, tmp_path):
    open_dashboard(page, app_url)
    choose_file(page, FEBRUARY)
    page.get_by_role("button", name="Process New Transactions").dblclick()
    page.wait_for_timeout(500)
    settle(page)
    eventually(page, lambda: headline(page)["Total Spent"], "SGD 1,618.35")
    assert count_transactions(tmp_path / "finance.db") == 16


def test_unreadable_rows_are_named_and_the_others_are_imported(page, app_url, tmp_path):
    open_dashboard(page, app_url)
    upload(
        page,
        statement(
            ("03/02/2025", "GOOD ONE", "1.00", "", "POS"),  # line 2
            ("31/02/2025", "NO SUCH DAY", "2.00", "", "POS"),  # line 3
            ("04/02/2025", "GOOD TWO", "3.00", "", "POS"),  # line 4
            ("05/02/2025", "NO AMOUNT", "abc", "", "POS"),  # line 5
        ),
    )
    expect(notices(page)).to_have_count(2)
    expect(notices(page).first).to_contain_text(re.compile(r"\b2 new"))
    expect(notices(page).last).to_contain_text(re.compile(r"\b2 row.*lines 3 and 5\b", re.S))
    added = query(tmp_path / "finance.db", "SELECT description FROM Transactions WHERE transaction_date >= '2025-02'")
    assert sorted(added) == [("GOOD ONE",), ("GOOD TWO",)]


def test_files_that_are_not_statements_are_refused_with_a_reason(page, app_url, tmp_path):
    open_dashboard(page, app_url)
    for name, content, reason in [
        ("empty.csv", b"", r"\w+"),
        ("other.csv", b"name,age\nAnn,30\n", "unsupported"),
        ("heading.csv", statement(), "no transactions"),
        ("bad.csv", statement(("soon", "A", "1", "", "POS")), r"no transactions.*line 2\b"),
        ("photo.csv", b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8, r"\w+"),
    ]:
        upload(page, content, name)
        expect(notices(page)).to_have_count(1)
        expect(notices(page)).to_contain_text(re.compile("error", re.I))
        expect(notices(page)).to_contain_text(re.compile(reason, re.I | re.S))
        assert "success" not in notices(page).inner_text().lower(), name
        assert_no_crash(page)
        assert headline(page) == SAMPLE_HEADLINE, name
        assert count_transactions(tmp_path / "finance.db") == 13, name

    # The page still takes a good file afterwards
    upload(page, FEBRUARY)
    expect(notices(page)).to_contain_text(re.compile(r"\b3 new"))


def test_only_csv_files_can_be_chosen(page, app_url):
    open_dashboard(page, app_url)
    choose_file(page, b"PK\x03\x04 not a csv", "statement.xlsx")
    expect(sidebar(page).get_by_text(re.compile("not allowed"))).to_be_visible()
    expect(page.get_by_role("button", name="Process New Transactions")).to_have_count(0)


def test_an_upload_that_fails_halfway_says_so_and_stores_nothing(page, app_url, tmp_path):
    db = tmp_path / "finance.db"
    open_dashboard(page, app_url)
    run_sql(
        db,
        "CREATE TRIGGER fail_late BEFORE INSERT ON Transactions WHEN NEW.description LIKE 'SALARY%' "
        "BEGIN SELECT RAISE(ABORT, 'disk trouble'); END;",
    )
    upload(page, FEBRUARY)  # its last row is the salary
    expect(notices(page)).to_have_count(1)
    expect(notices(page)).to_contain_text(re.compile("error", re.I))
    assert "success" not in notices(page).inner_text().lower()
    assert count_transactions(db) == 13
    assert query(db, "SELECT COUNT(*) FROM Merchants WHERE name LIKE 'UNIQLO%'") == [(0,)]


def test_uploaded_text_is_shown_as_text(page, app_url, tmp_path):
    """Accents, emoji, HTML, script and SQL come back as typed and do nothing."""
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    odd = [
        "CAFÉ O'BRIEN 麥當勞 🍜",
        "<IMG SRC=X ONERROR=ALERT(1)>",
        "<SCRIPT>ALERT(1)</SCRIPT>",
        "'); DROP TABLE TRANSACTIONS;--",
        '"QUOTED", WITH A COMMA',
    ]
    open_dashboard(page, app_url)
    upload(page, statement(*[(f"0{n}/02/2025", text, f"{n}.00", "", "POS") for n, text in enumerate(odd, 1)]))
    expect(notices(page)).to_contain_text(re.compile(r"\b5 new"))
    _, log = open_log(page)
    newest = {row[0]: row[5] for row in grid_rows(log) if row[0] >= "2025-02"}
    assert newest == {f"2025-02-0{n}": text for n, text in enumerate(odd, 1)}
    exported = {row["Date"]: row["Description"] for row in export_log(page) if row["Date"] >= "2025-02"}
    assert exported == newest
    search_log(page, "o'brien 麥")
    eventually(page, lambda: [row[5] for row in grid_rows(log)], [odd[0]])
    assert dialogs == []
    assert page.locator("img[src='X' i], script:text('ALERT(1)')").count() == 0
    assert count_transactions(tmp_path / "finance.db") == 18
    assert_no_crash(page)


# ------------------------------------------------------------------- categories

def test_a_category_change_is_confirmed_stored_and_shown_everywhere(browser, page, app_url, tmp_path):
    db = make_db(
        tmp_path / "finance.db",
        ("2025-01-05", "GRAB", "10.00", "", ""),
        ("2025-01-06", "NETFLIX.COM", "15.00", "", "MST"),
        ("2025-01-07", "GRAB", "20.00", "", ""),
    )

    def stored():
        return dict(query(db, "SELECT m.name, c.name FROM Merchants m JOIN Categories c USING (category_id)"))

    other_context = browser.new_context(viewport={"width": 1400, "height": 1000})
    try:
        other = other_context.new_page()
        open_dashboard(other, app_url)  # somebody else is already looking
        open_dashboard(page, app_url)
        section, log = open_log(page)
        edit_cell(page, log, 0, 4, "Entertainment")
        expect(section.get_by_text(re.compile(r"re-categorised 1 transaction"))).to_be_visible()
        assert stored() == {"GRAB": "Transport", "NETFLIX.COM": "Subscriptions"}  # not saved yet

        section.get_by_role("button", name="Save Category Updates").click()
        expect(section.get_by_text(re.compile("success", re.I))).to_be_visible()
        assert stored() == {"GRAB": "Entertainment", "NETFLIX.COM": "Subscriptions"}

        settle(page)
        now = {"Entertainment": 30.0, "Subscriptions": 15.0}
        eventually(page, lambda: [(r[3], r[4]) for r in grid_rows(log)], [
            ("GRAB", "Entertainment"), ("NETFLIX.COM", "Subscriptions"), ("GRAB", "Entertainment")
        ])
        eventually(page, lambda: bars(page, "Spend by Category"), now)
        assert "Entertainment" in [row[0] for row in grid_rows(budget_table(page))]

        open_dashboard(other, app_url)
        assert bars(other, "Spend by Category") == now
        assert_no_crash(page)
    finally:
        other_context.close()


def test_a_category_change_that_fails_is_not_called_saved(page, app_url, tmp_path):
    db = tmp_path / "finance.db"
    open_dashboard(page, app_url)
    section, log = open_log(page)
    run_sql(
        db,
        "CREATE TRIGGER no_change BEFORE UPDATE ON Merchants "
        "BEGIN SELECT RAISE(ABORT, 'disk trouble'); END;",
    )
    edit_cell(page, log, 0, 4, "Shopping")
    section.get_by_role("button", name="Save Category Updates").click()
    page.wait_for_timeout(500)
    settle(page)
    expect(section.get_by_text(re.compile("successfully", re.I))).to_have_count(0)
    expect(page.get_by_text(re.compile("disk trouble|error|could not|failed", re.I)).first).to_be_visible()


# ---------------------------------------------------------------------- budgets

def limits(db) -> dict:
    return dict(query(db, "SELECT category, monthly_limit FROM Budgets WHERE monthly_limit <> 0"))


def row_of(page, category: str) -> int:
    return [row[0] for row in grid_rows(budget_table(page))].index(category)


def test_a_budget_is_confirmed_stored_and_compared_with_spending(browser, page, app_url, tmp_path):
    db = make_db(
        tmp_path / "finance.db",
        ("2025-01-05", "GRAB", "10.00", "", ""),
        ("2025-01-06", "NETFLIX.COM", "15.00", "", "MST"),
        ("2025-02-07", "GRAB", "20.00", "", ""),
        ("2025-02-08", "ATM CASH WITHDRAWAL", "50.00", "", "AWL"),
        ("2025-02-09", "SALARY CREDIT", "", "900", "IBG"),
    )
    open_dashboard(page, app_url)
    table = budget_table(page)
    # Each spending category has a row; transfers and income have none
    rows = grid_rows(table)
    assert ["Subscriptions", "0"] in rows and ["Transport", "0"] in rows
    assert not {"Income", "Cash Withdrawals"} & {row[0] for row in rows}

    edit_cell(page, table, row_of(page, "Transport"), 1, "120.5")
    assert limits(db) == {}  # not saved yet
    save = page.get_by_role("button", name="Save Budget Limits")
    save.focus()
    page.keyboard.press("Enter")  # works without a mouse
    expect(page.get_by_text(re.compile("budgets success", re.I))).to_be_visible()
    assert limits(db) == {"Transport": 120.5}

    settle(page)
    # Two months are shown, so the limit counts twice
    eventually(page, lambda: chart(page, "Budget vs Actual Spend")["Budget Limit"], {
        "Transport": 241.0, "Subscriptions": 0.0
    })
    assert chart(page, "Budget vs Actual Spend")["Actual Spend"] == {"Transport": 30.0, "Subscriptions": 15.0}
    assert any("2 months" in title for title in chart_titles(page))

    # It is there for other visitors and after a refresh
    other_context = browser.new_context()
    try:
        other = other_context.new_page()
        open_dashboard(other, app_url)
        assert ["Transport", "120.5"] in grid_rows(budget_table(other))
    finally:
        other_context.close()
    assert_no_crash(page)


def test_a_negative_budget_is_not_stored(page, app_url, tmp_path):
    db = tmp_path / "finance.db"
    open_dashboard(page, app_url)
    type_into_cell(page, budget_table(page), 0, 1, "-50")
    page.get_by_role("button", name="Save Budget Limits").click()
    expect(page.get_by_text(re.compile("budgets success", re.I))).to_be_visible()
    stored = query(db, "SELECT monthly_limit FROM Budgets")
    assert stored and all(limit >= 0 for (limit,) in stored)


def test_a_budget_that_cannot_be_saved_is_not_called_saved(page, app_url, tmp_path):
    db = tmp_path / "finance.db"
    open_dashboard(page, app_url)
    # A view cannot be written to, so any way of saving fails
    run_sql(db, "DROP TABLE Budgets; CREATE VIEW Budgets AS SELECT 'Transport' AS category, 5.0 AS monthly_limit;")
    page.get_by_role("button", name="Save Budget Limits").click()
    page.wait_for_timeout(500)
    settle(page)
    expect(page.get_by_text(re.compile("budgets success", re.I))).to_have_count(0)
    expect(page.get_by_text(re.compile("error|could not|failed", re.I)).first).to_be_visible()


def test_two_people_saving_budgets_keep_each_others_limits(browser, page, app_url, tmp_path):
    db = tmp_path / "finance.db"
    open_dashboard(page, app_url)
    other_context = browser.new_context(viewport={"width": 1400, "height": 1000})
    try:
        other = other_context.new_page()
        open_dashboard(other, app_url)
        edit_cell(page, budget_table(page), row_of(page, "Transport"), 1, "100")
        page.get_by_role("button", name="Save Budget Limits").click()
        expect(page.get_by_text(re.compile("budgets success", re.I))).to_be_visible()
        # The other page was opened before that save, and has not been refreshed
        edit_cell(other, budget_table(other), row_of(other, "Utilities"), 1, "200")
        other.get_by_role("button", name="Save Budget Limits").click()
        expect(other.get_by_text(re.compile("budgets success", re.I))).to_be_visible()
        assert limits(db) == {"Transport": 100.0, "Utilities": 200.0}
    finally:
        other_context.close()
