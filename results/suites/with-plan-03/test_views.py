"""
What the dashboard works out from the transactions: filters, totals and budgets,
without a browser. Test plan, sections 4 and 6.

Expected numbers are added up by hand from HOUSEHOLD in helpers.py.
"""

import pandas as pd
import pytest

from helpers import HOUSEHOLD, new_database, statement, transactions

from dashboard import data  # after helpers, which finds the app
from dashboard.data import FilterState

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"


@pytest.fixture(scope="module")
def household(tmp_path_factory):
    folder = tmp_path_factory.mktemp("household")
    return transactions(new_database(folder / "finance.db", statement(*HOUSEHOLD)))


def state(months=(), categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(list(months), list(categories), transfers, income)


def amounts(df) -> list[float]:
    return sorted(df["amount"].tolist())


def table(df, key, value) -> dict:
    """Two columns as {key: value}, to the cent. Fails if a key is there twice."""
    assert not df.duplicated(key).any()
    keys = df[key] if isinstance(key, str) else df[key].itertuples(index=False, name=None)
    return dict(zip(keys, df[value].round(2)))


@pytest.fixture
def spending(household):
    """What is spent without transfers, in all months."""
    return data.get_expense_view(household, state())


# ---- loading

def test_loading_gives_every_transaction_with_its_details(household):
    assert len(household) == 10
    john = household[household["merchant"] == "JOHN TAN"].set_index("amount")
    assert john["month"].to_dict() == {-40.00: FEB, 15.00: FEB}
    assert john["day"].to_dict() == {-40.00: 14, 15.00: 15}
    assert john["category"].to_dict() == {-40.00: "PayNow & FAST", 15.00: "Income"}
    assert set(john["transaction_code"]) == {"ICT"}


def test_loading_without_a_database_gives_nothing_and_creates_nothing(tmp_path):
    missing = tmp_path / "missing.db"
    assert transactions(missing).empty
    assert data.load_category_names(str(missing)) == []
    assert data.load_budgets(str(missing)).empty
    assert not missing.exists()


def test_the_category_list_holds_every_category_a_merchant_can_have(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(*HOUSEHOLD))
    names = data.load_category_names(db)
    assert names == sorted(set(names))
    assert {
        "Cash Withdrawals", "Income", "PayNow & FAST", "Insurance", "Subscriptions", "Shopping",
        "Uncategorised", "Food & Drink", "Transport", "Transfers",
    } <= set(names)


# ---- filters

@pytest.mark.parametrize(
    "months, expected",
    [
        ([JAN], [-9.99, -4.50, 3000.00]),
        ([JAN, MAR], [-100.00, -80.00, -20.00, -9.99, -4.50, 3000.00]),
        ([JAN, FEB, MAR], [-100.00, -80.00, -40.00, -20.00, -9.99, -6.25, -4.50, 15.00, 3000.00, 3000.00]),
        ([], [-100.00, -80.00, -40.00, -20.00, -9.99, -6.25, -4.50, 15.00, 3000.00, 3000.00]),
    ],
    ids=["one", "several", "all", "none-means-all"],
)
def test_month_filter(household, months, expected):
    assert amounts(data.get_month_scoped(household, state(months))) == expected
    out = [a for a in expected if a < 0]
    assert amounts(data.get_expense_view(household, state(months, transfers=True))) == out
    assert amounts(data.get_full_view(household, state(months, income=True))) == expected


@pytest.mark.parametrize("transfers", [False, True])
@pytest.mark.parametrize("income", [False, True])
def test_transfers_and_income_switches(household, transfers, income):
    chosen = state(transfers=transfers, income=income)
    spent = [-100.00, -80.00, -40.00, -20.00, -9.99, -6.25, -4.50]
    if not transfers:
        spent = [a for a in spent if a not in (-100.00, -40.00)]  # cash and JOHN TAN
    assert amounts(data.get_expense_view(household, chosen)) == spent
    money_in = [a for a in amounts(data.get_full_view(household, chosen)) if a > 0]
    assert money_in == ([15.00, 3000.00, 3000.00] if income else [])


@pytest.mark.parametrize("category", ["Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers"])
def test_every_kind_of_transfer_is_hidden_until_switched_on(household, category):
    df = household.assign(category=category)
    assert data.get_expense_view(df, state()).empty
    assert len(data.get_expense_view(df, state(transfers=True))) == 7
    assert category in data.EXCLUDE_FROM_SPEND, "transfers have no budget"


def test_category_filter(household):
    chosen = state(categories=["Food & Drink", "Insurance"])
    assert amounts(data.get_expense_view(household, chosen)) == [-80.00, -6.25, -4.50]
    assert amounts(data.get_full_view(household, chosen)) == [-80.00, -6.25, -4.50]


def test_no_category_means_all_categories(household):
    assert len(data.get_expense_view(household, state())) == 5
    assert len(data.get_full_view(household, state())) == 7


def test_filters_leave_the_loaded_transactions_alone(household):
    before = household.copy(deep=True)
    for view in (data.get_month_scoped, data.get_expense_view, data.get_full_view):
        result = view(household, state([JAN], ["Food & Drink"]))
        result.loc[:, "amount"] = 0.0
    pd.testing.assert_frame_equal(household, before)


# ---- totals

def test_spending_by_category_largest_first(spending):
    df = data.agg_by_category(spending)
    assert list(table(df, "category", "spent").items()) == [
        ("Insurance", 80.00), ("Uncategorised", 20.00), ("Food & Drink", 10.75), ("Subscriptions", 9.99),
    ]


def test_category_share(spending):
    """Shares of 120.74, such as 10.75 / 120.74 = 8.90%."""
    df = data.agg_category_share(spending)
    assert table(df, "category", "share_pct") == pytest.approx(
        {"Insurance": 66.3, "Uncategorised": 16.6, "Food & Drink": 8.9, "Subscriptions": 8.3}, abs=0.051
    )


def test_spending_by_month(spending):
    df = data.agg_monthly_trend(spending)
    assert table(df, ["month", "category"], "spent") == {
        (JAN, "Food & Drink"): 4.50,
        (JAN, "Subscriptions"): 9.99,
        (FEB, "Food & Drink"): 6.25,
        (MAR, "Uncategorised"): 20.00,
        (MAR, "Insurance"): 80.00,
    }


def test_spending_by_day_of_the_month(spending):
    df = data.agg_daily_spend(spending)
    assert table(df, ["day", "category"], "spent") == {
        (1, "Food & Drink"): 6.25,
        (5, "Food & Drink"): 4.50,
        (5, "Subscriptions"): 9.99,
        (5, "Uncategorised"): 20.00,
        (31, "Insurance"): 80.00,
    }


def test_running_total(spending):
    df = data.agg_cumulative_spend(spending)
    days = df["transaction_date"].dt.strftime("%Y-%m-%d")
    assert list(zip(days, df["cumulative_spend"].round(2))) == [
        ("2025-01-05", 14.49), ("2025-02-01", 20.74), ("2025-03-05", 40.74), ("2025-03-31", 120.74),
    ]


def test_top_merchants(spending):
    df = data.agg_top_merchants(spending)
    assert list(table(df, "merchant", "total").items()) == [
        ("AIA PREMIUM", 80.00), ("MR. MYSTERY", 20.00), ("KOPITIAM", 10.75), ("YOUTUBE PREMIUM", 9.99),
    ]
    assert df.set_index("merchant")["txns"].to_dict() == {
        "AIA PREMIUM": 1, "MR. MYSTERY": 1, "KOPITIAM": 2, "YOUTUBE PREMIUM": 1,
    }


def test_top_merchants_keeps_the_largest_when_there_are_many(tmp_path):
    rows = [("05/01/2025", f"SHOP {chr(64 + n)}{chr(64 + n)}", f"{n}.00", "", "POS") for n in range(1, 21)]
    spending = data.get_expense_view(transactions(new_database(tmp_path / "f.db", statement(*rows))), state())
    assert data.agg_top_merchants(spending, n=3)["total"].tolist() == [20.00, 19.00, 18.00]
    shown = data.agg_top_merchants(spending)["total"].tolist()
    assert shown == [float(n) for n in range(20, 20 - len(shown), -1)]
    assert 10 <= len(shown) < 20


def test_nothing_spent_gives_empty_totals_and_no_error(household):
    nothing = data.get_expense_view(household, state(categories=["Income"]))
    assert nothing.empty
    for total in (
        data.agg_by_category, data.agg_category_share, data.agg_monthly_trend, data.agg_daily_spend,
        data.agg_top_merchants, data.agg_cumulative_spend,
    ):
        assert total(nothing).empty


# ---- budgets

def budget(**limits) -> pd.DataFrame:
    return pd.DataFrame({"category": list(limits), "monthly_limit": [float(v) for v in limits.values()]})


def spent(**categories) -> pd.DataFrame:
    return pd.DataFrame({"category": list(categories), "amount": [-float(v) for v in categories.values()]})


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db", statement(*HOUSEHOLD))


def test_there_are_no_limits_at_first(db):
    assert data.load_budgets(db).empty


@pytest.mark.parametrize("limit", [0.0, 0.01, 250.0, 99.95, 123456789.99])
def test_a_saved_limit_is_read_back(db, limit):
    data.save_budgets(db, budget(Food=limit, Transport=5))
    assert table(data.load_budgets(db), "category", "monthly_limit") == {"Food": limit, "Transport": 5.00}


def test_saving_again_replaces_the_limits(db):
    data.save_budgets(db, budget(Food=100, Transport=5))
    data.save_budgets(db, budget(Food=80, Transport=5))
    assert table(data.load_budgets(db), "category", "monthly_limit") == {"Food": 80.00, "Transport": 5.00}


def test_saving_limits_leaves_the_transactions_alone(db):
    before = transactions(db)
    data.save_budgets(db, budget(Food=100))
    pd.testing.assert_frame_equal(transactions(db), before)


def test_categories_without_a_limit_get_a_row_with_zero():
    df = data.add_missing_budget_rows(budget(Food=100, Travel=7), ["Food", "Transport"])
    assert table(df, "category", "monthly_limit") == {"Food": 100.00, "Travel": 7.00, "Transport": 0.00}


@pytest.mark.parametrize(
    "amount, left, used",
    [
        pytest.param(99.99, 0.01, 99.99, id="just-under"),
        pytest.param(100.00, 0.00, 100.00, id="exactly-on"),
        pytest.param(100.01, -0.01, 100.01, id="just-over"),
    ],
)
def test_spending_against_a_limit(amount, left, used):
    [row] = data.get_budget_variance(spent(Food=amount), budget(Food=100)).to_dict("records")
    assert (row["category"], row["monthly_limit"]) == ("Food", 100.00)
    assert row["spent"] == pytest.approx(amount)
    assert row["remaining"] == pytest.approx(left)
    assert row["utilisation_pct"] == pytest.approx(used)


@pytest.mark.parametrize("months", [1, 2, 12])
def test_the_limit_is_multiplied_by_the_months_shown(months):
    limits = budget(Food=12.50)
    [row] = data.get_budget_variance(spent(Food=50), limits, months).to_dict("records")
    assert row["monthly_limit"] == pytest.approx(12.50 * months)
    assert row["remaining"] == pytest.approx(12.50 * months - 50)
    assert limits["monthly_limit"].tolist() == [12.50], "the saved limit itself must not change"


def test_a_limit_without_spending_and_spending_without_a_limit():
    """Cash is not in the budget table at all. Travel has no limit and no spending."""
    df = data.get_budget_variance(spent(Transport=30, Cash=10), budget(Food=100, Transport=0, Travel=0))
    assert table(df, "category", "spent") == {"Food": 0.00, "Transport": 30.00, "Cash": 10.00}
    assert table(df, "category", "monthly_limit") == {"Food": 100.00, "Transport": 0.00, "Cash": 0.00}
    assert table(df, "category", "remaining") == {"Food": 100.00, "Transport": -30.00, "Cash": -10.00}


def test_an_emptied_limit_counts_as_no_limit(db):
    limits = budget(Food=100, Transport=5)
    limits.loc[0, "monthly_limit"] = None
    data.save_budgets(db, limits)
    df = data.get_budget_variance(spent(Food=30), data.load_budgets(db))
    assert table(df, "category", "monthly_limit") == {"Food": 0.00, "Transport": 5.00}
