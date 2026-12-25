"""The figures behind the dashboard (dashboard/data.py). Expected values are in helpers.py."""

import sqlite3
from contextlib import closing

import pandas as pd
import pytest

from helpers import (
    THREE_MONTHS, import_statement, make_database, merchant_categories, query, statement,
)

from dashboard.data import (
    EXCLUDE_FROM_SPEND, FilterState, add_missing_budget_rows, agg_by_category, agg_category_share,
    agg_cumulative_spend, agg_daily_spend, agg_monthly_trend, agg_top_merchants,
    get_budget_variance, get_expense_view, get_full_view, get_month_scoped, load_all_transactions,
    load_budgets, load_category_names, save_budgets, update_merchant_category,
)


@pytest.fixture
def db(tmp_path):
    return make_database(tmp_path / "finance.db")


@pytest.fixture
def df(db):
    return load_all_transactions(db)


@pytest.fixture
def spending(df):
    return get_expense_view(df, choose())


def choose(months=(), categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(list(months), list(categories), transfers, income)


def total(df) -> float:
    return round(float(df["amount"].sum()), 2)


def as_dict(df, keys, value) -> dict:
    """{key: value}, or {(key, key): value} when there are several keys."""
    names = [keys] if isinstance(keys, str) else keys
    index = [row[0] if len(names) == 1 else tuple(row) for row in df[names].values.tolist()]
    assert len(set(index)) == len(index), "a group appears twice"
    return dict(zip(index, df[value].astype(float).round(2).tolist()))


SPENT_BY_CATEGORY = {
    "Insurance": 200.0, "Food & Drink": 106.25, "Transport": 37.0, "Subscriptions": 31.0,
    "Uncategorised": 9.75,
}

# --------------------------------------------------------------------------- loading


def test_transactions_are_loaded_newest_first(df):
    assert len(df) == 15
    assert df["transaction_date"].is_monotonic_decreasing
    first, last = df.iloc[0], df.iloc[-1]
    assert (first["merchant"], first["amount"], first["month"], first["day"]) == (
        "SALARY ACME", 3100.0, "2025-03", 25
    )
    assert (last["month"], last["day"]) == ("2025-01", 3)


def test_each_transaction_carries_what_the_dashboard_shows(df):
    row = df[df["merchant"] == "AIA PREMIUM"].iloc[0]
    assert row["transaction_date"] == pd.Timestamp("2025-02-10")
    assert (row["amount"], row["description"], row["transaction_code"], row["category"]) == (
        -200.0, "AIA PREMIUM", "AIA", "Insurance"
    )
    assert row["code_description"] == "Bill Payment to AIA"
    assert df["is_expense"].tolist() == (df["amount"] < 0).tolist()
    # Transactions without a listed code are still loaded.
    assert df.loc[df["merchant"] == "GRAB", "transaction_code"].isna().tolist() == [True, True]


def test_money_in_and_out_with_one_person_is_told_apart(df):
    """ICT covers both directions, so the category follows each transaction, not the merchant."""
    alice = df[df["merchant"] == "PAYNOW ALICE TAN"]
    assert as_dict(alice, "category", "amount") == {"PayNow & FAST": -30.0, "Income": 12.0}


@pytest.mark.parametrize("first_amount", [("5.00", ""), ("", "5.00")], ids=["out first", "in first"])
def test_the_direction_does_not_depend_on_which_came_first(tmp_path, first_amount):
    db = make_database(tmp_path / "finance.db", statement(
        ("2025-01-01", "PAYNOW BOB", *first_amount, "ICT"),
        ("2025-01-02", "PAYNOW BOB", "7.00", "", "ICT"),
        ("2025-01-03", "PAYNOW BOB", "", "9.00", "ICT"),
    ))
    df = load_all_transactions(db)
    assert (df["category"] == "Income").tolist() == (df["amount"] > 0).tolist()
    assert (df["category"] == "PayNow & FAST").tolist() == (df["amount"] < 0).tolist()


def test_a_category_the_user_chose_replaces_both_directions(db):
    update_merchant_category(db, "PAYNOW ALICE TAN", "Education")
    df = load_all_transactions(db)
    assert set(df.loc[df["merchant"] == "PAYNOW ALICE TAN", "category"]) == {"Education"}


def test_a_missing_database_gives_empty_results(tmp_path):
    nowhere = str(tmp_path / "nowhere.db")
    assert load_all_transactions(nowhere).empty
    assert load_category_names(nowhere) == []
    assert load_budgets(nowhere).empty
    assert not (tmp_path / "nowhere.db").exists()


def test_every_category_is_offered_in_order(db):
    names = load_category_names(db)
    assert names == sorted(names)
    assert names == sorted(name for (name,) in query(db, "SELECT name FROM Categories"))
    assert "Uncategorised" in names


# --------------------------------------------------------------------------- filters


@pytest.mark.parametrize("months, money, rows", [
    ([], 5548.0, 15),
    (["2025-01"], 2808.25, 6),
    (["2025-02"], -273.25, 5),
    (["2025-01", "2025-03"], 5821.25, 10),
])
def test_month_scope_keeps_everything_in_the_chosen_months(df, months, money, rows):
    scoped = get_month_scoped(df, choose(months, ["Transport"]))
    assert (total(scoped), len(scoped)) == (money, rows)


@pytest.mark.parametrize("state, spent, rows", [
    (choose(), -384.0, 9),
    (choose(income=True), -384.0, 9),                         # money in is never spending
    (choose(transfers=True), -564.0, 12),
    (choose(["2025-01"]), -61.75, 3),
    (choose(["2025-01"], transfers=True), -191.75, 5),
    (choose([], ["Food & Drink", "Transport"]), -143.25, 5),
    (choose(["2025-03"], ["Food & Drink", "Transport"]), -37.0, 2),
    (choose([], ["Transfers"]), 0.0, 0),
    (choose([], ["Transfers"], transfers=True), -50.0, 1),
    (choose([], ["PayNow & FAST", "Income"], transfers=True, income=True), -30.0, 1),
    (choose(["2024-12"]), 0.0, 0),
])
def test_expense_view_holds_only_spending(df, state, spent, rows):
    view = get_expense_view(df, state)
    assert (total(view), len(view)) == (spent, rows)
    if not state.show_transfers:
        assert not set(view["category"]) & set(EXCLUDE_FROM_SPEND)


@pytest.mark.parametrize("state, money, rows", [
    (choose(), -564.0, 12),                                   # the log does list transfers
    (choose(income=True), 5548.0, 15),
    (choose(["2025-02"]), -285.25, 4),
    (choose(["2025-02"], income=True), -273.25, 5),
    (choose([], ["Food & Drink"]), -106.25, 3),
    (choose([], ["Income"]), 0.0, 0),
    (choose(["2025-02"], ["Income"], income=True), 12.0, 1),
])
def test_full_view_adds_income_when_asked(df, state, money, rows):
    view = get_full_view(df, state)
    assert (total(view), len(view)) == (money, rows)


def test_everything_that_is_not_spending_is_excluded():
    assert set(EXCLUDE_FROM_SPEND) == {
        "Income", "Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers",
    }


# -------------------------------------------------------------------- chart summaries


def test_spend_by_category_largest_first(spending):
    result = agg_by_category(spending)
    assert as_dict(result, "category", "spent") == SPENT_BY_CATEGORY
    assert result["category"].tolist() == list(SPENT_BY_CATEGORY)


def test_category_share_is_a_percentage_of_the_total(spending):
    result = agg_category_share(spending)
    assert dict(zip(result["category"], result["share_pct"])) == {
        "Insurance": 52.1, "Food & Drink": 27.7, "Transport": 9.6, "Subscriptions": 8.1,
        "Uncategorised": 2.5,
    }


def test_monthly_trend(spending):
    assert as_dict(agg_monthly_trend(spending), ["month", "category"], "spent") == {
        ("2025-01", "Food & Drink"): 46.25, ("2025-01", "Subscriptions"): 15.5,
        ("2025-02", "Food & Drink"): 60.0, ("2025-02", "Insurance"): 200.0,
        ("2025-02", "Subscriptions"): 15.5, ("2025-02", "Uncategorised"): 9.75,
        ("2025-03", "Transport"): 37.0,
    }


def test_daily_spend_is_by_day_of_the_month(spending):
    assert as_dict(agg_daily_spend(spending), ["day", "category"], "spent") == {
        (3, "Food & Drink"): 100.0, (3, "Subscriptions"): 31.0, (5, "Transport"): 37.0,
        (10, "Food & Drink"): 6.25, (10, "Insurance"): 200.0, (20, "Uncategorised"): 9.75,
    }


def test_top_merchants_largest_first(spending):
    result = agg_top_merchants(spending)
    assert [(r.merchant, r.category, round(r.total, 2), r.txns) for r in result.itertuples()] == [
        ("AIA PREMIUM", "Insurance", 200.0, 1), ("FAIRPRICE", "Food & Drink", 100.0, 2),
        ("GRAB", "Transport", 37.0, 2), ("NETFLIX.COM", "Subscriptions", 31.0, 2),
        ("MYSTERY KIOSK (A+B)", "Uncategorised", 9.75, 1),
        ("KOPITIAM BISHAN", "Food & Drink", 6.25, 1),
    ]
    assert agg_top_merchants(spending, n=2)["merchant"].tolist() == ["AIA PREMIUM", "FAIRPRICE"]


def test_top_merchants_stops_at_twelve(tmp_path):
    rows = [("2025-01-05", f"STALL {chr(65 + i)}", f"{i + 1}.00", "", "POS") for i in range(15)]
    db = make_database(tmp_path / "finance.db", statement(*rows))
    result = agg_top_merchants(get_expense_view(load_all_transactions(db), choose()))
    assert result["total"].tolist() == [float(n) for n in range(15, 3, -1)]


def test_running_total_grows_day_by_day(spending):
    result = agg_cumulative_spend(spending)
    days = result["transaction_date"].dt.strftime("%Y-%m-%d").tolist()
    assert list(zip(days, result["cumulative_spend"].round(2))) == [
        ("2025-01-03", 55.5), ("2025-01-10", 61.75), ("2025-02-03", 137.25),
        ("2025-02-10", 337.25), ("2025-02-20", 347.0), ("2025-03-05", 384.0),
    ]


def test_summaries_of_nothing_are_empty(spending):
    nothing = spending.iloc[0:0]
    for summarise in (agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend,
                      agg_top_merchants, agg_cumulative_spend):
        assert summarise(nothing).empty, summarise.__name__


# --------------------------------------------------------------------------- budgets


def budgets(**limits) -> pd.DataFrame:
    names = {"food": "Food & Drink", "insurance": "Insurance", "shopping": "Shopping",
             "transport": "Transport"}
    return pd.DataFrame(
        [(names[k], float(v)) for k, v in limits.items()], columns=["category", "monthly_limit"]
    )


def test_budgets_are_saved_and_replaced(db):
    assert load_budgets(db).empty
    save_budgets(db, budgets(food=300, transport=80.5))
    assert as_dict(load_budgets(db), "category", "monthly_limit") == {
        "Food & Drink": 300.0, "Transport": 80.5,
    }
    save_budgets(db, budgets(food=250, transport=80.5))
    assert as_dict(load_budgets(db), "category", "monthly_limit") == {
        "Food & Drink": 250.0, "Transport": 80.5,
    }


def test_an_older_database_without_budgets_still_opens(tmp_path):
    old = tmp_path / "old.db"
    with closing(sqlite3.connect(old)) as conn:
        conn.execute("CREATE TABLE Categories (category_id INTEGER, name TEXT)")
    assert load_budgets(str(old)).empty


def test_categories_without_a_budget_get_a_zero_row():
    result = add_missing_budget_rows(budgets(food=300), ["Food & Drink", "Transport", "Insurance"])
    assert result.values.tolist() == [["Food & Drink", 300.0], ["Transport", 0.0], ["Insurance", 0.0]]
    assert add_missing_budget_rows(budgets(), []).empty


@pytest.mark.parametrize("months", [1, 3])
def test_spending_is_compared_with_the_limit_for_the_months_shown(spending, months):
    limits = budgets(food=50, shopping=20, transport=0)
    result = get_budget_variance(spending, limits, months).set_index("category")

    assert set(result.index) == {*SPENT_BY_CATEGORY, "Shopping"}
    food = result.loc["Food & Drink"]
    assert (food["monthly_limit"], round(food["spent"], 2)) == (50.0 * months, 106.25)
    assert round(food["remaining"], 2) == 50.0 * months - 106.25
    assert round(food["utilisation_pct"], 1) == round(106.25 / (50 * months) * 100, 1)
    # A budget nobody touched, and spending nobody budgeted for.
    assert result.loc["Shopping", ["monthly_limit", "spent"]].tolist() == [20.0 * months, 0.0]
    assert result.loc["Insurance", ["monthly_limit", "spent"]].tolist() == [0.0, 200.0]
    # The caller's table still holds the monthly limits, because it is saved later.
    assert limits["monthly_limit"].tolist() == [50.0, 20.0, 0.0]


def test_one_month_is_the_default_for_the_comparison(spending):
    result = get_budget_variance(spending, budgets(food=50)).set_index("category")
    assert result.loc["Food & Drink", "monthly_limit"] == 50.0


def test_categories_with_no_limit_and_no_spending_are_not_compared(spending):
    result = get_budget_variance(spending, budgets(shopping=0), 3)
    assert "Shopping" not in set(result["category"])


# --------------------------------------------------------------- changing a category


def test_changing_a_category_shows_at_once_and_only_for_that_merchant(db):
    before = load_all_transactions(db).set_index("transaction_id")["category"]
    stored = merchant_categories(db)

    update_merchant_category(db, "FAIRPRICE", "Shopping")

    df = load_all_transactions(db).set_index("transaction_id")
    fairprice = df["merchant"] == "FAIRPRICE"
    assert df.loc[fairprice, "category"].tolist() == ["Shopping", "Shopping"]
    assert df.loc[~fairprice, "category"].equals(before[~fairprice])
    assert merchant_categories(db) == {**stored, "FAIRPRICE": "Shopping"}


def test_merchants_with_similar_names_are_left_alone(tmp_path):
    db = make_database(tmp_path / "finance.db", statement(
        ("2025-01-05", "GRAB", "5.00", "", ""), ("2025-01-05", "GRABFOOD BISHAN", "5.00", "", ""),
    ))
    update_merchant_category(db, "GRAB", "Entertainment")
    assert merchant_categories(db) == {"GRAB": "Entertainment", "GRAB FOOD": "Food & Drink"}


def test_an_unknown_category_or_merchant_changes_nothing(db):
    stored = merchant_categories(db)
    update_merchant_category(db, "FAIRPRICE", "No Such Category")
    update_merchant_category(db, "NO SUCH MERCHANT", "Shopping")
    assert merchant_categories(db) == stored


def test_names_with_quotes_are_handled(tmp_path):
    db = make_database(tmp_path / "finance.db", statement(
        ("2025-01-05", "MCDONALDS", "5.00", "", ""), ("2025-01-05", 'JOE"S; DROP', "5.00", "", ""),
    ))
    for name in ("MCDONALD'S", 'JOE"S; DROP'):
        update_merchant_category(db, name, "Entertainment")
        assert merchant_categories(db)[name] == "Entertainment"


def test_saving_budgets_does_not_disturb_transactions(db):
    save_budgets(db, budgets(food=300))
    assert len(load_all_transactions(db)) == 15
    assert import_statement(db, THREE_MONTHS) == (0, 15)
