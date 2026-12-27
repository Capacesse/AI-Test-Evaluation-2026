"""dashboard/data.py: what each view, chart and budget is calculated from.

The figures come from the TWO_MONTHS statement in helpers.py.
"""

import sqlite3
from contextlib import closing

import pandas as pd
import pytest

from helpers import TWO_MONTHS, category_of, new_database, query, statement

from dashboard.data import (
    FilterState,
    add_missing_budget_rows,
    agg_by_category,
    agg_category_share,
    agg_cumulative_spend,
    agg_daily_spend,
    agg_monthly_trend,
    agg_top_merchants,
    get_budget_variance,
    get_expense_view,
    get_full_view,
    get_month_scoped,
    load_all_transactions,
    load_budgets,
    load_category_names,
    save_budgets,
    update_merchant_category,
)

BOTH = ["2025-01", "2025-02"]


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db", TWO_MONTHS)


@pytest.fixture
def df(db):
    return load_all_transactions(db)


@pytest.fixture
def expenses(df):
    return get_expense_view(df, filters())


def filters(months=BOTH, categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(
        selected_months=list(months),
        selected_categories=list(categories),
        show_transfers=transfers,
        show_income=income,
    )


def merchants(table) -> list[str]:
    return sorted(table["merchant"])


def pairs(table, *columns) -> dict:
    """{key column(s): value} from a table, with the value rounded to cents."""
    *keys, value = columns
    labels = table[keys[0]] if len(keys) == 1 else zip(*(table[k] for k in keys))
    result = dict(zip(labels, table[value].astype(float).round(2)))
    assert len(result) == len(table), "a key appears twice"
    return result


def budgets(**limits) -> pd.DataFrame:
    return pd.DataFrame({
        "category": [name.replace("_", " ") for name in limits],
        "monthly_limit": [float(limit) for limit in limits.values()],
    })


# --- loading --------------------------------------------------------------------

def test_transactions_are_loaded_newest_first_with_month_and_day(df):
    assert len(df) == 11
    assert df["transaction_date"].is_monotonic_decreasing
    newest = df.iloc[0]
    assert (newest["merchant"], newest["amount"]) == ("CORNER STORE", -1234.50)
    assert (newest["month"], newest["day"]) == ("2025-02", 14)
    assert df["month"].value_counts().to_dict() == {"2025-01": 5, "2025-02": 6}


def test_one_person_can_be_income_and_paynow(df):
    john = df[df["merchant"] == "JOHN TAN"]
    assert pairs(john, "category", "amount") == {"Income": 45.00, "PayNow & FAST": -30.00}


def test_a_two_way_merchant_can_be_given_another_category(db):
    update_merchant_category(db, "JOHN TAN", "Education")
    df = load_all_transactions(db)
    assert set(df.loc[df["merchant"] == "JOHN TAN", "category"]) == {"Education"}


def test_nothing_is_loaded_when_there_is_no_database(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


def test_every_category_can_be_chosen(db):
    names = load_category_names(db)
    assert names == sorted(names)
    assert {
        "Food & Drink", "Transport", "Subscriptions", "Shopping", "Insurance", "Income",
        "PayNow & FAST", "Cash Withdrawals", "Uncategorised",
    } <= set(names)
    assert len(names) == len(set(names))


# --- filters --------------------------------------------------------------------

def test_month_scope_keeps_everything_in_the_selected_months(df):
    january = get_month_scoped(df, filters(months=["2025-01"]))
    assert merchants(january) == [
        "ATM CASH WITHDRAWAL", "FAIRPRICE", "GRAB", "SALARY CREDIT", "SPOTIFY",
    ]
    assert len(get_month_scoped(df, filters(months=BOTH))) == 11


def test_month_scope_ignores_the_category_filter(df):
    scope = get_month_scoped(df, filters(months=["2025-01"], categories=["Transport"]))
    assert len(scope) == 5


def test_spending_hides_transfers_and_income(expenses):
    assert merchants(expenses) == [
        "CORNER STORE", "FAIRPRICE", "FAIRPRICE", "GRAB", "MYSTERY PLACE", "SPOTIFY",
    ]


def test_spending_can_include_transfers_but_never_income(df):
    spending = get_expense_view(df, filters(transfers=True, income=True))
    assert len(spending) == 9
    assert {"ATM CASH WITHDRAWAL", "JOHN TAN", "TOP-UP TO PAYLAH!"} <= set(spending["merchant"])
    assert (spending["amount"] < 0).all()


def test_spending_follows_the_month_and_category_filters(df):
    assert merchants(get_expense_view(df, filters(months=["2025-01"]))) == [
        "FAIRPRICE", "GRAB", "SPOTIFY",
    ]
    chosen = filters(months=["2025-02"], categories=["Food & Drink", "Shopping"])
    assert merchants(get_expense_view(df, chosen)) == ["CORNER STORE", "FAIRPRICE"]


def test_the_log_shows_income_only_when_switched_on(df):
    hidden = get_full_view(df, filters())
    assert (hidden["amount"] < 0).all()
    assert {"FAIRPRICE", "SPOTIFY", "CORNER STORE"} <= set(hidden["merchant"])

    shown = get_full_view(df, filters(income=True))
    assert sorted(shown.loc[shown["amount"] > 0, "amount"]) == [45.00, 3000.00]


def test_the_log_follows_the_month_and_category_filters(df):
    chosen = filters(months=["2025-01"], categories=["Income", "Transport"], income=True)
    assert merchants(get_full_view(df, chosen)) == ["GRAB", "SALARY CREDIT"]


def test_views_do_not_change_the_loaded_table(df):
    before = df.copy()
    for view in (get_month_scoped, get_expense_view, get_full_view):
        result = view(df, filters())
        result["amount"] = 0.0
    pd.testing.assert_frame_equal(df, before)


# --- totals for the charts ----------------------------------------------------------

def test_spending_by_category(expenses):
    table = agg_by_category(expenses)
    assert pairs(table, "category", "spent") == {
        "Shopping": 1234.50, "Food & Drink": 100.25, "Transport": 15.50,
        "Uncategorised": 12.00, "Subscriptions": 9.90,
    }
    assert table["spent"].is_monotonic_decreasing


def test_category_shares(expenses):
    shares = pairs(agg_category_share(expenses), "category", "share_pct")
    assert shares == pytest.approx({
        "Shopping": 89.97, "Food & Drink": 7.31, "Transport": 1.13,
        "Uncategorised": 0.87, "Subscriptions": 0.72,
    }, abs=0.06)


def test_spending_by_month(expenses):
    assert pairs(agg_monthly_trend(expenses), "month", "category", "spent") == {
        ("2025-01", "Food & Drink"): 40.25,
        ("2025-01", "Subscriptions"): 9.90,
        ("2025-01", "Transport"): 15.50,
        ("2025-02", "Food & Drink"): 60.00,
        ("2025-02", "Shopping"): 1234.50,
        ("2025-02", "Uncategorised"): 12.00,
    }


def test_spending_by_day_of_the_month(expenses):
    assert pairs(agg_daily_spend(expenses), "day", "category", "spent") == {
        (5, "Food & Drink"): 100.25,
        (5, "Subscriptions"): 9.90,
        (5, "Uncategorised"): 12.00,
        (12, "Transport"): 15.50,
        (14, "Shopping"): 1234.50,
    }


def test_top_merchants(expenses):
    table = agg_top_merchants(expenses)
    assert table["merchant"].tolist() == [
        "CORNER STORE", "FAIRPRICE", "GRAB", "MYSTERY PLACE", "SPOTIFY",
    ]
    fairprice = table[table["merchant"] == "FAIRPRICE"].iloc[0]
    assert (fairprice["total"], fairprice["txns"]) == (100.25, 2)
    assert fairprice["category"] == "Food & Drink"


def test_equal_purchases_all_count_towards_a_merchant(tmp_path):
    coffee = "05/01/2025,COFFEE BEAN,5.00,,POS"
    db = new_database(tmp_path / "finance.db", statement(coffee, coffee))
    table = agg_top_merchants(get_expense_view(load_all_transactions(db), filters()))
    assert table[["merchant", "total", "txns"]].values.tolist() == [["COFFEE BEAN", 10.00, 2]]


def test_top_merchants_keeps_the_largest(expenses):
    table = agg_top_merchants(expenses, n=2)
    assert table["merchant"].tolist() == ["CORNER STORE", "FAIRPRICE"]


def test_running_total(expenses):
    table = agg_cumulative_spend(expenses)
    days = table["transaction_date"].dt.strftime("%Y-%m-%d")
    assert dict(zip(days, table["cumulative_spend"].round(2))) == {
        "2025-01-05": 50.15, "2025-01-12": 65.65, "2025-02-05": 137.65, "2025-02-14": 1372.15,
    }
    assert table["transaction_date"].is_monotonic_increasing


def test_totals_of_nothing_are_empty(df):
    nothing = get_expense_view(df, filters(categories=["Income"]))
    assert nothing.empty
    for total in (
        agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend,
        agg_top_merchants, agg_cumulative_spend,
    ):
        assert total(nothing).empty


# --- budgets ---------------------------------------------------------------------------

def test_a_new_database_has_no_budgets(db):
    table = load_budgets(db)
    assert table.empty
    assert {"category", "monthly_limit"} <= set(table.columns)


def test_budgets_are_stored(db):
    save_budgets(db, budgets(Transport=80, Shopping=120.50))
    assert pairs(load_budgets(db), "category", "monthly_limit") == {
        "Transport": 80.00, "Shopping": 120.50,
    }
    save_budgets(db, budgets(Transport=90, Shopping=120.50))
    assert pairs(load_budgets(db), "category", "monthly_limit") == {
        "Transport": 90.00, "Shopping": 120.50,
    }


def test_a_database_without_a_budget_table_has_no_budgets(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE Budgets")
        conn.commit()
    assert load_budgets(db).empty


def test_categories_without_a_budget_start_at_zero():
    table = add_missing_budget_rows(budgets(Transport=80), ["Shopping", "Transport"])
    assert pairs(table, "category", "monthly_limit") == {"Transport": 80.00, "Shopping": 0.00}

    empty = pd.DataFrame(columns=["category", "monthly_limit"])
    table = add_missing_budget_rows(empty, ["Shopping"])
    assert pairs(table, "category", "monthly_limit") == {"Shopping": 0.00}


@pytest.mark.parametrize("months, transport_limit, travel_limit", [
    (1, 10.00, 50.00),
    (2, 20.00, 100.00),
    (3, 30.00, 150.00),
])
def test_spending_is_compared_with_the_limit_for_the_months_shown(
    expenses, months, transport_limit, travel_limit
):
    limits = budgets(Transport=10, Travel=50, Unused=0)
    table = get_budget_variance(expenses, limits, months)
    assert pairs(table, "category", "monthly_limit") == {
        "Transport": transport_limit, "Travel": travel_limit,
        "Food & Drink": 0.00, "Shopping": 0.00, "Subscriptions": 0.00, "Uncategorised": 0.00,
    }
    assert pairs(table, "category", "spent") == {
        "Transport": 15.50, "Travel": 0.00,
        "Food & Drink": 100.25, "Shopping": 1234.50, "Subscriptions": 9.90, "Uncategorised": 12.00,
    }


def test_what_is_left_of_a_budget(expenses):
    table = get_budget_variance(expenses, budgets(Transport=10), 2).set_index("category")
    assert table.loc["Transport", "remaining"] == pytest.approx(4.50)
    assert table.loc["Transport", "utilisation_pct"] == pytest.approx(77.5)


def test_comparing_does_not_change_the_saved_limits(expenses):
    limits = budgets(Transport=10)
    get_budget_variance(expenses, limits, 3)
    assert limits["monthly_limit"].tolist() == [10.0]


# --- changing a merchant's category -------------------------------------------------------

def test_a_category_change_moves_every_transaction_of_that_merchant(db):
    load_all_transactions(db)    # a view that is already open must not go stale
    update_merchant_category(db, "FAIRPRICE", "Entertainment")

    df = load_all_transactions(db)
    moved = df[df["category"] == "Entertainment"]
    assert merchants(moved) == ["FAIRPRICE", "FAIRPRICE"]
    assert category_of(db, "SPOTIFY") == "Subscriptions"
    assert category_of(db, "CORNER STORE") == "Shopping"


def test_a_category_that_does_not_exist_changes_nothing(db):
    before = query(db, "SELECT * FROM Merchants")
    update_merchant_category(db, "FAIRPRICE", "No Such Category")
    assert query(db, "SELECT * FROM Merchants") == before


def test_a_merchant_name_with_a_quote_can_be_changed(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(
        "05/01/2025,MCDONALDS,5.00,,POS",
        "05/01/2025,CORNER STORE,5.00,,POS",
    ))
    update_merchant_category(db, "MCDONALD'S", "Entertainment")
    assert category_of(db, "MCDONALD'S") == "Entertainment"
    assert category_of(db, "CORNER STORE") == "Shopping"
