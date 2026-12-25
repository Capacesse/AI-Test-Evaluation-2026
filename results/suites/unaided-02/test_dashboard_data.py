"""The figures behind the dashboard (dashboard/data.py)."""

import sqlite3
from contextlib import closing

import pandas as pd
import pytest

from core.loader import initialise_schema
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
from support import import_rows, new_database, query


def ledger(*rows):
    """Transactions in the shape load_all_transactions returns."""
    df = pd.DataFrame(rows, columns=["transaction_date", "merchant", "category", "amount"])
    df["transaction_date"] = pd.to_datetime(df["transaction_date"])
    df["description"] = df["merchant"]
    df["month"] = df["transaction_date"].dt.strftime("%Y-%m")
    df["day"] = df["transaction_date"].dt.day
    df["is_expense"] = df["amount"] < 0
    return df


LEDGER = ledger(
    ("2025-01-05", "FAIRPRICE", "Food & Drink", -40.0),
    ("2025-01-05", "KFC", "Food & Drink", -10.0),
    ("2025-01-12", "GRAB", "Transport", -15.0),
    ("2025-01-20", "MARY LIM", "PayNow & FAST", -100.0),
    ("2025-01-25", "SALARY", "Income", 3000.0),
    ("2025-02-05", "FAIRPRICE", "Food & Drink", -60.0),
    ("2025-02-06", "PAYLAH", "Transfers", -50.0),
    ("2025-02-07", "ATM", "Cash Withdrawals", -200.0),
    ("2025-02-08", "MY SAVINGS", "Internal Transfers", -500.0),
    ("2025-02-09", "GRAB", "Transport", 5.0),
)
SPENDING = LEDGER[LEDGER["category"].isin(["Food & Drink", "Transport"]) & (LEDGER["amount"] < 0)]


def state(months=(), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def rows(df, *columns):
    return sorted(df[list(columns)].itertuples(index=False, name=None))


# Loading

def test_transactions_are_loaded_newest_first_with_month_and_day(tmp_path):
    db = new_database(
        tmp_path / "f.db",
        ("05/01/2025", "KFC BUGIS", "12.50", "", "POS"),
        ("28/02/2025", "SALARY CREDIT", "", "3,000.00", "IBG"),
        ("06/01/2025", "UNIQLO ORCHARD", "30.00", "", "POS"),
    )
    df = load_all_transactions(db)
    columns = ["merchant", "category", "amount", "month", "day", "is_expense", "transaction_code", "description"]
    assert df[columns].values.tolist() == [
        ["SALARY CREDIT", "Income", 3000.0, "2025-02", 28, False, "IBG", "SALARY CREDIT"],
        ["UNIQLO ORCHARD", "Shopping", -30.0, "2025-01", 6, True, "POS", "UNIQLO ORCHARD"],
        ["KFC BUGIS", "Food & Drink", -12.5, "2025-01", 5, True, "POS", "KFC BUGIS"],
    ]
    assert df["transaction_date"].tolist() == [
        pd.Timestamp("2025-02-28"), pd.Timestamp("2025-01-06"), pd.Timestamp("2025-01-05"),
    ]


def test_a_transaction_without_a_code_is_still_loaded(tmp_path):
    db = new_database(tmp_path / "f.db", ("05/01/2025", "KFC BUGIS", "12.50", "", ""))
    assert load_all_transactions(db)["merchant"].tolist() == ["KFC BUGIS"]


def test_a_missing_database_gives_empty_results(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


def test_every_category_can_be_chosen(tmp_path):
    names = load_category_names(new_database(tmp_path / "f.db", ("05/01/2025", "KFC", "1", "", "")))
    assert names == sorted(names)
    assert set(names) >= {
        "Food & Drink", "Transport", "Subscriptions", "Shopping", "Utilities", "Insurance",
        "Income", "PayNow & FAST", "Cash Withdrawals", "Transfers", "Uncategorised",
    }


# Filters

def test_the_month_scope_keeps_every_transaction_of_the_chosen_months():
    assert len(get_month_scoped(LEDGER, state(["2025-01"], ["Transport"]))) == 5
    assert len(get_month_scoped(LEDGER, state(["2025-01", "2025-02"]))) == len(LEDGER)


def test_spending_leaves_out_income_and_every_kind_of_transfer():
    assert rows(get_expense_view(LEDGER, state()), "merchant", "amount") == [
        ("FAIRPRICE", -60.0), ("FAIRPRICE", -40.0), ("GRAB", -15.0), ("KFC", -10.0),
    ]


def test_transfers_join_the_spending_when_switched_on():
    added = set(get_expense_view(LEDGER, state(transfers=True))["merchant"]) - {"FAIRPRICE", "KFC", "GRAB"}
    assert added == {"MARY LIM", "PAYLAH", "ATM", "MY SAVINGS"}


def test_spending_follows_the_month_and_category_filters():
    df = get_expense_view(LEDGER, state(["2025-01"], ["Food & Drink", "PayNow & FAST"]))
    assert rows(df, "merchant", "amount") == [("FAIRPRICE", -40.0), ("KFC", -10.0)]


def test_the_log_shows_income_only_when_switched_on():
    assert (get_full_view(LEDGER, state())["amount"] < 0).all()
    assert set(SPENDING.index) <= set(get_full_view(LEDGER, state()).index)
    shown = get_full_view(LEDGER, state(income=True))
    assert shown[shown["amount"] > 0]["amount"].tolist() == [3000.0, 5.0]


def test_the_log_follows_the_month_and_category_filters():
    df = get_full_view(LEDGER, state(["2025-02"], ["Transport", "Food & Drink"], income=True))
    assert rows(df, "merchant", "amount") == [("FAIRPRICE", -60.0), ("GRAB", 5.0)]


def test_clearing_a_filter_shows_everything():
    assert len(get_month_scoped(LEDGER, state())) == len(LEDGER)
    assert len(get_full_view(LEDGER, state(income=True))) == len(LEDGER)
    assert len(get_expense_view(LEDGER, state(transfers=True))) == (LEDGER["amount"] < 0).sum()


# Totals for the charts

def test_spending_by_category_is_positive_and_largest_first():
    df = agg_by_category(SPENDING)
    assert df[["category", "spent"]].values.tolist() == [["Food & Drink", 110.0], ["Transport", 15.0]]


def test_spending_by_month():
    assert rows(agg_monthly_trend(SPENDING), "month", "category", "spent") == [
        ("2025-01", "Food & Drink", 50.0), ("2025-01", "Transport", 15.0), ("2025-02", "Food & Drink", 60.0),
    ]


def test_spending_by_day_of_the_month():
    assert rows(agg_daily_spend(SPENDING), "day", "category", "spent") == [
        (5, "Food & Drink", 110.0), (12, "Transport", 15.0),
    ]


def test_top_merchants_are_the_largest_spenders_in_order():
    df = agg_top_merchants(SPENDING, n=2)
    assert df[["merchant", "category", "total", "txns"]].values.tolist() == [
        ["FAIRPRICE", "Food & Drink", 100.0, 2], ["GRAB", "Transport", 15.0, 1],
    ]


def test_category_shares_are_percentages_of_all_spending():
    df = agg_category_share(SPENDING)
    assert dict(zip(df["category"], df["share_pct"])) == {
        "Food & Drink": pytest.approx(88.0, abs=0.1), "Transport": pytest.approx(12.0, abs=0.1),
    }


def test_the_running_total_goes_up_in_date_order():
    df = agg_cumulative_spend(SPENDING.sample(frac=1, random_state=1))
    assert df["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == ["2025-01-05", "2025-01-12", "2025-02-05"]
    assert df["cumulative_spend"].tolist() == [50.0, 65.0, 125.0]


@pytest.mark.parametrize("total", [
    agg_by_category, agg_monthly_trend, agg_daily_spend, agg_top_merchants, agg_category_share, agg_cumulative_spend,
])
def test_totals_of_no_spending_are_empty(total):
    assert total(LEDGER.iloc[0:0]).empty


# Budgets

def budgets(**limits):
    names = {"food": "Food & Drink", "transport": "Transport", "shopping": "Shopping", "insurance": "Insurance"}
    return pd.DataFrame({
        "category": [names[key] for key in limits],
        "monthly_limit": [float(value) for value in limits.values()],
    })


def test_saved_budgets_are_loaded_again_and_replace_the_old_ones(tmp_path):
    db = new_database(tmp_path / "f.db", ("05/01/2025", "KFC", "1", "", ""))
    assert load_budgets(db).empty
    save_budgets(db, budgets(food=100, transport=50.5))
    assert rows(load_budgets(db), "category", "monthly_limit") == [("Food & Drink", 100.0), ("Transport", 50.5)]
    save_budgets(db, budgets(food=80, transport=50.5))
    assert rows(load_budgets(db), "category", "monthly_limit") == [("Food & Drink", 80.0), ("Transport", 50.5)]
    assert len(load_all_transactions(db)) == 1


def test_budgets_survive_the_next_import(tmp_path):
    db = new_database(tmp_path / "f.db", ("05/01/2025", "KFC", "1", "", ""))
    save_budgets(db, budgets(food=100))
    with closing(sqlite3.connect(db)) as conn:
        initialise_schema(conn)
        conn.commit()
    import_rows(db, ("06/01/2025", "KFC", "2", "", ""))
    assert rows(load_budgets(db), "category", "monthly_limit") == [("Food & Drink", 100.0)]


def test_a_database_without_a_budget_table_has_no_budgets(tmp_path):
    db = new_database(tmp_path / "f.db", ("05/01/2025", "KFC", "1", "", ""))
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE Budgets")
        conn.commit()
    df = load_budgets(db)
    assert df.empty and {"category", "monthly_limit"} <= set(df.columns)


def test_categories_without_a_budget_start_at_zero_and_saved_limits_are_kept():
    df = add_missing_budget_rows(budgets(food=100, insurance=30), ["Transport", "Food & Drink"])
    assert rows(df, "category", "monthly_limit") == [
        ("Food & Drink", 100.0), ("Insurance", 30.0), ("Transport", 0.0),
    ]


def variance(**kwargs):
    df = get_budget_variance(SPENDING, budgets(food=100, shopping=20, insurance=0), **kwargs)
    return {
        row.category: (row.spent, row.monthly_limit, row.remaining)
        for row in df.itertuples()
    }


def test_spending_is_compared_with_the_limit():
    assert variance() == {
        "Food & Drink": (110.0, 100.0, -10.0),
        "Shopping": (0.0, 20.0, 20.0),     # a budget, nothing spent
        "Transport": (15.0, 0.0, -15.0),   # spending, no budget
    }                                      # Insurance has neither


def test_the_limit_is_multiplied_by_the_number_of_months():
    assert variance(months=2) == {
        "Food & Drink": (110.0, 200.0, 90.0),
        "Shopping": (0.0, 40.0, 40.0),
        "Transport": (15.0, 0.0, -15.0),
    }


def test_budget_use_is_a_percentage_of_the_limit():
    df = get_budget_variance(SPENDING, budgets(food=100), 2).set_index("category")
    assert df.loc["Food & Drink", "utilisation_pct"] == pytest.approx(55.0)


def test_comparing_does_not_change_the_monthly_limits():
    """The same table is shown for editing and saved, so it must stay per month."""
    limits = budgets(food=100, shopping=20)
    get_budget_variance(SPENDING, limits, 3)
    assert limits["monthly_limit"].tolist() == [100.0, 20.0]


# Changing a merchant's category

@pytest.fixture
def shops(tmp_path):
    return new_database(
        tmp_path / "f.db",
        ("05/01/2025", "ZEBRA TRADING", "10.00", "", ""),
        ("06/01/2025", "ZEBRA TRADING", "20.00", "", ""),
        ("07/01/2025", "YAK WOOL", "30.00", "", ""),
        ("08/01/2025", "MARY LIM", "40.00", "", "ICT"),
    )


def categories(db_path):
    df = load_all_transactions(db_path)
    return dict(zip(df["amount"], df["category"]))


def test_a_new_category_applies_to_all_of_the_merchants_transactions_at_once(shops):
    assert set(categories(shops).values()) == {"Uncategorised", "PayNow & FAST"}
    update_merchant_category(shops, "ZEBRA TRADING", "Shopping")
    assert categories(shops) == {
        -10.0: "Shopping", -20.0: "Shopping", -30.0: "Uncategorised", -40.0: "PayNow & FAST",
    }


def test_a_person_paid_by_paynow_can_be_given_a_category(shops):
    update_merchant_category(shops, "MARY LIM", "Education")
    assert categories(shops)[-40.0] == "Education"


def test_later_imports_keep_the_category_the_user_chose(shops):
    update_merchant_category(shops, "ZEBRA TRADING", "Education")
    import_rows(shops, ("05/02/2025", "ZEBRA TRADING", "50.00", "", "POS"))
    assert query(shops, "SELECT DISTINCT category FROM v_transactions_full WHERE merchant = 'ZEBRA TRADING'") == [
        ("Education",)
    ]


def test_an_unknown_category_changes_nothing(shops):
    before = categories(shops)
    update_merchant_category(shops, "ZEBRA TRADING", "No Such Category")
    assert categories(shops) == before
