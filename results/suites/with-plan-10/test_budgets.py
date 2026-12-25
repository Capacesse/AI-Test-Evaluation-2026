"""Test plan 6: budgets (the data code; no browser)."""

import math

import pandas as pd
import pytest

# helpers comes first: it makes the app's own code importable.
from helpers import contents, new_database, query, statement
from dashboard.data import (
    add_missing_budget_rows, get_budget_variance, load_budgets, save_budgets,
)


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path, statement("05/01/2025,KOPITIAM,4.50,,POS"))


def limits(**by_category) -> pd.DataFrame:
    return pd.DataFrame(
        {"category": list(by_category), "monthly_limit": list(by_category.values())}
    )


def saved(db) -> dict:
    frame = load_budgets(db)
    return dict(zip(frame["category"], frame["monthly_limit"]))


def spending(**by_category) -> pd.DataFrame:
    """Expense rows, as the dashboard passes them: money out is negative."""
    return pd.DataFrame({
        "category": list(by_category), "amount": [-v for v in by_category.values()],
    })


def compared(spent: pd.DataFrame, budget: pd.DataFrame, months: int = 1) -> dict:
    """{category: (spent, limit, remaining)}, to the cent."""
    result = get_budget_variance(spent, budget, months)
    return {
        r.category: (round(r.spent, 2), round(r.monthly_limit, 2), round(r.remaining, 2))
        for r in result.itertuples()
    }


# ── saving and loading ────────────────────────────────────────────────────────

def test_a_new_database_has_no_budgets(db):
    assert load_budgets(db).empty


@pytest.mark.parametrize("limit", [0.0, 0.01, 123.45, 500.0, 9_999_999_999.99])
def test_a_limit_is_kept_to_the_cent(db, limit):
    save_budgets(db, limits(Transport=limit))
    assert saved(db) == {"Transport": pytest.approx(limit, abs=0.001)}
    assert query(db, "SELECT category, monthly_limit FROM Budgets") == [
        ("Transport", pytest.approx(limit, abs=0.001))
    ]


def test_changing_one_limit_replaces_it_and_keeps_the_others(db):
    save_budgets(db, limits(Transport=100.0, Shopping=50.0))
    save_budgets(db, limits(Transport=80.0, Shopping=50.0))
    assert saved(db) == {"Transport": 80.0, "Shopping": 50.0}


def test_a_cleared_limit_stays_cleared(db):
    save_budgets(db, limits(Transport=100.0, Shopping=50.0))
    save_budgets(db, limits(Transport=None, Shopping=50.0))
    after = saved(db)
    assert math.isnan(after["Transport"]) or after["Transport"] == 0
    assert after["Shopping"] == 50.0


def test_saving_budgets_touches_nothing_else(db):
    before = contents(db)
    save_budgets(db, limits(Transport=100.0))
    after = contents(db)
    assert after["transactions"] == before["transactions"]
    assert after["merchants"] == before["merchants"]


def test_no_database_or_no_budget_table_means_no_budgets(tmp_path, db):
    assert load_budgets(str(tmp_path / "missing.db")).empty
    old = str(tmp_path / "old.db")
    query(old, "CREATE TABLE Something (x)")
    assert list(load_budgets(old).columns) == ["category", "monthly_limit"]
    assert load_budgets(old).empty


# ── the rows of the budget table ──────────────────────────────────────────────

def test_the_table_has_a_row_for_every_category_and_keeps_saved_limits():
    table = add_missing_budget_rows(
        limits(Transport=80.0, Insurance=30.0), ["Transport", "Shopping"]
    )
    assert dict(zip(table["category"], table["monthly_limit"])) == {
        "Transport": 80.0, "Insurance": 30.0, "Shopping": 0.0,
    }
    assert len(table) == 3


def test_the_table_works_before_any_budget_is_saved(db):
    table = add_missing_budget_rows(load_budgets(db), ["Transport", "Shopping"])
    assert dict(zip(table["category"], table["monthly_limit"])) == {
        "Transport": 0.0, "Shopping": 0.0,
    }


# ── spending against the limit ────────────────────────────────────────────────

@pytest.mark.parametrize(
    "spent, remaining, used",
    [
        pytest.param(99.99, 0.01, 99.99, id="just under"),
        pytest.param(100.00, 0.00, 100.00, id="exactly on"),
        pytest.param(100.01, -0.01, 100.01, id="just over"),
    ],
)
def test_spending_around_the_limit(spent, remaining, used):
    result = get_budget_variance(spending(Transport=spent), limits(Transport=100.0))
    [row] = result.itertuples()
    assert row.spent == pytest.approx(spent)
    assert row.monthly_limit == pytest.approx(100.0)
    assert row.remaining == pytest.approx(remaining, abs=1e-6)
    assert row.utilisation_pct == pytest.approx(used)


def test_the_limit_is_multiplied_by_the_months_shown():
    spent, budget = spending(Transport=250.0), limits(Transport=100.0)
    assert compared(spent, budget, 1) == {"Transport": (250.00, 100.00, -150.00)}
    assert compared(spent, budget, 3) == {"Transport": (250.00, 300.00, 50.00)}
    # Working it out must not change the saved limit that is passed in.
    assert list(budget["monthly_limit"]) == [100.0]


def test_a_budget_without_spending_and_spending_without_a_budget_both_show():
    assert compared(spending(Shopping=20.0), limits(Transport=100.0)) == {
        "Transport": (0.00, 100.00, 100.00), "Shopping": (20.00, 0.00, -20.00),
    }


def test_a_category_with_neither_is_left_out():
    budget = limits(Transport=0.0, Shopping=50.0)
    assert set(compared(spending(Shopping=20.0), budget)) == {"Shopping"}


def test_a_cleared_limit_counts_as_no_limit():
    budget = limits(Transport=None, Shopping=50.0)
    assert compared(spending(Transport=20.0, Shopping=10.0), budget) == {
        "Transport": (20.00, 0.00, -20.00), "Shopping": (10.00, 50.00, 40.00),
    }


def test_several_purchases_in_one_category_are_added_up():
    spent = pd.DataFrame(
        {"category": ["Transport"] * 3, "amount": [-10.10, -20.20, -30.30]}
    )
    assert compared(spent, limits(Transport=60.60)) == {"Transport": (60.60, 60.60, 0.00)}


def test_no_limit_never_divides_by_zero():
    result = get_budget_variance(spending(Transport=20.0), limits(Transport=0.0))
    assert result["utilisation_pct"].map(math.isfinite).all()
