"""Test plan 1, 4 and 7 in the running dashboard: uploading a statement."""

import re

import pytest

from helpers import (
    THREE_MONTHS, Dashboard, contents, new_database, running_dashboard, statement,
    stored,
)

PURCHASE = '03/02/2025,UNIQLO,"1,234.50",,POS'
SALARY = "25/02/2025,SALARY CREDIT FEB,,3600.00,SAL"
TRANSFER = "28/02/2025,PETER TAN,120.00,,ICT"

# The sample file has 548.45 out, 3501.20 in and 9 merchants.
AFTER_UPLOAD = {
    "spent": "1,902.95",    # 548.45 + 1234.50 + 120.00
    "income": "7,101.20",   # 3501.20 + 3600.00
    "net": "5,198.25",
    "merchants": "10",      # UNIQLO is new; the transfer is not a merchant
}


def numbers(message: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", message)]


def test_an_upload_is_added_to_the_totals_and_filters_and_stays(page, app_url, tmp_path):
    app = Dashboard(page, app_url)
    app.upload(statement(PURCHASE, SALARY, TRANSFER))
    assert "success" in app.messages().lower()
    assert numbers(app.messages())[:2] == [3, 0]  # 3 added, 0 duplicates

    def check():
        app.assert_no_errors()
        assert app.top_row() == AFTER_UPLOAD
        assert app.chosen("Month(s)") == ["2025-01", "2025-02"]
        assert app.bars("category_chart")["Shopping"] == 1234.50
        app.open_log()
        app.search("uniqlo")
        [row] = app.log_rows()
        assert row["Date"] == "2025-02-03"
        assert float(row["Amount (SGD)"]) == -1234.50
        assert row["Category"] == "Shopping"

    check()
    app.reload()
    check()
    assert stored(tmp_path / "finance.db")[-3:] == [
        ("2025-02-03", -1234.50, "UNIQLO"),
        ("2025-02-25", 3600.00, "SALARY CREDIT FEB"),
        ("2025-02-28", -120.00, "PETER TAN"),
    ]


def test_uploading_a_file_again_or_an_overlapping_one(page, app_url):
    app = Dashboard(page, app_url)
    app.upload(statement(PURCHASE, SALARY, TRANSFER))
    assert app.top_row() == AFTER_UPLOAD

    app.upload(statement(PURCHASE, SALARY, TRANSFER))
    assert numbers(app.messages())[:2] == [0, 3]  # nothing added, 3 duplicates
    assert app.top_row() == AFTER_UPLOAD

    # One old row and one new one. 1902.95 + 5.05 = 1908.00.
    app.upload(statement(TRANSFER, "01/03/2025,KOPITIAM,5.05,,POS"))
    assert numbers(app.messages())[:2] == [1, 1]
    assert app.top_row()["spent"] == "1,908.00"
    assert app.chosen("Month(s)") == ["2025-01", "2025-02", "2025-03"]
    app.assert_no_errors()


def test_unreadable_rows_are_left_out_and_the_lines_are_named(page, app_url, tmp_path):
    app = Dashboard(page, app_url)
    app.upload(statement(
        "03/02/2025,UNIQLO,10.00,,POS",      # line 2
        "31/02/2025,KOPITIAM,20.00,,POS",    # line 3: no such day
        "04/02/2025,KOPITIAM,40.00,,POS",    # line 4
        "05/02/2025,KOPITIAM,abc,,POS",      # line 5: not an amount
    ))
    assert numbers(app.messages())[:2] == [2, 0]
    assert re.search(r"lines? 3 and 5\b", app.messages())
    assert app.top_row()["spent"] == "598.45"  # 548.45 + 10.00 + 40.00
    app.reload()
    assert app.top_row()["spent"] == "598.45"
    app.assert_no_errors()
    assert len(stored(tmp_path / "finance.db")) == 15  # 13 in the sample, and 2


# ── files that are refused ────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def shared(browser, tmp_path_factory):
    """One open dashboard for every refused file: none of them may change it."""
    db = new_database(tmp_path_factory.mktemp("refused"), THREE_MONTHS)
    with running_dashboard(db) as url:
        context = browser.new_context(viewport={"width": 1400, "height": 1000})
        yield Dashboard(context.new_page(), url), db
        context.close()


@pytest.mark.parametrize(
    "text, reason",
    [
        pytest.param(
            statement("03/02/2025,9.00,,POS", headings="Transaction Date,"
                      "Withdrawal Amount,Deposit Amount,Transaction Code"),
            "description", id="a missing column",
        ),
        pytest.param(statement(), "no transactions", id="headings only"),
        pytest.param("", "", id="empty"),
        pytest.param("Dear customer,\nThank you.\n", "format", id="a letter"),
        pytest.param(b"\x89PNG\r\n\x1a\n\x00\xff\xfe", "", id="a picture"),
        pytest.param(statement("bad,SHOP,9.00,,POS"), "line 2", id="nothing readable"),
    ],
)
def test_a_problem_file_is_refused_with_a_reason(shared, text, reason):
    app, db = shared
    before = contents(db)
    app.upload(text)
    told = app.page.get_by_test_id("stSidebar").get_by_test_id("stAlert").inner_text()
    said, _, why = told.partition(":")
    assert "error" in said.lower()
    assert why.strip() and reason in why.lower()
    assert "success" not in told.lower()
    assert app.top_row()["spent"] == "257.99"
    app.assert_no_errors()
    assert contents(db) == before


def test_a_good_file_works_after_a_refused_one(page, tmp_path):
    db = new_database(tmp_path, THREE_MONTHS)
    with running_dashboard(db) as url:
        app = Dashboard(page, url)
        app.upload("not a statement\n")
        app.upload(statement("01/02/2025,KOPITIAM,2.01,,POS"))
        assert numbers(app.messages())[:2] == [1, 0]
        assert app.top_row()["spent"] == "260.00"  # 257.99 + 2.01
