"""The running dashboard: the transaction log and changing categories."""

import pytest
from finance_helpers import (
    bars,
    build_database,
    execute,
    expect_equal,
    expect_categories_saved,
    expect_no_crash,
    export_log,
    log_table,
    logged_merchants,
    merchant_category,
    metric,
    open_app,
    pick_category,
    running_dashboard,
    save_categories,
    search_log,
    settle,
    table_rows,
)
from playwright.sync_api import expect


@pytest.fixture(scope="module")
def sample_page(browser, tmp_path_factory):
    """One dashboard on the sample statement, shared by tests that only read it."""
    with running_dashboard(tmp_path_factory.mktemp("sample")) as url:
        context = browser.new_context(viewport={"width": 1400, "height": 1000})
        page = context.new_page()
        open_app(page, url)
        yield page
        context.close()


@pytest.fixture
def db(tmp_path):
    """Where app_url keeps its database."""
    return tmp_path / "finance.db"


# ------------------------------------------------------------ search, export


@pytest.mark.parametrize(
    "text, found",
    [
        ("NetFlix", ["NETFLIX.COM"]),              # any mix of capitals
        ("jurong", ["FAIRPRICE"]),                 # only in the description
        ("youtube premium", ["YOUTUBE PREMIUM"]),  # only in the merchant name
        (".", ["NETFLIX.COM"]),                    # symbols are ordinary text
        ("google*youtube", ["YOUTUBE PREMIUM"]),
        ("(", []),
        ("' OR 1=1 --", []),
    ],
)
def test_search(sample_page, text, found):
    search_log(sample_page, text)
    expect(sample_page.get_by_text(f"{len(found)} rows shown", exact=True)).to_be_visible()
    expect_equal(lambda: logged_merchants(sample_page), found)
    expect_no_crash(sample_page)


def test_emptying_the_search_brings_every_row_back(sample_page):
    search_log(sample_page, "netflix")
    expect(sample_page.get_by_text("1 rows shown", exact=True)).to_be_visible()
    search_log(sample_page, "")
    expect(sample_page.get_by_text("11 rows shown", exact=True)).to_be_visible()
    assert len(export_log(sample_page)) == 11


def test_the_export_holds_only_the_rows_found(sample_page):
    search_log(sample_page, "netflix")
    expect(sample_page.get_by_text("1 rows shown", exact=True)).to_be_visible()
    assert [row["Merchant"] for row in export_log(sample_page)] == ["NETFLIX.COM"]


def test_the_log_and_its_export_show_the_same_rows(page, app_url):
    open_app(page, app_url)
    search_log(page, "sgp")
    exported = export_log(page)
    assert list(exported[0]) == [
        "Date", "Amount (SGD)", "Code", "Merchant", "Category", "Description",
    ]
    shown = table_rows(log_table(page))
    assert len(exported) == len(shown) == 8
    for row, cells in zip(exported, shown):
        assert [row["Date"], row["Code"], row["Merchant"], row["Category"], row["Description"]] == [
            cells[0], cells[2], cells[3], cells[4], cells[5],
        ]
        assert float(row["Amount (SGD)"]) == float(cells[1])


def test_a_long_log_is_complete_and_in_order(page, app_url, db):
    rows = [
        (f"{1 + i % 28:02d}/{1 + i // 28:02d}/2024", f"SHOP {i:03d}", f"{i + 1}.10", "", "POS")
        for i in range(300)
    ]
    build_database(db, *rows)
    open_app(page, app_url)
    exported = export_log(page)
    expect(page.get_by_text("300 rows shown")).to_be_visible()
    assert {r["Merchant"] for r in exported} == {f"SHOP {i:03d}" for i in range(300)}
    assert len(exported) == 300
    dates = [r["Date"] for r in exported]
    assert dates == sorted(dates, reverse=True)
    expect(metric(page, "Total Spent")).to_have_text("SGD 45,180.00")
    assert round(sum(float(r["Amount (SGD)"]) for r in exported), 2) == -45180


# ------------------------------------------------------- changing a category


def test_a_new_category_is_saved_and_shown_everywhere(page, browser, app_url, db):
    build_database(
        db,
        ("05/01/2025", "ACME", "10", "", "POS"),
        ("06/01/2025", "ACME", "15", "", "POS"),
        ("07/01/2025", "IKEA", "40", "", "POS"),
    )
    open_app(page, app_url)
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    other = context.new_page()
    open_app(other, app_url)
    expect_equal(lambda: bars(other, "Spend by Category"), {"Shopping": 65})

    pick_category(page, "ACME", "Education")
    assert merchant_category(db, "ACME") == "Shopping"      # not before saving
    save_categories(page)
    expect_categories_saved(page)
    assert merchant_category(db, "ACME") == "Education"
    assert merchant_category(db, "IKEA") == "Shopping"

    # Both payments to that merchant move, in the charts and in the log.
    expect_equal(lambda: bars(page, "Spend by Category"), {"Education": 25, "Shopping": 40})
    assert [(r["Merchant"], r["Category"]) for r in export_log(page)] == [
        ("IKEA", "Shopping"), ("ACME", "Education"), ("ACME", "Education"),
    ]
    # The other browser sees it after a refresh.
    other.reload()
    settle(other)
    expect_equal(lambda: bars(other, "Spend by Category"), {"Education": 25, "Shopping": 40})
    context.close()


def test_the_page_does_not_say_saved_when_a_category_was_not(page, app_url, db):
    build_database(db, ("05/01/2025", "ACME", "10", "", "POS"))
    execute(
        db,
        "CREATE TRIGGER fail BEFORE UPDATE ON Merchants "
        "BEGIN SELECT RAISE(ABORT, 'disk full'); END;",
    )
    open_app(page, app_url)
    pick_category(page, "ACME", "Education")
    save_categories(page)
    problem = page.locator("[data-testid=stException], [data-testid=stAlertContentError]")
    expect(problem.first).to_be_visible()
    settle(page)
    expect(page.get_by_text("successfully updated")).to_have_count(0)
    assert merchant_category(db, "ACME") == "Shopping"
