"""Test plan 6: monthly limits (the data code)."""

import sqlite3

import pandas as pd
import pytest

from dashboard.data import (
    FilterState, add_missing_budget_rows, get_budget_variance, get_expense_view, load_budgets, save_budgets,
)
from helpers import THREE_MONTHS, import_statement, load, new_database, statement


@pytest.fixture
def db(tmp_path):
    path = new_database(tmp_path / "test.db")
    import_statement(path, statement(*THREE_MONTHS))
    return path


def budgets(**limits) -> pd.DataFrame:
    return pd.DataFrame({"category": list(limits), "monthly_limit": [float(v) for v in limits.values()]})


def saved(db) -> dict:
    return dict(load_budgets(db).values.tolist())


def spending(*amounts, category="Transport") -> pd.DataFrame:
    return pd.DataFrame({"category": [category] * len(amounts), "amount": [-a for a in amounts]})


def compare(expenses, limits, months=1) -> dict:
    """Category to (limit, spent, remaining)."""
    return {
        r.category: (round(r.monthly_limit, 2), round(r.spent, 2), round(r.remaining, 2))
        for r in get_budget_variance(expenses, limits, months).itertuples()
    }


# Saving

@pytest.mark.parametrize("limit", [0.0, 0.01, 250.0, 199.99, 999_999_999.99])
def test_limit_is_saved_exactly(db, limit):
    save_budgets(db, budgets(Transport=limit))
    assert saved(db) == {"Transport": limit}


def test_saving_replaces_the_earlier_limits(db):
    save_budgets(db, budgets(Transport=100, Shopping=50))
    save_budgets(db, budgets(Transport=120, Shopping=50))
    assert saved(db) == {"Transport": 120.0, "Shopping": 50.0}


def test_cleared_limit_stays_cleared(db):
    save_budgets(db, budgets(Transport=100, Shopping=50))
    save_budgets(db, budgets(Transport=float("nan"), Shopping=50))

    table = add_missing_budget_rows(load_budgets(db), ["Transport", "Shopping"]).set_index("category")
    assert pd.isna(table.loc["Transport", "monthly_limit"])
    assert table.loc["Shopping", "monthly_limit"] == 50.0
    assert compare(spending(30), load_budgets(db))["Transport"] == (0, 30, -30)


def test_saving_limits_leaves_the_transactions_alone(db):
    before = load(db)
    save_budgets(db, budgets(Transport=100))
    assert load(db).equals(before)


def test_database_without_a_budget_table_has_no_limits(tmp_path):
    path = tmp_path / "old.db"
    sqlite3.connect(path).close()
    found = load_budgets(str(path))
    assert found.empty
    assert list(found.columns) == ["category", "monthly_limit"]


# The table to fill in

def test_every_spending_category_gets_a_row():
    table = add_missing_budget_rows(budgets(Transport=75.5), ["Shopping", "Transport", "Utilities"])
    assert table.values.tolist() == [["Transport", 75.5], ["Shopping", 0.0], ["Utilities", 0.0]]


def test_limit_is_kept_for_a_category_with_no_transactions():
    table = add_missing_budget_rows(budgets(Education=300), ["Transport"])
    assert table.values.tolist() == [["Education", 300.0], ["Transport", 0.0]]


def test_first_use_starts_every_limit_at_zero(db):
    table = add_missing_budget_rows(load_budgets(db), ["Shopping", "Transport"])
    assert table.values.tolist() == [["Shopping", 0.0], ["Transport", 0.0]]


# Comparing

@pytest.mark.parametrize("spent, remaining", [(99.99, 0.01), (100.00, 0.00), (100.01, -0.01)],
                         ids=["just under", "exactly on", "just over"])
def test_spending_around_the_limit(spent, remaining):
    result = get_budget_variance(spending(60.00, spent - 60.00), budgets(Transport=100)).iloc[0]
    assert result["remaining"] == pytest.approx(remaining, abs=0.001)
    assert result["utilisation_pct"] == pytest.approx(spent, abs=0.001)


@pytest.mark.parametrize("months, limit", [(1, 100.50), (2, 201.00), (3, 301.50)])
def test_limit_is_multiplied_by_the_months_shown(months, limit):
    assert compare(spending(150), budgets(Transport=100.50), months)["Transport"] == (
        limit, 150, round(limit - 150, 2))


def test_limit_without_spending_is_shown():
    assert compare(spending(30), budgets(Transport=100, Education=300)) == {
        "Transport": (100, 30, 70), "Education": (300, 0, 300)}


def test_spending_without_a_limit_is_shown():
    expenses = pd.concat([spending(30), spending(12.50, category="Shopping")])
    assert compare(expenses, budgets(Transport=100)) == {
        "Transport": (100, 30, 70), "Shopping": (0, 12.50, -12.50)}


def test_category_with_neither_is_not_shown():
    assert compare(spending(30), budgets(Transport=100, Education=0)) == {"Transport": (100, 30, 70)}


def test_nothing_spent_and_nothing_set():
    assert get_budget_variance(spending(), budgets(Transport=0)).empty


def test_comparing_does_not_change_the_limits():
    limits = budgets(Transport=100)
    get_budget_variance(spending(30), limits, months=3)
    assert limits.values.tolist() == [["Transport", 100.0]]


def test_comparison_with_stored_transactions(db):
    save_budgets(db, budgets(Transport=15, Shopping=20))
    shown = get_expense_view(load(db), FilterState(["2025-01", "2025-02"], [], False, False))
    assert compare(shown, load_budgets(db), months=2) == {
        "Transport": (30, 32.25, -2.25),        # 20.00 + 12.25
        "Shopping": (40, 59.90, -19.90),
        "Food & Drink": (0, 30.50, -30.50),
    }
