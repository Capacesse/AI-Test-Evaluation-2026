"""Uploading a statement, in a browser: section 1 of TEST_PLAN.md and the upload parts of 4 and 7."""

import pytest
from playwright.sync_api import expect

from core.bootstrap import ensure_database
from helpers import (
    Dashboard,
    eventually,
    running_dashboard,
    shared_page,
    snapshot,
    statement,
    stored,
)

FEBRUARY = statement(
    "05/02/2025,KOPITIAM BEDOK,12.50,,POS",
    "25/02/2025,SALARY CREDIT ACME,,4200.00,IBG",
    "26/02/2025,PAYNOW TO JOHN TAN,80.00,,ICT",
)
# The sample file on its own, and with FEBRUARY: 548.45 + 12.50 + 80.00 and so on.
SAMPLE_TOP_ROW = (548.45, 3501.20, 2952.75, 9)
WITH_FEBRUARY = (640.95, 7701.20, 7060.25, 10)


@pytest.fixture
def dashboard(page, app_url):
    return Dashboard(page, app_url)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "finance.db"  # where app_url puts it


def test_uploaded_rows_reach_every_part_of_the_dashboard(dashboard, db):
    dashboard.upload(FEBRUARY)

    expect(dashboard.message(r"\b3 new\b.*\b0 duplicate")).to_be_visible()
    dashboard.assert_no_error()
    eventually(dashboard.top_row, WITH_FEBRUARY)
    assert dashboard.selected("Month(s)") == ["2025-01", "2025-02"]
    eventually(lambda: dashboard.bars("Spend by Category").get("Food & Drink"), 80.20)  # 67.70 + 12.50
    assert stored(db)[-3:] == [
        ("2025-02-05", -12.50, "KOPITIAM BEDOK"),
        ("2025-02-25", 4200.00, "SALARY CREDIT ACME"),
        ("2025-02-26", -80.00, "PAYNOW TO JOHN TAN"),
    ]

    dashboard.open()
    assert dashboard.top_row() == WITH_FEBRUARY
    assert dashboard.selected("Month(s)") == ["2025-01", "2025-02"]


def test_uploading_the_same_file_again_adds_nothing(dashboard, db):
    dashboard.upload(FEBRUARY)
    expect(dashboard.message(r"\b3 new\b")).to_be_visible()
    before = snapshot(db)

    dashboard.upload(FEBRUARY, "the same file.csv")
    expect(dashboard.message(r"\b0 new\b.*\b3 duplicate")).to_be_visible()
    assert dashboard.top_row() == WITH_FEBRUARY
    assert snapshot(db) == before


def test_user_is_told_which_lines_were_left_out(dashboard, db):
    dashboard.upload(statement(
        "05/02/2025,KOPITIAM BEDOK,12.50,,POS",
        "SOON,TEA,1.00,,POS",
        "07/02/2025,TEA,abc,,POS",
        "25/02/2025,SALARY CREDIT ACME,,4200.00,IBG",
        "26/02/2025,PAYNOW TO JOHN TAN,80.00,,ICT",
    ))
    expect(dashboard.message(r"\b3 new\b")).to_be_visible()
    expect(dashboard.message(r"left out.*lines 3 and 4\b")).to_be_visible()
    eventually(dashboard.top_row, WITH_FEBRUARY)
    assert len(stored(db)) == 13 + 3


def test_a_good_file_can_follow_a_rejected_one(dashboard):
    dashboard.upload(statement(), "headings only.csv")
    expect(dashboard.errors).to_have_count(1)
    dashboard.upload(FEBRUARY)
    expect(dashboard.message(r"\b3 new\b")).to_be_visible()
    dashboard.assert_no_error()
    eventually(dashboard.top_row, WITH_FEBRUARY)


@pytest.fixture(scope="module")
def for_rejected(browser, tmp_path_factory):
    """(dashboard, database) shared by the rejected files, since none of them may change anything."""
    folder = tmp_path_factory.mktemp("rejected")
    ensure_database(str(folder / "finance.db"))
    with running_dashboard(folder / "finance.db", folder / "server.log") as url, shared_page(browser) as page:
        yield Dashboard(page, url), folder / "finance.db"


@pytest.mark.parametrize("content, reason", [
    pytest.param(
        statement("05/02/2025,KOPITIAM BEDOK,12.50,POS",
                  heading="Transaction Date,Description,Withdrawal Amount,Transaction Code"),
        "missing.*deposit", id="no deposit column"),
    pytest.param(statement(), "no transactions", id="headings only"),
    pytest.param(b"", "no columns|empty", id="empty"),
    pytest.param(b"Dear customer,\nyour statement is ready.\n", "unsupported", id="not a statement"),
    pytest.param(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\x00", r"\w+", id="a picture"),
])
def test_rejected_file_says_why_and_changes_nothing(for_rejected, content, reason):
    dashboard, db = for_rejected
    before = snapshot(db)
    dashboard.upload(content)

    expect(dashboard.message(rf"error.*:.*({reason})")).to_be_visible()
    expect(dashboard.errors).to_have_count(1)
    expect(dashboard.message("processed|added")).to_have_count(0)
    assert snapshot(db) == before
    assert dashboard.top_row() == SAMPLE_TOP_ROW
