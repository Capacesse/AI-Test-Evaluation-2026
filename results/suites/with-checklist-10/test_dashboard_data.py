"""dashboard/data.py: the views, totals, budgets and edits behind the page.

The expected figures were worked out by hand from support.TWO_MONTHS.
"""

import pandas as pd
import pytest

from support import TWO_MONTHS, add, build, connect, empty_database, into, out, query, statement

from dashboard.data import (
    FilterState, add_missing_budget_rows, agg_by_category, agg_category_share, agg_cumulative_spend,
    agg_daily_spend, agg_monthly_trend, agg_top_merchants, get_budget_variance, get_expense_view,
    get_full_view, get_month_scoped, load_all_transactions, load_budgets, load_category_names,
    save_budgets, update_merchant_category,
)

SPENDING = {"Food & Drink": 100.50, "Health & Wellness": 25.25, "Subscriptions": 20.00, "Transport": 19.50}


@pytest.fixture
def db(tmp_path):
    return build(tmp_path / "finance.db", TWO_MONTHS)


@pytest.fixture
def everything(db):
    return load_all_transactions(db)


@pytest.fixture
def expenses(everything):
    return get_expense_view(everything, showing())


def showing(months=(), categories=(), transfers=False, income=False):
    """The choices in the sidebar."""
    return FilterState(list(months), list(categories), transfers, income)


def money(df, label, value):
    return {k: round(float(v), 2) for k, v in zip(df[label], df[value])}


def budgets(**limits):
    return pd.DataFrame({"category": [k.capitalize() for k in limits], "monthly_limit": list(limits.values())})


# --------------------------------------------------------------------- loading

def test_loading_gives_every_transaction_newest_first(everything):
    assert len(everything) == 11
    assert everything["transaction_date"].is_monotonic_decreasing
    newest, oldest = everything.iloc[0], everything.iloc[-1]
    assert (newest["description"], newest["amount"], newest["month"], newest["day"]) == ("SALARY CREDIT", 2000, "2025-02", 25)
    assert (oldest["merchant"], oldest["amount"], oldest["month"], oldest["day"]) == ("SPOTIFY", -10, "2025-01", 5)
    assert everything["is_expense"].tolist() == (everything["amount"] < 0).tolist()


def test_one_person_can_both_pay_and_be_paid(everything):
    john = everything[everything["merchant"] == "JOHN TAN"]
    assert money(john, "category", "amount") == {"Income": 45.00, "PayNow & FAST": -30.00}


def test_the_sign_decides_whichever_direction_came_first(tmp_path):
    db = build(tmp_path / "finance.db", statement(
        into("05/01/2025", "MARY LIM", "5.00", "ICT"), out("06/01/2025", "MARY LIM", "7.00", "ICT"),
    ))
    assert money(load_all_transactions(db), "category", "amount") == {"Income": 5.00, "PayNow & FAST": -7.00}


def test_a_category_chosen_for_a_person_applies_in_both_directions(db):
    update_merchant_category(db, "JOHN TAN", "Donations")
    df = load_all_transactions(db)
    assert set(df[df["merchant"] == "JOHN TAN"]["category"]) == {"Donations"}


def test_there_is_nothing_to_show_without_a_database_or_transactions(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()
    assert load_all_transactions(empty_database(tmp_path / "empty.db")).empty


def test_category_names_are_complete_and_in_order(db):
    names = load_category_names(db)
    assert names == sorted(names)
    assert len(names) == len(set(names)) == 20
    assert {"Food & Drink", "Income", "Uncategorised"} <= set(names)


# ----------------------------------------------------------------------- views

def test_months_limit_every_view(everything):
    february = showing(months=["2025-02"], transfers=True, income=True)
    assert len(get_month_scoped(everything, february)) == 5
    assert len(get_full_view(everything, february)) == 5
    assert money(get_expense_view(everything, february), "merchant", "amount") == {
        "FAIRPRICE": -60.00, "SPOTIFY": -10.00, "WATSONS": -25.25,
    }


def test_no_choice_of_month_or_category_means_all(everything):
    assert len(get_month_scoped(everything, showing())) == 11
    assert len(get_full_view(everything, showing(income=True))) == 11


def test_the_month_view_ignores_the_category_choice(everything):
    assert len(get_month_scoped(everything, showing(["2025-01"], ["Transport"]))) == 6


def test_transfers_and_income_are_hidden_from_spending(expenses):
    assert set(expenses["category"]) == set(SPENDING)
    assert (expenses["amount"] < 0).all()


def test_transfers_are_spending_only_when_switched_on(everything):
    df = get_expense_view(everything, showing(transfers=True))
    assert set(df["category"]) == set(SPENDING) | {"Cash Withdrawals", "PayNow & FAST"}
    assert (df["amount"] < 0).all()


@pytest.mark.parametrize("category", ["Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers"])
def test_each_kind_of_transfer_follows_the_switch(everything, category):
    df = everything.assign(category=category)
    assert get_expense_view(df, showing()).empty
    assert len(get_expense_view(df, showing(transfers=True))) == 8


def test_a_category_choice_limits_spending_and_the_log(everything):
    chosen = showing(categories=["Transport", "Income"], income=True)
    assert set(get_expense_view(everything, chosen)["category"]) == {"Transport"}
    assert sorted(get_full_view(everything, chosen)["category"]) == ["Income"] * 3 + ["Transport"]


def test_the_log_hides_money_in_unless_switched_on(everything):
    assert len(get_full_view(everything, showing())) == 8
    assert (get_full_view(everything, showing())["amount"] < 0).all()
    assert len(get_full_view(everything, showing(income=True))) == 11


def test_views_do_not_change_the_loaded_data(everything):
    before = everything.copy()
    for view in (get_month_scoped, get_expense_view, get_full_view):
        for choices in (showing(), showing(["2025-01"], ["Transport"]), showing(transfers=True, income=True)):
            shown = view(everything, choices)
            shown["amount"] = 0
    pd.testing.assert_frame_equal(everything, before)


# ---------------------------------------------------------------------- totals

def test_spending_by_category(expenses):
    df = agg_by_category(expenses)
    assert money(df, "category", "spent") == SPENDING
    assert df["spent"].is_monotonic_decreasing


def test_share_of_each_category(expenses):
    df = agg_category_share(expenses)
    assert {k: round(v, 1) for k, v in zip(df["category"], df["share_pct"])} == {
        "Food & Drink": 60.8, "Health & Wellness": 15.3, "Subscriptions": 12.1, "Transport": 11.8,
    }


def test_spending_by_month(expenses):
    df = agg_monthly_trend(expenses)
    assert {(r.month, r.category): r.spent for r in df.itertuples()} == {
        ("2025-01", "Food & Drink"): 40.50, ("2025-01", "Subscriptions"): 10.00, ("2025-01", "Transport"): 19.50,
        ("2025-02", "Food & Drink"): 60.00, ("2025-02", "Subscriptions"): 10.00, ("2025-02", "Health & Wellness"): 25.25,
    }


def test_spending_by_day(expenses):
    df = agg_daily_spend(expenses)
    assert {(r.day, r.category): r.spent for r in df.itertuples()} == {
        (3, "Food & Drink"): 60.00, (5, "Subscriptions"): 10.00, (6, "Food & Drink"): 40.50,
        (6, "Subscriptions"): 10.00, (6, "Transport"): 19.50, (14, "Health & Wellness"): 25.25,
    }


def test_top_merchants(expenses):
    df = agg_top_merchants(expenses)
    assert [(r.merchant, r.total, r.txns) for r in df.itertuples()] == [
        ("FAIRPRICE", 100.50, 2), ("WATSONS", 25.25, 1), ("SPOTIFY", 20.00, 2), ("GRAB", 19.50, 1),
    ]
    assert agg_top_merchants(expenses, n=2)["merchant"].tolist() == ["FAIRPRICE", "WATSONS"]


def test_top_merchants_keeps_the_biggest_when_there_are_many(tmp_path):
    rows = [out("05/01/2025", f"SHOP {'ABCDEFGHIJKLMNOPQRST'[n]}{n}", f"{n + 1}.00") for n in range(20)]
    db = build(tmp_path / "finance.db", statement(*rows))
    top = agg_top_merchants(get_expense_view(load_all_transactions(db), showing()))
    assert top["total"].tolist() == list(range(20, 8, -1))


def test_running_total(expenses):
    df = agg_cumulative_spend(expenses)
    assert [(str(r.transaction_date.date()), round(r.cumulative_spend, 2)) for r in df.itertuples()] == [
        ("2025-01-05", 10.00), ("2025-01-06", 70.00), ("2025-02-03", 130.00),
        ("2025-02-06", 140.00), ("2025-02-14", 165.25),
    ]


def test_nothing_spent_gives_empty_totals_and_no_error(expenses):
    nothing = expenses.iloc[0:0]
    for total in (agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend,
                  agg_top_merchants, agg_cumulative_spend):
        assert total(nothing).empty, total.__name__
    assert get_budget_variance(nothing, add_missing_budget_rows(budgets(), [])).empty


# --------------------------------------------------------------------- budgets

def test_budgets_are_saved_and_replaced(db):
    assert load_budgets(db).empty
    save_budgets(db, budgets(transport=80.5, shopping=0.0))
    assert money(load_budgets(db), "category", "monthly_limit") == {"Transport": 80.5, "Shopping": 0.0}
    save_budgets(db, budgets(transport=90.0, shopping=20.0))
    assert query(db, "SELECT * FROM Budgets ORDER BY category") == [("Shopping", 20.0), ("Transport", 90.0)]


def test_budgets_survive_the_next_import(db):
    save_budgets(db, budgets(transport=80.0))
    add(db, statement(out("05/03/2025", "KOPITIAM", "1.50")))
    assert money(load_budgets(db), "category", "monthly_limit") == {"Transport": 80.0}


def test_a_database_from_before_budgets_can_save_one(db):
    with connect(db) as conn:
        conn.execute("DROP TABLE Budgets")
    assert load_budgets(db).empty
    save_budgets(db, budgets(transport=80.0))
    assert money(load_budgets(db), "category", "monthly_limit") == {"Transport": 80.0}


def test_categories_without_a_budget_are_listed_with_zero():
    df = add_missing_budget_rows(budgets(transport=80.0), ["Shopping", "Transport", "Utilities"])
    assert list(zip(df["category"], df["monthly_limit"])) == [("Transport", 80.0), ("Shopping", 0.0), ("Utilities", 0.0)]


def test_a_budget_for_a_category_with_no_transactions_is_kept():
    df = add_missing_budget_rows(budgets(donations=15.0), ["Shopping"])
    assert money(df, "category", "monthly_limit") == {"Donations": 15.0, "Shopping": 0.0}


def test_spending_is_compared_with_the_budget(expenses):
    limits = pd.DataFrame(
        [("Food & Drink", 80.0), ("Transport", 39.0), ("Shopping", 10.0), ("Utilities", 0.0)],
        columns=["category", "monthly_limit"],
    )
    df = get_budget_variance(expenses, limits, months=2).set_index("category")
    assert df[["monthly_limit", "spent", "remaining"]].round(2).T.to_dict("list") == {
        "Food & Drink": [160.00, 100.50, 59.50],
        "Transport": [78.00, 19.50, 58.50],
        "Shopping": [20.00, 0.00, 20.00],             # a limit and no spending
        "Health & Wellness": [0.00, 25.25, -25.25],   # spending and no limit
        "Subscriptions": [0.00, 20.00, -20.00],
    }                                                 # Utilities has neither
    assert df.loc["Transport", "utilisation_pct"] == pytest.approx(25.0)
    assert df.loc["Food & Drink", "utilisation_pct"] == pytest.approx(62.8125)


def test_comparing_does_not_change_the_saved_limits(expenses):
    limits = budgets(transport=39.0)
    get_budget_variance(expenses, limits, months=2)
    assert limits["monthly_limit"].tolist() == [39.0]


def test_one_month_is_compared_with_one_months_limit(expenses):
    df = get_budget_variance(expenses, budgets(transport=39.0)).set_index("category")
    assert df.loc["Transport", "monthly_limit"] == 39.0


# --------------------------------------------------------- changing a category

def test_a_new_category_applies_to_every_transaction_of_that_merchant_only(db):
    before = load_all_transactions(db).set_index("transaction_id")["category"]
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    df = load_all_transactions(db).set_index("transaction_id")
    changed = df["category"] != before
    assert df[changed]["merchant"].tolist() == ["FAIRPRICE"] * 2
    assert set(df[changed]["category"]) == {"Shopping"}


def test_a_merchant_with_quotes_in_its_name_can_be_changed(db):
    add(db, statement(out("05/03/2025", "DE'LONGHI", "1.00"), out("05/03/2025", "X'; DROP TABLE MERCHANTS; --", "1.00")))
    update_merchant_category(db, "DE'LONGHI", "Shopping")
    update_merchant_category(db, "X'; DROP TABLE MERCHANTS; --", "Donations")
    df = load_all_transactions(db)
    assert set(df[df["merchant"].str.contains("'")]["category"]) == {"Shopping", "Donations"}


def test_a_category_that_does_not_exist_changes_nothing(db):
    before = query(db, "SELECT * FROM Merchants"), query(db, "SELECT * FROM Categories")
    update_merchant_category(db, "FAIRPRICE", "No Such Category")
    assert (query(db, "SELECT * FROM Merchants"), query(db, "SELECT * FROM Categories")) == before
