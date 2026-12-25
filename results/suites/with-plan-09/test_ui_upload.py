"""Uploading a statement in the running dashboard."""

import re

import pytest
from support import COLUMNS, Dashboard, snapshot, statement, stored

JAN, FEB = "2025-01", "2025-02"
SAMPLE_TOP_ROW = ("548.45", "3501.20", "2952.75", 9)

FEBRUARY = statement(
    ("05/02/2025", "KFC JURONG", "12.50", "", "POS"),
    ("13/02/2025", "IKEA", "1,030.00", "", "POS"),
    ("14/02/2025", "MUM", "", "88.00", "ICT"),
)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "finance.db"


@pytest.fixture
def dash(page, app_url):
    """The dashboard on its first start, showing the sample data for January 2025."""
    return Dashboard(page, app_url).open()


def test_uploaded_month_is_reported_shown_and_kept(dash, db):
    dash.upload(FEBRUARY)

    dash.assert_message("Success", r"\b3 new\b.*\b0 duplicate")
    assert dash.messages("Warning") == []

    def check():
        # Sample file plus the upload: 548.45 + 1042.50, 3501.20 + 88.00, two more shops.
        assert dash.top_row() == ("1590.95", "3589.20", "1998.25", 11)
        assert dash.chosen("Month(s)") == [JAN, FEB]
        assert dash.spending() == {
            "Shopping": 1030.00, "Utilities": 145.00, "Food & Drink": 80.20, "Transport": 32.70,
            "Subscriptions": 29.95, "Health & Wellness": 23.10}
        assert dash.chart_series("income") == {
            "Income": {JAN: 3501.20, FEB: 88.00}, "Spend": {JAN: 548.45, FEB: 1042.50}}
        assert re.search(r"\b16 total", dash.captions())

    check()
    dash.reload()
    check()
    assert stored(db)[-3:] == [
        ("2025-02-05", -12.50, "KFC JURONG"),
        ("2025-02-13", -1030.00, "IKEA"),
        ("2025-02-14", 88.00, "MUM"),
    ]


def test_same_file_again_and_an_overlapping_file(dash, db):
    dash.upload(FEBRUARY)
    before = snapshot(db)

    dash.upload(FEBRUARY)
    dash.assert_message("Success", r"\b0 new\b.*\b3 duplicate")
    assert dash.top_row() == ("1590.95", "3589.20", "1998.25", 11)
    assert snapshot(db) == before

    dash.upload(statement(
        ("13/02/2025", "IKEA", "1,030.00", "", "POS"),
        ("14/02/2025", "MUM", "", "88.00", "ICT"),
        ("20/02/2025", "KFC JURONG", "10.00", "", "POS"),
    ))
    dash.assert_message("Success", r"\b1 new\b.*\b2 duplicate")
    assert dash.top_row() == ("1600.95", "3589.20", "1988.25", 11)
    assert len(stored(db)) == 17


def test_user_is_told_which_lines_were_left_out(dash, db):
    dash.upload(statement(
        ("05/02/2025", "KFC JURONG", "12.50", "", "POS"),      # line 2
        ("31/02/2025", "NO SUCH DAY", "1.00", "", "POS"),      # line 3
        ("13/02/2025", "IKEA", "30.00", "", "POS"),            # line 4
        ("14/02/2025", "NO AMOUNT", "abc", "", "POS"),         # line 5
    ))

    dash.assert_message("Success", r"\b2 new\b")
    dash.assert_message("Warning", r"\b2 row.*lines? 3\D+5\b")
    assert dash.top_row() == ("590.95", "3501.20", "2910.25", 11)
    assert [row[2] for row in stored(db)[-2:]] == ["KFC JURONG", "IKEA"]


def test_problem_files_are_refused_with_a_reason_and_change_nothing(dash, db):
    before = snapshot(db)
    no_description = [name for name in COLUMNS if name != "Description"]
    problems = [
        ("no description column", statement(("05/02/2025", "9", "", "POS"), columns=no_description),
         "description"),
        ("headings only", statement(), "no transactions"),
        ("empty", "", r"\w{3}"),
        ("other table", "name,age\nbob,30\n", "unsupported|not a|valid"),
        ("picture", b"\x89PNG\r\n\x1a\n\x00\xff\xfe", r"\w{3}"),
        ("nothing readable", statement(("bad", "KFC", "9", "", "POS")), r"line 2\b"),
    ]

    for name, content, reason in problems:
        dash.upload(content, name=f"{name}.csv")
        dash.assert_message("Error", reason)
        assert not any("new" in text for text in dash.messages("Success")), name
        assert dash.page.get_by_test_id("stException").count() == 0, name
        assert dash.top_row() == SAMPLE_TOP_ROW, name
        assert snapshot(db) == before, name

    # A good file still works afterwards.
    dash.upload(FEBRUARY)
    dash.assert_no_errors()
    dash.assert_message("Success", r"\b3 new\b")
