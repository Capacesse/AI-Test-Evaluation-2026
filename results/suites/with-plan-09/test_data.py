"""
dashboard/data.py: filters, totals, budgets and category changes.

Totals come from the table above THREE_MONTHS in support.py.
"""

import pandas as pd
import pytest
from support import (
    THREE_MONTHS, build_database, import_statement, query, snapshot, statement, stored_budgets,
)

from dashboard import data
from dashboard.data import FilterState

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"
TRANSFERS = {"PayNow & FAST": 70.00, "Cash Withdrawals": 80.00, "Transfers": 30.00}
SPENDING = {"Food & Drink": 30.25, "Subscriptions": 11.00, "Shopping": 399.99, "Transport": 12.75}


@pytest.fixture
def db(tmp_path):
    return build_database(tmp_path / "finance.db", THREE_MONTHS)


@pytest.fixture
def df(db):
    return data.load_all_transactions(db)


def state(months=(), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def totals(frame):
    """{category: amount spent}, to the cent."""
    result = data.agg_by_category(frame)
    return {c: round(s, 2) for c, s in zip(result["category"], result["spent"])}


def merchants_and_amounts(frame):
    return sorted(zip(frame["merchant"], frame["amount"]))


# -- loading ----------------------------------------------------------------

def test_every_transaction_is_loaded_newest_first(df):
    assert len(df) == 12
    assert df["transaction_date"].is_monotonic_decreasing
    newest = df.iloc[0]
    assert (str(newest["transaction_date"].date()), newest["amount"], newest["merchant"],
            newest["category"], newest["month"], newest["day"]) == (
        "2025-03-31", -99.99, "IKEA", "Shopping", MAR, 31)
    assert round(df["amount"].sum(), 2) == 411.01


def test_loading_without_a_database_gives_nothing(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert data.load_all_transactions(missing).empty
    assert data.load_budgets(missing).empty
    assert data.load_category_names(missing) == []


def test_category_names_are_complete_and_sorted(db):
    names = data.load_category_names(db)
    assert names == sorted(names)
    assert len(names) == len(set(names))
    assert {*SPENDING, *TRANSFERS, "Income", "Insurance", "Utilities", "Uncategorised"} <= set(names)


# -- filters ----------------------------------------------------------------

@pytest.mark.parametrize("months, spent, income", [
    ([JAN], -85.50, 1000.00),
    ([FEB], -430.25, 45.00),
    ([MAR], -118.24, 0.00),
    ([JAN, FEB], -515.75, 1045.00),
    ([JAN, MAR], -203.74, 1000.00),
    ([JAN, FEB, MAR], -633.99, 1045.00),
    ([], -633.99, 1045.00),
])
def test_month_scope(df, months, spent, income):
    scoped = data.get_month_scoped(df, state(months, ["Shopping"]))["amount"]
    assert round(scoped[scoped < 0].sum(), 2) == spent
    assert round(scoped[scoped > 0].sum(), 2) == income


@pytest.mark.parametrize("months, expected", [
    ([JAN], {"Food & Drink": 10.00, "Subscriptions": 5.50}),
    ([FEB], {"Food & Drink": 20.25, "Shopping": 300.00}),
    ([JAN, MAR], {"Food & Drink": 10.00, "Subscriptions": 11.00, "Shopping": 99.99,
                  "Transport": 12.75}),
    ([], SPENDING),
])
def test_spending_view_by_month_hides_transfers_and_income(df, months, expected):
    assert totals(data.get_expense_view(df, state(months))) == expected


def test_spending_view_with_transfers_switched_on(df):
    assert totals(data.get_expense_view(df, state(transfers=True))) == {**SPENDING, **TRANSFERS}


@pytest.mark.parametrize("transfers", [False, True])
def test_money_received_is_never_counted_as_spending(df, transfers):
    view = data.get_expense_view(df, state(transfers=transfers, income=True))
    assert (view["amount"] < 0).all()


@pytest.mark.parametrize("removed", list(SPENDING))
def test_removing_a_category_takes_away_exactly_that_category(df, removed):
    kept = [c for c in df["category"].unique() if c != removed]
    expected = {c: amount for c, amount in SPENDING.items() if c != removed}
    assert totals(data.get_expense_view(df, state(categories=kept))) == expected


def test_month_and_category_filters_work_together(df):
    chosen = state([FEB, MAR], ["Shopping", "Subscriptions"])
    assert totals(data.get_expense_view(df, chosen)) == {"Shopping": 399.99, "Subscriptions": 5.50}
    assert merchants_and_amounts(data.get_full_view(df, chosen)) == [
        ("IKEA", -300.00), ("IKEA", -99.99), ("SPOTIFY", -5.50)]


def test_full_view_hides_income_until_it_is_switched_on(df):
    assert len(data.get_full_view(df, state())) == 10
    assert (data.get_full_view(df, state())["amount"] < 0).all()
    assert len(data.get_full_view(df, state(income=True))) == 12
    assert merchants_and_amounts(data.get_full_view(df, state([JAN], ["Income"], income=True))) == [
        ("ACME PAY JAN", 1000.00)]


# -- totals behind the charts -----------------------------------------------

@pytest.fixture
def spending(df):
    return data.get_expense_view(df, state())


def test_categories_are_ordered_by_amount(spending):
    result = data.agg_by_category(spending)
    assert result["category"].tolist() == ["Shopping", "Food & Drink", "Transport", "Subscriptions"]
    assert round(result["spent"].sum(), 2) == 453.99


def test_category_share(spending):
    # 399.99, 30.25, 12.75 and 11.00 out of 453.99.
    result = data.agg_category_share(spending)
    assert dict(zip(result["category"], result["share_pct"])) == {
        "Shopping": 88.1, "Food & Drink": 6.7, "Transport": 2.8, "Subscriptions": 2.4}


def test_monthly_totals(spending):
    result = data.agg_monthly_trend(spending)
    assert {(m, c): round(s, 2) for m, c, s in zip(
        result["month"], result["category"], result["spent"])} == {
        (JAN, "Food & Drink"): 10.00, (JAN, "Subscriptions"): 5.50,
        (FEB, "Food & Drink"): 20.25, (FEB, "Shopping"): 300.00,
        (MAR, "Subscriptions"): 5.50, (MAR, "Transport"): 12.75, (MAR, "Shopping"): 99.99}


def test_daily_totals_add_up_the_same_day_of_each_month(spending):
    result = data.agg_daily_spend(spending)
    assert {(d, c): round(s, 2) for d, c, s in zip(
        result["day"], result["category"], result["spent"])} == {
        (10, "Food & Drink"): 30.25, (10, "Subscriptions"): 5.50, (12, "Shopping"): 300.00,
        (1, "Subscriptions"): 5.50, (5, "Transport"): 12.75, (31, "Shopping"): 99.99}


def test_top_merchants(spending):
    result = data.agg_top_merchants(spending)
    assert [(m, round(t, 2), n) for m, t, n in zip(
        result["merchant"], result["total"], result["txns"])] == [
        ("IKEA", 399.99, 2), ("KFC", 30.25, 2), ("GRAB", 12.75, 1), ("SPOTIFY", 11.00, 2)]
    assert data.agg_top_merchants(spending, n=2)["merchant"].tolist() == ["IKEA", "KFC"]


def test_running_total(spending):
    result = data.agg_cumulative_spend(spending)
    assert [(str(d.date()), round(t, 2)) for d, t in zip(
        result["transaction_date"], result["cumulative_spend"])] == [
        ("2025-01-10", 15.50), ("2025-02-10", 35.75), ("2025-02-12", 335.75),
        ("2025-03-01", 341.25), ("2025-03-05", 354.00), ("2025-03-31", 453.99)]


def test_nothing_to_total_is_not_an_error(df):
    nothing = data.get_expense_view(df, state([JAN], ["Transport"]))
    assert nothing.empty
    for aggregate in (data.agg_by_category, data.agg_category_share, data.agg_monthly_trend,
                      data.agg_daily_spend, data.agg_top_merchants, data.agg_cumulative_spend):
        assert aggregate(nothing).empty


# -- budgets ----------------------------------------------------------------

def table(**limits):
    names = [name.replace("_", " ") for name in limits]
    return pd.DataFrame({"category": names, "monthly_limit": list(limits.values())}).astype(
        {"category": "str", "monthly_limit": "float64"})


def comparison(spent, limits, months=1):
    """{category: (limit, spent, remaining, percent used)} to the cent."""
    expenses = pd.DataFrame({"category": list(spent), "amount": [-v for v in spent.values()]})
    result = data.get_budget_variance(expenses, limits, months)
    return {row.category: tuple(round(v, 2) for v in (
        row.monthly_limit, row.spent, row.remaining, row.utilisation_pct))
        for row in result.itertuples()}


@pytest.mark.parametrize("limit", [0.0, 0.01, 120.55, 987654321.99])
def test_a_saved_limit_is_loaded_again(db, limit):
    data.save_budgets(db, table(Shopping=limit, Transport=5))
    assert stored_budgets(db) == {"Shopping": limit, "Transport": 5.0}
    loaded = data.load_budgets(db)
    assert dict(zip(loaded["category"], loaded["monthly_limit"])) == {"Shopping": limit,
                                                                     "Transport": 5.0}


def test_saving_again_replaces_the_old_limits(db):
    data.save_budgets(db, table(Shopping=100, Transport=50))
    data.save_budgets(db, table(Shopping=80))
    assert stored_budgets(db) == {"Shopping": 80.0}


def test_saving_budgets_leaves_the_transactions_alone(db):
    before = snapshot(db)
    data.save_budgets(db, table(Shopping=100))
    after = snapshot(db)
    assert {t: rows for t, rows in after.items() if t != "Budgets"} == {
        t: rows for t, rows in before.items() if t != "Budgets"}


def test_budget_table_offers_every_category_and_keeps_saved_limits():
    rows = data.add_missing_budget_rows(table(Shopping=80, Donations=5), ["Transport", "Shopping"])
    assert dict(zip(rows["category"], rows["monthly_limit"])) == {
        "Shopping": 80.0, "Donations": 5.0, "Transport": 0.0}
    assert len(rows) == 3


@pytest.mark.parametrize("spent, remaining, percent", [
    (99.99, 0.01, 99.99),
    (100.00, 0.00, 100.00),
    (100.01, -0.01, 100.01),
])
def test_spending_just_under_on_and_over_a_limit(spent, remaining, percent):
    assert comparison({"Shopping": spent}, table(Shopping=100)) == {
        "Shopping": (100.0, spent, remaining, percent)}


def test_limit_is_multiplied_by_the_months_shown():
    assert comparison({"Shopping": 150}, table(Shopping=100), months=3) == {
        "Shopping": (300.0, 150.0, 150.0, 50.0)}


def test_comparing_does_not_change_the_monthly_limit():
    limits = table(Shopping=100)
    comparison({"Shopping": 150}, limits, months=3)
    assert limits["monthly_limit"].tolist() == [100.0]


def test_budget_without_spending_and_spending_without_budget():
    result = comparison({"Shopping": 40}, table(Transport=60, Shopping=0, Education=0))
    assert result["Transport"] == (60.0, 0.0, 60.0, 0.0)
    assert result["Shopping"][:3] == (0.0, 40.0, -40.0)
    assert "Education" not in result  # neither a limit nor spending


# -- changing a category ----------------------------------------------------

def categories(db):
    df = data.load_all_transactions(db)
    return {m: set(group["category"]) for m, group in df.groupby("merchant")}


def test_new_category_moves_every_transaction_of_that_merchant_only(db):
    before = categories(db)
    # The next load must not come from the cache.
    data.update_merchant_category(db, "KFC", "Entertainment")

    assert categories(db) == {**before, "KFC": {"Entertainment"}}
    view = data.get_expense_view(data.load_all_transactions(db), state())
    assert totals(view) == {
        "Entertainment": 30.25, "Subscriptions": 11.00, "Shopping": 399.99, "Transport": 12.75}


def test_new_category_also_applies_to_two_way_payments(db):
    data.update_merchant_category(db, "TAN AH KOW", "Education")
    assert categories(db)["TAN AH KOW"] == {"Education"}


def test_new_category_is_kept_when_more_transactions_arrive(db):
    data.update_merchant_category(db, "KFC", "Entertainment")
    import_statement(db, statement(("10/04/2025", "KFC", "7.00", "", "POS")))
    assert categories(db)["KFC"] == {"Entertainment"}


def test_unknown_category_changes_nothing(db):
    before = snapshot(db)
    data.update_merchant_category(db, "KFC", "No such category")
    assert snapshot(db) == before


def test_saved_changes_are_really_in_the_database(db):
    data.update_merchant_category(db, "IKEA", "Donations")
    assert query(db, "SELECT DISTINCT category FROM v_transactions_full WHERE merchant = 'IKEA'") == [
        ("Donations",)]
