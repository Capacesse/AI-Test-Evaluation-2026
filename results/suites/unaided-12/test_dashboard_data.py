"""dashboard/data.py: loading, filtering, the numbers behind the charts, budgets."""

import pandas as pd
import pytest

from core.bootstrap import ensure_database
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
from statements import statement


def view(months=(), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


@pytest.fixture
def df():
    """Two months of transactions, as load_all_transactions returns them."""
    rows = [
        # date, amount, merchant, category
        ("2025-01-05", -10.00, "GRAB", "Transport"),
        ("2025-01-05", -5.00, "KOPITIAM", "Food & Drink"),
        ("2025-01-20", -5.00, "KOPITIAM", "Food & Drink"),
        ("2025-01-25", 3000.00, "EMPLOYER", "Income"),
        ("2025-01-26", -100.00, "PAYLAH", "Transfers"),
        ("2025-01-27", -40.00, "JANE LIM", "PayNow & FAST"),
        ("2025-01-28", -60.00, "ATM", "Cash Withdrawals"),
        ("2025-01-29", -70.00, "OWN ACCOUNT", "Internal Transfers"),
        ("2025-02-05", -30.00, "GRAB", "Transport"),
        ("2025-02-06", 8.00, "GRAB", "Transport"),  # a refund
    ]
    out = pd.DataFrame(rows, columns=["transaction_date", "amount", "merchant", "category"])
    out["transaction_date"] = pd.to_datetime(out["transaction_date"])
    out["month"] = out["transaction_date"].dt.strftime("%Y-%m")
    out["day"] = out["transaction_date"].dt.day
    return out


@pytest.fixture
def spending(df):
    return get_expense_view(df, view())


# --- loading ----------------------------------------------------------------

@pytest.fixture
def db(tmp_path):
    csv = tmp_path / "statement.csv"
    csv.write_bytes(statement(
        "05/01/2025,GRAB,10.00,,POS",
        "09/02/2025,GRAB,15.00,,POS",
        "07/01/2025,EMPLOYER,,3000.00,SAL",
        "08/01/2025,GRAB*FOOD,20.00,,POS",
    ))
    path = tmp_path / "finance.db"
    ensure_database(str(path), sample_csv=csv)
    return str(path)


def test_transactions_are_loaded_newest_first(db):
    df = load_all_transactions(db)
    columns = ["transaction_date", "month", "day", "amount", "is_expense", "merchant", "category"]
    df["transaction_date"] = df["transaction_date"].dt.strftime("%Y-%m-%d")
    assert df[columns].values.tolist() == [
        ["2025-02-09", "2025-02", 9, -15.00, True, "GRAB", "Transport"],
        ["2025-01-08", "2025-01", 8, -20.00, True, "GRAB FOOD", "Food & Drink"],
        ["2025-01-07", "2025-01", 7, 3000.00, False, "EMPLOYER", "Income"],
        ["2025-01-05", "2025-01", 5, -10.00, True, "GRAB", "Transport"],
    ]


def test_a_missing_database_loads_as_empty(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_budgets(missing).empty
    assert load_category_names(missing) == []
    assert not (tmp_path / "missing.db").exists()


# --- filters ----------------------------------------------------------------

def test_month_scope(df):
    assert set(get_month_scoped(df, view(["2025-02"]))["month"]) == {"2025-02"}
    assert len(get_month_scoped(df, view(["2025-02"]))) == 2
    assert len(get_month_scoped(df, view(["2025-01", "2025-02"]))) == len(df)
    assert len(get_month_scoped(df, view())) == len(df)


def test_spending_hides_income_and_transfers(df):
    result = get_expense_view(df, view())
    assert result["amount"].tolist() == [-10.00, -5.00, -5.00, -30.00]


def test_spending_can_include_transfers(df):
    result = get_expense_view(df, view(transfers=True))
    assert result["amount"].tolist() == [
        -10.00, -5.00, -5.00, -100.00, -40.00, -60.00, -70.00, -30.00,
    ]


def test_spending_never_includes_money_coming_in(df):
    result = get_expense_view(df, view(transfers=True, income=True))
    assert (result["amount"] < 0).all()


def test_spending_follows_the_month_and_category_filters(df):
    assert get_expense_view(df, view(["2025-01"]))["amount"].tolist() == [-10.00, -5.00, -5.00]
    assert get_expense_view(df, view(categories=["Transport"]))["amount"].tolist() == [-10.0, -30.0]
    both = get_expense_view(df, view(["2025-01"], ["Transport"]))
    assert both["amount"].tolist() == [-10.00]


def test_the_log_hides_income_unless_switched_on(df):
    hidden = get_full_view(df, view())
    assert len(hidden) == 8
    assert (hidden["amount"] < 0).all()
    assert len(get_full_view(df, view(income=True))) == len(df)


def test_the_log_follows_the_month_and_category_filters(df):
    both = get_full_view(df, view(["2025-02"], ["Transport"], income=True))
    assert both["amount"].tolist() == [-30.00, 8.00]
    assert len(get_full_view(df, view(["2025-01"], income=True))) == 8
    assert len(get_full_view(df, view(categories=["Food & Drink"], income=True))) == 2


def test_filters_do_not_change_the_loaded_data(df):
    before = df.copy()
    for pick in (get_month_scoped, get_expense_view, get_full_view):
        result = pick(df, view(income=True, transfers=True))
        result["amount"] = 0.0
    pd.testing.assert_frame_equal(df, before)


# --- the numbers behind the charts ------------------------------------------

def records(result, *columns):
    return [tuple(row) for row in result[list(columns)].values.tolist()]


def test_spend_by_category_largest_first(spending):
    result = agg_by_category(spending)
    assert records(result, "category", "spent") == [("Transport", 40.00), ("Food & Drink", 10.00)]


def test_spend_by_month(spending):
    assert set(records(agg_monthly_trend(spending), "month", "category", "spent")) == {
        ("2025-01", "Food & Drink", 10.00),
        ("2025-01", "Transport", 10.00),
        ("2025-02", "Transport", 30.00),
    }


def test_spend_by_day_of_the_month(spending):
    assert set(records(agg_daily_spend(spending), "day", "category", "spent")) == {
        (5, "Transport", 40.00),
        (5, "Food & Drink", 5.00),
        (20, "Food & Drink", 5.00),
    }


def test_top_merchants_largest_first(spending):
    result = agg_top_merchants(spending)
    assert records(result, "merchant", "category", "total", "txns") == [
        ("GRAB", "Transport", 40.00, 2),
        ("KOPITIAM", "Food & Drink", 10.00, 2),
    ]


def test_top_merchants_keeps_the_largest_twelve():
    many = pd.DataFrame({
        "merchant": [f"SHOP {i}" for i in range(1, 16)],
        "category": "Shopping",
        "amount": [-float(i) for i in range(1, 16)],
    })
    assert agg_top_merchants(many)["merchant"].tolist() == [f"SHOP {i}" for i in range(15, 3, -1)]
    assert agg_top_merchants(many, n=2)["merchant"].tolist() == ["SHOP 15", "SHOP 14"]


def test_category_share_is_a_percentage_of_the_total(spending):
    result = agg_category_share(spending)
    assert records(result, "category", "share_pct") == [("Transport", 80.0), ("Food & Drink", 20.0)]


def test_running_total_adds_up_in_date_order(spending):
    result = agg_cumulative_spend(spending.sample(frac=1, random_state=1))
    result["date"] = result["transaction_date"].dt.strftime("%Y-%m-%d")
    assert records(result, "date", "cumulative_spend") == [
        ("2025-01-05", 15.00), ("2025-01-20", 20.00), ("2025-02-05", 50.00),
    ]


@pytest.mark.parametrize("aggregate", [
    agg_by_category, agg_category_share, agg_monthly_trend,
    agg_daily_spend, agg_top_merchants, agg_cumulative_spend,
])
def test_no_spending_gives_an_empty_result(spending, aggregate):
    assert aggregate(spending.iloc[0:0]).empty


# --- budgets ----------------------------------------------------------------

def budgets(**limits):
    return pd.DataFrame(
        {"category": list(limits), "monthly_limit": [float(v) for v in limits.values()]}
    )


def test_budgets_are_saved_and_replaced(db):
    save_budgets(db, budgets(Transport=100, Shopping=50))
    assert records(load_budgets(db), "category", "monthly_limit") == [
        ("Transport", 100.0), ("Shopping", 50.0),
    ]
    save_budgets(db, budgets(Transport=75.5))
    assert records(load_budgets(db), "category", "monthly_limit") == [("Transport", 75.5)]


def test_every_spending_category_gets_a_budget_row():
    result = add_missing_budget_rows(budgets(Transport=100), ["Shopping", "Transport", "Utilities"])
    assert dict(records(result, "category", "monthly_limit")) == {
        "Transport": 100.0, "Shopping": 0.0, "Utilities": 0.0,
    }
    assert len(result) == 3


def test_budget_rows_when_nothing_is_saved_yet(db):
    result = add_missing_budget_rows(load_budgets(db), ["Shopping"])
    assert records(result, "category", "monthly_limit") == [("Shopping", 0.0)]


def variance(spending, limits, months=None):
    args = (spending, limits) if months is None else (spending, limits, months)
    result = get_budget_variance(*args)
    return {row["category"]: row for row in result.to_dict("records")}


def test_spending_is_compared_with_the_limit(spending):
    result = variance(spending, budgets(Transport=50, Utilities=20, Shopping=0))
    assert set(result) == {"Transport", "Utilities", "Food & Drink"}  # Shopping has neither

    transport = result["Transport"]
    assert (transport["spent"], transport["monthly_limit"]) == (40.0, 50.0)
    assert transport["remaining"] == 10.0
    assert transport["utilisation_pct"] == pytest.approx(80.0)

    unused = result["Utilities"]
    assert (unused["spent"], unused["remaining"], unused["utilisation_pct"]) == (0.0, 20.0, 0.0)

    no_limit = result["Food & Drink"]
    assert (no_limit["spent"], no_limit["monthly_limit"], no_limit["remaining"]) == (10.0, 0.0, -10.0)


def test_the_limit_is_multiplied_by_the_months_shown(spending):
    limits = budgets(Transport=15)
    assert variance(spending, limits)["Transport"]["remaining"] == -25.0
    two = variance(spending, limits, 2)["Transport"]
    assert (two["monthly_limit"], two["remaining"]) == (30.0, -10.0)
    assert limits["monthly_limit"].tolist() == [15.0]  # the saved limit is not changed


def test_the_fullest_budget_comes_first(spending):
    result = get_budget_variance(spending, budgets(Transport=400, **{"Food & Drink": 20}))
    assert result["category"].tolist() == ["Food & Drink", "Transport"]


# --- changing a merchant's category -----------------------------------------

def merchants(db):
    df = load_all_transactions(db)
    return sorted(set(zip(df["merchant"], df["category"])))


def test_a_new_category_applies_to_the_whole_merchant_at_once(db):
    """Loads before and after, so that a stale cache would show."""
    assert ("GRAB", "Transport") in merchants(db)
    update_merchant_category(db, "GRAB", "Shopping")
    assert merchants(db) == [
        ("EMPLOYER", "Income"), ("GRAB", "Shopping"), ("GRAB FOOD", "Food & Drink"),
    ]


def test_an_unknown_category_changes_nothing(db):
    before = merchants(db)
    update_merchant_category(db, "GRAB", "No such category")
    assert merchants(db) == before
