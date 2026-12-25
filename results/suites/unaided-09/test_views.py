"""What the dashboard works out from the database: dashboard/data.py.

The statement below is small enough to add up by hand.
"""

import sqlite3
from contextlib import closing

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

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

STATEMENT = f"""{HEADING}
25/02/2025,SALARY,,3000.00,SAL
31/12/2024,GRAB,20.00,,
02/01/2025,FAIRPRICE,40.00,,POS
02/01/2025,STARBUCKS,10.00,,MST
05/01/2025,SPOTIFY,9.90,,MST
10/01/2025,TOP-UP TO PAYLAH!,100.00,,ITR
12/01/2025,JOHN TAN,30.00,,ICT
15/01/2025,CASH MACHINE,200.00,,AWL
25/01/2025,SALARY,,3000.00,SAL
02/02/2025,FAIRPRICE,60.00,,POS
05/02/2025,SPOTIFY,9.90,,MST
14/02/2025,QWERTY TRADING,25.50,,POS
17/02/2025,JOHN TAN,,45.00,ICT
20/02/2025,QWERTY TRADING,,5.50,POS
28/02/2025,MYSTERY PAYEE,12.00,,
"""
MONTHS = ["2024-12", "2025-01", "2025-02"]

# Spending without transfers, PayNow and cash
SPENDING = [
    ("2024-12-31", "GRAB", 20.00),
    ("2025-01-02", "FAIRPRICE", 40.00),
    ("2025-01-02", "STARBUCKS", 10.00),
    ("2025-01-05", "SPOTIFY", 9.90),
    ("2025-02-02", "FAIRPRICE", 60.00),
    ("2025-02-05", "SPOTIFY", 9.90),
    ("2025-02-14", "QWERTY TRADING", 25.50),
    ("2025-02-28", "MYSTERY PAYEE", 12.00),
]
TRANSFERS = [
    ("2025-01-10", "TOP-UP TO PAYLAH!", 100.00),
    ("2025-01-12", "JOHN TAN", 30.00),
    ("2025-01-15", "CASH MACHINE", 200.00),
]
DEPOSITS = [
    ("2025-01-25", "SALARY", -3000.00),
    ("2025-02-17", "JOHN TAN", -45.00),
    ("2025-02-20", "QWERTY TRADING", -5.50),
    ("2025-02-25", "SALARY", -3000.00),
]


@pytest.fixture
def db(tmp_path) -> str:
    export = tmp_path / "export.csv"
    export.write_text(STATEMENT, encoding="utf-8")
    path = str(tmp_path / "finance.db")
    ensure_database(path, sample_csv=export)
    return path


@pytest.fixture
def transactions(db) -> pd.DataFrame:
    return load_all_transactions(db)


@pytest.fixture
def spending(transactions) -> pd.DataFrame:
    return get_expense_view(transactions, filters())


def filters(months=(), categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(
        selected_months=list(months),
        selected_categories=list(categories),
        show_transfers=transfers,
        show_income=income,
    )


def rows(df: pd.DataFrame) -> list[tuple]:
    """(date, merchant, amount spent) of each transaction, oldest first."""
    return sorted(
        (str(r.transaction_date)[:10], r.merchant, -r.amount) for r in df.itertuples()
    )


def table(df: pd.DataFrame, *keys: str, value: str = "spent") -> dict:
    """{key: value} of an aggregate, checking that no key comes up twice."""
    labels = [k[0] if len(keys) == 1 else k for k in df[list(keys)].itertuples(index=False, name=None)]
    assert len(set(labels)) == len(labels)
    return dict(zip(labels, df[value]))


# --- loading -----------------------------------------------------------------


def test_transactions_are_loaded_newest_first_with_their_details(transactions):
    assert rows(transactions) == sorted(SPENDING + TRANSFERS + DEPOSITS)
    assert transactions["transaction_date"].is_monotonic_decreasing

    oldest = transactions.iloc[-1]
    assert oldest["description"] == "GRAB"
    assert oldest["amount"] == -20.00
    assert oldest["category"] == "Transport"
    assert oldest["month"] == "2024-12"
    assert oldest["day"] == 31


def test_two_way_codes_follow_the_sign_of_each_transaction(tmp_path):
    """A payee has one stored category, from the first transaction seen, but money can go both ways."""
    export = tmp_path / "export.csv"
    export.write_text(
        f"{HEADING}\n"
        "01/03/2025,JOHN TAN,30.00,,ICT\n"
        "02/03/2025,JOHN TAN,,45.00,ICT\n"
        "03/03/2025,MARY LIM,,70.00,ICT\n"
        "04/03/2025,MARY LIM,15.00,,ICT\n"
    )
    ensure_database(str(tmp_path / "finance.db"), sample_csv=export)
    df = load_all_transactions(str(tmp_path / "finance.db"))
    assert table(df, "amount", value="category") == {
        -30.00: "PayNow & FAST", 45.00: "Income", 70.00: "Income", -15.00: "PayNow & FAST",
    }


def test_a_two_way_payee_can_still_be_given_a_category(db):
    update_merchant_category(db, "JOHN TAN", "Education")
    df = load_all_transactions(db)
    assert set(df.loc[df["merchant"] == "JOHN TAN", "category"]) == {"Education"}


def test_a_missing_database_reads_as_empty(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


def test_category_names_are_sorted_and_complete(db):
    names = load_category_names(db)
    assert names == sorted(names)
    assert {
        "Food & Drink", "Transport", "Subscriptions", "Health & Wellness", "Shopping", "Utilities",
        "Entertainment", "Education", "Insurance", "Income", "Transfers", "PayNow & FAST",
        "Cash Withdrawals", "Uncategorised",
    } <= set(names)
    assert len(set(names)) == len(names)


# --- filters -----------------------------------------------------------------


def test_month_scope(transactions):
    january = get_month_scoped(transactions, filters(["2025-01"]))
    assert set(january["month"]) == {"2025-01"}
    assert len(january) == 7
    assert len(get_month_scoped(transactions, filters(["2024-12", "2025-02"]))) == 8
    assert len(get_month_scoped(transactions, filters(MONTHS))) == 15


def test_spending_hides_transfers_and_income(transactions):
    assert rows(get_expense_view(transactions, filters(MONTHS))) == SPENDING


def test_spending_can_include_transfers_but_never_deposits(transactions):
    view = get_expense_view(transactions, filters(MONTHS, transfers=True, income=True))
    assert rows(view) == sorted(SPENDING + TRANSFERS)


def test_spending_follows_the_month_and_category_filters(transactions):
    state = filters(["2025-01"], ["Food & Drink", "Transport", "Income"])
    assert rows(get_expense_view(transactions, state)) == [
        ("2025-01-02", "FAIRPRICE", 40.00),
        ("2025-01-02", "STARBUCKS", 10.00),
    ]
    only_cash = filters(["2025-01"], ["Cash Withdrawals"], transfers=True)
    assert rows(get_expense_view(transactions, only_cash)) == [("2025-01-15", "CASH MACHINE", 200.00)]


def test_the_full_view_shows_deposits_only_when_switched_on(transactions):
    everything = sorted(SPENDING + TRANSFERS + DEPOSITS)
    assert rows(get_full_view(transactions, filters(MONTHS, transfers=True, income=True))) == everything
    assert rows(get_full_view(transactions, filters(MONTHS, transfers=True))) == sorted(SPENDING + TRANSFERS)


def test_the_full_view_follows_the_month_and_category_filters(transactions):
    state = filters(["2025-02"], ["Shopping", "Income"], transfers=True, income=True)
    assert rows(get_full_view(transactions, state)) == [
        ("2025-02-14", "QWERTY TRADING", 25.50),
        ("2025-02-17", "JOHN TAN", -45.00),
        ("2025-02-20", "QWERTY TRADING", -5.50),
        ("2025-02-25", "SALARY", -3000.00),
    ]


def test_an_empty_filter_means_everything(transactions):
    state = filters([], [], transfers=True, income=True)
    assert len(get_month_scoped(transactions, state)) == 15
    assert len(get_expense_view(transactions, state)) == 11
    assert len(get_full_view(transactions, state)) == 15


# --- totals behind the charts ------------------------------------------------


def test_spending_by_category_largest_first(spending):
    result = agg_by_category(spending)
    assert table(result, "category") == pytest.approx(
        {"Food & Drink": 110.00, "Shopping": 25.50, "Transport": 20.00, "Subscriptions": 19.80, "Uncategorised": 12.00}
    )
    assert result["spent"].is_monotonic_decreasing


def test_spending_by_month_and_category(spending):
    assert table(agg_monthly_trend(spending), "month", "category") == pytest.approx(
        {
            ("2024-12", "Transport"): 20.00,
            ("2025-01", "Food & Drink"): 50.00,
            ("2025-01", "Subscriptions"): 9.90,
            ("2025-02", "Food & Drink"): 60.00,
            ("2025-02", "Subscriptions"): 9.90,
            ("2025-02", "Shopping"): 25.50,
            ("2025-02", "Uncategorised"): 12.00,
        }
    )


def test_spending_by_day_of_the_month(spending):
    assert table(agg_daily_spend(spending), "day", "category") == pytest.approx(
        {
            (2, "Food & Drink"): 110.00,
            (5, "Subscriptions"): 19.80,
            (14, "Shopping"): 25.50,
            (28, "Uncategorised"): 12.00,
            (31, "Transport"): 20.00,
        }
    )


def test_top_merchants_largest_first(spending):
    result = agg_top_merchants(spending)
    assert result["merchant"].tolist() == [
        "FAIRPRICE", "QWERTY TRADING", "GRAB", "SPOTIFY", "MYSTERY PAYEE", "STARBUCKS",
    ]
    assert result["total"].tolist() == pytest.approx([100.00, 25.50, 20.00, 19.80, 12.00, 10.00])
    assert result["txns"].tolist() == [2, 1, 1, 2, 1, 1]
    assert result["category"].tolist()[:3] == ["Food & Drink", "Shopping", "Transport"]
    assert agg_top_merchants(spending, n=2)["merchant"].tolist() == ["FAIRPRICE", "QWERTY TRADING"]


def test_top_merchants_stop_at_twelve():
    many = pd.DataFrame(
        [{"merchant": f"SHOP {n}", "category": "Shopping", "amount": -float(n)} for n in range(1, 21)]
    )
    assert agg_top_merchants(many)["merchant"].tolist() == [f"SHOP {n}" for n in range(20, 8, -1)]


def test_category_shares_are_percentages_of_all_spending(spending):
    shares = table(agg_category_share(spending), "category", value="share_pct")
    assert shares == pytest.approx(
        {"Food & Drink": 58.73, "Shopping": 13.61, "Transport": 10.68, "Subscriptions": 10.57, "Uncategorised": 6.41},
        abs=0.06,
    )


def test_the_running_total_adds_up_day_by_day(spending):
    running = agg_cumulative_spend(spending)
    assert [str(d)[:10] for d in running["transaction_date"]] == [
        "2024-12-31", "2025-01-02", "2025-01-05", "2025-02-02", "2025-02-05", "2025-02-14", "2025-02-28",
    ]
    assert running["cumulative_spend"].tolist() == pytest.approx(
        [20.00, 70.00, 79.90, 139.90, 149.80, 175.30, 187.30]
    )


def test_totals_of_no_spending_are_empty(transactions):
    nothing = get_expense_view(transactions, filters(["1999-01"]))
    for total in (
        agg_by_category, agg_monthly_trend, agg_daily_spend, agg_top_merchants, agg_category_share, agg_cumulative_spend,
    ):
        assert total(nothing).empty, total.__name__


# --- budgets -----------------------------------------------------------------


def budgets(limits: dict[str, float]) -> pd.DataFrame:
    return pd.DataFrame({"category": list(limits), "monthly_limit": [float(v) for v in limits.values()]})


def test_saved_budgets_are_loaded_again_and_replaced_by_the_next_save(db):
    assert load_budgets(db).empty
    save_budgets(db, budgets({"Food & Drink": 400.0, "Transport": 80.5}))
    assert table(load_budgets(db), "category", value="monthly_limit") == {"Food & Drink": 400.0, "Transport": 80.5}
    save_budgets(db, budgets({"Food & Drink": 350.0}))
    assert table(load_budgets(db), "category", value="monthly_limit") == {"Food & Drink": 350.0}


def test_a_database_without_a_budget_table_has_no_budgets(tmp_path):
    old = str(tmp_path / "old.db")
    with closing(sqlite3.connect(old)) as conn:
        conn.execute("CREATE TABLE Transactions (id INTEGER)")
    assert load_budgets(old).empty


def test_the_budget_table_has_a_row_for_each_category_and_keeps_saved_limits():
    saved = budgets({"Transport": 80.0, "Education": 30.0})
    result = add_missing_budget_rows(saved, ["Food & Drink", "Transport"])
    assert table(result, "category", value="monthly_limit") == {
        "Transport": 80.0, "Education": 30.0, "Food & Drink": 0.0,
    }


def test_the_first_budget_table_holds_numbers(db):
    """The table on the page only takes numbers if the column is numeric from the start."""
    result = add_missing_budget_rows(load_budgets(db), ["Food & Drink"])
    assert result.to_dict("records") == [{"category": "Food & Drink", "monthly_limit": 0.0}]
    assert pd.api.types.is_float_dtype(result["monthly_limit"])


def test_spending_is_compared_with_the_limit_for_the_months_shown(spending):
    limits = budgets({"Food & Drink": 100, "Transport": 50, "Education": 30, "Shopping": 0, "Utilities": 0})
    result = get_budget_variance(spending, limits, 3)

    assert table(result, "category", value="monthly_limit") == pytest.approx(
        {"Food & Drink": 300, "Transport": 150, "Education": 90, "Shopping": 0, "Subscriptions": 0, "Uncategorised": 0}
    )
    assert table(result, "category") == pytest.approx(
        {"Food & Drink": 110, "Transport": 20, "Education": 0, "Shopping": 25.5, "Subscriptions": 19.8, "Uncategorised": 12}
    )
    assert table(result, "category", value="remaining") == pytest.approx(
        {"Food & Drink": 190, "Transport": 130, "Education": 90, "Shopping": -25.5, "Subscriptions": -19.8, "Uncategorised": -12}
    )
    used = table(result, "category", value="utilisation_pct")
    assert used["Food & Drink"] == pytest.approx(36.67, abs=0.01)
    assert used["Transport"] == pytest.approx(13.33, abs=0.01)
    assert used["Education"] == 0
    assert result["utilisation_pct"].is_monotonic_decreasing


def test_one_month_is_compared_with_the_plain_limit(spending):
    result = get_budget_variance(spending, budgets({"Food & Drink": 100}))
    assert table(result, "category", value="monthly_limit")["Food & Drink"] == 100


def test_comparing_does_not_change_the_budgets_shown_for_editing(spending):
    limits = budgets({"Food & Drink": 100})
    get_budget_variance(spending, limits, 3)
    assert limits.to_dict("records") == [{"category": "Food & Drink", "monthly_limit": 100.0}]


# --- changing a merchant's category ------------------------------------------


def test_a_new_category_applies_to_every_transaction_of_that_merchant_only(db):
    before = load_all_transactions(db).set_index("transaction_id")["category"]
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    after = load_all_transactions(db).set_index("transaction_id")

    fairprice = after["merchant"] == "FAIRPRICE"
    assert fairprice.sum() == 2
    assert set(after.loc[fairprice, "category"]) == {"Shopping"}
    assert after.loc[~fairprice, "category"].equals(before[~fairprice])


def test_an_unknown_category_changes_nothing(db):
    before = load_all_transactions(db)
    update_merchant_category(db, "FAIRPRICE", "No Such Category")
    assert load_all_transactions(db).equals(before)
    assert "No Such Category" not in load_category_names(db)
