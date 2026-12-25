"""Test plan 6 and 7 in the running dashboard: budgets."""

import pandas as pd
import pytest

# helpers comes first: it makes the app's own code importable.
from helpers import THREE_MONTHS, Dashboard, new_database, query, running_dashboard
from dashboard.data import save_budgets


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path, THREE_MONTHS)


def test_setting_changing_and_clearing_a_limit_each_survive_a_reload(page, db):
    with running_dashboard(db) as url:
        app = Dashboard(page, url)
        assert app.budgets() == {
            "Food & Drink": 0, "Shopping": 0, "Subscriptions": 0, "Transport": 0,
        }

        def check(limit):
            shown = app.budgets()
            assert (shown.pop("Transport") or 0) == limit  # a cleared limit is blank
            assert shown == {"Food & Drink": 0, "Shopping": 0, "Subscriptions": 0}
            assert app.budget_chart()[1]["Transport"] == round(limit * 3, 2)

        for typed, limit in [("250.75", 250.75), ("80", 80.00), (None, 0)]:
            app.set_budget("Transport", typed)
            app.save_budgets()  # checks that the user is told
            check(limit)
            app.reload()
            check(limit)
        app.assert_no_errors()


def test_limits_of_zero_with_cents_very_large_and_negative(page, db):
    with running_dashboard(db) as url:
        app = Dashboard(page, url)
        app.set_budget("Shopping", "0")
        app.set_budget("Transport", "0.05")
        app.set_budget("Food & Drink", "9999999.99")
        app.set_budget("Subscriptions", "-5")
        app.save_budgets()
        app.reload()
        app.assert_no_errors()
        shown = app.budgets()
        assert shown["Shopping"] == 0
        assert shown["Transport"] == 0.05
        assert shown["Food & Drink"] == 9999999.99
        # The table does not take a minus sign, so no limit can be below zero.
        assert (shown["Subscriptions"] or 0) >= 0
    assert query(db, "SELECT COUNT(*) FROM Budgets WHERE monthly_limit < 0") == [(0,)]


def test_a_limit_that_is_not_saved_is_not_kept(page, db):
    with running_dashboard(db) as url:
        app = Dashboard(page, url)
        app.set_budget("Transport", "80")
        assert "success" not in app.messages().lower()
        app.reload()
        assert app.budgets()["Transport"] == 0


def test_the_chart_compares_spending_with_the_limit_for_the_months_shown(page, db):
    save_budgets(db, pd.DataFrame({
        "category": ["Food & Drink", "Transport", "Subscriptions"],
        "monthly_limit": [12.00, 4.10, 3.32],
    }))
    with running_dashboard(db) as url:
        app = Dashboard(page, url)
        # Three months, so three times each limit. Food is just under it,
        # transport is exactly on it, and subscriptions are 0.03 over it.
        # Shopping has spending and no budget.
        spent, limit = app.budget_chart()
        assert spent == {
            "Food & Drink": 35.80, "Transport": 12.30, "Subscriptions": 9.99,
            "Shopping": 59.90,
        }
        assert limit == {
            "Food & Drink": 36.00, "Transport": 12.30, "Subscriptions": 9.96,
            "Shopping": 0.00,
        }

        # November alone. Transport has a budget and no spending, and shopping
        # has neither, so it is left out.
        app.remove("Month(s)", "2024-12", "2025-01")
        spent, limit = app.budget_chart()
        assert spent == {"Food & Drink": 10.10, "Subscriptions": 9.99, "Transport": 0.00}
        assert limit == {"Food & Drink": 12.00, "Subscriptions": 3.32, "Transport": 4.10}
        app.assert_no_errors()
