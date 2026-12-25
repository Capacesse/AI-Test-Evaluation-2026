"""The figures behind the dashboard: dashboard/data.py."""

import sqlite3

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


def table(*rows):
    """Transactions from (date, amount, merchant, category), as the app loads them."""
    df = pd.DataFrame(rows, columns=["transaction_date", "amount", "merchant", "category"])
    df["transaction_date"] = pd.to_datetime(df["transaction_date"])
    df["month"] = df["transaction_date"].dt.strftime("%Y-%m")
    df["day"] = df["transaction_date"].dt.day
    return df


def state(months=(), categories=(), transfers=False, income=False):
    return FilterState(
        selected_months=list(months), selected_categories=list(categories),
        show_transfers=transfers, show_income=income,
    )


def points(df, value, *labels):
    """A result table as {label: value}, whatever its order."""
    keys = df[list(labels)].itertuples(index=False, name=None)
    keys = [key[0] if len(labels) == 1 else key for key in keys]
    assert len(set(keys)) == len(keys), f"Repeated rows: {keys}"
    return {key: pytest.approx(number) for key, number in zip(keys, df[value])}


def limits(**by_category):
    return pd.DataFrame(
        {"category": list(by_category), "monthly_limit": list(by_category.values())}
    )


# Newest first, the way the database returns them
SPENDING = table(
    ("2025-02-06", -20.50, "GRAB", "Transport"),
    ("2025-02-02", -60.00, "FAIRPRICE", "Food"),
    ("2025-01-31", -30.00, "GRAB", "Transport"),
    ("2025-01-02", -10.00, "KOPI", "Food"),
    ("2025-01-02", -40.00, "FAIRPRICE", "Food"),
)
NO_SPENDING = SPENDING.iloc[:0]


# --- Totals for the charts ---


def test_spending_by_category_starts_with_the_largest():
    result = agg_by_category(SPENDING.iloc[::-1])
    assert points(result, "spent", "category") == {"Food": 110.0, "Transport": 50.5}
    assert result["spent"].is_monotonic_decreasing


def test_category_share_is_a_percentage_of_all_spending():
    assert points(agg_category_share(SPENDING), "share_pct", "category") == {
        "Food": 68.5, "Transport": 31.5,
    }


def test_monthly_trend():
    assert points(agg_monthly_trend(SPENDING), "spent", "month", "category") == {
        ("2025-01", "Food"): 50.0, ("2025-01", "Transport"): 30.0,
        ("2025-02", "Food"): 60.0, ("2025-02", "Transport"): 20.5,
    }


def test_daily_spend_adds_up_the_same_day_of_each_month():
    assert points(agg_daily_spend(SPENDING), "spent", "day", "category") == {
        (2, "Food"): 110.0, (6, "Transport"): 20.5, (31, "Transport"): 30.0,
    }


def test_top_merchants():
    everyone = agg_top_merchants(SPENDING)
    assert points(everyone, "total", "merchant") == {
        "FAIRPRICE": 100.0, "GRAB": 50.5, "KOPI": 10.0,
    }
    assert points(everyone, "txns", "merchant") == {"FAIRPRICE": 2, "GRAB": 2, "KOPI": 1}
    assert agg_top_merchants(SPENDING, n=2)["merchant"].tolist() == ["FAIRPRICE", "GRAB"]


def test_running_total_goes_forward_in_time():
    result = agg_cumulative_spend(SPENDING)
    assert result["transaction_date"].is_monotonic_increasing
    result = result.assign(date=result["transaction_date"].dt.strftime("%Y-%m-%d"))
    assert points(result, "cumulative_spend", "date") == {
        "2025-01-02": 50.0, "2025-01-31": 80.0, "2025-02-02": 140.0, "2025-02-06": 160.5,
    }


@pytest.mark.parametrize("total", [
    agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend,
    agg_top_merchants, agg_cumulative_spend,
])
def test_no_spending_gives_an_empty_total(total):
    assert total(NO_SPENDING).empty


# --- The filters ---

EVERYTHING = table(
    ("2025-01-01", -1.0, "SHOP", "Shopping"),
    ("2025-01-02", 5.0, "SHOP", "Shopping"),  # A refund
    ("2025-01-03", 100.0, "ACME", "Income"),
    ("2025-01-04", -2.0, "PAYLAH", "Transfers"),
    ("2025-01-05", -3.0, "AH SENG", "PayNow & FAST"),
    ("2025-01-06", -4.0, "ATM", "Cash Withdrawals"),
    ("2025-01-07", -6.0, "SAVINGS", "Internal Transfers"),
    ("2025-02-01", -7.0, "KOPI", "Food"),
    ("2025-03-01", -8.0, "SHOP", "Shopping"),
)


def amounts(df):
    return sorted(df["amount"], key=abs)


def test_spending_view_hides_income_and_transfers():
    assert amounts(get_expense_view(EVERYTHING, state())) == [-1, -7, -8]
    assert amounts(get_expense_view(EVERYTHING, state(income=True))) == [-1, -7, -8]


def test_spending_view_shows_transfers_when_asked():
    view = get_expense_view(EVERYTHING, state(transfers=True))
    assert amounts(view) == [-1, -2, -3, -4, -6, -7, -8]


def test_log_view_shows_income_when_asked():
    assert not (get_full_view(EVERYTHING, state())["amount"] > 0).any()
    assert amounts(get_full_view(EVERYTHING, state(income=True))) == amounts(EVERYTHING)


@pytest.mark.parametrize("view", [get_expense_view, get_full_view])
def test_views_follow_the_chosen_months_and_categories(view):
    def seen(**chosen):
        return amounts(view(EVERYTHING, state(**chosen)))

    assert seen(months=["2025-02", "2025-03"]) == [-7, -8]
    assert seen(categories=["Shopping"]) == [-1, -8]
    assert seen(categories=["Shopping", "Food"]) == [-1, -7, -8]
    assert seen(months=["2025-01"], categories=["Shopping"]) == [-1]


def test_month_view_keeps_income_and_every_category():
    january = get_month_scoped(EVERYTHING, state(months=["2025-01"], categories=["Food"]))
    assert amounts(january) == [-1, -2, -3, -4, 5, -6, 100]
    assert amounts(get_month_scoped(EVERYTHING, state())) == amounts(EVERYTHING)


# --- Budgets ---


def test_budget_variance_counts_each_limit_once_per_month_shown():
    budgets = limits(Food=80.0, Transport=10.0, Education=25.0, Shopping=0.0)

    result = get_budget_variance(SPENDING, budgets, 2)

    assert points(result, "monthly_limit", "category") == {
        "Food": 160.0, "Transport": 20.0, "Education": 50.0,
    }
    assert points(result, "spent", "category") == {
        "Food": 110.0, "Transport": 50.5, "Education": 0.0,
    }
    assert points(result, "remaining", "category") == {
        "Food": 50.0, "Transport": -30.5, "Education": 50.0,
    }
    assert points(result, "utilisation_pct", "category") == {
        "Food": 68.75, "Transport": 252.5, "Education": 0.0,
    }
    # The limits themselves are not touched
    assert budgets["monthly_limit"].tolist() == [80.0, 10.0, 25.0, 0.0]


def test_budget_variance_for_one_month():
    result = get_budget_variance(SPENDING, limits(Food=80.0))
    assert points(result, "monthly_limit", "category") == {"Food": 80.0, "Transport": 0.0}
    assert points(result, "remaining", "category") == {"Food": -30.0, "Transport": -50.5}


def test_budget_table_has_a_row_for_every_category():
    result = add_missing_budget_rows(limits(Food=80.0, Travel=5.0), ["Transport", "Food"])
    assert points(result, "monthly_limit", "category") == {
        "Food": 80.0, "Travel": 5.0, "Transport": 0.0,
    }


# --- Reading and changing the database ---


@pytest.fixture
def database(tmp_path):
    export = tmp_path / "export.csv"
    export.write_text(statement(
        "02/01/2025,KOPI CORNER,4.50,,POS",
        "15/01/2025,PAYNOW AH SENG,30.25,,ICT",
        "03/02/2025,KOPI CORNER,5.50,,POS",
        "15/02/2025,PAYNOW AH SENG,,45.00,ICT",
        "20/02/2025,QWERTY TRADING,10.00,,",
    ), encoding="utf-8")
    path = str(tmp_path / "finance.db")
    ensure_database(path, sample_csv=export)
    return path


def categories(database):
    df = load_all_transactions(database)
    return {
        (row.merchant, row.amount): row.category for row in df.itertuples()
    }


def test_loaded_transactions(database):
    df = load_all_transactions(database)
    kopi = df[df["merchant"] == "KOPI CORNER"].sort_values("transaction_date")
    assert kopi["amount"].tolist() == [-4.5, -5.5]
    assert kopi["month"].tolist() == ["2025-01", "2025-02"]
    assert kopi["day"].tolist() == [2, 3]
    assert kopi["is_expense"].tolist() == [True, True]
    assert kopi["transaction_code"].tolist() == ["POS", "POS"]
    assert len(df) == 5


def test_each_two_way_payment_goes_by_its_own_sign(database):
    assert categories(database) == {
        ("KOPI CORNER", -4.5): "Shopping",
        ("KOPI CORNER", -5.5): "Shopping",
        ("PAYNOW AH SENG", -30.25): "PayNow & FAST",
        ("PAYNOW AH SENG", 45.0): "Income",
        ("QWERTY TRADING", -10.0): "Uncategorised",
    }


def test_changing_a_category_shows_at_once_for_that_merchant_only(database):
    before = categories(database)
    update_merchant_category(database, "KOPI CORNER", "Food & Drink")
    assert categories(database) == before | {
        ("KOPI CORNER", -4.5): "Food & Drink", ("KOPI CORNER", -5.5): "Food & Drink",
    }


def test_a_two_way_merchant_can_be_given_another_category(database):
    update_merchant_category(database, "PAYNOW AH SENG", "Utilities")
    assert categories(database)[("PAYNOW AH SENG", -30.25)] == "Utilities"


def test_an_unknown_category_changes_nothing(database):
    before = categories(database)
    update_merchant_category(database, "KOPI CORNER", "No such category")
    assert categories(database) == before


def test_category_names_offer_every_category(database):
    names = load_category_names(database)
    assert {"Food & Drink", "Transport", "Income", "Uncategorised"} <= set(names)
    assert len(names) == len(set(names))


def test_saved_budgets_replace_the_earlier_ones(database):
    assert load_budgets(database).empty
    save_budgets(database, limits(Food=80.0, Transport=10.0))
    save_budgets(database, limits(Food=95.5))
    assert points(load_budgets(database), "monthly_limit", "category") == {"Food": 95.5}


def test_nothing_is_loaded_before_there_is_a_database(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


def test_a_database_without_budgets_still_opens(tmp_path):
    path = str(tmp_path / "old.db")
    sqlite3.connect(path).close()
    assert load_budgets(path).empty
