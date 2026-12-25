"""The numbers behind the dashboard: dashboard/data.py.

Most tests use TWO_MONTHS from helpers.py. The table above it has the sums.
"""

import pandas as pd
import pytest

from helpers import TWO_MONTHS, make_db, statement, stored

from dashboard.data import (
    EXCLUDE_FROM_SPEND,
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


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path / "finance.db", TWO_MONTHS)


@pytest.fixture
def df(db):
    return stored(db)


@pytest.fixture
def spending(df):
    """What the spending charts receive when no filter has been touched."""
    return get_expense_view(df, state())


def state(months=(), categories=(), transfers=False, income=False):
    return FilterState(
        selected_months=list(months),
        selected_categories=list(categories),
        show_transfers=transfers,
        show_income=income,
    )


def budgets(**limits):
    names = {"food": "Food & Drink", "transport": "Transport", "utilities": "Utilities", "shopping": "Shopping"}
    return pd.DataFrame(
        {"category": [names[k] for k in limits], "monthly_limit": [float(v) for v in limits.values()]}
    )


def as_dict(frame, key, value):
    assert frame[key].is_unique
    return dict(zip(frame[key], frame[value]))


# --- Loading -----------------------------------------------------------------


def test_transactions_are_loaded_newest_first(df):
    assert len(df) == 11
    assert df["transaction_date"].is_monotonic_decreasing


def test_month_and_day_come_from_the_transaction_date(df):
    newest, oldest = df.iloc[0], df.iloc[-1]
    assert (newest["month"], newest["day"]) == ("2025-02", 25)
    assert (oldest["month"], oldest["day"]) == ("2025-01", 3)


def test_loading_without_a_database_gives_empty_results(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


def test_category_names_are_complete_and_sorted(db):
    names = load_category_names(db)
    assert names == sorted(names)
    assert {
        "Food & Drink", "Transport", "Subscriptions", "Shopping", "Insurance", "Income",
        "Transfers", "PayNow & FAST", "Cash Withdrawals", "Uncategorised",
    } <= set(names)


# --- Filters -----------------------------------------------------------------


def test_month_filter(df):
    january = get_month_scoped(df, state(months=["2025-01"]))
    assert set(january["month"]) == {"2025-01"}
    assert len(january) == 6
    assert len(get_month_scoped(df, state(months=["2025-01", "2025-02"]))) == 11


def test_no_month_chosen_means_every_month(df):
    assert len(get_month_scoped(df, state())) == 11
    assert set(get_expense_view(df, state())["month"]) == {"2025-01", "2025-02"}
    assert set(get_full_view(df, state())["month"]) == {"2025-01", "2025-02"}


def test_month_scope_keeps_income_and_transfers_for_the_top_row(df):
    january = get_month_scoped(df, state(months=["2025-01"], categories=["Transport"]))
    assert january.loc[january["amount"] < 0, "amount"].sum() == pytest.approx(-201.50)
    assert january.loc[january["amount"] > 0, "amount"].sum() == pytest.approx(3000)


def test_spending_view_hides_transfers_and_income(spending):
    assert set(spending["category"]) == {"Food & Drink", "Transport", "Subscriptions"}
    assert spending["amount"].sum() == pytest.approx(-166.50)


def test_spending_view_with_transfers_switched_on(df):
    view = get_expense_view(df, state(transfers=True))
    assert {"Cash Withdrawals", "PayNow & FAST"} <= set(view["category"])
    assert view["amount"].sum() == pytest.approx(-281.50)


@pytest.mark.parametrize("category", ["Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers"])
def test_each_kind_of_transfer_is_hidden_until_switched_on(df, category):
    moved = df.assign(category=category)
    assert get_expense_view(moved, state()).empty
    assert not get_expense_view(moved, state(transfers=True)).empty


def test_income_never_counts_as_spending(df):
    view = get_expense_view(df, state(transfers=True, income=True))
    assert (view["amount"] < 0).all()


def test_spending_view_by_month_and_category(df):
    view = get_expense_view(df, state(months=["2025-02"], categories=["Food & Drink", "Transport"]))
    assert sorted(view["amount"]) == [-40.0, -30.0]


def test_log_hides_income_until_switched_on(df):
    assert (get_full_view(df, state())["amount"] < 0).all()
    assert len(get_full_view(df, state())) == 8
    assert len(get_full_view(df, state(income=True))) == 11


def test_log_by_month_and_category(df):
    view = get_full_view(df, state(months=["2025-02"], categories=["Income"], income=True))
    assert sorted(view["amount"]) == [25.0, 3000.0]
    assert get_full_view(df, state(months=["2025-02"], categories=["Income"])).empty


def test_filters_do_not_change_the_loaded_data(df):
    before = df.copy(deep=True)
    for view in (get_month_scoped, get_expense_view, get_full_view):
        view(df, state(months=["2025-02"], categories=["Transport"]))
    pd.testing.assert_frame_equal(df, before)


# --- Sums for the charts -----------------------------------------------------


def test_spend_by_category_is_positive_and_largest_first(spending):
    result = agg_by_category(spending)
    assert result["category"].tolist() == ["Food & Drink", "Transport", "Subscriptions"]
    assert result["spent"].tolist() == pytest.approx([106.50, 50.00, 10.00])


def test_category_share_is_a_percentage_of_all_spending(spending):
    share = as_dict(agg_category_share(spending), "category", "share_pct")
    assert share == pytest.approx({"Food & Drink": 64.0, "Transport": 30.0, "Subscriptions": 6.0})


def test_spend_by_month_and_category(spending):
    result = agg_monthly_trend(spending).set_index(["month", "category"])["spent"].to_dict()
    assert result == pytest.approx(
        {
            ("2025-01", "Food & Drink"): 66.50,
            ("2025-01", "Transport"): 20.00,
            ("2025-02", "Food & Drink"): 40.00,
            ("2025-02", "Transport"): 30.00,
            ("2025-02", "Subscriptions"): 10.00,
        }
    )


def test_spend_by_day_of_the_month_adds_the_months_together(spending):
    result = agg_daily_spend(spending).set_index(["day", "category"])["spent"].to_dict()
    assert result == pytest.approx(
        {(3, "Food & Drink"): 106.50, (10, "Transport"): 50.00, (14, "Subscriptions"): 10.00}
    )


def test_top_merchants_with_their_total_and_number_of_purchases(spending):
    result = agg_top_merchants(spending)
    assert result["merchant"].tolist() == ["FAIRPRICE", "GRAB", "SPOTIFY", "STARBUCKS"]
    assert result["total"].tolist() == pytest.approx([100.00, 50.00, 10.00, 6.50])
    assert result["txns"].tolist() == [2, 2, 1, 1]
    assert result["category"].tolist() == ["Food & Drink", "Transport", "Subscriptions", "Food & Drink"]


def test_top_merchants_keeps_the_largest(spending):
    assert agg_top_merchants(spending, n=2)["merchant"].tolist() == ["FAIRPRICE", "GRAB"]


def test_running_total_follows_the_calendar(spending):
    result = agg_cumulative_spend(spending)
    assert result["transaction_date"].dt.strftime("%m-%d").tolist() == [
        "01-03", "01-10", "02-03", "02-10", "02-14",
    ]
    assert result["cumulative_spend"].tolist() == pytest.approx([66.50, 86.50, 126.50, 156.50, 166.50])


def test_sums_of_nothing_are_empty(spending):
    nothing = spending.iloc[0:0]
    for aggregate in (
        agg_by_category, agg_category_share, agg_monthly_trend,
        agg_daily_spend, agg_top_merchants, agg_cumulative_spend,
    ):
        assert aggregate(nothing).empty, aggregate.__name__


# --- Budgets -----------------------------------------------------------------


def test_a_new_database_has_no_budgets(db):
    assert load_budgets(db).empty


def test_saved_budgets_are_loaded_again(db):
    save_budgets(db, budgets(food=300, transport=80.5))
    assert as_dict(load_budgets(db), "category", "monthly_limit") == {"Food & Drink": 300.0, "Transport": 80.5}


def test_saving_budgets_again_replaces_them(db):
    save_budgets(db, budgets(food=300, transport=80))
    save_budgets(db, budgets(food=250, transport=80))
    assert as_dict(load_budgets(db), "category", "monthly_limit") == {"Food & Drink": 250.0, "Transport": 80.0}


def test_saving_budgets_leaves_the_transactions_alone(db):
    save_budgets(db, budgets(food=300))
    assert len(stored(db)) == 11


def test_the_budget_table_lists_every_category_once():
    table = add_missing_budget_rows(budgets(food=300), ["Transport", "Food & Drink", "Utilities"])
    assert as_dict(table, "category", "monthly_limit") == {
        "Food & Drink": 300.0, "Transport": 0.0, "Utilities": 0.0,
    }


def test_the_budget_table_works_before_any_budget_is_saved(db):
    table = add_missing_budget_rows(load_budgets(db), ["Transport", "Food & Drink"])
    assert as_dict(table, "category", "monthly_limit") == {"Transport": 0.0, "Food & Drink": 0.0}


def test_income_and_transfers_do_not_count_as_spending_categories():
    assert set(EXCLUDE_FROM_SPEND) >= {
        "Income", "Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers",
    }


def test_spending_is_compared_with_the_limit_for_the_months_shown(spending):
    limits = budgets(food=50, transport=40, utilities=80, shopping=0)
    result = get_budget_variance(spending, limits, 2).set_index("category")

    assert result["monthly_limit"].to_dict() == {
        "Food & Drink": 100.0, "Transport": 80.0, "Utilities": 160.0, "Subscriptions": 0.0,
    }
    assert result["spent"].to_dict() == pytest.approx(
        {"Food & Drink": 106.50, "Transport": 50.00, "Utilities": 0.0, "Subscriptions": 10.00}
    )
    assert result["remaining"].to_dict() == pytest.approx(
        {"Food & Drink": -6.50, "Transport": 30.00, "Utilities": 160.0, "Subscriptions": -10.00}
    )
    assert result["utilisation_pct"].drop("Subscriptions").to_dict() == pytest.approx(
        {"Food & Drink": 106.5, "Transport": 62.5, "Utilities": 0.0}
    )
    # The limits that were passed in are still per month.
    assert limits["monthly_limit"].tolist() == [50.0, 40.0, 80.0, 0.0]


def test_one_month_uses_the_limit_as_it_is(df):
    january = get_expense_view(df, state(months=["2025-01"]))
    result = get_budget_variance(january, budgets(food=50), 1).set_index("category")
    assert result.loc["Food & Drink", "monthly_limit"] == 50.0
    assert result.loc["Food & Drink", "spent"] == pytest.approx(66.50)


def test_categories_closest_to_their_limit_come_first(spending):
    result = get_budget_variance(spending, budgets(utilities=80, transport=40, food=50), 2)
    order = [c for c in result["category"] if c != "Subscriptions"]
    assert order == ["Food & Drink", "Transport", "Utilities"]


# --- Changing a category -----------------------------------------------------


def test_changing_a_category_moves_every_transaction_of_that_merchant(db, df):
    before = df.set_index("transaction_id")["category"]
    update_merchant_category(db, "GRAB", "Entertainment")

    # No cache is cleared here: the owner must see the change straight away.
    after = load_all_transactions(db).set_index("transaction_id")
    changed = after[after["category"] != before.reindex(after.index)]
    assert changed["merchant"].tolist() == ["GRAB", "GRAB"]
    assert set(changed["category"]) == {"Entertainment"}


def test_changing_to_an_unknown_category_changes_nothing(db, df):
    update_merchant_category(db, "GRAB", "No such category")
    assert stored(db)["category"].tolist() == df["category"].tolist()


def test_a_merchant_with_an_apostrophe_can_be_changed(tmp_path):
    db = make_db(tmp_path / "shop.db", statement("05/01/2025,MCDONALDS 123,9.00,,MST"))
    update_merchant_category(db, "MCDONALD'S", "Entertainment")
    assert stored(db)["category"].tolist() == ["Entertainment"]


def test_the_owner_can_categorise_a_person_paid_by_paynow(db):
    update_merchant_category(db, "PAYNOW ALEX TAN", "Education")
    alex = stored(db).query("merchant == 'PAYNOW ALEX TAN'")
    assert alex["category"].tolist() == ["Education", "Education"]
