"""dashboard/data.py: loading, filtering, adding up, budgets and category changes.

The expected numbers are worked out by hand from the ten rows in helpers.THREE_MONTHS.
"""

import sqlite3

import pandas as pd
import pytest
import streamlit as st

from helpers import THREE_MONTHS, build_db, import_statement, rows_in, statement

from core.loader import initialise_schema
from dashboard import data
from dashboard.data import FilterState

@pytest.fixture(autouse=True)
def fresh_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def db(tmp_path):
    return build_db(tmp_path / "finance.db", THREE_MONTHS)


@pytest.fixture
def df(db):
    return data.load_all_transactions(db)


def view(months=(), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def pairs(frame, key, value):
    return {k: round(v, 2) for k, v in zip(frame[key], frame[value])}


# ---- loading ---------------------------------------------------------------------
def test_transactions_are_loaded_newest_first_with_helper_columns(df):
    assert len(df) == 10
    assert df["transaction_date"].is_monotonic_decreasing
    first = df.iloc[0]
    assert (first["merchant"], first["amount"], first["month"], first["day"]) == (
        "GRAB", -5.0, "2025-03", 3,
    )
    assert df["is_expense"].tolist() == (df["amount"] < 0).tolist()
    assert df["transaction_id"].is_unique


def test_each_transaction_is_loaded_with_its_category(df):
    found = {(r.transaction_date.strftime("%m-%d"), r.merchant): r.category for r in df.itertuples()}
    assert found == {
        ("01-02", "FAIRPRICE"): "Food & Drink",
        ("01-02", "SPOTIFY"): "Subscriptions",
        ("01-15", "GRAB"): "Transport",
        ("01-16", "JANE TAN"): "PayNow & FAST",
        ("01-20", "SALARY CREDIT"): "Income",
        ("02-02", "FAIRPRICE"): "Food & Drink",
        ("02-10", "ATM WITHDRAWAL"): "Cash Withdrawals",
        ("02-11", "JANE TAN"): "Income",
        ("02-12", "TOP-UP TO PAYLAH!"): "Transfers",
        ("03-03", "GRAB"): "Transport",
    }


@pytest.mark.parametrize("first, second", [("out", "in"), ("in", "out")])
def test_payments_to_and_from_one_person_follow_the_sign_in_either_order(tmp_path, first, second):
    line = {"out": ("SAM LEE", "8.00", "", "ICT"), "in": ("SAM LEE", "", "9.00", "ICT")}
    path = build_db(
        tmp_path / "two-way.db",
        statement(("01/01/2025", *line[first]), ("02/01/2025", *line[second])),
    )
    loaded = data.load_all_transactions(path)
    assert dict(zip(loaded["amount"], loaded["category"])) == {-8.0: "PayNow & FAST", 9.0: "Income"}


def test_missing_database_gives_empty_results(tmp_path):
    nowhere = str(tmp_path / "nowhere.db")
    assert data.load_all_transactions(nowhere).empty
    assert data.load_category_names(nowhere) == []
    assert data.load_budgets(nowhere).empty
    assert not (tmp_path / "nowhere.db").exists()


def test_database_without_transactions_loads_as_empty(tmp_path):
    path = tmp_path / "empty.db"
    conn = sqlite3.connect(path)
    initialise_schema(conn)
    conn.close()
    assert data.load_all_transactions(str(path)).empty


def test_category_names_are_complete_and_sorted(db):
    names = data.load_category_names(db)
    assert names == sorted(names)
    assert len(names) == len(set(names)) == 20
    assert {"Food & Drink", "Transport", "Income", "Uncategorised"} <= set(names)


# ---- filters ---------------------------------------------------------------------
def test_month_filter(df):
    assert set(data.get_month_scoped(df, view(["2025-02"]))["month"]) == {"2025-02"}
    assert len(data.get_month_scoped(df, view(["2025-01", "2025-03"]))) == 6
    assert len(data.get_month_scoped(df, view())) == 10


def test_month_filter_keeps_income_and_transfers(df):
    # The top row adds up every movement of the selected months.
    january = data.get_month_scoped(df, view(["2025-01"], ["Transport"]))
    assert january["amount"].sum() == pytest.approx(840.0)


def test_spending_view_hides_income_and_transfers(df):
    spending = data.get_expense_view(df, view())
    assert sorted(spending["amount"]) == [-100.0, -50.0, -20.0, -10.0, -5.0]
    assert set(spending["category"]) == {"Food & Drink", "Subscriptions", "Transport"}


def test_spending_view_shows_transfers_when_switched_on(df):
    spending = data.get_expense_view(df, view(transfers=True))
    assert spending["amount"].sum() == pytest.approx(-455.0)
    assert {"PayNow & FAST", "Cash Withdrawals", "Transfers"} <= set(spending["category"])
    assert (spending["amount"] < 0).all()


def test_spending_view_never_contains_money_received(df):
    spending = data.get_expense_view(df, view(transfers=True, income=True))
    assert (spending["amount"] < 0).all()


def test_spending_view_combines_month_and_category(df):
    spending = data.get_expense_view(df, view(["2025-01"], ["Food & Drink", "Transport"]))
    assert sorted(spending["amount"]) == [-100.0, -20.0]
    assert data.get_expense_view(df, view(["2025-03"], ["Food & Drink"])).empty


def test_log_view_shows_income_only_when_switched_on(df):
    assert (data.get_full_view(df, view())["amount"] < 0).all()
    with_income = data.get_full_view(df, view(income=True))
    assert len(with_income) == 10
    assert set(with_income.loc[with_income["amount"] > 0, "amount"]) == {1000.0, 15.0}


def test_log_view_follows_month_and_category(df):
    shown = data.get_full_view(df, view(["2025-01"], ["Income", "Transport"], income=True))
    assert sorted(shown["amount"]) == [-20.0, 1000.0]


def test_filters_do_not_change_the_loaded_data(df):
    before = df.copy()
    for build in (data.get_month_scoped, data.get_expense_view, data.get_full_view):
        shown = build(df, view(["2025-01"], ["Transport"]))
        shown["amount"] = 0.0
    pd.testing.assert_frame_equal(df, before)


# ---- totals behind the charts ----------------------------------------------------
@pytest.fixture
def spending(df):
    return data.get_expense_view(df, view())


def test_spend_by_category_is_positive_and_largest_first(spending):
    totals = data.agg_by_category(spending)
    assert list(zip(totals["category"], totals["spent"])) == [
        ("Food & Drink", 150.0), ("Transport", 25.0), ("Subscriptions", 10.0),
    ]


def test_spend_by_month(spending):
    trend = data.agg_monthly_trend(spending)
    assert {(r.month, r.category): r.spent for r in trend.itertuples()} == {
        ("2025-01", "Food & Drink"): 100.0,
        ("2025-01", "Subscriptions"): 10.0,
        ("2025-01", "Transport"): 20.0,
        ("2025-02", "Food & Drink"): 50.0,
        ("2025-03", "Transport"): 5.0,
    }


def test_spend_by_day_of_the_month(spending):
    daily = data.agg_daily_spend(spending)
    assert {(r.day, r.category): r.spent for r in daily.itertuples()} == {
        (2, "Food & Drink"): 150.0,
        (2, "Subscriptions"): 10.0,
        (3, "Transport"): 5.0,
        (15, "Transport"): 20.0,
    }


def test_top_merchants_are_ranked_by_spend(spending):
    top = data.agg_top_merchants(spending)
    assert [(r.merchant, r.category, r.total, r.txns) for r in top.itertuples()] == [
        ("FAIRPRICE", "Food & Drink", 150.0, 2),
        ("GRAB", "Transport", 25.0, 2),
        ("SPOTIFY", "Subscriptions", 10.0, 1),
    ]
    assert data.agg_top_merchants(spending, n=1)["merchant"].tolist() == ["FAIRPRICE"]


def test_top_merchants_keeps_the_largest_of_a_long_list(tmp_path):
    rows = [("01/01/2025", f"SHOP {chr(65 + i)}", f"{i + 1}.00", "", "POS") for i in range(20)]
    path = build_db(tmp_path / "many.db", statement(*rows))
    top = data.agg_top_merchants(data.load_all_transactions(path))
    assert top["total"].tolist() == [float(n) for n in range(20, 8, -1)]


def test_category_shares_add_up_to_the_whole(spending):
    shares = data.agg_category_share(spending)
    assert pairs(shares, "category", "share_pct") == {
        "Food & Drink": 81.1, "Transport": 13.5, "Subscriptions": 5.4,
    }


def test_running_total_goes_up_in_date_order(spending):
    running = data.agg_cumulative_spend(spending)
    assert running["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-01-02", "2025-01-15", "2025-02-02", "2025-03-03",
    ]
    assert running["cumulative_spend"].tolist() == [110.0, 130.0, 180.0, 185.0]


def test_totals_of_nothing_are_empty(df):
    nothing = data.get_expense_view(df, view(["2025-03"], ["Food & Drink"]))
    for total in (data.agg_by_category, data.agg_monthly_trend, data.agg_daily_spend,
                  data.agg_top_merchants, data.agg_category_share, data.agg_cumulative_spend):
        assert total(nothing).empty


# ---- budgets ---------------------------------------------------------------------
def budgets(**limits):
    names = {"food": "Food & Drink", "shopping": "Shopping", "transport": "Transport"}
    return pd.DataFrame(
        [(names[k], float(v)) for k, v in limits.items()], columns=["category", "monthly_limit"]
    )


def test_saved_budgets_are_loaded_again(db):
    data.save_budgets(db, budgets(food=300, transport=80.5))
    assert pairs(data.load_budgets(db), "category", "monthly_limit") == {
        "Food & Drink": 300.0, "Transport": 80.5,
    }


def test_saving_budgets_again_replaces_them(db):
    data.save_budgets(db, budgets(food=300, transport=80))
    data.save_budgets(db, budgets(food=250, transport=80))
    assert sorted(rows_in(db, "SELECT category, monthly_limit FROM Budgets")) == [
        ("Food & Drink", 250.0), ("Transport", 80.0),
    ]


def test_budgets_survive_a_later_import(db):
    data.save_budgets(db, budgets(food=300))
    conn = sqlite3.connect(db)
    initialise_schema(conn)
    conn.close()
    import_statement(db, statement(("01/04/2025", "TEA", "1.50", "", "POS")))
    assert pairs(data.load_budgets(db), "category", "monthly_limit") == {"Food & Drink": 300.0}


def test_database_from_before_budgets_existed_still_works(db):
    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    conn.close()
    assert data.load_budgets(db).empty
    data.save_budgets(db, budgets(food=300))
    assert pairs(data.load_budgets(db), "category", "monthly_limit") == {"Food & Drink": 300.0}


def test_every_spending_category_gets_a_budget_row():
    table = data.add_missing_budget_rows(budgets(food=300), ["Transport", "Food & Drink"])
    assert list(zip(table["category"], table["monthly_limit"])) == [
        ("Food & Drink", 300.0), ("Transport", 0.0),
    ]
    empty = pd.DataFrame(columns=["category", "monthly_limit"])
    assert pairs(data.add_missing_budget_rows(empty, ["Transport"]), "category", "monthly_limit") == {
        "Transport": 0.0
    }


@pytest.mark.parametrize("months, limit, left", [(1, 60.0, -90.0), (3, 180.0, 30.0)])
def test_budget_is_multiplied_by_the_months_shown(spending, months, limit, left):
    compared = data.get_budget_variance(spending, budgets(food=60), months).set_index("category")
    assert compared.loc["Food & Drink", "spent"] == pytest.approx(150.0)
    assert compared.loc["Food & Drink", "monthly_limit"] == pytest.approx(limit)
    assert compared.loc["Food & Drink", "remaining"] == pytest.approx(left)
    assert compared.loc["Food & Drink", "utilisation_pct"] == pytest.approx(150 / limit * 100)


def test_budget_comparison_covers_unspent_and_unbudgeted_categories(spending):
    compared = data.get_budget_variance(spending, budgets(shopping=30, food=60), 2)
    rows = {r.category: (r.spent, r.monthly_limit) for r in compared.itertuples()}
    assert rows == {
        "Food & Drink": (150.0, 120.0),
        "Shopping": (0.0, 60.0),
        "Transport": (25.0, 0.0),
        "Subscriptions": (10.0, 0.0),
    }


def test_budget_comparison_skips_categories_with_nothing_to_compare(spending):
    compared = data.get_budget_variance(spending, budgets(shopping=0, food=60))
    assert "Shopping" not in set(compared["category"])


def test_budget_comparison_does_not_change_the_saved_limits(spending):
    table = budgets(food=60)
    data.get_budget_variance(spending, table, 6)
    assert table["monthly_limit"].tolist() == [60.0]


# ---- changing a merchant's category ----------------------------------------------
def test_category_change_applies_to_all_transactions_of_that_merchant_only(db):
    before = data.load_all_transactions(db)
    data.update_merchant_category(db, "GRAB", "Entertainment")
    after = data.load_all_transactions(db)  # must not come from the cache

    assert after.loc[after["merchant"] == "GRAB", "category"].tolist() == ["Entertainment"] * 2
    others = after["merchant"] != "GRAB"
    assert after.loc[others, "category"].tolist() == before.loc[others, "category"].tolist()


def test_category_chosen_by_the_user_wins_over_a_two_way_code(db):
    data.update_merchant_category(db, "JANE TAN", "Food & Drink")
    loaded = data.load_all_transactions(db)
    assert loaded.loc[loaded["merchant"] == "JANE TAN", "category"].tolist() == ["Food & Drink"] * 2


def test_unknown_category_changes_nothing(db):
    before = rows_in(db, "SELECT * FROM Merchants")
    data.update_merchant_category(db, "GRAB", "No such category")
    assert rows_in(db, "SELECT * FROM Merchants") == before
    assert len(data.load_category_names(db)) == 20


@pytest.mark.parametrize("name", ["STUFF'D", "X'; DROP TABLE MERCHANTS;--", "CAFÉ 🧋"])
def test_category_change_works_for_unusual_merchant_names(db, name):
    import_statement(db, statement(("01/04/2025", name, "7.00", "", "POS")))
    data.update_merchant_category(db, name, "Donations")
    loaded = data.load_all_transactions(db)
    assert loaded.loc[loaded["category"] == "Donations", "merchant"].tolist() == [name]
    assert len(loaded) == 11


# ---- when saving fails -----------------------------------------------------------
@pytest.fixture
def locked(db, monkeypatch):
    """Another program holds the database, so nothing can be written to it."""
    data.save_budgets(db, budgets(food=300))
    connect = sqlite3.connect
    other = connect(db, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    monkeypatch.setattr(sqlite3, "connect", lambda path, **kw: connect(path, timeout=0.1))
    yield db
    other.execute("ROLLBACK")
    other.close()


def test_failed_budget_save_is_an_error_and_keeps_the_old_limits(locked):
    with pytest.raises(Exception, match="locked"):
        data.save_budgets(locked, budgets(food=1, transport=1))
    assert rows_in(locked, "SELECT * FROM Budgets") == [("Food & Drink", 300.0)]


def test_failed_category_change_is_an_error(locked):
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        data.update_merchant_category(locked, "GRAB", "Entertainment")
    loaded = data.load_all_transactions(locked)
    assert set(loaded.loc[loaded["merchant"] == "GRAB", "category"]) == {"Transport"}
