"""dashboard/data.py: what the dashboard reads, filters, adds up and saves."""

import sqlite3

import pandas as pd
import pytest
from helpers import HIDDEN_BY_CATEGORY, SPENT_BY_CATEGORY, TWO_MONTHS, build_database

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

NOVEMBER, DECEMBER = "2024-11", "2024-12"


@pytest.fixture
def db(tmp_path):
    return build_database(tmp_path / "finance.db", *TWO_MONTHS)


@pytest.fixture
def transactions(db):
    return load_all_transactions(db)


def filters(months=(NOVEMBER, DECEMBER), categories=(), transfers=False, income=False):
    return FilterState(
        selected_months=list(months),
        selected_categories=list(categories),
        show_transfers=transfers,
        show_income=income,
    )


@pytest.fixture
def expenses(transactions):
    return get_expense_view(transactions, filters())


def total_by(df, *keys, value="spent") -> dict:
    """The rows as {key: value}. Fails if a key is there twice."""
    names = df[keys[0]] if len(keys) == 1 else zip(*(df[key] for key in keys))
    pairs = [(name, round(float(v), 2)) for name, v in zip(names, df[value])]
    assert len(dict(pairs)) == len(pairs), f"repeated rows: {pairs}"
    return dict(pairs)


def limits(rows: dict) -> pd.DataFrame:
    return pd.DataFrame({"category": list(rows), "monthly_limit": list(rows.values())})


# --- Loading ---------------------------------------------------------------

def test_all_transactions_are_loaded_newest_first(transactions):
    dates = transactions["transaction_date"].dt.strftime("%Y-%m-%d").tolist()
    assert len(dates) == 12
    assert dates == sorted(dates, reverse=True)
    assert transactions["amount"].sum() == pytest.approx(2025.00 - 435.70)


def test_a_loaded_transaction_has_everything_the_dashboard_shows(transactions):
    row = transactions[transactions["merchant"] == "AIA PREMIUM"].iloc[0]
    assert row["transaction_date"] == pd.Timestamp(2024, 12, 5)
    assert row["amount"] == -150.00
    assert row["description"] == "AIA PREMIUM"
    assert row["transaction_code"] == "AIA"
    assert row["code_description"] == "Bill Payment to AIA"
    assert row["category"] == "Insurance"
    assert (row["month"], row["day"]) == (DECEMBER, 5)


@pytest.mark.parametrize("amounts", [(-30.00, 25.00), (25.00, -30.00)])
def test_a_two_way_code_is_judged_for_each_transaction(tmp_path, amounts):
    """One person can both send and receive money. The first transfer must not decide for all."""
    rows = [
        f"0{day}/01/2025,PAYNOW TRANSFER JOHN TAN,{-a if a < 0 else ''},{a if a > 0 else ''},ICT"
        for day, a in enumerate(amounts, start=1)
    ]
    df = load_all_transactions(build_database(tmp_path / "finance.db", *rows))
    assert dict(zip(df["amount"], df["category"])) == {-30.00: "PayNow & FAST", 25.00: "Income"}


def test_a_database_that_does_not_exist_is_empty_and_is_not_created(tmp_path):
    missing = tmp_path / "missing.db"
    assert load_all_transactions(str(missing)).empty
    assert load_category_names(str(missing)) == []
    assert load_budgets(str(missing)).empty
    assert not missing.exists()


def test_category_names_are_complete_and_sorted(db):
    names = load_category_names(db)
    assert names == sorted(set(names))
    assert set(names) >= {
        *SPENT_BY_CATEGORY, *HIDDEN_BY_CATEGORY, "Income", "Shopping", "Utilities",
        "Health & Wellness", "Entertainment", "Education", "Banking Fees", "Investments",
    }


# --- Filters ---------------------------------------------------------------

def test_month_scope_keeps_everything_in_the_chosen_months(transactions):
    def total(*months):
        return get_month_scoped(transactions, filters(months))["amount"].sum()

    assert total(NOVEMBER) == pytest.approx(2000.00 - 192.40)
    assert total(DECEMBER) == pytest.approx(25.00 - 243.30)
    assert total(NOVEMBER, DECEMBER) == pytest.approx(2025.00 - 435.70)
    assert total() == total(NOVEMBER, DECEMBER)     # nothing chosen means no filter


def test_expenses_leave_out_income_and_transfers(expenses):
    assert (expenses["amount"] < 0).all()
    assert total_by(agg_by_category(expenses), "category") == SPENT_BY_CATEGORY


def test_transfers_can_be_switched_on(transactions):
    view = get_expense_view(transactions, filters(transfers=True))
    assert (view["amount"] < 0).all()
    assert total_by(agg_by_category(view), "category") == SPENT_BY_CATEGORY | HIDDEN_BY_CATEGORY


def test_expenses_can_be_filtered_by_month_and_category(transactions):
    def spent(**chosen):
        view = get_expense_view(transactions, filters(**chosen))
        return total_by(agg_by_category(view), "category")

    assert spent(months=[NOVEMBER]) == {
        "Food & Drink": 40.00, "Transport": 12.50, "Subscriptions": 9.90,
    }
    assert spent(categories=["Transport", "Insurance"]) == {"Insurance": 150.00, "Transport": 20.00}
    assert spent(months=[DECEMBER], categories=["Transport"]) == {"Transport": 7.50}
    assert spent(months=[]) == SPENT_BY_CATEGORY
    # Transfers stay hidden when chosen by name, until they are switched on.
    assert spent(categories=["Transfers"]) == {}
    assert spent(categories=["Transfers"], transfers=True) == {"Transfers": 20.00}


def test_the_log_hides_income_until_it_is_switched_on(transactions):
    hidden = get_full_view(transactions, filters())
    shown = get_full_view(transactions, filters(income=True))
    assert (hidden["amount"] < 0).all()
    assert set(SPENT_BY_CATEGORY) <= set(hidden["category"])
    assert sorted(shown["amount"]) == sorted(transactions["amount"])


def test_the_log_can_be_filtered_by_month_and_category(transactions):
    def amounts(**chosen):
        return sorted(get_full_view(transactions, filters(income=True, **chosen))["amount"])

    assert amounts(categories=["Food & Drink"]) == [-60.25, -40.00]
    assert amounts(categories=["Income"], months=[DECEMBER]) == [25.00]
    assert amounts(categories=["Food & Drink"], months=[NOVEMBER]) == [-40.00]


# --- Totals for the charts -------------------------------------------------

def test_spending_by_category_is_positive_and_largest_first(expenses):
    spent = agg_by_category(expenses)["spent"].tolist()
    assert spent == sorted(spent, reverse=True) and min(spent) > 0


def test_spending_by_month(expenses):
    assert total_by(agg_monthly_trend(expenses), "month", "category") == {
        (NOVEMBER, "Food & Drink"): 40.00,
        (NOVEMBER, "Transport"): 12.50,
        (NOVEMBER, "Subscriptions"): 9.90,
        (DECEMBER, "Food & Drink"): 60.25,
        (DECEMBER, "Insurance"): 150.00,
        (DECEMBER, "Transport"): 7.50,
        (DECEMBER, "Uncategorised"): 5.55,
    }


def test_spending_by_day_of_the_month(expenses):
    assert total_by(agg_daily_spend(expenses), "day", "category") == {
        (4, "Food & Drink"): 100.25,      # the 4th of both months
        (5, "Insurance"): 150.00,
        (9, "Transport"): 12.50,
        (10, "Transport"): 7.50,
        (15, "Subscriptions"): 9.90,
        (30, "Uncategorised"): 5.55,
    }


def test_top_merchants(expenses):
    top = agg_top_merchants(expenses, n=3)
    assert top["merchant"].tolist() == ["AIA PREMIUM", "FAIRPRICE", "GRAB"]
    assert top["total"].tolist() == pytest.approx([150.00, 100.25, 20.00])
    assert top["txns"].tolist() == [1, 2, 2]
    assert top["category"].tolist() == ["Insurance", "Food & Drink", "Transport"]
    assert len(agg_top_merchants(expenses)) == 5


def test_category_shares_are_percentages_of_all_spending(expenses):
    shares = total_by(agg_category_share(expenses), "category", value="share_pct")
    assert shares == {
        "Insurance": 52.5, "Food & Drink": 35.1, "Transport": 7.0,
        "Subscriptions": 3.5, "Uncategorised": 1.9,
    }


def test_the_running_total_follows_the_calendar(expenses):
    shuffled = pd.concat([expenses, expenses.tail(1)]).sample(frac=1, random_state=1)
    result = agg_cumulative_spend(shuffled)
    days = pd.to_datetime(result["transaction_date"]).dt.strftime("%m-%d").tolist()
    assert dict(zip(days, result["cumulative_spend"].round(2))) == {
        "11-04": 80.00,                   # two rows on one day
        "11-09": 92.50, "11-15": 102.40, "12-04": 162.65,
        "12-05": 312.65, "12-10": 320.15, "12-30": 325.70,
    }
    assert days == sorted(days)


def test_no_spending_gives_empty_totals_instead_of_an_error(transactions):
    nothing = get_expense_view(transactions, filters(categories=["Income"]))
    assert nothing.empty
    for total in (agg_by_category, agg_category_share, agg_monthly_trend,
                  agg_daily_spend, agg_top_merchants, agg_cumulative_spend):
        assert total(nothing).empty, total.__name__


# --- Budgets ---------------------------------------------------------------

def test_a_new_database_has_no_limits(db):
    assert load_budgets(db).empty


def test_saved_limits_are_loaded_again_and_replace_the_old_ones(db):
    save_budgets(db, limits({"Transport": 80.0, "Food & Drink": 400.5}))
    assert total_by(load_budgets(db), "category", value="monthly_limit") == {
        "Transport": 80.0, "Food & Drink": 400.5,
    }
    save_budgets(db, limits({"Transport": 95.0}))
    assert total_by(load_budgets(db), "category", value="monthly_limit") == {"Transport": 95.0}


def test_a_database_from_before_budgets_existed_has_no_limits(db):
    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    conn.close()
    budgets = load_budgets(db)
    assert budgets.empty
    assert {"category", "monthly_limit"} <= set(budgets.columns)


def test_every_spending_category_gets_a_row_in_the_budget_table():
    saved = limits({"Transport": 80.0, "Education": 50.0})
    rows = add_missing_budget_rows(saved, ["Food & Drink", "Transport"])
    assert total_by(rows, "category", value="monthly_limit") == {
        "Transport": 80.0, "Education": 50.0, "Food & Drink": 0.0,
    }
    from_nothing = add_missing_budget_rows(limits({}), ["Food & Drink"])
    assert total_by(from_nothing, "category", value="monthly_limit") == {"Food & Drink": 0.0}


def test_spending_is_compared_with_the_limit(expenses):
    budgets = limits({
        "Insurance": 200.0,
        "Transport": 16.0,
        "Education": 50.0,      # a limit but no spending
        "Shopping": 0.0,        # neither
    })
    result = get_budget_variance(expenses, budgets).set_index("category")

    assert set(result.index) == {*SPENT_BY_CATEGORY, "Education"}
    assert result["spent"].round(2).to_dict() == SPENT_BY_CATEGORY | {"Education": 0.0}
    assert result["monthly_limit"].to_dict() == {
        "Insurance": 200.0, "Transport": 16.0, "Education": 50.0,
        "Food & Drink": 0.0, "Subscriptions": 0.0, "Uncategorised": 0.0,
    }
    assert result.loc["Insurance", ["remaining", "utilisation_pct"]].tolist() == [50.0, 75.0]
    assert result.loc["Transport", ["remaining", "utilisation_pct"]].tolist() == [-4.0, 125.0]
    assert result.loc["Education", ["remaining", "utilisation_pct"]].tolist() == [50.0, 0.0]


def test_the_limit_is_multiplied_by_the_months_shown(expenses):
    budgets = limits({"Insurance": 50.0, "Transport": 40.0})
    result = get_budget_variance(expenses, budgets, months=3).set_index("category")
    assert result.loc["Insurance", ["monthly_limit", "spent", "remaining"]].tolist() == [
        150.0, 150.0, 0.0,
    ]
    assert result.loc["Transport", "monthly_limit"] == 120.0
    assert budgets["monthly_limit"].tolist() == [50.0, 40.0]     # the saved limits are unchanged


# --- Changing a merchant's category ----------------------------------------

def categories_of(db, merchant):
    df = load_all_transactions(db)
    return df[df["merchant"] == merchant]["category"].tolist()


def test_changing_a_category_moves_all_of_that_merchants_transactions(db):
    others = load_all_transactions(db).query("merchant != 'GRAB'")      # also fills the cache
    assert categories_of(db, "GRAB") == ["Transport", "Transport"]

    update_merchant_category(db, "GRAB", "Entertainment")

    assert categories_of(db, "GRAB") == ["Entertainment", "Entertainment"]
    after = load_all_transactions(db).query("merchant != 'GRAB'")
    assert after["category"].tolist() == others["category"].tolist()


def test_a_transfer_can_be_moved_to_a_spending_category(db):
    update_merchant_category(db, "PAYNOW TRANSFER JOHN TAN", "Food & Drink")
    df = load_all_transactions(db)
    assert df.loc[df["amount"] == -30.00, "category"].tolist() == ["Food & Drink"]


def test_an_unknown_category_changes_nothing(db):
    update_merchant_category(db, "GRAB", "No such category")
    assert categories_of(db, "GRAB") == ["Transport", "Transport"]
