"""The whole dashboard (app.py), run inside the test process.

This is quick, so every filter, tile and chart is checked here. What needs a real browser is
in test_browser.py.
"""

import json
import sqlite3
import sys

import pytest
from streamlit.testing.v1 import AppTest
from support import (
    PROJECT,
    SAMPLE_CSV,
    TWO_MONTHS,
    by_label,
    chart_points,
    chart_title,
    count_transactions,
    make_database,
    query,
    receive,
    spend,
    statement,
    writes_blocked,
)

import core.loader
from core.loader import initialise_schema
from dashboard.data import save_budgets, load_budgets


@pytest.fixture
def open_app(monkeypatch):
    def start(db):
        monkeypatch.setattr(sys, "argv", ["app.py", "--db", str(db)])
        app = AppTest.from_file(str(PROJECT / "app.py"), default_timeout=60).run()
        assert not app.exception, app.exception
        return app
    return start


@pytest.fixture
def db(tmp_path):
    return make_database(tmp_path / "finance.db", TWO_MONTHS)


@pytest.fixture
def app(open_app, db):
    return open_app(db)


def tiles(app):
    names = ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
    return tuple(next(m.value for m in app.metric if name in m.label) for name in names)


def figures(app):
    return [json.loads(chart.proto.spec) for chart in app.get("plotly_chart")]


def chart(app, title):
    found = [figure for figure in figures(app) if chart_title(figure).startswith(title)]
    assert len(found) == 1, f"{title!r} not found among {[chart_title(f) for f in figures(app)]}"
    return chart_points(found[0])


def bars(app, title):
    return by_label(chart(app, title))


def log(app):
    return next(table.value for table in app.data_editor if "Merchant" in table.value)


def budget_rows(app):
    return next(table.value for table in app.data_editor if "monthly_limit" in table.value)


def months(app):
    return next(m for m in app.multiselect if "Month" in m.label)


def categories(app):
    return next(m for m in app.multiselect if "Categor" in m.label)


def tick(app, label):
    return next(c for c in app.checkbox if label in c.label).check().run()


def press(app, label):
    return next(b for b in app.button if label in b.label).click().run()


def upload(app, content, name="statement.csv"):
    content = content if isinstance(content, bytes) else content.encode("utf-8")
    app.file_uploader[0].set_value((name, content, "text/csv")).run()
    return press(app, "Process New Transactions")


def said(messages):
    return " | ".join(message.value for message in messages)


FOOD, FUN = "Food & Drink", "Subscriptions"
SPEND_BOTH = {FOOD: 160.0, "Transport": 20.0, "Uncategorised": 15.0, FUN: 10.0}


# --- Top row ------------------------------------------------------------------------------

def test_top_row_for_all_months(app):
    assert tiles(app) == ("SGD 455.00", "SGD 3,030.00", "SGD 2,575.00", "4")


@pytest.mark.parametrize("month, expected", [
    ("2025-01", ("SGD 370.00", "SGD 3,030.00", "SGD 2,660.00", "2")),
    ("2025-02", ("SGD 85.00", "SGD 0.00", "SGD -85.00", "3")),
])
def test_top_row_for_one_month(app, month, expected):
    months(app).set_value([month]).run()
    assert tiles(app) == expected


def test_net_flow_arrow_points_the_right_way(app):
    months(app).set_value(["2025-02"]).run()
    net = next(m for m in app.metric if "Net Flow" in m.label)
    assert net.delta == "SGD -85.00"


def test_counts_beside_the_figures(app):
    assert "5 expense transactions" in said(app.caption)
    assert "9 total transactions" in said(app.caption)
    assert next(m.value for m in app.metric if "Code Coverage" in m.label) == "78%"  # 7 of 9 have a bank code
    months(app).set_value(["2025-01"]).run()
    assert "2 expense transactions" in said(app.caption)
    assert "2025-02" not in said(app.caption)


def test_category_filter_does_not_change_the_money_totals(app):
    categories(app).set_value([FOOD]).run()
    assert tiles(app)[:3] == ("SGD 455.00", "SGD 3,030.00", "SGD 2,575.00")


# --- Charts -------------------------------------------------------------------------------

def test_seven_charts_and_what_they_show(app):
    assert len(figures(app)) == 7
    assert bars(app, "Spend by Category") == pytest.approx(SPEND_BOTH)
    assert bars(app, "Category Share") == pytest.approx(
        {FOOD: 78.0, "Transport": 9.8, "Uncategorised": 7.3, FUN: 4.9}
    )
    assert chart(app, "Budget vs Actual") == pytest.approx({
        **{("Actual Spend", name): amount for name, amount in SPEND_BOTH.items()},
        **{("Budget Limit", name): 0 for name in SPEND_BOTH},
    })
    assert chart(app, "Income vs Spend") == pytest.approx({
        ("Income", "2025-01"): 3030.0, ("Spend", "2025-01"): 370.0, ("Spend", "2025-02"): 85.0,
    })
    assert chart(app, "Daily Spending") == pytest.approx({
        (FOOD, "3"): 60.0, (FUN, "4"): 10.0, (FOOD, "5"): 100.0, ("Uncategorised", "5"): 15.0, ("Transport", "6"): 20.0,
    })
    assert chart(app, "Top Merchants") == pytest.approx({
        (FOOD, "FAIRPRICE"): 160.0, ("Transport", "GRAB"): 20.0, ("Uncategorised", "ZZ UNKNOWN"): 15.0, (FUN, "SPOTIFY"): 10.0,
    })
    running = {label[:10]: value for label, value in bars(app, "Running Spend Total").items()}
    assert running == pytest.approx({
        "2025-01-05": 100.0, "2025-01-06": 120.0, "2025-02-03": 180.0, "2025-02-04": 190.0, "2025-02-05": 205.0,
    })


def test_bar_labels_give_the_amount(app):
    by_title = {chart_title(figure): figure for figure in figures(app)}
    for title, name, label in [
        ("Spend by Category", FOOD, "SGD 160"),
        ("Category Share of Total Spend", FOOD, "78.0%"),
        ("Top Merchants by Spend", "FAIRPRICE", "SGD 160"),
    ]:
        labels = {
            bar: text for trace in by_title[title]["data"] for bar, text in zip(trace["y"], trace["text"])
        }
        assert labels[name] == label, title


def test_charts_follow_the_month_filter(app):
    months(app).set_value(["2025-01"]).run()
    assert bars(app, "Spend by Category") == pytest.approx({FOOD: 100.0, "Transport": 20.0})
    assert bars(app, "Top Merchants") == pytest.approx({"FAIRPRICE": 100.0, "GRAB": 20.0})
    assert bars(app, "Daily Spending") == pytest.approx({"5": 100.0, "6": 20.0})
    assert chart(app, "Income vs Spend") == pytest.approx({("Income", "2025-01"): 3030.0, ("Spend", "2025-01"): 370.0})
    assert list(bars(app, "Running Spend Total").values()) == pytest.approx([100.0, 120.0])


def test_charts_follow_the_category_filter(app):
    categories(app).set_value(["Transport", FUN]).run()
    only = {"Transport": 20.0, FUN: 10.0}
    assert bars(app, "Spend by Category") == pytest.approx(only)
    assert bars(app, "Top Merchants") == pytest.approx({"GRAB": 20.0, "SPOTIFY": 10.0})
    assert tiles(app)[3] == "2"


def test_transfers_are_hidden_until_switched_on(app):
    assert "Cash Withdrawals" not in bars(app, "Spend by Category")
    tick(app, "Transfers")
    assert bars(app, "Spend by Category") == pytest.approx(
        {**SPEND_BOTH, "PayNow & FAST": 50.0, "Cash Withdrawals": 200.0}
    )
    assert bars(app, "Top Merchants")["JOHN TAN"] == 50.0
    assert tiles(app) == ("SGD 455.00", "SGD 3,030.00", "SGD 2,575.00", "6")


def test_page_survives_filters_that_leave_nothing(app):
    months(app).set_value(["2025-02"]).run()
    categories(app).set_value(["Transport"]).run()
    assert not app.exception
    assert len(log(app)) == 0
    months(app).set_value([]).run()
    assert not app.exception
    categories(app).set_value([]).run()
    assert not app.exception


# --- Transaction log ----------------------------------------------------------------------

def test_log_lists_spending_newest_first(app):
    shown = log(app)
    assert shown["Date"].tolist() == [
        "2025-02-05", "2025-02-04", "2025-02-03", "2025-01-10", "2025-01-08", "2025-01-06", "2025-01-05",
    ]
    assert shown["Amount (SGD)"].tolist() == [-15.0, -10.0, -60.0, -200.0, -50.0, -20.0, -100.0]
    assert shown["Merchant"].tolist() == [
        "ZZ UNKNOWN", "SPOTIFY", "FAIRPRICE", "ATM CASH WITHDRAWAL", "JOHN TAN", "GRAB", "FAIRPRICE",
    ]
    assert shown["Category"].tolist() == [
        "Uncategorised", FUN, FOOD, "Cash Withdrawals", "PayNow & FAST", "Transport", FOOD,
    ]
    assert "7 rows shown" in said(app.caption)


def test_income_joins_the_log_when_switched_on(app):
    assert (log(app)["Amount (SGD)"] < 0).all()
    tick(app, "Income")
    shown = log(app)
    assert len(shown) == 9
    assert shown["Amount (SGD)"].sum() == 2575
    assert set(shown[shown["Amount (SGD)"] > 0]["Category"]) == {"Income"}


def test_log_follows_the_filters(app):
    months(app).set_value(["2025-01"]).run()
    categories(app).set_value([FOOD]).run()
    assert log(app)["Description"].tolist() == ["NTUC FAIRPRICE JURONG"]


@pytest.mark.parametrize("typed, found", [
    ("fairprice", {"NTUC FAIRPRICE JURONG", "FAIRPRICE FINEST"}),
    ("FairPrice Fin", {"FAIRPRICE FINEST"}),
    ("jurong", {"NTUC FAIRPRICE JURONG"}),           # only in the description
    ("mcdonald's", {"MCDONALDS (NEX)"}),             # only in the merchant name
    ("(nex)", {"MCDONALDS (NEX)"}),
    ("(", {"MCDONALDS (NEX)"}),
    ("7.50", {"KOPI 7.50 SET"}),
    ("7x50", {"KOPI 7X50 SET"}),
    ("*", {"GRAB* GPC-000000000000"}),
    ("[a-z]", set()),
    ("café", {"CAFÉ 🍜"}),
    ("🍜", {"CAFÉ 🍜"}),
    ("nothing like this", set()),
])
def test_search_matches_the_text_as_typed_in_any_case(open_app, tmp_path, typed, found):
    everything = [
        "NTUC FAIRPRICE JURONG", "FAIRPRICE FINEST", "MCDONALDS (NEX)", "KOPI 7.50 SET", "KOPI 7X50 SET",
        "GRAB* GPC-000000000000", "CAFÉ 🍜",
    ]
    app = open_app(make_database(
        tmp_path / "finance.db", statement(*(spend("05/01/2025", text, "1.00") for text in everything))
    ))
    app.text_input[0].set_value(typed).run()
    assert not app.exception
    assert set(log(app)["Description"]) == found
    assert f"{len(found)} rows shown" in said(app.caption)
    app.text_input[0].set_value("").run()
    assert set(log(app)["Description"]) == set(everything)


def test_long_log_has_every_transaction_once_in_order(open_app, tmp_path):
    rows = [spend(f"{day:02}/{month:02}/2025", f"SHOP {month}-{day}-{n}", f"{n}.00")
            for month in (3, 1, 2) for day in (20, 5, 13, 1, 28) for n in range(1, 41)]
    app = open_app(make_database(tmp_path / "finance.db", statement(*rows)))
    shown = log(app)
    assert len(shown) == 600
    assert shown["Description"].nunique() == 600
    assert shown["Date"].is_monotonic_decreasing
    assert "600 rows shown" in said(app.caption)
    assert tiles(app)[0] == "SGD 12,300.00"
    assert len(bars(app, "Top Merchants")) == 12


# --- Uncategorised ------------------------------------------------------------------------

def test_uncategorised_transactions_are_pointed_out(app):
    assert "1 uncategorised" in said(app.warning)
    assert "-15.00" in said(app.warning)
    listed = next(t.value for t in app.dataframe if "Total_SGD" in t.value)
    assert listed.values.tolist() == [["ZZ UNKNOWN", 1, -15.0]]


def test_nothing_uncategorised_says_so(open_app, tmp_path):
    app = open_app(tmp_path / "finance.db")  # the demo data
    assert "All transactions are categorised" in said(app.success)
    assert not app.warning


# --- Budgets ------------------------------------------------------------------------------

def test_budget_table_lists_the_spending_categories(app):
    rows = budget_rows(app)
    assert sorted(rows["category"]) == sorted(SPEND_BOTH)
    assert rows["monthly_limit"].tolist() == [0.0] * 4


def test_budget_is_multiplied_by_the_months_shown(open_app, db):
    limits = load_budgets(db)
    limits.loc[0] = [FOOD, 150.0]
    save_budgets(db, limits)
    app = open_app(db)
    both = chart(app, "Budget vs Actual Spend over 2 months")
    assert both["Budget Limit", FOOD] == 300.0
    assert both["Actual Spend", FOOD] == 160.0

    months(app).set_value(["2025-01"]).run()
    one = chart(app, "Budget vs Actual")
    assert one["Budget Limit", FOOD] == 150.0
    assert one["Actual Spend", FOOD] == 100.0


# --- Uploading ----------------------------------------------------------------------------

MARCH = statement(
    spend("01/03/2025", "WATSONS", "40.00", "POS"),
    spend("02/03/2025", "ZZ UNKNOWN", "5.00"),
    receive("03/03/2025", "SALARY MAR", "1,000.00", "IBG"),
)


def test_upload_is_confirmed_and_appears_everywhere(app, db):
    upload(app, MARCH)
    assert "3 new transactions added" in said(app.success)
    assert "0 duplicates" in said(app.success)
    assert count_transactions(db) == 12
    assert months(app).options == ["2025-01", "2025-02", "2025-03"]
    assert months(app).value == ["2025-01", "2025-02", "2025-03"]
    assert tiles(app) == ("SGD 500.00", "SGD 4,030.00", "SGD 3,530.00", "5")
    assert bars(app, "Spend by Category")["Health & Wellness"] == 40.0
    assert "WATSONS" in log(app)["Merchant"].tolist()
    assert "2 uncategorised" in said(app.warning)
    assert "Health & Wellness" in budget_rows(app)["category"].tolist()


def test_uploading_the_same_file_again_adds_nothing(app, db):
    upload(app, MARCH)
    before = tiles(app)
    press(app, "Process New Transactions")
    assert "0 new transactions added" in said(app.success)
    assert "3 duplicates" in said(app.success)
    assert count_transactions(db) == 12
    assert tiles(app) == before


def test_upload_names_the_lines_it_left_out(app, db):
    upload(app, statement(
        spend("01/03/2025", "GOOD", "1.00"),
        spend("99/99/2025", "BAD DATE", "1.00"),
        spend("02/03/2025", "BAD AMOUNT", "one dollar"),
        spend("03/03/2025", "GOOD TOO", "1.00"),
    ))
    assert "2 new transactions added" in said(app.success)
    warning = next(w.value for w in app.warning if "left out" in w.value)
    assert "2 row(s)" in warning
    assert "lines 3 and 4" in warning
    assert count_transactions(db) == 11


def test_clean_upload_has_no_warning_about_lines(app):
    upload(app, MARCH)
    assert "left out" not in said(app.warning)


@pytest.mark.parametrize("content, reason", [
    (b"", ""),
    (b"\x89PNG\r\n\x1a\n\x00\xff" * 20, ""),
    (b"Name,Age\nAnn,30\n", "Unsupported"),
    (statement().encode(), "no transactions"),
    (statement(spend("soon", "SHOP", "1.00")).encode(), "line 2"),
], ids=["empty", "picture", "another spreadsheet", "heading only", "nothing readable"])
def test_unusable_upload_is_refused_with_a_reason(app, db, content, reason):
    upload(app, content)
    assert app.error, "The user was not told"
    assert reason in said(app.error)
    assert "Processed" not in said(app.success)
    assert not app.exception
    assert count_transactions(db) == 9
    assert tiles(app)[0] == "SGD 455.00", "The dashboard should still be there"


def test_impossible_year_is_reported_and_does_not_break_the_page(app):
    upload(app, statement(spend("01/03/3025", "TYPO", "1.00"), spend("02/03/2025", "GOOD", "1.00")))
    assert app.error or "left out" in said(app.warning), "The user was not told"
    assert not app.exception
    assert "Total Spent" in [m.label for m in app.metric][0]


# --- When saving fails --------------------------------------------------------------------

def test_upload_that_fails_halfway_is_reported_and_saves_nothing(app, db, monkeypatch):
    real, seen = core.loader.categorise, []

    def fails_on_the_second(*args, **kwargs):
        seen.append(1)
        if len(seen) == 2:
            raise RuntimeError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(core.loader, "categorise", fails_on_the_second)
    upload(app, MARCH)
    assert app.error, "The user was not told"
    assert "Processed" not in said(app.success)
    assert count_transactions(db) == 9
    assert query(db, "SELECT COUNT(*) FROM Merchants WHERE name = 'WATSONS'") == [(0,)]


def test_upload_is_not_called_a_success_when_nothing_could_be_saved(app, db):
    with writes_blocked(db):
        upload(app, MARCH)
    assert app.error, "The user was not told"
    assert "Processed" not in said(app.success)
    assert count_transactions(db) == 9


def test_budget_is_not_called_saved_when_it_could_not_be(app, db):
    with writes_blocked(db):
        press(app, "Save Budget Limits")
    assert app.error or app.exception, "The user was not told"
    assert "updated" not in said(app.success)


# --- Starting with nothing ----------------------------------------------------------------

def test_database_without_transactions_says_what_to_do(open_app, tmp_path):
    db = tmp_path / "finance.db"
    conn = sqlite3.connect(db)
    initialise_schema(conn)
    conn.close()
    app = open_app(db)
    assert "no transactions" in said(app.error)


def test_income_without_any_spending_is_shown(open_app, tmp_path):
    app = open_app(make_database(
        tmp_path / "finance.db", statement(receive("07/01/2025", "SALARY JAN", "3,000.00", "IBG"))
    ))
    assert tiles(app) == ("SGD 0.00", "SGD 3,000.00", "SGD 3,000.00", "0")


def test_demo_data_on_first_visit(open_app, tmp_path):
    app = open_app(tmp_path / "finance.db")
    assert tiles(app) == ("SGD 548.45", "SGD 3,501.20", "SGD 2,952.75", "9")
    assert "13 total transactions" in said(app.caption)
    upload(app, SAMPLE_CSV.read_bytes())
    assert "0 new transactions added" in said(app.success)
    assert "13 duplicates" in said(app.success)
