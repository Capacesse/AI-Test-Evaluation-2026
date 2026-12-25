"""Test plan 4: totals and filters behind the charts (the data code; no browser)."""

import pandas as pd
import pytest

# helpers comes first: it makes the app's own code importable.
from helpers import THREE_MONTHS, import_statement, new_database, statement
from dashboard.data import (
    FilterState, agg_by_category, agg_category_share, agg_cumulative_spend,
    agg_daily_spend, agg_monthly_trend, agg_top_merchants, get_budget_variance,
    get_expense_view, get_full_view, get_month_scoped, load_all_transactions,
    load_category_names,
)

# The amounts in THREE_MONTHS are listed beside it in helpers.py.

NOV, DEC, JAN = "2024-11", "2024-12", "2025-01"
EVERY_CATEGORY = [
    "Cash Withdrawals", "Food & Drink", "Income", "PayNow & FAST", "Shopping",
    "Subscriptions", "Transport",
]


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    return new_database(tmp_path_factory.mktemp("views"), THREE_MONTHS)


@pytest.fixture
def frame(database):
    load_all_transactions.clear()
    return load_all_transactions(database)


def picked(months=(NOV, DEC, JAN), categories=None, transfers=False, income=False):
    chosen = EVERY_CATEGORY if categories is None else categories
    return FilterState(list(months), list(chosen), transfers, income)


def merchants(view) -> list[str]:
    return sorted(view["merchant"])


def table(result, *keys, value="spent") -> dict:
    """An aggregate as {key: amount}, to the cent."""
    labels = result[list(keys)].itertuples(index=False, name=None)
    return {
        label[0] if len(label) == 1 else label: round(float(amount), 2)
        for label, amount in zip(labels, result[value])
    }


# ── loading ───────────────────────────────────────────────────────────────────

def test_every_transaction_is_loaded_newest_first(frame):
    assert len(frame) == 10
    dates = list(frame["transaction_date"].dt.strftime("%Y-%m-%d"))
    assert dates == sorted(dates, reverse=True)
    assert (dates[0], dates[-1]) == ("2025-01-31", "2024-11-05")


def test_a_transaction_carries_its_month_day_and_direction(frame):
    grab = frame[frame["merchant"] == "GRAB"].iloc[0]
    assert (grab["month"], grab["day"], grab["amount"]) == (JAN, 31, -12.30)
    assert bool(grab["is_expense"]) is True
    salary = frame[frame["merchant"] == "SALARY CREDIT NOV"].iloc[0]
    assert (salary["month"], salary["day"], salary["amount"]) == (NOV, 7, 3000.00)
    assert bool(salary["is_expense"]) is False


def test_a_missing_database_gives_nothing_rather_than_an_error(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert not (tmp_path / "missing.db").exists()


def test_the_category_names_are_offered_in_order(database):
    names = load_category_names(database)
    assert names == sorted(names)
    assert set(EVERY_CATEGORY) <= set(names)
    assert {"Insurance", "Transfers", "Uncategorised"} <= set(names)


# ── months ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "months, rows, spent, income",
    [
        ([NOV], 4, 60.09, 3000.00),
        ([DEC], 4, 180.15, 15.50),
        ([JAN], 2, 17.75, 0.00),
        ([NOV, JAN], 6, 77.84, 3000.00),
        ([NOV, DEC, JAN], 10, 257.99, 3015.50),
        ([], 10, 257.99, 3015.50),  # an empty filter is no filter
    ],
)
def test_months(frame, months, rows, spent, income):
    amounts = get_month_scoped(frame, picked(months))["amount"]
    assert len(amounts) == rows
    assert -amounts[amounts < 0].sum() == pytest.approx(spent)
    assert amounts[amounts > 0].sum() == pytest.approx(income)


# ── categories, transfers and income ──────────────────────────────────────────

SPENDING = ["GRAB", "KOPITIAM", "KOPITIAM", "KOPITIAM", "SPOTIFY", "UNIQLO"]


def test_transfers_and_income_are_hidden_from_spending_at_first(frame):
    assert merchants(get_expense_view(frame, picked())) == SPENDING


def test_transfers_can_be_switched_on(frame):
    view = get_expense_view(frame, picked(transfers=True))
    assert merchants(view) == sorted([*SPENDING, "PETER TAN", "ATM WITHDRAWAL"])


def test_income_is_never_counted_as_spending(frame):
    for transfers in (False, True):
        view = get_expense_view(frame, picked(transfers=transfers, income=True))
        assert (view["amount"] < 0).all()


def test_every_kind_of_transfer_is_hidden_together(tmp_path):
    db = new_database(tmp_path, statement(
        "05/01/2025,TOP UP,1.00,,ITR", "05/01/2025,PETER TAN,2.00,,ICT",
        "05/01/2025,ATM,4.00,,AWL", "05/01/2025,KOPITIAM,8.00,,POS",
    ))
    frame = load_all_transactions(db)
    kinds = ["Transfers", "PayNow & FAST", "Cash Withdrawals", "Food & Drink"]
    hidden = get_expense_view(frame, picked([JAN], kinds))
    assert table(agg_by_category(hidden), "category") == {"Food & Drink": 8.00}
    shown = get_expense_view(frame, picked([JAN], kinds, transfers=True))
    assert table(agg_by_category(shown), "category") == {
        "Transfers": 1.00, "PayNow & FAST": 2.00, "Cash Withdrawals": 4.00,
        "Food & Drink": 8.00,
    }


def test_removing_a_category_removes_exactly_that_category(frame):
    kept = [c for c in EVERY_CATEGORY if c != "Food & Drink"]
    before = table(agg_by_category(get_expense_view(frame, picked())), "category")
    after = table(
        agg_by_category(get_expense_view(frame, picked(categories=kept))), "category"
    )
    assert before == {
        "Food & Drink": 35.80, "Shopping": 59.90, "Subscriptions": 9.99,
        "Transport": 12.30,
    }
    assert after == {"Shopping": 59.90, "Subscriptions": 9.99, "Transport": 12.30}


def test_month_and_category_filters_work_together(frame):
    view = get_expense_view(frame, picked([DEC], ["Food & Drink"]))
    assert table(agg_by_category(view), "category") == {"Food & Drink": 20.25}


def test_the_log_hides_income_until_it_is_switched_on(frame):
    income = {"SALARY CREDIT NOV", "JANE LIM"}
    hidden = get_full_view(frame, picked())
    assert set(SPENDING) <= set(hidden["merchant"])
    assert not income & set(hidden["merchant"])
    shown = get_full_view(frame, picked(transfers=True, income=True))
    assert len(shown) == 10
    assert income <= set(shown["merchant"])


def test_the_log_follows_the_month_and_category_filters(frame):
    view = get_full_view(frame, picked([NOV], ["Income"], income=True))
    assert merchants(view) == ["SALARY CREDIT NOV"]
    assert merchants(get_full_view(frame, picked([JAN], ["Transport"]))) == ["GRAB"]


# ── the figures behind the charts ─────────────────────────────────────────────

@pytest.fixture
def spending(frame):
    return get_expense_view(frame, picked())


def test_spending_by_category_largest_first(spending):
    assert list(table(agg_by_category(spending), "category").items()) == [
        ("Shopping", 59.90), ("Food & Drink", 35.80), ("Transport", 12.30),
        ("Subscriptions", 9.99),
    ]


def test_share_of_spending(tmp_path):
    db = new_database(tmp_path, statement(
        "05/01/2025,KOPITIAM,50.00,,", "05/01/2025,GRAB,30.00,,",
        "05/01/2025,UNIQLO,12.50,,", "05/01/2025,SPOTIFY,7.50,,",
    ))
    share = agg_category_share(load_all_transactions(db))
    assert table(share, "category", value="share_pct") == {
        "Food & Drink": 50.0, "Transport": 30.0, "Shopping": 12.5, "Subscriptions": 7.5,
    }


def test_spending_by_day_adds_up_the_same_day_of_each_month(spending):
    # The 5th: 10.10 in November, 20.25 in December and 5.45 in January.
    assert table(agg_daily_spend(spending), "day", "category") == {
        (5, "Food & Drink"): 35.80, (6, "Subscriptions"): 9.99,
        (12, "Shopping"): 59.90, (31, "Transport"): 12.30,
    }


def test_spending_by_month(spending):
    assert table(agg_monthly_trend(spending), "month", "category") == {
        (NOV, "Food & Drink"): 10.10, (NOV, "Subscriptions"): 9.99,
        (DEC, "Food & Drink"): 20.25, (DEC, "Shopping"): 59.90,
        (JAN, "Food & Drink"): 5.45, (JAN, "Transport"): 12.30,
    }


def test_running_total(spending):
    result = agg_cumulative_spend(spending)
    dates = result["transaction_date"].dt.strftime("%Y-%m-%d")
    assert dict(zip(dates, result["cumulative_spend"].round(2))) == {
        "2024-11-05": 10.10, "2024-11-06": 20.09, "2024-12-05": 40.34,
        "2024-12-12": 100.24, "2025-01-05": 105.69, "2025-01-31": 117.99,
    }


def test_top_merchants_by_amount_with_the_number_of_visits(spending):
    result = agg_top_merchants(spending)
    assert list(zip(result["merchant"], result["total"].round(2), result["txns"])) == [
        ("UNIQLO", 59.90, 1), ("KOPITIAM", 35.80, 3), ("GRAB", 12.30, 1),
        ("SPOTIFY", 9.99, 1),
    ]


def test_top_merchants_keeps_the_largest_and_drops_the_rest(tmp_path):
    # SHOP 1 spends 1.00, SHOP 2 spends 2.00, and so on up to SHOP 15.
    db = new_database(tmp_path, statement(
        *[f"05/01/2025,SHOP {n},{n}.00,,POS" for n in range(1, 16)]
    ))
    frame = load_all_transactions(db)
    assert list(agg_top_merchants(frame, n=3)["merchant"]) == [
        "SHOP 15", "SHOP 14", "SHOP 13",
    ]
    assert list(agg_top_merchants(frame)["total"]) == [float(n) for n in range(15, 3, -1)]


def test_every_figure_copes_with_nothing_to_show(frame):
    nothing = get_expense_view(frame, picked([NOV], ["Transport"]))
    assert nothing.empty
    for figures in (
        agg_by_category, agg_category_share, agg_daily_spend, agg_monthly_trend,
        agg_top_merchants, agg_cumulative_spend,
    ):
        assert figures(nothing).empty
    no_budgets = pd.DataFrame({"category": ["Transport"], "monthly_limit": [0.0]})
    assert get_budget_variance(nothing, no_budgets).empty


def test_new_data_is_added_to_the_figures(tmp_path):
    db = new_database(tmp_path, statement("05/01/2025,KOPITIAM,4.00,,POS"))
    import_statement(db, statement("05/02/2025,KOPITIAM,6.00,,POS"))
    load_all_transactions.clear()
    frame = load_all_transactions(db)
    assert sorted(frame["month"]) == ["2025-01", "2025-02"]
    assert table(agg_by_category(frame), "category") == {"Food & Drink": 10.00}
