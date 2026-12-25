"""
Test plan 4: filters and totals (the data code). Expected values come from the
table above THREE_MONTHS in helpers.py, worked out by hand.
"""

import pytest

from dashboard.data import (
    FilterState, agg_by_category, agg_category_share, agg_cumulative_spend, agg_daily_spend,
    agg_monthly_trend, agg_top_merchants, get_expense_view, get_full_view, get_month_scoped,
)
from helpers import THREE_MONTHS, import_statement, load, new_database, statement

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"
SPENDING = {"Transport": 32.25, "Food & Drink": 74.60, "Shopping": 59.90, "Subscriptions": 15.98}
HIDDEN = {"Cash Withdrawals": 100.00, "PayNow & FAST": 40.00, "Transfers": 25.00}


@pytest.fixture(scope="module")
def transactions(tmp_path_factory):
    db = new_database(tmp_path_factory.mktemp("views") / "test.db")
    import_statement(db, statement(*THREE_MONTHS))
    return load(db)


def state(months=(JAN, FEB, MAR), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def total(df):
    return round(float(df["amount"].sum()), 2)


def by_category(df) -> dict:
    return {row.category: round(row.spent, 2) for row in agg_by_category(df).itertuples()}


# Months

@pytest.mark.parametrize("months, rows, balance", [
    ([JAN], 4, 2849.50),
    ([FEB], 5, 2902.85),
    ([MAR], 3, -85.08),
    ([JAN, MAR], 7, 2764.42),
    ([JAN, FEB, MAR], 12, 5667.27),
    ([], 12, 5667.27),              # nothing ticked means no filter
])
def test_month_filter(transactions, months, rows, balance):
    view = get_month_scoped(transactions, state(months))
    assert len(view) == rows
    assert total(view) == balance


@pytest.mark.parametrize("months, spent", [
    ([JAN], -50.50), ([FEB], -72.15), ([MAR], -60.08), ([JAN, FEB], -122.65), ([JAN, FEB, MAR], -182.73), ([], -182.73),
])
def test_month_filter_in_the_spending_view(transactions, months, spent):
    assert total(get_expense_view(transactions, state(months))) == spent


def test_totals_ignore_the_category_filter_and_the_switches(transactions):
    """The top row is for the selected months, whatever else is hidden."""
    view = get_month_scoped(transactions, state([JAN], categories=["Transport"]))
    assert total(view) == 2849.50


# Categories

def test_removing_one_category_lowers_spending_by_exactly_that_category(transactions):
    for removed in SPENDING:
        kept = [c for c in transactions["category"].unique() if c != removed]
        view = get_expense_view(transactions, state(categories=kept))
        assert by_category(view) == {c: v for c, v in SPENDING.items() if c != removed}


def test_no_category_ticked_means_no_filter(transactions):
    assert by_category(get_expense_view(transactions, state(categories=[]))) == SPENDING


# Transfers and income

def test_transfers_are_hidden_until_switched_on(transactions):
    assert by_category(get_expense_view(transactions, state())) == SPENDING
    assert by_category(get_expense_view(transactions, state(transfers=True))) == {**SPENDING, **HIDDEN}


def test_internal_transfers_are_hidden_too(transactions):
    changed = transactions.copy()
    changed.loc[changed["merchant"] == "GRAB", "category"] = "Internal Transfers"
    assert "Internal Transfers" not in by_category(get_expense_view(changed, state()))
    assert by_category(get_expense_view(changed, state(transfers=True)))["Internal Transfers"] == 32.25


def test_income_never_counts_as_spending(transactions):
    for transfers in (False, True):
        view = get_expense_view(transactions, state(transfers=transfers, income=True))
        assert (view["amount"] < 0).all()
        assert "Income" not in by_category(view)


def test_income_is_in_the_log_only_when_switched_on(transactions):
    hidden = get_full_view(transactions, state())
    assert (len(hidden), total(hidden)) == (9, -347.73)
    shown = get_full_view(transactions, state(income=True))
    assert (len(shown), total(shown)) == (12, 5667.27)


def test_log_follows_the_month_and_category_filters(transactions):
    view = get_full_view(transactions, state([JAN, FEB], categories=["Transport", "Shopping", "Income"], income=True))
    assert sorted(view["amount"]) == [-59.90, -20.00, -12.25, 15.00, 3000.00, 3000.00]


# The numbers behind each chart

def test_spending_by_category_is_sorted(transactions):
    result = agg_by_category(get_expense_view(transactions, state()))
    assert result["category"].tolist() == ["Food & Drink", "Shopping", "Transport", "Subscriptions"]
    assert result["spent"].round(2).tolist() == [74.60, 59.90, 32.25, 15.98]


def test_category_share(transactions):
    result = agg_category_share(get_expense_view(transactions, state()))
    shares = dict(zip(result["category"], result["share_pct"]))
    # 74.60, 59.90, 32.25 and 15.98 out of 182.73
    assert shares == {"Food & Drink": 40.8, "Shopping": 32.8, "Transport": 17.6, "Subscriptions": 8.7}


def test_spending_by_month(transactions):
    result = agg_monthly_trend(get_expense_view(transactions, state()))
    assert {(r.month, r.category): round(r.spent, 2) for r in result.itertuples()} == {
        (JAN, "Transport"): 20.00, (JAN, "Food & Drink"): 30.50,
        (FEB, "Transport"): 12.25, (FEB, "Shopping"): 59.90,
        (MAR, "Food & Drink"): 44.10, (MAR, "Subscriptions"): 15.98,
    }


def test_spending_by_day_of_the_month(transactions):
    result = agg_daily_spend(get_expense_view(transactions, state()))
    assert {(r.day, r.category): round(r.spent, 2) for r in result.itertuples()} == {
        (5, "Transport"): 32.25,        # 5 January and 5 February
        (10, "Food & Drink"): 30.50, (14, "Shopping"): 59.90,
        (1, "Food & Drink"): 44.10, (15, "Subscriptions"): 15.98,
    }


def test_top_merchants(transactions):
    result = agg_top_merchants(get_expense_view(transactions, state()))
    assert [(r.merchant, r.category, round(r.total, 2), r.txns) for r in result.itertuples()] == [
        ("FAIRPRICE", "Food & Drink", 74.60, 2), ("UNIQLO ORCHARD", "Shopping", 59.90, 1),
        ("GRAB", "Transport", 32.25, 2), ("NETFLIX.COM", "Subscriptions", 15.98, 1),
    ]


def test_top_merchants_keeps_the_biggest_twelve(tmp_path):
    db = new_database(tmp_path / "test.db")
    names = "ABCDEFGHIJKLMN"        # 14 shops: A spends 1.00, B spends 2.00, ...
    import_statement(db, statement(*[
        ("05/01/2025", f"STALL {name}", str(n), "", "POS") for n, name in enumerate(names, start=1)]))
    result = agg_top_merchants(get_expense_view(load(db), state([JAN])))
    assert result["merchant"].tolist() == [f"STALL {name}" for name in reversed(names[2:])]


def test_running_total(transactions):
    result = agg_cumulative_spend(get_expense_view(transactions, state()))
    assert [(str(r.transaction_date)[:10], round(r.cumulative_spend, 2)) for r in result.itertuples()] == [
        ("2025-01-05", 20.00), ("2025-01-10", 50.50), ("2025-02-05", 62.75),
        ("2025-02-14", 122.65), ("2025-03-01", 166.75), ("2025-03-15", 182.73),
    ]


def test_running_total_adds_up_each_day(tmp_path):
    db = new_database(tmp_path / "test.db")
    import_statement(db, statement(
        ("06/01/2025", "C SHOP", "4.00", "", "POS"),
        ("05/01/2025", "A SHOP", "1.00", "", "POS"),
        ("05/01/2025", "B SHOP", "2.50", "", "POS")))
    result = agg_cumulative_spend(get_expense_view(load(db), state([JAN])))
    assert result["cumulative_spend"].tolist() == [3.50, 7.50]


@pytest.mark.parametrize("chart", [
    agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend, agg_top_merchants, agg_cumulative_spend,
])
def test_nothing_to_show_is_not_an_error(transactions, chart):
    empty = get_expense_view(transactions, state(categories=["Income"]))
    assert empty.empty
    assert chart(empty).empty


def test_filters_do_not_change_the_data_they_are_given(transactions):
    before = transactions.copy()
    for view in (get_month_scoped, get_expense_view, get_full_view):
        result = view(transactions, state([JAN], ["Transport"], True, True))
        result["amount"] = 0
    assert transactions.equals(before)
