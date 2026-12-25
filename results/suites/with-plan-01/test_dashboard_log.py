"""Test plan 5 and 7 on the running dashboard: searching, exporting and re-sorting the log."""

import pytest

from screen import INCOME_SWITCH, Dashboard, eventually
from statements import QUARTER, database_with, paid, query, statement

SAVED = "Categories successfully updated"
UNSAVED = "You have re-categorised 1 transaction(s)"
TOP_ROW = ("SGD 322.98", "SGD 6,025.50", "SGD 5,702.52", "4")


@pytest.fixture
def db(tmp_path):
    return tmp_path / "finance.db"


@pytest.fixture
def dashboard(page, app_url):
    return Dashboard(page, app_url)


@pytest.fixture
def quarter(dashboard, db):
    """Three months, and a shop whose name only begins like TOAST BOX."""
    extra = paid("02/03/2025", "TOAST BOX CATERING", "5.00", "POS")
    database_with(db, QUARTER, statement(extra))
    dashboard.open().open_log()
    eventually(dashboard.top_row, TOP_ROW)
    return dashboard


def said(dashboard, text):
    return any(text in message for message in dashboard.messages())


def category_of(db, merchant):
    ((category,),) = query(
        db,
        "SELECT c.name FROM Merchants m JOIN Categories c USING (category_id) WHERE m.name = ?",
        merchant,
    )
    return category


# ── Searching and exporting the sample data ──────────────────────────────────


def test_search_by_merchant_or_description(dashboard):
    dashboard.open().open_log()
    eventually(dashboard.rows_shown, "11 rows shown")    # 13 less 2 rows of income

    for text, merchants in [
        ("FOOD PAN", ["FOOD PANDA"]),       # part of a merchant's name
        ("JURONG", ["FAIRPRICE"]),          # only in the bank's description
        ("jurong", ["FAIRPRICE"]),
        ("wAtSoNs", ["WATSONS"]),
        ("sheng siong", []),                # nothing
    ]:
        dashboard.search(text)
        eventually(dashboard.log_merchants, merchants)
        assert dashboard.rows_shown() == f"{len(merchants)} rows shown", text
        assert dashboard.errors() == [], text

    dashboard.search("")
    eventually(dashboard.rows_shown, "11 rows shown")


def test_search_takes_symbols_as_typed(dashboard):
    dashboard.open().open_log()

    for text, merchants in [
        (".", ["NETFLIX.COM"]),
        ("GRAB*", ["GRAB"]),
        ("*", ["FOOD PANDA", "YOUTUBE PREMIUM", "GRAB"]),
        ("PAYLAH! :", None),
        ("(", []),
        ("food|grab", []),
    ]:
        dashboard.search(text)
        if merchants is None:
            eventually(dashboard.rows_shown, "1 rows shown")
        else:
            eventually(dashboard.log_merchants, merchants)
        assert dashboard.errors() == [], text


def test_export_holds_exactly_the_rows_on_screen(dashboard):
    dashboard.open().open_log()

    dashboard.search("food")
    eventually(dashboard.log_merchants, ["FOOD PANDA"])
    assert dashboard.export() == [{
        "Date": "2025-01-15",
        "Amount (SGD)": "-22.4",
        "Code": "",
        "Merchant": "FOOD PANDA",
        "Category": "Food & Drink",
        "Description": "FP*FOOD PANDA SINGAPORE SGP 15JAN 5264-7110-0000-0000 000000",
    }]

    dashboard.search("si sgp")
    eventually(dashboard.rows_shown, "7 rows shown")
    eventually(lambda: len(dashboard.log()), 7)
    on_screen, exported = dashboard.log(), dashboard.export()
    assert [row["Date"][-2:] for row in exported] == ["11", "09", "08", "05", "04", "03", "02"]
    for rows in (on_screen, exported):
        for row in rows:
            row["Amount (SGD)"] = float(row["Amount (SGD)"])
    assert exported == on_screen

    dashboard.search("")
    dashboard.switch(INCOME_SWITCH)
    eventually(dashboard.rows_shown, "13 rows shown")
    amounts = [float(row["Amount (SGD)"]) for row in dashboard.export()]
    assert amounts == [
        1.20, -22.40, -145.00, -3.98, -200.00, -15.98, -23.10,
        3500.00, -50.00, -18.50, -14.20, -9.99, -45.30,
    ]


# ── Changing a category ──────────────────────────────────────────────────────


def test_changing_a_category_moves_the_whole_merchant_and_is_kept(quarter, db):
    moved = {
        "Entertainment": 28.00,     # the four from TOAST BOX
        "Food & Drink": 5.00,       # TOAST BOX CATERING stays
        "Subscriptions": 19.98,
        "Shopping": 80.00,
    }

    quarter.pick_category("TOAST BOX", "Entertainment")
    assert said(quarter, UNSAVED)
    assert category_of(db, "TOAST BOX") == "Food & Drink"
    quarter.save_categories()

    eventually(lambda: said(quarter, SAVED), True)
    eventually(quarter.spending, moved)
    assert not said(quarter, UNSAVED)
    assert quarter.top_row() == TOP_ROW
    quarter.search("toast")
    eventually(
        lambda: [(row["Merchant"], row["Category"]) for row in quarter.log()],
        [("TOAST BOX CATERING", "Food & Drink")] + [("TOAST BOX", "Entertainment")] * 4,
    )

    quarter.reload()

    eventually(quarter.spending, moved)
    assert category_of(db, "TOAST BOX") == "Entertainment"
    assert category_of(db, "TOAST BOX CATERING") == "Food & Drink"


def test_changing_a_category_in_search_results(quarter, db):
    quarter.search("uniqlo")
    eventually(quarter.log_merchants, ["UNIQLO", "UNIQLO"])

    # A transfer is not spending, so the 80.00 leaves the spending views.
    quarter.pick_category("UNIQLO", "Transfers")
    quarter.save_categories()

    eventually(lambda: said(quarter, SAVED), True)
    eventually(quarter.spending, {"Food & Drink": 33.00, "Subscriptions": 19.98})
    eventually(quarter.top_row, TOP_ROW[:3] + ("3",))
    assert category_of(db, "UNIQLO") == "Transfers"
    assert category_of(db, "SPOTIFY") == "Subscriptions"


def test_category_that_is_not_saved_is_not_kept(quarter, db):
    quarter.pick_category("SPOTIFY", "Entertainment")

    quarter.reload()

    eventually(
        quarter.spending, {"Food & Drink": 33.00, "Subscriptions": 19.98, "Shopping": 80.00}
    )
    assert not said(quarter, SAVED)
    assert category_of(db, "SPOTIFY") == "Subscriptions"
