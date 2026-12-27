"""The figures behind the dashboard (dashboard/data.py), from the THREE_MONTHS statement."""

import sqlite3
from contextlib import closing

import pandas as pd
import pytest

from helpers import THREE_MONTHS, build_database, import_statement, statement
from dashboard import data
from dashboard.data import FilterState


@pytest.fixture
def db(tmp_path):
    return build_database(tmp_path / "finance.db", THREE_MONTHS)


@pytest.fixture
def df(db):
    return data.load_all_transactions(db)


def filters(months=(), categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(
        selected_months=list(months),
        selected_categories=list(categories),
        show_transfers=transfers,
        show_income=income,
    )


def spending(df, **options) -> pd.DataFrame:
    return data.get_expense_view(df, filters(**options))


def amounts(df) -> list[float]:
    return sorted(df["amount"])


def pairs(df, key, value) -> list[tuple]:
    return list(zip(df[key], df[value].round(2)))


# --- Loading ------------------------------------------------------------------

def test_transactions_are_loaded_newest_first(df):
    assert len(df) == 10
    assert df["transaction_date"].is_monotonic_decreasing
    newest = df.iloc[0]
    assert (newest["merchant"], newest["amount"], newest["category"]) == ("MYSTERY PLACE", -15.0, "Uncategorised")
    assert (newest["month"], newest["day"], newest["is_expense"]) == ("2025-03", 4, True)
    assert df["is_expense"].tolist() == (df["amount"] < 0).tolist()


def test_two_way_codes_are_sorted_by_the_sign_of_each_transaction(db):
    # JOHN TAN was paid first and paid back later. MARY LIM is the other way round.
    import_statement(db, statement(
        ("01/04/2025", "MARY LIM", "", "25.00", "ICT"),
        ("02/04/2025", "MARY LIM", "35.00", "", "ICT"),
    ))
    df = data.load_all_transactions(db)
    assert dict(pairs(df[df["merchant"] == "JOHN TAN"], "category", "amount")) == {"PayNow & FAST": -30, "Income": 40}
    assert dict(pairs(df[df["merchant"] == "MARY LIM"], "category", "amount")) == {"PayNow & FAST": -35, "Income": 25}


def test_nothing_is_loaded_when_there_is_no_database(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert data.load_all_transactions(missing).empty
    assert data.load_category_names(missing) == []
    assert data.load_budgets(missing).empty


def test_category_names_are_listed_in_order(db):
    names = data.load_category_names(db)
    assert names == sorted(names)
    assert {"Food & Drink", "Insurance", "Income", "Uncategorised"} <= set(names)


# --- Filters ------------------------------------------------------------------

def test_month_scope_keeps_everything_in_the_chosen_months(df):
    assert amounts(data.get_month_scoped(df, filters(months=["2025-02"]))) == [-50, -30, -20, 40]
    both = data.get_month_scoped(df, filters(months=["2025-02", "2025-03"], categories=["Shopping"]))
    assert amounts(both) == [-70, -50, -30, -20, -15, 40]
    # No month chosen means every month.
    assert amounts(data.get_month_scoped(df, filters())) == amounts(df)


def test_spending_leaves_out_income_and_transfers(df):
    assert amounts(spending(df)) == [-100, -70, -50, -20, -15, -10]


def test_spending_can_include_transfers_and_cash_but_never_income(df):
    assert amounts(spending(df, transfers=True, income=True)) == [-200, -100, -70, -50, -30, -20, -15, -10]


@pytest.mark.parametrize("category", ["Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers"])
def test_every_kind_of_transfer_is_hidden_from_spending(df, category):
    moved = df.assign(category=category)
    assert spending(moved).empty
    assert len(spending(moved, transfers=True)) == 8


def test_spending_follows_the_month_and_category_filters(df):
    assert amounts(spending(df, months=["2025-01"])) == [-100, -10]
    assert amounts(spending(df, categories=["Food & Drink"])) == [-100, -50]
    assert amounts(spending(df, months=["2025-02", "2025-03"], categories=["Food & Drink", "Shopping"])) == [-70, -50]
    assert spending(df, months=["2025-03"], categories=["Food & Drink"]).empty


def test_the_log_hides_income_until_asked(df):
    assert (data.get_full_view(df, filters())["amount"] < 0).all()
    everything = data.get_full_view(df, filters(income=True, transfers=True))
    assert amounts(everything) == amounts(df)


def test_the_log_follows_the_month_and_category_filters(df):
    shown = data.get_full_view(df, filters(months=["2025-01"], categories=["Income", "Food & Drink"], income=True))
    assert amounts(shown) == [-100, 3000]


# --- Totals for the charts ----------------------------------------------------

def test_spending_by_category_is_largest_first(df):
    assert pairs(data.agg_by_category(spending(df)), "category", "spent") == [
        ("Food & Drink", 150.0), ("Shopping", 70.0), ("Transport", 20.0),
        ("Uncategorised", 15.0), ("Subscriptions", 10.0),
    ]


def test_category_shares_are_percentages_of_the_spending(df):
    # Out of 265.
    assert dict(pairs(data.agg_category_share(spending(df)), "category", "share_pct")) == {
        "Food & Drink": 56.6, "Shopping": 26.4, "Transport": 7.5, "Uncategorised": 5.7, "Subscriptions": 3.8,
    }


def test_spending_by_month_and_by_day(df):
    monthly = data.agg_monthly_trend(spending(df))
    assert {(m, c): s for m, c, s in zip(monthly["month"], monthly["category"], monthly["spent"])} == {
        ("2025-01", "Food & Drink"): 100.0, ("2025-01", "Subscriptions"): 10.0,
        ("2025-02", "Food & Drink"): 50.0, ("2025-02", "Transport"): 20.0,
        ("2025-03", "Shopping"): 70.0, ("2025-03", "Uncategorised"): 15.0,
    }
    # The 5th of January and the 5th of February add up.
    daily = data.agg_daily_spend(spending(df))
    assert {(d, c): s for d, c, s in zip(daily["day"], daily["category"], daily["spent"])} == {
        (3, "Shopping"): 70.0, (4, "Uncategorised"): 15.0, (5, "Food & Drink"): 150.0,
        (5, "Transport"): 20.0, (10, "Subscriptions"): 10.0,
    }


def test_top_merchants_are_largest_first_with_their_transaction_counts(df):
    top = data.agg_top_merchants(spending(df))
    assert list(zip(top["merchant"], top["category"], top["total"], top["txns"])) == [
        ("FAIRPRICE", "Food & Drink", 150.0, 2),
        ("ODD SHOP", "Shopping", 70.0, 1),
        ("GRAB", "Transport", 20.0, 1),
        ("MYSTERY PLACE", "Uncategorised", 15.0, 1),
        ("YOUTUBE PREMIUM", "Subscriptions", 10.0, 1),
    ]


def test_only_the_biggest_merchants_are_listed():
    many = pd.DataFrame({
        "merchant": [f"SHOP {n}" for n in range(1, 21)],
        "category": "Shopping",
        "amount": [-float(n) for n in range(1, 21)],
    })
    assert data.agg_top_merchants(many)["total"].tolist() == [float(n) for n in range(20, 8, -1)]
    assert data.agg_top_merchants(many, n=3)["merchant"].tolist() == ["SHOP 20", "SHOP 19", "SHOP 18"]


def test_the_running_total_adds_up_in_date_order(df):
    running = data.agg_cumulative_spend(spending(df))
    assert [(d.strftime("%Y-%m-%d"), t) for d, t in zip(running["transaction_date"], running["cumulative_spend"])] == [
        ("2025-01-05", 100.0), ("2025-01-10", 110.0), ("2025-02-05", 180.0),
        ("2025-03-03", 250.0), ("2025-03-04", 265.0),
    ]


def test_totals_of_no_spending_are_empty(df):
    nothing = df.iloc[0:0]
    for total in (data.agg_by_category, data.agg_category_share, data.agg_monthly_trend,
                  data.agg_daily_spend, data.agg_top_merchants, data.agg_cumulative_spend):
        assert total(nothing).empty


# --- Budgets ------------------------------------------------------------------

def budgets(**limits) -> pd.DataFrame:
    return pd.DataFrame({"category": list(limits), "monthly_limit": [float(v) for v in limits.values()]})


def test_budgets_are_saved_and_replaced(db):
    assert data.load_budgets(db).empty
    data.save_budgets(db, budgets(Transport=50, Shopping=80))
    assert sorted(pairs(data.load_budgets(db), "category", "monthly_limit")) == [("Shopping", 80), ("Transport", 50)]
    data.save_budgets(db, budgets(Transport=65, Shopping=80))
    assert sorted(pairs(data.load_budgets(db), "category", "monthly_limit")) == [("Shopping", 80), ("Transport", 65)]


def test_budgets_can_start_in_a_database_without_a_budget_table(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE Budgets")
    assert data.load_budgets(db).empty
    data.save_budgets(db, budgets(Transport=50))
    assert pairs(data.load_budgets(db), "category", "monthly_limit") == [("Transport", 50)]


def test_an_import_keeps_the_budgets(db):
    data.save_budgets(db, budgets(Transport=50))
    import_statement(db, statement(("06/03/2025", "GRAB", "9.00", "", "")))
    assert pairs(data.load_budgets(db), "category", "monthly_limit") == [("Transport", 50)]


def test_categories_without_a_budget_get_a_row_of_zero():
    rows = data.add_missing_budget_rows(budgets(Transport=50, Education=20), ["Shopping", "Transport"])
    assert pairs(rows, "category", "monthly_limit") == [("Transport", 50), ("Education", 20), ("Shopping", 0)]


def test_spending_is_compared_with_the_limit_for_the_months_shown(df):
    limits = pd.DataFrame({
        "category": ["Food & Drink", "Education", "Donations"], "monthly_limit": [100.0, 30.0, 0.0],
    })
    for months in (1, 3):
        result = data.get_budget_variance(spending(df), limits, months).set_index("category")
        assert result["monthly_limit"].to_dict() == {
            "Food & Drink": 100.0 * months, "Education": 30.0 * months,  # a budget with no spending stays
            "Shopping": 0, "Transport": 0, "Uncategorised": 0, "Subscriptions": 0,  # so does spending with no budget
        }
        assert result["spent"].to_dict() == {
            "Food & Drink": 150.0, "Education": 0,
            "Shopping": 70.0, "Transport": 20.0, "Uncategorised": 15.0, "Subscriptions": 10.0,
        }
        assert result.loc["Food & Drink", "remaining"] == 100.0 * months - 150.0
        assert result.loc["Food & Drink", "utilisation_pct"] == pytest.approx(150.0 / months)
    # The saved limits themselves stay monthly.
    assert limits["monthly_limit"].tolist() == [100.0, 30.0, 0.0]


# --- Changing a merchant's category -------------------------------------------

def test_a_new_category_covers_all_of_the_merchant_and_shows_at_once(db, df):
    data.update_merchant_category(db, "FAIRPRICE", "Shopping")

    after = data.load_all_transactions(db)
    assert after.loc[after["merchant"] == "FAIRPRICE", "category"].tolist() == ["Shopping", "Shopping"]
    others = after["merchant"] != "FAIRPRICE"
    assert after[others]["category"].tolist() == df[df["merchant"] != "FAIRPRICE"]["category"].tolist()


def test_a_chosen_category_beats_the_sign_of_a_two_way_code(db):
    data.update_merchant_category(db, "JOHN TAN", "Food & Drink")
    after = data.load_all_transactions(db)
    assert set(after.loc[after["merchant"] == "JOHN TAN", "category"]) == {"Food & Drink"}


def test_a_category_that_does_not_exist_changes_nothing(db, df):
    data.update_merchant_category(db, "FAIRPRICE", "No Such Category")
    pd.testing.assert_frame_equal(data.load_all_transactions(db), df)
