"""The transaction log, in a browser: section 5 of TEST_PLAN.md."""

import csv
import re

import pytest
from playwright.sync_api import expect

from core.bootstrap import ensure_database
from helpers import (
    THREE_MONTHS,
    Dashboard,
    eventually,
    new_database,
    query,
    running_dashboard,
    shared_page,
)


# --------------------------------------------------------------------------
# Reading the log: one dashboard with the sample data for all of these tests
# --------------------------------------------------------------------------

# bank_export_sample.csv without its two deposits, newest first.
SAMPLE_LOG = [
    ("2025-01-15", -22.40, "FOOD PANDA", "Food & Drink"),
    ("2025-01-12", -145.00, "SINGAPORE POWER SERVICES", "Utilities"),
    ("2025-01-11", -3.98, "YOUTUBE PREMIUM", "Subscriptions"),
    ("2025-01-10", -200.00, "ATM CASH WITHDRAWAL", "Cash Withdrawals"),
    ("2025-01-09", -15.98, "NETFLIX.COM", "Subscriptions"),
    ("2025-01-08", -23.10, "WATSONS", "Health & Wellness"),
    ("2025-01-06", -50.00, "TOP-UP TO PAYLAH!", "Transfers"),
    ("2025-01-05", -18.50, "GRAB", "Transport"),
    ("2025-01-04", -14.20, "COMFORT DELGRO TAXI", "Transport"),
    ("2025-01-03", -9.99, "SPOTIFY", "Subscriptions"),
    ("2025-01-02", -45.30, "FAIRPRICE", "Food & Drink"),
]


@pytest.fixture(scope="module")
def sample_url(tmp_path_factory):
    folder = tmp_path_factory.mktemp("sample")
    ensure_database(str(folder / "finance.db"))
    with running_dashboard(folder / "finance.db", folder / "server.log") as address:
        yield address


@pytest.fixture(scope="module")
def sample_page(browser, sample_url):
    with shared_page(browser) as page:
        dashboard = Dashboard(page, sample_url)
        dashboard.open_log()
        yield dashboard


@pytest.fixture
def sample(sample_page):
    """The open log with nothing in the search box. Tests may search, and change nothing else."""
    sample_page.search("")
    return sample_page


def short(merchant: str) -> str:
    """Without the references that the app leaves on PayLah! and Spotify (see test_merchant_names.py)."""
    return re.sub(r"( :.*| P1D2E3F4)$", "", merchant)


def on_screen(dashboard) -> list[tuple]:
    return [
        (r["Date"], float(r["Amount (SGD)"]), short(r["Merchant"]), r["Category"])
        for r in dashboard.rows(dashboard.log)
    ]


def merchants(dashboard) -> list[str]:
    return sorted(row[2] for row in on_screen(dashboard))


def exported(dashboard) -> list[dict]:
    with dashboard.page.expect_download() as download:
        dashboard.page.get_by_role("button", name="Export to CSV").click()
    with open(download.value.path(), encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def test_log_lists_the_transactions_newest_first(sample):
    eventually(lambda: on_screen(sample), SAMPLE_LOG)


@pytest.mark.parametrize("text, found", [
    pytest.param("flix", ["NETFLIX.COM"], id="part of a merchant name"),
    pytest.param("jurong", ["FAIRPRICE"], id="only in the description"),
    pytest.param("wAtSoNs", ["WATSONS"], id="another case"),
    pytest.param("premium", ["YOUTUBE PREMIUM"], id="lower case"),
    pytest.param("no such shop", [], id="no match"),
    # The text is matched as typed, so signs have no special meaning.
    pytest.param(".", ["NETFLIX.COM"], id="a full stop"),
    pytest.param("*", ["FOOD PANDA", "GRAB", "YOUTUBE PREMIUM"], id="a star"),
    pytest.param("(", [], id="a bracket"),
    pytest.param("grab|watsons", [], id="a bar"),
])
def test_search(sample, text, found):
    sample.search(text)
    eventually(lambda: merchants(sample), found)
    sample.assert_no_error()


def test_emptying_the_search_box_brings_every_row_back(sample):
    sample.search("grab")
    eventually(lambda: merchants(sample), ["GRAB"])
    sample.search("")
    eventually(lambda: on_screen(sample), SAMPLE_LOG)


@pytest.mark.parametrize("text, rows", [
    pytest.param("", SAMPLE_LOG, id="everything"),
    pytest.param("5264", [r for r in SAMPLE_LOG if r[2] not in (
        "SINGAPORE POWER SERVICES", "ATM CASH WITHDRAWAL", "TOP-UP TO PAYLAH!")], id="paid by card"),
    pytest.param("no such shop", [], id="nothing"),
])
def test_export_holds_exactly_the_rows_on_screen(sample, text, rows):
    if text:
        sample.search(text)
    eventually(lambda: on_screen(sample), rows)

    export = exported(sample)
    assert [
        (r["Date"], float(r["Amount (SGD)"]), short(r["Merchant"]), r["Category"]) for r in export
    ] == rows
    screen = sample.rows(sample.log)
    for column in ("Code", "Merchant", "Description"):
        assert [r[column] for r in export] == [r[column] for r in screen]


def test_log_and_export_follow_the_sidebar(page, sample_url):
    own = Dashboard(page, sample_url)
    own.open_log()
    own.tick("Include Income")
    own.clear("Categories")
    own.add("Categories", "Income")
    rows = [
        ("2025-01-20", 1.20, "INTEREST CREDIT", "Income"),
        ("2025-01-07", 3500.00, "SALARY CREDIT JAN 2025", "Income"),
    ]
    eventually(lambda: on_screen(own), rows)
    assert [(r["Date"], float(r["Amount (SGD)"]), r["Merchant"], r["Category"]) for r in exported(own)] == rows


# --------------------------------------------------------------------------
# Changing a category: each test has its own database with THREE_MONTHS
# --------------------------------------------------------------------------

@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db", THREE_MONTHS)


@pytest.fixture
def dashboard(page, db, tmp_path):
    with running_dashboard(db, tmp_path / "server.log") as url:
        yield Dashboard(page, url)


def category_in_database(db, merchant: str) -> str:
    return query(db, "SELECT DISTINCT category FROM v_transactions_full WHERE merchant = ?", merchant)[0][0]


def test_changing_a_category_moves_every_transaction_of_the_merchant(dashboard, db):
    dashboard.open_log()
    dashboard.search("kopitiam")
    eventually(lambda: [r["Category"] for r in dashboard.rows(dashboard.log)], ["Food & Drink"] * 3)

    dashboard.choose_category(1, "Entertainment")  # one of its three rows
    dashboard.save_categories()

    # What the user is told, what the screen shows ...
    expect(dashboard.message("categor.*(updated|saved)")).to_be_visible()
    eventually(lambda: [r["Category"] for r in dashboard.rows(dashboard.log)], ["Entertainment"] * 3)
    moved = {"Utilities": 120.45, "Entertainment": 60.60, "Shopping": 59.90, "Subscriptions": 9.90}
    eventually(lambda: dashboard.bars("Spend by Category"), moved)
    assert dashboard.top_row() == (430.85, 6000.55, 5569.70, 4)
    dashboard.assert_no_error()

    # ... and what is still there after a reload.
    dashboard.open()
    eventually(lambda: dashboard.bars("Spend by Category"), moved)
    dashboard.open_log()
    eventually(lambda: {r["Merchant"]: r["Category"] for r in dashboard.rows(dashboard.log)}, {
        "SINGAPORE POWER": "Utilities", "KOPITIAM BEDOK": "Entertainment", "UNIQLO ION": "Shopping",
        "TOP-UP TO PAYLAH!": "Transfers", "ATM BEDOK": "Cash Withdrawals",
        "PAYNOW TO JOHN TAN": "PayNow & FAST", "SPOTIFY": "Subscriptions"})
    assert category_in_database(db, "KOPITIAM BEDOK") == "Entertainment"


def test_changing_a_shop_to_a_transfer_takes_it_out_of_the_spending(dashboard, db):
    dashboard.open_log()
    dashboard.search("uniqlo")
    eventually(lambda: len(dashboard.rows(dashboard.log)), 1)
    dashboard.choose_category(0, "Internal Transfers")
    dashboard.save_categories()

    expect(dashboard.message("categor.*(updated|saved)")).to_be_visible()
    eventually(lambda: dashboard.bars("Spend by Category"), {
        "Utilities": 120.45, "Food & Drink": 60.60, "Subscriptions": 9.90})
    assert dashboard.top_row() == (430.85, 6000.55, 5569.70, 3)
    assert category_in_database(db, "UNIQLO ION") == "Internal Transfers"


def test_a_choice_that_is_not_saved_changes_nothing(dashboard, db):
    dashboard.open_log()
    dashboard.search("uniqlo")
    eventually(lambda: len(dashboard.rows(dashboard.log)), 1)
    dashboard.choose_category(0, "Entertainment")
    expect(dashboard.page.get_by_role("button", name="Save Category Updates")).to_be_visible()

    dashboard.open()
    eventually(lambda: dashboard.bars("Spend by Category").get("Shopping"), 59.90)
    assert category_in_database(db, "UNIQLO ION") == "Shopping"
