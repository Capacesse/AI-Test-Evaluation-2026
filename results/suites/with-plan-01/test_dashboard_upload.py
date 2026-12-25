"""Test plan 1, 4 and 7 on the running dashboard: uploading a statement."""

import pytest

from screen import MONTHS, Dashboard, eventually
from statements import (
    COLUMNS,
    QUARTER,
    SAMPLE_CSV,
    database_with,
    everything_in,
    paid,
    received,
    statement,
    stored,
)

SAMPLE_TOP_ROW = ("SGD 548.45", "SGD 3,501.20", "SGD 2,952.75", "9")

FEBRUARY = statement(
    paid("10/02/2025", "TOAST BOX", "1,006.40", "POS"),
    received("25/02/2025", "SALARY CREDIT FEB 2025", "3,500.00", "IBG"),
    paid("28/02/2025", "PAYNOW TO BEN", "40.00", "ICT"),
)
# The sample file with February added: 548.45 + 1,046.40 out and 3,501.20 + 3,500.00 in.
BOTH_MONTHS = ("SGD 1,594.85", "SGD 7,001.20", "SGD 5,406.35", "10")


@pytest.fixture
def db(tmp_path):
    return tmp_path / "finance.db"


@pytest.fixture
def dashboard(page, app_url):
    return Dashboard(page, app_url)


def eventually_told(dashboard, *parts):
    eventually(lambda: [part for part in parts if part not in dashboard.told()], [])


def test_upload_is_confirmed_shown_and_kept(dashboard, db):
    dashboard.open()

    dashboard.upload("february.csv", FEBRUARY)

    eventually_told(dashboard, "3 new transactions added", "0 duplicates skipped")
    assert "left out" not in dashboard.told()
    eventually(dashboard.top_row, BOTH_MONTHS)
    eventually(lambda: dashboard.chosen(MONTHS), ["2025-01", "2025-02"])
    eventually(lambda: dashboard.spending()["Food & Drink"], 1074.10)
    assert dashboard.errors() == []

    dashboard.reload()

    eventually(dashboard.top_row, BOTH_MONTHS)
    assert dashboard.chosen(MONTHS) == ["2025-01", "2025-02"]
    assert stored(db)[-3:] == [
        ("2025-02-10", -1006.40, "TOAST BOX"),
        ("2025-02-25", 3500.00, "SALARY CREDIT FEB 2025"),
        ("2025-02-28", -40.00, "PAYNOW TO BEN"),
    ]
    assert len(stored(db)) == 16


def test_uploading_the_same_file_again_adds_nothing(dashboard, db):
    dashboard.open()
    dashboard.upload("february.csv", FEBRUARY)
    eventually_told(dashboard, "3 new transactions added")
    before = stored(db)

    dashboard.process_file()

    eventually_told(dashboard, "0 new transactions added", "3 duplicates skipped")
    assert dashboard.top_row() == BOTH_MONTHS
    assert stored(db) == before

    # The sample file is already in there as well, also on a new visit.
    dashboard.reload()
    dashboard.upload("sample.csv", SAMPLE_CSV.read_bytes())

    eventually_told(dashboard, "0 new transactions added", "13 duplicates skipped")
    assert dashboard.top_row() == BOTH_MONTHS
    assert stored(db) == before


def test_overlapping_file_adds_only_the_new_rows(dashboard, db):
    database_with(db, FEBRUARY)
    dashboard.open()

    dashboard.upload("overlap.csv", statement(
        received("25/02/2025", "SALARY CREDIT FEB 2025", "3,500.00", "IBG"),
        paid("28/02/2025", "PAYNOW TO BEN", "40.00", "ICT"),
        paid("28/02/2025", "PAYNOW TO BEN", "40.00", "ICT"),
        paid("01/03/2025", "UNIQLO", "20.10", "POS"),
    ))

    eventually_told(dashboard, "2 new transactions added", "2 duplicates skipped")
    # 1,006.40 + 40.00 twice + 20.10
    eventually(dashboard.top_row, ("SGD 1,106.50", "SGD 3,500.00", "SGD 2,393.50", "2"))
    assert len(stored(db)) == 5


def test_rows_that_cannot_be_read_are_named_and_the_rest_is_added(dashboard, db):
    dashboard.open()

    dashboard.upload("mixed.csv", statement(
        paid("10/02/2025", "TOAST BOX", "6.40", "POS"),     # line 2
        paid("31/02/2025", "NO SUCH DAY", "5.00", "POS"),   # line 3
        paid("11/02/2025", "TOAST BOX", "7.10", "POS"),     # line 4
        paid("12/02/2025", "NOT A NUMBER", "five", "POS"),  # line 5
    ))

    eventually_told(
        dashboard, "2 new transactions added", "2 row(s) left out", "lines 3 and 5"
    )
    # 548.45 + 13.50
    eventually(dashboard.top_row, ("SGD 561.95", "SGD 3,501.20", "SGD 2,939.25", "10"))
    assert [row[2] for row in stored(db)[-2:]] == ["TOAST BOX", "TOAST BOX"]
    assert len(stored(db)) == 15


def test_rejected_files_change_nothing_and_say_why(dashboard, db):
    dashboard.open()
    before = everything_in(db)
    good = paid("10/02/2025", "TOAST BOX", "6.40", "POS")

    for name, data, reason in [
        ("letter.csv", b"Dear customer,\nthank you.\n", "Unsupported CSV format"),
        ("empty.csv", b"", "No columns"),
        ("headings.csv", statement(), "no transactions"),
        ("unreadable.csv", statement(paid("soon", "BAD", "5.00")), "line 2"),
        (
            "no-deposits.csv",
            statement(good[:3] + good[4:], columns=COLUMNS[:3] + COLUMNS[4:]),
            "deposit",
        ),
        ("picture.csv", b"\x89PNG\r\n\x1a\n\x00\xff\xfe", "decode"),
    ]:
        dashboard.upload(name, data)
        eventually_told(dashboard, "Error parsing the CSV file", reason)
        assert "new transactions added" not in dashboard.told(), name
        assert dashboard.top_row() == SAMPLE_TOP_ROW, name
        assert everything_in(db) == before, name

    # A good file still works after all of that.
    dashboard.upload("good.csv", statement(good))
    eventually_told(dashboard, "1 new transactions added")
    assert dashboard.errors() == []


def test_upload_shows_the_new_month_even_when_the_filter_was_narrowed(dashboard, db):
    database_with(db, QUARTER)
    dashboard.open()
    dashboard.choose_only(MONTHS, "2025-01")
    eventually(lambda: dashboard.metric("Total Spent"), "SGD 122.79")

    dashboard.upload("april.csv", statement(paid("02/04/2025", "UNIQLO", "10.00", "POS")))

    eventually(
        lambda: dashboard.chosen(MONTHS), ["2025-01", "2025-02", "2025-03", "2025-04"]
    )
    eventually(lambda: dashboard.metric("Total Spent"), "SGD 327.98")


def test_unknown_shops_are_listed_for_review(dashboard):
    dashboard.open()

    dashboard.upload("unknown.csv", statement(
        paid("10/02/2025", "ZZYZX TRADING", "1,200.00"),
        paid("11/02/2025", "ZZYZX TRADING", "34.50"),
        paid("12/02/2025", "TOAST BOX", "6.40"),
    ))

    eventually_told(dashboard, "3 new transactions added")
    review = "2 uncategorised transactions totalling SGD -1,234.50"
    eventually(lambda: any(review in m for m in dashboard.messages()), True)
    eventually(lambda: dashboard.spending()["Uncategorised"], 1234.50)
