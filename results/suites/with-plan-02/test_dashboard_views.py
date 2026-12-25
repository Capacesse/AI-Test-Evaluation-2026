"""The running dashboard: totals, filters, charts, searching and exporting. Nothing is saved here."""

import pytest

from helpers import CHART_TITLES, THREE_MONTHS, Dashboard, check, new_database, running_dashboard

MONTHS, CATEGORIES = "Month(s)", "Categories"
TRANSFERS, INCOME = "Include Transfers", "Include Income"

SPENDING = {
    "Shopping": 60.00, "Food & Drink": 51.25, "Transport": 25.25, "Subscriptions": 9.99,
    "Uncategorised": 5.00,
}


@pytest.fixture(scope="module")
def sample_url(tmp_path_factory):
    with running_dashboard(tmp_path_factory.mktemp("sample") / "finance.db") as url:
        yield url


@pytest.fixture(scope="module")
def three_months_url(tmp_path_factory):
    db = new_database(tmp_path_factory.mktemp("months") / "finance.db", *THREE_MONTHS)
    with running_dashboard(db) as url:
        yield url


@pytest.fixture
def sample(page, sample_url):
    """The dashboard with the sample file."""
    return Dashboard(page, sample_url)


@pytest.fixture
def months(page, three_months_url):
    """The dashboard with THREE_MONTHS."""
    return Dashboard(page, three_months_url)


def values(series, by="x", value="y") -> dict:
    return {k: round(v, 2) for k, v in zip(series[by], series[value], strict=True)}


def added_up(chart, by="x", value="y") -> dict:
    """The totals of a stacked chart, whatever the colours."""
    totals = {}
    for series in chart["series"]:
        for k, v in zip(series[by], series[value], strict=True):
            totals[k] = round(totals.get(k, 0) + v, 2)
    return totals


# ---------------------------------------------------------------- top row

def test_the_top_row_matches_the_sample_file_to_the_cent(sample):
    # 45.30 + 9.99 + 14.20 + 18.50 + 50.00 + 23.10 + 15.98 + 200.00 + 3.98 + 145.00 + 22.40
    assert sample.metric("Total Spent") == "SGD 548.45"
    # 3500.00 + 1.20
    assert sample.metric("Total Income") == "SGD 3,501.20"
    assert sample.metric("Net Flow") == "SGD 2,952.75"
    # 11 merchants were paid, but PayLah! and the ATM are transfers.
    assert sample.metric("Unique Merchants") == "9"
    assert sample.expense_count() == 9
    assert "All transactions are categorised" in sample.messages()


def test_months_all_several_one_and_none(months):
    def shown():
        income = {s["name"]: values(s) for s in months.chart("income")["series"]}
        return months.top_row(), months.expense_count(), set(income["Spend"])

    everything = ((291.49, 3025.00, 2733.51, 5), 7, {"2025-01", "2025-02", "2025-03"})
    assert months.selected(MONTHS) == ["2025-01", "2025-02", "2025-03"]
    assert shown() == everything

    months.unselect(MONTHS, "2025-02")
    check(shown, ((116.24, 3000.00, 2883.76, 4), 5, {"2025-01", "2025-03"}))

    months.unselect(MONTHS, "2025-01")
    check(shown, ((45.74, 0.00, -45.74, 3), 3, {"2025-03"}))

    months.unselect(MONTHS, "2025-03")  # no month chosen means no month filter
    check(shown, everything)

    months.select(MONTHS, "2025-02")
    check(shown, ((175.25, 25.00, -150.25, 2), 2, {"2025-02"}))


# ---------------------------------------------------------------- category filter

def test_removing_a_category_lowers_spending_by_exactly_that_category(months):
    check(months.spend_by_category, SPENDING)

    months.unselect(CATEGORIES, "Shopping")

    left = {c: v for c, v in SPENDING.items() if c != "Shopping"}
    check(months.spend_by_category, left)
    assert months.expense_count() == 6
    assert round(sum(added_up(months.chart("daily")).values()), 2) == 91.49
    assert months.chart("running")["series"][0]["y"][-1] == pytest.approx(91.49)
    # The top row still covers the whole months. Only its merchant count follows the filter.
    assert months.top_row() == (291.49, 3025.00, 2733.51, 4)


# ---------------------------------------------------------------- transfers and income

def test_transfers_and_income_are_hidden_until_switched_on(months):
    transfers = {"PayNow & FAST": 40.00, "Cash Withdrawals": 100.00}
    months.open_log()

    def shown():
        in_log = {row[3] for row in months.log()}
        return months.spend_by_category(), months.expense_count(), "Income" in in_log

    assert shown() == (SPENDING, 7, False)
    assert months.metric("Unique Merchants") == "5"

    months.toggle(TRANSFERS)
    check(shown, (SPENDING | transfers, 9, False))
    assert months.metric("Unique Merchants") == "7"

    months.toggle(INCOME)
    check(shown, (SPENDING | transfers, 9, True))
    assert [row[1:4] for row in months.log() if row[1] > 0] == [
        (3000.00, "ACME PAYROLL", "Income"), (25.00, "JOHN TAN", "Income"),
    ]

    months.toggle(TRANSFERS)
    check(shown, (SPENDING, 7, True))

    # None of this changes the top row, which counts all the money that moved.
    assert months.top_row() == (291.49, 3025.00, 2733.51, 5)


# ---------------------------------------------------------------- nothing to show

def test_filters_that_leave_nothing_to_show_are_not_an_error(months):
    months.open_log()

    months.select_only(CATEGORIES, "Income")

    check(months.expense_count, 0)
    assert months.spend_by_category() == {}
    assert len(months.charts()) == 7
    assert months.rows_shown() == 0
    assert (months.log(), months.export()) == ([], [])
    assert months.errors() == []

    # A month with income only, on top of that.
    months.toggle(INCOME)
    check(months.rows_shown, 2)


# ---------------------------------------------------------------- charts

def test_all_seven_charts_appear_with_the_right_numbers(months):
    assert "1 uncategorised transactions" in months.messages()  # the 5.00 at QXJ TRADING

    charts = months.charts()
    assert len(charts) == 7
    for title in CHART_TITLES.values():
        assert [c for c in charts if c["title"].startswith(title)], f"{title!r} is missing"

    assert months.spend_by_category() == SPENDING
    assert round(sum(SPENDING.values()), 2) == 151.49

    assert added_up(months.chart("share"), by="y", value="x") == {
        "Shopping": 39.6, "Food & Drink": 33.8, "Transport": 16.7, "Subscriptions": 6.6,
        "Uncategorised": 3.3,
    }
    assert months.budget_chart() == {c: (v, 0.0) for c, v in SPENDING.items()}
    assert {s["name"]: values(s) for s in months.chart("income")["series"]} == {
        "Income": {"2025-01": 3000.00, "2025-02": 25.00},
        "Spend": {"2025-01": 70.50, "2025-02": 175.25, "2025-03": 45.74},
    }
    assert added_up(months.chart("daily")) == {
        1: 30.75, 5: 25.25, 6: 20.50, 14: 60.00, 31: 14.99,
    }
    assert added_up(months.chart("merchants"), by="y", value="x") == {
        "ZARA ORCHARD": 60.00, "FAIRPRICE": 51.25, "GRAB": 25.25, "SPOTIFY": 9.99,
        "QXJ TRADING": 5.00,
    }
    running = values(months.chart("running")["series"][0])
    assert {str(day)[:10]: total for day, total in running.items()} == {
        "2025-01-05": 10.00, "2025-01-06": 30.50, "2025-02-05": 45.75, "2025-02-14": 105.75,
        "2025-03-01": 136.50, "2025-03-31": 151.49,
    }


# ---------------------------------------------------------------- searching and exporting the log

def test_searching(sample):
    sample.open_log()
    assert sample.rows_shown() == 11

    for text, merchants in [
        ("watson", ["WATSONS"]),                    # part of a name
        ("youtube premium", ["YOUTUBE PREMIUM"]),   # only in the cleaned name
        ("gpc-0000", ["GRAB"]),                     # only in the description
        ("NetFlix", ["NETFLIX.COM"]),               # any case
        ("fp*", ["FOOD PANDA"]),                    # a star is a star
        (".", ["NETFLIX.COM"]),                     # a dot is a dot
        ("singapore", ["FOOD PANDA", "SINGAPORE POWER SERVICES", "WATSONS"]),
        ("(", []),                                  # not an error
        ("grab|netflix", []),
        ("zzz", []),
    ]:
        sample.search(text)
        check(lambda: sorted(row[2] for row in sample.log()), merchants)
        assert sample.rows_shown() == len(merchants), f"searching for {text!r}"
        assert sample.export() == sample.log(), f"searching for {text!r}"

    sample.search("")
    check(sample.rows_shown, 11)


def test_the_export_holds_exactly_the_rows_on_screen(sample):
    sample.open_log()

    rows = sample.export()
    assert rows == sample.log()
    assert len(rows) == 11
    assert rows[0] == (
        "2025-01-02", -45.30, "FAIRPRICE", "Food & Drink", "POS",
        "FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000 000000",
    )

    sample.unselect(CATEGORIES, "Food & Drink", "Transport", "Transfers")
    check(sample.rows_shown, 6)
    assert sample.export() == sample.log() == [
        row for row in rows if row[3] not in ("Food & Drink", "Transport", "Transfers")
    ]

    # With income there are more rows than fit on the screen. They are exported all the same.
    sample.select(CATEGORIES, "Food & Drink", "Transport", "Transfers")
    sample.toggle(INCOME)
    check(sample.rows_shown, 13)
    everything = sample.export()
    assert len(everything) == 13
    assert [row for row in everything if row[1] < 0] == rows
    assert [row[1] for row in everything if row[1] > 0] == [3500.00, 1.20]
