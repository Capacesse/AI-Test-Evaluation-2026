"""
What the page shows, checked by running app.py inside the test process.

This is quick, so it covers many filters and uploads. Clicks, table edits and
downloads in a real browser are in test_dashboard_browser.py.
"""

import json
import sys

import pytest
from streamlit.testing.v1 import AppTest
from support import (
    APP, CHARTS, ROWS, SAMPLE, chart_from_spec, connect, make_db, numbers, pick_chart, query,
    statement, stored,
)

from dashboard.data import load_budgets, save_budgets


class Dashboard:
    """The page, with the controls and results a visitor would look for."""

    def __init__(self, db):
        self.db = db
        self.at = AppTest.from_file(str(APP), default_timeout=90).run()
        self.check()

    def check(self):
        assert not self.at.exception, [e.value for e in self.at.exception]
        return self

    def _widget(self, kind, label):
        found = [w for w in getattr(self.at, kind) if label.lower() in w.label.lower()]
        assert len(found) == 1, f"Expected one {kind} called {label!r}, found {len(found)}"
        return found[0]

    def kpi(self, label):
        return self._widget("metric", label).value

    def kpis(self):
        names = ("Total Spent", "Total Income", "Net Flow", "Unique Merchants")
        return tuple(self.kpi(n) for n in names)

    def months(self, *chosen):
        self._widget("multiselect", "month").set_value(list(chosen)).run()
        return self.check()

    def categories(self, *chosen):
        self._widget("multiselect", "categor").set_value(list(chosen)).run()
        return self.check()

    def switch_on(self, label):
        self._widget("checkbox", label).check().run()
        return self.check()

    def charts(self):
        return [chart_from_spec(json.loads(c.proto.spec)) for c in self.at.get("plotly_chart")]

    def chart(self, name):
        return pick_chart(self.charts(), name)

    def log(self):
        tables = [d.value for d in self.at.dataframe if "Description" in d.value.columns]
        assert len(tables) == 1
        return tables[0]

    def search(self, text):
        self._widget("text_input", "search").set_value(text).run()
        self.check()
        return self.log()["Merchant"].tolist()

    def upload(self, content, name="statement.csv"):
        self.at.file_uploader[0].upload(name, content, "text/csv").run()
        self._widget("button", "Process").click().run()
        return self.check()

    def said(self, kind):
        return " ".join(m.value for m in getattr(self.at, kind))


@pytest.fixture
def open_page(tmp_path, monkeypatch):
    """Open the dashboard on a database with these rows (support.ROWS if none are given)."""
    db = str(tmp_path / "finance.db")
    monkeypatch.setattr(sys, "argv", ["app.py", "--db", db])

    def start(*rows, sample=False):
        if not sample and not (tmp_path / "finance.db").exists():
            make_db(db, *rows)
        return Dashboard(db)

    start.db = db
    return start


# ── the top row ─────────────────────────────────────────────────────────────

def test_the_first_visit_shows_the_sample_statement(open_page):
    page = open_page(sample=True)
    assert page.kpis() == ("SGD 548.45", "SGD 3,501.20", "SGD 2,952.75", "9")
    assert len(stored(page.db)) == 13
    assert [c.totals() != {} for c in page.charts()] == [True] * 7


def test_headline_figures_for_all_months(open_page):
    assert open_page().kpis() == ("SGD 464.75", "SGD 6,145.00", "SGD 5,680.25", "5")


@pytest.mark.parametrize(
    "months, expected",
    [
        (["2025-01"], ("SGD 255.50", "SGD 3,000.00", "SGD 2,744.50", "2")),
        (["2025-02"], ("SGD 102.25", "SGD 3,145.00", "SGD 3,042.75", "2")),
        (["2025-03"], ("SGD 107.00", "SGD 0.00", "SGD -107.00", "2")),
        (["2025-01", "2025-03"], ("SGD 362.50", "SGD 3,000.00", "SGD 2,637.50", "4")),
    ],
)
def test_headline_figures_follow_the_chosen_months(open_page, months, expected):
    assert open_page().months(*months).kpis() == expected


def test_all_months_and_categories_are_chosen_at_first(open_page):
    page = open_page()
    months = page._widget("multiselect", "month")
    assert months.options == months.value == ["2025-01", "2025-02", "2025-03"]
    categories = page._widget("multiselect", "categor")
    assert categories.options == categories.value
    assert set(categories.value) == {
        "Food & Drink", "Subscriptions", "Income", "Cash Withdrawals", "Transport",
        "PayNow & FAST", "Shopping", "Uncategorised",
    }


# ── charts ──────────────────────────────────────────────────────────────────

SPENDING = {"Food & Drink": 100.0, "Shopping": 99.0, "Subscriptions": 15.5,
            "Transport": 12.25, "Uncategorised": 8.0}


def test_the_seven_charts_show_the_right_numbers(open_page):
    page = open_page()
    assert len(page.charts()) == len(CHARTS) == 7
    assert page.chart("category").totals() == SPENDING
    assert page.chart("share").totals() == {
        "Food & Drink": 42.6, "Shopping": 42.2, "Subscriptions": 6.6,
        "Transport": 5.2, "Uncategorised": 3.4,
    }
    assert page.chart("daily").totals() == {5: 115.5, 6: 12.25, 10: 99.0, 11: 8.0}
    assert page.chart("merchants").totals() == {
        "FAIRPRICE": 100.0, "ZZYZX TRADING": 99.0, "NETFLIX.COM": 15.5, "GRAB": 12.25,
        "MYSTERY PAYEE": 8.0,
    }
    assert page.chart("running").by_day() == {
        "2025-01-05": 55.5, "2025-02-05": 115.5, "2025-02-06": 127.75,
        "2025-03-10": 226.75, "2025-03-11": 234.75,
    }
    income = page.chart("income")
    assert income.totals("income") == {"2025-01": 3000.0, "2025-02": 3145.0}
    assert income.totals("spen") == {"2025-01": 255.5, "2025-02": 102.25, "2025-03": 107.0}
    assert page.chart("budget").totals("actual") == SPENDING


def test_the_number_printed_on_each_bar_belongs_to_that_bar(open_page):
    page = open_page()
    for name in ("category", "share", "merchants"):
        chart = page.chart(name)
        assert chart.printed() == pytest.approx(chart.totals(), abs=0.51), name


def test_the_charts_follow_the_month_filter(open_page):
    page = open_page().months("2025-01")
    assert page.chart("category").totals() == {"Food & Drink": 40.0, "Subscriptions": 15.5}
    assert page.chart("merchants").totals() == {"FAIRPRICE": 40.0, "NETFLIX.COM": 15.5}
    assert page.chart("daily").totals() == {5: 55.5}
    assert page.chart("running").by_day() == {"2025-01-05": 55.5}
    assert page.chart("income").totals() == {"2025-01": 3255.5}


def test_the_charts_follow_the_category_filter(open_page):
    page = open_page().categories("Transport", "Shopping")
    assert page.chart("category").totals() == {"Transport": 12.25, "Shopping": 99.0}
    assert page.chart("merchants").totals() == {"GRAB": 12.25, "ZZYZX TRADING": 99.0}
    assert page.kpi("Unique Merchants") == "2"
    assert page.log()["Category"].tolist() == ["Shopping", "Transport"]


def test_transfers_join_the_spending_charts_only_when_switched_on(open_page):
    page = open_page()
    assert not {"PayNow & FAST", "Cash Withdrawals"} & set(page.chart("category").totals())
    page.switch_on("transfers")
    assert page.chart("category").totals() == {
        **SPENDING, "PayNow & FAST": 30.0, "Cash Withdrawals": 200.0
    }
    assert page.chart("running").by_day()["2025-03-11"] == 464.75


def test_income_joins_the_log_only_when_switched_on(open_page):
    page = open_page()
    assert (page.log()["Amount (SGD)"] < 0).all()
    page.switch_on("income")
    assert len(page.log()) == len(ROWS)
    assert page.log()["Amount (SGD)"].sum() == pytest.approx(5680.25)
    assert page.chart("category").totals() == SPENDING, "income is never spending"


def test_a_choice_without_any_spending_is_not_an_error(open_page):
    page = open_page().categories("Income")
    assert len(page.charts()) == 7
    assert page.kpi("Unique Merchants") == "0"
    assert page.log().empty
    # clearing a filter altogether shows everything again
    assert page.categories().kpi("Unique Merchants") == "5"
    assert page.months().kpi("Total Spent") == "SGD 464.75"


# ── budgets ─────────────────────────────────────────────────────────────────

def test_limits_are_multiplied_by_the_months_shown(open_page):
    page = open_page()
    limits = load_budgets(page.db)
    limits.loc[len(limits)] = ["Food & Drink", 50.0]
    save_budgets(page.db, limits)

    page = open_page()
    chart = page.chart("budget")
    assert chart.totals("limit")["Food & Drink"] == 150.0
    assert chart.totals("actual")["Food & Drink"] == 100.0
    assert chart.totals("limit")["Transport"] == 0

    chart = page.months("2025-02").chart("budget")
    assert chart.totals("limit")["Food & Drink"] == 50.0
    assert chart.totals("actual")["Food & Drink"] == 60.0


def test_the_budget_table_lists_spending_categories_but_not_transfers(open_page):
    page = open_page()
    table = [d.value for d in page.at.dataframe if "monthly_limit" in d.value.columns][0]
    assert dict(table.values) == {name: 0.0 for name in SPENDING}


# ── the transaction log ─────────────────────────────────────────────────────

def test_the_log_is_newest_first_with_every_column(open_page):
    log = open_page().log()
    assert log["Date"].tolist() == [
        "2025-03-11", "2025-03-10", "2025-02-07", "2025-02-06", "2025-02-05", "2025-01-21",
        "2025-01-05", "2025-01-05",
    ]
    shop = log[log["Merchant"] == "ZZYZX TRADING"].iloc[0]
    assert (shop["Amount (SGD)"], shop["Code"], shop["Category"], shop["Description"]) == (
        -99.0, "POS", "Shopping", "ZZYZX TRADING"
    )


def test_search_ignores_case_and_looks_at_merchant_and_description(open_page):
    page = open_page()
    assert page.search("fairprice") == ["FAIRPRICE", "FAIRPRICE"]
    assert page.search("FairPrice") == ["FAIRPRICE", "FAIRPRICE"]
    assert page.search("jurong") == ["FAIRPRICE"], "only in the bank's description"
    assert page.search("gpc-") == ["GRAB"], "only in the bank's description"
    assert page.search("nothing like this") == []
    assert len(page.search("")) == 8


def test_search_finds_a_merchant_name_that_the_description_does_not_contain(open_page):
    page = open_page(("05/01/2025", "GOOGLE*YOUTUBEPREMIUM SI SGP 11JAN 5264", "4", "", ""))
    assert page.search("youtube premium") == ["YOUTUBE PREMIUM"]


def test_search_takes_the_text_as_typed(open_page):
    """Characters such as . * ( [ have no special meaning."""
    names = ["A.B STORE", "AXB STORE", "C (TOWN)", "D+ PLUS", "50% OFF", "E[1]", "BACK\\SLASH"]
    page = open_page(*[("05/01/2025", name, "1", "", "POS") for name in names])
    assert page.search("a.b") == ["A.B STORE"]
    assert page.search("(town") == ["C (TOWN)"]
    assert page.search("d+") == ["D+ PLUS"]
    assert page.search("50%") == ["50% OFF"]
    assert page.search("[1]") == ["E[1]"]
    assert page.search("back\\") == ["BACK\\SLASH"]
    assert page.search(".*") == []
    assert page.search("$") == []


def test_a_long_log_shows_every_transaction_once(open_page):
    rows = [(f"{1 + i % 28:02d}/{1 + i % 12:02d}/2025", f"SHOP {i:03d}", "10", "", "POS")
            for i in range(400)]
    page = open_page(*rows)
    log = page.log()
    assert sorted(log["Merchant"]) == [f"SHOP {i:03d}" for i in range(400)]
    assert log["Date"].tolist() == sorted(log["Date"], reverse=True)
    assert page.kpi("Total Spent") == "SGD 4,000.00"
    assert len(page.chart("merchants").totals()) == 12


def test_uncategorised_transactions_are_pointed_out(open_page):
    page = open_page()
    assert numbers(page.said("warning"))[:2] == [1, 8], "one transaction of SGD 8"
    review = [d.value for d in page.at.dataframe if "Count" in d.value.columns][0]
    assert review["merchant"].tolist() == ["MYSTERY PAYEE"]


# ── uploads ─────────────────────────────────────────────────────────────────

APRIL = [("05/04/2025", "KOUFU", "5.00", "", "POS"),
         ("06/04/2025", "SHELL BEDOK", "1,070.50", "", ""),
         ("07/04/2025", "SALARY CREDIT APR 2025", "", "3,200.00", "IBG")]


def test_an_upload_is_added_reported_and_shown_at_once(open_page):
    page = open_page().upload(statement(*APRIL))
    assert numbers(page.said("success")) == [3, 0], "3 added, 0 skipped"
    assert not page.said("error") and "line" not in page.said("warning")
    assert page.kpis() == ("SGD 1,540.25", "SGD 9,345.00", "SGD 7,804.75", "7")
    assert "2025-04" in page._widget("multiselect", "month").value
    assert page.search("shell") == ["SHELL BEDOK"]
    assert len(stored(page.db)) == len(ROWS) + 3


def test_uploading_the_same_file_again_adds_nothing(open_page):
    page = open_page().upload(statement(*APRIL))
    before = page.kpis()
    page.upload(statement(*APRIL))
    assert numbers(page.said("success")) == [0, 3], "0 added, 3 skipped"
    assert page.kpis() == before
    assert len(stored(page.db)) == len(ROWS) + 3


def test_unreadable_rows_are_left_out_and_their_lines_are_named(open_page):
    page = open_page().upload(
        statement(APRIL[0], ("31/04/2025", "BAD DATE", "1", "", ""), APRIL[1],
                  ("08/04/2025", "BAD AMOUNT", "1,2", "", ""), APRIL[2])
    )
    assert numbers(page.said("success")) == [3, 0]
    told = [w.value for w in page.at.warning if "line" in w.value]
    assert len(told) == 1
    assert numbers(told[0]) == [2, 3, 5], "2 rows, on lines 3 and 5"
    names = {description for _, _, description in stored(page.db)}
    assert "KOUFU" in names and not {"BAD DATE", "BAD AMOUNT"} & names


def test_a_long_list_of_unreadable_lines_is_counted_in_full(open_page):
    bad = [("nope", f"BAD {i}", "1", "", "") for i in range(20)]
    page = open_page().upload(statement(APRIL[0], *bad))
    told = [w.value for w in page.at.warning if "line" in w.value]
    count, *lines = numbers(told[0])
    assert count == 20
    if len(lines) < 20:   # the message names the first lines "and N more"
        assert len(lines[:-1]) + lines.pop() == 20
    assert lines == list(range(3, 3 + len(lines)))


@pytest.mark.parametrize(
    "content",
    [b"", b"hello world", b"name,age\nAlex,30\n", statement(), bytes(range(256)),
     statement(("nope", "A", "1", "", ""))],
    ids=["empty", "words", "other csv", "heading only", "binary", "no readable rows"],
)
def test_a_file_that_is_no_statement_is_refused_with_a_reason(open_page, content):
    page = open_page()
    before = page.kpis(), stored(page.db)
    page.upload(content)
    assert len(page.said("error")) > 20
    assert not numbers(page.said("success"))
    assert (page.kpis(), stored(page.db)) == before


def test_after_a_refused_file_a_good_one_still_works(open_page):
    page = open_page().upload(b"hello world").upload(statement(*APRIL))
    assert numbers(page.said("success")) == [3, 0]
    assert not page.said("error")


def test_an_upload_that_fails_halfway_leaves_nothing_behind(open_page):
    page = open_page()
    before = stored(page.db), query(page.db, "SELECT name FROM Merchants")
    conn = connect(page.db)
    conn.execute(
        "CREATE TRIGGER stop BEFORE INSERT ON Transactions WHEN NEW.description LIKE 'SHELL%' "
        "BEGIN SELECT RAISE(ABORT, 'disk full'); END"
    )
    conn.commit()
    page.upload(statement(*APRIL))
    assert page.said("error"), "the owner must hear that it failed"
    assert not numbers(page.said("success"))
    assert (stored(page.db), query(page.db, "SELECT name FROM Merchants")) == before

    conn.execute("DROP TRIGGER stop")
    conn.commit()
    conn.close()
    page.upload(statement(*APRIL))
    assert numbers(page.said("success")) == [3, 0]


def test_only_csv_files_can_be_chosen(open_page):
    page = open_page()
    assert [t.strip(".") for t in page.at.file_uploader[0].allowed_type] == ["csv"]


# ── unusual databases ───────────────────────────────────────────────────────

def test_a_database_without_transactions_gets_an_explanation(open_page):
    make_db(open_page.db)
    conn = connect(open_page.db)
    conn.execute("DELETE FROM Transactions")
    conn.commit()
    conn.close()
    page = open_page()
    assert "no transactions" in page.said("error")


def test_a_database_from_before_budgets_existed_still_opens(open_page):
    make_db(open_page.db)
    conn = connect(open_page.db)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    conn.close()
    page = open_page()
    assert page.kpi("Total Spent") == "SGD 464.75"
    assert page.chart("budget").totals("actual") == SPENDING


def test_the_sample_statement_can_be_uploaded_onto_itself(open_page):
    page = open_page(sample=True).upload(SAMPLE.read_bytes())
    assert numbers(page.said("success")) == [0, 13]
    assert len(stored(page.db)) == 13
