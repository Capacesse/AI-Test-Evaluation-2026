"""
The numbers behind the dashboard: dashboard/data.py.

Most tests use one small ledger, imported through the real pipeline, so that every expected
total below can be added up by hand from LEDGER.
"""

import sqlite3
from contextlib import closing
from io import BytesIO

import pandas as pd
import pytest

from core.bootstrap import ensure_database
from core.loader import build_code_cache, load_transactions
from core.transformer import extract, transform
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

LEDGER = """\
Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code
05/01/2025,Fairprice,100.00,,POS
05/01/2025,Kopitiam,10.00,,POS
20/01/2025,Grab,30.00,,
25/01/2025,Salary Credit,,3000.00,IBG
31/01/2025,Cash Machine,200.00,,AWL
05/02/2025,Kopitiam,25.00,,POS
10/02/2025,John Tan,50.00,,ICT
11/02/2025,John Tan,,60.00,ICT
12/02/2025,Top-up to PayLah!,40.00,,ITR
20/02/2025,Netflix.com,15.50,,MST
01/03/2025,Mystery,5.25,,
02/03/2025,Fairprice,,12.00,POS
"""


def make_database(path, statement):
    ensure_database(str(path))
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DELETE FROM Transactions")
        conn.execute("DELETE FROM Merchants")
        load_transactions(
            conn, transform(extract(BytesIO(statement.encode()))), build_code_cache(conn)
        )
        conn.commit()
    return str(path)


@pytest.fixture
def db(tmp_path):
    return make_database(tmp_path / "finance.db", LEDGER)


@pytest.fixture
def df(db):
    return load_all_transactions(db)


def choose(df, months=None, categories=None, transfers=False, income=False):
    """The sidebar's choices. At first it has every month and category selected."""
    return FilterState(
        selected_months=sorted(df["month"].unique()) if months is None else months,
        selected_categories=sorted(df["category"].unique()) if categories is None else categories,
        show_transfers=transfers,
        show_income=income,
    )


@pytest.fixture
def expenses(df):
    """What the spending charts are drawn from when nothing has been filtered."""
    return get_expense_view(df, choose(df))


def merchants(view):
    return sorted(view["merchant"])


# ── Loading ──────────────────────────────────────────────────────────────────


def test_transactions_are_loaded_newest_first(df):
    assert len(df) == 12
    assert df["transaction_date"].is_monotonic_decreasing
    newest = df.iloc[0]
    assert newest["transaction_date"] == pd.Timestamp("2025-03-02")
    assert (newest["merchant"], newest["amount"]) == ("FAIRPRICE", 12.00)


def test_each_transaction_has_its_details(df):
    row = df[df["merchant"] == "NETFLIX.COM"].iloc[0]
    assert row["transaction_date"] == pd.Timestamp("2025-02-20")
    assert (row["month"], row["day"]) == ("2025-02", 20)
    assert (row["amount"], bool(row["is_expense"])) == (-15.50, True)
    assert (row["description"], row["transaction_code"]) == ("NETFLIX.COM", "MST")
    assert row["category"] == "Subscriptions"
    assert row["code_description"] == "Debit Card Transaction"


def test_transactions_without_a_bank_code_are_loaded_too(df):
    grab = df[df["merchant"] == "GRAB"]
    assert len(grab) == 1
    assert grab["transaction_code"].isna().all()


@pytest.mark.parametrize("order", ["paid first", "received first"])
def test_two_way_code_is_judged_for_each_transaction(tmp_path, order):
    """The merchant is stored once, but money to and from John is not the same category."""
    lines = ["10/02/2025,John Tan,50.00,,ICT", "11/02/2025,John Tan,,60.00,ICT"]
    if order == "received first":
        lines.reverse()
    heading = LEDGER.splitlines()[0]
    df = load_all_transactions(
        make_database(tmp_path / "finance.db", "\n".join([heading, *lines]) + "\n")
    )
    assert dict(zip(df["amount"], df["category"])) == {-50.0: "PayNow & FAST", 60.0: "Income"}


def test_missing_database_gives_nothing_and_is_not_created(tmp_path):
    path = tmp_path / "missing.db"
    assert load_all_transactions(str(path)).empty
    assert load_category_names(str(path)) == []
    assert load_budgets(str(path)).empty
    assert not path.exists()


def test_category_names_are_sorted_and_include_unused_ones(db):
    names = load_category_names(db)
    assert names == sorted(names)
    assert len(names) == len(set(names))
    assert {"Food & Drink", "Insurance", "Uncategorised"} <= set(names)


# ── Filtering ────────────────────────────────────────────────────────────────


def test_month_scope_follows_the_months_only(df):
    scope = get_month_scoped(df, choose(df, months=["2025-02"], categories=["Transport"]))
    assert merchants(scope) == [
        "JOHN TAN", "JOHN TAN", "KOPITIAM", "NETFLIX.COM", "TOP-UP TO PAYLAH!",
    ]
    assert scope["amount"].sum() == pytest.approx(60 - 25 - 50 - 40 - 15.50)

    two = get_month_scoped(df, choose(df, months=["2025-01", "2025-03"]))
    assert set(two["month"]) == {"2025-01", "2025-03"}
    assert len(two) == 7


def test_spending_hides_income_and_transfers(expenses):
    assert merchants(expenses) == [
        "FAIRPRICE", "GRAB", "KOPITIAM", "KOPITIAM", "MYSTERY", "NETFLIX.COM",
    ]
    assert (expenses["amount"] < 0).all()


def test_spending_can_include_transfers(df):
    view = get_expense_view(df, choose(df, transfers=True))
    assert merchants(view) == [
        "CASH MACHINE", "FAIRPRICE", "GRAB", "JOHN TAN", "KOPITIAM", "KOPITIAM",
        "MYSTERY", "NETFLIX.COM", "TOP-UP TO PAYLAH!",
    ]
    assert (view["amount"] < 0).all()


def test_spending_never_includes_income(df):
    view = get_expense_view(df, choose(df, transfers=True, income=True))
    assert (view["amount"] < 0).all()


def test_spending_follows_the_months_and_categories(df):
    food = choose(df, categories=["Food & Drink"])
    assert merchants(get_expense_view(df, food)) == ["FAIRPRICE", "KOPITIAM", "KOPITIAM"]

    february = choose(df, months=["2025-02"])
    assert merchants(get_expense_view(df, february)) == ["KOPITIAM", "NETFLIX.COM"]

    both = choose(df, months=["2025-02", "2025-03"], categories=["Food & Drink", "Transport"])
    assert merchants(get_expense_view(df, both)) == ["KOPITIAM"]


def test_log_hides_income_only(df):
    view = get_full_view(df, choose(df))
    assert len(view) == 9
    assert (view["amount"] < 0).all()
    assert {"CASH MACHINE", "JOHN TAN", "TOP-UP TO PAYLAH!"} <= set(view["merchant"])


def test_log_can_include_income(df):
    view = get_full_view(df, choose(df, income=True))
    assert len(view) == 12
    assert sorted(view[view["amount"] > 0]["amount"]) == [12.00, 60.00, 3000.00]


def test_log_follows_the_months_and_categories(df):
    view = get_full_view(df, choose(df, months=["2025-02"], income=True))
    assert len(view) == 5
    view = get_full_view(df, choose(df, categories=["Income"], income=True))
    assert merchants(view) == ["JOHN TAN", "SALARY CREDIT"]
    view = get_full_view(df, choose(df, months=["2025-01"], categories=["Food & Drink"]))
    assert merchants(view) == ["FAIRPRICE", "KOPITIAM"]


@pytest.mark.parametrize("view", [get_month_scoped, get_expense_view, get_full_view])
def test_clearing_a_filter_shows_everything(df, view):
    cleared = view(df, choose(df, months=[], categories=[], income=True))
    assert merchants(cleared) == merchants(view(df, choose(df, income=True)))


# ── Adding up ────────────────────────────────────────────────────────────────


def test_spend_by_category_is_largest_first(expenses):
    result = agg_by_category(expenses)
    assert result[["category", "spent"]].values.tolist() == [
        ["Food & Drink", 135.00],
        ["Transport", 30.00],
        ["Subscriptions", 15.50],
        ["Uncategorised", 5.25],
    ]


def test_category_shares_are_percentages_of_the_total(expenses):
    result = agg_category_share(expenses)
    assert dict(zip(result["category"], result["share_pct"])) == pytest.approx(
        {"Food & Drink": 72.7, "Transport": 16.2, "Subscriptions": 8.3, "Uncategorised": 2.8}
    )


def test_monthly_trend_keeps_months_and_categories_apart(expenses):
    result = agg_monthly_trend(expenses)
    assert result[["month", "category", "spent"]].values.tolist() == [
        ["2025-01", "Food & Drink", 110.00],
        ["2025-01", "Transport", 30.00],
        ["2025-02", "Food & Drink", 25.00],
        ["2025-02", "Subscriptions", 15.50],
        ["2025-03", "Uncategorised", 5.25],
    ]


def test_daily_spend_is_by_day_of_the_month(expenses):
    result = agg_daily_spend(expenses)
    assert result[["day", "category", "spent"]].values.tolist() == [
        [1, "Uncategorised", 5.25],
        [5, "Food & Drink", 135.00],
        [20, "Subscriptions", 15.50],
        [20, "Transport", 30.00],
    ]


def test_top_merchants_are_largest_first_with_their_count(expenses):
    result = agg_top_merchants(expenses)
    assert result[["merchant", "category", "total", "txns"]].values.tolist() == [
        ["FAIRPRICE", "Food & Drink", 100.00, 1],
        ["KOPITIAM", "Food & Drink", 35.00, 2],
        ["GRAB", "Transport", 30.00, 1],
        ["NETFLIX.COM", "Subscriptions", 15.50, 1],
        ["MYSTERY", "Uncategorised", 5.25, 1],
    ]


def test_equal_purchases_all_count():
    coffees = pd.DataFrame(
        {"merchant": "KOPITIAM", "category": "Food & Drink", "amount": [-1.50, -1.50, -1.50]}
    )
    result = agg_top_merchants(coffees)
    assert result[["merchant", "total", "txns"]].values.tolist() == [["KOPITIAM", 4.50, 3]]


def test_top_merchants_keeps_only_the_largest():
    many = pd.DataFrame({
        "merchant": [f"SHOP {n}" for n in range(1, 21)],
        "category": "Shopping",
        "amount": [-float(n) for n in range(1, 21)],
    })
    assert agg_top_merchants(many)["merchant"].tolist() == [f"SHOP {n}" for n in range(20, 8, -1)]
    assert agg_top_merchants(many, n=2)["merchant"].tolist() == ["SHOP 20", "SHOP 19"]


def test_cumulative_spend_runs_from_the_oldest_day(expenses):
    result = agg_cumulative_spend(expenses)
    days = result["transaction_date"].dt.strftime("%Y-%m-%d")
    assert list(zip(days, result["cumulative_spend"])) == [
        ("2025-01-05", 110.00),
        ("2025-01-20", 140.00),
        ("2025-02-05", 165.00),
        ("2025-02-20", 180.50),
        ("2025-03-01", 185.75),
    ]


@pytest.mark.parametrize(
    "add_up",
    [agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend,
     agg_top_merchants, agg_cumulative_spend],
)
def test_nothing_spent_adds_up_to_nothing(expenses, add_up):
    assert add_up(expenses.iloc[0:0]).empty


# ── Budgets ──────────────────────────────────────────────────────────────────


def budgets(**limits):
    """A budget table. Underscores stand for the spaces in a category's name."""
    rows = [(name.replace("_", " "), float(limit)) for name, limit in limits.items()]
    return pd.DataFrame(rows, columns=["category", "monthly_limit"])


def as_dict(table, column="monthly_limit"):
    assert table["category"].is_unique
    return dict(zip(table["category"], table[column]))


def test_new_database_has_no_budgets(db):
    assert load_budgets(db).empty


def test_saved_budgets_are_loaded_again(db):
    save_budgets(db, budgets(Transport=120.5, Shopping=0))
    assert as_dict(load_budgets(db)) == {"Transport": 120.5, "Shopping": 0.0}


def test_saving_budgets_replaces_the_old_ones(db):
    save_budgets(db, budgets(Transport=120, Shopping=80))
    save_budgets(db, budgets(Transport=150))
    assert as_dict(load_budgets(db)) == {"Transport": 150.0}


def test_database_from_before_there_were_budgets(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE Budgets")
        conn.commit()
    assert load_budgets(db).empty
    save_budgets(db, budgets(Transport=120))
    assert as_dict(load_budgets(db)) == {"Transport": 120.0}


def test_categories_without_a_budget_get_a_zero_row():
    table = add_missing_budget_rows(budgets(Transport=120), ["Shopping", "Transport", "Utilities"])
    assert as_dict(table) == {"Transport": 120.0, "Shopping": 0.0, "Utilities": 0.0}


def test_budget_of_a_category_with_no_transactions_is_kept():
    assert as_dict(add_missing_budget_rows(budgets(Insurance=90), ["Shopping"])) == {
        "Insurance": 90.0, "Shopping": 0.0,
    }


def test_budget_rows_start_from_nothing(db):
    assert as_dict(add_missing_budget_rows(load_budgets(db), ["Shopping"])) == {"Shopping": 0.0}


def test_budget_is_compared_with_spending(expenses):
    table = get_budget_variance(
        expenses, budgets(Transport=120, Subscriptions=10, Insurance=90, Utilities=0)
    )
    assert as_dict(table, "spent") == {
        "Food & Drink": 135.00, "Transport": 30.00, "Subscriptions": 15.50,
        "Uncategorised": 5.25, "Insurance": 0.0,
    }
    assert as_dict(table) == {
        "Food & Drink": 0.0, "Transport": 120.0, "Subscriptions": 10.0,
        "Uncategorised": 0.0, "Insurance": 90.0,
    }
    left = as_dict(table, "remaining")
    assert (left["Transport"], left["Subscriptions"]) == (90.0, -5.5)
    used = as_dict(table, "utilisation_pct")
    assert (used["Transport"], used["Subscriptions"], used["Insurance"]) == (25.0, 155.0, 0.0)


def test_budget_is_multiplied_by_the_months_shown(expenses):
    table = get_budget_variance(expenses, budgets(Transport=120, Subscriptions=10), months=3)
    limits, left = as_dict(table), as_dict(table, "remaining")
    assert (limits["Transport"], limits["Subscriptions"]) == (360.0, 30.0)
    assert (left["Transport"], left["Subscriptions"]) == (330.0, 14.5)
    assert as_dict(table, "spent")["Transport"] == 30.00


def test_comparing_budgets_does_not_change_them(expenses):
    monthly = budgets(Transport=120)
    get_budget_variance(expenses, monthly, months=3)
    assert as_dict(monthly) == {"Transport": 120.0}


# ── Changing a merchant's category ───────────────────────────────────────────


def test_new_category_applies_to_every_transaction_of_the_merchant(db):
    before = load_all_transactions(db)
    update_merchant_category(db, "KOPITIAM", "Entertainment")
    after = load_all_transactions(db)

    changed = after["merchant"] == "KOPITIAM"
    assert after[changed]["category"].tolist() == ["Entertainment", "Entertainment"]
    assert after[~changed].equals(before[~changed])


def test_new_category_applies_to_a_merchant_with_a_two_way_code(db):
    update_merchant_category(db, "JOHN TAN", "Education")
    after = load_all_transactions(db)
    assert set(after[after["merchant"] == "JOHN TAN"]["category"]) == {"Education"}


def test_unknown_category_changes_nothing(db):
    before = load_all_transactions(db)
    update_merchant_category(db, "KOPITIAM", "Not a category")
    assert load_all_transactions(db).equals(before)
